// Read-only "Preview" renderer (confirmed mockup step 3, between Review and Download) —
// a visual approximation of the actual printed .docx, built straight from the same
// `extraction` object the review editor edits. Not pixel-perfect (that's what the real
// generated document is for) — just enough for a teacher to sanity-check header/sections/
// marks before spending a Gemini-backed generate call. Depends on `lookupIconPreview`
// from review_editor.js, loaded on the same page.

// Mirrors paper_builder.py's _build_header()/_build_logo_title_block() layout exactly
// (logo left/center/right per the school's own convention, then two tab-aligned field
// lines) — Preview's whole job is to match the real .docx, not invent its own design.
function previewHeaderHtml(header) {
  const logoHtml = header.logo_url
    ? `<img src="${header.logo_url}" alt="${escapePreview(header.school_name || "Your school")}'s logo" style="height:52px; max-width:100px; object-fit:contain;">`
    : `<div style="height:52px; width:66px; border:1.5px dashed var(--border); border-radius:var(--radius-sm); display:flex; align-items:center; justify-content:center; font-size:9px; color:var(--text-muted); text-align:center; flex-shrink:0;">NO<br>LOGO</div>`;
  const titleHtml = `
    <div style="flex:1; text-align:center;">
      <div style="font-family:'Baloo 2',sans-serif; font-weight:700; font-size:16px;">${escapePreview(header.school_name || "")}</div>
      <div style="font-size:13px; margin-top:2px;">${escapePreview(header.assessment_title || "")}</div>
    </div>`;

  let logoTitleHtml;
  if (header.logo_position === "center") {
    logoTitleHtml = `
      <div style="display:flex; flex-direction:column; align-items:center; gap:6px;">
        ${logoHtml}
        <div style="text-align:center;">
          <div style="font-family:'Baloo 2',sans-serif; font-weight:700; font-size:16px;">${escapePreview(header.school_name || "")}</div>
          <div style="font-size:13px; margin-top:2px;">${escapePreview(header.assessment_title || "")}</div>
        </div>
      </div>`;
  } else if (header.logo_position === "right") {
    logoTitleHtml = `<div style="display:flex; align-items:center; gap:14px;">${titleHtml}<div style="flex-shrink:0;">${logoHtml}</div></div>`;
  } else {
    logoTitleHtml = `<div style="display:flex; align-items:center; gap:14px;"><div style="flex-shrink:0;">${logoHtml}</div>${titleHtml}</div>`;
  }

  return `
    <div style="padding-bottom:14px; border-bottom:2px solid var(--text);">
      ${logoTitleHtml}
      <div style="display:flex; justify-content:space-between; font-size:13px; font-weight:700; margin-top:12px;">
        <span>Class: ${escapePreview(header.class_name || "____")}</span>
        <span>Subject: ${escapePreview(header.subject || "____")}</span>
      </div>
      <div style="display:flex; justify-content:space-between; font-size:13px; font-weight:700; margin-top:4px;">
        <span>Name: ______________________</span>
        <span>Marks: ${escapePreview(header.marks_total ?? "")}</span>
      </div>
    </div>`;
}

// Deliberately does NOT show needs_review/review_note here — that's editorial metadata
// for the Review screen, never written into the actual .docx (confirmed against
// paper_builder.py), so it has no business appearing in a "what will actually print"
// preview. Same reasoning applies to every fallback below: show nothing rather than an
// explanatory note, unless the real document itself prints something in that spot.
function previewSectionHtml(section, showHeading, counterRef) {
  // showHeading is false for a later block of a subject that already printed its
  // heading (mirrors paper_builder.py's build(): one subject can span several section
  // objects -- MCQ block, then short-answer block, etc -- that share the same
  // roman/title and must only print that heading once, not once per block.
  const title = showHeading ? `
    <div style="display:flex; justify-content:space-between; font-weight:700; font-family:'Baloo 2',sans-serif; font-size:14px; margin-bottom:8px;">
      <span>${escapePreview(section.roman)}. ${escapePreview(section.title)}</span>
      <span>(${escapePreview(section.marks)})</span>
    </div>` : "";
  return title + previewPassageHtml(section.passage) + previewReferenceTableHtml(section.reference_table) + previewBodyHtml(section, counterRef);
}

function previewPassageHtml(text) {
  // Mirrors paper_builder.py's _passage(): flowing prose, not a table of one line per row.
  if (!text) return "";
  return `<p style="text-align:justify; margin:0 0 10px;">${escapePreview(text)}</p>`;
}

function previewReferenceTableHtml(grid) {
  if (!grid || !grid.length) return "";
  const rows = grid.map(row => `<tr>${row.map(cell =>
    `<td style="border:1px solid var(--border); padding:5px 10px; text-align:center; font-family:ui-monospace,monospace; font-size:13px;">${escapePreview(cell)}</td>`
  ).join("")}</tr>`).join("");
  return `<table style="border-collapse:collapse; margin:0 0 10px;">${rows}</table>`;
}

function previewMarksSpan(marks) {
  return marks ? `<span style="font-weight:700; margin-left:10px;">${escapePreview(marks)}</span>` : "";
}

function previewBodyHtml(section, counterRef) {
  const kind = section.kind;
  const items = section.items;
  const itemMarks = section.item_marks;

  if (kind === "plain" || kind === "plain_with_lines" || kind === "two_col") {
    // A "plain" section with a reference_table and no items (e.g. "circle the matching
    // letters in the grid above") has already shown its real content via the grid —
    // nothing else prints below it, so show nothing else here either.
    if ((!items || !items.length) && section.reference_table) return "";
    // "two_col" doesn't carry renderer-assigned numbers (paper_builder.py's _two_col_table
    // lays it out as an unnumbered two-column table), so it must not consume the shared
    // continuous counter either -- only advance counterRef for kinds that actually number.
    const numbered = kind !== "two_col";
    const rows = (items || []).map((text, i) => {
      const n = numbered ? counterRef.value++ : null;
      const marks = itemMarks ? itemMarks[i] : null;
      const lineStyle = kind === "plain_with_lines" ? "border-bottom:1px solid var(--border); margin-bottom:10px;" : "";
      if (text && typeof text === "object") {
        // Either/Or alternative pair -- mirrors paper_builder.py's _either_or_para().
        return `<div style="padding:4px 0; ${lineStyle}">
          <div>${n}. A. ${escapePreview(text.a)}${previewMarksSpan(marks)}</div>
          <div style="text-align:center; font-style:italic; margin:4px 0;">Or</div>
          <div>B. ${escapePreview(text.b)}</div>
        </div>`;
      }
      return `<div style="padding:4px 0; ${lineStyle}">
        ${numbered ? `${n}. ` : ""}${escapePreview(text)}${previewMarksSpan(marks)}
      </div>`;
    }).join("");
    return `<div>${rows}</div>`;
  }

  if (kind === "true_false") {
    // Mirrors paper_builder.py's _true_false_para(): bracket flush right, no number.
    const rows = (items || []).map((text, i) => {
      const marks = itemMarks ? itemMarks[i] : null;
      return `
      <div style="display:flex; justify-content:space-between; gap:10px; padding:4px 0;">
        <span>${escapePreview(text)}</span>
        <span>${marks ? escapePreview(marks) + "&nbsp;&nbsp;" : ""}(&nbsp;&nbsp;&nbsp;&nbsp;)</span>
      </div>`;
    }).join("");
    return `<div>${rows}</div>`;
  }

  if (kind === "match") {
    // Mirrors paper_builder.py's _match_table exactly: a 3-column table (left term /
    // centered "(    )" bracket / right term), plain "A"/"B" headers, no per-row numbering.
    const left = (items && items.left) || [];
    const right = (items && items.right) || [];
    const n = Math.max(left.length, right.length);
    if (!n) return "";
    const rows = Array.from({ length: n }, (_, i) => `
      <tr>
        <td style="padding:4px 10px 4px 0;">${escapePreview(left[i] || "")}</td>
        <td style="padding:4px 10px; text-align:center; width:1.5cm;">(&nbsp;&nbsp;&nbsp;&nbsp;)</td>
        <td style="padding:4px 0 4px 10px;">${escapePreview(right[i] || "")}</td>
      </tr>`).join("");
    return `<table style="width:100%; font-size:13px; border-collapse:collapse;">
      <tr><td style="font-weight:700;">A</td><td></td><td style="font-weight:700; padding-left:10px;">B</td></tr>
      ${rows}
    </table>`;
  }

  if (kind === "picture_match") {
    // Same 3-column table as "match" above, but column C holds an icon thumb instead of
    // text -- filled in asynchronously by the same data-preview-thumb/data-term mechanism
    // named_picture/picture_fill_blank already use, so Preview and Review never disagree.
    const left = (items && items.left) || [];
    const terms = (items && items.terms) || [];
    const n = Math.max(left.length, terms.length);
    if (!n) return "";
    const rows = Array.from({ length: n }, (_, i) => `
      <tr>
        <td style="padding:4px 10px 4px 0;">${escapePreview(left[i] || "")}</td>
        <td style="padding:4px 10px; text-align:center; width:1.5cm;">(&nbsp;&nbsp;&nbsp;&nbsp;)</td>
        <td data-term="${escapePreview(terms[i] || "")}" style="padding:4px 0 4px 10px;">
          <div class="icon-thumb missing" data-preview-thumb style="width:32px; height:32px;">…</div>
        </td>
      </tr>`).join("");
    return `<table style="width:100%; font-size:13px; border-collapse:collapse;">
      <tr><td style="font-weight:700;">A</td><td></td><td style="font-weight:700; padding-left:10px;">B</td></tr>
      ${rows}
    </table>`;
  }

  if (kind === "mcq") {
    const blocks = (items || []).map((it, i) => {
      const n = counterRef.value++;
      const marks = itemMarks ? itemMarks[i] : null;
      const opts = (it.options || []).map((opt, j) =>
        `<span style="margin-right:16px;">(${String.fromCharCode(97 + j)}) ${escapePreview(opt)}</span>`
      ).join("");
      return `<div style="margin-bottom:10px;">
        <div>${n}. ${escapePreview(it.question || "")}${previewMarksSpan(marks)}</div>
        <div style="padding-left:16px; font-size:13px; margin-top:2px;">${opts}</div>
      </div>`;
    }).join("");
    return blocks;
  }

  if (kind === "named_picture") {
    const rows = (items || []).map((term, i) =>
      `<div class="preview-icon-row" data-term="${escapePreview(term)}" style="display:inline-flex; flex-direction:column; align-items:center; gap:4px; width:90px; margin:6px;">
        <div class="icon-thumb missing" data-preview-thumb>…</div>
        <span style="font-size:11px; color:var(--text-muted);">${i + 1}.</span>
      </div>`
    ).join("");
    return `<div style="display:flex; flex-wrap:wrap;">${rows}</div>`;
  }

  if (kind === "picture_fill_blank") {
    const rows = (items || []).map((it, i) =>
      `<div class="preview-icon-row" data-term="${escapePreview(it.term || "")}" style="display:flex; align-items:center; gap:8px; margin-bottom:8px;">
        <span>${i + 1}. ${escapePreview(it.before || "")}</span>
        <div class="icon-thumb missing" data-preview-thumb style="width:32px; height:32px;">…</div>
        <span>${escapePreview(it.after || "")}</span>
      </div>`
    ).join("");
    return rows;
  }

  if (kind === "diagram") {
    return previewDiagramHtml(items || {});
  }

  if (kind === "picture_blank") {
    // Matches paper_builder.py's _picture_blank(): an italic label plus an empty box —
    // this is real printed content, not an editorial note, so it's shown as such.
    const label = (items && items[0]) ? `${items[0]}  [ Insert picture here ]` : "[ Insert picture here ]";
    return `<div style="font-style:italic; font-size:13px;">${escapePreview(label)}</div>
      <div style="height:60px; border:1px solid var(--border); margin-top:4px;"></div>`;
  }

  return "";
}

function previewDiagramHtml(items) {
  // Diagram boxes are real printed content (an actual generated image in the real
  // document — see diagrams.py), not editorial notes, so they use a plain bordered box,
  // never the amber `.note` annotation style.
  const box = (text, extra = "") => `<div style="border:1.5px solid var(--text); border-radius:6px; padding:8px 10px; ${extra}">${text}</div>`;

  if (items.shape === "radial") {
    const branches = items.branches || [];
    const b = (t) => box(escapePreview(t || "(blank)"));
    return `
      <div style="display:grid; grid-template-columns:1fr 1fr 1fr; grid-template-rows:1fr 1fr 1fr; gap:6px; max-width:320px; text-align:center; font-size:12px;">
        <div></div>${b(branches[0])}<div></div>
        ${b(branches[3])}
        ${box(`<strong>${escapePreview(items.center_or_root || "")}</strong>`)}
        ${b(branches[1])}
        <div></div>${b(branches[2])}<div></div>
      </div>`;
  }
  if (items.shape === "tree") {
    // Mirrors diagrams.py's draw_tree(): root box on top, a row of category boxes below
    // it, then — stacked directly under EACH category, not beside its label — a row of
    // empty blank boxes (one per leaf) for the student to write in.
    const cats = items.categories || [];
    const leaves = Array.isArray(items.leaves_per_category) ? items.leaves_per_category : [];
    return `
      <div style="text-align:center; font-size:12px;">
        ${box(`<strong>${escapePreview(items.root || "")}</strong>`, "display:inline-block; margin-bottom:10px;")}
        <div style="display:flex; justify-content:center; gap:20px; flex-wrap:wrap;">
          ${cats.map((c, i) => `
            <div style="display:flex; flex-direction:column; align-items:center; gap:8px; min-width:110px;">
              ${box(c ? escapePreview(c) : `<span style="font-style:italic; color:var(--text-muted);">(student fills in)</span>`, "width:100%; box-sizing:border-box;")}
              <div style="display:flex; gap:6px; flex-wrap:wrap; justify-content:center;">
                ${Array.from({ length: leaves[i] || 0 }).map(() =>
                  `<div style="width:36px; height:24px; border:1.5px solid var(--text); border-radius:4px;"></div>`
                ).join("")}
              </div>
            </div>`).join("")}
        </div>
      </div>`;
  }
  // assemble.py turns an unrecognized ("irregular") shape into a picture_blank question —
  // same empty-box-with-label placeholder, not generated diagram content.
  return `<div style="font-style:italic; font-size:13px;">[ Insert picture here ]</div>
    <div style="height:60px; border:1px solid var(--border); margin-top:4px;"></div>`;
}

function escapePreview(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;");
}

// Renders the whole mock document, then asynchronously fills in icon thumbnails
// (named_picture / picture_fill_blank) using the same lookup + cache the review editor
// uses, so a preview and a review screen never show contradictory icon results.
function renderPreviewDoc(container, extraction, header) {
  // Mirrors paper_builder.py's build(): one subject can span several section objects
  // that share the same roman/title (MCQ block, then short-answer block, ...) -- only
  // the first prints the heading, and question numbering either restarts per subject
  // or runs continuously across the whole paper, per the model paper's numbering_scope.
  const continuous = header.numbering_scope === "continuous";
  let counter = 1;
  let lastKey = null;
  const counterRef = { value: counter };
  const sectionsHtml = (extraction.sections || []).map(s => {
    const key = `${s.roman}|${s.title}`;
    const showHeading = key !== lastKey;
    if (showHeading) {
      lastKey = key;
      if (!continuous) counterRef.value = 1;
    }
    return `<div style="margin:18px 0;">${previewSectionHtml(s, showHeading, counterRef)}</div>`;
  }).join("");
  container.innerHTML = `
    <div class="card" style="max-width:640px; margin:0 auto; padding:32px;">
      ${previewHeaderHtml(header)}
      ${sectionsHtml}
    </div>`;

  container.querySelectorAll("[data-preview-thumb]").forEach(async (thumb) => {
    const term = thumb.closest("[data-term]").dataset.term;
    if (!term) return;
    const { found, preview_url } = await lookupIconPreview(term);
    thumb.classList.toggle("missing", !found);
    thumb.innerHTML = found ? `<img src="${preview_url}" alt="${escapePreview(term)}">` : "NO<br>ICON";
  });
}
