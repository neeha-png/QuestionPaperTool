"""
Local web app: upload photos -> extract (Gemini API) -> review/edit -> generate .docx.

Run with:  uvicorn app:app --reload
Then open http://127.0.0.1:8000
"""

import json
import os
import shutil
import uuid

from fastapi import FastAPI, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from extraction import extract_paper
from assemble import assemble_paper
from paper_builder import PaperBuilder

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
UPLOADS_DIR = os.path.join(HERE, "uploads")
GENERATED_DIR = os.path.join(HERE, "generated")
TEMPLATES_DIR = os.path.join(ROOT, "templates")
os.makedirs(UPLOADS_DIR, exist_ok=True)
os.makedirs(GENERATED_DIR, exist_ok=True)

app = FastAPI(title="Question Paper Tool")

# in-memory session store: id -> {extraction_json, image_paths, template_name}
# fine for a single local user; not meant to survive a server restart
SESSIONS: dict[str, dict] = {}


def _load_templates() -> dict:
    templates = {}
    for fname in os.listdir(TEMPLATES_DIR):
        if fname.endswith(".json"):
            with open(os.path.join(TEMPLATES_DIR, fname), encoding="utf-8") as f:
                cfg = json.load(f)
            templates[cfg["name"]] = cfg
    return templates


@app.get("/api/templates")
def list_templates():
    templates = _load_templates()
    return [
        {
            "name": k,
            "school_name": v["school_name"],
            "default_assessment_title": v.get("default_assessment_title", ""),
            "default_marks_total": v.get("default_marks_total", 50),
        }
        for k, v in templates.items()
    ]


@app.post("/api/upload")
async def upload(files: list[UploadFile] = File(...)):
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(
            status_code=400,
            detail="GEMINI_API_KEY is not set. See README.md for how to get one.",
        )

    session_id = uuid.uuid4().hex
    session_dir = os.path.join(UPLOADS_DIR, session_id)
    os.makedirs(session_dir, exist_ok=True)

    image_paths = []
    for f in files:
        dest = os.path.join(session_dir, f.filename)
        with open(dest, "wb") as out:
            shutil.copyfileobj(f.file, out)
        image_paths.append(dest)

    result = extract_paper(image_paths)

    SESSIONS[session_id] = {
        "extraction_json": result.raw_json,
        "image_paths": image_paths,
    }

    return {
        "session_id": session_id,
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
    if session_id not in SESSIONS:
        raise HTTPException(status_code=404, detail="Unknown session — please re-upload.")

    templates = _load_templates()
    if template_name not in templates:
        raise HTTPException(status_code=400, detail=f"Unknown template: {template_name}")
    tpl_cfg = templates[template_name]

    extraction_json = json.loads(edited_extraction)

    paper, missing_icons = assemble_paper(
        extraction_json, tpl_cfg, class_name=class_name, subject=subject,
        assessment_title=assessment_title, marks_total=marks_total,
        logo_abs_path=os.path.join(ROOT, tpl_cfg["logo_path"]),
    )

    out_name = f"{session_id}.docx"
    out_path = os.path.join(GENERATED_DIR, out_name)
    PaperBuilder(paper).build(out_path)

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
