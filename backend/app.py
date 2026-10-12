"""
Local web app: upload photos -> extract (Gemini API) -> review/edit -> generate .docx.

Run with:  uvicorn app:app --reload
Then open http://127.0.0.1:8000

First time only: run `python migrate_v1_to_v2.py` once to set up the database.
"""

import json
import os
import shutil
import uuid
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import db
from extraction import extract_paper
from assemble import assemble_paper
from paper_builder import PaperBuilder

load_dotenv()

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
UPLOADS_DIR = os.path.join(HERE, "uploads")
GENERATED_DIR = os.path.join(HERE, "generated")
os.makedirs(UPLOADS_DIR, exist_ok=True)
os.makedirs(GENERATED_DIR, exist_ok=True)


def _sweep_orphan_files():
    """Delete uploads/generated entries with no matching `papers` row — cheap to do
    on every startup, and the alternative (never cleaning up) grows without bound."""
    conn = db.get_db()
    try:
        rows = conn.execute("SELECT upload_dir, generated_docx_path FROM papers").fetchall()
    finally:
        conn.close()
    known_uploads = {os.path.normpath(r["upload_dir"]) for r in rows if r["upload_dir"]}
    known_generated = {os.path.normpath(r["generated_docx_path"]) for r in rows if r["generated_docx_path"]}

    for entry in os.listdir(UPLOADS_DIR):
        full = os.path.normpath(os.path.join(UPLOADS_DIR, entry))
        if full not in known_uploads:
            shutil.rmtree(full, ignore_errors=True)

    for entry in os.listdir(GENERATED_DIR):
        full = os.path.normpath(os.path.join(GENERATED_DIR, entry))
        if full not in known_generated:
            os.remove(full)


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    db.backup_db()
    _sweep_orphan_files()
    yield


app = FastAPI(title="Question Paper Tool", lifespan=lifespan)


def _implicit_identity(conn) -> tuple[int, int]:
    """Stand-in for real auth (Phase 1b): treat the first user row as "the" user.
    Raises clearly if migrate_v1_to_v2.py hasn't been run yet, rather than guessing."""
    row = conn.execute("SELECT id, school_id FROM users ORDER BY id LIMIT 1").fetchone()
    if row is None:
        raise HTTPException(
            status_code=500,
            detail="No user set up yet — run `python migrate_v1_to_v2.py` once from backend/.",
        )
    return row["school_id"], row["id"]


@app.get("/api/templates")
def list_templates():
    conn = db.get_db()
    try:
        rows = conn.execute(
            "SELECT mp.id, mp.assessment_title, mp.marks_total, s.school_name "
            "FROM model_papers mp JOIN schools s ON s.id = mp.school_id "
            "ORDER BY s.school_name, mp.name"
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "name": str(r["id"]),
            "school_name": r["school_name"],
            "default_assessment_title": r["assessment_title"] or "",
            "default_marks_total": r["marks_total"] or 50,
        }
        for r in rows
    ]


@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...)):
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(
            status_code=400,
            detail="GEMINI_API_KEY is not set. See README.md for how to get one.",
        )

    paper_id = uuid.uuid4().hex
    session_dir = os.path.join(UPLOADS_DIR, paper_id)
    os.makedirs(session_dir, exist_ok=True)

    image_paths = []
    for f in files:
        dest = os.path.join(session_dir, f.filename)
        with open(dest, "wb") as out:
            shutil.copyfileobj(f.file, out)
        image_paths.append(dest)

    result = extract_paper(image_paths)

    conn = db.get_db()
    try:
        school_id, user_id = _implicit_identity(conn)
        conn.execute(
            "INSERT INTO papers (id, school_id, created_by_user_id, status, extraction_json, upload_dir) "
            "VALUES (?,?,?,'uploaded',?,?)",
            (paper_id, school_id, user_id, json.dumps(result.raw_json), session_dir),
        )
        conn.commit()
    finally:
        conn.close()

    return {
        "session_id": paper_id,
        "extraction": result.raw_json,
        "needs_review_sections": result.needs_review_sections,
    }


@app.post("/api/generate")
async def generate(
    session_id: str = Form(...),
    template_name: str = Form(...),
    class_name: str = Form(""),
    subject: str = Form(""),
    assessment_title: str = Form(""),
    marks_total: int = Form(50),
    edited_extraction: str = Form(...),  # JSON string — the reviewed/edited structure
):
    try:
        model_paper_id = int(template_name)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Unknown template: {template_name}")

    conn = db.get_db()
    try:
        paper_row = conn.execute("SELECT id FROM papers WHERE id = ?", (session_id,)).fetchone()
        if paper_row is None:
            raise HTTPException(status_code=404, detail="Unknown session — please re-upload.")

        model_paper = conn.execute(
            "SELECT mp.id, s.school_name, s.logo_path FROM model_papers mp "
            "JOIN schools s ON s.id = mp.school_id WHERE mp.id = ?", (model_paper_id,)
        ).fetchone()
        if model_paper is None:
            raise HTTPException(status_code=400, detail=f"Unknown template: {template_name}")

        extraction_json = json.loads(edited_extraction)
        tpl_cfg = {"school_name": model_paper["school_name"], "logo_path": model_paper["logo_path"]}

        paper, missing_icons = assemble_paper(
            extraction_json, tpl_cfg, class_name=class_name, subject=subject,
            assessment_title=assessment_title, marks_total=marks_total,
            logo_abs_path=os.path.join(ROOT, model_paper["logo_path"]),
        )

        out_name = f"{session_id}.docx"
        out_path = os.path.join(GENERATED_DIR, out_name)
        PaperBuilder(paper).build(out_path)

        conn.execute(
            "UPDATE papers SET status='generated', edited_json=?, class_name=?, subject=?, "
            "assessment_title=?, marks_total=?, model_paper_id=?, generated_docx_path=?, "
            "missing_icons_json=?, updated_at=datetime('now') WHERE id=?",
            (json.dumps(extraction_json), class_name, subject, assessment_title, marks_total,
             model_paper["id"], out_path, json.dumps(missing_icons), session_id),
        )
        conn.commit()
    finally:
        conn.close()

    return JSONResponse({
        "download_url": f"/api/download/{out_name}",
        "missing_icons": [{"section": r, "term": t} for r, t in missing_icons],
    })


@app.get("/api/download/{filename}")
def download(filename: str):
    path = os.path.join(GENERATED_DIR, filename)
    if not os.path.exists(path):
        raise HTTPException(status_code=404, detail="File not found")
    return FileResponse(
        path,
        media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        filename="question_paper.docx",
    )


app.mount("/", StaticFiles(directory=os.path.join(ROOT, "frontend"), html=True), name="frontend")
