/* Runs first, before the page is drawn, so the saved light/dark choice (and the closed side menu) show
   from the first frame. It is a file, not an inline script, so the page's security policy can forbid
   every inline script. Shared by the sign-in page and the dashboard. */
try {
  document.documentElement.dataset.theme = localStorage.getItem("theme") || "light";
  if (localStorage.getItem("rail") === "closed") document.documentElement.classList.add("rail-closed");
} catch (e) { document.documentElement.dataset.theme = "light"; }
