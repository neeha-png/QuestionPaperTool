"""Tests assemble.py with a synthetic extraction result (no API call), covering every
question kind including a missing-icon case and an irregular diagram."""
import os
from paper_builder import PaperBuilder
from assemble import assemble_paper

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)

# A literal stand-in for a school's config — not loaded from templates/*.json, since
# that file is now just a one-time migration seed (see migrate_v1_to_v2.py), not live
# config a test should depend on.
tpl_cfg = {
    "school_name": "JOHNSON KIDS SCHOOL",
    "logo_path": "templates/johnson_kids_school_logo.jpeg",
}

fake_extraction = {
    "class_name": "2", "subject": "EVS",
    "sections": [
        {"roman": "I", "title": "Read the passage and answer:", "marks": "2x3=6M",
         "needs_review": False, "review_note": None, "kind": "plain_with_lines",
         "items": ["What is health?", "Name a healthy food."],
         "passage": "Health is a state of complete physical, mental, and social well-being."},
        {"roman": "II", "title": "Choose the correct answer:", "marks": "2x1=2M",
         "needs_review": False, "review_note": None, "kind": "mcq",
         "items": [{"question": "Water is", "options": ["Solid", "Liquid", "Gas"]}]},
        {"roman": "III", "title": "Match the following:", "marks": "2M",
         "needs_review": False, "review_note": None, "kind": "match",
         "items": {"left": ["1. Cow", "2. Hen"], "right": ["a. Milk", "b. Egg"]}},
        {"roman": "IV", "title": "Complete the word web:", "marks": "4M",
         "needs_review": False, "review_note": None, "kind": "diagram",
         "items": {"shape": "radial", "center_or_root": "Seasons",
                    "branches": ["Summer", "Winter", "Spring", "Autumn"]}},
        {"roman": "V", "title": "Name the following pictures:", "marks": "2M",
         "needs_review": False, "review_note": None, "kind": "named_picture",
         "items": ["hand", "a very specific never-sourced doohickey"]},
        {"roman": "VI", "title": "Reading:", "marks": "5M",
         "needs_review": False, "review_note": None, "kind": "heading_only", "items": None},
        {"roman": "VII", "title": "State whether true or false:", "marks": "2x1=2M",
         "needs_review": False, "review_note": None, "kind": "true_false",
         "items": ["The sun rises in the west.", "Water boils at 100 degrees Celsius."]},
        {"roman": "VIII", "title": "Match the correct emotions:", "marks": "2M",
         "needs_review": False, "review_note": None, "kind": "picture_match",
         "items": {"left": ["sad", "a never-sourced emotion"],
                    "terms": ["sad", "a never-sourced emotion"]}},
    ],
}

paper, missing_icons = assemble_paper(
    fake_extraction, tpl_cfg, class_name="2", subject="EVS",
    assessment_title="EVS Question Paper", marks_total=50,
    logo_abs_path=os.path.join(ROOT, tpl_cfg["logo_path"]),
)

print("Missing icons:", missing_icons)
assert missing_icons == [
    ("V", "a very specific never-sourced doohickey"),
    ("VIII", "a never-sourced emotion"),
]

out_path = os.path.join(HERE, "_test_assemble_output.docx")
PaperBuilder(paper).build(out_path)
print("Built:", out_path)

from docx import Document
d = Document(out_path)
texts = [p.text for p in d.paragraphs if p.text.strip()]
assert any("doohickey" in t for t in texts), "missing-icon label not surfaced in output"
assert any("well-being" in t for t in texts), "passage text not rendered as a paragraph"
assert not any("well-being" in c.text for t in d.tables for row in t.rows for c in row.cells), \
    "passage must render as a paragraph, not get pulled into a table"
assert any(t == "The sun rises in the west.\t(    )" for t in texts), \
    "true_false item missing its trailing answer bracket"
assert any(c.text == "sad" for t in d.tables for row in t.rows for c in row.cells), \
    "picture_match left-hand word missing"
assert any("never-sourced emotion" in c.text and "no icon yet" in c.text
           for t in d.tables for row in t.rows for c in row.cells), \
    "picture_match missing-icon placeholder not rendered in its table cell"
sad_cell = next(c for t in d.tables for row in t.rows for c in row.cells
                 if any(run.text == "sad" for p in c.paragraphs for run in p.runs))
sad_row_cells = sad_cell._tc.getparent()
assert sad_row_cells.xpath(".//pic:pic"), \
    "picture_match found-icon row has no embedded picture"
print("PASSED")
