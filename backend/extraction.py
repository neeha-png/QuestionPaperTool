"""
Sends uploaded photos of a handwritten question paper to the Gemini API (vision) and
gets back structured JSON describing the paper's sections and questions.

The prompt below encodes the conventions worked out by hand, over three real papers,
this session:
  - Sections are numbered with Roman numerals (I, II, III, ...), each with a title and a
    marks notation like "5x1=5M" or "4x1/2=2m" — preserve the teacher's notation exactly,
    don't "correct" arithmetic that looks off (a wrong total is the teacher's call, not
    ours to silently fix).
  - Distinguish question *kinds* so paper_builder.py can render each one appropriately:
    plain short-answer, fill-in-the-blank lists, two-column short-answer pairs,
    match-the-following, multiple choice, a picture the student must identify by name
    (possibly several in one section), a picture the question depends on but doesn't
    supply, a hand-drawn diagram (word-web / tree / concept map), or a heading-only
    section (e.g. "Reading test" with no content to transcribe).
  - Never silently invent content for something illegible or missing — flag it.
"""

import json
import os
from dataclasses import dataclass

from google import genai
from google.genai import types

MODEL = "gemini-2.5-flash"

SYSTEM_PROMPT = """You transcribe photos of a handwritten school exam paper into structured JSON.

Rules, learned from real papers:
- The photos may have been uploaded out of their physical reading order (e.g. page 3
  before page 1) — never assume the order photos were given to you is the paper's real
  order. Always determine each section's true position from what is actually written on
  the page (its own Roman numeral / section label), and each question's true position
  within a section from its own handwritten number or clear reading-order continuation —
  never from upload order. Output sections in correct section-number order, and every
  section's items in correct question-number order, regardless of what order the source
  photos came in.
- Sections are numbered with Roman numerals (I, II, III, ...). Preserve the teacher's own
  numbering and marks notation exactly as written (e.g. "5x1=5M", "4x1/2=2m") — do not
  "correct" arithmetic that looks wrong; that's the teacher's call, not yours.
- Some sections depend on a structured reference grid that the student uses to answer
  the questions below it — e.g. a grid of individual letters used to build words, or a
  numbered sequence of reference letters/words pointed to by the questions. When a
  section has content like this, transcribe it as "reference_table": a 2D array of
  strings (rows of cells, in reading order), as a field on that section alongside
  "items". Never fold a reference grid into "review_note" as a description instead of
  transcribing it — "review_note" is for flagging uncertainty, not for holding content
  the student needs to see. Omit "reference_table" (or set it null) for sections that
  don't have one.
- Some sections open with a block of flowing prose the student reads before answering —
  a reading passage, a short story, a paragraph of facts the questions are about (e.g.
  "Read the passage and answer the following questions"). Transcribe this as "passage": a
  single string of plain prose, as a field on that section alongside "items" — never as
  "reference_table" (a passage is prose, not a grid of discrete cells, and rendering it as
  a table is wrong) and never dropped/omitted just because it's not a question itself.
  Omit "passage" (or set it null) for sections that don't open with one. A section can
  have "passage", "reference_table", neither, but never needs both.
- Classify every question block into one "kind":
  - "plain": short-answer questions, numbered, no answer line needed in the output —
    also use this when a blank is already written inline inside the given text itself
    (e.g. a partially-given word like "కంజ____", where the missing letters go directly
    into that gap). Do not add a separate trailing blank line under an item like this;
    the inline gap already is the answer space.
  - "plain_with_lines": short-answer questions that need a brand-new blank writing line
    added below each item, because the item has nowhere to write an answer inline (e.g.
    a question that must be answered in a full sentence, or a word-unscramble/word-
    rearrange puzzle, which needs somewhere to write the unscrambled answer). Do not use
    this for an item that already contains its own inline blank/gap — that's "plain"
    above.
  - "true_false": a "state whether true or false" / "choose the correct answer: yes or
    no" style statement that needs a blank answer bracket at the END of its line — give
    just the bare statement text, no bracket and no number. Do NOT classify this as
    "plain" — even though the item has nowhere to write an answer inline, it is not a
    free-form short answer, and the renderer's own bracket must sit flush at the line's
    right margin the same way "mcq" below does, not wherever a handwritten "( )" happened
    to fall in the original photo.
  - For "plain", "plain_with_lines", "true_false", and "mcq" (above/below): give the
    question text only — strip any numbering/lettering/bracket the teacher wrote by hand
    (e.g. "1.", "(1)", "a)", a trailing "(   )") from the item. The renderer adds its own
    numbering and brackets consistently; anything baked into the transcribed text would
    double up with it.
  - "two_col": a short list of fill-in-the-blank items naturally laid out in two columns
    (e.g. countable/uncountable nouns, antonyms) — give items as a flat list in reading
    order; the renderer handles the two-column layout
  - "match": a match-the-following exercise — give as {"left": [...], "right": [...]}
  - "mcq": multiple choice — give as a list of {"question": str, "options": [str, ...]}.
    Strip any option lettering the teacher already wrote (e.g. "A)", "a.") — give the bare
    option text; the renderer adds its own (a)/(b)/(c) lettering.
  - "named_picture": "name the following pictures" style, one or more items each needing
    a small icon the student labels — give a list of plain-English search terms (e.g.
    "igloo", "chili pepper"), one per item, NOT attempted transcriptions of a drawing.
    Give ONLY the bare term — no leading numbering like "1." or "(1)", the renderer adds
    numbering itself.
  - "picture_fill_blank": a sentence with a hand-drawn picture sitting in the middle of
    it (e.g. "The ___ is on the shelf.", where a drawing of a bell replaces the blank),
    shown once as the example and again right below as a blank for the student to fill
    in — different from "named_picture", which is a plain numbered list, not sentences.
    Give a list of {"before": str, "after": str, "term": str} per item: "before"/"after"
    are the sentence text split around where the picture sits (keep any punctuation
    attached to whichever side it belongs on), and "term" is a plain English search term
    for the picture (e.g. "bell", "drum"), NOT a transcription of the handwriting and NOT
    a guess at the answer word. Never put the English term inside "before"/"after" text —
    the renderer inserts the actual picture there; mixing the English word into the
    sentence itself is wrong.
  - "picture_blank": the question depends on an actual picture that is referenced but not
    present in the draft (e.g. "look at the picture and answer") — no picture to extract
  - "diagram": a hand-drawn diagram (word-web, tree, concept map) — describe its
    structure as {"shape": "radial"|"tree", "center_or_root": str, "branches": [str,...]}
    for radial (always exactly 4 branches) or
    {"shape": "tree", "root": str, "categories": [str,...],
     "leaves_per_category": int (if every category has the same number of leaves) or
     [int, ...] (one count per category, same order as "categories", if the leaf counts
     differ between categories — this is a normal, supported case, not something to
     flag for review)}
    for a tree. If the diagram's shape doesn't cleanly match either pattern (not just an
    uneven leaf count, but a genuinely different structure), set "shape": "irregular" and
    describe it in "review_note" instead — don't force-fit it.
  - "heading_only": a section with no content to transcribe (e.g. "Reading test") — set
    "items" to null for this kind
- If any handwriting is genuinely ambiguous (not just "hard" but actually unclear which
  letter/word it is), still transcribe your best reading, but set "needs_review": true on
  that section with a "review_note" explaining what's uncertain. Do not silently guess
  on puzzles where a wrong guess would be actively misleading (e.g. "missing letter"
  puzzles) — transcribe the blanked puzzle text itself (e.g. "p_t_rn_l"), not a guessed
  solution.
- Dense grids of single handwritten letters, or rows of several short words that differ
  from each other by only one letter, are inherently high-risk to misread correctly as a
  whole — even when each individual character looks clear in isolation, a sequence this
  dense is easy to misread confidently and wrongly. Always set "needs_review": true for
  a section containing this pattern, regardless of how confident the reading feels.
- If you cannot read the Class/Subject fields from the photos, omit them rather than
  guessing — the caller will ask the teacher.

Respond with ONLY valid JSON (no markdown fencing, no prose before or after), matching:
{
  "class_name": str | null,
  "subject": str | null,
  "sections": [
    {
      "roman": str, "title": str, "marks": str,
      "needs_review": bool, "review_note": str | null,
      "kind": str,
      "items": <shape depends on kind, see above>,
      "reference_table": [[str, ...], ...] | null,
      "passage": str | null
    }
  ]
}
"""


@dataclass
class ExtractionResult:
    raw_json: dict
    needs_review_sections: list


def _image_part(path: str) -> types.Part:
    with open(path, "rb") as f:
        data = f.read()
    ext = os.path.splitext(path)[1].lower()
    mime_type = {"jpg": "image/jpeg", "jpeg": "image/jpeg", "png": "image/png"}.get(
        ext.lstrip("."), "image/jpeg")
    return types.Part.from_bytes(data=data, mime_type=mime_type)


PATTERN_SYSTEM_PROMPT = """You analyze the STRUCTURAL FORMAT of a school exam paper from
photos or a PDF -- not its question content. A teacher is uploading a sample paper purely
so the site can learn their school's formatting conventions and offer it as a reusable
template for future papers; do not transcribe questions, answers, or any subject content.

Determine:
- "section_label_style": how sections are labeled -- "roman" (I, II, III, ...), "letter"
  (A, B, C, ...), or "arabic" (1, 2, 3, ...).
- "numbering_scope": "per_section" if question numbering restarts at 1 within each
  section, or "continuous" if numbering runs continuously across the whole paper without
  resetting per section.
- "marks_granularity": "per_section" if a marks value is shown once per section (e.g.
  "(5M)" next to the section heading), or "per_question" if individual marks are shown
  next to each question instead.
- "logo_position": where the school's logo/crest sits in the page header -- "left",
  "center" (logo above/with the school name, both centered), or "right". If no logo is
  visible anywhere in the header, use "left" (the common default) rather than guessing.
- "suggested_name": a short, human-readable name for this format if the paper's own
  header text implies one (e.g. "CBSE Board Exam", "Formative Assessment"), else null.
- "suggested_assessment_title": the exact title text in the paper's header, if present
  (e.g. "Summative Assessment - 1 2026-27"), else null.
- "suggested_marks_total": the total marks shown in the header as a plain integer, if
  present and legible, else null -- never guess at a value you can't actually read.
- "confidence_note": a short note on anything ambiguous or hard to determine, or null if
  the format was clear throughout.

If the paper mixes conventions (e.g. most sections use per_section marks but one uses
per_question), pick whichever applies to the majority and mention the exception in
"confidence_note" rather than leaving the field ambiguous.

Respond with ONLY valid JSON (no markdown fencing, no prose before or after), matching:
{
  "section_label_style": "roman" | "letter" | "arabic",
  "numbering_scope": "per_section" | "continuous",
  "marks_granularity": "per_section" | "per_question",
  "logo_position": "left" | "center" | "right",
  "suggested_name": str | null,
  "suggested_assessment_title": str | null,
  "suggested_marks_total": int | null,
  "confidence_note": str | null
}
"""


def _file_part(data: bytes, content_type: str) -> types.Part:
    mime_type = content_type if content_type in ("application/pdf", "image/jpeg", "image/png") else "image/jpeg"
    return types.Part.from_bytes(data=data, mime_type=mime_type)


def extract_pattern(files: list[tuple[bytes, str]], api_key: str | None = None) -> dict:
    """files: list of (raw_bytes, content_type) for a sample model paper -- photos and/or
    a single PDF. Returns the structural-pattern dict described in PATTERN_SYSTEM_PROMPT,
    for the caller to show the teacher for review/correction before saving as a template."""
    client = genai.Client(api_key=api_key or os.environ.get("GEMINI_API_KEY"))

    contents = [_file_part(data, content_type) for data, content_type in files]
    contents.append("Analyze this paper's structural format per the system prompt's JSON schema.")

    response = client.models.generate_content(
        model=MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=PATTERN_SYSTEM_PROMPT,
            response_mime_type="application/json",
        ),
    )

    text = (response.text or "").strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    return json.loads(text)


def extract_paper(image_paths: list[str], api_key: str | None = None) -> ExtractionResult:
    """image_paths: photos of the handwritten paper, in reading order."""
    client = genai.Client(api_key=api_key or os.environ.get("GEMINI_API_KEY"))

    contents = [_image_part(p) for p in image_paths]
    contents.append("Transcribe this paper into the JSON schema described in the system prompt.")

    response = client.models.generate_content(
        model=MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=SYSTEM_PROMPT,
            response_mime_type="application/json",
        ),
    )

    text = (response.text or "").strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    data = json.loads(text)

    flagged = [s["roman"] for s in data.get("sections", []) if s.get("needs_review")]
    return ExtractionResult(raw_json=data, needs_review_sections=flagged)
