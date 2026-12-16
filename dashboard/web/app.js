/* ZEMBO by Triazine Software: website monitoring dashboard (vanilla JS, no dependencies). */
"use strict";

const main = document.getElementById("main");
const REFRESH_MS = 60_000;
const S = { overview: null, siteIndex: 0, range: "7d", data: { table: null, status: "", source: "", from: "", to: "", q: "", page: 1, size: 25, sort: "id", dir: "desc" }, timer: null, firstPaint: true };

/* ---------- helpers ---------- */
/* The page's security policy forbids style="..." in markup, so per-item values travel as data-
   attributes and are set here, before the browser paints the new content. */
function applyStyles(root) {
  root.querySelectorAll("[data-bg],[data-i],[data-w]").forEach(el => {
    if (el.dataset.bg) el.style.background = el.dataset.bg;
    if (el.dataset.i) el.style.setProperty("--i", el.dataset.i);
    if (el.dataset.w) el.style.width = el.dataset.w;
  });
}
new MutationObserver(list => list.forEach(m => m.target.nodeType === 1 && applyStyles(m.target.parentNode || m.target)))
  .observe(document.documentElement, { childList: true, subtree: true });
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (id, cls = "i") => `<svg class="${cls}" aria-hidden="true"><use href="#i-${id}"/></svg>`;
/* The database stores the SERVER's local clock as plain text ("2026-12-10 17:51:38"). TZ_MIN is the server's UTC
   offset in minutes (sent by the server in X-Server-UTC-Offset), so a time is read correctly even when the server
   (often UTC) and the person's browser (IST) are in different time zones. Until it is known, use the browser's. */
let TZ_MIN = null;
const parseT = t => {
  const [d, h] = String(t).split(" "); const [y, m, dd] = d.split("-").map(Number); const [hh, mi, ss] = (h || "0:0:0").split(":").map(Number);
  return TZ_MIN == null ? new Date(y, m - 1, dd, hh, mi, ss) : new Date(Date.UTC(y, m - 1, dd, hh, mi, ss || 0) - TZ_MIN * 60000);
};
const utcLabel = min => `UTC${min < 0 ? "−" : "+"}${String(Math.floor(Math.abs(min) / 60)).padStart(2, "0")}:${String(Math.abs(min) % 60).padStart(2, "0")}`;
/* Raw database times are shown as stored; when the server's clock differs from this browser's, say so. */
const tzNote = () => TZ_MIN == null || TZ_MIN === -new Date().getTimezoneOffset() ? "" : ` · times are server time (${utcLabel(TZ_MIN)})`;
const fmtMs = ms => ms == null ? "—" : ms.toLocaleString("en-IN");
const fmtPct = p => p == null ? "—" : (p >= 99.995 ? "100" : p.toFixed(2));
const hhmm = t => t ? parseT(t).toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false }) : "—";
const dayTime = t => t ? parseT(t).toLocaleString("en-IN", { day: "2-digit", month: "short", hour: "2-digit", minute: "2-digit", hour12: false }) : "—";
function ago(t) {
  if (!t) return "never";
  const s = Math.max(0, (Date.now() - parseT(t)) / 1000);
  if (s < 60) return "just now";
  if (s < 3600) return `${Math.round(s / 60)} min ago`;
  if (s < 86400) return `${Math.round(s / 3600)} h ago`;
  return `${Math.round(s / 86400)} d ago`;
}
function dur(s) {
  if (s < 60) return `${s}s`;
  const m = Math.round(s / 60);
  if (m < 60) return `${m} min`;
  const h = Math.floor(m / 60);
  return h < 24 ? `${h} h ${m % 60} min` : `${Math.floor(h / 24)} d ${h % 24} h`;
}
/* risk colour for a figure: r-ok (green), r-warn (amber), r-bad (red), "" when no data */
const riskUp = p => p == null ? "" : p >= 99 ? "r-ok" : p >= 95 ? "r-warn" : "r-bad";
const riskMs = (ms, slow) => ms == null ? "" : ms < slow * 0.66 ? "r-ok" : ms < slow ? "r-warn" : "r-bad";
const STATE_LABEL = { online: "Online", slow: "Attention", down: "Down", nodata: "No data", paused: "Testing off" };
const chip = (state, cls = "") => `<span class="chip ${state} ${cls}">${STATE_LABEL[state] || state}</span>`;
const logo = (s, cls = "") => `<span class="logo ${s.logo ? "" : "letter "}${cls}" data-bg="${esc(s.logo_bg)}">${s.logo ? `<img src="/logos/${esc(s.logo)}" alt="" loading="lazy">` : `<b aria-hidden="true">${esc([...s.name][0] || "?").toUpperCase()}</b>`}</span>`;
function ballsHTML(list, n, cls = "") {
  const pad = Math.max(0, n - list.length);
  const empty = '<i class="ball empty" aria-hidden="true"></i>'.repeat(pad);
  const balls = list.map(b => {
    const tip = `${dayTime(b.t)} · ${STATE_LABEL[b.s]}${b.ms != null ? ` · ${fmtMs(b.ms)} ms` : ""}${b.code ? ` · HTTP ${b.code}` : ""}${b.err ? ` · ${b.err}` : ""}${b.manual ? " · manual test" : ""}`;
    return `<i class="ball ${b.s}" title="${esc(tip)}"></i>`;
  }).join("");
  const down = list.filter(b => b.s === "down").length, slow = list.filter(b => b.s === "slow").length;
  const label = `Last ${list.length} checks: ${list.length - down - slow} online, ${slow} need attention, ${down} down`;
  return `<div class="balls ${cls}" role="img" aria-label="${label}">${empty}${balls}</div>`;
}
/* A background refresh rebuilds the page. Remember which control the keyboard was on, then put the focus back. */
function focusKey(root) {
  const a = document.activeElement;
  if (!a || a === document.body || !root.contains(a)) return null;
  const k = Object.keys(a.dataset)[0];
  if (k) return `[data-${k.replace(/[A-Z]/g, m => "-" + m.toLowerCase())}="${CSS.escape(a.dataset[k])}"]`;
  return a.id ? `#${CSS.escape(a.id)}` : null;
}
function restoreFocus(root, key) { if (key) root.querySelector(key)?.focus({ preventScroll: true }); }
/* nothing to refresh while the tab is hidden: catch up as soon as it is shown again */
function skipWhenHidden() { if (document.hidden) { S.stale = true; return true; } return false; }
document.addEventListener("visibilitychange", () => {
  if (document.hidden || !S.stale) return;
  S.stale = false;
  if (S.autoRefresh) S.autoRefresh(); else route();  /* settings pages: refresh the figures, keep unsaved changes */
});
async function api(path) {
  const r = await fetch(new URL(path, location.origin), { headers: { Accept: "application/json" } });
  const off = r.headers.get("X-Server-UTC-Offset");
  if (off !== null && /^-?\d+$/.test(off)) TZ_MIN = Number(off);
  if (r.status === 401) { location.replace("/login"); throw new Error("Signed out"); }
  if (!r.ok) throw new Error((await r.json().catch(() => ({}))).error || `Server answered ${r.status}`);
  return r.json();
}
function setLive(ok, text) {
  const live = document.getElementById("live");
  live.classList.toggle("err", !ok);
  live.querySelector("span").textContent = ok ? "Live" : "Connection problem";
  document.getElementById("updated").textContent = text;
}
function errorBox(e) {
  return `<div class="notice"><b>Couldn't load the data.</b> ${esc(e.message)}. The dashboard will retry automatically, or press “Refresh now”.</div>`;
}
const sites = () => (S.overview ? S.overview.sites : []);

/* ---------- router ---------- */
function route() {
  const [, page, arg] = location.hash.replace(/^#/, "").split("/");
  document.querySelectorAll("[data-nav]").forEach(a => a.removeAttribute("aria-current"));
  const which = page === "site" || page === "mail" ? "site" : page === "data" ? "data"
    : page === "random" ? "random" : page === "scheduled" ? "scheduled" : page === "admin" ? "admin" : page === "add" ? "add" : page === "activity" ? "activity" : page === "users" ? "users" : "overview";
  S.autoRefresh = S.usersLoad = null;
  document.querySelector(`[data-nav="${which}"]`).setAttribute("aria-current", "page");
  if (which === "site" && S.lastPage !== "site") openSubnav(true);
  S.lastPage = which;
  clearInterval(S.timer);
  S.pageToken = (S.pageToken || 0) + 1;  /* a page still loading must not paint over the new one */
  if (page === "mail") return showMail(arg);
  if (which === "random" || which === "scheduled") return showAuto(which);
  if (which === "admin") return showAdminEmail();
  if (which === "add") return showAdd();
  if (which === "activity") return showActivity();
  if (which === "users") return showUsers();
  if (which === "site") return showSite(arg);
  if (which === "data") return showData(arg);
  return showOverview();
}
/* picking another website inside the data explorer keeps the scroll position (and the list in view) */
const dataHash = h => /^#\/data\/\w+$/.test(h);
S.lastHash = location.hash;
window.addEventListener("hashchange", () => {
  const stay = dataHash(S.lastHash) && dataHash(location.hash);
  S.lastHash = location.hash;
  route(); main.focus({ preventScroll: true });
  if (!stay) window.scrollTo({ top: 0 });
});
document.getElementById("refresh").addEventListener("click", () => {
  if (location.hash.startsWith("#/mail/") && S.mailHist) S.mailHist();  /* keep an unsent draft */
  else if (S.autoRefresh && AUTO_PAGES.includes(location.hash.split("/")[1])) S.autoRefresh();  /* keep unsaved settings */
  else if (location.hash === "#/users" && S.usersLoad) S.usersLoad();  /* keep what is typed */
  else if (location.hash === "#/add") loadOverview().then(paintAdded, () => setLive(false, "Press Refresh to retry"));  /* keep what is typed */
  else route();
});

/* dropdown under "Site pages" in the side menu */
function renderRailSites() {
  const ul = document.getElementById("subnav");
  if (!ul || !S.overview) return;
  const cur = (location.hash.match(/^#\/(?:site|mail)\/(\w+)/) || [])[1] || "";
  ul.innerHTML = sites().map(x => `<li><a href="#/site/${x.table}" title="${esc(x.name)}: ${STATE_LABEL[effState(x)]}" ${x.table === cur ? 'aria-current="true"' : ""}><span class="dd-dot ${effState(x)}"></span><span class="dd-name">${esc(x.name)}</span><span class="dd-state ${effState(x)}">${STATE_LABEL[effState(x)]}</span></a></li>`).join("");
}
(function () {
  const box = document.getElementById("navSub"), caret = document.getElementById("subCaret");
  caret.onclick = () => { const o = box.classList.toggle("open"); caret.setAttribute("aria-expanded", o); caret.setAttribute("aria-label", o ? "Hide websites" : "Show websites"); };
})();
function openSubnav(on) { const b = document.getElementById("navSub"); b.classList.toggle("open", on); document.getElementById("subCaret").setAttribute("aria-expanded", on); }

async function loadOverview() {
  S.overview = await api("/api/overview");
  renderRailSites();
  const me = S.overview.me, out = document.getElementById("signout");
  document.getElementById("usersBtn").hidden = !me.admin;
  document.documentElement.classList.toggle("is-admin", me.admin);
  out.title = `Signed in as ${me.name}`; out.setAttribute("aria-label", `Sign out (signed in as ${me.name})`);
  setLive(true, `Updated ${hhmm(S.overview.generated_at)} · every 60 s`);
  return S.overview;
}

/* ---------- 1. overview ---------- */
async function showOverview() {
  const token = S.pageToken;
  if (!S.overview) main.innerHTML = `<div class="u-height-46px-width-40p skel"></div><div class="u-height-120px-margin-top-26px skel"></div><div class="u-height-520px-margin-top-30px skel"></div>`;
  try { await loadOverview(); } catch (e) { if (token !== S.pageToken) return; setLive(false, "Retrying in 60 s"); main.innerHTML = errorBox(e); S.timer = setInterval(showOverview, REFRESH_MS); return; }
  if (token !== S.pageToken) return;  /* the user already moved on */
  renderOverview();
  S.timer = setInterval(async () => { if (skipWhenHidden()) return; try { await loadOverview(); if (token === S.pageToken) renderOverview(true); } catch (e) { setLive(false, "Retrying in 60 s"); } }, REFRESH_MS);
}

/* second check under the site name: "Login check · Pass · Invalid User." */
function overviewCheck2(s) {
  const l = s.last;
  if (!l || l.check2_ok == null) return "";
  const label = s.check === "login" ? "Login check" : "Content check";
  const msg = typeof check2Text === "function" ? check2Text(l) : (l.check2_detail || "");
  return `<span class="chk2 ${l.check2_ok ? "ok" : "bad"}" title="${esc(msg)}">${label} · <b>${l.check2_ok ? "Pass" : "Fail"}</b>${msg ? ` · ${esc(msg)}` : ""}</span>`;
}

function renderOverview(quiet) {
  const list = sites();
  const live = list.filter(s => s.state !== "paused"), off = list.length - live.length;
  const withData = live.filter(s => s.state !== "nodata");
  const down = list.filter(s => s.state === "down"), slow = list.filter(s => s.state === "slow" || (s.state !== "down" && manualFailed(s)));
  const up = withData.length - down.length;
  const dayChecks = withData.reduce((a, s) => a + s.day.checks, 0);
  const dayUp = withData.reduce((a, s) => a + (s.day.uptime == null ? 0 : s.day.uptime * s.day.checks / 100), 0);
  const avgs = withData.map(s => s.day.avg_ms).filter(v => v != null);
  const avg = avgs.length ? Math.round(avgs.reduce((a, b) => a + b, 0) / avgs.length) : null;
  const latest = withData.map(s => s.last.checked_at).sort().pop();
  const fk = quiet ? focusKey(main) : null;

  /* A dashboard that stopped testing must not keep saying "all online": a day without any check is a warning
     (26 h, so one test a day is fine). */
  const oldH = latest ? (Date.now() - parseT(latest)) / 36e5 : 0, old = oldH > 26;
  const oldText = old ? `<div class="notice" role="status"><b>These results are old.</b> The last check was ${dayTime(latest)} (${ago(latest)}), so a website may have gone down since. ${S.overview.auto_on ? `Automatic testing is on but has saved nothing: look at <a href="#/scheduled">Scheduled test</a>.` : `Automatic testing is switched off: turn it on under <a href="#/scheduled">Scheduled test</a>, or press “Test all websites”.`}</div>` : "";

  let headline;
  if (!live.length) headline = `Testing is off for every website`;
  else if (!withData.length) headline = `No checks recorded yet`;
  else if (down.length) headline = `<span class="bad">${down.length} ${down.length === 1 ? "website is" : "websites are"} down</span>`;
  else if (old) headline = `<span class="warn">No check for ${oldH < 48 ? `${Math.round(oldH)} hours` : `${Math.round(oldH / 24)} days`}</span>`;
  else if (slow.length) headline = `All up, <span class="warn">${slow.length} need${slow.length === 1 ? "s" : ""} attention</span>`;
  else headline = `<span class="ok">All systems online</span>`;

  const rows = list.map((s, i) => `
    <a class="board-row${s.state === "paused" ? " paused" : ""}" data-t="${s.table}" href="#/site/${s.table}" data-i="${i}" aria-label="${esc(s.name)}: ${STATE_LABEL[s.state]}. Open site page">
      ${logo(s)}
      <div class="site-cell"><b>${esc(s.name)}</b><span>${esc(s.url)}</span>${overviewCheck2(s)}<span class="chk2 man" data-man="${s.table}">${esc(manualLineText(s.table))}</span></div>
      <div class="st">${statusCell(s)}</div>
      <div class="num"${s.day.uptime == null ? ' title="No checks in the last 24 h"' : ""}>${fmtPct(s.day.uptime)}<small>${s.day.uptime == null ? "" : "%"}</small></div>
      <div class="num">${fmtMs(s.last && s.last.response_ms)}<small>${s.last && s.last.response_ms != null ? "ms" : ""}</small></div>
      ${s.balls.length ? ballsHTML(s.balls.slice(-20), 20) : `<span class="dim">Waiting for the first check</span>`}
      <span class="go">${icon("right")}</span>
    </a>`).join("");

  main.innerHTML = `
    <div class="${S.firstPaint && !quiet ? "flip" : ""}">
      <header class="page-head">
        <div><h1>${headline}</h1>
          <p class="lede">${withData.length ? `${up} of ${live.length} websites ${old ? "passed the last time" : "passing"} · last check ${latest ? `${old ? dayTime(latest) : hhmm(latest)} (${ago(latest)})` : "—"}${off ? ` · testing is off for ${off}` : ""}` : `Run any *_monitor.py script and its results appear here.`}</p></div>
        <div class="btn-row"><button type="button" class="btn gold" id="testAll" ${live.length ? "" : "disabled"}>Test all websites</button>${down.slice(0, 3).map(x => `<button type="button" class="btn why-btn" data-why="${x.table}" aria-label="Find out why ${esc(x.name)} is down">${down.length > 1 ? `Why is ${esc(x.name)} down?` : "Find out why"}</button>`).join("")}</div>
      </header>
      <div id="manualBanner" aria-live="polite"></div>
      ${oldText}
      ${S.overview.db_exists ? "" : `<div class="notice"><b>monitor.db not found.</b> It's created automatically the first time a monitor script runs.</div>`}
      <section class="plates" aria-label="Summary">
        <div class="plate ${down.length ? "r-bad" : slow.length ? "r-warn" : withData.length ? "r-ok" : ""}" data-i="0"><span>Online now</span><b>${up}<small>/ ${live.length}</small></b><em>${down.length + slow.length ? `${down.length + slow.length} ${down.length + slow.length === 1 ? "site needs" : "sites need"} attention` : old ? "At the last check" : "Nothing needs attention"}</em></div>
        <div class="plate ${dayChecks ? riskUp(100 * dayUp / dayChecks) : ""}" data-i="1"><span>Uptime, last 24 h</span><b>${dayChecks ? fmtPct(100 * dayUp / dayChecks) : "—"}<small>${dayChecks ? "%" : ""}</small></b><em>${dayChecks ? `${dayChecks.toLocaleString("en-IN")} ${dayChecks === 1 ? "check" : "checks"} across all sites · scheduled and manual` : withData.length ? "No checks in the last 24 h" : "No checks yet"}</em></div>
        <div class="plate ${riskMs(avg, S.overview.slow_ms)}" data-i="2"><span>Average response</span><b>${fmtMs(avg)}<small>${avg != null ? "ms" : ""}</small></b><em>Mean of each site's 24 h average</em></div>
        <div class="plate ${down.length ? "alert r-bad" : "r-ok"}" data-i="3"><span>Down right now</span><b>${down.length}</b><em>${down.length ? esc(down.map(s => s.name).join(", ")) : old ? "At the last check" : "No open outages"}</em></div>
      </section>
      <h2>All websites <span class="count">Each square is one check, oldest to newest · click a website for details</span></h2>
      <div class="legend top"><span><i class="ball"></i>Online</span><span class="att-key" tabindex="0" role="button" aria-describedby="attTip"><i class="ball slow"></i><b>Attention</b></span><span><i class="ball down"></i>Down</span><span><i class="ball empty"></i>No check yet</span></div>
      <div class="stage"><div class="board" id="board">
        <div class="board-head" aria-hidden="true"><span></span><span>Website</span><span>Status</span><span>Uptime 24 h</span><span>Response</span><span>Last 20 checks</span><span></span></div>
        ${rows}
      </div></div>
    </div>`;
  S.firstPaint = false;
  document.getElementById("testAll").onclick = testAll;
  paintOverviewManual();
  restoreFocus(main, fk);
}

/* the board leans toward the pointer: a little parallax, never enough to blur text */
function tiltBoard() {
  const board = document.getElementById("board");
  if (!board || matchMedia("(prefers-reduced-motion: reduce)").matches || matchMedia("(max-width:960px)").matches) return;
  const stage = board.parentElement;
  stage.addEventListener("pointermove", e => {
    const r = stage.getBoundingClientRect();
    const x = (e.clientX - r.left) / r.width - .5, y = (e.clientY - r.top) / r.height - .5;
    board.style.setProperty("--ty", `${(x * 4).toFixed(2)}deg`);
    board.style.setProperty("--tx", `${(7 - y * 3).toFixed(2)}deg`);
  });
  stage.addEventListener("pointerleave", () => { board.style.setProperty("--ty", "0deg"); board.style.setProperty("--tx", "7deg"); });
}

/* ---------- 2. site pages with slider ---------- */
async function showSite(table) {
  const token = S.pageToken, gone = () => token !== S.pageToken;  /* the user has opened something else */
  try { if (!S.overview) await loadOverview(); } catch (e) { if (gone()) return; setLive(false, "Press Refresh to retry"); main.innerHTML = errorBox(e); return; }
  if (gone()) return;
  const list = sites();
  let idx = list.findIndex(s => s.table === table);
  if (idx < 0) { idx = Math.min(S.siteIndex, list.length - 1); history.replaceState(null, "", `#/site/${list[idx].table}`); }
  const dirn = idx === S.siteIndex ? 0 : (idx > S.siteIndex ? 1 : -1);
  S.siteIndex = idx;
  const s = list[idx];

  if (!document.getElementById("viewport")) {
    main.innerHTML = `
      <div class="viewport" id="viewport"><div class="slide" id="slide"></div></div>`;
    document.getElementById("viewport").addEventListener("click", e => { const b = e.target.closest("[data-go]"); if (b) go(+b.dataset.go); });
    swipe(document.getElementById("viewport"));
  }
  renderRailSites();

  const slide = document.getElementById("slide");
  if (dirn) { slide.classList.add(dirn > 0 ? "out-l" : "out-r"); await new Promise(r => setTimeout(r, 230)); }
  if (gone()) return;
  slide.innerHTML = siteSkeleton(s);
  if (dirn) {
    slide.style.transition = "none"; slide.classList.remove("out-l", "out-r"); slide.classList.add(dirn > 0 ? "out-r" : "out-l");
    void slide.offsetWidth; slide.style.transition = ""; slide.classList.remove("out-l", "out-r");
  }
  await renderSite(s);
  if (gone()) return; /* must not start a refresh timer for a page no longer shown */
  S.timer = setInterval(() => { if (!skipWhenHidden()) renderSite(s, true); }, REFRESH_MS);
}

function go(step) {
  const list = sites();
  const i = (S.siteIndex + step + list.length) % list.length;
  location.hash = `#/site/${list[i].table}`;
}
document.addEventListener("keydown", e => {
  if (!location.hash.startsWith("#/site") || e.target.closest("input,select,textarea")) return;
  if (e.key === "ArrowRight") { e.preventDefault(); go(1); }
  if (e.key === "ArrowLeft") { e.preventDefault(); go(-1); }
});
function swipe(el) {
  let x0 = null, y0 = null;
  el.addEventListener("pointerdown", e => { if (e.pointerType !== "mouse") { x0 = e.clientX; y0 = e.clientY; } });
  el.addEventListener("pointerup", e => {
    if (x0 == null) return;
    const dx = e.clientX - x0, dy = e.clientY - y0; x0 = null;
    if (Math.abs(dx) > 60 && Math.abs(dx) > Math.abs(dy) * 1.5) go(dx < 0 ? 1 : -1);
  });
}
/* previous / next website, kept inside the website's header card so it takes no row of its own */
const siteSwitch = () => `<div class="site-switch">
  <button class="arrow" type="button" data-go="-1" aria-label="Previous website" title="Previous website (← key)">${icon("left")}</button>
  <span class="pos"><b>${S.siteIndex + 1}</b> of ${sites().length}</span>
  <button class="arrow" type="button" data-go="1" aria-label="Next website" title="Next website (→ key)">${icon("right")}</button></div>`;
function siteSkeleton(s) {
  return `<div class="panel site-hero">${logo(s, "lg")}<div><h1>${esc(s.name)}</h1><div class="meta"><span>${esc(s.org)}</span></div></div><div class="hero-side">${siteSwitch()}${chip(s.state, "xl")}</div></div>
    <div class="u-margin-top-20px plates">${'<div class="u-height-112px skel"></div>'.repeat(5)}</div>
    <div class="u-height-360px-margin-top-20px skel"></div>`;
}

/* "http=400 msg=Invalid User." -> "Invalid User." ; content checks keep their text */
const HTTP_NAMES = { 400: "Bad Request", 401: "Unauthorized", 403: "Forbidden", 404: "Not Found", 429: "Too Many Requests", 500: "Server Error", 502: "Bad Gateway", 503: "Unavailable", 504: "Gateway Timeout" };
function check2Text(r) {
  const d = r.check2_detail || "";
  const m = d.match(/msg=(.*)$/);
  const msg = m ? m[1].trim() : d;
  if (m && (!msg || msg === "(none)")) { // the login service sent no message: say what actually happened
    const code = (d.match(/http=(\d+)/) || [])[1];
    return code ? `HTTP ${code}${HTTP_NAMES[code] ? " " + HTTP_NAMES[code] : ""}: no usable reply from the login service` : "No reply from the login service";
  }
  return msg;
}
/* "No checks yet" instead of a bare "0 checks"; "1 check" not "1 checks" */
const checksText = n => !n ? "No checks yet" : `${n.toLocaleString("en-IN")} ${n === 1 ? "check" : "checks"}`;

async function renderSite(s, quiet) {
  const slide = document.getElementById("slide");
  if (!slide) return;
  let d; const range = S.range;
  try { d = await api(`/api/site/${s.table}?range=${range}`); setLive(true, `Updated ${hhmm(d.generated_at)} · every 60 s`); }
  catch (e) { setLive(false, "Retrying in 60 s"); if (!quiet) slide.innerHTML = errorBox(e); return; }
  if (range !== S.range) return; // another range was picked meanwhile: its own reply paints
  if (!slide.isConnected || sites()[S.siteIndex]?.table !== s.table) return; // user already moved on
  if (s.state !== d.state && (s.state === "paused" || d.state === "paused")) s.state = d.state; // switched elsewhere
  const k = d.kpi || {}, last = d.last;
  const checkText = s.check === "login"
    ? "Homepage must return HTTP 200 and the login API must reject an unregistered email with the expected message."
    : !s.custom ? "Homepage must return HTTP 200 and contain the site's expected text."
    : s.expect_text ? `Homepage must return HTTP 200 and contain “${esc(s.expect_text)}”.` : "Homepage must return HTTP 200 and must not be blank.";
  const ranges = [["24h", "24 h"], ["7d", "7 days"], ["30d", "30 days"], ["all", "All"]];
  const fk = quiet ? focusKey(slide) : null; // a background refresh must not drop the keyboard focus

  /* Outages are built from scheduled checks only. A site that is DOWN now but has no open outage
     (e.g. it only failed in manual tests) must not sit next to a green "No outages recorded". */
  let failingNow = "";
  if (s.state === "down" && !d.incidents.some(i => i.ongoing)) {
    const run = []; for (const r of d.recent) { if (r.status === "ONLINE") break; run.push(r); }
    if (run.length) {
      const manualOnly = run.every(r => r.source === "manual"), full = run.length === d.recent.length;
      failingNow = `<div class="empty bad" role="status">${icon("clock")}<b>Currently failing</b><span>${full ? "At least since" : "Since"} ${dayTime(run[run.length - 1].checked_at)} · ${run.length} failed ${run.length === 1 ? "check" : "checks"}${manualOnly ? ", manual tests only: no scheduled check has failed yet" : ""}.</span></div>`;
    }
  }

  slide.innerHTML = `
    <section class="panel site-hero">
      ${logo(s, "lg")}
      <div>
        <h1><a class="title-link" href="#/data/${s.table}/only" title="Open ${esc(s.name)} in the data explorer">${esc(s.name)}</a></h1>
        <div class="meta"><span>${esc(s.org)}</span><a href="${esc(s.url)}" target="_blank" rel="noopener">${esc(s.url)}${icon("ext")}</a></div>
        <p class="u-font-size-14px-max-width-70ch lede">${checkText}</p>
      </div>
      <div class="hero-side">${siteSwitch()}${chip(effState(s), "xl")}
        <div class="sw-row test-switch">${switchHTML("siteTesting", s.state !== "paused", "Test this website")}<label for="siteTesting">Testing is <b>${s.state === "paused" ? "off" : "on"}</b></label></div>
        ${S.overview?.features?.mail_draft ? `<a class="btn" href="#/mail/${s.table}" title="Write, preview and send a status email for ${esc(s.name)}">${icon("mail")}Draft mail</a>` : ""}
        <small>${last ? `Last check ${dayTime(last.checked_at)} (${ago(last.checked_at)}) · ${last.source}` : "No checks recorded yet"}</small>
        <small class="heroMan" id="heroMan"></small>
        ${last && last.error ? `<small class="u-max-width-34ch lasterr">${esc(last.error)}</small>` : ""}</div>
    </section>

    <section class="u-margin-top-20px panel" aria-label="Latest result">
      <div class="panel-head"><div><h3>Latest check</h3><p>The two tests run on every check${last ? ` · ${dayTime(last.checked_at)} (${ago(last.checked_at)})` : ""}</p></div></div>
      ${last ? `<dl class="mt-facts">
        <div><dt>Test 1 · Homepage</dt><dd>${last.homepage_ok == null ? "—" : `${last.homepage_ok ? "Pass" : "Fail"} · HTTP ${last.http_code ?? "—"} ${esc(last.http_reason || "")} · ${fmtMs(last.response_ms)} ms`}</dd></div>
        <div><dt>Test 2 · ${s.check === "login" ? "Login check" : "Page content check"}</dt><dd>${last.check2_ok == null ? "—" : `${last.check2_ok ? "Pass" : "Fail"} · ${esc(check2Text(last))}${last.check2_ms != null ? ` · ${fmtMs(last.check2_ms)} ms` : ""}`}</dd></div>
      </dl>` : `<p class="dim">No checks recorded yet.</p>`}
    </section>

    <section class="u-margin-top-20px panel manual" id="manual" aria-label="Manual test"></section>
    <section class="u-margin-top-20px panel diag" id="diag" aria-label="Why the website is down" hidden></section>

    <section class="u-margin-top-20px plates" aria-label="Key figures">
      <div class="plate ${riskUp(k.day && k.day.uptime)}"><span>Uptime 24 h</span><b>${fmtPct(k.day && k.day.uptime)}<small>${k.day && k.day.uptime != null ? "%" : ""}</small></b><em>${checksText(k.day ? k.day.checks : 0)}</em></div>
      <div class="plate ${riskUp(k.week && k.week.uptime)}"><span>Uptime 7 days</span><b>${fmtPct(k.week && k.week.uptime)}<small>${k.week && k.week.uptime != null ? "%" : ""}</small></b><em>${checksText(k.week ? k.week.checks : 0)}</em></div>
      <div class="plate ${riskUp(k.month && k.month.uptime)}"><span>Uptime 30 days</span><b>${fmtPct(k.month && k.month.uptime)}<small>${k.month && k.month.uptime != null ? "%" : ""}</small></b><em>${checksText(k.month ? k.month.checks : 0)}</em></div>
      <div class="plate ${riskMs(k.avg_ms, d.slow_ms)}"><span>Avg response</span><b>${fmtMs(k.avg_ms)}<small>${k.avg_ms != null ? "ms" : ""}</small></b><em>In the selected range</em></div>
      <div class="plate ${riskMs(k.p95_ms, d.slow_ms)}"><span>Slowest 5 %</span><b>${fmtMs(k.p95_ms)}<small>${k.p95_ms != null ? "ms" : ""}</small></b><em>95th percentile response</em></div>
    </section>

    <section class="u-margin-top-20px panel">
      <div class="panel-head">
        <div><h3>Response time</h3><p>${k.range_checks || 0} checks in range · red bands are outages</p></div>
        <div class="seg" role="group" aria-label="Time range">${ranges.map(([v, l]) => `<button type="button" data-range="${v}" aria-pressed="${S.range === v}">${l}</button>`).join("")}</div>
      </div>
      <div class="chart" id="chart"></div>
    </section>

    <section class="u-margin-top-20px panel">
      <div class="panel-head"><div><h3>Last ${d.balls.length} checks</h3><p>Oldest on the left, newest on the right · hover a square for its details</p></div></div>
      ${d.balls.length ? ballsHTML(d.balls, d.balls.length, "lg") : `<p class="dim">No checks yet.</p>`}
      <div class="legend"><span><i class="ball"></i>Online</span><span class="att-key" tabindex="0" role="button" aria-describedby="attTip"><i class="ball slow"></i><b>Attention</b></span><span><i class="ball down"></i>Down</span></div>
    </section>

    <div class="grid2">
      <section class="panel">
        <div class="panel-head"><div><h3>Outages</h3><p>Consecutive failed checks, in the selected range</p></div></div>
        ${failingNow}
        ${d.incidents.length ? `<div class="incidents">${d.incidents.map(i => `
          <div class="inc ${i.ongoing ? "" : "closed"}">${chip(i.ongoing ? "down" : "nodata")}
            <div><b>${dayTime(i.start)} → ${i.ongoing ? "ongoing" : dayTime(i.end)}</b><small>${esc(i.reason)}${i.http_code ? ` · HTTP ${i.http_code}` : ""} · ${i.checks} failed ${i.checks === 1 ? "check" : "checks"}</small></div>
            <div class="dur">${dur(i.duration_s)}</div></div>`).join("")}</div>`
          : failingNow ? "" : `<div class="empty">${icon("check")}<b>No outages recorded</b><span>Every check in this range passed.</span></div>`}
      </section>
      <section class="panel">
        <div class="panel-head"><div><h3>Recent checks</h3><p>Latest ${d.recent.length}, ${RECENT_PER_SLIDE} per slide · full history in the <a href="#/data/${s.table}/only">data explorer</a></p></div></div>
        <div class="table-wrap" id="recentWrap"><table>
          <thead><tr><th>Time</th><th>Status</th><th>HTTP</th><th>Response</th><th>${s.check === "login" ? "Login check" : "Content check"}</th><th>Email</th></tr></thead>
          <tbody id="recentRows"></tbody>
        </table></div>
        <div class="pager" id="recentPager">
          <button class="btn" type="button" data-step="-1">${icon("left")}Newer</button>
          <span id="recentInfo" aria-live="polite"></span>
          <button class="btn" type="button" data-step="1">Older${icon("right")}</button>
        </div>
      </section>
    </div>`;

  bindSwitch("siteTesting", async on => {
    const sw = document.getElementById("siteTesting"); sw.disabled = true;
    S.manualError = "";
    try { await postJSON("/api/sites/testing", { site: s.table, on }); S.diag.delete(s.table); await loadOverview(); }
    catch (e) { /* not saved: put the switch back and say so, keeping the page */
      sw.disabled = false; sw.setAttribute("aria-checked", !on);
      S.manualError = `The switch could not be saved (${e.message}). Please try again.`; paintManual(); return;
    }
    if (sites()[S.siteIndex]?.table === s.table && document.getElementById("slide")) {
      await renderSite(sites()[S.siteIndex]);
      document.getElementById("siteTesting")?.focus();
    }
  });
  slide.querySelectorAll("[data-range]").forEach(b => b.onclick = () => { S.range = b.dataset.range; renderSite(s); });
  recentSlider(s.table, d.recent, d.slow_ms);
  paintManual(); syncRuns(s.table); paintDiag();
  if (S.autoDiag === s.table) { S.autoDiag = null; if (s.state === "down") runDiagnosis(s.table); }
  drawChart(document.getElementById("chart"), d.series, d.slow_ms);
  restoreFocus(slide, fk);
}

/* "Recent checks" as a slider: newest first, a fixed number per slide, as many slides as needed */
const RECENT_PER_SLIDE = 5;
function recentRow(r, slowMs) {
  const state = r.status === "ONLINE" ? ((r.response_ms || 0) >= slowMs ? "slow" : "online") : "down";
  return `<tr><td class="when">${dayTime(r.checked_at)}${r.source === "manual" ? '<small class="src">Manual</small>' : ""}</td><td>${chip(state)}</td><td>${r.http_code ?? "—"}</td><td class="when">${fmtMs(r.response_ms)} ms</td><td class="wrap">${r.check2_ok == null ? "—" : `${r.check2_ok ? "Pass" : "Fail"} <span class="dim">(${esc(r.check2_type || "—")}) ${esc(check2Text(r))}</span>`}</td><td class="dim">${esc(r.email_status || "—")}</td></tr>`;
}
function recentSlider(table, rows, slowMs) {
  const wrap = document.getElementById("recentWrap"), pager = document.getElementById("recentPager");
  if (S.recentFor !== table) { S.recentFor = table; S.recentSlide = 0; } // a new website starts at the newest
  const slides = Math.max(1, Math.ceil(rows.length / RECENT_PER_SLIDE));
  const paint = step => {
    S.recentSlide = Math.max(0, Math.min(slides - 1, S.recentSlide + step));
    const from = S.recentSlide * RECENT_PER_SLIDE;
    document.getElementById("recentRows").innerHTML = rows.slice(from, from + RECENT_PER_SLIDE).map(r => recentRow(r, slowMs)).join("")
      || `<tr><td colspan="6" class="dim">No checks yet.</td></tr>`;
    document.getElementById("recentInfo").textContent = `${S.recentSlide + 1} of ${slides}`;
    pager.querySelector('[data-step="-1"]').disabled = S.recentSlide === 0;
    pager.querySelector('[data-step="1"]').disabled = S.recentSlide === slides - 1;
    if (step) { wrap.classList.remove("from-left", "from-right"); void wrap.offsetWidth; wrap.classList.add(step > 0 ? "from-right" : "from-left"); }
  };
  pager.hidden = slides === 1;
  paint(0);
  wrap.style.minHeight = `${wrap.offsetHeight}px`; // a shorter last slide must not move the page
  pager.querySelectorAll("[data-step]").forEach(b => b.onclick = () => paint(+b.dataset.step));
}

/* response-time chart: SVG area + line, slow threshold, outage bands, hover readout */
function drawChart(el, series, slowMs) {
  const pts = series.filter(p => p.t);
  if (pts.length < 2) { el.innerHTML = `<div class="empty"><b>Not enough data yet</b><span>The chart appears after two or more checks in this range.</span></div>`; return; }
  const W = 1000, H = 280, L = 52, R = 14, T = 16, B = 30;
  const ts = pts.map(p => +parseT(p.t)), t0 = ts[0], t1 = ts[ts.length - 1] || t0 + 1;
  const peak = Math.max(1, ...pts.filter(p => p.s !== "down").map(p => p.ms || 0)), nearLimit = peak >= slowMs * 0.6; // draw the limit only when close
  const max = (nearLimit ? Math.max(slowMs * 1.15, peak) : peak) * 1.08;
  const x = t => L + (t - t0) / Math.max(1, t1 - t0) * (W - L - R);
  const y = v => T + (1 - v / max) * (H - T - B);
  const ok = pts.filter(p => p.ms != null && p.s !== "down");
  if (!ok.length) { el.innerHTML = `<div class="empty"><b>No successful checks in this range</b><span>Every check failed, so there is no response time to plot.</span></div>`; return; }
  const line = ok.map((p, i) => `${i ? "L" : "M"}${x(+parseT(p.t)).toFixed(1)},${y(p.ms).toFixed(1)}`).join("");
  const area = `${line}L${x(+parseT(ok[ok.length - 1].t)).toFixed(1)},${H - B}L${x(+parseT(ok[0].t)).toFixed(1)},${H - B}Z`;
  const ticks = [0, .25, .5, .75, 1].map(f => Math.round(max * f / 100) * 100);
  const xt = [0, .25, .5, .75, 1].map(f => t0 + (t1 - t0) * f);
  const span = t1 - t0, xfmt = t => { const d = new Date(t); return span > 36e5 * 36 ? d.toLocaleDateString("en-IN", { day: "2-digit", month: "short" }) : d.toLocaleTimeString("en-IN", { hour: "2-digit", minute: "2-digit", hour12: false }); };
  const bands = pts.map((p, i) => p.s === "down" ? `<rect class="downband" x="${(x(ts[i]) - 4).toFixed(1)}" y="${T}" width="8" height="${H - T - B}" rx="2"/>` : "").join("");
  const dots = pts.map((p, i) => p.s === "slow" && p.ms != null ? `<circle cx="${x(ts[i]).toFixed(1)}" cy="${y(p.ms).toFixed(1)}" r="4" fill="#ff8a1c"/>` : "").join("");
  el.innerHTML = `
    <svg viewBox="0 0 ${W} ${H}" preserveAspectRatio="none" role="img" aria-label="Response time chart, ${pts.length} checks">
      <defs><linearGradient id="goldFill" x1="0" x2="0" y1="0" y2="1"><stop class="u-stop-color-gold" offset="0" stop-opacity=".28"/><stop class="u-stop-color-gold" offset="1" stop-opacity="0"/></linearGradient></defs>
      <g class="grid">${ticks.map(v => `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>`).join("")}</g>
      ${bands}
      <path class="area" d="${area}"/><path class="line" d="${line}" vector-effect="non-scaling-stroke"/>
      ${nearLimit ? `<line class="thr" x1="${L}" x2="${W - R}" y1="${y(slowMs)}" y2="${y(slowMs)}" vector-effect="non-scaling-stroke"/>
      <text class="thr-label" x="${W - R}" y="${y(slowMs) - 6}" text-anchor="end">attention ≥ ${fmtMs(slowMs)} ms</text>` : ""}
      ${dots}
      <g class="axis">${ticks.map(v => `<text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${v >= 1000 ? (v / 1000).toFixed(1) + "s" : v}</text>`).join("")}
        ${xt.map((t, i) => `<text x="${x(t)}" y="${H - 8}" text-anchor="${i === 0 ? "start" : i === 4 ? "end" : "middle"}">${xfmt(t)}</text>`).join("")}</g>
      <line class="cross" id="cross" y1="${T}" y2="${H - B}" display="none" vector-effect="non-scaling-stroke"/>
      <circle id="cdot" r="5" fill="#f4f1e6" stroke="#062419" stroke-width="2" display="none"/>
    </svg><div class="tip" id="tip"></div>`;
  const svg = el.querySelector("svg"), tip = el.querySelector("#tip"), cross = el.querySelector("#cross"), cdot = el.querySelector("#cdot");
  svg.addEventListener("pointermove", e => {
    const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) / r.width * W;
    let best = 0; ts.forEach((t, i) => { if (Math.abs(x(t) - px) < Math.abs(x(ts[best]) - px)) best = i; });
    const p = pts[best], cx = x(ts[best]), cy = p.ms != null && p.s !== "down" ? y(p.ms) : H - B;
    cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.style.display = "inline"; cdot.setAttribute("cx", cx); cdot.setAttribute("cy", cy); cdot.style.display = "inline";
    tip.innerHTML = `<b>${p.s === "down" ? "Down" : fmtMs(p.ms) + " ms"}</b>${dayTime(p.t)} · ${STATE_LABEL[p.s]}`;
    tip.style.left = `${cx / W * r.width}px`; tip.style.top = `${cy / H * r.height}px`; tip.style.opacity = 1;
  });
  svg.addEventListener("pointerleave", () => { tip.style.opacity = 0; cross.style.display = "none"; cdot.style.display = "none"; });
}

/* ---------- activity: who did what on this dashboard ---------- */
const ACT_GROUPS = [["", "Everything"], ["tests", "Tests"], ["websites", "Websites"], ["settings", "Schedules"], ["emails", "Emails"], ["users", "Users"], ["signin", "Sign-in"], ["downloads", "Downloads"]];
const ACT_TAG = { tests: "info", websites: "ok", settings: "warn", emails: "dim", users: "warn", signin: "dim", downloads: "dim" };
const ACT = { group: "", q: "", from: "", to: "", page: 1 };
function actResult(r) {
  if (!r) return "";
  if (r.running) return `<span class="tag info">Running</span>`;
  if (r.total === 1) return r.passed ? `<span class="tag ok">Passed</span>` : r.failed ? `<span class="tag bad">Failed</span>` : `<span class="tag warn">Could not finish</span>`;
  return `<span class="tag ${r.passed === r.total ? "ok" : "bad"}">${r.passed} of ${r.total} passed</span>`;
}
function actDay(t) {
  const d = parseT(t), key = x => x.toDateString(), now = new Date(), y = new Date(now); y.setDate(y.getDate() - 1);
  const text = d.toLocaleDateString("en-IN", { weekday: "long", day: "numeric", month: "long", year: "numeric" });
  return key(d) === key(now) ? `Today, ${text}` : key(d) === key(y) ? `Yesterday, ${text}` : text;
}
async function showActivity() {
  const token = S.pageToken;
  ACT.page = 1;
  main.innerHTML = `
    <header class="page-head"><div><h1>Activity</h1><p class="lede">Everything done on this dashboard: tests run, websites added or removed, settings changed and sign-ins.</p></div></header>
    <section class="panel activity">
      <div class="panel-head"><div><h3>History</h3><p id="actCount">Loading…</p></div><a class="btn gold" id="actCsv" href="/api/activity.csv">${icon("down")}Download CSV</a></div>
      <form class="toolbar" id="actForm">
        <label class="field">Show<select name="group">${ACT_GROUPS.map(([v, l]) => `<option value="${v}" ${ACT.group === v ? "selected" : ""}>${l}</option>`).join("")}</select></label>
        <label class="field">From<input type="date" name="from" value="${esc(ACT.from)}"></label>
        <label class="field">To<input type="date" name="to" value="${esc(ACT.to)}"></label>
        <label class="u-flex-1-min-width-180px field">Search<input type="search" name="q" maxlength="100" value="${esc(ACT.q)}" placeholder="Website, address, email or IP"></label>
        <button class="btn" type="button" id="clear">Clear filters</button>
      </form>
      <div id="actRows"><div class="u-height-420px skel"></div></div>
    </section>`;
  const form = document.getElementById("actForm"), box = document.getElementById("actRows");
  let asked = 0, deb, soon;
  async function load() {
    clearTimeout(soon);
    const mine = ++asked, qs = new URLSearchParams({ group: ACT.group, q: ACT.q, from: ACT.from, to: ACT.to });
    document.getElementById("actCsv").href = `/api/activity.csv?${qs}`;
    let d;
    try { d = await api(`/api/activity?${qs}&page=${ACT.page}&size=50`); setLive(true, "Activity loaded"); }
    catch (e) { if (token === S.pageToken && mine === asked) { setLive(false, "Retrying in 60 s"); box.innerHTML = errorBox(e); } return; }
    if (token !== S.pageToken || mine !== asked) return;
    ACT.page = d.page;
    document.getElementById("actCount").textContent = `${d.total.toLocaleString("en-IN")} ${d.total === 1 ? "action" : "actions"}${ACT.group || ACT.q || ACT.from || ACT.to ? " match" + (d.total === 1 ? "es" : "") : ""}, newest first${tzNote()}`;
    const fk = focusKey(box);
    let day = "";
    box.innerHTML = d.rows.length ? `<div class="table-wrap"><table>
      <thead><tr><th>Time</th><th>Action</th><th>Website</th><th>Details</th><th>Result</th><th>By</th></tr></thead>
      <tbody>${d.rows.map(r => {
        const dd = actDay(r.at), head = dd !== day ? `<tr class="act-day"><th colspan="6" scope="colgroup">${esc(dd)}</th></tr>` : ""; day = dd;
        return `${head}<tr><td class="when">${hhmm(r.at)}</td><td class="when"><span class="tag ${/_failed$/.test(r.action) ? "bad" : /^(site_remove|testing_off)$/.test(r.action) ? "warn" : ACT_TAG[r.group] || "dim"}">${esc(r.label)}</span></td>
          <td>${r.site ? `<b>${esc(r.site)}</b>` : "—"}</td><td class="act-detail">${esc(r.detail || "—")}</td><td class="when">${actResult(r.result) || "—"}</td>
          <td class="when">${esc(r.user || "Unknown")}${r.ip ? `<small class="src">from ${esc(r.ip)}</small>` : ""}</td></tr>`;
      }).join("")}</tbody></table></div>
      <div class="pager"><span>Page ${d.page} of ${d.pages}</span><div>
        <button class="btn" type="button" data-page="${d.page - 1}" ${d.page <= 1 ? "disabled" : ""}>${icon("left")}Newer</button>
        <button class="btn" type="button" data-page="${d.page + 1}" ${d.page >= d.pages ? "disabled" : ""}>Older${icon("right")}</button></div></div>`
      : ACT.group || ACT.q || ACT.from || ACT.to ? `<div class="empty"><b>Nothing matches</b><span>Try clearing the filters.</span></div>`
      : `<div class="empty"><b>Nothing recorded yet</b><span>Run a test or change a setting and it appears here.</span></div>`;
    restoreFocus(box, fk);
    if (d.rows.some(r => r.result && r.result.running)) soon = setTimeout(() => { if (token === S.pageToken && !document.hidden) load(); }, 3000);
  }
  S.actLoad = load;
  const apply = () => { clearTimeout(deb); Object.assign(ACT, { group: form.group.value, from: form.from.value, to: form.to.value, q: form.q.value, page: 1 }); load(); };
  form.addEventListener("change", e => { if (e.target.name !== "q") apply(); });
  form.addEventListener("submit", e => { e.preventDefault(); apply(); });
  form.q.addEventListener("input", () => { clearTimeout(deb); deb = setTimeout(() => { if (token === S.pageToken) apply(); }, 400); });
  document.getElementById("clear").onclick = () => { for (const n of ["group", "from", "to", "q"]) form.elements[n].value = ""; apply(); };
  box.addEventListener("click", e => { const b = e.target.closest("[data-page]"); if (b) { ACT.page = +b.dataset.page; load(); } });
  S.timer = setInterval(() => { if (!skipWhenHidden()) load(); }, REFRESH_MS);
  await load();
}

/* ---------- users (admin only) ---------- */
async function showUsers() {
  const token = S.pageToken;
  main.innerHTML = `<header class="page-head"><div><h1>Users</h1><p class="lede">Give each person their own login, so the Activity page shows who did what.</p></div></header>
    <div id="uBody"><div class="u-height-300px skel"></div></div>`;
  let d;
  try {
    if (!S.overview) await loadOverview();
    if (token !== S.pageToken) return;
    if (!S.overview.me.admin) {
      document.getElementById("uBody").innerHTML = `<div class="empty"><b>Only the admin can open this page</b><span>Ask the admin if you need another login or a new password.</span></div>`;
      return;
    }
    d = await api("/api/users");
  }
  catch (e) { if (token === S.pageToken) document.getElementById("uBody").innerHTML = errorBox(e); return; }
  if (token !== S.pageToken) return;
  setLive(true, "Users");
  document.getElementById("uBody").innerHTML = `
    <section class="panel" aria-label="Add a user">
      <div class="panel-head"><div><h3>Add a user</h3><p>Users can run tests, add websites and see every page. They can see Random test, Scheduled test and Email recipients, but only you can change them.</p></div></div>
      <form class="add-form" id="uForm" novalidate>
        <div class="field"><label for="uName">Username</label><input id="uName" maxlength="60" autocomplete="off" autocapitalize="none" spellcheck="false" placeholder="e.g. rahul"></div>
        <div class="field"><label for="uPass">Password</label><input id="uPass" type="password" maxlength="200" autocomplete="new-password" placeholder="At least 10 characters"></div>
        <button type="submit" class="btn gold">${icon("plus")}Add user</button>
      </form>
      <div class="mail-msg" id="uMsg" role="status" aria-live="polite"></div>
    </section>
    <section class="u-margin-top-20px panel" aria-label="Users"><div class="panel-head"><div><h3>Everyone with a login</h3><p>Removing a user or setting a new password signs them out at once.</p></div></div><div id="uList"></div></section>`;
  const $ = id => document.getElementById(id), msg = msgBox("uMsg"), list = $("uList"), form = $("uForm");
  let editing = null;
  const paint = () => {
    list.innerHTML = `<div class="table-wrap"><table class="users"><thead><tr><th>Username</th><th>Role</th><th>Added</th><th><span class="sr-only">Actions</span></th></tr></thead><tbody>
      <tr><td><b>${esc(d.admin)}</b></td><td><span class="tag info">Admin</span></td><td>—</td><td class="dim">Set in the server's .env file</td></tr>
      ${d.users.map(u => `<tr><td><b>${esc(u.username)}</b></td><td><span class="tag dim">User</span></td><td>${esc(dayTime(u.created_at))}</td>
        <td><div class="user-acts">${editing === u.id
          ? `<form data-pass="${u.id}"><input type="password" maxlength="200" autocomplete="new-password" placeholder="New password (10+)" aria-label="New password for ${esc(u.username)}"><button class="btn gold" type="submit">Save</button><button class="btn" type="button" data-cancel>Cancel</button></form>`
          : `<button class="btn" type="button" data-edit="${u.id}" aria-label="Set a new password for ${esc(u.username)}">New password</button><button class="btn" type="button" data-gone="${u.id}" aria-label="Remove ${esc(u.username)}">Remove</button>`}</div></td></tr>`).join("")}
      </tbody></table></div>${d.users.length ? "" : `<p class="u-margin-top-12px dim">No other users yet.</p>`}`;
  };
  const send = async (url, body, text) => {
    try { const r = await postJSON(url, body); d.users = r.users; editing = null; if (list.isConnected) { paint(); msg(text(r.username)); } return true; }
    catch (e) { msg(e.message, true); return false; }
  };
  form.addEventListener("submit", async e => {
    e.preventDefault();
    const go = form.querySelector("[type=submit]"); go.disabled = true;
    if (await send("/api/users", { username: $("uName").value, password: $("uPass").value }, n => `Added ${n}. Give them the username and password yourself; no email is sent.`)) form.reset();
    go.disabled = false;
  });
  list.addEventListener("submit", e => { e.preventDefault(); const f = e.target; send(`/api/users/${f.dataset.pass}/password`, { password: f.querySelector("input").value }, n => `New password saved for ${n}.`); });
  list.addEventListener("click", e => {
    const b = e.target.closest("button"); if (!b) return;
    if (b.dataset.edit) { editing = +b.dataset.edit; paint(); list.querySelector("form input").focus(); }
    else if ("cancel" in b.dataset) { editing = null; paint(); }
    else if (b.dataset.gone) {
      if (!b.dataset.armed) { b.dataset.armed = "1"; b.textContent = "Click again to remove"; setTimeout(() => { delete b.dataset.armed; b.textContent = "Remove"; }, 5000); return; }
      send(`/api/users/${b.dataset.gone}/remove`, {}, n => `Removed ${n}.`);
    }
  });
  S.usersLoad = async () => { try { d = await api("/api/users"); if (token === S.pageToken && !editing) paint(); } catch (e) { msg(e.message, true); } };
  paint();
}

/* ---------- add a website ---------- */
const addField = (name, label, hint, extra = "") => `<label class="field">${label}<input name="${name}" autocomplete="off" spellcheck="false" placeholder="${esc(hint)}" ${extra}></label>`;

async function showAdd() {
  main.innerHTML = `
    <header class="page-head"><div><h1>Add website</h1><p class="lede">Paste an address. It gets the same two tests as the others and then appears under Site pages.</p></div></header>
    <section class="panel newsite-panel">
      <form id="addForm" class="newsite-form" novalidate>
        ${addField("url", "Website address", "https://www.example.com", 'inputmode="url" maxlength="500" required')}
        <div class="add-two">
          ${addField("name", "Name (optional)", "Taken from the page title", 'maxlength="60"')}
          ${addField("org", "Group (optional)", "Added websites", 'maxlength="60"')}
        </div>
        <details>
          <summary>Login check or page text (optional)</summary>
          <p class="dim">Test 1 is always the homepage. Test 2 checks the page content, unless you give a login API: then a made-up email and password are sent to it and the reply must contain your text.</p>
          ${addField("login_url", "Login API address", "https://www.example.com/api/login/", 'inputmode="url" maxlength="500"')}
          ${addField("login_expect", "Text the login API replies with", "e.g. not registered", 'maxlength="120"')}
          ${addField("expect_text", "Text the page must contain (without a login)", "Taken from the page title", 'maxlength="120"')}
        </details>
        <div class="btn-row"><button class="btn gold" type="submit" id="addGo">Test and add website</button></div>
      </form>
      <div id="addResult" aria-live="polite"></div>
    </section>
    <section class="u-margin-top-20px panel"><div class="panel-head"><div><h3>Websites you added</h3><p>Removing one keeps its saved results in the database</p></div></div><div id="addedList"></div></section>`;
  const form = document.getElementById("addForm"), out = document.getElementById("addResult"), go = document.getElementById("addGo");

  const submit = async force => {
    const body = Object.fromEntries(new FormData(form));
    body.force = force;
    go.disabled = true;
    out.innerHTML = `<p class="add-wait">${spin()}Running the two tests… this can take up to a minute.</p>`;
    try {
      const d = await postJSON("/api/sites/add", body);
      if (!out.isConnected) return;
      const r = d.record;
      const test = (n, label, ok, text) => `<div><dt>Test ${n} · ${label}</dt><dd><b class="${ok ? "ok" : "bad"}">${ok ? "Pass" : "Fail"}</b> · ${esc(text)}</dd></div>`;
      const facts = `<dl class="mt-facts">
        ${test(1, "Homepage", r.homepage_ok, r.http_code ? `HTTP ${r.http_code} ${r.http_reason || ""} · ${fmtMs(r.response_ms)} ms` : r.error || r.http_reason)}
        ${test(2, d.second.type === "login" ? "Login check" : "Page content check", r.check2_ok, d.second.message)}
      </dl>`;
      if (d.added) {
        out.innerHTML = `${facts}<p class="add-done"><b>${esc(d.name)}</b> was added. It is ${r.status === "ONLINE" ? "online" : "down"} right now.</p><div class="btn-row"><a class="btn gold" href="#/site/${d.table}">Open its page</a></div>`;
        form.reset();
        await loadOverview(); paintAdded();
      } else {
        out.innerHTML = `${facts}<p class="add-done bad">The website did not reply, so it was not added. Check the address. If the site is just down, you can add it anyway.</p><div class="btn-row"><button type="button" class="btn" id="addAnyway">Add it anyway</button></div>`;
        document.getElementById("addAnyway").onclick = () => submit(true);
      }
    } catch (e) {
      out.innerHTML = `<p class="add-done bad" role="alert">${esc(e.message)}</p>`;
    } finally { go.disabled = false; }
  };
  form.addEventListener("submit", e => { e.preventDefault(); submit(false); });

  try { await loadOverview(); } catch (e) { setLive(false, "Press Refresh to retry"); }
  paintAdded();
}

function paintAdded() {
  const box = document.getElementById("addedList");
  if (!box) return;
  const list = sites().filter(s => s.custom);
  box.innerHTML = list.length ? list.map(s => `
    <div class="added-row">${logo(s)}<span><a href="#/site/${s.table}">${esc(s.name)}</a><small>${esc(s.url)}</small></span>${chip(s.state)}<button type="button" class="btn" data-remove="${s.table}" aria-label="Remove ${esc(s.name)}">Remove</button></div>`).join("")
    : `<p class="dim">None yet.</p>`;
  box.querySelectorAll("[data-remove]").forEach(b => b.onclick = async () => {
    if (!b.dataset.armed) {          /* a second click within 5 s confirms */
      b.dataset.armed = "1"; b.textContent = "Click again to remove";
      setTimeout(() => { delete b.dataset.armed; b.textContent = "Remove"; }, 5000);
      return;
    }
    b.disabled = true;
    try { await postJSON("/api/sites/remove", { site: b.dataset.remove }); await loadOverview(); paintAdded(); }
    catch (e) { b.disabled = false; b.textContent = `Could not remove: ${e.message}`; }
  });
}

/* ---------- 3. data explorer ---------- */
async function showData(table) {
  const token = S.pageToken;
  try { if (!S.overview) await loadOverview(); } catch (e) { if (token !== S.pageToken) return; setLive(false, "Press Refresh to retry"); main.innerHTML = errorBox(e); return; }
  if (token !== S.pageToken) return;
  const list = sites();
  if (S.data.table && !list.some(s => s.table === S.data.table)) S.data.table = null;
  if (!table || !list.some(s => s.table === table)) { history.replaceState(null, "", `#/data/${S.data.table || list[0].table}`); table = S.data.table || list[0].table; }
  if (S.data.table !== table) Object.assign(S.data, { table, page: 1 });

  /* #/data/<table>/only: opened from a website's own page, so no other website is shown */
  const only = location.hash.split("/")[3] === "only";
  const view = only ? table : "all", cur = list.find(s => s.table === table);
  if (document.querySelector(".explorer")?.dataset.view !== view) {
    main.innerHTML = `
      <header class="page-head"><div><h1>${only ? esc(cur.name) : "Data explorer"}</h1><p class="lede">${only ? `Every check saved for this website. <a href="#/site/${table}">Back to its page</a>` : "Every check saved in monitor.db. Pick a website to read its rows."}</p></div></header>
      <div class="explorer${only ? " only" : ""}" data-view="${view}">
        ${only ? "" : '<nav class="panel site-list" aria-label="Websites" id="siteList"></nav>'}
        <section class="panel" id="rows"></section>
      </div>`;
  }
  if (!only) document.getElementById("siteList").innerHTML = list.map(s => `
    <a class="site-btn" href="#/data/${s.table}" aria-current="${s.table === table}">
      ${logo(s)}<span><b>${esc(s.name)}</b><small>${s.total.toLocaleString("en-IN")} ${s.total === 1 ? "row" : "rows"}</small></span><i class="sdot ${s.state}" title="${STATE_LABEL[s.state]}"></i></a>`).join("");
  loadRows();
}

async function loadRows() {
  const box = document.getElementById("rows"), f = S.data, s = sites().find(x => x.table === f.table);
  const qs = new URLSearchParams({ status: f.status, source: f.source, from: f.from, to: f.to, q: f.q, page: f.page, size: f.size, sort: f.sort, dir: f.dir });
  if (!box.querySelector("#filters")) box.innerHTML = `<div class="u-height-420px skel"></div>`;
  const ask = S.rowsAsk = (S.rowsAsk || 0) + 1, stale = () => ask !== S.rowsAsk || !box.isConnected;  /* only the newest reply paints */
  let d;
  try { d = await api(`/api/rows/${f.table}?${qs}`); } catch (e) { if (!stale()) box.innerHTML = errorBox(e); return; }
  if (stale()) return;
  /* the panel is rebuilt below: remember the control in use, and what was typed while the reply was on its way */
  const was = box.contains(document.activeElement) ? document.activeElement : null, name = was && was.name, fk = name ? null : focusKey(box);
  const typing = name === "q" ? { value: was.value, at: was.selectionStart } : null;
  const cols = [["id", "#"], ["checked_at", "Checked at"], ["status", "Status"], ["http_code", "HTTP"], ["response_ms", "Response"], ["check2_ok", "Second check"], [null, "Check detail"], [null, "Error"], ["email_status", "Email"]];
  const th = ([k, l]) => k ? `<th><button type="button" data-sort="${k}" ${f.sort === k ? "data-active" : ""} aria-label="Sort by ${l}">${l}${icon("sort")}</button></th>` : `<th>${l}</th>`;
  const csv = `/api/rows/${f.table}.csv?${new URLSearchParams({ status: f.status, source: f.source, from: f.from, to: f.to, q: f.q, sort: f.sort, dir: f.dir })}`;
  box.innerHTML = `
    <div class="panel-head">
      <div class="u-display-flex-gap-14px-align-items-center">${logo(s)}<div><h3>${esc(s.name)}</h3><p>${d.total.toLocaleString("en-IN")} matching ${d.total === 1 ? "row" : "rows"} · table <code>${esc(f.table)}</code>${tzNote()}</p></div></div>
      <a class="btn gold" href="${csv}">${icon("down")}Download CSV</a>
    </div>
    <form class="toolbar" id="filters">
      <label class="field">Status<select name="status"><option value="">All</option><option value="ONLINE" ${f.status === "ONLINE" ? "selected" : ""}>Online</option><option value="OFFLINE" ${f.status === "OFFLINE" ? "selected" : ""}>Down</option></select></label>
      <label class="field">Source<select name="source"><option value="">All</option><option value="scheduled" ${f.source === "scheduled" ? "selected" : ""}>Scheduled</option><option value="manual" ${f.source === "manual" ? "selected" : ""}>Manual tests</option></select></label>
      <label class="field">From<input type="date" name="from" value="${esc(f.from)}"></label>
      <label class="field">To<input type="date" name="to" value="${esc(f.to)}"></label>
      <label class="u-flex-1-min-width-180px field">Search errors<input type="search" name="q" value="${esc(f.q)}" placeholder="e.g. Timeout, 502, SSL"></label>
      <label class="field">Rows<select name="size">${[25, 50, 100].map(n => `<option ${f.size == n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <button class="btn" type="button" id="clear">Clear filters</button>
    </form>
    ${d.rows.length ? `<div class="table-wrap"><table>
      <thead><tr>${cols.map(th).join("")}</tr></thead>
      <tbody>${d.rows.map(r => `<tr>
        <td class="dim">${r.source === "manual" ? "M" : ""}${r.id}</td><td class="u-white-space-nowrap">${esc(r.checked_at)}${r.source === "manual" ? '<small class="src">Manual test</small>' : ""}</td><td>${chip(r.state)}</td>
        <td>${r.http_code ?? "—"} <span class="dim">${esc(r.http_reason || "")}</span></td><td class="u-white-space-nowrap">${fmtMs(r.response_ms)} ms</td>
        <td>${r.check2_ok ? "Pass" : "Fail"} <span class="dim">(${esc(r.check2_type || "—")})</span></td>
        <td class="wrap">${esc(r.check2_detail || "—")}</td><td class="wrap ${r.error ? "err" : ""}">${esc(r.error || "—")}</td>
        <td class="dim">${esc(r.email_status || "—")}</td></tr>`).join("")}</tbody></table></div>
      <div class="pager"><span>Page ${d.page} of ${d.pages}</span><div>
        <button class="btn" type="button" data-page="${d.page - 1}" ${d.page <= 1 ? "disabled" : ""}>${icon("left")}Newer</button>
        <button class="btn" type="button" data-page="${d.page + 1}" ${d.page >= d.pages ? "disabled" : ""}>Older${icon("right")}</button></div></div>`
      : (d.total === 0 && !f.status && !f.source && !f.from && !f.to && !f.q
        ? `<div class="empty"><b>No checks saved yet</b><span>Scheduled (cron) checks and manual tests both appear here once they have run.</span></div>`
        : `<div class="empty"><b>No rows match</b><span>Try clearing the filters.</span></div>`)}`;

  const form = box.querySelector("#filters");
  form.addEventListener("change", e => { if (e.target.name !== "q") apply(); });
  form.addEventListener("submit", e => { e.preventDefault(); apply(); });
  const soon = () => { clearTimeout(S.rowsDeb); S.rowsDeb = setTimeout(() => { if (form.isConnected) apply(); }, 400); };
  form.q.addEventListener("input", soon);
  if (typing) {
    form.q.value = typing.value; form.q.focus({ preventScroll: true }); form.q.setSelectionRange(typing.at, typing.at);
    if (typing.value !== f.q) soon();
  } else if (name) form.elements[name]?.focus({ preventScroll: true });
  else restoreFocus(box, fk);
  function apply() { Object.assign(f, { status: form.status.value, source: form.source.value, from: form.from.value, to: form.to.value, q: form.q.value, size: +form.size.value, page: 1 }); loadRows(); }
  box.querySelector("#clear").onclick = () => { Object.assign(f, { status: "", source: "", from: "", to: "", q: "", page: 1 }); loadRows(); };
  box.querySelectorAll("[data-sort]").forEach(b => b.onclick = () => { const k = b.dataset.sort; f.dir = f.sort === k && f.dir === "desc" ? "asc" : "desc"; f.sort = k; f.page = 1; loadRows(); });
  box.querySelectorAll("[data-page]").forEach(b => b.onclick = () => { f.page = +b.dataset.page; loadRows(); });
}

route();

/* ---------- light / dark switch (remembered in this browser) ---------- */
(function () {
  const btn = document.getElementById("themeToggle"), root = document.documentElement;
  const sync = () => { const l = root.dataset.theme === "light"; btn.setAttribute("aria-checked", !l); btn.setAttribute("aria-label", `Switch to ${l ? "dark" : "light"} theme`); };
  btn.onclick = () => { root.dataset.theme = root.dataset.theme === "light" ? "dark" : "light"; localStorage.setItem("theme", root.dataset.theme); sync(); };
  sync();
})();

/* ---------- collapsible side menu (remembered in this browser) ---------- */
(function () {
  const btn = document.getElementById("railToggle"), root = document.documentElement;
  const sync = () => { const c = root.classList.contains("rail-closed"); btn.setAttribute("aria-expanded", !c); btn.setAttribute("aria-label", c ? "Open side menu" : "Close side menu"); };
  btn.onclick = () => { root.classList.toggle("rail-closed"); localStorage.setItem("rail", root.classList.contains("rail-closed") ? "closed" : "open"); sync(); window.dispatchEvent(new Event("resize")); };
  sync();
})();


/* ---------- manual tests + live updates ----------
   A manual test runs the same monitor script as cron, on the server. The server saves every
   state change to the database first and then pushes it here (Server-Sent Events), so the
   cards below update by themselves. They count in uptime and averages, and never send an email. */
S.runs = new Map();
S.batch = null;
const isActive = r => !!r && (r.status === "queued" || r.status === "running");
const runsFor = t => [...S.runs.values()].filter(r => r.site === t).sort((x, y) => y.id - x.id);
const activeRun = t => runsFor(t).find(isActive);
const spin = (cls = "") => `<i class="spin ${cls}" aria-hidden="true"></i>`;
const RUN_LABEL = { queued: "Queued", running: "Testing", passed: "Passed", failed: "Failed", error: "Error", interrupted: "Interrupted" };
const RUN_CLASS = { passed: "online", failed: "down", error: "slow", interrupted: "nodata" };
const runChip = (r, cls = "") => isActive(r)
  ? `<span class="chip testing ${cls}">${spin()}${RUN_LABEL[r.status]}</span>`
  : `<span class="chip ${RUN_CLASS[r.status] || "nodata"} ${cls}">${RUN_LABEL[r.status] || r.status}</span>`;
const testingChip = r => runChip(r);
const secs = r => { const t = r.started_at || r.requested_at; return t ? Math.max(0, Math.round((Date.now() - parseT(t)) / 1000)) : 0; };
const took = r => r.started_at && r.finished_at ? Math.max(0, Math.round((parseT(r.finished_at) - parseT(r.started_at)) / 1000)) : null;

async function postRun(body) {
  return postJSON("/api/manual/run", body);
}
async function syncRuns(table) {
  try {
    const d = await api(`/api/manual/runs?limit=${table ? 10 : 60}${table ? `&site=${table}` : ""}`);
    [...d.runs, ...d.active].forEach(r => S.runs.set(r.id, r));
    paintManual(); paintOverviewManual();
  } catch (e) { /* the live stream or the next refresh will retry */ }
}

/* "Find out why": a live, read-only look at ONE down website (DNS, connection, TLS, homepage) */
S.diag = new Map();
const diagButtonHTML = table => {
  const d = S.diag.get(table), busy = d && d.state === "loading";
  return `<button type="button" class="btn" id="runDiag" ${busy ? "disabled" : ""}>${busy ? "Checking…" : d && d.data ? "Check again" : "Find out why"}</button>`;
};
async function runDiagnosis(table) {
  const cur = S.diag.get(table);
  if (cur && cur.state === "loading") return;
  S.diag.set(table, { state: "loading" });
  paintDiag(); paintManual();
  try {
    const r = await fetch("/api/diagnose", { method: "POST", headers: { "Content-Type": "application/json", "X-Zembo": "1" }, body: JSON.stringify({ site: table }) });
    const d = await r.json().catch(() => ({}));
    if (r.status === 401 || r.status === 302) { location.href = "/login"; return; }
    if (!r.ok) throw new Error(d.error || `Server answered ${r.status}`);
    S.diag.set(table, { state: "done", data: d });
  } catch (e) { S.diag.set(table, { state: "error", error: e.message || "The check could not run" }); }
  paintDiag(); paintManual();
}
const STEP_MARK = { ok: "✓", warn: "!", fail: "✕", skipped: "–", info: "i" };
const STEP_WORD = { ok: "Passed", warn: "Warning", fail: "Failed", skipped: "Not tested", info: "For comparison" };
function diagHTML(s, st) {
  if (!st) return "";
  const head = `<div class="panel-head"><div><h3>Why is it down?</h3><p>A live, read-only check from this server: name lookup, connection, secure connection and the homepage. Nothing is saved, no login is attempted, no email is sent.</p></div>${diagButtonHTML(s.table)}</div>`;
  if (st.state === "loading") return `${head}<div class="mt-live" role="status"><div class="mt-title">${spin("lg")}<div><b>Checking ${esc(s.name)}…</b><span>This takes a few seconds.</span></div></div></div>`;
  if (st.state === "error") return `${head}<p class="mt-err" role="alert">${esc(st.error)}</p>`;
  const d = st.data, v = d.verdict, h = d.http || {};
  const steps = d.steps.map(x => `<li class="dg-${x.status}"><span class="dg-mark" aria-hidden="true">${STEP_MARK[x.status] || "·"}</span><div><b>${esc(x.label)}<span class="sr-only"> — ${STEP_WORD[x.status] || ""}</span></b><span>${esc(x.detail)}${x.ms != null ? ` <em>· ${fmtMs(x.ms)} ms</em>` : ""}</span></div></li>`).join("");
  const list = (title, arr) => arr && arr.length ? `<div><h4>${title}</h4><ul>${arr.map(t => `<li>${esc(t)}</li>`).join("")}</ul></div>` : "";
  const m2 = s.last && s.last.status !== "ONLINE" && /http=(\d{3})/.exec(s.last.check2_detail || "");
  const hint = v.level === "ok" && m2 && +m2[1] >= 400
    ? `<p class="dg-hint"><b>So the problem is the second check.</b> The homepage is reachable, but the ${s.check === "login" ? "login service" : "page content check"} answered HTTP ${m2[1]}. ${m2[1] === "403" ? "A 403 only from this server usually means the website's firewall blocks this server's IP address for that service: ask the website's owner to allow it." : "Ask the website's team about that service."}</p>` : "";
  const rec = s.last && s.last.status !== "ONLINE"
    ? `<p class="dg-rec"><b>What the monitor recorded</b> (${dayTime(s.last.checked_at)}${s.last.source === "manual" ? ", manual test" : ""}): ${esc(check2Text(s.last))}${s.last.error ? ` · ${esc(s.last.error)}` : ""}</p>` : "";
  const hdrs = Object.entries(h.headers || {}).map(([k, val]) => `<div><dt>${esc(k)}</dt><dd>${esc(val)}</dd></div>`).join("");
  const more = h.title || h.excerpt || hdrs
    ? `<details class="dg-more"><summary>What the website sent back</summary>${h.title ? `<p><b>Page title:</b> ${esc(h.title)}</p>` : ""}${h.excerpt ? `<p class="dg-excerpt">${esc(h.excerpt)}</p>` : ""}${hdrs ? `<dl class="dg-hdrs">${hdrs}</dl>` : ""}${h.final_url && h.final_url !== d.url ? `<p><b>Ended up at:</b> ${esc(h.final_url)}</p>` : ""}</details>` : "";
  return `${head}<div class="dg-verdict ${esc(v.level)}" role="status"><b>${esc(v.title)}</b><span>${esc(v.summary)}</span></div>
    <ol class="dg-steps">${steps}</ol>
    ${rec}${hint}
    <div class="dg-cols">${list("Likely causes", v.causes)}${list("What to do", v.actions)}</div>
    ${more}
    <p class="dg-foot">Checked ${dayTime(d.checked_at)} from this server · took ${fmtMs(d.elapsed_ms)} ms${d.cached ? ` · result from ${d.age_s} s ago` : ""}</p>`;
}
function paintDiag() {
  const el = document.getElementById("diag");
  if (!el || !sites().length) return;
  const s = sites()[S.siteIndex];
  const st = s && S.diag.get(s.table);
  el.hidden = !st;
  el.innerHTML = s ? diagHTML(s, st) : "";
  const b = document.getElementById("runDiag");
  if (b && el.contains(b)) b.onclick = () => runDiagnosis(s.table);
}

/* site page: the "Manual test" panel */
function manualPanelHTML(s) {
  const runs = runsFor(s.table), cur = runs[0], busy = isActive(cur);
  const second = s.check === "login" ? "Login check" : "Page content check";
  const off = s.state === "paused";
  let body;
  if (!cur) body = `<p class="dim">No manual test has been run for this website yet.</p>`;
  else if (busy) {
    const at = cur.status === "queued" ? -1 : cur.step === "test2" ? 1 : 0;
    const steps = ["Homepage check", second, "Result saved"].map((t, i) => `<li class="${i < at ? "done" : i === at ? "now" : ""}">${i < at ? icon("check") : i === at ? spin() : "<i class='dot'></i>"}${t}</li>`).join("");
    body = `<div class="mt-live" role="status"><div class="mt-title">${spin("lg")}<div><b>Test in progress</b><span>${cur.status === "queued" ? "Waiting for a free slot…" : "Running the same two checks as the scheduled monitor."}</span></div><div class="elapsed" data-run="${cur.id}">${secs(cur)}s</div></div><ol class="mt-steps">${steps}</ol></div>`;
  } else {
    const ok = cur.status === "passed";
    const t1 = cur.homepage_ok == null ? "—" : `${cur.homepage_ok ? "Pass" : "Fail"} · ${cur.http_code ?? ""} ${esc(cur.http_reason || "")} · ${fmtMs(cur.response_ms)} ms`;
    const t2 = cur.check2_ok == null ? "—" : `${cur.check2_ok ? "Pass" : "Fail"} · ${esc(cur.check2_detail || "")}`;
    body = `<div class="mt-result ${cur.status}" role="status">
      <div class="mt-verdict">${runChip(cur, "xl")}<div><b>${ok ? "The website is working" : cur.status === "failed" ? "The website failed the test" : cur.status === "interrupted" ? "The test was interrupted" : "The test could not finish"}</b><span>Manual test · ${dayTime(cur.finished_at || cur.requested_at)}${took(cur) != null ? ` · took ${took(cur)} s` : ""}${cur.triggered_by ? ` · by ${esc(cur.triggered_by)}` : ""}</span></div></div>
      ${cur.homepage_ok == null && cur.check2_ok == null ? "" : `<dl class="mt-facts"><div><dt>Test 1 · Homepage</dt><dd>${t1}</dd></div><div><dt>Test 2 · ${second}</dt><dd>${t2}</dd></div></dl>`}
      ${cur.error ? `<p class="mt-err">${esc(cur.error)}</p>` : ""}</div>`;
  }
  const hist = runs.slice(1, 6).map(r => `<tr><td>${dayTime(r.requested_at)}</td><td>${runChip(r)}</td><td>${r.http_code ?? "—"}</td><td>${r.response_ms != null ? fmtMs(r.response_ms) + " ms" : "—"}</td><td class="dim">${esc(r.triggered_by || "")}</td></tr>`).join("");
  return `<div class="panel-head"><div><h3>Manual test</h3><p>Runs the same two checks as the scheduled monitor, right now. The result updates the current status and counts in the uptime and response figures. No email is sent.</p></div>
    <div class="btn-row"><button type="button" class="btn gold" id="runTest" ${busy || off ? "disabled" : ""}>${busy ? "Test in progress…" : "Run test now"}</button>${s.state === "down" ? diagButtonHTML(s.table) : ""}</div></div>
    ${off ? `<p class="paused-note">Testing is switched off for this website, so manual, scheduled, random and cron checks all skip it and no email is sent. Switch it on at the top of the page to test it again.</p>` : ""}
    ${S.manualError ? `<p class="mt-err" role="alert">${esc(S.manualError)}</p>` : ""}${body}
    ${hist ? `<div class="table-wrap mt-hist"><table><thead><tr><th>Earlier manual tests</th><th>Result</th><th>HTTP</th><th>Response</th><th>By</th></tr></thead><tbody>${hist}</tbody></table></div>` : ""}`;
}
function paintManual() {
  const el = document.getElementById("manual");
  if (!el || !sites().length) return;
  const s = sites()[S.siteIndex];
  if (!s) return;
  el.innerHTML = manualPanelHTML(s);
  const hm = document.getElementById("heroMan"); if (hm) hm.textContent = manualLineText(s.table);
  const hc = document.querySelector(".hero-side .chip"); if (hc) hc.outerHTML = chip(effState(s), "xl");
  renderRailSites();
  const db = document.getElementById("runDiag");
  if (db) db.onclick = () => runDiagnosis(s.table);
  const b = document.getElementById("runTest");
  if (b) b.onclick = async () => {
    S.manualError = ""; b.disabled = true; b.textContent = "Starting…";
    try { const d = await postRun({ site: s.table }); d.runs.forEach(r => S.runs.set(r.id, r)); }
    catch (e) { S.manualError = e.message; }
    paintManual();
  };
}

/* one website's status chip plus its own "Test now" button (overview rows) */
/* newest finished manual test of a site, as "Manual test 15:20 · Passed" (empty when none) */
function manualLineText(table) {
  const m = runsFor(table).find(r => !isActive(r));
  if (!m) return "";
  const label = { passed: "Passed", failed: "Failed", error: "Could not finish", interrupted: "Interrupted" }[m.status] || m.status;
  return `Manual test ${dayTime(m.finished_at || m.requested_at)} · ${label}`;
}

/* state to show for a site: a failed manual test newer than the last scheduled check counts as "slow" (= Attention) */
const effState = s => s.state !== "down" && manualFailed(s) ? "slow" : s.state;

/* a manual test that failed AFTER the last scheduled check (e.g. site unreachable right now) */
function manualFailed(s) {
  if (s.state === "paused") return null;
  const m = runsFor(s.table)[0];
  if (!m || isActive(m) || !(m.status === "failed" || m.status === "error")) return null;
  const at = parseT(m.finished_at || m.requested_at);
  return !s.last || at > parseT(s.last.checked_at) ? m : null;
}
function statusCell(s) {
  if (s.state === "paused") return chip("paused");
  const a = activeRun(s.table), mf = !a && s.state !== "down" ? manualFailed(s) : null;
  const shown = a ? testingChip(a) : mf ? `<span class="chip slow">Attention</span><small class="mf-note">Manual test failed</small>` : chip(s.state);
  const why = s.state === "down" && !a ? `<button type="button" class="mini-test why" data-why="${s.table}" aria-label="Find out why ${esc(s.name)} is down">Why?</button>` : "";
  return `${shown}<button type="button" class="mini-test" data-test="${s.table}" ${a ? "disabled" : ""} aria-label="Run a test for ${esc(s.name)}">${a ? "Testing…" : "Test now"}</button>${why}`;
}
document.addEventListener("click", e => {
  const w = e.target.closest("[data-why]");
  if (!w) return;
  e.preventDefault(); e.stopPropagation(); // the row is a link: open the site page and diagnose there
  S.autoDiag = w.dataset.why;
  location.hash = `#/site/${w.dataset.why}`;
});
document.addEventListener("click", async e => {
  const b = e.target.closest(".mini-test:not(.why)");
  if (!b) return;
  e.preventDefault(); e.stopPropagation(); // the row itself is a link: don't open the site page
  b.disabled = true; b.textContent = "Starting…";
  try { const d = await postRun({ site: b.dataset.test }); d.runs.forEach(r => S.runs.set(r.id, r)); S.batch = { ids: new Set(d.runs.map(r => r.id)), error: "" }; }
  catch (err) { S.batch = { ids: new Set(), error: err.message }; }
  paintOverviewManual();
});

/* overview: "Test all websites", progress banner and a "Testing" badge on each row */
async function testAll() {
  const b = document.getElementById("testAll");
  if (b) { b.disabled = true; b.textContent = "Starting…"; }
  try {
    const d = await postRun({ all: true });
    d.runs.forEach(r => S.runs.set(r.id, r));
    S.batch = { ids: new Set(d.runs.map(r => r.id)), error: "" };
  } catch (e) { S.batch = { ids: new Set(), error: e.message }; }
  paintOverviewManual();
}
function paintOverviewManual() {
  document.querySelectorAll("[data-man]").forEach(el => { el.textContent = manualLineText(el.dataset.man); });
  document.querySelectorAll(".board-row[data-t]").forEach(row => {
    const a = activeRun(row.dataset.t), st = row.querySelector(".st");
    const s = sites().find(x => x.table === row.dataset.t), mf = !a && s && s.state !== "down" ? manualFailed(s) : null;
    const want = a ? "t" + a.status : mf ? "f" + mf.id : "s";
    if (st && st.dataset.k !== want) {
      st.dataset.k = want; st.innerHTML = statusCell(s);
    }
  });
  const btn = document.getElementById("testAll"), box = document.getElementById("manualBanner");
  if (!btn || !box) return;
  const anyActive = [...S.runs.values()].some(isActive);
  btn.disabled = anyActive || !sites().some(s => s.state !== "paused"); btn.textContent = anyActive ? "Testing…" : "Test all websites";
  const b = S.batch;
  if (!b) { box.innerHTML = ""; return; }
  if (b.error) { box.innerHTML = `<div class="notice"><b>Couldn't start the test.</b> ${esc(b.error)}</div>`; return; }
  const runs = [...b.ids].map(id => S.runs.get(id)).filter(Boolean);
  const done = runs.filter(r => !isActive(r));
  if (done.length < runs.length) {
    const pct = Math.round(100 * done.length / runs.length);
    box.innerHTML = `<div class="mt-banner" role="status">${spin("lg")}<div><b>Test in progress</b><span>${runs.length === 1 ? `Checking ${esc(runs[0].site_name)}…` : `${done.length} of ${runs.length} websites finished`}</span><div class="bar"><i data-w="${pct}%"></i></div></div></div>`;
    return;
  }
  const bad = done.filter(r => r.status !== "passed");
  if (done.length === 1) {
    const r = done[0], good = r.status === "passed";
    const detail = good ? `HTTP ${r.http_code ?? "—"} · ${fmtMs(r.response_ms)} ms` : esc(r.error || (RUN_LABEL[r.status] || r.status));
    box.innerHTML = `<div class="mt-banner ${good ? "good" : "bad"}" role="status"><div><b>${esc(r.site_name)} ${good ? "passed" : r.status === "failed" ? "failed" : "could not be tested"}</b>
      <span>${detail} · <a href="#/site/${r.site}">open site page</a> · no email was sent</span></div>
      <button type="button" class="btn" id="dismissBatch">Dismiss</button></div>`;
    document.getElementById("dismissBatch").onclick = () => { S.batch = null; paintOverviewManual(); };
    return;
  }
  box.innerHTML = `<div class="mt-banner ${bad.length ? "bad" : "good"}" role="status"><div><b>${bad.length ? `${bad.length} of ${done.length} websites need attention` : `All ${done.length} websites passed the manual test`}</b>
    <span>${done.filter(r => r.status === "passed").length} passed${bad.length ? ` · ${bad.map(r => `${esc(r.site_name)} (${RUN_LABEL[r.status].toLowerCase()})`).join(", ")}` : ""} · no email was sent</span></div>
    <button type="button" class="btn" id="dismissBatch">Dismiss</button></div>`;
  document.getElementById("dismissBatch").onclick = () => { S.batch = null; paintOverviewManual(); };
}

/* live connection: runs finishing, and new scheduled (cron) results */
let refreshTimer = null;
function scheduleRefresh() {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(async () => {
    const page = location.hash.split("/")[1], token = S.pageToken;
    try {
      if (page === "site") {
        const shown = location.hash.split("/")[2];
        await loadOverview();
        if (token !== S.pageToken) return;
        const i = sites().findIndex(x => x.table === shown);
        if (i < 0) return route();
        S.siteIndex = i; renderSite(sites()[i], true);
      }
      else if (page === "mail") { await loadOverview(); S.mailHist?.(); }  /* never redraw over a draft being edited */
      else if (page === "users") await loadOverview();  /* never redraw over a form being filled in */
      else if (page === "add") { await loadOverview(); paintAdded(); }  /* keep what is being typed */
      else if (page === "activity") { await loadOverview(); if (token === S.pageToken) S.actLoad?.(); }  /* only the table: filters stay */
      else if (AUTO_PAGES.includes(page)) { autoSoon(); await loadOverview(); }  /* the menu lists the websites too */
      else if (page === "data") {  /* redraw only if a website was added or removed: filters keep the focus */
        const before = sites().map(x => x.table).join();
        await loadOverview();
        if (token === S.pageToken && sites().map(x => x.table).join() !== before) route();
      }
      else { await loadOverview(); if (token === S.pageToken) renderOverview(true); }
    } catch (e) { /* the 60 s refresh will try again */ }
  }, 1500);
}
function onRun(r) {
  S.runs.set(r.id, r);
  paintManual(); paintOverviewManual();
  if (!isActive(r)) scheduleRefresh(); // a finished test is now the site's latest check
}
function connectLive() {
  if (!window.EventSource) return;
  let es;
  const open = () => {
    es = new EventSource("/api/events");
    es.addEventListener("hello", () => { S.liveOk = true; syncRuns(document.getElementById("manual") ? sites()[S.siteIndex]?.table : null); });
    es.addEventListener("run", e => onRun(JSON.parse(e.data).run));
    es.addEventListener("checks", scheduleRefresh);
    es.addEventListener("auto", () => { autoSoon(); if (!AUTO_PAGES.includes(location.hash.split("/")[1])) scheduleRefresh(); });
    es.onerror = () => { S.liveOk = false; }; // the browser reconnects by itself
  };
  open();
  /* a page kept in the back/forward history must let its connection go: browsers allow six per server */
  window.addEventListener("pagehide", () => es.close());
  window.addEventListener("pageshow", e => { if (e.persisted) { open(); scheduleRefresh(); } });
}
/* every second: tick the timers, and if the live stream is down keep polling while a test runs */
setInterval(() => {
  document.querySelectorAll(".elapsed[data-run]").forEach(el => { const r = S.runs.get(+el.dataset.run); if (r) el.textContent = `${secs(r)}s`; });
}, 1000);
setInterval(() => { if (!S.liveOk && [...S.runs.values()].some(isActive)) syncRuns(); }, 3000);
connectLive();
syncRuns();

document.getElementById("usersBtn").addEventListener("click", () => { location.hash = "#/users"; });
document.getElementById("signout")?.addEventListener("click", async () => {
  try { await fetch("/logout", { method: "POST", headers: { "X-Zembo": "1" } }); } catch (_) {}
  location.replace("/login");
});

// top-bar dropdown: after picking a website, close the list (it reopens on the next hover)
(() => {
  const box = document.getElementById("navSub");
  if (!box) return;
  box.addEventListener("click", (e) => {
    if (!e.target.closest(".subnav a")) return;
    box.classList.add("pick");
    if (document.activeElement) document.activeElement.blur();
  });
  box.addEventListener("mouseleave", () => box.classList.remove("pick"));
})();

/* "Attention" explains itself: a message appears while the pointer is on it, or when it is clicked or tapped */
(function () {
  const tip = document.createElement("div");
  tip.className = "att-tip"; tip.id = "attTip"; tip.setAttribute("role", "tooltip"); tip.hidden = true;
  document.body.appendChild(tip);
  let pinned = null; // set by a click or tap, so the message stays until the next one
  const find = t => { const el = t && t.closest && t.closest(".att-key, .chip.slow"); return el && /Attention/i.test(el.textContent) ? el : null; };
  function show(el) {
    tip.textContent = `Attention means a website needs a look: it took ${(S.overview?.slow_ms || 10000) / 1000} seconds or more to open, or its last manual test could not finish.`;
    tip.hidden = false;
    const r = el.getBoundingClientRect(), below = r.bottom + 8 + tip.offsetHeight < innerHeight;
    tip.style.left = `${Math.max(8, Math.min(r.left, document.documentElement.clientWidth - tip.offsetWidth - 8))}px`;
    tip.style.top = `${below ? r.bottom + 8 : r.top - tip.offsetHeight - 8}px`;
  }
  const hide = () => { tip.hidden = true; pinned = null; };
  document.addEventListener("pointerover", e => { const el = find(e.target); if (el && e.pointerType === "mouse") show(el); });
  document.addEventListener("pointerout", e => { const el = find(e.target); if (el && !el.contains(e.relatedTarget) && pinned !== el) hide(); });
  document.addEventListener("click", e => {
    const el = find(e.target);
    if (!el) return hide();
    e.preventDefault(); e.stopPropagation(); // inside a website row: show the message, don't open the page
    if (pinned === el) return hide();
    show(el); pinned = el;
  }, true);
  document.addEventListener("keydown", e => {
    if (e.key === "Escape") hide();
    else if ((e.key === "Enter" || e.key === " ") && find(e.target)) { e.preventDefault(); find(e.target).click(); }
  });
  document.addEventListener("focusin", e => { const el = find(e.target); if (el) show(el); });
  document.addEventListener("focusout", e => { if (find(e.target)) hide(); });
  window.addEventListener("scroll", hide, { passive: true });
  window.addEventListener("hashchange", hide);
})();


/* ---------- mail draft page: #/mail/<table> ---------- */
async function postJSON(url, body) {
  const r = await fetch(url, { method: "POST", headers: { "Content-Type": "application/json", "X-Zembo": "1" }, body: JSON.stringify(body) });
  if (r.status === 401) { location.replace("/login"); throw new Error("Signed out"); }
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || `Server answered ${r.status}`);
  return j;
}
async function showMail(table) {
  try { if (!S.overview) await loadOverview(); } catch (e) { setLive(false, "Press Refresh to retry"); main.innerHTML = errorBox(e); return; }
  const s = sites().find(x => x.table === table);
  if (!s) { location.hash = "#/site"; return; }
  if (!S.overview?.features?.mail_draft) { location.replace(`#/site/${s.table}`); return; }  /* Mail draft is switched off */
  S.siteIndex = Math.max(0, sites().indexOf(s));
  renderRailSites();
  main.innerHTML = `<header class="page-head"><div><h1>Mail draft</h1><p class="lede">${esc(s.name)} · <a href="#/site/${s.table}">Back to its page</a></p></div></header><div class="u-height-420px skel"></div>`;
  let d;
  try { d = await api(`/api/mail/${s.table}`); } catch (e) { main.innerHTML += errorBox(e); return; }
  if (location.hash !== `#/mail/${s.table}`) return;  /* the user already moved on */
  setLive(true, "Mail draft");
  if (!d.draft) {
    main.innerHTML = `<header class="page-head"><div><h1>Mail draft</h1><p class="lede">${esc(s.name)} · <a href="#/site/${s.table}">Back to its page</a></p></div></header>
      <div class="empty" role="status">${icon("clock")}<b>No check recorded yet</b><span>The mail is built from the website's latest check. Run a test on <a href="#/site/${s.table}">its page</a> first.</span></div>`;
    return;
  }
  const dr = d.draft;
  const st = { recipients: d.recipients.slice(), saved: d.recipients.slice(), confirm: 0, busy: false };
  const same = (a, b) => a.length === b.length && a.every((x, i) => x === b[i]);
  main.innerHTML = `
    <header class="page-head"><div><h1>Mail draft</h1>
      <p class="lede">${esc(s.name)} · built from the latest ${esc(dr.source)} check (${dayTime(dr.checked_at)}, ${dr.online ? "online" : "offline"}) · <a href="#/site/${s.table}">Back to its page</a></p></div></header>
    ${d.smtp_ready ? "" : `<div class="notice"><b>Mail is not set up on this server.</b> SMTP_USER and SMTP_PASSWORD are missing in .env, so Send will fail. You can still edit and preview.</div>`}
    <div class="mail-grid">
      <section class="panel mail-form" aria-label="Edit the mail">
        <div class="panel-head"><div><h3>Message</h3><p>Change anything below; the preview updates as you type.</p></div></div>
        <div class="field"><label for="mRcpt">To</label>
          <div class="chips" id="mChips"></div>
          <input id="mRcpt" type="email" inputmode="email" autocomplete="off" placeholder="Type an address, press Enter">
          <div class="mail-hint" id="mRcptHint"></div>
          <div class="btn-row">
            <button type="button" class="btn" id="mSaveRcpt">Save for this site</button>
            ${d.default_recipients.length ? `<button type="button" class="btn" id="mUseDefault" title="${esc(d.default_recipients.join(", "))}">Add usual alert list (${d.default_recipients.length})</button>` : ""}
          </div></div>
        <div class="field"><label for="mSubject">Subject</label><input id="mSubject" maxlength="200" value="${esc(dr.subject)}"></div>
        <div class="field"><label for="mIntro">Message to the reader <span class="dim">(optional, shown at the top)</span></label><textarea id="mIntro" rows="4" maxlength="2000" placeholder="e.g. Hello team, a short note before the status…"></textarea></div>
        <div class="field"><label for="mHead">Headline</label><input id="mHead" maxlength="500" value="${esc(dr.headline)}"></div>
        <div class="field"><label for="mSub">Summary</label><textarea id="mSub" rows="3" maxlength="500">${esc(dr.sub)}</textarea></div>
        <div class="mail-msg" id="mMsg" role="status" aria-live="polite"></div>
        <div class="btn-row"><button type="button" class="btn gold" id="mSend">${icon("mail")}Send mail</button>
          <button type="button" class="btn" id="mReset">Reset to latest check</button></div>
      </section>
      <section class="panel mail-preview" aria-label="Preview">
        <div class="panel-head"><div><h3>Preview</h3><p>Exactly what the reader will see.</p></div></div>
        <iframe id="mFrame" title="Mail preview" sandbox="allow-same-origin"></iframe>
      </section>
    </div>
    <section class="u-margin-top-20px panel" aria-label="Sent mails">
      <div class="panel-head"><div><h3>Sent from the dashboard</h3><p>Mails sent by hand for ${esc(s.name)}. They are not part of uptime.</p></div></div>
      <div id="mHist"></div>
    </section>`;
  const $ = id => document.getElementById(id);
  const msg = (t, bad) => { const m = $("mMsg"); if (!m) return; m.textContent = t || ""; m.className = "mail-msg" + (t ? (bad ? " bad" : " ok") : ""); };
  const fields = () => ({ site: s.table, subject: $("mSubject").value, intro: $("mIntro").value, headline: $("mHead").value, sub: $("mSub").value });
  const mailValid = a => /^[^\s@]+@[^\s@]+\.[A-Za-z]{2,}$/.test(a);
  const drawChips = () => {
    $("mChips").innerHTML = st.recipients.length ? st.recipients.map((a, i) => `<span class="chip-r">${esc(a)}<button type="button" data-rm="${i}" aria-label="Remove ${esc(a)}">×</button></span>`).join("") : `<span class="dim">No recipients yet</span>`;
    $("mRcptHint").classList.remove("bad"); $("mRcpt").removeAttribute("aria-invalid");
    $("mRcptHint").textContent = same(st.recipients, st.saved) ? (st.saved.length ? "Saved list for this website." : "") : "Not saved yet: Send uses this list as shown.";
    $("mSaveRcpt").disabled = same(st.recipients, st.saved);
  };
  const addRcpt = raw => {
    let bad = "";
    for (const a of raw.split(/[\s,;]+/).map(x => x.trim().toLowerCase()).filter(Boolean)) {
      if (!mailValid(a)) { bad = a; continue; }
      if (!st.recipients.includes(a)) st.recipients.push(a);
    }
    msg("");
    drawChips(); st.confirm = 0; resetSend();
    const h = $("mRcptHint"), inp = $("mRcpt");  /* the error sits right under the box it belongs to */
    h.classList.toggle("bad", !!bad); inp.toggleAttribute("aria-invalid", !!bad);
    if (bad) h.textContent = `“${bad}” is not a valid email address.`;
    return !bad;
  };
  const resetSend = () => { clearTimeout(st.ct); st.confirm = 0; const b = $("mSend"); if (b) { b.disabled = st.busy; b.innerHTML = `${icon("mail")}${st.busy ? "Sending…" : "Send mail"}`; } };
  let pt;
  const preview = async () => {
    try {
      const j = await postJSON("/api/mail/preview", fields());
      const f = $("mFrame"); if (!f) return; f.srcdoc = j.html;
      f.onload = () => { try { f.style.height = Math.max(520, f.contentDocument.documentElement.scrollHeight + 4) + "px"; } catch (_) {} };
      if ($("mMsg").classList.contains("bad") && !st.busy) msg("");
    } catch (e) { if ($("mMsg")) msg(e.message, true); }
  };
  const later = () => { clearTimeout(pt); pt = setTimeout(preview, 350); };
  ["mSubject", "mIntro", "mHead", "mSub"].forEach(id => $(id).addEventListener("input", later));
  $("mRcpt").addEventListener("keydown", e => { if (["Enter", ",", ";", " "].includes(e.key) && $("mRcpt").value.trim()) { e.preventDefault(); if (addRcpt($("mRcpt").value)) $("mRcpt").value = ""; } });
  $("mRcpt").addEventListener("blur", () => { if ($("mRcpt").value.trim() && addRcpt($("mRcpt").value)) $("mRcpt").value = ""; });
  $("mChips").addEventListener("click", e => { const b = e.target.closest("[data-rm]"); if (b) { st.recipients.splice(+b.dataset.rm, 1); drawChips(); resetSend(); } });
  $("mUseDefault")?.addEventListener("click", () => addRcpt(d.default_recipients.join(" ")));
  $("mSaveRcpt").addEventListener("click", async () => {
    try { const j = await postJSON("/api/mail/recipients", { site: s.table, recipients: st.recipients }); st.recipients = j.recipients; st.saved = j.recipients.slice(); drawChips(); msg("Recipients saved for this website.", false); }
    catch (e) { msg(e.message, true); }
  });
  $("mReset").addEventListener("click", () => { $("mSubject").value = dr.subject; $("mIntro").value = ""; $("mHead").value = dr.headline; $("mSub").value = dr.sub; msg(""); preview(); });
  $("mSend").addEventListener("click", async () => {
    if ($("mRcpt").value.trim() && !addRcpt($("mRcpt").value)) return; else $("mRcpt").value = "";
    if (!st.recipients.length) { msg("Add at least one recipient first.", true); return; }
    if (!st.confirm) {  /* second click confirms: no browser pop-ups */
      st.confirm = 1; $("mSend").innerHTML = `${icon("mail")}Click again to send to ${st.recipients.length} ${st.recipients.length === 1 ? "person" : "people"}`;
      st.ct = setTimeout(resetSend, 8000); return;
    }
    clearTimeout(st.ct); st.busy = true; st.confirm = 0; resetSend(); msg("Sending…");
    try {
      await postJSON("/api/mail/send", { ...fields(), recipients: st.recipients });
      msg(`Sent to ${st.recipients.join(", ")}.`, false);
      await histLoad();
    } catch (e) { msg(e.message, true); await histLoad(); }
    st.busy = false; resetSend();
  });
  const drawHist = rows => { $("mHist").innerHTML = rows.length ? `<div class="table-wrap"><table><thead><tr><th>When</th><th>To</th><th>Subject</th><th>Result</th></tr></thead><tbody>${rows.map(r => `<tr><td>${dayTime(r.sent_at)}</td><td>${esc(r.recipients)}</td><td>${esc(r.subject)}</td><td>${r.status === "sent" ? `<span class="tag ok">Sent</span>` : `<span class="tag bad" title="${esc(r.error || "")}">Failed</span>${r.error ? `<small class="dim"> ${esc(r.error)}</small>` : ""}`}</td></tr>`).join("")}</tbody></table></div>` : `<p class="dim">Nothing sent from here yet.</p>`; };
  const histLoad = async () => { try { drawHist((await api(`/api/mail/${s.table}`)).history); } catch (_) {} };
  S.mailHist = histLoad;
  drawChips(); drawHist(d.history); preview();
}


/* ---------- automatic tests: #/random, #/scheduled and #/admin/email ---------- */
const AUTO_PAGES = ["random", "scheduled", "admin"];
let autoTimer = null;
function autoSoon() { clearTimeout(autoTimer); autoTimer = setTimeout(() => S.autoRefresh?.(), 300); }
const tagHTML = ([cls, text]) => `<span class="tag ${cls}">${esc(text)}</span>`;
function roundTag(r) {
  if (r.status === "running") return ["info", "Running"];
  if (r.status === "completed") {
    if (r.failed) return ["bad", `${r.failed} failed`];
    return r.emails_failed ? ["warn", `Passed, ${sentence(r.emails_failed, "email", "emails")} failed`] : ["ok", "All passed"];
  }
  if (r.status === "skipped") return ["dim", "Skipped"];
  if (r.status === "missed") return ["warn", "Missed"];
  if (r.status === "interrupted") return ["warn", "Interrupted"];
  return ["dim", r.status];
}
const RUN_TAG = { passed: ["ok", "Passed"], failed: ["bad", "Down"], error: ["bad", "Error"], running: ["info", "Running"], queued: ["dim", "Waiting"], skipped: ["dim", "Skipped"], interrupted: ["warn", "Interrupted"] };
/* countdown from the seconds the server sent (the browser's time zone may differ from the server's) */
const inText = (n, at) => { const s = n.in_s - (Date.now() - at) / 1000; return s <= 1 ? "due now" : `in ${dur(Math.round(s))}`; };
function emailText(x) {
  const e = x.email_status || "";
  if (e === "sent") return `Email sent to ${x.email_to || "the recipients"}`;
  if (e.startsWith("failed")) return `Email failed: ${e.replace(/^failed:\s*/, "")}`;
  if (e === "disabled") return "No email (no recipients for this website)";
  return ["queued", "running"].includes(x.status) ? "" : "No email";
}
const sentence = (n, one, many) => `${n} ${n === 1 ? one : many}`;
const msgBox = id => (t, bad) => { const m = document.getElementById(id); if (!m) return; m.textContent = t || ""; m.className = "mail-msg" + (t ? (bad ? " bad" : " ok") : ""); };
const switchHTML = (id, on, label) => `<button type="button" class="switch" id="${id}" role="switch" aria-checked="${!!on}" aria-label="${esc(label)}"><i></i></button>`;
function bindSwitch(id, onChange) {
  const b = document.getElementById(id); if (!b) return;
  b.addEventListener("click", () => { b.setAttribute("aria-checked", b.getAttribute("aria-checked") !== "true"); onChange?.(b.getAttribute("aria-checked") === "true"); });
}
/* Random test, Scheduled test and Email recipients: normal users see the settings, only the admin changes them.
   The server refuses the change as well; this only keeps the page honest. */
const VIEW_ONLY = `<p class="view-only" role="note">${icon("eye")}<span><b>View only.</b> Only the admin can change these settings.</span></p>`;
function lockForm(box) {
  box.querySelectorAll("input,button").forEach(el => { el.disabled = true; });
  box.querySelectorAll(".btn-row,.mail-msg,.auto-sum").forEach(el => el.remove());
  const p = box.querySelector(".panel-head p"); if (p) p.textContent = p.textContent.replace(/ ?Press Save to apply\./, "");
}
const switchOn = id => document.getElementById(id)?.getAttribute("aria-checked") === "true";

function runsHTML(runs) {
  return `<ul class="run-list">${runs.map(x => {
    const t = RUN_TAG[x.status] || ["dim", x.status];
    const facts = x.http_code ? `HTTP ${x.http_code} · ${fmtMs(x.response_ms)} ms` : (x.status === "failed" ? "No answer" : "");
    return `<li><b>${esc(x.site_name)}</b>${tagHTML(t)}<span class="dim">${esc([facts, emailText(x)].filter(Boolean).join(" · "))}</span>${x.error && x.status !== "passed" ? `<small class="lasterr">${esc(x.error)}</small>` : ""}</li>`;
  }).join("")}</ul>`;
}
function lastHTML(d) {
  const r = d.last;
  if (!r) return `<div class="panel-head"><div><h3>Last execution</h3><p>Nothing has run yet.</p></div></div><p class="dim">The first result appears here as soon as a test has run.</p>`;
  const sent = r.emails_sent, failed = r.emails_failed;
  return `<div class="panel-head"><div><h3>Last execution</h3><p>${esc(r.label)} · planned ${esc(r.planned_ist)}</p></div>${tagHTML(roundTag(r))}</div>
    <dl class="mt-facts">
      <div><dt>Started</dt><dd>${esc(r.started_ist || "—")}</dd></div>
      <div><dt>Finished</dt><dd>${esc(r.finished_ist || "—")}</dd></div>
      <div><dt>Websites</dt><dd>${r.passed ?? 0} of ${r.total ?? 0} passed${r.failed ? `, ${r.failed} failed` : ""}</dd></div>
      <div><dt>Emails</dt><dd>${sentence(sent, "email sent", "emails sent")}${failed ? `, ${failed} failed` : ""}</dd></div>
    </dl>${r.note ? `<p class="u-margin-top-10px dim">${esc(r.note)}</p>` : ""}`;
}
function historyHTML(h, open) {
  if (!h.length) return `<div class="panel-head"><div><h3>Execution history</h3><p>Every round that ran, was skipped or was missed.</p></div></div><p class="dim">No history yet.</p>`;
  return `<div class="panel-head"><div><h3>Execution history</h3><p>Latest ${h.length}. Press Details to see each website.</p></div></div>
    <div class="table-wrap"><table class="auto-hist"><thead><tr><th>Planned (IST)</th><th>Test</th><th>Result</th><th>Websites</th><th>Emails</th><th><span class="sr-only">Details</span></th></tr></thead><tbody>${h.map(r => `
      <tr><td>${esc(r.planned_ist)}</td><td>${esc(r.label)}</td><td>${tagHTML(roundTag(r))}</td>
        <td>${r.status === "completed" || r.status === "interrupted" ? `${r.passed ?? 0}/${r.total ?? 0}` : "—"}</td>
        <td>${[r.emails_sent ? `${r.emails_sent} sent` : "", r.emails_failed ? `${r.emails_failed} failed` : ""].filter(Boolean).join(" · ") || "—"}</td>
        <td>${["skipped", "missed"].includes(r.status) ? "" : `<button type="button" class="link-btn" data-round="${r.id}" aria-expanded="${open.has(r.id)}">${open.has(r.id) ? "Hide" : "Details"}</button>`}</td></tr>
      ${open.has(r.id) ? `<tr class="detail"><td colspan="6" id="detail-${r.id}"><span class="dim">Loading…</span></td></tr>` : ""}
      ${["skipped", "missed"].includes(r.status) && r.note ? `<tr class="detail"><td colspan="6"><span class="dim">${esc(r.note)}</span></td></tr>` : ""}`).join("")}</tbody></table></div>`;
}
async function fillDetails(open) {
  for (const id of open) {
    const cell = document.getElementById(`detail-${id}`); if (!cell) continue;
    try { const d = await api(`/api/auto/round/${id}`); const c = document.getElementById(`detail-${id}`); if (c) c.innerHTML = (d.note ? `<p class="dim">${esc(d.note)}</p>` : "") + runsHTML(d.runs); } catch (e) { cell.textContent = e.message; }
  }
}

async function showAuto(kind) {
  const token = S.pageToken = (S.pageToken || 0) + 1;  /* a newer page load makes this one stop */
  try { if (!S.overview) await loadOverview(); } catch (_) { /* the page works without it */ }
  if (token !== S.pageToken) return;
  renderRailSites();
  const random = kind === "random";
  const open = new Set(), seen = new Set();   /* seen: running rounds already opened once (so Hide sticks) */
  main.innerHTML = `
    <header class="page-head"><div>
      <h1>${random ? "Random test" : "Scheduled test"}</h1>
      <p class="lede">${random
        ? "Tests every website that is switched on at random times, then emails each website's recipients. A manual test never sends email; this one always does."
        : "Tests every website that is switched on, every day at fixed times (India time), then emails each website's recipients."}</p></div></header>
    <div class="auto-grid">
      <section class="panel" id="autoForm" aria-label="Settings"><div class="u-height-260px skel"></div></section>
      <section class="panel" id="autoStatus" aria-label="${random ? "Current configuration" : "Scheduler"}"><div class="u-height-260px skel"></div></section>
    </div>
    <section class="u-margin-top-20px panel" id="autoLast" aria-label="Last execution"></section>
    <section class="u-margin-top-20px panel" id="autoHist" aria-label="Execution history"></section>`;
  let d;
  try { d = await api(`/api/auto/${kind}`); } catch (e) { if (token === S.pageToken) main.insertAdjacentHTML("beforeend", errorBox(e)); return; }
  if (token !== S.pageToken || location.hash.split("/")[1] !== kind) return;  /* the user already moved on */
  setLive(true, random ? "Random test" : "Scheduled test");
  const $ = id => document.getElementById(id), msg = msgBox("aMsg");
  const canEdit = d.can_edit;
  const formHTML = x => random ? randomFormHTML(x) : scheduledFormHTML(x);
  if (canEdit) {
    $("autoForm").innerHTML = formHTML(d);
    (random ? bindRandomForm : bindScheduledForm)(d, msg, nd => { d = nd; paintLive(d); });
  } else main.querySelector(".auto-grid").insertAdjacentHTML("beforebegin", VIEW_ONLY);

  function paintLive(x) {
    if (!$("autoStatus")) return;
    x._at = Date.now();
    if (!canEdit) { $("autoForm").innerHTML = formHTML(x); lockForm($("autoForm")); }  /* always shows what is saved */
    $("autoStatus").innerHTML = random ? randomStatusHTML(x) : scheduledStatusHTML(x);
    $("autoLast").innerHTML = lastHTML(x);
    if (x.running && !seen.has(x.running)) { seen.add(x.running); open.add(x.running); }
    $("autoHist").innerHTML = historyHTML(x.history, open);
    fillDetails(open);
  }
  $("autoHist").addEventListener("click", e => {
    const b = e.target.closest("[data-round]"); if (!b) return;
    const id = +b.dataset.round; open.has(id) ? open.delete(id) : open.add(id);
    $("autoHist").innerHTML = historyHTML(d.history, open); fillDetails(open);
    $("autoHist").querySelector(`[data-round="${id}"]`)?.focus({ preventScroll: true });
  });
  paintLive(d);
  S.autoRefresh = async () => {
    if (!$("autoStatus")) return;
    try { d = await api(`/api/auto/${kind}`); paintLive(d); } catch (_) { /* tried again at the next event or tick */ }
  };
  let beat = 0;
  S.timer = setInterval(() => {
    if (skipWhenHidden()) return;
    if (++beat % 3 === 0) S.autoRefresh?.();            /* every 15 s: fetch the latest */
    else if ($("autoStatus")) $("autoStatus").innerHTML = random ? randomStatusHTML(d) : scheduledStatusHTML(d);  /* in between: keep the countdown moving */
  }, 5000);
}

function schedulerBadge(sc) {
  if (!sc.enabled) return `<span class="tag bad">Switched off</span>`;
  return sc.running ? `<span class="tag ok">Running</span>` : `<span class="tag bad">Not responding</span>`;
}
function nextBlock(x, none) {
  return x.next
    ? `<div class="big-time"><b>${esc(x.next.ist)}</b><span>${inText(x.next, x._at)}${x.next.label && x.kind === "scheduled" ? ` · ${esc(x.next.label)}` : ""}</span></div>`
    : `<p class="dim">${none}</p>`;
}

/* --- Random test --- */
function randomFormHTML(d) {
  return `<div class="panel-head"><div><h3>Settings</h3><p>Choose how many tests to run, and in how many hours. Press Save to apply.</p></div></div>
    <div class="sw-row">${switchHTML("rEnabled", d.enabled, "Random testing")}<label for="rEnabled">Random testing is <b id="rEnabledText">${d.enabled ? "on" : "off"}</b></label></div>
    <div class="field-row">
      <div class="field"><label for="rCount">Number of tests</label><input id="rCount" type="number" min="1" max="50" step="1" inputmode="numeric" value="${d.count}"></div>
      <div class="field"><label for="rHours">In every (hours)</label><input id="rHours" type="number" min="1" max="168" step="1" inputmode="numeric" value="${d.interval_hours}"></div>
    </div>
    <p class="auto-sum" id="rSum"></p>
    <div class="mail-msg" id="aMsg" role="status" aria-live="polite"></div>
    <div class="btn-row"><button type="button" class="btn gold" id="aSave">Save settings</button></div>`;
}
function bindRandomForm(d, msg, done) {
  const $ = id => document.getElementById(id);
  const sum = () => { const n = +$("rCount").value, h = +$("rHours").value;
    $("rSum").textContent = n >= 1 && h >= 1 ? `${sentence(n, "test", "tests")} ${n === 1 ? "at a random time" : "at random times"} in every ${h === 1 ? "hour" : h + " hours"}, each testing every website that is switched on.` : ""; };
  bindSwitch("rEnabled", on => { $("rEnabledText").textContent = on ? "on" : "off"; msg(""); });
  ["rCount", "rHours"].forEach(id => $(id).addEventListener("input", () => { sum(); msg(""); }));
  sum();
  $("aSave").addEventListener("click", async () => {
    const b = $("aSave"); b.disabled = true; msg("Saving…");
    try { done(await postJSON("/api/auto/random/settings", { enabled: switchOn("rEnabled"), count: $("rCount").value, interval_hours: $("rHours").value })); msg("Saved. The new settings apply to future tests."); }
    catch (e) { msg(e.message, true); }
    b.disabled = false;
  });
}
function randomStatusHTML(d) {
  const up = d.upcoming || [];
  return `<div class="panel-head"><div><h3>Current configuration</h3><p>What is saved and running now.</p></div>${tagHTML(d.enabled ? ["ok", "On"] : ["dim", "Off"])}</div>
    <p class="auto-sum">${d.enabled ? `${sentence(d.count, "test", "tests")} ${d.count === 1 ? "at a random time" : "at random times"} in every ${d.interval_hours === 1 ? "hour" : d.interval_hours + " hours"}.` : "Random testing is off. Nothing will run until you turn it on and save."}</p>
    <h4 class="sub-h">Next random test</h4>${d.scheduler.enabled ? nextBlock(d, d.enabled ? "No time is planned yet. The next window is planned automatically." : "Not planned (random testing is off).") : `<p class="dim">Nothing will run: the scheduler is switched off.</p>`}
    ${d.window ? `<p class="u-margin-top-8px dim">Current window: ${esc(d.window.start_ist)} to ${esc(d.window.end_ist)}</p>` : ""}
    ${up.length ? `<h4 class="sub-h">Planned in this window (${up.length})</h4><div class="chips">${up.map(u => `<span class="chip-r">${esc(u.ist)}</span>`).join("")}</div>` : ""}
    ${cronWarnHTML(d.scheduler)}
    <p class="u-margin-top-12px dim">${esc(d.scheduler.enabled ? (d.scheduler.running ? "Scheduler is running." : "The scheduler is not responding.") : d.scheduler.note)}</p>`;
}

/* --- Scheduled test --- */
function scheduledFormHTML(d) {
  return `<div class="panel-head"><div><h3>Daily schedule</h3><p>Times are India Standard Time (IST). Press Save to apply.</p></div></div>
    <div class="sw-row">${switchHTML("sEnabled", d.enabled, "Scheduled testing")}<label for="sEnabled">Scheduled testing is <b id="sEnabledText">${d.enabled ? "on" : "off"}</b></label></div>
    <div class="slots">${d.slots.map(s => `
      <div class="slot-row"><span class="slot-name">${esc(s.label)}</span>
        <input type="time" id="sT-${s.id}" value="${esc(s.time)}" aria-label="${esc(s.label)} time (IST)" required>
        ${switchHTML("sOn-" + s.id, s.enabled, s.label + " on or off")}</div>`).join("")}</div>
    <div class="mail-msg" id="aMsg" role="status" aria-live="polite"></div>
    <div class="btn-row"><button type="button" class="btn gold" id="aSave">Save schedule</button>
      <button type="button" class="btn" id="sReset">Reset to 09:00 / 15:00 / 21:00</button></div>`;
}
function bindScheduledForm(d, msg, done) {
  const $ = id => document.getElementById(id), DEF = { morning: "09:00", afternoon: "15:00", night: "21:00" };
  bindSwitch("sEnabled", on => { $("sEnabledText").textContent = on ? "on" : "off"; msg(""); });
  d.slots.forEach(s => { bindSwitch("sOn-" + s.id, () => msg("")); $("sT-" + s.id).addEventListener("input", () => msg("")); });
  $("sReset").addEventListener("click", () => { d.slots.forEach(s => { $("sT-" + s.id).value = DEF[s.id]; $("sOn-" + s.id).setAttribute("aria-checked", "true"); }); $("sEnabled").setAttribute("aria-checked", "true"); $("sEnabledText").textContent = "on"; msg("Defaults filled in. Press Save to apply."); });
  $("aSave").addEventListener("click", async () => {
    const b = $("aSave"); b.disabled = true; msg("Saving…");
    try { done(await postJSON("/api/auto/scheduled/settings", { enabled: switchOn("sEnabled"), slots: d.slots.map(s => ({ id: s.id, time: $("sT-" + s.id).value, enabled: switchOn("sOn-" + s.id) })) })); msg("Saved. The new times apply from now on."); }
    catch (e) { msg(e.message, true); }
    b.disabled = false;
  });
}
/* Shown on the Scheduled and Random pages when checks that did not come from this scheduler were saved recently. */
const cronWarnHTML = sc => sc && sc.enabled && sc.other_checks && sc.other_checks.count
  ? `<p class="auto-warn">${tagHTML(["warn", "Is cron also running?"])} ${sc.other_checks.count} ${sc.other_checks.count === 1 ? "check" : "checks"} on ${sc.other_checks.sites} ${sc.other_checks.sites === 1 ? "website" : "websites"} ${sc.other_checks.count === 1 ? "was" : "were"} saved in the last 24 hours without this scheduler (cron or a script run by hand). If cron also runs the monitor scripts, every website is tested twice and the emails are doubled: use cron or these pages, not both.</p>` : "";
function scheduledStatusHTML(d) {
  const sc = d.scheduler, last = d.last;
  return `<div class="panel-head"><div><h3>Scheduler</h3><p>Runs inside the dashboard service, so no cron job is needed.</p></div>${schedulerBadge(sc)}</div>
    <h4 class="sub-h">Next execution</h4>${sc.enabled ? nextBlock(d, d.enabled ? "No enabled time is set." : "Scheduled testing is off.") : `<p class="dim">Nothing will run: the scheduler is switched off.</p>`}
    <h4 class="sub-h">Last execution</h4>
    ${last ? `<p>${tagHTML(roundTag(last))} <span class="dim">${esc(last.label)} · ${esc(last.planned_ist)}</span></p>` : `<p class="dim">Nothing has run yet.</p>`}
    ${cronWarnHTML(sc)}
    <p class="u-margin-top-12px dim">${sc.enabled ? `Last scheduler check: ${sc.last_tick_s == null ? "not yet" : (t => t < 5 ? "just now" : dur(t) + " ago")(sc.last_tick_s + Math.round((Date.now() - d._at) / 1000))}. A test that is more than ${sc.grace_min} minutes late (for example while the service was stopped) is recorded as missed, not run.` : esc(sc.note)}</p>`;
}

/* --- Email recipients (admin) --- */
async function showAdminEmail() {
  const token = S.pageToken = (S.pageToken || 0) + 1;
  try { if (!S.overview) await loadOverview(); } catch (_) { /* optional */ }
  if (token !== S.pageToken) return;
  renderRailSites();
  main.innerHTML = `<header class="page-head"><div><h1>Email recipients</h1>
    <p class="lede">Choose who receives the email after every Scheduled and Random test, website by website. Mail is sent with the SMTP account in the server's .env file.</p></div></header>
    <div class="u-height-300px skel"></div>`;
  let d;
  try { d = await api("/api/notify"); } catch (e) { if (token === S.pageToken) main.insertAdjacentHTML("beforeend", errorBox(e)); return; }
  if (token !== S.pageToken || location.hash.split("/")[1] !== "admin") return;
  setLive(true, "Email recipients");
  const msg = msgBox("nMsg");
  let armed = null, armTimer = null;
  const typed = { email: "", name: "" };   /* the add form is redrawn with the lists: keep what was typed */
  const paint = () => {
    const $ = id => document.getElementById(id);
    const orgs = [...new Set(d.sites.map(s => s.org))];
    const rs = d.recipients, edit = d.can_edit, off = edit ? "" : "disabled";
    /* every change redraws the page: keep the keyboard focus and how far the wide tables were scrolled sideways */
    const fk = focusKey(main), sx = {};
    main.querySelectorAll(".table-wrap").forEach(w => { sx[w.querySelector("table")?.className] = w.scrollLeft; });
    main.innerHTML = `
      <header class="page-head"><div><h1>Email recipients</h1>
        <p class="lede">Choose who receives the email after every Scheduled and Random test, website by website. Mail is sent with the SMTP account in the server's .env file.</p></div></header>
      ${d.smtp_ready ? "" : `<div class="notice"><b>Mail is not set up on this server.</b> SMTP_USER and SMTP_PASSWORD are missing in .env, so tests will run but emails will fail.</div>`}
      ${edit ? `<section class="panel" aria-label="Add a recipient">
        <div class="panel-head"><div><h3>Add a recipient</h3><p>A new recipient receives the emails of every website until you untick some below.</p></div></div>
        <form class="add-form" id="nForm" novalidate>
          <div class="field"><label for="nEmail">Email address</label><input id="nEmail" type="email" inputmode="email" autocomplete="off" placeholder="name@company.com" required></div>
          <div class="field"><label for="nName">Name <span class="dim">(optional)</span></label><input id="nName" maxlength="80" autocomplete="off" placeholder="e.g. Aavantika IT team"></div>
          <button type="submit" class="btn gold" id="nAdd">${icon("mail")}Add recipient</button>
        </form>
        <div class="mail-msg" id="nMsg" role="status" aria-live="polite"></div>
      </section>` : VIEW_ONLY}
      <section class="${edit ? "u-margin-top-20px " : ""}panel" aria-label="Recipients">
        <div class="panel-head"><div><h3>Recipients</h3><p>${rs.length ? `${sentence(rs.length, "address", "addresses")}.${edit ? " Turn one off to stop all its emails without deleting it." : ""}` : "Nobody yet."}</p></div></div>
        ${rs.length ? `<div class="table-wrap"><table class="recips"><thead><tr><th>Email</th><th>Name</th><th>Receives</th><th>On</th>${edit ? `<th><span class="sr-only">Remove</span></th>` : ""}</tr></thead><tbody>${rs.map(r => {
          const n = Object.values(r.sites).filter(Boolean).length;
          return `<tr class="${r.enabled ? "" : "off"}"><td><b>${esc(r.email)}</b></td><td>${esc(r.name) || '<span class="dim">—</span>'}</td>
            <td>${n === d.sites.length ? "All websites" : n ? sentence(n, "website", "websites") : "No website"}</td>
            <td>${switchHTML("rc-" + r.id, r.enabled, "Send emails to " + r.email)}</td>
            ${edit ? `<td><button type="button" class="btn" data-del="${r.id}">${armed === r.id ? "Click again to remove" : "Remove"}</button></td>` : ""}</tr>`; }).join("")}</tbody></table></div>`
          : `<div class="empty" role="status">${icon("mail")}<b>No recipients yet</b><span>${edit ? "Add an address above. Until you do, tests" : "Tests"} still run but no email is sent.${d.default_mail_to.length ? ` (The .env file lists ${esc(d.default_mail_to.join(", "))}; it is imported the first time the dashboard starts.)` : ""}</span></div>`}
      </section>
      ${rs.length ? `<section class="u-margin-top-20px panel" aria-label="Who receives which website">
        <div class="panel-head"><div><h3>Who receives which website</h3><p>${edit ? "Tick the websites each recipient should be emailed about. Websites are the clients." : "A tick means the recipient is emailed about that website."}</p></div></div>
        <div class="table-wrap"><table class="matrix"><thead><tr><th>Website</th>${rs.map(r => `<th class="${r.enabled ? "" : "off"}" title="${esc(r.email)}"><span class="mx-mail">${esc(r.email)}</span>
          ${edit ? `<span class="mx-acts"><button type="button" class="link-btn" data-all="${r.id}:1">All</button><button type="button" class="link-btn" data-all="${r.id}:0">None</button></span>` : ""}</th>`).join("")}<th>Gets email</th></tr></thead><tbody>
        ${orgs.map(o => `<tr class="org-row"><td colspan="${rs.length + 2}"><span class="org-name">${esc(o)}</span></td></tr>` + d.sites.filter(s => s.org === o).map(s => `
          <tr><td>${esc(s.name)}</td>${rs.map(r => `<td class="${r.enabled ? "" : "off"}"><input type="checkbox" data-map="${r.id}:${s.table}" ${r.sites[s.table] ? "checked" : ""} ${off} aria-label="${esc(r.email)} receives ${esc(s.name)}"></td>`).join("")}
          <td>${s.recipients.length ? `<span class="tag ok">${s.recipients.length}</span>` : `<span class="tag warn">Nobody</span>`}</td></tr>`).join("")).join("")}
        </tbody></table></div></section>` : ""}`;
    if (edit) bindAdmin();
    else main.querySelectorAll(".recips .switch").forEach(b => { b.id = "v" + b.id; b.disabled = true; });
    main.querySelectorAll(".table-wrap").forEach(w => { const x = sx[w.querySelector("table")?.className]; if (x) w.scrollLeft = x; });
    const grid = main.querySelector(".matrix")?.closest(".table-wrap");   /* names column: shadow only while content slides under it */
    if (grid) { const edge = () => grid.classList.toggle("scrolled", grid.scrollLeft > 2); grid.addEventListener("scroll", edge, { passive: true }); edge(); }
    if (edit) { $("nEmail").value = typed.email; $("nName").value = typed.name; }
    restoreFocus(main, fk);
    rs.forEach(r => bindSwitch("rc-" + r.id, on => act(`/api/notify/recipient/${r.id}`, { enabled: on })));
  };
  /* one change at a time, in click order, so a slow reply can never overwrite a newer one */
  let chain = Promise.resolve();
  const act = (url, body, okText, before) => (chain = chain.then(async () => {
    try { d = Object.assign(d, await postJSON(url, body)); armed = null; before?.(); paint(); if (okText) msgBox("nMsg")(okText); return true; }
    catch (e) { paint(); msgBox("nMsg")(e.message, true); return false; }   /* repaint = put the ticked boxes back as saved */
  }));
  function bindAdmin() {
    const $ = id => document.getElementById(id);
    $("nForm").addEventListener("submit", async e => {
      e.preventDefault();
      const email = $("nEmail").value.trim();
      if (!email) { msg("Enter an email address.", true); $("nEmail").setAttribute("aria-invalid", "true"); $("nEmail").focus(); return; }
      $("nAdd").disabled = true;
      const ok = await act("/api/notify/recipient", { email, name: $("nName").value }, `Added ${email}.`, () => { typed.email = ""; typed.name = ""; });
      if (!ok && $("nAdd")) { $("nAdd").disabled = false; $("nEmail").setAttribute("aria-invalid", "true"); $("nEmail").focus(); }
    });
    $("nEmail").addEventListener("input", () => { typed.email = $("nEmail").value; $("nEmail").removeAttribute("aria-invalid"); msg(""); });
    $("nName").addEventListener("input", () => { typed.name = $("nName").value; });
    main.querySelectorAll("[data-del]").forEach(b => b.addEventListener("click", async () => {
      const id = +b.dataset.del;
      if (armed !== id) { armed = id; clearTimeout(armTimer); armTimer = setTimeout(() => { armed = null; if (location.hash.startsWith("#/admin")) paint(); }, 8000); paint(); main.querySelector(`[data-del="${id}"]`)?.focus(); return; }
      clearTimeout(armTimer); await act(`/api/notify/recipient/${id}/delete`, {});
    }));
    main.querySelectorAll("[data-map]").forEach(c => c.addEventListener("change", () => { const [r, site] = c.dataset.map.split(":"); act("/api/notify/map", { recipient: +r, site, enabled: c.checked }); }));
    main.querySelectorAll("[data-all]").forEach(b => b.addEventListener("click", () => { const [r, on] = b.dataset.all.split(":"); act("/api/notify/map", { recipient: +r, site: "*", enabled: on === "1" }); }));
  }
  paint();
  S.autoRefresh = async () => {  /* "Refresh now": reload the list, but never wipe a half-typed address */
    if (token !== S.pageToken) return;
    if (d.can_edit && (document.getElementById("nEmail").value || document.getElementById("nName").value || armed)) return;
    try { d = await api("/api/notify"); paint(); } catch (_) { /* tried again next time */ }
  };
}
