// Read-only "Preview" renderer (confirmed mockup step 3, between Review and Download) —
// a visual approximation of the actual printed .docx, built straight from the same
// `extraction` object the review editor edits. Not pixel-perfect (that's what the real
// generated document is for) — just enough for a teacher to sanity-check header/sections/
// marks before spending a Gemini-backed generate call. Depends on `lookupIconPreview`
// from review_editor.js, loaded on the same page.

// Mirrors paper_builder.py's _build_header() layout exactly (logo-left two-column table,
// then two tab-aligned field lines) — Preview's whole job is to match the real .docx, not
// to invent its own header design.
function previewHeaderHtml(header) {
  const logoHtml = header.logo_url
    ? `<img src="${header.logo_url}" alt="" style="height:52px; max-width:100px; object-fit:contain;">`
    : `<div style="height:52px; width:66px; border:1.5px dashed var(--border); border-radius:var(--radius-sm); display:flex; align-items:center; justify-content:center; font-size:9px; color:var(--text-muted); text-align:center;">NO<br>LOGO</div>`;
  return `
    <div style="padding-bottom:14px; border-bottom:2px solid var(--text);">
      <div style="display:flex; align-items:center; gap:14px;">
        <div style="flex-shrink:0;">${logoHtml}</div>
        <div style="flex:1; text-align:center;">
          <div style="font-family:'Baloo 2',sans-serif; font-weight:700; font-size:16px;">${escapePreview(header.school_name || "")}</div>
          <div style="font-size:13px; margin-top:2px;">${escapePreview(header.assessment_title || "")}</div>
        </div>
      </div>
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

function previewSectionHtml(section) {
  const title = `
    <div style="display:flex; justify-content:space-between; font-weight:700; font-family:'Baloo 2',sans-serif; font-size:14px; margin-bottom:8px;">
      <span>${escapePreview(section.roman)}. ${escapePreview(section.title)}</span>
      <span>(${escapePreview(section.marks)})</span>
    </div>`;
  const reviewFlag = section.needs_review
    ? `<div class="note" style="margin-bottom:8px;"><span style="color:var(--warning); font-weight:700;">⚠</span><div>${escapePreview(section.review_note || "Flagged for review.")}</div></div>`
    : "";
  return title + reviewFlag + previewReferenceTableHtml(section.reference_table) + previewBodyHtml(section);
}

function previewReferenceTableHtml(grid) {
  if (!grid || !grid.length) return "";
  const rows = grid.map(row => `<tr>${row.map(cell =>
    `<td style="border:1px solid var(--border); padding:5px 10px; text-align:center; font-family:ui-monospace,monospace; font-size:13px;">${escapePreview(cell)}</td>`
  ).join("")}</tr>`).join("");
  return `<table style="border-collapse:collapse; margin:0 0 10px;">${rows}</table>`;
}

function previewBodyHtml(section) {
  const kind = section.kind;
  const items = section.items;

  if (kind === "plain" || kind === "plain_with_lines" || kind === "two_col") {
    const rows = (items || []).map((text, i) => `
      <div style="padding:4px 0; ${kind === "plain_with_lines" ? "border-bottom:1px solid var(--border); margin-bottom:10px;" : ""}">
        ${i + 1}. ${escapePreview(text)}
      </div>`).join("");
    return `<div>${rows || emptyNote()}</div>`;
  }

  if (kind === "match") {
    const left = (items && items.left) || [];
    const right = (items && items.right) || [];
    const n = Math.max(left.length, right.length);
    const rows = Array.from({ length: n }, (_, i) => `
      <tr>
        <td style="padding:4px 10px 4px 0;">${i + 1}. ${escapePreview(left[i] || "")} &nbsp; ( &nbsp; )</td>
        <td style="padding:4px 0;">${String.fromCharCode(97 + i)}. ${escapePreview(right[i] || "")}</td>
      </tr>`).join("");
    return n ? `<table style="width:100%; font-size:13px; border-collapse:collapse;">${rows}</table>` : emptyNote();
  }

  if (kind === "mcq") {
    const blocks = (items || []).map((it, i) => {
      const opts = (it.options || []).map((opt, j) =>
        `<span style="margin-right:16px;">(${String.fromCharCode(97 + j)}) ${escapePreview(opt)}</span>`
      ).join("");
      return `<div style="margin-bottom:10px;">
        <div>${i + 1}. ${escapePreview(it.question || "")}</div>
        <div style="padding-left:16px; font-size:13px; margin-top:2px;">${opts}</div>
      </div>`;
    }).join("");
    return blocks || emptyNote();
  }

  if (kind === "named_picture") {
    const rows = (items || []).map((term, i) =>
      `<div class="preview-icon-row" data-term="${escapePreview(term)}" style="display:inline-flex; flex-direction:column; align-items:center; gap:4px; width:90px; margin:6px;">
        <div class="icon-thumb missing" data-preview-thumb>…</div>
        <span style="font-size:11px; color:var(--text-muted);">${i + 1}.</span>
      </div>`
    ).join("");
    return `<div style="display:flex; flex-wrap:wrap;">${rows || emptyNote()}</div>`;
  }

  if (kind === "picture_fill_blank") {
    const rows = (items || []).map((it, i) =>
      `<div class="preview-icon-row" data-term="${escapePreview(it.term || "")}" style="display:flex; align-items:center; gap:8px; margin-bottom:8px;">
        <span>${i + 1}. ${escapePreview(it.before || "")}</span>
        <div class="icon-thumb missing" data-preview-thumb style="width:32px; height:32px;">…</div>
        <span>${escapePreview(it.after || "")}</span>
      </div>`
    ).join("");
    return rows || emptyNote();
  }

  if (kind === "diagram") {
    return previewDiagramHtml(items || {});
  }

  if (kind === "heading_only") return "";
  return emptyNote("This question depends on a picture outside the uploaded photos — a placeholder will print instead.");
}

function previewDiagramHtml(items) {
  if (items.shape === "radial") {
    const branches = items.branches || [];
    return `
      <div style="display:grid; grid-template-columns:1fr 1fr 1fr; grid-template-rows:1fr 1fr 1fr; gap:6px; max-width:320px; text-align:center; font-size:12px;">
        <div></div><div class="note" style="padding:8px;">${escapePreview(branches[0] || "")}</div><div></div>
        <div class="note" style="padding:8px;">${escapePreview(branches[3] || "")}</div>
        <div style="background:var(--accent-soft); border-radius:var(--radius-sm); padding:8px; font-weight:700;">${escapePreview(items.center_or_root || "")}</div>
        <div class="note" style="padding:8px;">${escapePreview(branches[1] || "")}</div>
        <div></div><div class="note" style="padding:8px;">${escapePreview(branches[2] || "")}</div><div></div>
      </div>`;
  }
  if (items.shape === "tree") {
    const cats = items.categories || [];
    const leaves = Array.isArray(items.leaves_per_category) ? items.leaves_per_category : [];
    return `
      <div style="text-align:center; font-size:12px;">
        <div style="display:inline-block; background:var(--accent-soft); border-radius:var(--radius-sm); padding:8px 16px; font-weight:700; margin-bottom:10px;">${escapePreview(items.root || "")}</div>
        <div style="display:flex; justify-content:center; gap:14px; flex-wrap:wrap;">
          ${cats.map((c, i) => `
            <div class="note" style="padding:8px; min-width:90px;">
              <div style="font-weight:700;">${escapePreview(c || "(student fills in)")}</div>
              <div style="color:var(--text-muted); margin-top:4px;">${"▢ ".repeat(leaves[i] || 0)}</div>
            </div>`).join("")}
        </div>
      </div>`;
  }
  return emptyNote("Irregular diagram — a cropped photo will be inserted here instead of generated content.");
}

function emptyNote(msg) {
  return `<div class="note" style="background:var(--secondary-soft); color:var(--text);">${msg || "No content to transcribe for this section."}</div>`;
}

function escapePreview(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/</g, "&lt;");
}

// Renders the whole mock document, then asynchronously fills in icon thumbnails
// (named_picture / picture_fill_blank) using the same lookup + cache the review editor
// uses, so a preview and a review screen never show contradictory icon results.
function renderPreviewDoc(container, extraction, header) {
  const sectionsHtml = (extraction.sections || []).map(s => `<div style="margin:18px 0;">${previewSectionHtml(s)}</div>`).join("");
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
    thumb.innerHTML = found ? `<img src="${preview_url}" alt="">` : "NO<br>ICON";
  });
}
