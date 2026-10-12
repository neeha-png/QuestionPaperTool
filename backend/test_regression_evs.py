"""
Regression test: rebuild the Class 2 EVS paper through the generalized PaperBuilder and
confirm it still produces a valid, structurally-correct document. This is the paper we
already know the "correct" shape for (hand-built and user-approved this session), so it's
the natural check that generalizing build_paper.py into paper_builder.py didn't lose
anything.
"""
import os
from docx import Document
from paper_builder import Template, PaperMeta, Section, Question, Paper, PaperBuilder
from diagrams import draw_tree, lookup_icon

HERE = os.path.dirname(__file__)
ROOT = os.path.dirname(HERE)

# A literal stand-in for a school's config — see test_assemble.py for why this isn't
# loaded from templates/*.json anymore.
template = Template(
    school_name="JOHNSON KIDS SCHOOL",
    logo_path=os.path.join(ROOT, "templates", "johnson_kids_school_logo.jpeg"),
    assessment_title="EVS Question Paper",
    marks_total=50,
)
meta = PaperMeta(class_name="2", subject="EVS")

tree_path = os.path.join(HERE, "_test_tree.png")
draw_tree("Kind of Food", ["Energy giving\nfood", "", ""], 2, tree_path)

sections = [
    Section("I", "Answer the following questions:", "5x2=10M", [
        Question("plain_with_lines", items=[
            "1. Write two ways to keep yourself healthy?",
            "2. Give the functions of Brain, lungs?",
            "3. What is a Nuclear Family?",
            "4. Why do we need food?",
            "5. What are the two types of houses?",
        ]),
    ]),
    Section("II", "Choose the correct answer from the following:", "5x1=5M", [
        Question("mcq", items=[
            ("1. The baby of the hen is", ["(a) Chick", "(b) Egg", "(c) Cock"]),
            ("2. It is an internal organ of our body", ["(a) Eyes", "(b) Stomach", "(c) Nose"]),
            ("3. A __________ family is a big family.", ["(a) Nuclear", "(b) Single-Parent", "(c) Joint"]),
            ("4. It is __________ an energy-giving food.", ["(a) Fruits", "(b) Pulses", "(c) Rice"]),
            ("5. These houses float on water.", ["(a) House boat", "(b) Caravan", "(c) Flat"]),
        ]),
    ]),
    Section("III", "Fill in the blanks:", "5M", [
        Question("plain", items=[
            "1. We use __________ to hold things.",
            "2. Our __________ provides us love, protection and guidance.",
            "3. People who eat only plants and milk products are called __________.",
            "4. We cook food in the __________.",
            "5. __________ is a kutcha house.",
        ]),
    ]),
    Section("IV", "Unscramble words:", "3M", [
        Question("plain", items=[
            "1. gorw - __________", "2. chldiern - __________", "3. orgnsa - __________",
        ]),
    ]),
    Section("V", "Missing letter:", "5M", [
        Question("plain", items=[
            "1. p_t_rn_l", "2. m_a_s", "3. p_c_a", "4. br_o_", "5. m_th_r",
        ]),
    ]),
    Section("VI", "Match the following:", "4M", [
        Question("match", items=[
            (["1. Mop and Broom", "2. Caravan", "3. Architect", "4. House boats"],
             ["a. House on wheels", "b. Srinagar", "c. Clean the house", "d. Designs the house"]),
        ][0]),
    ]),
    Section("VII", "Complete the word web:", "5M", [
        Question("diagram", picture_path=tree_path),
    ]),
    Section("VIII", "Name the following pictures:", "5M", [
        Question("named_picture", items=[
            (f"({i})", lookup_icon(term))
            for i, term in enumerate(["vegetable", "igloo", "chilly", "hand", "tent"], start=1)
        ]),
    ]),
    Section("IX", "Name the food items that you usually eat:", "3M", [
        Question("plain", items=[
            "(1) Break-Fast - __________", "(2) Lunch - __________", "(3) Dinner - __________",
        ]),
    ]),
]

paper = Paper(template=template, meta=meta, sections=sections)
out_path = os.path.join(HERE, "_test_evs_output.docx")
PaperBuilder(paper).build(out_path)

# --- verify ---
d = Document(out_path)
assert len(d.tables) >= 1, "expected tables in output"
texts = [p.text for p in d.paragraphs if p.text.strip()]
assert any(t.startswith("I. Answer") for t in texts), "section I missing"
assert any(t.startswith("IX.") for t in texts), "section IX missing"
print("Regression test PASSED —", out_path)
print("Paragraph count:", len(d.paragraphs), "Table count:", len(d.tables))
