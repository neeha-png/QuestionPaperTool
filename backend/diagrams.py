"""
Programmatic diagram generation + the incremental icon library.

Two diagram shapes were proven by hand this session:
  - radial word-web: one center node, N branch boxes around it (see draw_wordweb.py)
  - hierarchical tree: one root, categories, each category branching to leaves
    (see draw_food_tree.py)
Both are parameterized here. A diagram that doesn't fit either shape (an irregular
hand-drawn structure) should NOT be forced through these — fall back to cropping the
source photo instead (see PLAN.md "Round 2" decision).
"""

import json
import math
import os
from PIL import Image, ImageDraw, ImageFont

ICONS_DIR = os.path.join(os.path.dirname(__file__), "icons")
MANIFEST_PATH = os.path.join(ICONS_DIR, "manifest.json")


def _load_font(size, bold=False):
    candidates = [r"C:\Windows\Fonts\arialbd.ttf"] if bold else [r"C:\Windows\Fonts\arial.ttf"]
    for c in candidates:
        try:
            return ImageFont.truetype(c, size)
        except Exception:
            continue
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Radial word-web: center node + N branch boxes with a blank line each
# ---------------------------------------------------------------------------

def draw_radial_word_web(center_text, branch_labels, out_path, width=900, height=520):
    if len(branch_labels) != 4:
        raise ValueError("Radial layout is only defined for exactly 4 branches; use "
                          "draw_tree for other branch counts.")
    img = Image.new("RGB", (width, height), "white")
    draw = ImageDraw.Draw(img)
    box_w, box_h = 220, 90
    positions = [(40, 30), (width - box_w - 40, 30),
                 (40, height - box_h - 30), (width - box_w - 40, height - box_h - 30)]
    cx, cy = width // 2, height // 2
    ell_w, ell_h = 190, 100
    ellipse_box = (cx - ell_w // 2, cy - ell_h // 2, cx + ell_w // 2, cy + ell_h // 2)
    font_label = _load_font(20)
    font_center = _load_font(22, bold=True)

    for (bx, by) in positions:
        box_cx, box_cy = bx + box_w / 2, by + box_h / 2
        draw.line([(box_cx, box_cy), (cx, cy)], fill="black", width=2)

    for (bx, by), text in zip(positions, branch_labels):
        draw.rectangle([bx, by, bx + box_w, by + box_h], outline="black", width=2, fill="white")
        tw = draw.textlength(text, font=font_label)
        draw.text((bx + (box_w - tw) / 2, by + 18), text, fill="black", font=font_label)
        line_y = by + box_h - 25
        draw.line([(bx + 20, line_y), (bx + box_w - 20, line_y)], fill="black", width=2)

    draw.ellipse(ellipse_box, outline="black", width=3, fill="white")
    lines = center_text.split("\n")
    total_h = len(lines) * 26
    start_y = cy - total_h / 2
    for i, line in enumerate(lines):
        tw = draw.textlength(line, font=font_center)
        draw.text((cx - tw / 2, start_y + i * 26), line, fill="black", font=font_center)

    img.save(out_path)
    return out_path


# ---------------------------------------------------------------------------
# Hierarchical tree: root -> N categories -> M leaves each
# ---------------------------------------------------------------------------

def _arrow(draw, x0, y0, x1, y1, width=2):
    draw.line([(x0, y0), (x1, y1)], fill="black", width=width)
    ang = math.atan2(y1 - y0, x1 - x0)
    for side in (0.5, -0.5):
        hx = x1 - 10 * math.cos(ang - side * 0.6)
        hy = y1 - 10 * math.sin(ang - side * 0.6)
        draw.line([(x1, y1), (hx, hy)], fill="black", width=width)


def draw_tree(root_label, category_labels, leaves_per_category, out_path):
    """category_labels: list of strings, '' for a blank box the student fills in.
    leaves_per_category: either an int (same leaf count under every category) or a
    list of ints, one per category, for trees with an uneven split."""
    n_cat = len(category_labels)
    if isinstance(leaves_per_category, int):
        leaf_counts = [leaves_per_category] * n_cat
    else:
        leaf_counts = list(leaves_per_category)
        if len(leaf_counts) != n_cat:
            raise ValueError("leaves_per_category list must have one entry per category")

    leaf_w, leaf_h = 130, 65
    # a category at the left/right edge can fan out several leaves — size the margin
    # to the widest fan-out so it doesn't get clipped off the canvas
    leaf_half_spreads = [((leaf_w + 60) * (max(n, 1) - 1) + leaf_w) / 2 for n in leaf_counts]
    margin = max(180, max(leaf_half_spreads) + 20)

    cat_spacing = 330
    width = max(1100, int(margin * 2 + cat_spacing * max(0, n_cat - 1)))
    height = 300 + 260
    img = Image.new("RGB", (width, height), "white")
    d = ImageDraw.Draw(img)
    font = _load_font(20)
    font_bold = _load_font(22, bold=True)

    root_box = (width // 2 - 110, 20, width // 2 + 110, 75)
    d.rectangle(root_box, outline="black", width=3)
    tw = d.textlength(root_label, font=font_bold)
    d.text(((root_box[0] + root_box[2]) / 2 - tw / 2, (root_box[1] + root_box[3]) / 2 - 12),
           root_label, fill="black", font=font_bold)

    bar_y = 140
    d.line([(width // 2, root_box[3]), (width // 2, bar_y)], fill="black", width=2)

    cat_centers = [margin + i * (width - 2 * margin) / max(1, n_cat - 1) for i in range(n_cat)] \
        if n_cat > 1 else [width // 2]
    cat_box_w, cat_box_h = 200, 70
    cat_top = 190
    d.line([(cat_centers[0], bar_y), (cat_centers[-1], bar_y)], fill="black", width=2)

    cat_boxes = []
    for cx in cat_centers:
        box = (cx - cat_box_w / 2, cat_top, cx + cat_box_w / 2, cat_top + cat_box_h)
        cat_boxes.append(box)
        _arrow(d, cx, bar_y, cx, cat_top - 2, width=2)
        d.rectangle(box, outline="black", width=3)

    for box, label in zip(cat_boxes, category_labels):
        if label:
            lines = label.split("\n")
            total_h = len(lines) * 24
            cy = (box[1] + box[3]) / 2 - total_h / 2
            for line in lines:
                tw = d.textlength(line, font=font)
                d.text(((box[0] + box[2]) / 2 - tw / 2, cy), line, fill="black", font=font)
                cy += 24

    leaf_top = 420
    leaf_bar_y = 350
    for box, n_leaves in zip(cat_boxes, leaf_counts):
        if n_leaves <= 0:
            continue
        cx = (box[0] + box[2]) / 2
        span = (leaf_w + 60) * (n_leaves - 1)
        leaf_centers = [cx - span / 2 + i * (span / max(1, n_leaves - 1) if n_leaves > 1 else 0)
                         for i in range(n_leaves)]
        d.line([(cx, box[3]), (cx, leaf_bar_y)], fill="black", width=2)
        if n_leaves > 1:
            d.line([(leaf_centers[0], leaf_bar_y), (leaf_centers[-1], leaf_bar_y)], fill="black", width=2)
        for lx in leaf_centers:
            _arrow(d, lx, leaf_bar_y, lx, leaf_top - 2, width=2)
            lbox = (lx - leaf_w / 2, leaf_top, lx + leaf_w / 2, leaf_top + leaf_h)
            d.rectangle(lbox, outline="black", width=3)

    crop_bottom = leaf_top + leaf_h + 20
    img = img.crop((0, 0, width, min(height, crop_bottom)))
    img.save(out_path)
    return out_path


# ---------------------------------------------------------------------------
# Incremental icon library
# ---------------------------------------------------------------------------

def _load_manifest():
    if not os.path.exists(MANIFEST_PATH):
        return {}
    with open(MANIFEST_PATH, "r", encoding="utf-8") as f:
        return json.load(f)


def _save_manifest(manifest):
    with open(MANIFEST_PATH, "w", encoding="utf-8") as f:
        json.dump(manifest, f, indent=2)


def lookup_icon(term):
    """Returns an absolute path to an icon for `term`, or None if not in the library yet.
    Matching is case-insensitive exact match on the manifest key for now — no fuzzy
    matching, since a wrong icon is worse than an honest 'not found'."""
    manifest = _load_manifest()
    key = term.strip().lower()
    rel = manifest.get(key)
    if rel is None:
        return None
    path = os.path.join(ICONS_DIR, rel)
    return path if os.path.exists(path) else None


def register_icon(term, filename):
    """Adds a newly-sourced icon (already saved as ICONS_DIR/filename) to the manifest,
    keyed by lowercased term, so future papers reuse it instead of re-sourcing.

    Also mirrors the icon file and the updated manifest into Supabase Storage -- the
    git-committed icon library (everything seeded before this ran) ships with the code
    and needs no persistence of its own, but a teacher's freshly-uploaded icon is a
    runtime write to local disk, which doesn't survive a restart on Render. Storage is
    the durable copy; sync_custom_icons_from_storage() restores it to local disk (so the
    existing ICONS_DIR static mount can keep serving it unchanged) on the next startup."""
    manifest = _load_manifest()
    manifest[term.strip().lower()] = filename
    _save_manifest(manifest)

    try:
        import storage
        with open(os.path.join(ICONS_DIR, filename), "rb") as f:
            storage.upload(f"icons/{filename}", f.read(), content_type="image/png")
        with open(MANIFEST_PATH, "rb") as f:
            storage.upload("icons/manifest.json", f.read(), content_type="application/json")
    except Exception as e:
        # Local disk + the in-memory manifest are already updated, so this icon works
        # for the rest of this process's life either way -- a Storage hiccup here
        # shouldn't fail the upload the teacher is actively waiting on. It just means
        # this one icon won't survive the next restart, same as before this existed.
        print(f"[register_icon] Storage sync failed (non-fatal): {type(e).__name__}: {e}")


def sync_custom_icons_from_storage():
    """Called once at startup: restores any teacher-uploaded icons from Storage that
    aren't already on local disk (e.g. after a fresh deploy wiped it), merging Storage's
    manifest.json into the local one rather than overwriting it, since the local one
    (git-committed) already has the full seeded library Storage never holds a copy of."""
    import storage
    try:
        remote_manifest_bytes = storage.download("icons/manifest.json")
    except Exception as e:
        print(f"[sync_custom_icons_from_storage] couldn't reach Storage (non-fatal): {type(e).__name__}: {e}")
        return
    if remote_manifest_bytes is None:
        return

    remote_manifest = json.loads(remote_manifest_bytes)
    local_manifest = _load_manifest()
    new_terms = {k: v for k, v in remote_manifest.items() if k not in local_manifest}
    if not new_terms:
        return

    for term, filename in new_terms.items():
        local_path = os.path.join(ICONS_DIR, filename)
        if os.path.exists(local_path):
            continue
        data = storage.download(f"icons/{filename}")
        if data is None:
            continue
        with open(local_path, "wb") as f:
            f.write(data)

    local_manifest.update(new_terms)
    _save_manifest(local_manifest)
    print(f"[sync_custom_icons_from_storage] restored {len(new_terms)} icon(s) from Storage")


if __name__ == "__main__":
    # seed the manifest with the 5 icons already sourced+vetted by hand this session
    for term, filename in [
        ("vegetable", "vegetable.png"),
        ("igloo", "igloo.png"),
        ("chilly", "chilly.png"),
        ("chili", "chilly.png"),
        ("hand", "hand.png"),
        ("tent", "tent.png"),
    ]:
        register_icon(term, filename)
    print("Seeded manifest:", _load_manifest())
