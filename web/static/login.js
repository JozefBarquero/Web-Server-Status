/* Login page: language switch and server-rendered error handling. */
"use strict";

(function () {
  function start() {
    if (!window.SM_I18N) return;
    const i18n = window.SM_I18N;
    i18n.setLanguage(i18n.getLanguage(), false);
    i18n.initLanguageSwitches((lang) => {
      const field = document.getElementById("login-lang");
      if (field) field.value = lang;
      document.title = `${i18n.t("login.title")} · Server Monitor`;
    });
    i18n.applyTranslations();
    document.title = `${i18n.t("login.title")} · Server Monitor`;
    const field = document.getElementById("login-lang");
    if (field) field.value = i18n.getLanguage();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", start);
  } else {
    start();
  }
})();
