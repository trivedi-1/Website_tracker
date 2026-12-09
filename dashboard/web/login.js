"use strict";
const $ = (s) => document.querySelector(s);

$("#eye").onclick = () => {
  const p = $("#p"), show = p.type === "password";
  p.type = show ? "text" : "password";
  $("#eye").setAttribute("aria-label", show ? "Hide password" : "Show password");
};
$("#tt").onclick = () => {
  const t = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = t;
  localStorage.setItem("theme", t);
};

function fail(msg) {
  $("#err").textContent = msg;
  const c = $("#card");
  c.classList.remove("shake"); void c.offsetWidth; c.classList.add("shake");
  $("#p").select();
}

$("#f").addEventListener("submit", async (e) => {
  e.preventDefault();
  const go = $("#go");
  go.disabled = true; go.classList.add("busy"); $("#lbl").textContent = "Signing in…"; $("#err").textContent = "";
  try {
    const r = await fetch("/login", {
      method: "POST",
      headers: { "Content-Type": "application/json", "X-Zembo": "1" },
      body: JSON.stringify({ username: $("#u").value, password: $("#p").value, remember: $("#remember").checked }),
    });
    if (r.ok) {
      $("#lbl").textContent = "Welcome ✓";
      localStorage.setItem("theme", "light");  // the dashboard always opens in the light theme after sign-in
      location.replace("/");
      return;
    }
    const d = await r.json().catch(() => ({}));
    fail(r.status === 429 ? (d.error || "Too many attempts. Try again in a few minutes.")
                          : "Incorrect username or password.");
  } catch (_) {
    fail("Can't reach the server. Check your connection.");
  }
  go.disabled = false; go.classList.remove("busy"); $("#lbl").textContent = "Sign in";
});
