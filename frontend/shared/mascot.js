// Ms. Folio — roaming desktop-companion mascot (locked design: navy/gold/cream world,
// red cardigan, glasses, wavy hair). Self-contained: injects her own markup on load and
// runs a simple walk/sit/teach state machine along the bottom of the viewport.
// Non-interactive (pointer-events: none) so she can never block a click underneath her.
// Include on any page with <script src="/shared/mascot.js"></script> to have her roam it.

(function () {
  const WALK_SPEED = 45; // px/sec
  const BOTTOM_OFFSET = 10;
  const SIZE = 64; // rendered height in px
  const WIDTH = Math.round(SIZE * 0.59); // matches the 100:170 viewBox aspect ratio

  const POSES = {
    walk: `<svg viewBox="0 0 100 170" width="${WIDTH}" height="${SIZE}">
      <path d="M26 46 Q20 20 50 14 Q80 20 74 46 Q84 58 76 70 Q86 80 76 90 L68 90 Q66 60 50 56 Q34 60 32 90 L24 90 Q14 80 24 70 Q16 58 26 46 Z" fill="#7A4A2E"/>
      <ellipse cx="50" cy="48" rx="21" ry="23" fill="#E8B890"/>
      <path d="M29 42 Q50 24 71 42 Q68 30 50 27 Q32 30 29 42 Z" fill="#7A4A2E"/>
      <circle cx="40" cy="50" r="8" fill="none" stroke="#3A2A1E" stroke-width="2"/>
      <circle cx="60" cy="50" r="8" fill="none" stroke="#3A2A1E" stroke-width="2"/>
      <line x1="48.5" y1="50" x2="51.5" y2="50" stroke="#3A2A1E" stroke-width="2"/>
      <path d="M40 62 Q50 69 60 62" stroke="#8C3D23" stroke-width="2.2" fill="none" stroke-linecap="round"/>
      <rect x="44" y="66" width="12" height="12" fill="#E8B890"/>
      <path d="M18 100 Q10 106 8 120" stroke="#D92A2A" stroke-width="9" fill="none" stroke-linecap="round"/>
      <path d="M82 100 Q90 108 92 120" stroke="#D92A2A" stroke-width="9" fill="none" stroke-linecap="round"/>
      <path d="M30 82 Q50 74 70 82 L74 118 L26 118 Z" fill="#D92A2A"/>
      <path d="M44 80 L50 92 L56 80 Z" fill="#F7F3EA"/>
      <path d="M26 118 L74 118 L70 132 L30 132 Z" fill="#171331"/>
      <line x1="40" y1="132" x2="34" y2="158" stroke="#E8B890" stroke-width="8" stroke-linecap="round"/>
      <line x1="60" y1="132" x2="68" y2="156" stroke="#E8B890" stroke-width="8" stroke-linecap="round"/>
      <ellipse cx="33" cy="161" rx="7" ry="4" fill="#3A2A1E"/>
      <ellipse cx="69" cy="159" rx="7" ry="4" fill="#3A2A1E"/>
    </svg>`,
    sit: `<svg viewBox="0 0 100 170" width="${WIDTH}" height="${SIZE}">
      <path d="M26 46 Q20 20 50 14 Q80 20 74 46 Q84 58 76 70 Q86 80 76 90 L68 90 Q66 60 50 56 Q34 60 32 90 L24 90 Q14 80 24 70 Q16 58 26 46 Z" fill="#7A4A2E"/>
      <ellipse cx="50" cy="48" rx="21" ry="23" fill="#E8B890"/>
      <path d="M29 42 Q50 24 71 42 Q68 30 50 27 Q32 30 29 42 Z" fill="#7A4A2E"/>
      <circle cx="40" cy="50" r="8" fill="none" stroke="#3A2A1E" stroke-width="2"/>
      <circle cx="60" cy="50" r="8" fill="none" stroke="#3A2A1E" stroke-width="2"/>
      <line x1="48.5" y1="50" x2="51.5" y2="50" stroke="#3A2A1E" stroke-width="2"/>
      <path d="M40 62 Q50 69 60 62" stroke="#8C3D23" stroke-width="2.2" fill="none" stroke-linecap="round"/>
      <rect x="44" y="66" width="12" height="12" fill="#E8B890"/>
      <path d="M28 90 Q16 98 20 110" stroke="#D92A2A" stroke-width="9" fill="none" stroke-linecap="round"/>
      <path d="M72 90 Q84 98 80 110" stroke="#D92A2A" stroke-width="9" fill="none" stroke-linecap="round"/>
      <path d="M30 82 Q50 74 70 82 L72 104 L28 104 Z" fill="#D92A2A"/>
      <path d="M44 80 L50 92 L56 80 Z" fill="#F7F3EA"/>
      <path d="M35 104 L18 110 L24 132 L40 128 Z" fill="#171331"/>
      <path d="M65 104 L82 110 L76 132 L60 128 Z" fill="#171331"/>
      <ellipse cx="22" cy="135" rx="7" ry="4" fill="#3A2A1E"/>
      <ellipse cx="78" cy="135" rx="7" ry="4" fill="#3A2A1E"/>
    </svg>`,
    teach: `<svg viewBox="0 0 100 170" width="${WIDTH}" height="${SIZE}">
      <path d="M26 46 Q20 20 50 14 Q80 20 74 46 Q84 58 76 70 Q86 80 76 90 L68 90 Q66 60 50 56 Q34 60 32 90 L24 90 Q14 80 24 70 Q16 58 26 46 Z" fill="#7A4A2E"/>
      <ellipse cx="50" cy="48" rx="21" ry="23" fill="#E8B890"/>
      <path d="M29 42 Q50 24 71 42 Q68 30 50 27 Q32 30 29 42 Z" fill="#7A4A2E"/>
      <circle cx="40" cy="50" r="8" fill="none" stroke="#3A2A1E" stroke-width="2"/>
      <circle cx="60" cy="50" r="8" fill="none" stroke="#3A2A1E" stroke-width="2"/>
      <line x1="48.5" y1="50" x2="51.5" y2="50" stroke="#3A2A1E" stroke-width="2"/>
      <path d="M40 62 Q50 69 60 62" stroke="#8C3D23" stroke-width="2.2" fill="none" stroke-linecap="round"/>
      <rect x="44" y="66" width="12" height="12" fill="#E8B890"/>
      <path d="M66 88 Q80 76 84 58" stroke="#D92A2A" stroke-width="9" fill="none" stroke-linecap="round"/>
      <line x1="84" y1="58" x2="98" y2="6" stroke="#8C5A2E" stroke-width="3" stroke-linecap="round"/>
      <path d="M34 88 Q22 94 20 106" stroke="#D92A2A" stroke-width="9" fill="none" stroke-linecap="round"/>
      <rect x="10" y="104" width="18" height="13" rx="1.5" fill="#F2B84B"/>
      <line x1="19" y1="104" x2="19" y2="117" stroke="#8C5A2E" stroke-width="1.2"/>
      <path d="M30 82 Q50 74 70 82 L74 118 L26 118 Z" fill="#D92A2A"/>
      <path d="M44 80 L50 92 L56 80 Z" fill="#F7F3EA"/>
      <path d="M26 118 L74 118 L70 132 L30 132 Z" fill="#171331"/>
      <line x1="44" y1="132" x2="43" y2="158" stroke="#E8B890" stroke-width="8" stroke-linecap="round"/>
      <line x1="56" y1="132" x2="57" y2="158" stroke="#E8B890" stroke-width="8" stroke-linecap="round"/>
      <ellipse cx="43" cy="161" rx="7" ry="4" fill="#3A2A1E"/>
      <ellipse cx="57" cy="161" rx="7" ry="4" fill="#3A2A1E"/>
    </svg>`,
  };

  function randRange(min, max) { return min + Math.random() * (max - min); }

  function init() {
    // One instance per page load only -- guards against a page accidentally including
    // this script twice.
    if (document.getElementById("ms-folio")) return;

    const el = document.createElement("div");
    el.id = "ms-folio";
    el.setAttribute("aria-hidden", "true");
    el.style.cssText = `
      position: fixed; bottom: ${BOTTOM_OFFSET}px; left: 0px; z-index: 2147483000;
      pointer-events: none; filter: drop-shadow(0 3px 4px rgba(0,0,0,0.25));
      transition: transform 0.3s ease; line-height: 0;
    `;
    el.innerHTML = POSES.walk;
    document.body.appendChild(el);

    const maxX = () => Math.max(0, window.innerWidth - WIDTH);
    let x = Math.random() * maxX();
    let dir = Math.random() < 0.5 ? -1 : 1;
    let state = "walk";
    let lastTs = null;
    let stateUntil = performance.now() + randRange(4000, 9000);

    el.style.left = x + "px";
    applyFacing();

    function applyFacing() {
      el.style.transform = dir < 0 ? "scaleX(-1)" : "scaleX(1)";
    }

    function pickRestState() {
      // Called only when leaving "walk" -- weighted so walking is still the most
      // common thing she's doing; teach is the rarest, most deliberate-feeling pose.
      const r = Math.random();
      if (r < 0.6) return "sit";
      return "teach";
    }

    function setState(next) {
      state = next;
      el.innerHTML = POSES[state] || POSES.walk;
      if (state === "walk") {
        dir = Math.random() < 0.5 ? -1 : 1;
        applyFacing();
        stateUntil = performance.now() + randRange(4000, 9000);
      } else {
        stateUntil = performance.now() + randRange(3000, 6000);
      }
    }

    function tick(ts) {
      if (lastTs == null) lastTs = ts;
      const dt = (ts - lastTs) / 1000;
      lastTs = ts;

      if (state === "walk") {
        x += dir * WALK_SPEED * dt;
        const bound = maxX();
        if (x <= 0) { x = 0; dir = 1; applyFacing(); }
        if (x >= bound) { x = bound; dir = -1; applyFacing(); }
        el.style.left = x + "px";
      }

      if (ts >= stateUntil) {
        setState(state === "walk" ? pickRestState() : "walk");
      }

      requestAnimationFrame(tick);
    }
    requestAnimationFrame(tick);

    window.addEventListener("resize", () => {
      const bound = maxX();
      if (x > bound) { x = bound; el.style.left = x + "px"; }
    });
  }

  // Ms. Folio hidden for now (2026-10-16) -- user wants to revisit her design/behavior
  // once everything else is settled, not delete this. Uncomment to bring her back:
  //
  // if (document.readyState === "loading") {
  //   document.addEventListener("DOMContentLoaded", init);
  // } else {
  //   init();
  // }
})();
