"""
Sends uploaded photos of a handwritten question paper to the Gemini API (vision) and
gets back structured JSON describing the paper's sections and questions.

The prompt below encodes the conventions worked out by hand, over three real papers,
this session:
  - Each section has a label (style configurable per model paper -- roman numerals,
    letters, or arabic numerals) and a title and a marks notation like "5x1=5M" or
    "4x1/2=2m" — preserve the teacher's notation exactly, don't "correct" arithmetic that
    looks off (a wrong total is the teacher's call, not ours to silently fix).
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
import time
from dataclasses import dataclass

import httpx
from google import genai
from google.genai import errors as genai_errors
from google.genai import types

MODEL = "gemini-2.5-flash"

# A large paper (several photos, a long response) holds its connection to Gemini open
# for a while, which gives more opportunity for a one-off network blip (a dropped
# Wi-Fi packet, a local firewall/antivirus hiccup) to abort the connection mid-response
# -- confirmed happening for real (WinError 10053 / httpx.ReadError) on a 4-photo, 43-
# question paper. Also retry genai_errors.ServerError (any 5xx Gemini's own API returns,
# e.g. 503 "This model is currently experiencing high demand" -- confirmed happening for
# real on the live deployed site) -- Google's own message calls this "usually temporary",
# which is exactly what a retry is for. A real API error (bad key, quota, malformed
# request) is a ClientError (4xx), a different exception entirely, and still surfaces
# immediately.
def _generate_with_retry(client, **kwargs):
    attempts = 3
    for attempt in range(1, attempts + 1):
        try:
            return client.models.generate_content(**kwargs)
        except (httpx.TransportError, genai_errors.ServerError):
            if attempt == attempts:
                raise
            time.sleep(1.5 * attempt)

_SECTION_LABEL_SENTENCES = {
    "roman": "Sections are labeled with Roman numerals (I, II, III, ...).",
    "letter": "Sections are labeled with letters (A, B, C, ...) -- transcribe the label "
              "exactly as printed, including any surrounding word like \"SECTION\" if "
              "the paper writes it that way (e.g. \"SECTION-A\", \"SECTION D\").",
    "arabic": "Sections are labeled with Arabic numerals (1, 2, 3, ...).",
}

_MARKS_GRANULARITY_SENTENCES = {
    "per_section": (
        "\n- This paper shows only one marks value per section (e.g. \"(2M)\" next to the "
        "section heading), not a separate value next to each question. Always omit "
        "\"item_marks\" (set it null) on every section -- do NOT compute or guess one by "
        "splitting the section's total evenly across its items (e.g. a \"(2M)\" section "
        "with 4 items is NOT \"0.5M\" per item unless that 0.5M is actually printed next "
        "to that specific item); that's inventing marks notation the paper never showed."
    ),
    "per_question": (
        "\n- This paper shows a marks value next to each individual question, not just "
        "once per section. In addition to the section's own overall \"marks\" field, give "
        "an \"item_marks\" field on every section: a list of strings the same length as "
        "\"items\" (or, for \"mcq\", the same length as the mcq list), one per item, with "
        "that question's own marks notation exactly as printed (e.g. \"1m\", \"2m\"). If a "
        "kind doesn't carry a natural one-mark-per-item shape (e.g. \"match\", \"diagram\", "
        "\"heading_only\"), omit \"item_marks\" (or set it null) for that section."
    ),
}


def _build_system_prompt(section_label_style: str, marks_granularity: str) -> str:
    # Plain .replace() on unique tokens, not str.format() -- the template is full of
    # literal JSON-shape examples in braces ({"left": [...], ...}) that .format() would
    # misparse as its own field references.
    text = _SYSTEM_PROMPT_TEMPLATE
    text = text.replace(
        "__SECTION_LABEL_SENTENCE__",
        _SECTION_LABEL_SENTENCES.get(section_label_style, _SECTION_LABEL_SENTENCES["roman"]),
    )
    text = text.replace(
        "__MARKS_GRANULARITY_SENTENCE__",
        _MARKS_GRANULARITY_SENTENCES.get(marks_granularity, ""),
    )
    return text


_SYSTEM_PROMPT_TEMPLATE = """You transcribe photos of a handwritten school exam paper into structured JSON.

Rules, learned from real papers:
- The photos may have been uploaded out of their physical reading order (e.g. page 3
  before page 1) — never assume the order photos were given to you is the paper's real
  order. Always determine each section's true position from what is actually written on
  the page (its own section label), and each question's true position within a section
  from its own handwritten number or clear reading-order continuation — never from upload
  order. Output sections in correct section-number order, and every section's items in
  correct question-number order, regardless of what order the source photos came in.
- __SECTION_LABEL_SENTENCE__ Preserve the teacher's own numbering and marks notation
  exactly as written (e.g. "5x1=5M", "4x1/2=2m") — do not "correct" arithmetic that looks
  wrong; that's the teacher's call, not yours.
- "roman" and "title" are two SEPARATE fields the renderer prints together as "{roman}.
  {title}" -- never put the section's own label into "title" too (e.g. if "roman" is
  "SECTION A", "title" must NOT also start with "SECTION A", or the printed heading comes
  out as "SECTION A. SECTION A - PHYSICS - ..." instead of "SECTION A. PHYSICS"). "title"
  is just the clean subject/subsection name (e.g. "PHYSICS", "Assertion and Reason",
  "Very Short Answer Questions") -- strip the section's own label/prefix if the source
  prints them together, and leave out generic instructional phrasing that describes the
  question format rather than naming the subject (e.g. "Choose the correct answer from
  the given options" describes HOW to answer, not WHAT the section is -- leave it out of
  "title" even if it's printed right next to the subject name).
- A single subject/section is often printed as several separate-looking blocks in a row
  (e.g. an MCQ block, then a short-answer block, then a passage-based block) that all
  share the same section label and heading — this is normal, not several different
  sections. Give each block its own section object (since each needs its own "kind"), but
  repeat that section's same label and title text on every one of those objects so the
  caller can tell they belong together, rather than inventing a new label or skipping the
  repeat.__MARKS_GRANULARITY_SENTENCE__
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
  - Either/Or alternative questions: when a question offers two alternative prompts to
    choose between (commonly printed as two full question texts joined by the word "Or"
    on its own line), give that item as {"a": str, "b": str} instead of a plain string,
    in the same "plain"/"plain_with_lines" items list — never flatten both alternatives
    plus the word "Or" into one run-on string. Each half should read as its own complete
    question (strip only the "Or" itself and any "A."/"B." lettering, same stripping rule
    as everywhere else).
  - "true_false": a "state whether true or false" / "choose the correct answer: yes or
    no" style statement that needs a blank answer bracket at the END of its line — give
    just the bare statement text, no bracket and no number. Do NOT classify this as
    "plain" — even though the item has nowhere to write an answer inline, it is not a
    free-form short answer, and the renderer's own bracket must sit flush at the line's
    right margin the same way "mcq" below does, not wherever a handwritten "( )" happened
    to fall in the original photo.
  - For "plain", "plain_with_lines", "true_false", and "mcq" (above/below): give the
    question text only — strip any numbering/lettering/bracket already on the item in the
    source (e.g. "1.", "(1)", "a)", a trailing "(   )"), whether it's handwritten OR
    cleanly printed/typeset -- a professionally formatted paper's own printed "1." is just
    as much "baked-in numbering to strip" as a student's handwritten one. The renderer
    always adds its own numbering and brackets; leaving the source's own number in the
    text doubles it up (e.g. a wrong "1. 8. Assertion: ..." instead of "8. Assertion:
    ..."), on EVERY item in the document if you preserve it consistently throughout
    -- this is a real, previously-seen failure mode, not a hypothetical one.
  - "two_col": a short list of fill-in-the-blank items naturally laid out in two columns
    (e.g. countable/uncountable nouns, antonyms) — give items as a flat list in reading
    order; the renderer handles the two-column layout
  - "match": a match-the-following exercise — give as {"left": [...], "right": [...]}
  - "picture_match": a match-the-following exercise where side B is pictures instead of
    words (e.g. "match the emotion to the picture") — give as {"left": [...], "terms":
    [...]}, one plain-English icon search term per left-hand word, same search-term
    convention as "named_picture" below. Give "terms" in the same order as "left",
    regardless of which side the picture actually appears on in the source photo — the
    renderer always lays out words on the left and pictures on the right, matching the
    plain "match" kind's A/B columns, so don't try to preserve the source's own
    left-right layout. This applies to the "terms" field itself too, not just the choice
    of kind: even once you've correctly picked "picture_match", "terms" must still be the
    bare word ("sad"), never a description of the drawing ("sad face") — picking the right
    kind but then writing a description into "terms" anyway is still the same mistake,
    just one level deeper.
    If side B's items are small drawings/icons rather than printed or handwritten words,
    this is ALWAYS "picture_match", never "match" — even though you can usually describe
    what a simple drawing shows in words (e.g. "a sad face", "a drawing of a bell"), do
    NOT write that description as side B's text. A drawn sad face is not the two words
    "sad face" — it's a picture needing the search term "sad", exactly like any other
    picture-naming content in this paper. This is the single most common mistake on this
    kind: if you catch yourself describing what a drawing looks like anywhere inside a
    match exercise's "right"/B column, that description is the signal you should have
    used "picture_match" with a search term instead.
  - "mcq": multiple choice — give as a list of {"question": str, "options": [str, ...]}.
    Strip whatever option labels the source already has, printed or handwritten -- "A)",
    "a.", "(a)", "Option I", "Option 1", "i)", anything -- give the bare option text only;
    the renderer adds its own (a)/(b)/(c) lettering. Leaving the source's own label in
    produces a doubled-up option like "(a) (a) 9.8 m/s²" instead of "(a) 9.8 m/s²". Any
    question with a set of options underneath it is "mcq", full stop, REGARDLESS of how
    those options are themselves labeled (lettered, numbered, Roman numerals, "Option
    I"/"Option II", or anything else) — even if it sits right next to other questions that
    aren't MCQs, even if it's a one-off Assertion-Reason style question, and even if its
    options are themselves full sentences rather than single words. Never drop a
    question's options and reclassify it as "plain" just because its option-labeling style
    differs from its neighboring MCQs — losing the options is losing real content the
    student needs, not a formatting choice.
  - "named_picture": "name the following pictures" style, one or more items each needing
    a small icon the student labels — give a list of plain-English search terms (e.g.
    "igloo", "chili pepper"), one per item, NOT attempted transcriptions of a drawing.
    Give ONLY the bare term — no leading numbering like "1." or "(1)", the renderer adds
    numbering itself. Also use this kind when the same pattern is asked one picture at a
    time (e.g. "What is this?" / "What is that?" repeated before each small drawing) —
    that per-item phrasing is just generic framing, not real content, so drop it and give
    the bare search term, same as the plain-list style above. If a picture is genuinely
    unclear (not a confidently-recognizable object, not just "hard"), still give your
    best-guess term, but set "needs_review": true with a review_note explaining the
    uncertainty — never fall back to describing the picture in prose inside the question
    text itself. The renderer has no way to show a text description as an actual picture,
    so a flagged best-guess term (which at worst shows the teacher a clear "no icon yet,
    upload one" placeholder) is always better than an unflagged, silently-wrong
    description baked into the question.
    The search term itself must be the bare noun ONLY — "sad", never "sad face"; "bell",
    never "a bell" or "picture of a bell"; "clown", never "clown (pic)". Do not append
    descriptive words like "face", "emoji", "picture", "drawing", or "icon" to the term,
    even though that reads naturally as a description of what's drawn — the icon library
    is keyed on the bare word alone, so "sad face" and "sad" are two different, unrelated
    lookups to it, and the extra word is a guaranteed miss. If the source item's own text
    carries a parenthetical annotation like "(Pic)", "(picture)", or "(image)" — e.g. "Clown
    (Pic)" — that annotation is an instruction to whoever is typesetting the paper that a
    picture belongs there, not question content; strip it entirely and use the remaining
    word as the term ("clown"), the same as stripping a leading number.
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
      "item_marks": [str, ...] | null,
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

    response = _generate_with_retry(
        client,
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


def extract_paper(
    image_paths: list[str],
    api_key: str | None = None,
    section_label_style: str = "roman",
    marks_granularity: str = "per_section",
) -> ExtractionResult:
    """image_paths: photos of the handwritten paper, in reading order.
    section_label_style/marks_granularity come from the model paper picked at upload
    time (see model_papers.section_label_style/marks_granularity) -- they tell Gemini
    what convention to EXPECT so it reads the paper's own real section labels/marks
    correctly, rather than this always assuming the one hardcoded layout this prompt
    used to be locked to. numbering_scope isn't needed here: it only affects how
    paper_builder.py numbers items at render time, not anything Gemini needs to know."""
    client = genai.Client(api_key=api_key or os.environ.get("GEMINI_API_KEY"))

    contents = [_image_part(p) for p in image_paths]
    contents.append("Transcribe this paper into the JSON schema described in the system prompt.")

    response = _generate_with_retry(
        client,
        model=MODEL,
        contents=contents,
        config=types.GenerateContentConfig(
            system_instruction=_build_system_prompt(section_label_style, marks_granularity),
            response_mime_type="application/json",
        ),
    )

    text = (response.text or "").strip()
    if text.startswith("```"):
        text = text.split("```")[1]
        if text.startswith("json"):
            text = text[4:]
    data = json.loads(text)
    # Confirmed happening for real on a long, multi-subject paper (37 questions across
    # 4 subjects): the model sometimes drops the {"class_name", "subject", "sections"}
    # wrapper and responds with the bare sections array instead. Recover rather than
    # crash -- class_name/subject just come back null, same as if they'd been illegible.
    if isinstance(data, list):
        data = {"class_name": None, "subject": None, "sections": data}

    flagged = [s["roman"] for s in data.get("sections", []) if s.get("needs_review")]
    return ExtractionResult(raw_json=data, needs_review_sections=flagged)
