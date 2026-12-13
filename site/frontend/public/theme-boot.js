// Apply the theme before the first paint so dark mode never flashes light. A classic
// (non-module) self-hosted file keeps the strict CSP without an inline script.
(function () {
  try {
    var saved = localStorage.getItem("tybee:theme");
    var systemDark = window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches;
    var dark = saved === "dark" || (saved !== "light" && systemDark);
    var root = document.documentElement;
    if (dark) root.dataset.theme = "dark";
    root.style.colorScheme = dark ? "dark" : "light";
    var color = dark ? "#0b0f19" : "#f5f7fb";
    var meta = document.querySelector('meta[name="theme-color"]');
    if (meta) meta.setAttribute("content", color);
    var scheme = document.querySelector('meta[name="color-scheme"]');
    if (scheme) scheme.setAttribute("content", dark ? "dark" : "light");
  } catch (e) {}
})();
