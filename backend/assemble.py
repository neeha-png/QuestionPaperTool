"""
Converts extraction.py's raw JSON into a paper_builder.Paper, generating any diagram
images along the way and reporting which named_picture terms are missing from the icon
library (so the caller can ask the teacher to supply one, rather than guessing).
"""

import os
import re
import uuid

from paper_builder import Template, PaperMeta, Section, Question, Paper
from diagrams import draw_radial_word_web, draw_tree, lookup_icon

# extraction sometimes echoes the question's own numbering into the term itself
# (e.g. "1. Vegetable" instead of "Vegetable") — strip it before matching against
# the icon library, which is keyed on the bare term.
_LEADING_NUMBER_RE = re.compile(r"^\s*[\(\[]?\d+[\)\].:]?\s*")


def _clean_term(term: str) -> str:
    return _LEADING_NUMBER_RE.sub("", term).strip()


_ROMAN_VALUES = {"I": 1, "V": 5, "X": 10, "L": 50, "C": 100, "D": 500, "M": 1000}


def _roman_to_int(roman: str) -> int:
    """Best-effort Roman numeral -> int, so sections can be ordered correctly even
    when extraction returns them out of order (common with multi-photo uploads where
    pages aren't read in a strict sequence). Unparseable input sorts to the end rather
    than crashing — a missing/odd numeral shouldn't block the whole document."""
    s = roman.strip().upper().rstrip(".")
    if not s:
        return 10**9
    total = 0
    prev = 0
    for ch in reversed(s):
        val = _ROMAN_VALUES.get(ch)
        if val is None:
            return 10**9
        total += -val if val < prev else val
        prev = max(prev, val)
    return total


_TRAILING_LETTER_RE = re.compile(r"([A-Za-z])\s*$")
_ANY_DIGITS_RE = re.compile(r"\d+")


def _section_sort_key(label: str) -> int:
    """Generalizes _roman_to_int to whatever section_label_style a model paper actually
    uses -- not every school labels sections "I", "II", ... (e.g. "SECTION-A",
    "SECTION D" for a letter-style paper). Tries roman numerals first (today's only
    convention), then a trailing letter (A/B/C/D -> 1/2/3/4), then any digits in the
    label, in that order; a label none of these match sorts to the end via the same
    unparseable sentinel _roman_to_int already used, relying on Python's stable sort to
    preserve extraction's own original ordering for those."""
    roman_val = _roman_to_int(label)
    if roman_val != 10**9:
        return roman_val
    m = _TRAILING_LETTER_RE.search(label.strip())
    if m:
        return ord(m.group(1).upper()) - ord("A") + 1
    m = _ANY_DIGITS_RE.search(label)
    if m:
        return int(m.group(0))
    return 10**9

GENERATED_DIR = os.path.join(os.path.dirname(__file__), "generated")
os.makedirs(GENERATED_DIR, exist_ok=True)


def assemble_paper(extraction_json: dict, template_cfg: dict, class_name: str, subject: str,
                    assessment_title: str, marks_total: int, logo_abs_path: str):
    template = Template(
        school_name=template_cfg["school_name"],
        logo_path=logo_abs_path,
        assessment_title=assessment_title,
        marks_total=marks_total,
        logo_position=template_cfg.get("logo_position") or "left",
        numbering_scope=template_cfg.get("numbering_scope") or "per_section",
    )
    meta = PaperMeta(class_name=class_name, subject=subject)

    sections = []
    missing_icons = []  # list of (section_roman, term)

    ordered_sections = sorted(
        extraction_json.get("sections", []),
        key=lambda s: _roman_to_int(s.get("roman", "")),
    )
    for s in ordered_sections:
        kind = s["kind"]
        items = s.get("items")
        questions = []

        if kind in ("plain", "plain_with_lines", "true_false"):
            questions.append(Question(kind=kind, items=items, item_marks=s.get("item_marks")))

        elif kind == "two_col":
            # items is a flat list; pair them up for the two-column renderer
            pairs = []
            for i in range(0, len(items), 2):
                left = items[i]
                right = items[i + 1] if i + 1 < len(items) else ""
                pairs.append((left, right))
            questions.append(Question(kind="two_col", items=pairs))

        elif kind == "match":
            questions.append(Question(kind="match", items=(items["left"], items["right"])))

        elif kind == "picture_match":
            # Table-based, unlike named_picture's independent items -- a missing icon
            # can't be pulled out into its own picture_blank box without breaking the
            # row alignment the student needs to actually do the matching exercise, so a
            # missing term stays as None in the parallel list and the renderer shows an
            # inline "no icon yet" placeholder in that one cell instead.
            right_paths = []
            for raw_term in items["terms"]:
                term = _clean_term(raw_term)
                path = lookup_icon(term)
                if path is None:
                    missing_icons.append((s["roman"], term))
                right_paths.append((term, path))
            questions.append(Question(kind="picture_match", items=(items["left"], right_paths)))

        elif kind == "mcq":
            mcq_items = [(it["question"], it["options"]) for it in items]
            questions.append(Question(kind="mcq", items=mcq_items, item_marks=s.get("item_marks")))

        elif kind == "named_picture":
            found, missing = [], []
            for i, raw_term in enumerate(items, start=1):
                term = _clean_term(raw_term)
                path = lookup_icon(term)
                if path is None:
                    missing_icons.append((s["roman"], term))
                    missing.append((i, term))
                else:
                    found.append((f"({i})", path))
            if found:
                questions.append(Question(kind="named_picture", items=found))
            for i, term in missing:
                questions.append(Question(kind="picture_blank"))
                # labeled with the term so the teacher knows what to draw/upload for it
                questions[-1].items = [f"({i}) {term} — no icon in the library yet"]

        elif kind == "picture_fill_blank":
            resolved = []
            for it in items:
                term = _clean_term(it.get("term", ""))
                path = lookup_icon(term) if term else None
                if path is None:
                    missing_icons.append((s["roman"], term or "(unspecified picture)"))
                resolved.append({
                    "before": it.get("before", ""),
                    "after": it.get("after", ""),
                    "icon_path": path,
                })
            questions.append(Question(kind="picture_fill_blank", items=resolved))

        elif kind == "picture_blank":
            questions.append(Question(kind="picture_blank"))

        elif kind == "diagram":
            shape = items.get("shape")
            out_path = os.path.join(GENERATED_DIR, f"diagram_{uuid.uuid4().hex}.png")
            if shape == "radial":
                draw_radial_word_web(items["center_or_root"], items["branches"], out_path)
                questions.append(Question(kind="diagram", picture_path=out_path))
            elif shape == "tree":
                draw_tree(items["root"], items["categories"], items["leaves_per_category"], out_path)
                questions.append(Question(kind="diagram", picture_path=out_path))
            else:
                # irregular shape: nothing we can render — caller must supply a cropped
                # photo instead (see PLAN.md "Round 2" decision); surface as a flag.
                s["needs_review"] = True
                note = s.get("review_note") or ""
                s["review_note"] = (note + " [diagram shape not recognized — needs a "
                                     "cropped photo of the original instead]").strip()
                questions.append(Question(kind="picture_blank"))

        elif kind == "heading_only":
            questions.append(Question(kind="heading_only"))

        else:
            raise ValueError(f"Unknown extraction kind: {kind}")

        sections.append(Section(
            roman=s["roman"], title=s["title"], marks=s.get("marks") or "", questions=questions,
            reference_table=s.get("reference_table") or None,
            passage=s.get("passage") or None,
        ))

    paper = Paper(template=template, meta=meta, sections=sections)
    return paper, missing_icons
