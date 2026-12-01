// Applies the stored theme and language before the first paint, so a dark page never
// flashes light. Kept as a file, not inline, because the CSP allows scripts from 'self' only.
(function () {
  try {
    var theme = localStorage.getItem("work.theme");
    if (theme === "light" || theme === "dark") {
      document.documentElement.setAttribute("data-theme", theme);
    }
    var locale = localStorage.getItem("work.locale");
    if (locale === "de" || locale === "en") {
      document.documentElement.lang = locale;
    }
  } catch (e) {
    /* storage blocked: follow the system */
  }
})();
