"""
Integration tests for the HTTP/session layer added in Phase 1b — the most
security-sensitive code in the project, and (before this file) the only part of it with
zero test coverage. Runs against a real FastAPI app via TestClient, not internal
functions directly, so it actually exercises the cookie/session plumbing.

Covers: signup (join-by-code), login, guest upload, generate requires login, a second
account cannot download the first account's paper, and a guest-uploaded paper gets
claimed by whoever logs in to generate it.
"""
import io
import json
import os
import uuid
from unittest.mock import patch

# Point at a throwaway Postgres schema before anything imports db.py / app.py -- the
# Postgres equivalent of the old throwaway-SQLite-file trick (QP_DB_PATH), since there's
# no disposable file to point at on a shared hosted database anymore. The schema name is
# built from hex only, so string-interpolating it into DDL in db.py is safe.
_TEST_SCHEMA = f"test_{uuid.uuid4().hex[:12]}"
os.environ["QP_DB_SCHEMA"] = _TEST_SCHEMA
os.environ.setdefault("GEMINI_API_KEY", "test-key-not-real")

import psycopg2  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402

import db  # noqa: E402
from app import app  # noqa: E402
from extraction import ExtractionResult  # noqa: E402

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
# Relative to ROOT, matching the real convention production schools actually use
# (confirmed against the live data) -- app.py's _is_local_logo_path() checks for exactly
# this "templates/" prefix to decide a logo is a git-committed asset, not a Storage path.
REAL_LOGO = "templates/johnson_kids_school_logo.jpeg"

FAKE_EXTRACTION = {
    "class_name": "3", "subject": "English",
    "sections": [
        {"roman": "I", "title": "Say the answer:", "marks": "2M",
         "needs_review": False, "review_note": None, "kind": "plain",
         "items": ["1. What is your name?"]},
    ],
}


def _seed_school():
    db.init_db()
    conn = db.get_db()
    cur = conn.execute(
        "INSERT INTO schools (slug, school_name, logo_path) VALUES (?,?,?)",
        ("test-school", "Test School", REAL_LOGO),
    )
    school_id = cur.lastrowid
    cur = conn.execute(
        "INSERT INTO model_papers (school_id, name, assessment_title, marks_total, "
        "numbering_style, pattern, is_default) VALUES (?,?,?,?, 'roman', 'classroom', 1)",
        (school_id, "Summative Assessment – 1", "Test Assessment", 50),
    )
    model_paper_id = cur.lastrowid
    conn.commit()
    conn.close()
    return school_id, model_paper_id


def _upload(client, model_paper_id):
    files = [("files", ("p1.jpg", io.BytesIO(b"fake-image-bytes"), "image/jpeg"))]
    with patch("app.extract_paper", return_value=ExtractionResult(
        raw_json=FAKE_EXTRACTION, needs_review_sections=[]
    )):
        resp = client.post("/api/upload", data={"template_name": str(model_paper_id)}, files=files)
    assert resp.status_code == 200, resp.text
    return resp.json()["session_id"]


def _generate(client, session_id, model_paper_id):
    return client.post("/api/generate", data={
        "session_id": session_id,
        "template_name": str(model_paper_id),
        "class_name": "3", "subject": "English",
        "assessment_title": "Test Assessment", "marks_total": 50,
        "edited_extraction": json.dumps(FAKE_EXTRACTION),
    })


def _cleanup_paper_files(*paper_ids):
    import storage
    for pid in paper_ids:
        for ext in ("docx", "pdf"):
            try:
                storage.delete(f"generated/{pid}.{ext}")
            except Exception:
                pass


def main():
    school_id, model_paper_id = _seed_school()
    created_paper_ids = []

    client1 = TestClient(app)
    client2 = TestClient(app)
    guest = TestClient(app)

    # signup by picking the school from the dropdown (no join code)
    r = client1.post("/api/auth/signup", json={
        "mode": "join", "school_id": school_id,
        "email": "teacher1@example.com", "password": "correct horse 1",
        "display_name": "Teacher One",
    })
    assert r.status_code == 200, r.text
    assert r.json()["school_id"] == school_id
    assert "session" in r.cookies

    r = client2.post("/api/auth/signup", json={
        "mode": "join", "school_id": school_id,
        "email": "teacher2@example.com", "password": "correct horse 2",
    })
    assert r.status_code == 200, r.text

    # duplicate email is rejected
    r = client1.post("/api/auth/signup", json={
        "mode": "join", "school_id": school_id,
        "email": "teacher1@example.com", "password": "whatever123",
    })
    assert r.status_code == 409

    # the school dropdown itself is public, no login needed
    r = guest.get("/api/schools")
    assert r.status_code == 200
    assert any(s["id"] == school_id for s in r.json())

    # /api/auth/me reflects the logged-in user, 401 for a guest
    assert client1.get("/api/auth/me").status_code == 200
    assert guest.get("/api/auth/me").status_code == 401

    # login works independently of signup's cookie
    r = client1.post("/api/auth/login", json={"email": "teacher1@example.com", "password": "correct horse 1"})
    assert r.status_code == 200, r.text
    r = client1.post("/api/auth/login", json={"email": "teacher1@example.com", "password": "wrong password"})
    assert r.status_code == 401

    # a guest can upload and review without an account
    guest_session_id = _upload(guest, model_paper_id)
    created_paper_ids.append(guest_session_id)
    # ...but generating/downloading requires signing in
    r = _generate(guest, guest_session_id, model_paper_id)
    assert r.status_code == 401, r.text

    # user1 uploads + generates their own paper
    session_id = _upload(client1, model_paper_id)
    created_paper_ids.append(session_id)
    r = _generate(client1, session_id, model_paper_id)
    assert r.status_code == 200, r.text
    download_url = r.json()["download_url"]

    # user1 can download it
    r = client1.get(download_url)
    assert r.status_code == 200
    assert r.headers["content-type"].startswith(
        "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    )

    # user2 CANNOT download user1's paper — the core ownership-isolation guarantee
    r = client2.get(download_url)
    assert r.status_code == 404, r.text

    # a guest-uploaded paper gets claimed by whoever logs in and generates it
    r = _generate(client1, guest_session_id, model_paper_id)
    assert r.status_code == 200, r.text
    claimed_download_url = r.json()["download_url"]
    assert client1.get(claimed_download_url).status_code == 200
    assert client2.get(claimed_download_url).status_code == 404

    # and once claimed by user1, user2 can't generate it either (ownership is sticky)
    r = _generate(client2, guest_session_id, model_paper_id)
    assert r.status_code == 404, r.text

    # logout clears the session — /api/auth/me now 401s
    r = client1.post("/api/auth/logout")
    assert r.status_code == 200
    assert client1.get("/api/auth/me").status_code == 401

    _cleanup_paper_files(*created_paper_ids)
    print("ALL PASSED")


if __name__ == "__main__":
    try:
        main()
    finally:
        raw = psycopg2.connect(db._database_url())
        try:
            cur = raw.cursor()
            cur.execute(f"DROP SCHEMA IF EXISTS {_TEST_SCHEMA} CASCADE")
            raw.commit()
        finally:
            raw.close()
