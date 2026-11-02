"""
Local web app: upload photos -> extract (Gemini API) -> review/edit -> generate .docx.

Run with:  uvicorn app:app --reload
Then open http://127.0.0.1:8000

First time only: run `python migrate_v1_to_v2.py` once to set up the database.

Auth model (Phase 1b): a visitor can upload and review a paper as a guest, with no
account -- extraction and review work without logging in. Only generating/downloading
the final document requires signing in, at which point the paper becomes owned by
whoever generated it. See the plan's "UI mockup — confirmed direction" for why (the
public "try before you commit" funnel).
"""

import io
import json
import os
import re
import shutil
import subprocess
import tempfile
import uuid
from contextlib import asynccontextmanager

from dotenv import load_dotenv
from fastapi import FastAPI, Request, Response, UploadFile, File, Form, HTTPException
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles
from PIL import Image
from pydantic import BaseModel

import auth
import db
import rate_limit
import storage
from extraction import extract_paper, extract_pattern
from assemble import assemble_paper
from diagrams import lookup_icon, register_icon, sync_custom_icons_from_storage, ICONS_DIR
from paper_builder import PaperBuilder

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
# Explicit path, not load_dotenv()'s default auto-search -- confirmed that search can
# fail to find backend/.env depending on how this process was launched (e.g. uvicorn
# --reload --app-dir backend from the project root), silently leaving DATABASE_URL and
# friends unset instead of raising anything obviously wrong.
load_dotenv(os.path.join(HERE, ".env"))

MAX_PHOTOS = 10  # per upload/analyze call -- a bigger batch costs more in one Gemini
                  # call and a real paper is never longer than this in practice

MAX_UPLOAD_BYTES = 15 * 1024 * 1024  # 15MB/file -- generous for a real phone photo
                                       # (typically 2-8MB), well under anything a real
                                       # paper or logo needs. Nothing in the stack (FastAPI,
                                       # Starlette, Uvicorn) caps request/file size by
                                       # default, and /api/upload doesn't even require
                                       # login -- an unbounded upload is a real resource-
                                       # exhaustion vector, not a hypothetical one.


async def _capped_read(file: UploadFile, max_bytes: int = MAX_UPLOAD_BYTES) -> bytes:
    """Reads an UploadFile in chunks, aborting as soon as it's clear the file is over
    the limit -- rather than reading the whole thing into memory first and checking
    len() after, which defeats the point of a memory-exhaustion guard."""
    chunks = []
    total = 0
    while True:
        chunk = await file.read(1024 * 1024)
        if not chunk:
            break
        total += len(chunk)
        if total > max_bytes:
            raise HTTPException(
                status_code=400,
                detail=f"That file is too large — please keep each file under {max_bytes // (1024 * 1024)}MB.",
            )
        chunks.append(chunk)
    return b"".join(chunks)


def _save_capped(src_file, dest_path: str, max_bytes: int = MAX_UPLOAD_BYTES):
    """Like shutil.copyfileobj, but aborts (and cleans up the partial file) if the
    source exceeds max_bytes instead of writing an unbounded amount to disk."""
    total = 0
    with open(dest_path, "wb") as out:
        while True:
            chunk = src_file.read(1024 * 1024)
            if not chunk:
                break
            total += len(chunk)
            if total > max_bytes:
                out.close()
                os.remove(dest_path)
                raise HTTPException(
                    status_code=400,
                    detail=f"That file is too large — please keep each file under {max_bytes // (1024 * 1024)}MB.",
                )
            out.write(chunk)


def _find_soffice():
    """Locates a LibreOffice headless binary for PDF conversion. Returns None if it
    isn't installed -- the PDF download route turns that into a clear 503 instead of
    crashing, since LibreOffice isn't bundled and isn't guaranteed to be present on
    every host this ever runs on."""
    found = shutil.which("soffice") or shutil.which("soffice.exe")
    if found:
        return found
    for candidate in (
        r"C:\Program Files\LibreOffice\program\soffice.exe",
        r"C:\Program Files (x86)\LibreOffice\program\soffice.exe",
    ):
        if os.path.exists(candidate):
            return candidate
    return None


@asynccontextmanager
async def lifespan(app: FastAPI):
    db.init_db()
    if IS_PRODUCTION:
        # Only the real host needs this -- its disk is ephemeral, so it pulls
        # teacher-uploaded icons back down from Storage after every redeploy. A local
        # dev server's disk isn't wiped between runs, and pulling real teachers' live
        # uploads onto a developer's own machine every time they start the server isn't
        # something local dev should ever do.
        sync_custom_icons_from_storage()
    yield


app = FastAPI(title="Question Paper Tool", lifespan=lifespan)


IS_PRODUCTION = os.environ.get("QP_ENV") == "production"


@app.middleware("http")
async def _security_headers(request: Request, call_next):
    """A handful of cheap, safe response headers nothing here was setting before --
    found during a security audit. Doesn't include a Content-Security-Policy: getting
    one right for the actual resources this app loads (Google Fonts, inline scripts
    throughout) needs more careful tuning than a quick pass justifies; a wrong CSP
    breaks the app rather than just being a missed hardening opportunity."""
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    if IS_PRODUCTION:
        response.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"
    return response


def _set_session_cookie(response: Response, token: str):
    # `secure=True` only in production (QP_ENV=production, set on the real host) -- local
    # dev still runs over plain http://localhost, and a browser silently refuses to store
    # a `Secure` cookie over a non-HTTPS connection, which would break login locally if
    # this were always on. Shipping a login cookie over plain HTTP to the public internet
    # is a real credential-theft risk, so it must be on wherever this is actually hosted.
    response.set_cookie(
        auth.SESSION_COOKIE, token, httponly=True, samesite="lax", secure=IS_PRODUCTION,
        max_age=auth.SESSION_DAYS * 24 * 3600,
    )


def _user_public(row) -> dict:
    return {
        "id": row["id"], "email": row["email"], "display_name": row["display_name"],
        "school_id": row["school_id"], "role": row["role"],
    }


# ---------------------------------------------------------------------------
# Auth
# ---------------------------------------------------------------------------

class SignupRequest(BaseModel):
    mode: str  # "create" | "join"
    email: str
    password: str
    display_name: str = ""
    school_name: str | None = None   # required for mode="create"
    school_id: int | None = None     # required for mode="join"


class LoginRequest(BaseModel):
    email: str
    password: str


@app.get("/api/schools")
def list_schools():
    """Powers the signup page's school dropdown — no join code needed, the teacher just
    picks their school by name (or "Other" to create a new one)."""
    conn = db.get_db()
    try:
        rows = conn.execute("SELECT id, school_name FROM schools ORDER BY school_name").fetchall()
    finally:
        conn.close()
    return [{"id": r["id"], "school_name": r["school_name"]} for r in rows]


@app.post("/api/auth/signup")
def signup(body: SignupRequest, response: Response):
    if not body.email or "@" not in body.email:
        raise HTTPException(status_code=400, detail="A valid email is required.")
    if len(body.password) < 8:
        raise HTTPException(status_code=400, detail="Password must be at least 8 characters.")

    conn = db.get_db()
    try:
        existing = conn.execute(
            "SELECT id FROM users WHERE LOWER(email) = LOWER(?)", (body.email,)
        ).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="An account with that email already exists.")

        existing_school = None
        if body.mode == "create":
            if not body.school_name:
                raise HTTPException(status_code=400, detail="school_name is required to create a school.")
            school_name = body.school_name.strip().upper()
            if not school_name:
                raise HTTPException(status_code=400, detail="school_name is required to create a school.")
            # A case-insensitive match means this "new" school is really one that already
            # exists (e.g. the dropdown has "JOHNSON KIDS SCHOOL" but someone typed "johnson
            # kids school" into "Other" instead of picking it) -- join that one instead of
            # creating a duplicate with a different slug.
            existing_school = conn.execute(
                "SELECT id FROM schools WHERE LOWER(school_name) = LOWER(?)", (school_name,)
            ).fetchone()
            if existing_school:
                school_id = existing_school["id"]
                role = "teacher"
            else:
                slug = re.sub(r"[^a-z0-9]+", "-", school_name.lower()).strip("-") or "school"
                cur = conn.execute(
                    "INSERT INTO schools (slug, school_name, logo_path, created_by) VALUES (?,?,?,NULL)",
                    (f"{slug}-{uuid.uuid4().hex[:6]}", school_name, ""),
                )
                school_id = cur.lastrowid
                role = "admin"
        elif body.mode == "join":
            if not body.school_id:
                raise HTTPException(status_code=400, detail="school_id is required to join a school.")
            school = conn.execute("SELECT id FROM schools WHERE id = ?", (body.school_id,)).fetchone()
            if school is None:
                raise HTTPException(status_code=404, detail="No school found with that id.")
            school_id = school["id"]
            role = "teacher"
        else:
            raise HTTPException(status_code=400, detail="mode must be 'create' or 'join'.")

        cur = conn.execute(
            "INSERT INTO users (email, password_hash, display_name, school_id, role) VALUES (?,?,?,?,?)",
            (body.email, auth.hash_password(body.password), body.display_name or body.email, school_id, role),
        )
        user_id = cur.lastrowid
        if body.mode == "create" and not existing_school:
            conn.execute("UPDATE schools SET created_by = ? WHERE id = ?", (user_id, school_id))

        token = auth.new_session_token()
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at) VALUES (?,?,?)",
            (token, user_id, auth.session_expiry_iso()),
        )
        conn.commit()
        user_row = conn.execute("SELECT * FROM users WHERE id = ?", (user_id,)).fetchone()
    finally:
        conn.close()

    _set_session_cookie(response, token)
    return _user_public(user_row)


@app.post("/api/auth/login")
def login(body: LoginRequest, response: Response):
    conn = db.get_db()
    try:
        user_row = conn.execute("SELECT * FROM users WHERE LOWER(email) = LOWER(?)", (body.email,)).fetchone()
        if user_row is None or not user_row["password_hash"] or not auth.verify_password(
            body.password, user_row["password_hash"]
        ):
            raise HTTPException(status_code=401, detail="Incorrect email or password.")

        token = auth.new_session_token()
        conn.execute(
            "INSERT INTO sessions (token, user_id, expires_at) VALUES (?,?,?)",
            (token, user_row["id"], auth.session_expiry_iso()),
        )
        conn.commit()
    finally:
        conn.close()

    _set_session_cookie(response, token)
    return _user_public(user_row)


@app.post("/api/auth/logout")
def logout(request: Request, response: Response):
    token = request.cookies.get(auth.SESSION_COOKIE)
    if token:
        conn = db.get_db()
        try:
            conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
            conn.commit()
        finally:
            conn.close()
    response.delete_cookie(auth.SESSION_COOKIE)
    return {"ok": True}


@app.get("/api/auth/me")
def me(request: Request):
    conn = db.get_db()
    try:
        user_row = auth.get_current_user(conn, request)
    finally:
        conn.close()
    if user_row is None:
        raise HTTPException(status_code=401, detail="Not signed in.")
    return _user_public(user_row)


# ---------------------------------------------------------------------------
# Papers
# ---------------------------------------------------------------------------

@app.get("/api/icons/lookup")
def icon_lookup(term: str):
    """Powers the review editor's live icon preview — lets a teacher see immediately
    whether a typed term (named_picture / picture_fill_blank) resolves to a real icon,
    instead of only finding out at generate time."""
    path = lookup_icon(term)
    if path is None:
        return {"found": False, "preview_url": None}
    return {"found": True, "preview_url": f"/icon-assets/{os.path.basename(path)}"}


@app.post("/api/icons")
async def upload_icon(request: Request, term: str = Form(...), file: UploadFile = File(...)):
    """Lets a teacher contribute a missing icon straight from the review editor instead
    of leaving a permanent blank placeholder -- the incremental icon library (see
    diagrams.py) only grows when a real paper actually needs a term it doesn't have yet.
    Requires login (same loose trust model as the rest of the school-sharing design)."""
    term = term.strip()
    if not term:
        raise HTTPException(status_code=400, detail="Missing a term for this icon.")
    if not (file.content_type or "").startswith("image/"):
        raise HTTPException(status_code=400, detail="Icon must be an image file.")

    conn = db.get_db()
    try:
        current_user = auth.get_current_user(conn, request)
    finally:
        conn.close()
    if current_user is None:
        raise HTTPException(status_code=401, detail="Sign in to add an icon.")

    try:
        image = Image.open(io.BytesIO(await _capped_read(file))).convert("RGBA")
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(status_code=400, detail="That doesn't look like a valid image.")

    image.thumbnail((512, 512))
    slug = re.sub(r"[^a-z0-9]+", "_", term.lower()).strip("_") or "icon"
    filename = f"user_{slug}_{uuid.uuid4().hex[:8]}.png"
    image.save(os.path.join(ICONS_DIR, filename), "PNG")

    register_icon(term, filename)
    return {"term": term, "preview_url": f"/icon-assets/{filename}"}


def _iso_utc(ts):
    """SQLite's datetime('now') stores UTC but with no timezone marker (e.g.
    "2026-10-15 13:35:34") -- sent to the browser as-is, JS's `new Date(...)` parses that
    as LOCAL time instead of UTC, silently shifting every relative timestamp ("X ago") by
    the viewer's own UTC offset. Make it an unambiguous UTC ISO string before it leaves
    the server."""
    if not ts:
        return ts
    return ts.replace(" ", "T") + "Z"


@app.get("/api/papers")
def list_papers(request: Request):
    conn = db.get_db()
    try:
        current_user = auth.get_current_user(conn, request)
        if current_user is None:
            raise HTTPException(status_code=401, detail="Sign in to see your papers.")
        rows = conn.execute(
            "SELECT id, status, class_name, subject, assessment_title, marks_total, "
            "generated_docx_path, created_at, updated_at FROM papers "
            "WHERE created_by_user_id = ? ORDER BY updated_at DESC",
            (current_user["id"],),
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "id": r["id"],
            "status": r["status"],
            "class_name": r["class_name"],
            "subject": r["subject"],
            "assessment_title": r["assessment_title"],
            "marks_total": r["marks_total"],
            "download_url": f"/api/download/{r['id']}.docx" if r["generated_docx_path"] else None,
            "created_at": _iso_utc(r["created_at"]),
            "updated_at": _iso_utc(r["updated_at"]),
        }
        for r in rows
    ]


@app.get("/api/papers/{paper_id}")
def get_paper(paper_id: str, request: Request):
    """Loads a past paper's full saved state back into the New Paper flow -- the
    'Resume'/'Edit' button in My Papers. edited_json (the teacher's own review edits)
    wins over extraction_json (the raw, as-read-from-photos version) whenever it's been
    saved, i.e. once the teacher has reached Preview/Generate at least once before."""
    conn = db.get_db()
    try:
        current_user = auth.get_current_user(conn, request)
        if current_user is None:
            raise HTTPException(status_code=401, detail="Sign in to view this paper.")
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
    finally:
        conn.close()
    # 404, not 403, on a mismatched owner — same reasoning as /api/generate: don't leak
    # whether a given paper id exists to someone who doesn't own it.
    if row is None or row["created_by_user_id"] != current_user["id"]:
        raise HTTPException(status_code=404, detail="Unknown paper.")
    return {
        "id": row["id"],
        "status": row["status"],
        "model_paper_id": row["model_paper_id"],
        "class_name": row["class_name"],
        "subject": row["subject"],
        "assessment_title": row["assessment_title"],
        "marks_total": row["marks_total"],
        "extraction": json.loads(row["edited_json"] or row["extraction_json"]),
    }


@app.delete("/api/papers/{paper_id}")
def delete_paper(paper_id: str, request: Request):
    """Deletes a paper permanently -- the "Delete" action in My Papers. Removes any
    generated .docx/.pdf from Storage immediately rather than waiting for the next
    startup's orphan sweep, since a teacher who just asked to delete something expects
    it gone now, not "eventually". upload_dir cleanup is for papers migrated from before
    uploaded photos became purely transient (see /api/upload) -- harmless no-op for any
    paper generated since then, since nothing persists there anymore."""
    conn = db.get_db()
    try:
        current_user = auth.get_current_user(conn, request)
        if current_user is None:
            raise HTTPException(status_code=401, detail="Sign in to delete this paper.")
        row = conn.execute("SELECT * FROM papers WHERE id = ?", (paper_id,)).fetchone()
        if row is None or row["created_by_user_id"] != current_user["id"]:
            raise HTTPException(status_code=404, detail="Unknown paper.")
        conn.execute("DELETE FROM papers WHERE id = ?", (paper_id,))
        conn.commit()
    finally:
        conn.close()

    if row["upload_dir"] and os.path.exists(row["upload_dir"]):
        shutil.rmtree(row["upload_dir"], ignore_errors=True)
    for storage_path in (f"generated/{paper_id}.docx", f"generated/{paper_id}.pdf"):
        try:
            storage.delete(storage_path)
        except Exception:
            pass  # nothing to delete, or it's already gone -- not worth failing the request over

    return {"ok": True}


@app.get("/api/templates")
def list_templates():
    conn = db.get_db()
    try:
        rows = conn.execute(
            "SELECT mp.id, mp.name, mp.pattern, mp.assessment_title, mp.marks_total, "
            "mp.numbering_style, mp.section_label_style, mp.numbering_scope, mp.marks_granularity, "
            "s.id as school_id, s.school_name, s.logo_path, s.header_logo_position FROM model_papers mp "
            "JOIN schools s ON s.id = mp.school_id ORDER BY s.school_name, mp.name"
        ).fetchall()
    finally:
        conn.close()
    return [
        {
            "id": r["id"],
            "model_paper_name": r["name"],
            "pattern": r["pattern"],
            "school_id": r["school_id"],
            "school_name": r["school_name"],
            "default_assessment_title": r["assessment_title"] or "",
            "default_marks_total": r["marks_total"] or 50,
            "has_logo": bool(r["logo_path"]),
            "logo_position": r["header_logo_position"] or "left",
            # Only meaningful for editing an existing model paper (see Account's Edit
            # button) -- not used by the upload-template dropdown itself.
            "numbering_style": r["numbering_style"] or "roman",
            "section_label_style": r["section_label_style"] or "roman",
            "numbering_scope": r["numbering_scope"] or "per_section",
            "marks_granularity": r["marks_granularity"] or "per_section",
        }
        for r in rows
    ]


def _is_local_logo_path(logo_path: str) -> bool:
    # Pre-migrated school logos (templates/*.jpeg) are git-committed static assets,
    # shipped with the code same as the icon library -- read straight off local disk.
    # Anything else is a teacher-uploaded logo, which needs real persistence (Render's
    # disk doesn't survive a restart) -- those live in Supabase Storage instead, under
    # "logos/...".
    normalized = logo_path.replace("\\", "/")
    return normalized.startswith("templates/")


def _resolve_logo_source(logo_path: str):
    """Returns whatever paper_builder.py's add_picture() call can take directly -- a
    local path string for a git-committed template logo, or a BytesIO of the Storage
    object for a teacher-uploaded one (python-docx's add_picture() accepts either)."""
    if _is_local_logo_path(logo_path):
        return os.path.join(ROOT, logo_path)
    data = storage.download(logo_path)
    if data is None:
        raise HTTPException(status_code=500, detail="This school's logo is missing — try re-uploading it in Account.")
    return io.BytesIO(data)


@app.get("/api/schools/{school_id}/logo")
def get_school_logo(school_id: int):
    """Serves whichever logo schools.logo_path currently points to -- a git-committed
    templates/ file (read off disk) or a teacher-uploaded one (read from Storage)."""
    conn = db.get_db()
    try:
        row = conn.execute("SELECT logo_path FROM schools WHERE id = ?", (school_id,)).fetchone()
    finally:
        conn.close()
    if row is None or not row["logo_path"]:
        raise HTTPException(status_code=404, detail="No logo set for this school yet.")

    logo_path = row["logo_path"]
    if _is_local_logo_path(logo_path):
        abs_path = os.path.join(ROOT, logo_path)
        if not os.path.exists(abs_path):
            raise HTTPException(status_code=404, detail="Logo file is missing on disk.")
        return FileResponse(abs_path)

    data = storage.download(logo_path)
    if data is None:
        raise HTTPException(status_code=404, detail="Logo file is missing.")
    ext = os.path.splitext(logo_path)[1].lower()
    media_type = "image/png" if ext == ".png" else "image/jpeg"
    return Response(content=data, media_type=media_type)


@app.post("/api/schools/{school_id}/logo")
async def upload_school_logo(school_id: int, request: Request, file: UploadFile = File(...)):
    """Confirmed in the Review screen's "School logo" card: whichever logo is uploaded
    here is saved as that school's logo and reused automatically on every future paper --
    not re-asked each time. Requires login (same loose trust model as the rest of the
    school-sharing design: any signed-in teacher at a school can set its logo)."""
    ext = os.path.splitext(file.filename or "")[1].lower()
    if ext not in (".png", ".jpg", ".jpeg"):
        raise HTTPException(status_code=400, detail="Logo must be a PNG or JPEG image.")

    conn = db.get_db()
    try:
        current_user = auth.get_current_user(conn, request)
        if current_user is None:
            raise HTTPException(status_code=401, detail="Sign in to set a school's logo.")
        school = conn.execute("SELECT id FROM schools WHERE id = ?", (school_id,)).fetchone()
        if school is None:
            raise HTTPException(status_code=404, detail="Unknown school.")

        fname = f"{school_id}_{uuid.uuid4().hex[:8]}{ext}"
        storage_path = f"logos/{fname}"
        content_type = "image/png" if ext == ".png" else "image/jpeg"
        storage.upload(storage_path, await _capped_read(file), content_type=content_type)

        conn.execute("UPDATE schools SET logo_path = ? WHERE id = ?", (storage_path, school_id))
        conn.commit()
    finally:
        conn.close()
    return {"ok": True}


class ModelPaperRequest(BaseModel):
    name: str
    assessment_title: str = ""
    marks_total: int = 50
    numbering_style: str = "roman"        # "roman" | "arabic" | "none"
    section_label_style: str = "roman"    # "roman" | "letter" | "arabic"
    numbering_scope: str = "per_section"  # "per_section" | "continuous"
    marks_granularity: str = "per_section"  # "per_section" | "per_question"
    logo_position: str = "left"           # "left" | "center" | "right"


@app.post("/api/model_papers/analyze")
async def analyze_model_paper(request: Request, files: list[UploadFile] = File(...)):
    """Lets a teacher upload a sample of their school's own model paper (photos and/or a
    PDF) instead of picking an abstract pattern from a dropdown -- Gemini reads its
    STRUCTURAL format only (section labels, numbering scope, marks granularity), not
    content, and the result is shown back to the teacher to review/correct before saving
    as a template (same "AI drafts, human confirms" rule as every other extraction in this
    app). Does not persist the uploaded files -- analyzed in memory and discarded."""
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(status_code=400, detail="GEMINI_API_KEY is not set. See README.md for how to get one.")
    if len(files) > MAX_PHOTOS:
        raise HTTPException(status_code=400, detail=f"Upload at most {MAX_PHOTOS} photos at a time.")
    conn = db.get_db()
    try:
        current_user = auth.get_current_user(conn, request)
        if current_user is None:
            raise HTTPException(status_code=401, detail="Sign in to add a model paper.")
        rate_limit.enforce(conn, current_user["id"], request.client.host)
    finally:
        conn.close()

    file_data = []
    for f in files:
        content_type = f.content_type or ""
        if content_type != "application/pdf" and not content_type.startswith("image/"):
            raise HTTPException(status_code=400, detail=f"Unsupported file type: {f.filename}. Upload photos or a PDF.")
        file_data.append((await _capped_read(f), content_type if content_type == "application/pdf" else "image/jpeg"))

    try:
        result = extract_pattern(file_data)
    except Exception as e:
        # Broad on purpose: a Gemini API error, a malformed response, or anything else
        # here should still come back as a clean JSON error the frontend can show --
        # letting it propagate as a raw 500 (Starlette's default error page is plain
        # text, not JSON) is exactly what produced the unhelpful "Something went wrong"
        # a real multi-photo upload just hit. Logged server-side for diagnosis too.
        print(f"[model_papers/analyze] {type(e).__name__}: {e}")
        raise HTTPException(status_code=502, detail=f"Couldn't analyze that file: {e}")

    conn = db.get_db()
    try:
        rate_limit.log(conn, current_user["id"], request.client.host, "model_papers/analyze")
    finally:
        conn.close()
    return result


@app.post("/api/model_papers")
def create_model_paper(body: ModelPaperRequest, request: Request):
    """Lets a signed-in teacher add a model paper for their own school -- the confirmed
    "schools can add further custom model papers on top of the 3 presets" design.
    section_label_style/numbering_scope/marks_granularity come from /api/model_papers/analyze
    (reviewed/corrected by the teacher), not a manual classroom/board pick. `pattern` is
    derived here purely as a label for the schema's existing CHECK constraint -- it
    doesn't drive rendering differently yet (see the plan: that engineering is separate,
    still pending). A paper matching the plain defaults (roman/per_section/per_section)
    is labeled 'classroom'; anything else is labeled 'board'."""
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Give this model paper a name.")
    if body.numbering_style not in ("roman", "arabic", "none"):
        raise HTTPException(status_code=400, detail="numbering_style must be 'roman', 'arabic', or 'none'.")
    if body.section_label_style not in ("roman", "letter", "arabic"):
        raise HTTPException(status_code=400, detail="section_label_style must be 'roman', 'letter', or 'arabic'.")
    if body.numbering_scope not in ("per_section", "continuous"):
        raise HTTPException(status_code=400, detail="numbering_scope must be 'per_section' or 'continuous'.")
    if body.marks_granularity not in ("per_section", "per_question"):
        raise HTTPException(status_code=400, detail="marks_granularity must be 'per_section' or 'per_question'.")
    if body.logo_position not in ("left", "center", "right"):
        raise HTTPException(status_code=400, detail="logo_position must be 'left', 'center', or 'right'.")

    is_default_combo = (
        body.section_label_style == "roman"
        and body.numbering_scope == "per_section"
        and body.marks_granularity == "per_section"
    )
    pattern = "classroom" if is_default_combo else "board"

    conn = db.get_db()
    try:
        current_user = auth.get_current_user(conn, request)
        if current_user is None:
            raise HTTPException(status_code=401, detail="Sign in to add a model paper.")

        existing = conn.execute(
            "SELECT id FROM model_papers WHERE school_id = ? AND name = ?",
            (current_user["school_id"], body.name.strip()),
        ).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="A model paper with that name already exists for your school.")

        cur = conn.execute(
            "INSERT INTO model_papers (school_id, name, assessment_title, marks_total, "
            "numbering_style, pattern, section_label_style, numbering_scope, marks_granularity, "
            "is_default, created_by) VALUES (?,?,?,?,?,?,?,?,?,0,?)",
            (current_user["school_id"], body.name.strip(), body.assessment_title.strip(),
             body.marks_total, body.numbering_style, pattern,
             body.section_label_style, body.numbering_scope, body.marks_granularity,
             current_user["id"]),
        )
        # Logo placement is a school-wide letterhead convention (same table the logo
        # file itself lives in), not a per-model-paper setting -- every model paper at
        # one school shares one header layout in practice.
        conn.execute(
            "UPDATE schools SET header_logo_position = ? WHERE id = ?",
            (body.logo_position, current_user["school_id"]),
        )
        conn.commit()
        new_id = cur.lastrowid
    finally:
        conn.close()
    return {"id": new_id}


@app.put("/api/model_papers/{model_paper_id}")
def update_model_paper(model_paper_id: int, body: ModelPaperRequest, request: Request):
    """Edits an existing model paper in place -- a teacher who picked the wrong format
    knob (or just made a typo) when first setting one up needs a way back in, not just a
    one-shot "Add a model paper" that's never editable again. Same validation as create;
    the only real differences are an ownership check instead of an insert, and the
    duplicate-name check excludes this row itself (renaming to the same name it already
    has isn't a conflict)."""
    if not body.name.strip():
        raise HTTPException(status_code=400, detail="Give this model paper a name.")
    if body.numbering_style not in ("roman", "arabic", "none"):
        raise HTTPException(status_code=400, detail="numbering_style must be 'roman', 'arabic', or 'none'.")
    if body.section_label_style not in ("roman", "letter", "arabic"):
        raise HTTPException(status_code=400, detail="section_label_style must be 'roman', 'letter', or 'arabic'.")
    if body.numbering_scope not in ("per_section", "continuous"):
        raise HTTPException(status_code=400, detail="numbering_scope must be 'per_section' or 'continuous'.")
    if body.marks_granularity not in ("per_section", "per_question"):
        raise HTTPException(status_code=400, detail="marks_granularity must be 'per_section' or 'per_question'.")
    if body.logo_position not in ("left", "center", "right"):
        raise HTTPException(status_code=400, detail="logo_position must be 'left', 'center', or 'right'.")

    is_default_combo = (
        body.section_label_style == "roman"
        and body.numbering_scope == "per_section"
        and body.marks_granularity == "per_section"
    )
    pattern = "classroom" if is_default_combo else "board"

    conn = db.get_db()
    try:
        current_user = auth.get_current_user(conn, request)
        if current_user is None:
            raise HTTPException(status_code=401, detail="Sign in to edit a model paper.")

        row = conn.execute("SELECT school_id FROM model_papers WHERE id = ?", (model_paper_id,)).fetchone()
        # 404, not 403, on a mismatched school -- same reasoning as papers/generate: don't
        # leak whether a given model paper id exists to someone outside that school.
        if row is None or row["school_id"] != current_user["school_id"]:
            raise HTTPException(status_code=404, detail="Unknown model paper.")

        existing = conn.execute(
            "SELECT id FROM model_papers WHERE school_id = ? AND name = ? AND id != ?",
            (current_user["school_id"], body.name.strip(), model_paper_id),
        ).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="A model paper with that name already exists for your school.")

        conn.execute(
            "UPDATE model_papers SET name=?, assessment_title=?, marks_total=?, numbering_style=?, "
            "pattern=?, section_label_style=?, numbering_scope=?, marks_granularity=? WHERE id=?",
            (body.name.strip(), body.assessment_title.strip(), body.marks_total, body.numbering_style,
             pattern, body.section_label_style, body.numbering_scope, body.marks_granularity, model_paper_id),
        )
        conn.execute(
            "UPDATE schools SET header_logo_position = ? WHERE id = ?",
            (body.logo_position, current_user["school_id"]),
        )
        conn.commit()
    finally:
        conn.close()
    return {"id": model_paper_id}


@app.post("/api/upload")
async def upload(request: Request, template_name: str = Form(...), files: list[UploadFile] = File(...)):
    if not os.environ.get("GEMINI_API_KEY"):
        raise HTTPException(
            status_code=400,
            detail="GEMINI_API_KEY is not set. See README.md for how to get one.",
        )
    if len(files) > MAX_PHOTOS:
        raise HTTPException(status_code=400, detail=f"Upload at most {MAX_PHOTOS} photos at a time.")
    try:
        model_paper_id = int(template_name)
    except ValueError:
        raise HTTPException(status_code=400, detail=f"Unknown template: {template_name}")

    conn = db.get_db()
    try:
        model_paper = conn.execute(
            "SELECT id, school_id, section_label_style, marks_granularity FROM model_papers WHERE id = ?",
            (model_paper_id,),
        ).fetchone()
        if model_paper is None:
            raise HTTPException(status_code=400, detail=f"Unknown template: {template_name}")
        current_user = auth.get_current_user(conn, request)  # optional — guests may upload
        rate_limit.enforce(conn, current_user["id"] if current_user else None, request.client.host)

        paper_id = uuid.uuid4().hex

        # The uploaded photos are only ever needed transiently, for this one extraction
        # call -- nothing re-reads them afterward (see the papers.upload_dir column's
        # only other uses: a cleanup sweep and a delete-paper handler, neither of which
        # reads photo content). A real temp dir, cleaned up here regardless of outcome,
        # means there's nothing to persist to Storage for these at all.
        with tempfile.TemporaryDirectory() as session_dir:
            image_paths = []
            for f in files:
                dest = os.path.join(session_dir, f.filename)
                _save_capped(f.file, dest)
                image_paths.append(dest)

            try:
                result = extract_paper(
                    image_paths,
                    section_label_style=model_paper["section_label_style"] or "roman",
                    marks_granularity=model_paper["marks_granularity"] or "per_section",
                )
            except Exception as e:
                # Same reasoning as /api/model_papers/analyze: an unhandled exception
                # here (confirmed to happen for real -- a transient Gemini 503 "high
                # demand" error reproduced directly) becomes a raw, non-JSON 500 that the
                # frontend can only show as "Something went wrong". Return a clean
                # message instead.
                print(f"[upload] {type(e).__name__}: {e}")
                raise HTTPException(status_code=502, detail=f"Couldn't read these photos right now: {e}")

        rate_limit.log(conn, current_user["id"] if current_user else None, request.client.host, "upload")

        conn.execute(
            "INSERT INTO papers (id, school_id, model_paper_id, created_by_user_id, status, "
            "extraction_json, upload_dir) VALUES (?,?,?,?,'uploaded',?,?)",
            (paper_id, model_paper["school_id"], model_paper["id"],
             current_user["id"] if current_user else None,
             json.dumps(result.raw_json), None),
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
    request: Request,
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
        current_user = auth.get_current_user(conn, request)
        if current_user is None:
            raise HTTPException(status_code=401, detail="Sign in to generate and download a document.")

        paper_row = conn.execute("SELECT * FROM papers WHERE id = ?", (session_id,)).fetchone()
        if paper_row is None:
            raise HTTPException(status_code=404, detail="Unknown session — please re-upload.")
        # A guest-uploaded paper (created_by_user_id NULL) is claimed by whoever signs in
        # to generate it; an already-claimed paper must belong to this same user.
        if paper_row["created_by_user_id"] is not None and paper_row["created_by_user_id"] != current_user["id"]:
            raise HTTPException(status_code=404, detail="Unknown session — please re-upload.")

        model_paper = conn.execute(
            "SELECT mp.id, mp.numbering_scope, s.school_name, s.logo_path, s.header_logo_position "
            "FROM model_papers mp JOIN schools s ON s.id = mp.school_id WHERE mp.id = ?", (model_paper_id,)
        ).fetchone()
        if model_paper is None:
            raise HTTPException(status_code=400, detail=f"Unknown template: {template_name}")

        extraction_json = json.loads(edited_extraction)
        tpl_cfg = {
            "school_name": model_paper["school_name"],
            "logo_path": model_paper["logo_path"],
            "logo_position": model_paper["header_logo_position"],
            "numbering_scope": model_paper["numbering_scope"],
        }

        paper, missing_icons = assemble_paper(
            extraction_json, tpl_cfg, class_name=class_name, subject=subject,
            assessment_title=assessment_title, marks_total=marks_total,
            logo_abs_path=_resolve_logo_source(model_paper["logo_path"]),
        )

        out_name = f"{session_id}.docx"
        storage_path = f"generated/{out_name}"
        buf = io.BytesIO()
        PaperBuilder(paper).build(buf)
        buf.seek(0)
        storage.upload(
            storage_path, buf.read(),
            content_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
        )

        conn.execute(
            "UPDATE papers SET status='generated', edited_json=?, class_name=?, subject=?, "
            "assessment_title=?, marks_total=?, model_paper_id=?, generated_docx_path=?, "
            "missing_icons_json=?, created_by_user_id=?, updated_at=datetime('now') WHERE id=?",
            (json.dumps(extraction_json), class_name, subject, assessment_title, marks_total,
             model_paper["id"], storage_path, json.dumps(missing_icons), current_user["id"], session_id),
        )
        conn.commit()
    finally:
        conn.close()

    return JSONResponse({
        "download_url": f"/api/download/{out_name}",
        "missing_icons": [{"section": r, "term": t} for r, t in missing_icons],
    })


@app.get("/api/download/{filename}")
def download(filename: str, request: Request):
    fmt = "pdf" if filename.endswith(".pdf") else "docx"
    paper_id = filename[:-4] if fmt == "pdf" else filename[:-5] if filename.endswith(".docx") else filename

    conn = db.get_db()
    try:
        current_user = auth.get_current_user(conn, request)
        if current_user is None:
            raise HTTPException(status_code=401, detail="Sign in to download this document.")
        paper_row = conn.execute(
            "SELECT generated_docx_path, created_by_user_id FROM papers WHERE id = ?", (paper_id,)
        ).fetchone()
    finally:
        conn.close()

    # Same 404 whether the paper doesn't exist or just isn't this user's — don't leak
    # which one it is.
    if paper_row is None or paper_row["created_by_user_id"] != current_user["id"]:
        raise HTTPException(status_code=404, detail="File not found")

    docx_path = paper_row["generated_docx_path"] or f"generated/{paper_id}.docx"
    docx_bytes = storage.download(docx_path)
    if docx_bytes is None:
        raise HTTPException(status_code=404, detail="File not found")

    if fmt == "docx":
        return Response(
            content=docx_bytes,
            media_type="application/vnd.openxmlformats-officedocument.wordprocessingml.document",
            headers={"Content-Disposition": 'attachment; filename="question_paper.docx"'},
        )

    # fmt == "pdf" — convert on first request, then reuse the cached copy in Storage.
    pdf_storage_path = f"generated/{paper_id}.pdf"
    pdf_bytes = storage.download(pdf_storage_path)
    if pdf_bytes is None:
        soffice = _find_soffice()
        if soffice is None:
            raise HTTPException(
                status_code=503,
                detail="PDF export isn't set up on this server yet (LibreOffice isn't installed). "
                       "Use the .docx download instead for now.",
            )
        # LibreOffice needs a real file to convert, not bytes in memory -- a temp
        # directory that's cleaned up automatically regardless of how this exits.
        with tempfile.TemporaryDirectory() as tmp_dir:
            tmp_docx = os.path.join(tmp_dir, f"{paper_id}.docx")
            with open(tmp_docx, "wb") as f:
                f.write(docx_bytes)
            try:
                subprocess.run(
                    [soffice, "--headless", "--convert-to", "pdf", "--outdir", tmp_dir, tmp_docx],
                    check=True, timeout=60, capture_output=True,
                )
            except (subprocess.CalledProcessError, subprocess.TimeoutExpired):
                raise HTTPException(status_code=500, detail="PDF conversion failed. Try the .docx download instead.")
            tmp_pdf = os.path.join(tmp_dir, f"{paper_id}.pdf")
            if not os.path.exists(tmp_pdf):
                raise HTTPException(status_code=500, detail="PDF conversion failed. Try the .docx download instead.")
            with open(tmp_pdf, "rb") as f:
                pdf_bytes = f.read()
        storage.upload(pdf_storage_path, pdf_bytes, content_type="application/pdf")

    return Response(
        content=pdf_bytes, media_type="application/pdf",
        headers={"Content-Disposition": 'attachment; filename="question_paper.pdf"'},
    )


app.mount("/icon-assets", StaticFiles(directory=os.path.join(HERE, "icons")), name="icon-assets")
app.mount("/", StaticFiles(directory=os.path.join(ROOT, "frontend"), html=True), name="frontend")
