# PaperCraft

**Live site: <https://questionpapertool.onrender.com>**

Upload photos of a handwritten school exam paper, pick (or build) a template matching
your school's own format, and get back a polished, properly formatted `.docx` — no
retyping the paper by hand, no fighting Word's page layout yourself.

## What this project is

A multi-tenant web app: a teacher photographs a handwritten question paper, Google's
Gemini (vision) reads the photos into structured data (sections, question types, marks),
the teacher reviews and corrects that structure in a purpose-built editor (not raw JSON),
previews roughly how the printed page will look, and downloads a finished `.docx` built
to that school's own header/logo/formatting conventions.

Every formatting decision in the generator (header layout, margins, page border,
right-aligned marks, borderless tables, programmatically-drawn diagrams, an icon library
for "name the picture" questions) came from manually reproducing real handwritten papers
by hand first, several times over, before any of it was automated — the goal throughout
was matching what a teacher actually handed in, not a generic template.

## Why this project

It started as a one-off: formatting a single school's handwritten exam papers into clean
Word documents by hand. That process (read the photo, retype the questions, lay out the
header, fix the spacing) was repetitive enough, and the underlying pattern consistent
enough across papers, that it made sense to automate — first as a local script, then as a
real multi-teacher, multi-school web tool once more than one person needed it.

## Who it's for

Teachers (or schools) who currently retype or reformat handwritten exam papers by hand,
and want that turned into a polished document automatically instead — especially where
the paper follows a consistent, reusable template (a fixed header, a fixed set of section
styles) that's worth teaching the system once rather than re-doing by hand every time.

## Status

This project is **currently paused** — it's a real, working, deployed app (not a toy demo),
but development isn't actively continuing for now. The core pipeline (upload → read →
review → preview → download) works for common question types and common vocabulary. The
known, unresolved gap: the "name/match a picture" question kinds depend on a fixed,
hand-curated icon library (`backend/icons/`) covering generic vocabulary (animals,
emotions, everyday objects, jobs, common food). A paper using more specialized vocabulary
outside that set (a particular country's geography, a specific subject's technical terms,
etc.) will come back with "no icon yet" placeholders instead of real pictures for those
items — see "Known limitations" below for the options that were being weighed for this
when work paused.

## Want to pick this up?

This is genuinely open to anyone who wants to keep building it, fork it for their own
school, or just read through a real example of this kind of pipeline. A few pointers if
you do:

- Read "Known limitations" below first — it's the honest list of what's actually
  unfinished, not just a formality.
- `backend/extraction.py`'s system prompt is the single most-iterated file in this
  project — every rule in it exists because of a real failure seen on a real paper, not
  speculation. Read the comments before changing the prompt wording; a rule that looks
  redundant usually isn't.
- The icon-library gap (above) is the most impactful thing to tackle next. The
  original design intent (never fully automated) was to source a new icon on demand from
  a public clipart source when a paper needs a term that isn't in the library yet, rather
  than continuing to hand-curate batches of icons upfront — worth revisiting that
  direction before investing in more manual icon cropping.
- There's a paused (not deleted) feature in `frontend/app/new.html` — a
  "which of these have pictures?" confirmation popup — commented out with a note on how
  to re-enable it. It was built and locally verified but never got a real-paper test
  before work paused.
- Open an issue or a PR against this repo if you want to contribute changes back.

## Setup (local development)

1. Install dependencies:
   ```
   cd backend
   pip install -r requirements.txt
   ```

2. Create `backend/.env` with:
   ```
   GEMINI_API_KEY=...       # https://aistudio.google.com/apikey -- free tier, no card needed
   DATABASE_URL=...         # a Supabase Postgres connection string (or any Postgres)
   SUPABASE_URL=...         # for file storage (generated docs, logos, teacher-uploaded icons)
   SUPABASE_SERVICE_KEY=... # Supabase service-role key (server-side only, never expose to the browser)
   ```
   (`.env` is gitignored — never commit real values. `QP_ENV=production` is set on the
   real host only, never locally — it controls the `Secure` cookie flag, HSTS, and
   whether the server pulls teacher-uploaded icons down from Storage on startup.)

3. Start the server:
   ```
   python -m uvicorn app:app --reload
   ```

4. Open <http://127.0.0.1:8000>.

Run `python test_app_auth.py`, `python test_assemble.py`, and `python test_regression_evs.py`
from `backend/` — the first is the auth/ownership test suite (run after touching
`app.py`/`auth.py`/`db.py`), the other two cover the document-generation pipeline (run
after touching `extraction.py`/`assemble.py`/`paper_builder.py`).

## Architecture

![High-level design](docs/hld.svg)

![Internal backend architecture](docs/architecture.svg)

- **Backend**: FastAPI (Python), session-cookie auth, `python-docx` for document
  generation, `httpx` for outbound calls.
- **Database**: Postgres, hosted on Supabase. `backend/db.py` has a compatibility shim so
  the rest of the codebase still uses `sqlite3`-style query patterns.
- **File storage**: Supabase Storage, for anything generated or uploaded at runtime
  (documents, logos, teacher-uploaded icons) — Render's own disk is wiped on every
  redeploy, so Storage is the durable copy. Icons that ship *with the code*
  (`backend/icons/`) are git-committed instead and need no Storage round-trip.
  `sync_custom_icons_from_storage()` restores runtime uploads to local disk on startup,
  but **only in production** (gated on `QP_ENV`) — it used to also run locally and pull
  real teachers' live uploads onto a developer's own machine, which was a real bug, fixed.
- **AI extraction**: Google's Gemini, via the `google-genai` SDK (pinned to `2.28.0` after
  a later release broke a transitive dependency — see git history, "Fix a production
  crash").
- **Frontend**: plain HTML/CSS/JS, no framework, no build step. Shared `api.js` /
  `review_editor.js` / `preview.js`, loaded with manual `?v=N` cache-busting query
  strings that must be bumped by hand whenever one of those files changes.
- **Hosting**: Render (free tier) for the web service, auto-deploying from `master` on
  GitHub — though auto-deploy has gotten silently paused by manual dashboard rollbacks
  more than once; if a push doesn't seem to be taking effect, check the Render dashboard's
  Deploys tab directly rather than assuming the code is live.

## Project layout

- `backend/paper_builder.py` — turns a structured `Paper` object into the final `.docx`.
- `backend/diagrams.py` — programmatic diagram generation (radial word-web, hierarchical
  tree) plus the icon library (`backend/icons/manifest.json` maps a term to a filename).
- `backend/extraction.py` — the Gemini vision prompt; turns uploaded photos into
  structured JSON (sections, question kinds, marks).
- `backend/assemble.py` — converts that JSON into a `Paper`, resolving icon lookups and
  generating diagrams; reports any term that isn't in the icon library instead of
  guessing or silently dropping content.
- `backend/db.py` — Postgres persistence (schools, users, model papers, papers, sessions).
- `backend/storage.py` — thin Supabase Storage REST client.
- `backend/auth.py` — password hashing (stdlib `scrypt`) and session-cookie helpers.
- `backend/rate_limit.py` — a daily cap (10/day) on Gemini-backed calls per user (or per
  IP for guests) — the real financial-exposure control, since every upload is a metered
  API call and guests don't need an account to trigger one.
- `backend/app.py` — the FastAPI server tying it together.
- `frontend/index.html` — the public landing page.
- `frontend/app/new.html` — the real flow: Upload → Review & Edit → Preview → Download,
  one page, plain JS, no router. Review uses a structured, per-question-kind editor
  (`frontend/shared/review_editor.js`), not raw JSON.
- `frontend/app/papers.html` — the signed-in "My Papers" list.
- `frontend/app/account.html` — school settings, model-paper management.
- `frontend/shared/` — `style.css` (the design system), `api.js` (fetch helpers + shared
  nav, including a self-wiring password show/hide toggle), `review_editor.js`,
  `preview.js`.

## Growing the icon library

When a paper needs a "name/match this picture" icon that isn't in the library yet, the
app leaves a labeled placeholder instead of guessing. A signed-in teacher can upload one
directly from the Review screen (click the icon placeholder). To seed one manually
instead:
1. Find or crop a black-and-white (or convertible) image — public-domain clipart sources
   work well and avoid licensing ambiguity.
2. Save it into `backend/icons/<term>.png`.
3. Add `"<term>": "<term>.png"` to `backend/icons/manifest.json` (lowercase key).

## Known limitations

- **Icon library coverage** (see "Status" above) — this is the real, current gap, not a
  minor polish item.
- A school created via `POST /api/auth/signup` (mode="create") has no logo until a
  teacher adds one via the "School logo" card in Review.
- Diagrams only render automatically for a radial (exactly 4 branches) or tree shape;
  anything more irregular needs a cropped photo inserted instead (flagged, not guessed).
- PDF download requires LibreOffice (`soffice`) installed and on `PATH` on whatever
  machine runs the server — not bundled with this repo.
- The Gemini extraction prompt is inherently non-deterministic — the same paper can
  classify differently across repeated uploads. The structured Review editor's
  per-section "+ Use pictures for side B" / "+ Use plain text for side B" toggles exist
  specifically as a deterministic manual correction for when the AI's classification is
  wrong, rather than depending on prompt-tuning alone to eventually get it right.
