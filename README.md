# Question Paper Tool

Upload photos of a handwritten exam paper, pick a school template, and get back a
polished `.docx` — the formatting rules here (header layout, margins, page border,
right-aligned marks, table styles, diagram generation, icon library) came from manually
iterating on three real papers; see the project's PLAN.md-equivalent history for why each
one is the way it is before "simplifying" something that looks odd in isolation.

## Setup

1. Install dependencies:
   ```
   cd backend
   pip install -r requirements.txt
   ```

2. Get a free Gemini API key (needed for the automatic photo-reading step):
   - Go to <https://aistudio.google.com/apikey> and sign in with a Google account.
   - Click **Create API key** (choose "Create API key in new project" if asked).
   - Copy it — the free tier works immediately, no billing or credit card required
     (rate-limited, but generous enough for a school's normal usage).

3. Save the key in a `.env` file so you don't have to retype it every time:
   ```
   cd backend
   echo GEMINI_API_KEY=AIza... > .env
   ```
   (`.env` is gitignored — never commit it.)

4. First time only — set up the database:
   ```
   python migrate_v1_to_v2.py
   ```
   This creates `backend/questionpaper.db` and seeds it with the Johnson Kids School
   config and icon library. The placeholder `owner@local` user it creates has no
   password and can't log in — sign up for a real account instead (see below) and pick
   Johnson Kids School from the dropdown.

5. Start the server:
   ```
   python -m uvicorn app:app --reload
   ```
   (Plain `uvicorn app:app --reload` only works if uvicorn's own console script is on
   your PATH — `python -m uvicorn` always works since it just needs `python`.)

6. Open <http://127.0.0.1:8000> in a browser.

## Auth

A visitor can upload photos and review the extracted paper entirely as a **guest** — no
account needed for that part. Only generating/downloading the final `.docx` requires
signing in, at which point the paper becomes owned by whoever generated it (nobody else
can download it). Real `login.html`/`signup.html` pages exist (Phase 2a) — signup picks
a school from a dropdown (`GET /api/schools`, public, no join code) or creates a new one
via "Other — not listed". The raw API, if you need it directly:

```
GET  /api/schools       -> [{"id": 1, "school_name": "JOHNSON KIDS SCHOOL"}, ...]
POST /api/auth/signup   {"mode": "join", "school_id": 1, "email": "...", "password": "..."}
                     or  {"mode": "create", "school_name": "...", "email": "...", "password": "..."}
POST /api/auth/login    {"email": "...", "password": "..."}
POST /api/auth/logout
GET  /api/auth/me
```

Run `python test_app_auth.py` from `backend/` to exercise the whole flow (signup, login,
guest upload, cross-user download isolation) against a throwaway database — this is the
test suite for the most security-sensitive code in the project, so run it after touching
anything in `app.py`, `auth.py`, or `db.py`.

## Project layout

- `backend/paper_builder.py` — turns a structured `Paper` object into a `.docx`. This is
  the generalized, parameterized version of the hand-written `build_paper*.py` scripts.
- `backend/diagrams.py` — programmatic diagram generation (radial word-web, hierarchical
  tree) plus the incremental icon library (`backend/icons/manifest.json` maps a term to
  an icon file; `register_icon()` adds a new one).
- `backend/extraction.py` — calls the Gemini API (vision) to read the uploaded photos
  into structured JSON.
- `backend/assemble.py` — converts that JSON into a `Paper`, generating diagrams and
  resolving icon lookups along the way; reports any "named picture" terms that aren't in
  the icon library yet instead of guessing.
- `backend/db.py` — the SQLite persistence layer (schools, users, model papers, papers,
  icons, sessions). Plain `sqlite3`, no ORM; one connection per request, WAL mode.
- `backend/auth.py` — password hashing (stdlib `scrypt`) and session-cookie helpers.
- `backend/migrate_v1_to_v2.py` — one-time script that seeds the database from the old
  `templates/*.json` + `icons/manifest.json` files. Run once after a fresh clone.
- `backend/app.py` — the FastAPI server tying it together (upload → review → generate →
  download) plus `/api/auth/*`, `/api/papers`, `/api/icons/lookup`, `/api/schools/{id}/logo`.
  Guests can upload/review; generating and downloading require a real account (see "Auth"
  below).
- `frontend/index.html` — the public landing page (marketing copy + "Start a new paper").
  Not part of the upload flow itself.
- `frontend/app/new.html` — the actual 4-step flow: Upload → Review & Edit → Preview →
  Download, all on one page (plain JS, no router). Review uses a real structured,
  per-question-kind editor (`frontend/shared/review_editor.js`) — not raw JSON — with a
  collapsed "Edit raw JSON" escape hatch per section for anything the structured forms
  don't cover, plus a "School logo" card that reads/writes `schools.logo_path`. Preview
  (`frontend/shared/preview.js`) is a read-only HTML approximation of the printed
  document — not pixel-perfect, just enough to sanity-check before spending a Gemini call
  on Generate. Download offers both .docx (always works) and PDF (needs LibreOffice on
  the server — see "Known limitations").
- `frontend/login.html` / `frontend/signup.html` — real auth pages.
- `frontend/app/papers.html` — the signed-in "My Papers" list.
- `frontend/shared/` — `style.css` (the warm/friendly design system), `api.js` (fetch
  helpers + shared nav), `review_editor.js` (the structured review editor, plain JS, no
  framework — each section re-renders itself on add/remove; text edits mutate the
  underlying data directly so inputs never lose focus mid-keystroke), `preview.js` (the
  read-only Preview-step renderer).
- `templates/johnson_kids_school.json` — the original school config, now only read once
  by `migrate_v1_to_v2.py`; the live source of truth is the database afterward.

## Growing the icon library

When a paper needs a "name this picture" icon that isn't in the library yet, the app
leaves a labeled blank placeholder instead of guessing. To add the real icon:
1. Find a black-and-white (or convertible) public-domain image — Openclipart.org worked
   well and has no licensing ambiguity.
2. Save it into `backend/icons/<term>.png`.
3. Run `python -c "from diagrams import register_icon; register_icon('<term>', '<term>.png')"`
   from `backend/`.

## Known limitations

- Local only — no deployment/hosting set up yet.
- A school created via `POST /api/auth/signup` (mode="create") has no logo until a
  teacher adds one via the "School logo" card in Review & Edit (`frontend/app/new.html`)
  — generating a document before that will fail. The pre-migrated Johnson Kids School
  already has a real logo, so it works out of the box.
- Diagrams only render automatically if they're a radial (exactly 4 branches) or tree
  shape; anything more irregular needs a cropped photo instead (flagged, not guessed).
- PDF download requires LibreOffice (`soffice`) installed and on PATH on whatever
  machine runs the server — not bundled with this repo, and not installed on this dev
  machine as of this writing. Without it, the "Download as PDF" button fails with a
  clear in-app error and `.docx` still works normally. Chosen over a Word/COM-based
  converter specifically because it's the only option portable to a real (likely Linux)
  cloud host later — see the plan's hosting notes.
- No server-side rate limiting / daily-quota enforcement yet (plan task #5) — fine for
  local/trusted use, but a real gap before any public hosting, since every generate call
  is a metered Gemini API request.
