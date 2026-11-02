"""
Generates a polished .docx exam paper from structured content.

This module is a generalized port of the hand-written build_paper*.py scripts produced
during manual iteration on three real papers (Class 3 English, Class 2 English, Class 2
EVS). Every formatting rule here was arrived at by trial and error against real teacher
feedback — see PLAN.md in the project root for the history. Nothing here should be
"simplified" without re-checking against that history; several of these choices look
over-engineered in isolation but exist because the obvious simpler approach broke in
Word (see the tblW/floating-image/VML-line notes inline below).
"""

from dataclasses import dataclass, field
from typing import Optional
from docx import Document
from docx.shared import Pt, Cm, Inches, Emu
from docx.enum.text import WD_ALIGN_PARAGRAPH, WD_TAB_ALIGNMENT
from docx.enum.table import WD_TABLE_ALIGNMENT
from docx.oxml.ns import qn
from docx.oxml import OxmlElement


# ---------------------------------------------------------------------------
# Low-level OOXML helpers (all empirically necessary — see module docstring)
# ---------------------------------------------------------------------------

def remove_table_borders(table):
    tblPr = table._tbl.tblPr
    borders = OxmlElement('w:tblBorders')
    for edge in ('top', 'left', 'bottom', 'right', 'insideH', 'insideV'):
        el = OxmlElement(f'w:{edge}')
        el.set(qn('w:val'), 'nil')
        borders.append(el)
    tblPr.append(borders)


def set_fixed_table_width(table, width):
    # tblLayout=fixed + explicit column/cell widths isn't enough on its own — a table's
    # own overall width declaration defaults to type="auto" w="0", which some Word
    # versions still honor over the fixed layout, shrinking/misplacing the table.
    table.autofit = False
    tblPr = table._tbl.tblPr
    tblW = tblPr.find(qn('w:tblW'))
    if tblW is None:
        tblW = OxmlElement('w:tblW')
        tblPr.insert(0, tblW)
    tblW.set(qn('w:type'), 'dxa')
    tblW.set(qn('w:w'), str(Emu(int(width)).twips))


def set_page_border(section, size=8, space=24, color='000000'):
    sectPr = section._sectPr
    pgBorders = OxmlElement('w:pgBorders')
    pgBorders.set(qn('w:offsetFrom'), 'page')
    for edge in ('top', 'left', 'bottom', 'right'):
        el = OxmlElement(f'w:{edge}')
        el.set(qn('w:val'), 'single')
        el.set(qn('w:sz'), str(size))
        el.set(qn('w:space'), str(space))
        el.set(qn('w:color'), color)
        pgBorders.append(el)
    sectPr.append(pgBorders)


def add_divider_border(paragraph):
    # Plain paragraph bottom border. This is deliberately NOT a table or a drawn line —
    # both were tried and failed (table: tblW auto/0 bug plus float-image wrap conflicts;
    # VML line: rendered ~0.33in longer than its own specified coordinate, unexplained).
    # A paragraph border just works IF nothing else (like a floating image) is sharing
    # its row — keep the header's logo in its own table cell, never a floating/wrapped
    # image, or this regresses.
    pPr = paragraph._p.get_or_add_pPr()
    pBdr = OxmlElement('w:pBdr')
    bottom = OxmlElement('w:bottom')
    bottom.set(qn('w:val'), 'single')
    bottom.set(qn('w:sz'), '6')
    bottom.set(qn('w:space'), '1')
    bottom.set(qn('w:color'), '000000')
    pBdr.append(bottom)
    pPr.append(pBdr)


# ---------------------------------------------------------------------------
# Structured input model
# ---------------------------------------------------------------------------

@dataclass
class Template:
    school_name: str
    logo_path: str
    assessment_title: str  # e.g. "Summative Assessment – 1 2026-27" or "EVS Question Paper"
    marks_total: int       # the school's fixed standard total for this template, if known
    logo_position: str = "left"  # "left" | "center" | "right" -- see _build_header()
    numbering_scope: str = "per_section"  # "per_section" | "continuous" -- see build()


@dataclass
class PaperMeta:
    class_name: str        # e.g. "3"
    subject: str            # e.g. "English"


@dataclass
class Question:
    kind: str                       # "plain" | "two_col" | "match" | "picture_match" | "mcq" | "picture_blank" | "named_picture" | "picture_fill_blank" | "diagram" | "heading_only"
    items: list = field(default_factory=list)   # meaning depends on `kind`, see build_section
    picture_path: Optional[str] = None           # for kind="diagram"
    item_marks: Optional[list] = None            # parallel to `items`: per-item marks text
                                                  # (e.g. "1m"), only when the model paper's
                                                  # marks_granularity is "per_question"


@dataclass
class Section:
    roman: str
    title: str
    marks: str
    questions: list = field(default_factory=list)  # list[Question]
    reference_table: Optional[list] = None  # 2D list[list[str]], a reference grid shown above the section's blanks
    passage: Optional[str] = None  # a block of prose (e.g. a reading passage) shown above the section's blanks


@dataclass
class Paper:
    template: Template
    meta: PaperMeta
    sections: list = field(default_factory=list)  # list[Section]


# ---------------------------------------------------------------------------
# Builder
# ---------------------------------------------------------------------------

class PaperBuilder:
    def __init__(self, paper: Paper):
        self.paper = paper
        self.doc = Document()
        style = self.doc.styles['Normal']
        style.font.name = 'Times New Roman'
        style.font.size = Pt(12)

        section = self.doc.sections[0]
        section.top_margin = Inches(0.5)
        section.bottom_margin = Inches(0.5)
        section.left_margin = Inches(0.5)
        section.right_margin = Inches(0.5)
        set_page_border(section)

        self.section = section
        self.usable_width = section.page_width - section.left_margin - section.right_margin

    # -- header -------------------------------------------------------------

    def _build_header(self):
        tpl = self.paper.template
        meta = self.paper.meta
        section = self.section
        usable_width = self.usable_width

        section.different_first_page_header_footer = True
        first_header = section.first_page_header
        first_header.paragraphs[0].text = ""

        self._build_logo_title_block(first_header, tpl, usable_width)

        first_header.add_paragraph()

        def field_line(left, right):
            p = first_header.add_paragraph()
            p.paragraph_format.tab_stops.add_tab_stop(usable_width, alignment=WD_TAB_ALIGNMENT.RIGHT)
            r = p.add_run(f"{left}\t{right}")
            r.bold = True
            return p

        field_line(f"Class: {meta.class_name}", f"Subject: {meta.subject}")
        field_line("Name: ______________________", f"Marks: {tpl.marks_total}")

        section.header.paragraphs[0].text = ""

        divider_p = self.doc.add_paragraph()
        add_divider_border(divider_p)

    def _build_logo_title_block(self, first_header, tpl, usable_width):
        """logo_position comes from the school's own model paper (captured by
        extraction.py's pattern analysis, or defaulted to "left" for schools set up
        before that existed) -- matches wherever that school actually places its logo,
        rather than forcing every school into the one layout this was originally
        hand-tuned for."""
        if tpl.logo_position == "center":
            logo_p = first_header.paragraphs[0]
            logo_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            logo_p.add_run().add_picture(tpl.logo_path, height=Inches(0.7))

            def title_line(text, size):
                p = first_header.add_paragraph()
                p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                r = p.add_run(text)
                r.bold = True
                r.font.size = Pt(size)
                return p

            title_line(tpl.school_name, 16)
            title_line(tpl.assessment_title, 12)
            return

        logo_col_width = Inches(1.3)
        title_col_width = usable_width - logo_col_width
        logo_idx, title_idx = (1, 0) if tpl.logo_position == "right" else (0, 1)

        top_table = first_header.add_table(rows=1, cols=2, width=usable_width)
        remove_table_borders(top_table)
        set_fixed_table_width(top_table, usable_width)
        col_widths = [None, None]
        col_widths[logo_idx] = logo_col_width
        col_widths[title_idx] = title_col_width
        top_table.columns[0].width = col_widths[0]
        top_table.columns[1].width = col_widths[1]
        top_table.rows[0].cells[0].width = col_widths[0]
        top_table.rows[0].cells[1].width = col_widths[1]

        logo_cell = top_table.cell(0, logo_idx)
        logo_p = logo_cell.paragraphs[0]
        logo_p.alignment = WD_ALIGN_PARAGRAPH.RIGHT if tpl.logo_position == "right" else WD_ALIGN_PARAGRAPH.LEFT
        logo_p.add_run().add_picture(tpl.logo_path, height=Inches(0.7))

        title_cell = top_table.cell(0, title_idx)

        def title_line(text, size, first=False):
            p = title_cell.paragraphs[0] if first else title_cell.add_paragraph()
            p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            r = p.add_run(text)
            r.bold = True
            r.font.size = Pt(size)
            return p

        title_line(tpl.school_name, 16, first=True)
        title_line(tpl.assessment_title, 12)

    # -- section helpers ------------------------------------------------

    def _section_title(self, roman, text, marks):
        p = self.doc.add_paragraph()
        p.paragraph_format.space_before = Pt(10)
        p.paragraph_format.space_after = Pt(4)
        p.paragraph_format.tab_stops.add_tab_stop(self.usable_width, alignment=WD_TAB_ALIGNMENT.RIGHT)
        r = p.add_run(f"{roman}. {text}\t{marks}")
        r.bold = True

    def _reference_table(self, grid):
        # A literal reference grid (e.g. letters to build words from) the student reads
        # from — unlike every other table in this document, it needs visible borders so
        # each cell reads as a distinct reference cell, not a layout trick.
        if not grid:
            return
        rows, cols = len(grid), max(len(r) for r in grid)
        table = self.doc.add_table(rows=rows, cols=cols)
        table.style = 'Table Grid'
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        for i, row in enumerate(grid):
            for j in range(cols):
                cell = table.cell(i, j)
                cell.text = row[j] if j < len(row) else ""
                cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
        self.doc.add_paragraph()

    def _passage(self, text):
        # A reading passage is flowing prose, not a grid of discrete cells — render it as
        # a normal justified paragraph, not a table (a table-per-line was the bug this
        # fixed: see PLAN.md/the extraction prompt for why a passage needs its own field
        # instead of being forced through "reference_table").
        if not text:
            return
        p = self.doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.6)
        p.paragraph_format.space_after = Pt(8)
        p.alignment = WD_ALIGN_PARAGRAPH.JUSTIFY
        p.add_run(text)

    def _plain_para(self, text, indent=Cm(0.6), with_answer_line=False, number=None, marks=None):
        p = self.doc.add_paragraph()
        p.paragraph_format.left_indent = indent
        p.paragraph_format.space_after = Pt(6)
        prefix = f"{number}. " if number is not None else ""
        if marks:
            p.paragraph_format.tab_stops.add_tab_stop(
                self.usable_width - indent, alignment=WD_TAB_ALIGNMENT.RIGHT)
            p.add_run(f"{prefix}{text}\t{marks}")
        else:
            p.add_run(f"{prefix}{text}")
        if with_answer_line:
            lp = self.doc.add_paragraph()
            lp.paragraph_format.left_indent = indent
            lp.paragraph_format.space_after = Pt(6)
            lp.add_run("_" * 60)

    def _either_or_para(self, number, a_text, b_text, indent=Cm(0.6), with_answer_line=False, marks=None):
        # Two alternative full questions under one shared number, with a centered "Or"
        # divider between them -- matches how real papers print this (e.g. "4. A. ...
        # Or B. ...") rather than flattening both choices into one run-on sentence.
        self._plain_para(f"A. {a_text}", indent=indent, number=number, marks=marks)
        op = self.doc.add_paragraph()
        op.alignment = WD_ALIGN_PARAGRAPH.CENTER
        op.paragraph_format.space_after = Pt(4)
        r = op.add_run("Or")
        r.italic = True
        self._plain_para(f"B. {b_text}", indent=indent)
        if with_answer_line:
            lp = self.doc.add_paragraph()
            lp.paragraph_format.left_indent = indent
            lp.paragraph_format.space_after = Pt(6)
            lp.add_run("_" * 60)

    def _two_col_table(self, items):
        table = self.doc.add_table(rows=len(items), cols=2)
        table.autofit = True
        remove_table_borders(table)
        for i, (left, right) in enumerate(items):
            table.cell(i, 0).text = left
            table.cell(i, 1).text = right
        self.doc.add_paragraph()

    def _match_table(self, pairs_a, pairs_b, header_a="A", header_b="B"):
        rows = max(len(pairs_a), len(pairs_b)) + 1
        table = self.doc.add_table(rows=rows, cols=3)
        remove_table_borders(table)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.cell(0, 0).text = header_a
        table.cell(0, 2).text = header_b
        for c in (table.cell(0, 0), table.cell(0, 2)):
            for run in c.paragraphs[0].runs:
                run.bold = True
        for i, a in enumerate(pairs_a, start=1):
            table.cell(i, 0).text = a
            cell = table.cell(i, 1)
            cell.text = "(    )"
            cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
        for i, b in enumerate(pairs_b, start=1):
            table.cell(i, 2).text = b
        table.columns[1].width = Cm(1.5)
        for row in table.rows:
            row.cells[1].width = Cm(1.5)
        self.doc.add_paragraph()

    def _picture_match_table(self, pairs_a, pairs_b, header_a="A", header_b="B"):
        # Same structure as _match_table (word | blank bracket | right-hand column), but
        # column C holds an icon instead of text -- pairs_b is [(term, icon_path), ...],
        # icon_path is None when that term has no icon in the library yet, shown as an
        # inline placeholder rather than breaking the row out of the table (see
        # assemble.py's picture_match branch for why it has to stay in the row).
        rows = max(len(pairs_a), len(pairs_b)) + 1
        table = self.doc.add_table(rows=rows, cols=3)
        remove_table_borders(table)
        table.alignment = WD_TABLE_ALIGNMENT.CENTER
        table.cell(0, 0).text = header_a
        table.cell(0, 2).text = header_b
        for c in (table.cell(0, 0), table.cell(0, 2)):
            for run in c.paragraphs[0].runs:
                run.bold = True
        for i, a in enumerate(pairs_a, start=1):
            table.cell(i, 0).text = a
            cell = table.cell(i, 1)
            cell.text = "(    )"
            cell.paragraphs[0].alignment = WD_ALIGN_PARAGRAPH.CENTER
        for i, (term, icon_path) in enumerate(pairs_b, start=1):
            cell = table.cell(i, 2)
            if icon_path:
                cell.paragraphs[0].add_run().add_picture(icon_path, height=Cm(1.2))
            else:
                r = cell.paragraphs[0].add_run(f"[ {term} — no icon yet ]")
                r.italic = True
        table.columns[1].width = Cm(1.5)
        for row in table.rows:
            row.cells[1].width = Cm(1.5)
        self.doc.add_paragraph()

    def _mcq_block(self, items, numbers, item_marks=None):
        # items: list of (question_text, [options]); numbers: the question number to
        # print for each item, same length as items (lets the caller control per-section
        # vs continuous numbering without this method needing to know which).
        for idx, (i, (q, opts)) in enumerate(zip(numbers, items)):
            marks = item_marks[idx] if item_marks else None
            p = self.doc.add_paragraph()
            p.paragraph_format.left_indent = Cm(0.6)
            p.paragraph_format.space_after = Pt(2)
            p.paragraph_format.tab_stops.add_tab_stop(
                self.usable_width - Cm(0.6), alignment=WD_TAB_ALIGNMENT.RIGHT)
            bracket = f"{marks}  (    )" if marks else "(    )"
            p.add_run(f"{i}. {q}\t{bracket}")
            lettered = "     ".join(f"({chr(97 + j)}) {opt}" for j, opt in enumerate(opts))
            self._plain_para(lettered, indent=Cm(1.0))

    def _true_false_para(self, text, marks=None):
        # Same right-aligned "(    )" bracket as the MCQ answer blank, but no option
        # list below and no leading number -- matches the convention this is always
        # printed in (e.g. "Choose the correct answer... True or False").
        p = self.doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.6)
        p.paragraph_format.space_after = Pt(6)
        p.paragraph_format.tab_stops.add_tab_stop(
            self.usable_width - Cm(0.6), alignment=WD_TAB_ALIGNMENT.RIGHT)
        bracket = f"{marks}  (    )" if marks else "(    )"
        p.add_run(f"{text}\t{bracket}")

    def _named_picture_grid(self, items, per_row=2):
        # items: list of (label, icon_path). Lays out `per_row` icon+blank pairs
        # side by side per table row instead of one full-width row per picture --
        # a "name the pictures" section is usually several same-sized items, and
        # stacking them one-per-line burns pages for no reason.
        n_rows = (len(items) + per_row - 1) // per_row
        table = self.doc.add_table(rows=n_rows, cols=per_row * 2)
        remove_table_borders(table)
        set_fixed_table_width(table, self.usable_width)
        icon_col_width = Cm(2.4)
        label_col_width = (self.usable_width - icon_col_width * per_row) // per_row
        col_widths = [icon_col_width, label_col_width] * per_row
        for c, w in enumerate(col_widths):
            table.columns[c].width = w
        for idx, (label, icon_path) in enumerate(items):
            r, pair = divmod(idx, per_row)
            icon_cell = table.cell(r, pair * 2)
            icon_cell.width = icon_col_width
            icon_p = icon_cell.paragraphs[0]
            icon_p.alignment = WD_ALIGN_PARAGRAPH.CENTER
            icon_p.add_run().add_picture(icon_path, width=Cm(2.0))
            label_cell = table.cell(r, pair * 2 + 1)
            label_cell.width = label_col_width
            label_cell.paragraphs[0].add_run(f"{label} ______________")
        self.doc.add_paragraph()

    def _picture_fill_blank_item(self, before, after, icon_path):
        # A sentence with a picture sitting mid-sentence (e.g. "The ___ is in the box.")
        # shown once with the real picture inline, then again below with a blank — the
        # student writes the word into the blank. Different from named_picture, which is
        # a plain numbered list of items to label, not sentences.
        before = (before or "").strip()
        after = (after or "").strip()

        p = self.doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.6)
        p.paragraph_format.space_after = Pt(2)
        if before:
            p.add_run(before + "  ")
        if icon_path:
            p.add_run().add_picture(icon_path, height=Cm(0.9))
        else:
            r = p.add_run("[ picture ]")
            r.italic = True
        if after:
            p.add_run("  " + after)

        bp = self.doc.add_paragraph()
        bp.paragraph_format.left_indent = Cm(0.6)
        bp.paragraph_format.space_after = Pt(10)
        blank_text = "  ".join(x for x in [before, "_" * 15, after] if x)
        bp.add_run(blank_text)

    def _picture_blank(self, label="[ Insert picture here ]"):
        p = self.doc.add_paragraph()
        p.paragraph_format.left_indent = Cm(0.6)
        r = p.add_run(label)
        r.italic = True
        box_table = self.doc.add_table(rows=1, cols=1)
        remove_table_borders(box_table)
        box_table.rows[0].height = Cm(3)
        box_table.cell(0, 0).text = ""
        self.doc.add_paragraph()

    def _diagram(self, picture_path, width_in=6.0):
        p = self.doc.add_paragraph()
        p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run().add_picture(picture_path, width=Inches(width_in))
        self.doc.add_paragraph()

    # -- public API -------------------------------------------------------------

    def build(self, out_path):
        self._build_header()
        continuous = self.paper.template.numbering_scope == "continuous"
        counter = 1
        last_section_key = None
        for section in self.paper.sections:
            section_key = (section.roman, section.title)
            if section_key != last_section_key:
                self._section_title(section.roman, section.title, section.marks)
                last_section_key = section_key
                if not continuous:
                    counter = 1  # a new subject/section starts its own run of numbers
            if section.passage:
                self._passage(section.passage)
            if section.reference_table:
                self._reference_table(section.reference_table)
            for q in section.questions:
                item_marks = q.item_marks
                if q.kind == "plain":
                    for i, item in enumerate(q.items):
                        marks = item_marks[i] if item_marks else None
                        if isinstance(item, dict):
                            self._either_or_para(counter, item.get("a", ""), item.get("b", ""), marks=marks)
                        else:
                            self._plain_para(item, with_answer_line=False, number=counter, marks=marks)
                        counter += 1
                elif q.kind == "plain_with_lines":
                    for i, item in enumerate(q.items):
                        marks = item_marks[i] if item_marks else None
                        if isinstance(item, dict):
                            self._either_or_para(counter, item.get("a", ""), item.get("b", ""),
                                                  with_answer_line=True, marks=marks)
                        else:
                            self._plain_para(item, with_answer_line=True, number=counter, marks=marks)
                        counter += 1
                elif q.kind == "true_false":
                    for item in q.items:
                        self._true_false_para(item)
                elif q.kind == "two_col":
                    self._two_col_table(q.items)
                elif q.kind == "match":
                    pairs_a, pairs_b = q.items
                    self._match_table(pairs_a, pairs_b)
                elif q.kind == "picture_match":
                    pairs_a, pairs_b = q.items
                    self._picture_match_table(pairs_a, pairs_b)
                elif q.kind == "mcq":
                    numbers = list(range(counter, counter + len(q.items)))
                    self._mcq_block(q.items, numbers, item_marks=item_marks)
                    counter += len(q.items)
                elif q.kind == "named_picture":
                    self._named_picture_grid(q.items)
                elif q.kind == "picture_fill_blank":
                    for item in q.items:
                        self._picture_fill_blank_item(
                            item.get("before", ""), item.get("after", ""), item.get("icon_path"))
                elif q.kind == "picture_blank":
                    if q.items:
                        self._picture_blank(label=f"{q.items[0]}  [ Insert picture here ]")
                    else:
                        self._picture_blank()
                elif q.kind == "diagram":
                    self._diagram(q.picture_path)
                elif q.kind == "heading_only":
                    pass
                else:
                    raise ValueError(f"Unknown question kind: {q.kind}")
        self.doc.save(out_path)
        return out_path
