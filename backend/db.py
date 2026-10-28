"""
SQLite persistence layer. Plain stdlib sqlite3, no ORM — stays debuggable for a
small local deployment and migrates cleanly later. Open one connection per
request/call (never a shared global), since multiple teachers' browsers can hit
the server concurrently; WAL mode lets those overlap without blocking.

users/sessions exist structurally already (so the schema doesn't need another
migration when real auth lands) but nothing in app.py enforces login yet — see
the plan's Phase 1b.
"""

import glob
import os
import shutil
import sqlite3
import time

HERE = os.path.dirname(__file__)
# Overridable so tests can point at an isolated throwaway file instead of the real dev DB.
DB_PATH = os.environ.get("QP_DB_PATH", os.path.join(HERE, "questionpaper.db"))
BACKUP_DIR = os.path.join(HERE, "db_backups")

SCHEMA = """
CREATE TABLE IF NOT EXISTS schools (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    slug TEXT UNIQUE NOT NULL,
    school_name TEXT NOT NULL,
    logo_path TEXT NOT NULL,
    default_assessment_title TEXT,
    default_marks_total INTEGER,
    default_numbering_style TEXT CHECK(default_numbering_style IN ('roman','arabic','none')) DEFAULT 'roman',
    header_logo_position TEXT CHECK(header_logo_position IN ('left','center','right')) DEFAULT 'left',
    join_code TEXT UNIQUE,
    created_by INTEGER,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    email TEXT UNIQUE NOT NULL COLLATE NOCASE,
    password_hash TEXT,
    display_name TEXT,
    school_id INTEGER REFERENCES schools(id),
    role TEXT CHECK(role IN ('admin','teacher')) DEFAULT 'teacher',
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS model_papers (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    assessment_title TEXT,
    marks_total INTEGER,
    numbering_style TEXT CHECK(numbering_style IN ('roman','arabic','none')) DEFAULT 'roman',
    pattern TEXT CHECK(pattern IN ('classroom','board')) DEFAULT 'classroom',
    -- section_label_style/numbering_scope/marks_granularity only matter when
    -- pattern='board' (NULL otherwise) — see the plan's "Board Model pattern"
    section_label_style TEXT CHECK(section_label_style IN ('roman','letter')),
    numbering_scope TEXT CHECK(numbering_scope IN ('per_section','continuous')),
    marks_granularity TEXT CHECK(marks_granularity IN ('per_section','per_question')),
    is_default INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    UNIQUE(school_id, name)
);

CREATE TABLE IF NOT EXISTS papers (
    id TEXT PRIMARY KEY,
    school_id INTEGER NOT NULL REFERENCES schools(id),
    model_paper_id INTEGER REFERENCES model_papers(id),
    created_by_user_id INTEGER REFERENCES users(id),
    status TEXT CHECK(status IN ('uploaded','reviewed','generated')) DEFAULT 'uploaded',
    class_name TEXT,
    subject TEXT,
    assessment_title TEXT,
    marks_total INTEGER,
    extraction_json TEXT,
    edited_json TEXT,
    upload_dir TEXT,
    generated_docx_path TEXT,
    missing_icons_json TEXT,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    updated_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_papers_created_by ON papers(created_by_user_id);
CREATE INDEX IF NOT EXISTS idx_papers_school ON papers(school_id);

CREATE TABLE IF NOT EXISTS icons (
    term TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    uploaded_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (datetime('now')),
    expires_at TEXT NOT NULL
);

-- One row per successful Gemini-backed call (photo extraction, model-paper pattern
-- analysis) -- see rate_limit.py. user_id is set for a signed-in caller; NULL + an IP
-- for a guest upload, since uploading doesn't require an account.
CREATE TABLE IF NOT EXISTS generation_log (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER REFERENCES users(id),
    ip_address TEXT,
    endpoint TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS idx_generation_log_user ON generation_log(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_generation_log_ip ON generation_log(ip_address, created_at);
"""


def get_db() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA journal_mode=WAL")
    conn.execute("PRAGMA foreign_keys=ON")
    return conn


def init_db():
    conn = get_db()
    try:
        conn.executescript(SCHEMA)
        # CREATE TABLE IF NOT EXISTS doesn't retroactively add columns to an existing
        # table -- this covers a dev DB created before header_logo_position existed.
        # Safe to re-run: ALTER fails harmlessly (caught) if the column is already there.
        try:
            conn.execute("ALTER TABLE schools ADD COLUMN header_logo_position TEXT DEFAULT 'left'")
        except sqlite3.OperationalError:
            pass
        conn.commit()
    finally:
        conn.close()


def backup_db(keep=5):
    """Copy the live DB file aside before this run touches it, keeping the last
    `keep` backups. Cheap insurance against a bad migration or a corrupted write —
    not a replacement for real off-machine backups once this is hosted for real."""
    if not os.path.exists(DB_PATH):
        return
    os.makedirs(BACKUP_DIR, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    shutil.copy2(DB_PATH, os.path.join(BACKUP_DIR, f"questionpaper_{stamp}.db"))
    backups = sorted(glob.glob(os.path.join(BACKUP_DIR, "questionpaper_*.db")))
    for stale in backups[:-keep]:
        os.remove(stale)
