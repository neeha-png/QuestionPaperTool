// Structured per-question-kind review editor (Phase 2b) — replaces editing the raw
// extraction JSON in a textarea. Plain vanilla JS, no framework: each section re-renders
// its own small area on structural changes (add/remove row); plain text edits mutate the
// underlying `extraction` object directly without a re-render, so inputs never lose focus
// mid-keystroke.

const ICON_LOOKUP_CACHE = new Map();

async function lookupIconPreview(term) {
  const key = (term || "").trim().toLowerCase();
  if (!key) return { found: false, preview_url: null };
  if (ICON_LOOKUP_CACHE.has(key)) return ICON_LOOKUP_CACHE.get(key);
  const { ok, data } = await apiGet(`/api/icons/lookup?term=${encodeURIComponent(key)}`);
  const result = ok ? data : { found: false, preview_url: null };
  ICON_LOOKUP_CACHE.set(key, result);
  return result;
}

function iconThumbHtml(found, previewUrl, term) {
  if (found) return `<img src="${previewUrl}" alt="${escapeAttr(term)}">`;
  return `+<br>ADD`;
}

async function refreshIconThumb(thumbEl, term) {
  const { found, preview_url } = await lookupIconPreview(term);
  thumbEl.classList.toggle("missing", !found);
  thumbEl.innerHTML = iconThumbHtml(found, preview_url, term);
}

// Uploads a picture for `term` straight from the review editor, so a missing icon never
// has to stay a permanent blank placeholder — see POST /api/icons in app.py.
async function uploadIcon(term, file) {
  const fd = new FormData();
  fd.append("term", term);
  fd.append("file", file);
  const { ok, data } = await apiPostForm("/api/icons", fd);
  if (ok) {
    ICON_LOOKUP_CACHE.set(term.trim().toLowerCase(), { found: true, preview_url: data.preview_url });
  }
  return ok;
}

// Wires a thumb + its hidden file input so clicking the thumb lets the teacher add or
// replace that term's icon on the spot. Shared by named_picture and picture_fill_blank.
function wireIconUpload(thumb, fileInput, getTerm) {
  thumb.addEventListener("click", () => {
    if (!getTerm().trim()) { alert("Type a term for this picture first."); return; }
    fileInput.click();
  });
  thumb.addEventListener("keydown", (e) => {
    if (e.key === "Enter" || e.key === " ") { e.preventDefault(); thumb.click(); }
  });
  fileInput.addEventListener("change", async () => {
    const file = fileInput.files[0];
    fileInput.value = "";
    const term = getTerm();
    if (!file || !term.trim()) return;
    thumb.innerHTML = "…";
    const ok = await uploadIcon(term, file);
    if (!ok) alert("Couldn't upload that icon — sign in first, or try a different image.");
    refreshIconThumb(thumb, term);
  });
}

// --- shared small-list helpers (plain / plain_with_lines / two_col / named_picture) ---

function renderPlainList(items) {
  // An item can be a plain string, or {a, b} for an Either/Or alternative-question pair
  // (two full questions joined by "Or" in the original, kept as one numbered entry) --
  // give those two stacked inputs instead of mangling them into one text box.
  const rows = (items || []).map((text, i) => {
    if (text && typeof text === "object") {
      return `
      <div class="editor-row" data-row="${i}" data-either-or>
        <span class="row-num">${i + 1}</span>
        <div style="display:flex; flex-direction:column; gap:4px; flex:1;">
          <input type="text" value="${escapeAttr(text.a)}" data-field="a" placeholder="Option A">
          <input type="text" value="${escapeAttr(text.b)}" data-field="b" placeholder="Option B (after “Or”)">
        </div>
        <button type="button" class="x-btn" data-action="remove">✕</button>
      </div>`;
    }
    return `
    <div class="editor-row" data-row="${i}">
      <span class="row-num">${i + 1}</span>
      <input type="text" value="${escapeAttr(text)}" data-field="text">
      <button type="button" class="x-btn" data-action="remove">✕</button>
    </div>`;
  }).join("");
  return `<div class="editor-list" data-list>${rows}</div>
    <button type="button" class="addlink" data-action="add-row">+ Add row</button>`;
}

function wirePlainList(bodyEl, items, rerender) {
  bodyEl.querySelectorAll('[data-row] input[data-field="text"]').forEach(input => {
    const row = input.closest("[data-row]");
    input.addEventListener("input", () => { items[+row.dataset.row] = input.value; });
  });
  bodyEl.querySelectorAll('[data-either-or] input[data-field="a"]').forEach(input => {
    const row = input.closest("[data-row]");
    input.addEventListener("input", () => { items[+row.dataset.row].a = input.value; });
  });
  bodyEl.querySelectorAll('[data-either-or] input[data-field="b"]').forEach(input => {
    const row = input.closest("[data-row]");
    input.addEventListener("input", () => { items[+row.dataset.row].b = input.value; });
  });
  bodyEl.querySelectorAll('[data-action="remove"]').forEach(btn => {
    btn.addEventListener("click", () => {
      items.splice(+btn.closest("[data-row]").dataset.row, 1);
      rerender();
    });
  });
  const addBtn = bodyEl.querySelector('[data-action="add-row"]');
  if (addBtn) addBtn.addEventListener("click", () => { items.push(""); rerender(); });
}

// --- match: {left: [...], right: [...]} ---

// --- shared picture<->text conversion helpers -- used by both the per-section
// "+ Use pictures" / "+ Use plain text" toggle links below, and the pre-review
// "Which of these have pictures?" popup in new.html. One source of truth so both
// paths behave identically. ---

const PICTURE_ANNOTATION_RE = /\s*\((?:pic|picture|image)\)\s*$/i;

function sectionHasPictures(kind) {
  return kind === "named_picture" || kind === "picture_match";
}

function sectionPictureEligible(kind) {
  return ["plain", "plain_with_lines", "match", "named_picture", "picture_match"].includes(kind);
}

// Converts a plain/plain_with_lines or match section to its picture-bearing kind.
// Existing text carries over as a starting-guess search term (e.g. "Clown (Pic)" ->
// "Clown", "sad face" -> "sad face" for the teacher to trim) rather than being lost.
function convertSectionToPictures(section) {
  if (section.kind === "plain" || section.kind === "plain_with_lines") {
    const terms = (section.items || []).map(it =>
      typeof it === "string" ? it.replace(PICTURE_ANNOTATION_RE, "").trim() : "");
    section.kind = "named_picture";
    section.items = terms;
  } else if (section.kind === "match") {
    const items = section.items || {};
    section.kind = "picture_match";
    section.items = { left: (items.left || []).slice(), terms: (items.right || []).slice() };
  }
}

// Reverse: converts a named_picture/picture_match section back to plain text.
function convertSectionToPlainText(section) {
  if (section.kind === "named_picture") {
    section.kind = "plain_with_lines";
    section.items = (section.items || []).slice();
  } else if (section.kind === "picture_match") {
    const items = section.items || {};
    section.kind = "match";
    section.items = { left: (items.left || []).slice(), right: (items.terms || []).slice() };
  }
}

function renderMatch(items) {
  const left = items.left || [];
  const right = items.right || [];
  const n = Math.max(left.length, right.length);
  const rows = Array.from({ length: n }, (_, i) => `
    <div class="editor-row" data-row="${i}">
      <input type="text" value="${escapeAttr(left[i] || "")}" data-field="left">
      <div class="divider-line"></div>
      <input type="text" value="${escapeAttr(right[i] || "")}" data-field="right">
      <button type="button" class="x-btn" data-action="remove">✕</button>
    </div>`).join("");
  return `<div class="editor-list" data-list>${rows}</div>
    <div style="display:flex; gap:16px; align-items:center;">
      <button type="button" class="addlink" data-action="add-row">+ Add pair</button>
      <button type="button" class="addlink" data-action="use-pictures">+ Use pictures for side B</button>
    </div>`;
}

function wireMatch(bodyEl, items, rerender, section) {
  if (!items.left) items.left = [];
  if (!items.right) items.right = [];
  bodyEl.querySelectorAll("[data-row]").forEach(row => {
    const i = +row.dataset.row;
    row.querySelector('[data-field="left"]').addEventListener("input", (e) => { items.left[i] = e.target.value; });
    row.querySelector('[data-field="right"]').addEventListener("input", (e) => { items.right[i] = e.target.value; });
  });
  bodyEl.querySelectorAll('[data-action="remove"]').forEach(btn => {
    btn.addEventListener("click", () => {
      const i = +btn.closest("[data-row]").dataset.row;
      items.left.splice(i, 1);
      items.right.splice(i, 1);
      rerender();
    });
  });
  const addBtn = bodyEl.querySelector('[data-action="add-row"]');
  if (addBtn) addBtn.addEventListener("click", () => { items.left.push(""); items.right.push(""); rerender(); });
  // Extraction sometimes misses that side B is actually pictures and transcribes a
  // description instead (e.g. "sad face") -- this is the teacher's manual fix for that,
  // same idea as the diagram editor's shape switcher: reclassify the section in place
  // rather than losing the left-hand words the teacher already reviewed.
  const toPictureBtn = bodyEl.querySelector('[data-action="use-pictures"]');
  if (toPictureBtn) toPictureBtn.addEventListener("click", () => {
    convertSectionToPictures(section);
    rerender();
  });
}

// --- picture_match: {left: [word, ...], terms: [icon-term, ...]} -- a match-the-following
// where side B is a picture instead of text; combines renderMatch's paired-row layout with
// named_picture's live icon preview + upload-on-click per row ---

function renderPictureMatch(items) {
  const left = items.left || [];
  const terms = items.terms || [];
  const n = Math.max(left.length, terms.length);
  const rows = Array.from({ length: n }, (_, i) => `
    <div class="editor-row" data-row="${i}">
      <input type="text" value="${escapeAttr(left[i] || "")}" data-field="left" placeholder="word, e.g. sad">
      <div class="divider-line"></div>
      <div class="icon-thumb missing" data-thumb role="button" tabindex="0" title="Click to upload or replace this icon">…</div>
      <input type="file" accept="image/*" data-icon-file hidden>
      <input type="text" value="${escapeAttr(terms[i] || "")}" data-field="term" placeholder="picture term">
      <button type="button" class="x-btn" data-action="remove">✕</button>
    </div>`).join("");
  return `<div class="editor-list" data-list>${rows}</div>
    <div style="display:flex; gap:16px; align-items:center;">
      <button type="button" class="addlink" data-action="add-row">+ Add pair</button>
      <button type="button" class="addlink" data-action="use-text">+ Use plain text for side B</button>
    </div>`;
}

function wirePictureMatch(bodyEl, items, rerender, section) {
  if (!items.left) items.left = [];
  if (!items.terms) items.terms = [];
  bodyEl.querySelectorAll("[data-row]").forEach(row => {
    const i = +row.dataset.row;
    const leftInput = row.querySelector('[data-field="left"]');
    const termInput = row.querySelector('[data-field="term"]');
    const thumb = row.querySelector("[data-thumb]");
    refreshIconThumb(thumb, termInput.value);
    leftInput.addEventListener("input", (e) => { items.left[i] = e.target.value; });
    termInput.addEventListener("input", (e) => { items.terms[i] = e.target.value; });
    termInput.addEventListener("change", () => refreshIconThumb(thumb, termInput.value));
    wireIconUpload(thumb, row.querySelector("[data-icon-file]"), () => termInput.value);
  });
  bodyEl.querySelectorAll('[data-action="remove"]').forEach(btn => {
    btn.addEventListener("click", () => {
      const i = +btn.closest("[data-row]").dataset.row;
      items.left.splice(i, 1);
      items.terms.splice(i, 1);
      rerender();
    });
  });
  const addBtn = bodyEl.querySelector('[data-action="add-row"]');
  if (addBtn) addBtn.addEventListener("click", () => { items.left.push(""); items.terms.push(""); rerender(); });
  const toTextBtn = bodyEl.querySelector('[data-action="use-text"]');
  if (toTextBtn) toTextBtn.addEventListener("click", () => {
    convertSectionToPlainText(section);
    rerender();
  });
}

// --- mcq: [{question, options: [...]}] ---

function renderMcq(items) {
  const blocks = (items || []).map((it, i) => {
    const opts = (it.options || []).map((opt, j) => `
      <div class="option-row" data-opt="${j}">
        <input type="text" value="${escapeAttr(opt)}" data-field="option">
        <button type="button" class="x-btn" data-action="remove-option">✕</button>
      </div>`).join("");
    return `
    <div class="mcq-item" data-row="${i}">
      <div class="editor-row">
        <input type="text" value="${escapeAttr(it.question || "")}" data-field="question" placeholder="Question text">
        <button type="button" class="x-btn" data-action="remove">✕</button>
      </div>
      <div class="editor-list" data-opt-list>${opts}</div>
      <button type="button" class="addlink" data-action="add-option" style="margin-left:20px;">+ Add option</button>
    </div>`;
  }).join("");
  return `<div class="editor-list" data-list>${blocks}</div>
    <button type="button" class="addlink" data-action="add-row">+ Add question</button>`;
}

function wireMcq(bodyEl, items, rerender) {
  bodyEl.querySelectorAll(".mcq-item").forEach(block => {
    const i = +block.dataset.row;
    block.querySelector('[data-field="question"]').addEventListener("input", (e) => {
      items[i].question = e.target.value;
    });
    block.querySelectorAll('[data-opt] input[data-field="option"]').forEach(input => {
      const optRow = input.closest("[data-opt]");
      input.addEventListener("input", () => { items[i].options[+optRow.dataset.opt] = input.value; });
    });
    block.querySelectorAll('[data-action="remove-option"]').forEach(btn => {
      btn.addEventListener("click", () => {
        items[i].options.splice(+btn.closest("[data-opt]").dataset.opt, 1);
        rerender();
      });
    });
    const addOpt = block.querySelector('[data-action="add-option"]');
    if (addOpt) addOpt.addEventListener("click", () => {
      if (!items[i].options) items[i].options = [];
      items[i].options.push("");
      rerender();
    });
  });
  bodyEl.querySelectorAll('[data-list] > .mcq-item [data-action="remove"]').forEach(btn => {
    btn.addEventListener("click", () => { items.splice(+btn.closest(".mcq-item").dataset.row, 1); rerender(); });
  });
  const addBtn = bodyEl.querySelector(':scope > [data-action="add-row"]');
  if (addBtn) addBtn.addEventListener("click", () => { items.push({ question: "", options: [""] }); rerender(); });
}

// --- named_picture: [term, term, ...] with a live icon preview per row ---

function renderNamedPicture(items) {
  const rows = (items || []).map((term, i) => `
    <div class="editor-row" data-row="${i}">
      <div class="icon-thumb missing" data-thumb role="button" tabindex="0" title="Click to upload or replace this icon">…</div>
      <input type="file" accept="image/*" data-icon-file hidden>
      <input type="text" value="${escapeAttr(term)}" data-field="term" placeholder="e.g. igloo">
      <button type="button" class="x-btn" data-action="remove">✕</button>
    </div>`).join("");
  return `<div class="editor-list" data-list>${rows}</div>
    <button type="button" class="addlink" data-action="add-row">+ Add item</button>`;
}

function wireNamedPicture(bodyEl, items, rerender) {
  bodyEl.querySelectorAll("[data-row]").forEach(row => {
    const i = +row.dataset.row;
    const input = row.querySelector('[data-field="term"]');
    const thumb = row.querySelector("[data-thumb]");
    refreshIconThumb(thumb, input.value);
    input.addEventListener("input", () => { items[i] = input.value; });
    input.addEventListener("change", () => refreshIconThumb(thumb, input.value));
    wireIconUpload(thumb, row.querySelector("[data-icon-file]"), () => input.value);
  });
  bodyEl.querySelectorAll('[data-action="remove"]').forEach(btn => {
    btn.addEventListener("click", () => { items.splice(+btn.closest("[data-row]").dataset.row, 1); rerender(); });
  });
  const addBtn = bodyEl.querySelector('[data-action="add-row"]');
  if (addBtn) addBtn.addEventListener("click", () => { items.push(""); rerender(); });
}

// --- picture_fill_blank: [{before, after, term}] with a live icon preview per row ---

function renderPictureFillBlank(items) {
  const rows = (items || []).map((it, i) => `
    <div class="editor-row" data-row="${i}" style="align-items:flex-start;">
      <div class="icon-thumb missing" data-thumb role="button" tabindex="0" title="Click to upload or replace this icon">…</div>
      <input type="file" accept="image/*" data-icon-file hidden>
      <div style="flex:1; display:flex; flex-direction:column; gap:6px;">
        <input type="text" value="${escapeAttr(it.term || "")}" data-field="term" placeholder="picture term, e.g. bell">
        <div style="display:flex; gap:8px;">
          <input type="text" value="${escapeAttr(it.before || "")}" data-field="before" placeholder="text before the picture">
          <input type="text" value="${escapeAttr(it.after || "")}" data-field="after" placeholder="text after the picture">
        </div>
      </div>
      <button type="button" class="x-btn" data-action="remove">✕</button>
    </div>`).join("");
  return `<div class="editor-list" data-list>${rows}</div>
    <button type="button" class="addlink" data-action="add-row">+ Add item</button>`;
}

function wirePictureFillBlank(bodyEl, items, rerender) {
  bodyEl.querySelectorAll("[data-row]").forEach(row => {
    const i = +row.dataset.row;
    const termInput = row.querySelector('[data-field="term"]');
    const thumb = row.querySelector("[data-thumb]");
    refreshIconThumb(thumb, termInput.value);
    termInput.addEventListener("input", () => { items[i].term = termInput.value; });
    termInput.addEventListener("change", () => refreshIconThumb(thumb, termInput.value));
    wireIconUpload(thumb, row.querySelector("[data-icon-file]"), () => termInput.value);
    row.querySelector('[data-field="before"]').addEventListener("input", (e) => { items[i].before = e.target.value; });
    row.querySelector('[data-field="after"]').addEventListener("input", (e) => { items[i].after = e.target.value; });
  });
  bodyEl.querySelectorAll('[data-action="remove"]').forEach(btn => {
    btn.addEventListener("click", () => { items.splice(+btn.closest("[data-row]").dataset.row, 1); rerender(); });
  });
  const addBtn = bodyEl.querySelector('[data-action="add-row"]');
  if (addBtn) addBtn.addEventListener("click", () => { items.push({ before: "", after: "", term: "" }); rerender(); });
}

// --- diagram: {shape, ...} — structured but simpler, given its generative nature ---

function renderDiagram(items) {
  const shape = items.shape || "radial";
  const shapeSelect = `
    <div><label>Shape
      <select data-field="shape">
        <option value="radial" ${shape === "radial" ? "selected" : ""}>Radial word-web (exactly 4 branches)</option>
        <option value="tree" ${shape === "tree" ? "selected" : ""}>Tree (categories + leaves)</option>
        <option value="irregular" ${shape === "irregular" ? "selected" : ""}>Irregular (needs a cropped photo instead)</option>
      </select>
    </label></div>`;

  if (shape === "radial") {
    const branches = items.branches || ["", "", "", ""];
    while (branches.length < 4) branches.push("");
    return shapeSelect + `
      <div><label>Center <input type="text" value="${escapeAttr(items.center_or_root || "")}" data-field="center_or_root"></label></div>
      <div class="editor-list" data-list>
        ${branches.slice(0, 4).map((b, i) => `
          <div class="editor-row" data-row="${i}">
            <span class="row-num">${i + 1}</span>
            <input type="text" value="${escapeAttr(b)}" data-field="branch">
          </div>`).join("")}
      </div>`;
  }
  if (shape === "tree") {
    const categories = items.categories || [];
    const leafCounts = Array.isArray(items.leaves_per_category)
      ? items.leaves_per_category : categories.map(() => items.leaves_per_category || 0);
    const rows = categories.map((c, i) => `
      <div class="editor-row" data-row="${i}">
        <span class="row-num">${i + 1}</span>
        <input type="text" value="${escapeAttr(c)}" data-field="category" placeholder="category (blank = student fills in)">
        <input type="number" value="${leafCounts[i] ?? 0}" data-field="leaf-count" style="width:70px;" min="0">
        <button type="button" class="x-btn" data-action="remove">✕</button>
      </div>`).join("");
    return shapeSelect + `
      <div><label>Root <input type="text" value="${escapeAttr(items.root || "")}" data-field="root"></label></div>
      <div class="editor-list" data-list>${rows}</div>
      <button type="button" class="addlink" data-action="add-row">+ Add category</button>`;
  }
  return shapeSelect + `
    <div class="note">Irregular diagrams can't be edited here — this question needs a cropped photo of the original inserted instead (not something the review editor generates). Describe it in the section's raw JSON <code>review_note</code> if needed.</div>`;
}

function wireDiagram(bodyEl, items, rerender) {
  const shapeSelect = bodyEl.querySelector('[data-field="shape"]');
  shapeSelect.addEventListener("change", () => {
    const newShape = shapeSelect.value;
    if (newShape === "radial" && items.shape !== "radial") {
      Object.keys(items).forEach(k => delete items[k]);
      items.shape = "radial"; items.center_or_root = ""; items.branches = ["", "", "", ""];
    } else if (newShape === "tree" && items.shape !== "tree") {
      Object.keys(items).forEach(k => delete items[k]);
      items.shape = "tree"; items.root = ""; items.categories = []; items.leaves_per_category = [];
    } else if (newShape === "irregular") {
      Object.keys(items).forEach(k => delete items[k]);
      items.shape = "irregular";
    }
    rerender();
  });

  if (items.shape === "radial") {
    bodyEl.querySelector('[data-field="center_or_root"]').addEventListener("input", (e) => { items.center_or_root = e.target.value; });
    bodyEl.querySelectorAll('[data-row] input[data-field="branch"]').forEach(input => {
      const i = +input.closest("[data-row]").dataset.row;
      input.addEventListener("input", () => { items.branches[i] = input.value; });
    });
  } else if (items.shape === "tree") {
    bodyEl.querySelector('[data-field="root"]').addEventListener("input", (e) => { items.root = e.target.value; });
    if (!Array.isArray(items.leaves_per_category)) {
      items.leaves_per_category = items.categories.map(() => items.leaves_per_category || 0);
    }
    bodyEl.querySelectorAll("[data-row]").forEach(row => {
      const i = +row.dataset.row;
      row.querySelector('[data-field="category"]').addEventListener("input", (e) => { items.categories[i] = e.target.value; });
      row.querySelector('[data-field="leaf-count"]').addEventListener("input", (e) => {
        items.leaves_per_category[i] = parseInt(e.target.value, 10) || 0;
      });
      const rm = row.querySelector('[data-action="remove"]');
      if (rm) rm.addEventListener("click", () => {
        items.categories.splice(i, 1);
        items.leaves_per_category.splice(i, 1);
        rerender();
      });
    });
    const addBtn = bodyEl.querySelector('[data-action="add-row"]');
    if (addBtn) addBtn.addEventListener("click", () => {
      items.categories.push("");
      items.leaves_per_category.push(0);
      rerender();
    });
  }
}

// --- dispatch table ---

const KIND_EDITORS = {
  plain: { render: renderPlainList, wire: wirePlainList },
  plain_with_lines: { render: renderPlainList, wire: wirePlainList },
  true_false: { render: renderPlainList, wire: wirePlainList },
  two_col: { render: renderPlainList, wire: wirePlainList },
  match: { render: renderMatch, wire: wireMatch },
  picture_match: { render: renderPictureMatch, wire: wirePictureMatch },
  mcq: { render: renderMcq, wire: wireMcq },
  named_picture: { render: renderNamedPicture, wire: wireNamedPicture },
  picture_fill_blank: { render: renderPictureFillBlank, wire: wirePictureFillBlank },
  diagram: { render: renderDiagram, wire: wireDiagram },
};

function escapeAttr(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
}

function ensureItemsShape(kind, items) {
  if (kind === "match") return items && typeof items === "object" ? items : { left: [], right: [] };
  if (kind === "picture_match") return items && typeof items === "object" ? items : { left: [], terms: [] };
  if (kind === "diagram") return items && typeof items === "object" ? items : { shape: "radial", center_or_root: "", branches: ["", "", "", ""] };
  if (["plain", "plain_with_lines", "true_false", "two_col", "named_picture"].includes(kind)) return Array.isArray(items) ? items : [];
  if (["mcq", "picture_fill_blank"].includes(kind)) return Array.isArray(items) ? items : [];
  return items;
}

// Renders every section into `container`, each as its own card with a structured editor
// (or, for kinds with no editor — picture_blank / heading_only — just an explanatory
// note). Mutates `extraction` in place.
function renderSections(container, extraction) {
  container.innerHTML = "";
  extraction.sections.forEach((section, idx) => {
    const card = document.createElement("div");
    card.className = "card";
    container.appendChild(card);
    renderSectionCard(card, extraction, idx);
  });
}

function referenceTableHtml(grid) {
  if (!grid || !grid.length) return "";
  const rows = grid.map(row => `<tr>${row.map(cell =>
    `<td style="border:1px solid var(--border); padding:5px 10px; text-align:center; font-family:ui-monospace,monospace; font-size:13px;">${escapeAttr(cell)}</td>`
  ).join("")}</tr>`).join("");
  return `<div style="overflow-x:auto;"><table style="border-collapse:collapse; margin:2px 0 4px;">${rows}</table></div>`;
}

// --- Passage: shown only when a section actually has one, with a matching "+ Add" /
// "✕ remove" pair so an accidental add (or a since-deleted passage) is just as easy to
// undo as it was to create — same add/remove symmetry as every list in this editor. DOM
// swaps in place rather than a full section re-render, so other in-progress edits on the
// card (e.g. a half-typed row) aren't disturbed by toggling this.

function passageWrapHtml(text) {
  return `<div data-passage-wrap style="margin:2px 0 4px;">
    <div style="display:flex; justify-content:space-between; align-items:center;">
      <label style="font-size:12px; color:var(--text-muted); font-weight:700;">Passage</label>
      <button type="button" class="x-btn" data-action="remove-passage" title="Remove passage">✕</button>
    </div>
    <textarea data-passage rows="3" placeholder="Reading passage shown above this section's questions.">${escapeAttr(text || "")}</textarea>
  </div>`;
}

function wirePassageWrap(wrap, section) {
  wrap.querySelector("[data-passage]").addEventListener("input", (e) => { section.passage = e.target.value || null; });
  wrap.querySelector('[data-action="remove-passage"]').addEventListener("click", () => {
    section.passage = null;
    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = "addlink";
    btn.textContent = "+ Add passage";
    wrap.replaceWith(btn);
    wireAddPassageLink(btn, section);
  });
}

function wireAddPassageLink(btn, section) {
  btn.addEventListener("click", () => {
    const temp = document.createElement("div");
    temp.innerHTML = passageWrapHtml("");
    const wrap = temp.firstElementChild;
    btn.replaceWith(wrap);
    wrap.querySelector("textarea").focus();
    wirePassageWrap(wrap, section);
  });
}

function renderSectionCard(card, extraction, idx) {
  const section = extraction.sections[idx];
  const editor = KIND_EDITORS[section.kind];
  const rerenderThisCard = () => renderSectionCard(card, extraction, idx);

  const header = `
    <div style="display:flex; justify-content:space-between; align-items:center;">
      <h2 style="font-weight:700; font-family:'Fraunces',serif; font-size:16px; margin:0;">${section.roman}. ${section.title}</h2>
      <div style="display:flex; align-items:center; gap:8px;">
        <input type="text" value="${escapeAttr(section.marks)}" data-marks style="width:60px; text-align:center;">
        <span style="font-size:12px; color:var(--text-muted);">marks</span>
      </div>
    </div>
    ${section.needs_review ? `<div class="note"><span style="color:var(--warning); font-weight:700;">⚠</span><div>${section.review_note || "Needs a look."}</div></div>` : ""}
    ${section.passage ? passageWrapHtml(section.passage) : `<button type="button" class="addlink" data-action="add-passage">+ Add passage</button>`}
    ${section.reference_table ? referenceTableHtml(section.reference_table) : ""}
  `;

  let bodyHtml;
  if (editor) {
    const items = ensureItemsShape(section.kind, section.items);
    section.items = items;
    bodyHtml = `<div data-kind-body>${editor.render(items)}</div>`;
  } else {
    bodyHtml = `<div class="note" style="background:var(--secondary-soft); color:var(--text);">
      ${section.kind === "heading_only" ? "No content to transcribe for this section." : "This question depends on a picture that isn't present in the uploaded photos — leave as a placeholder, or draw it in by hand after printing."}
    </div>`;
  }

  card.innerHTML = header + bodyHtml;

  card.querySelector("[data-marks]").addEventListener("input", (e) => { section.marks = e.target.value; });

  const passageWrap = card.querySelector("[data-passage-wrap]");
  if (passageWrap) {
    wirePassageWrap(passageWrap, section);
  } else {
    wireAddPassageLink(card.querySelector('[data-action="add-passage"]'), section);
  }

  if (editor) {
    editor.wire(card.querySelector("[data-kind-body]"), section.items, rerenderThisCard, section);
  }
}
