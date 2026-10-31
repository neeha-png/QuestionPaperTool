// Small fetch helpers shared across pages. No build step/framework — plain script,
// loaded via <script src="/shared/api.js"> before each page's own inline script.

// Escapes text safely for both HTML content and a quoted attribute value -- shared here
// (rather than only in review_editor.js's escapeAttr/account.html's local escapeHtml)
// since this is loaded on every page, including ones like signup.html that render
// other users' data (school names) without loading the heavier review editor.
function escapeHtml(s) {
  return String(s ?? "").replace(/&/g, "&amp;").replace(/"/g, "&quot;").replace(/</g, "&lt;");
}

async function apiGet(path) {
  const res = await fetch(path, { credentials: "include" });
  return { ok: res.ok, status: res.status, data: await safeJson(res) };
}

async function apiSend(method, path, body) {
  const res = await fetch(path, {
    method,
    credentials: "include",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  return { ok: res.ok, status: res.status, data: await safeJson(res) };
}

async function apiPostForm(path, formData) {
  const res = await fetch(path, { method: "POST", credentials: "include", body: formData });
  return { ok: res.ok, status: res.status, data: await safeJson(res) };
}

async function safeJson(res) {
  try { return await res.json(); } catch (e) { return null; }
}

function apiErrorMessage(data) {
  if (!data) return "Something went wrong.";
  if (typeof data.detail === "string") return data.detail;
  if (Array.isArray(data.detail)) {
    return data.detail.map(d => {
      const field = Array.isArray(d.loc) ? d.loc[d.loc.length - 1] : "field";
      return `${field}: ${d.msg}`;
    }).join("; ");
  }
  return JSON.stringify(data.detail || data);
}

// Fetches the current user, or null if not signed in. Never throws.
async function currentUser() {
  const { ok, data } = await apiGet("/api/auth/me");
  return ok ? data : null;
}

// Fills in the shared top-nav's user area once we know who's signed in (or not).
function renderNavUser(user, { onLoginPage } = {}) {
  const el = document.getElementById("nav-user");
  if (!el) return;
  if (user) {
    // No "My Papers" link here — every page that reaches this already has one in its
    // own static topnav-links (index.html, papers.html); login/signup redirect away
    // before a logged-in user would even see this area.
    const initials = escapeHtml((user.display_name || user.email || "?").trim().slice(0, 2).toUpperCase());
    el.innerHTML = `
      <div class="avatar">${initials}</div>
      <a href="#" id="nav-logout" style="font-weight:600;">Sign out</a>
    `;
    document.getElementById("nav-logout").addEventListener("click", async (e) => {
      e.preventDefault();
      await apiSend("POST", "/api/auth/logout", {});
      window.location.href = "/";
    });
  } else if (!onLoginPage) {
    el.innerHTML = `
      <a href="/login.html" class="nav-signin" style="font-weight:700;">Sign in</a>
      <a href="/signup.html" class="btn-primary" style="padding:9px 18px; font-size:13px;">Sign up</a>
    `;
  }
}

// Wires the mobile hamburger button (#nav-toggle), if the page has one, to show/hide
// the collapsed .topnav-links/.topnav-user panel (see style.css's nav-open rules).
// Self-wiring at script load rather than requiring each page to call it — this script
// tag always sits after the nav markup in the page, so #nav-toggle already exists by
// the time this runs.
(function wireNavToggle() {
  const btn = document.getElementById("nav-toggle");
  const nav = btn && btn.closest(".topnav");
  if (!btn || !nav) return;
  btn.addEventListener("click", () => nav.classList.toggle("nav-open"));
  nav.addEventListener("click", (e) => {
    if (e.target.tagName === "A") nav.classList.remove("nav-open");
  });
})();
