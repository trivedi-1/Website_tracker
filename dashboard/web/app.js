/* ZEMBO by Triazine Software: website monitoring dashboard (vanilla JS, no dependencies). */
"use strict";

const main = document.getElementById("main");
const REFRESH_MS = 60_000;
const S = { overview: null, siteIndex: 0, range: "7d", data: { table: null, status: "", source: "", from: "", to: "", q: "", page: 1, size: 25, sort: "id", dir: "desc" }, timer: null, firstPaint: true };

/* ---------- helpers ---------- */
const esc = v => String(v ?? "").replace(/[&<>"']/g, c => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c]));
const icon = (id, cls = "i") => `<svg class="${cls}" aria-hidden="true"><use href="#i-${id}"/></svg>`;
const parseT = t => { const [d, h] = String(t).split(" "); const [y, m, dd] = d.split("-").map(Number); const [hh, mi, ss] = (h || "0:0:0").split(":").map(Number); return new Date(y, m - 1, dd, hh, mi, ss); };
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
const STATE_LABEL = { online: "Online", slow: "Attention", down: "Down", nodata: "No data" };
const chip = (state, cls = "") => `<span class="chip ${state} ${cls}">${STATE_LABEL[state] || state}</span>`;
const logo = (s, cls = "") => `<span class="logo ${cls}" style="background:${esc(s.logo_bg)}"><img src="/logos/${esc(s.logo)}" alt="" loading="lazy"></span>`;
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
document.addEventListener("visibilitychange", () => { if (!document.hidden && S.stale) { S.stale = false; route(); } });
async function api(path) {
  const r = await fetch(new URL(path, location.origin), { headers: { Accept: "application/json" } });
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
  const which = page === "site" ? "site" : page === "data" ? "data" : "overview";
  document.querySelector(`[data-nav="${which}"]`).setAttribute("aria-current", "page");
  if (which === "site" && S.lastPage !== "site") openSubnav(true);
  S.lastPage = which;
  clearInterval(S.timer);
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
document.getElementById("refresh").addEventListener("click", () => route());

/* dropdown under "Site pages" in the side menu */
function renderRailSites() {
  const ul = document.getElementById("subnav");
  if (!ul || !S.overview) return;
  const cur = (location.hash.match(/^#\/site\/(\w+)/) || [])[1] || "";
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
  setLive(true, `Updated ${hhmm(S.overview.generated_at)} · every 60 s`);
  return S.overview;
}

/* ---------- 1. overview ---------- */
async function showOverview() {
  if (!S.overview) main.innerHTML = `<div class="skel" style="height:46px;width:40%"></div><div class="skel" style="height:120px;margin-top:26px"></div><div class="skel" style="height:520px;margin-top:30px"></div>`;
  try { await loadOverview(); } catch (e) { setLive(false, "Retrying in 60 s"); main.innerHTML = errorBox(e); S.timer = setInterval(showOverview, REFRESH_MS); return; }
  renderOverview();
  S.timer = setInterval(async () => { if (skipWhenHidden()) return; try { await loadOverview(); renderOverview(true); } catch (e) { setLive(false, "Retrying in 60 s"); } }, REFRESH_MS);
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
  const withData = list.filter(s => s.state !== "nodata");
  const down = list.filter(s => s.state === "down"), slow = list.filter(s => s.state === "slow" || (s.state !== "down" && manualFailed(s)));
  const up = withData.length - down.length;
  const dayChecks = withData.reduce((a, s) => a + s.day.checks, 0);
  const dayUp = withData.reduce((a, s) => a + (s.day.uptime == null ? 0 : s.day.uptime * s.day.checks / 100), 0);
  const avgs = withData.map(s => s.day.avg_ms).filter(v => v != null);
  const avg = avgs.length ? Math.round(avgs.reduce((a, b) => a + b, 0) / avgs.length) : null;
  const latest = withData.map(s => s.last.checked_at).sort().pop();
  const fk = quiet ? focusKey(main) : null;

  let headline;
  if (!withData.length) headline = `No checks recorded yet`;
  else if (down.length) headline = `<span class="bad">${down.length} ${down.length === 1 ? "website is" : "websites are"} down</span>`;
  else if (slow.length) headline = `All up, <span class="warn">${slow.length} need${slow.length === 1 ? "s" : ""} attention</span>`;
  else headline = `<span class="ok">All systems online</span>`;

  const rows = list.map((s, i) => `
    <a class="board-row" data-t="${s.table}" href="#/site/${s.table}" style="--i:${i}" aria-label="${esc(s.name)}: ${STATE_LABEL[s.state]}. Open site page">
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
          <p class="lede">${withData.length ? `${up} of ${list.length} websites passing · last check ${latest ? `${hhmm(latest)} (${ago(latest)})` : "—"}` : `Run any *_monitor.py script and its results appear here.`}</p></div>
        <div class="btn-row"><button type="button" class="btn gold" id="testAll">Test all websites</button>${down.slice(0, 3).map(x => `<button type="button" class="btn why-btn" data-why="${x.table}" aria-label="Find out why ${esc(x.name)} is down">${down.length > 1 ? `Why is ${esc(x.name)} down?` : "Find out why"}</button>`).join("")}</div>
      </header>
      <div id="manualBanner" aria-live="polite"></div>
      ${S.overview.db_exists ? "" : `<div class="notice"><b>monitor.db not found.</b> It's created automatically the first time a monitor script runs.</div>`}
      <section class="plates" aria-label="Summary">
        <div class="plate ${down.length ? "r-bad" : slow.length ? "r-warn" : withData.length ? "r-ok" : ""}" style="--i:0"><span>Online now</span><b>${up}<small>/ ${list.length}</small></b><em>${down.length + slow.length ? `${down.length + slow.length} ${down.length + slow.length === 1 ? "site needs" : "sites need"} attention` : "Nothing needs attention"}</em></div>
        <div class="plate ${dayChecks ? riskUp(100 * dayUp / dayChecks) : ""}" style="--i:1"><span>Uptime, last 24 h</span><b>${dayChecks ? fmtPct(100 * dayUp / dayChecks) : "—"}<small>${dayChecks ? "%" : ""}</small></b><em>${dayChecks ? `${dayChecks.toLocaleString("en-IN")} ${dayChecks === 1 ? "check" : "checks"} across all sites · scheduled and manual` : "No checks yet"}</em></div>
        <div class="plate ${riskMs(avg, S.overview.slow_ms)}" style="--i:2"><span>Average response</span><b>${fmtMs(avg)}<small>${avg != null ? "ms" : ""}</small></b><em>Mean of each site's 24 h average</em></div>
        <div class="plate ${down.length ? "alert r-bad" : "r-ok"}" style="--i:3"><span>Down right now</span><b>${down.length}</b><em>${down.length ? esc(down.map(s => s.name).join(", ")) : "No open outages"}</em></div>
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
  try { if (!S.overview) await loadOverview(); } catch (e) { setLive(false, "Press Refresh to retry"); main.innerHTML = errorBox(e); return; }
  const list = sites();
  let idx = list.findIndex(s => s.table === table);
  if (idx < 0) { idx = S.siteIndex; history.replaceState(null, "", `#/site/${list[idx].table}`); }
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
  slide.innerHTML = siteSkeleton(s);
  if (dirn) {
    slide.style.transition = "none"; slide.classList.remove("out-l", "out-r"); slide.classList.add(dirn > 0 ? "out-r" : "out-l");
    void slide.offsetWidth; slide.style.transition = ""; slide.classList.remove("out-l", "out-r");
  }
  await renderSite(s);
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
    <div class="plates" style="margin-top:20px">${'<div class="skel" style="height:112px"></div>'.repeat(5)}</div>
    <div class="skel" style="height:360px;margin-top:20px"></div>`;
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
  let d;
  try { d = await api(`/api/site/${s.table}?range=${S.range}`); setLive(true, `Updated ${hhmm(d.generated_at)} · every 60 s`); }
  catch (e) { setLive(false, "Retrying in 60 s"); if (!quiet) slide.innerHTML = errorBox(e); return; }
  if (sites()[S.siteIndex].table !== s.table) return; // user already moved on
  const k = d.kpi || {}, last = d.last;
  const checkText = s.check === "login"
    ? "Homepage must return HTTP 200 and the login API must reject an unregistered email with the expected message."
    : "Homepage must return HTTP 200 and contain the site's expected text.";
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
        <p class="lede" style="font-size:14px;max-width:70ch">${checkText}</p>
      </div>
      <div class="hero-side">${siteSwitch()}${chip(effState(s), "xl")}
        <small>${last ? `Last check ${dayTime(last.checked_at)} (${ago(last.checked_at)}) · ${last.source}` : "No checks recorded yet"}</small>
        <small class="heroMan" id="heroMan"></small>
        ${last && last.error ? `<small class="lasterr" style="max-width:34ch">${esc(last.error)}</small>` : ""}</div>
    </section>

    <section class="panel" style="margin-top:20px" aria-label="Latest result">
      <div class="panel-head"><div><h3>Latest check</h3><p>The two tests run on every check${last ? ` · ${dayTime(last.checked_at)} (${ago(last.checked_at)})` : ""}</p></div></div>
      ${last ? `<dl class="mt-facts">
        <div><dt>Test 1 · Homepage</dt><dd>${last.homepage_ok == null ? "—" : `${last.homepage_ok ? "Pass" : "Fail"} · HTTP ${last.http_code ?? "—"} ${esc(last.http_reason || "")} · ${fmtMs(last.response_ms)} ms`}</dd></div>
        <div><dt>Test 2 · ${s.check === "login" ? "Login check" : "Page content check"}</dt><dd>${last.check2_ok == null ? "—" : `${last.check2_ok ? "Pass" : "Fail"} · ${esc(check2Text(last))}${last.check2_ms != null ? ` · ${fmtMs(last.check2_ms)} ms` : ""}`}</dd></div>
      </dl>` : `<p class="dim">No checks recorded yet.</p>`}
    </section>

    <section class="panel manual" id="manual" style="margin-top:20px" aria-label="Manual test"></section>
    <section class="panel diag" id="diag" style="margin-top:20px" aria-label="Why the website is down" hidden></section>

    <section class="plates" style="margin-top:20px" aria-label="Key figures">
      <div class="plate ${riskUp(k.day && k.day.uptime)}"><span>Uptime 24 h</span><b>${fmtPct(k.day && k.day.uptime)}<small>${k.day && k.day.uptime != null ? "%" : ""}</small></b><em>${checksText(k.day ? k.day.checks : 0)}</em></div>
      <div class="plate ${riskUp(k.week && k.week.uptime)}"><span>Uptime 7 days</span><b>${fmtPct(k.week && k.week.uptime)}<small>${k.week && k.week.uptime != null ? "%" : ""}</small></b><em>${checksText(k.week ? k.week.checks : 0)}</em></div>
      <div class="plate ${riskUp(k.month && k.month.uptime)}"><span>Uptime 30 days</span><b>${fmtPct(k.month && k.month.uptime)}<small>${k.month && k.month.uptime != null ? "%" : ""}</small></b><em>${checksText(k.month ? k.month.checks : 0)}</em></div>
      <div class="plate ${riskMs(k.avg_ms, d.slow_ms)}"><span>Avg response</span><b>${fmtMs(k.avg_ms)}<small>${k.avg_ms != null ? "ms" : ""}</small></b><em>In the selected range</em></div>
      <div class="plate ${riskMs(k.p95_ms, d.slow_ms)}"><span>Slowest 5 %</span><b>${fmtMs(k.p95_ms)}<small>${k.p95_ms != null ? "ms" : ""}</small></b><em>95th percentile response</em></div>
    </section>

    <section class="panel" style="margin-top:20px">
      <div class="panel-head">
        <div><h3>Response time</h3><p>${k.range_checks || 0} checks in range · red bands are outages</p></div>
        <div class="seg" role="group" aria-label="Time range">${ranges.map(([v, l]) => `<button type="button" data-range="${v}" aria-pressed="${S.range === v}">${l}</button>`).join("")}</div>
      </div>
      <div class="chart" id="chart"></div>
    </section>

    <section class="panel" style="margin-top:20px">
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
      <defs><linearGradient id="goldFill" x1="0" x2="0" y1="0" y2="1"><stop offset="0" style="stop-color:var(--gold)" stop-opacity=".28"/><stop offset="1" style="stop-color:var(--gold)" stop-opacity="0"/></linearGradient></defs>
      <g class="grid">${ticks.map(v => `<line x1="${L}" x2="${W - R}" y1="${y(v)}" y2="${y(v)}"/>`).join("")}</g>
      ${bands}
      <path class="area" d="${area}"/><path class="line" d="${line}" vector-effect="non-scaling-stroke"/>
      ${nearLimit ? `<line class="thr" x1="${L}" x2="${W - R}" y1="${y(slowMs)}" y2="${y(slowMs)}" vector-effect="non-scaling-stroke"/>
      <text class="thr-label" x="${W - R}" y="${y(slowMs) - 6}" text-anchor="end">attention ≥ ${fmtMs(slowMs)} ms</text>` : ""}
      ${dots}
      <g class="axis">${ticks.map(v => `<text x="${L - 8}" y="${y(v) + 4}" text-anchor="end">${v >= 1000 ? (v / 1000).toFixed(1) + "s" : v}</text>`).join("")}
        ${xt.map((t, i) => `<text x="${x(t)}" y="${H - 8}" text-anchor="${i === 0 ? "start" : i === 4 ? "end" : "middle"}">${xfmt(t)}</text>`).join("")}</g>
      <line class="cross" id="cross" y1="${T}" y2="${H - B}" style="display:none" vector-effect="non-scaling-stroke"/>
      <circle id="cdot" r="5" fill="#f4f1e6" stroke="#062419" stroke-width="2" style="display:none"/>
    </svg><div class="tip" id="tip"></div>`;
  const svg = el.querySelector("svg"), tip = el.querySelector("#tip"), cross = el.querySelector("#cross"), cdot = el.querySelector("#cdot");
  svg.addEventListener("pointermove", e => {
    const r = svg.getBoundingClientRect(), px = (e.clientX - r.left) / r.width * W;
    let best = 0; ts.forEach((t, i) => { if (Math.abs(x(t) - px) < Math.abs(x(ts[best]) - px)) best = i; });
    const p = pts[best], cx = x(ts[best]), cy = p.ms != null && p.s !== "down" ? y(p.ms) : H - B;
    cross.setAttribute("x1", cx); cross.setAttribute("x2", cx); cross.style.display = ""; cdot.setAttribute("cx", cx); cdot.setAttribute("cy", cy); cdot.style.display = "";
    tip.innerHTML = `<b>${p.s === "down" ? "Down" : fmtMs(p.ms) + " ms"}</b>${dayTime(p.t)} · ${STATE_LABEL[p.s]}`;
    tip.style.left = `${cx / W * r.width}px`; tip.style.top = `${cy / H * r.height}px`; tip.style.opacity = 1;
  });
  svg.addEventListener("pointerleave", () => { tip.style.opacity = 0; cross.style.display = "none"; cdot.style.display = "none"; });
}

/* ---------- 3. data explorer ---------- */
async function showData(table) {
  try { if (!S.overview) await loadOverview(); } catch (e) { setLive(false, "Press Refresh to retry"); main.innerHTML = errorBox(e); return; }
  const list = sites();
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
  if (!box.querySelector("table")) box.innerHTML = `<div class="skel" style="height:420px"></div>`;
  let d;
  try { d = await api(`/api/rows/${f.table}?${qs}`); } catch (e) { box.innerHTML = errorBox(e); return; }
  const cols = [["id", "#"], ["checked_at", "Checked at"], ["status", "Status"], ["http_code", "HTTP"], ["response_ms", "Response"], ["check2_ok", "Second check"], [null, "Check detail"], [null, "Error"], ["email_status", "Email"]];
  const th = ([k, l]) => k ? `<th><button type="button" data-sort="${k}" ${f.sort === k ? "data-active" : ""} aria-label="Sort by ${l}">${l}${icon("sort")}</button></th>` : `<th>${l}</th>`;
  const csv = `/api/rows/${f.table}.csv?${new URLSearchParams({ status: f.status, source: f.source, from: f.from, to: f.to, q: f.q, sort: f.sort, dir: f.dir })}`;
  box.innerHTML = `
    <div class="panel-head">
      <div style="display:flex;gap:14px;align-items:center">${logo(s)}<div><h3>${esc(s.name)}</h3><p>${d.total.toLocaleString("en-IN")} matching ${d.total === 1 ? "row" : "rows"} · table <code>${esc(f.table)}</code></p></div></div>
      <a class="btn gold" href="${csv}">${icon("down")}Download CSV</a>
    </div>
    <form class="toolbar" id="filters">
      <label class="field">Status<select name="status"><option value="">All</option><option value="ONLINE" ${f.status === "ONLINE" ? "selected" : ""}>Online</option><option value="OFFLINE" ${f.status === "OFFLINE" ? "selected" : ""}>Down</option></select></label>
      <label class="field">Source<select name="source"><option value="">All</option><option value="scheduled" ${f.source === "scheduled" ? "selected" : ""}>Scheduled</option><option value="manual" ${f.source === "manual" ? "selected" : ""}>Manual tests</option></select></label>
      <label class="field">From<input type="date" name="from" value="${esc(f.from)}"></label>
      <label class="field">To<input type="date" name="to" value="${esc(f.to)}"></label>
      <label class="field" style="flex:1;min-width:180px">Search errors<input type="search" name="q" value="${esc(f.q)}" placeholder="e.g. Timeout, 502, SSL"></label>
      <label class="field">Rows<select name="size">${[25, 50, 100].map(n => `<option ${f.size == n ? "selected" : ""}>${n}</option>`).join("")}</select></label>
      <button class="btn" type="button" id="clear">Clear filters</button>
    </form>
    ${d.rows.length ? `<div class="table-wrap"><table>
      <thead><tr>${cols.map(th).join("")}</tr></thead>
      <tbody>${d.rows.map(r => `<tr>
        <td class="dim">${r.source === "manual" ? "M" : ""}${r.id}</td><td style="white-space:nowrap">${esc(r.checked_at)}${r.source === "manual" ? '<small class="src">Manual test</small>' : ""}</td><td>${chip(r.state)}</td>
        <td>${r.http_code ?? "—"} <span class="dim">${esc(r.http_reason || "")}</span></td><td style="white-space:nowrap">${fmtMs(r.response_ms)} ms</td>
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
  let deb; form.q.addEventListener("input", () => { clearTimeout(deb); deb = setTimeout(apply, 400); });
  function apply() { Object.assign(f, { status: form.status.value, source: form.source.value, from: form.from.value, to: form.to.value, q: form.q.value, size: +form.size.value, page: 1 }); loadRows(); }
  box.querySelector("#clear").onclick = () => { Object.assign(f, { status: "", source: "", from: "", to: "", q: "", page: 1 }); loadRows(); };
  box.querySelectorAll("[data-sort]").forEach(b => b.onclick = () => { const k = b.dataset.sort; f.dir = f.sort === k && f.dir === "desc" ? "asc" : "desc"; f.sort = k; f.page = 1; loadRows(); });
  box.querySelectorAll("[data-page]").forEach(b => b.onclick = () => { f.page = +b.dataset.page; loadRows(); });
}

route();

/* ---------- light / dark switch (remembered in this browser) ---------- */
(function () {
  const btn = document.getElementById("themeToggle"), root = document.documentElement;
  const sync = () => { const l = root.dataset.theme === "light"; btn.setAttribute("aria-pressed", l); btn.setAttribute("aria-checked", !l); btn.setAttribute("aria-label", `Switch to ${l ? "dark" : "light"} theme`); };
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
   cards below update by themselves. They never touch the uptime figures or send an email. */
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
  const r = await fetch("/api/manual/run", { method: "POST", headers: { "Content-Type": "application/json", "X-Zembo": "1" }, body: JSON.stringify(body) });
  const d = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(d.error || `Server answered ${r.status}`);
  return d;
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
    <div class="btn-row"><button type="button" class="btn gold" id="runTest" ${busy ? "disabled" : ""}>${busy ? "Test in progress…" : "Run test now"}</button>${s.state === "down" ? diagButtonHTML(s.table) : ""}</div></div>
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
  const m = runsFor(s.table)[0];
  if (!m || isActive(m) || !(m.status === "failed" || m.status === "error")) return null;
  const at = parseT(m.finished_at || m.requested_at);
  return !s.last || at > parseT(s.last.checked_at) ? m : null;
}
function statusCell(s) {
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
  btn.disabled = anyActive; btn.textContent = anyActive ? "Testing…" : "Test all websites";
  const b = S.batch;
  if (!b) { box.innerHTML = ""; return; }
  if (b.error) { box.innerHTML = `<div class="notice"><b>Couldn't start the test.</b> ${esc(b.error)}</div>`; return; }
  const runs = [...b.ids].map(id => S.runs.get(id)).filter(Boolean);
  const done = runs.filter(r => !isActive(r));
  if (done.length < runs.length) {
    const pct = Math.round(100 * done.length / runs.length);
    box.innerHTML = `<div class="mt-banner" role="status">${spin("lg")}<div><b>Test in progress</b><span>${runs.length === 1 ? `Checking ${esc(runs[0].site_name)}…` : `${done.length} of ${runs.length} websites finished`}</span><div class="bar"><i style="width:${pct}%"></i></div></div></div>`;
    return;
  }
  const bad = done.filter(r => r.status !== "passed");
  if (done.length === 1) {
    const r = done[0], good = r.status === "passed";
    const detail = good ? `HTTP ${r.http_code ?? "—"} · ${fmtMs(r.response_ms)} ms` : esc(r.error || (RUN_LABEL[r.status] || r.status));
    box.innerHTML = `<div class="mt-banner ${good ? "good" : "bad"}" role="status"><div><b>${esc(r.site_name)} ${good ? "passed" : r.status === "failed" ? "failed" : "could not be tested"}</b>
      <span>${detail} · <a href="#/site/${r.site}">open site page</a> · manual results are kept separately and don't change uptime</span></div>
      <button type="button" class="btn" id="dismissBatch">Dismiss</button></div>`;
    document.getElementById("dismissBatch").onclick = () => { S.batch = null; paintOverviewManual(); };
    return;
  }
  box.innerHTML = `<div class="mt-banner ${bad.length ? "bad" : "good"}" role="status"><div><b>${bad.length ? `${bad.length} of ${done.length} websites need attention` : `All ${done.length} websites passed the manual test`}</b>
    <span>${done.filter(r => r.status === "passed").length} passed${bad.length ? ` · ${bad.map(r => `${esc(r.site_name)} (${RUN_LABEL[r.status].toLowerCase()})`).join(", ")}` : ""} · manual results are kept separately and don't change uptime</span></div>
    <button type="button" class="btn" id="dismissBatch">Dismiss</button></div>`;
  document.getElementById("dismissBatch").onclick = () => { S.batch = null; paintOverviewManual(); };
}

/* live connection: runs finishing, and new scheduled (cron) results */
let refreshTimer = null;
function scheduleRefresh() {
  clearTimeout(refreshTimer);
  refreshTimer = setTimeout(async () => {
    const page = location.hash.split("/")[1];
    try {
      if (page === "site") { const s = sites()[S.siteIndex]; if (s) renderSite(s, true); }
      else if (page !== "data") { await loadOverview(); renderOverview(true); }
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
  const es = new EventSource("/api/events");
  es.addEventListener("hello", () => { S.liveOk = true; syncRuns(document.getElementById("manual") ? sites()[S.siteIndex]?.table : null); });
  es.addEventListener("run", e => onRun(JSON.parse(e.data).run));
  es.addEventListener("checks", scheduleRefresh);
  es.onerror = () => { S.liveOk = false; }; // the browser reconnects by itself
}
/* every second: tick the timers, and if the live stream is down keep polling while a test runs */
setInterval(() => {
  document.querySelectorAll(".elapsed[data-run]").forEach(el => { const r = S.runs.get(+el.dataset.run); if (r) el.textContent = `${secs(r)}s`; });
}, 1000);
setInterval(() => { if (!S.liveOk && [...S.runs.values()].some(isActive)) syncRuns(); }, 3000);
connectLive();
syncRuns();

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
