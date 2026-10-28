"""
Postgres persistence layer (Supabase-hosted), via psycopg2. Previously plain SQLite --
switched over for real hosting, since SQLite's on-disk file doesn't survive a restart on
most free hosting platforms (Render's free web services have ephemeral disk).

_PGConnection/_PGCursor below exist for exactly one reason: every call site in this
codebase (app.py, auth.py, rate_limit.py) was written against sqlite3's convenience API
-- `conn.execute(sql, params)` directly on the connection object, `?` placeholders,
`row["col"]` access, and `cursor.lastrowid` after an INSERT. psycopg2 doesn't offer any
of that (no `.execute()` on the connection, `%s` placeholders, no `.lastrowid`). Rather
than hand-editing every one of those call sites (and risking a transcription slip in a
query that matters), this wrapper reproduces that exact interface so the rest of the
codebase is untouched. The translation it does is purely mechanical and applied to SQL
text this module itself wrote, never to user data (which always goes through
parameterized `%s`/`?` placeholders, never string-interpolated into the query) --
`?` -> `%s`, and SQLite's `datetime('now')`/`date('now')` -> Postgres equivalents that
produce the same plain-text format `_iso_utc()` in app.py already expects.
"""

import os
import re

import psycopg2
import psycopg2.extras

# Read lazily (inside get_db()/init_db()), not captured as a module-level constant here
# -- app.py imports this module BEFORE it calls load_dotenv(), so a constant captured at
# import time would always see DATABASE_URL as unset. Reading it inside the functions
# means it's looked up only once those are actually called, well after .env is loaded.
def _database_url():
    return os.environ.get("DATABASE_URL")


def _db_schema():
    # Overridable so tests run in a disposable namespace instead of the real `public`
    # schema -- the Postgres equivalent of the old QP_DB_PATH throwaway-SQLite-file trick
    # (a fresh file isn't an option on a shared hosted database). test_app_auth.py
    # creates this schema before running and drops it afterward; nothing here creates or
    # drops a schema itself.
    return os.environ.get("QP_DB_SCHEMA", "public")

SCHEMA = """
CREATE TABLE IF NOT EXISTS schools (
    id SERIAL PRIMARY KEY,
    slug TEXT UNIQUE NOT NULL,
    school_name TEXT NOT NULL,
    logo_path TEXT NOT NULL,
    default_assessment_title TEXT,
    default_marks_total INTEGER,
    default_numbering_style TEXT CHECK(default_numbering_style IN ('roman','arabic','none')) DEFAULT 'roman',
    header_logo_position TEXT CHECK(header_logo_position IN ('left','center','right')) DEFAULT 'left',
    join_code TEXT UNIQUE,
    created_by INTEGER,
    created_at TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
);

CREATE TABLE IF NOT EXISTS users (
    id SERIAL PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT,
    display_name TEXT,
    school_id INTEGER REFERENCES schools(id),
    role TEXT CHECK(role IN ('admin','teacher')) DEFAULT 'teacher',
    created_at TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
);
-- Case-insensitive uniqueness/lookup on email, replacing SQLite's COLLATE NOCASE
-- (Postgres has no such collation) -- queries wrap both sides in LOWER() instead.
CREATE UNIQUE INDEX IF NOT EXISTS idx_users_email_lower ON users (LOWER(email));

CREATE TABLE IF NOT EXISTS model_papers (
    id SERIAL PRIMARY KEY,
    school_id INTEGER NOT NULL REFERENCES schools(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    assessment_title TEXT,
    marks_total INTEGER,
    numbering_style TEXT CHECK(numbering_style IN ('roman','arabic','none')) DEFAULT 'roman',
    pattern TEXT CHECK(pattern IN ('classroom','board')) DEFAULT 'classroom',
    section_label_style TEXT CHECK(section_label_style IN ('roman','letter','arabic')),
    numbering_scope TEXT CHECK(numbering_scope IN ('per_section','continuous')),
    marks_granularity TEXT CHECK(marks_granularity IN ('per_section','per_question')),
    is_default INTEGER NOT NULL DEFAULT 0,
    created_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')),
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
    created_at TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')),
    updated_at TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX IF NOT EXISTS idx_papers_created_by ON papers(created_by_user_id);
CREATE INDEX IF NOT EXISTS idx_papers_school ON papers(school_id);

CREATE TABLE IF NOT EXISTS icons (
    term TEXT PRIMARY KEY,
    filename TEXT NOT NULL,
    uploaded_by INTEGER REFERENCES users(id),
    created_at TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
);

CREATE TABLE IF NOT EXISTS sessions (
    token TEXT PRIMARY KEY,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    created_at TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS')),
    expires_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS generation_log (
    id SERIAL PRIMARY KEY,
    user_id INTEGER REFERENCES users(id),
    ip_address TEXT,
    endpoint TEXT NOT NULL,
    created_at TEXT NOT NULL DEFAULT (to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))
);
CREATE INDEX IF NOT EXISTS idx_generation_log_user ON generation_log(user_id, created_at);
CREATE INDEX IF NOT EXISTS idx_generation_log_ip ON generation_log(ip_address, created_at);
"""

_NOW_RE = re.compile(r"datetime\(\s*'now'\s*\)", re.IGNORECASE)
_TODAY_RE = re.compile(r"date\(\s*'now'\s*\)", re.IGNORECASE)
_NOW_SQL = "(to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD HH24:MI:SS'))"
_TODAY_SQL = "(to_char(now() AT TIME ZONE 'UTC', 'YYYY-MM-DD'))"


def _translate(sql: str) -> str:
    sql = _NOW_RE.sub(_NOW_SQL, sql)
    sql = _TODAY_RE.sub(_TODAY_SQL, sql)
    return sql.replace("?", "%s")


class _PGCursor:
    def __init__(self, cur, lastrowid=None):
        self._cur = cur
        self.lastrowid = lastrowid

    def fetchone(self):
        return self._cur.fetchone()

    def fetchall(self):
        return self._cur.fetchall()

    @property
    def rowcount(self):
        return self._cur.rowcount


class _PGConnection:
    """Mimics the slice of sqlite3.Connection's interface this codebase actually uses --
    `.execute()` directly on the connection, `row["col"]` access, `.lastrowid` after an
    INSERT -- see the module docstring for why."""

    def __init__(self, raw):
        self._raw = raw

    def execute(self, sql, params=()):
        translated = _translate(sql)
        # DictCursor (not RealDictCursor) -- rows need BOTH row["col"] AND row[0]
        # positional access, same as sqlite3.Row, since some call sites (e.g.
        # rate_limit.py's COUNT(*) check) do `.fetchone()[0]`.
        cur = self._raw.cursor(cursor_factory=psycopg2.extras.DictCursor)
        is_insert = translated.strip().upper().startswith("INSERT")
        if is_insert and "RETURNING" not in translated.upper():
            translated += " RETURNING *"
        cur.execute(translated, params)
        lastrowid = None
        if is_insert and cur.description:
            row = cur.fetchone()
            if row is not None:
                try:
                    lastrowid = row["id"]
                except (KeyError, IndexError):
                    lastrowid = None
        return _PGCursor(cur, lastrowid)

    def executescript(self, script):
        # psycopg2 has no executescript() -- the schema above is plain CREATE
        # TABLE/INDEX statements with no semicolons inside string literals or function
        # bodies, so a plain split is safe.
        cur = self._raw.cursor()
        for statement in script.split(";"):
            statement = statement.strip()
            if statement:
                cur.execute(statement)

    def commit(self):
        self._raw.commit()

    def rollback(self):
        self._raw.rollback()

    def close(self):
        self._raw.close()


def get_db() -> _PGConnection:
    # search_path scopes every unqualified table name in SCHEMA/app.py's queries to
    # the active schema, without needing to prefix every single one by hand.
    raw = psycopg2.connect(_database_url(), options=f"-c search_path={_db_schema()}")
    return _PGConnection(raw)


def init_db():
    schema = _db_schema()
    if schema != "public":
        # A schema has to exist before anything can be created inside it -- this
        # connects with no search_path override (plain `public`) just to issue the
        # CREATE SCHEMA, since the one in get_db() points at a schema that may not
        # exist yet.
        raw = psycopg2.connect(_database_url())
        try:
            cur = raw.cursor()
            cur.execute(f"CREATE SCHEMA IF NOT EXISTS {schema}")
            raw.commit()
        finally:
            raw.close()
    conn = get_db()
    try:
        conn.executescript(SCHEMA)
        conn.commit()
    finally:
        conn.close()
