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

3. Set the key as an environment variable before starting the server. In PowerShell:
   ```powershell
   $env:GEMINI_API_KEY = "AIza..."
   ```
   (This only lasts for the current terminal session — set it again next time, or add
   it to your system environment variables if you want it to persist.)

4. Start the server:
   ```
   cd backend
   uvicorn app:app --reload
   ```

5. Open <http://127.0.0.1:8000> in a browser.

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
- `backend/app.py` — the FastAPI server tying it together (upload → review → generate →
  download).
- `frontend/index.html` — the single-page UI.
- `templates/` — per-school header configs (logo + name + default assessment title/marks).

## Growing the icon library

When a paper needs a "name this picture" icon that isn't in the library yet, the app
leaves a labeled blank placeholder instead of guessing. To add the real icon:
1. Find a black-and-white (or convertible) public-domain image — Openclipart.org worked
   well and has no licensing ambiguity.
2. Save it into `backend/icons/<term>.png`.
3. Run `python -c "from diagrams import register_icon; register_icon('<term>', '<term>.png')"`
   from `backend/`.

## Known limitations (v1)

- Local only — no deployment/hosting set up yet.
- The review screen edits extracted content as raw JSON per section, not a polished
  form — functional but not pretty yet.
- Diagrams only render automatically if they're a radial (exactly 4 branches) or tree
  shape; anything more irregular needs a cropped photo instead (flagged, not guessed).
