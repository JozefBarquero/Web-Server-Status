/* Apply the saved theme before first paint and wire optional toggles. */
"use strict";

(function () {
  const THEME_KEY = "server-monitor-theme";

  function storedTheme() {
    try {
      const value = localStorage.getItem(THEME_KEY);
      return value === "light" || value === "dark" ? value : null;
    } catch (error) {
      return null;
    }
  }

  function effectiveTheme() {
    const attr = document.documentElement.dataset.theme;
    if (attr === "light" || attr === "dark") return attr;
    return window.matchMedia("(prefers-color-scheme: light)").matches
      ? "light" : "dark";
  }

  function apply(theme) {
    if (theme === "light" || theme === "dark") {
      document.documentElement.dataset.theme = theme;
    } else {
      document.documentElement.removeAttribute("data-theme");
    }
  }

  function toggle() {
    const next = effectiveTheme() === "dark" ? "light" : "dark";
    apply(next);
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch (error) {
      /* storage is optional */
    }
    updateLabels();
  }

  function label() {
    const i18n = window.SM_I18N;
    const dark = effectiveTheme() === "dark";
    if (i18n) return i18n.t(dark ? "a11y.themeToLight" : "a11y.themeToDark");
    return dark ? "Cambiar a tema claro" : "Cambiar a tema oscuro";
  }

  function updateLabels() {
    Array.from(document.querySelectorAll("[data-theme-toggle]")).forEach((node) => {
      node.setAttribute("aria-label", label());
      node.setAttribute("title", label());
    });
  }

  apply(storedTheme());
  window.SM_THEME = { apply, toggle, effectiveTheme, updateLabels, THEME_KEY };

  document.addEventListener("DOMContentLoaded", () => {
    Array.from(document.querySelectorAll("[data-theme-toggle]")).forEach((node) => {
      node.addEventListener("click", toggle);
    });
    updateLabels();
    const query = window.matchMedia("(prefers-color-scheme: light)");
    if (typeof query.addEventListener === "function") {
      query.addEventListener("change", updateLabels);
    }
  });
})();
