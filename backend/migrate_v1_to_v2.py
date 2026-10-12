"""
One-time migration: moves templates/johnson_kids_school.json (the only school config
that existed in v1) and backend/icons/manifest.json into the new SQLite schema, as a
school + its default "Summative Assessment – 1" model paper, plus a placeholder
"owner@local" user (no password — it predates real auth and can't log in; sign up for
a real account instead and pick this school from the signup dropdown).

Safe to re-run: does nothing if that school is already migrated.

Run once, from backend/:
    python migrate_v1_to_v2.py
"""

import json
import os

import db

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)
TEMPLATES_DIR = os.path.join(ROOT, "templates")
MANIFEST_PATH = os.path.join(HERE, "icons", "manifest.json")

IMPLICIT_USER_EMAIL = "owner@local"


def migrate():
    db.init_db()
    conn = db.get_db()
    try:
        existing = conn.execute(
            "SELECT id FROM schools WHERE slug = ?", ("johnson_kids_school",)
        ).fetchone()
        if existing:
            print(f"Already migrated — school id={existing['id']}. Nothing to do.")
            return

        with open(os.path.join(TEMPLATES_DIR, "johnson_kids_school.json"), encoding="utf-8") as f:
            cfg = json.load(f)

        cur = conn.execute(
            "INSERT INTO schools (slug, school_name, logo_path, default_assessment_title, "
            "default_marks_total, default_numbering_style, created_by) VALUES (?,?,?,?,?,?,NULL)",
            (cfg["name"], cfg["school_name"], cfg["logo_path"],
             cfg.get("default_assessment_title", ""), cfg.get("default_marks_total", 50), "roman"),
        )
        school_id = cur.lastrowid

        cur = conn.execute(
            "INSERT INTO users (email, display_name, school_id, role) VALUES (?,?,?,'admin')",
            (IMPLICIT_USER_EMAIL, "Local User", school_id),
        )
        user_id = cur.lastrowid

        conn.execute("UPDATE schools SET created_by = ? WHERE id = ?", (user_id, school_id))

        conn.execute(
            "INSERT INTO model_papers (school_id, name, assessment_title, marks_total, "
            "numbering_style, pattern, is_default, created_by) VALUES (?,?,?,?,?,'classroom',1,?)",
            (school_id, "Summative Assessment – 1", cfg.get("default_assessment_title", ""),
             cfg.get("default_marks_total", 50), "roman", user_id),
        )
        # The three confirmed presets (see the plan's "Model-paper presets" section):
        # Formative and Summative render identically today (same 'classroom' pattern,
        # different title/marks only) — Board Model is pattern='board', but its distinct
        # rendering (lettered sections, continuous numbering, per-question marks) isn't
        # wired into extraction/assemble/paper_builder yet (Phase 3), so selecting it
        # currently renders the same as classroom. Still seeded so it's a real, selectable
        # option rather than hidden until that engineering lands.
        conn.execute(
            "INSERT INTO model_papers (school_id, name, assessment_title, marks_total, "
            "numbering_style, pattern, is_default, created_by) VALUES (?,?,?,?,'roman','classroom',0,?)",
            (school_id, "Formative Assessment", "Formative Assessment – 1 2026-27",
             cfg.get("default_marks_total", 50), user_id),
        )
        conn.execute(
            "INSERT INTO model_papers (school_id, name, assessment_title, marks_total, "
            "numbering_style, pattern, section_label_style, numbering_scope, marks_granularity, "
            "is_default, created_by) VALUES (?,?,?,?,'roman','board','letter','continuous','per_question',0,?)",
            (school_id, "Board Model", "Board Model 2026-27", cfg.get("default_marks_total", 50), user_id),
        )

        n_icons = 0
        if os.path.exists(MANIFEST_PATH):
            with open(MANIFEST_PATH, encoding="utf-8") as f:
                manifest = json.load(f)
            for term, filename in manifest.items():
                conn.execute(
                    "INSERT OR IGNORE INTO icons (term, filename, uploaded_by) VALUES (?,?,?)",
                    (term, filename, user_id),
                )
                n_icons += 1

        conn.commit()
        print(f"Migrated: school_id={school_id} user_id={user_id} "
              f"model_paper='Summative Assessment – 1' icons={n_icons}")
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


if __name__ == "__main__":
    migrate()
