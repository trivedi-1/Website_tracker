"use strict";
const $ = (s) => document.querySelector(s);
const root = document.documentElement;

// show / hide the password
$("#eye").onclick = () => {
  const p = $("#p"), show = p.type === "password";
  p.type = show ? "text" : "password";
  $("#eye").classList.toggle("shown", show);
  $("#eye").setAttribute("aria-label", show ? "Hide password" : "Show password");
};

// Light / Dark control
const syncTheme = () => $("#tt").setAttribute("aria-pressed", root.dataset.theme === "dark" ? "true" : "false");
$("#tt").onclick = () => {
  const t = root.dataset.theme === "dark" ? "light" : "dark";
  root.dataset.theme = t;
  localStorage.setItem("theme", t);
  syncTheme();
};
syncTheme();

// the red message under the button slides open and shut
function say(msg) {
  $("#err").textContent = msg;
  $("#errwrap").classList.toggle("on", !!msg);
}
// shake the fields, show the message, put the cursor where the person should type next
function fail(msg, el) {
  say(msg);
  const g = $("#group");
  g.classList.remove("shake"); void g.offsetWidth; g.classList.add("shake");
  el.focus();
  if (el.select) el.select();
}

// typing again clears the message
$("#f").addEventListener("input", () => { if ($("#err").textContent) say(""); });

$("#f").addEventListener("submit", async (e) => {
  e.preventDefault();
  const u = $("#u"), p = $("#p"), go = $("#go");
  if (!u.value.trim() || !p.value) {
    return fail(!u.value.trim() ? "Enter your username." : "Enter your password.", !u.value.trim() ? u : p);
  }
  go.disabled = true; go.classList.add("busy"); $("#lbl").textContent = "Signing in…"; say("");
  try {
    const r = await fetch("/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Zembo": "1" },
      body: JSON.stringify({ username: u.value, password: p.value, remember: $("#remember").checked }),
    });
    if (r.ok) {
      $("#lbl").textContent = "Welcome ✓";
      localStorage.setItem("theme", "light");  // the dashboard always opens in the light theme after sign-in
      location.replace("/");
      return;
    }
    const d = await r.json().catch(() => ({}));
    fail(r.status === 429 ? (d.error || "Too many attempts. Try again in a few minutes.")
                          : "Incorrect username or password.", p);
  } catch (_) {
    fail("Can't reach the server. Check your connection.", p);
  }
  go.disabled = false; go.classList.remove("busy"); $("#lbl").textContent = "Sign in";
});
