/* Shared UI translations and language plumbing. */
"use strict";

(function () {
  const LANG_KEY = "server-monitor-lang";
  const THEME_KEY = "server-monitor-theme";
  const LANG_MAX_AGE = 31536000;

  const I18N = {
    es: {
      "status.connecting": "Conectando…",
      "status.live": "En vivo",
      "status.auth": "Autenticación requerida",
      "status.error": "Error de conexión",
      "meta.updated": "actualizado hace {n} s",
      "meta.updatedMin": "actualizado hace {n} min",
      "meta.uptime": "Tiempo activo",
      "section.vitals": "Vitales",
      "metric.cpu": "CPU",
      "metric.ram": "RAM",
      "metric.load": "Carga",
      "metric.tempMax": "Temp. máx.",
      "section.storage": "Almacenamiento",
      "section.temps": "Temperaturas",
      "section.network": "Red",
      "section.processes": "Procesos",
      "section.history": "Historial",
      "section.logs": "Registros",
      "section.battery": "Batería",
      "section.smart": "Salud SMART",
      "section.system": "Información del sistema",
      "storage.mount": "{n} montaje",
      "storage.mounts": "{n} montajes",
      "temps.one": "{n} sensor",
      "temps.count": "{n} sensores",
      "temp.empty": "Sin sensores detectados.",
      "table.pid": "PID",
      "table.name": "Nombre",
      "table.cpu": "CPU",
      "table.mem": "MEM",
      "logs.source": "Fuente de registros",
      "logs.system": "Sistema",
      "logs.alerts": "Alertas",
      "logs.access": "Acceso",
      "logs.temp": "Temperatura",
      "logs.empty": "Aún no hay registros.",
      "logs.error": "No se pudieron cargar los registros.",
      "battery.plugged": "Enchufado",
      "battery.onBattery": "Con batería",
      "smart.passed": "Correcto",
      "smart.failed": "Fallo",
      "smart.unknown": "No disponible",
      "system.os": "SO",
      "system.kernel": "Kernel",
      "system.cpu": "CPU",
      "system.arch": "Arquitectura",
      "action.retry": "Reintentar",
      "action.cancel": "Cancelar",
      "action.save": "Guardar",
      "a11y.language": "Idioma",
      "a11y.themeToLight": "Cambiar a tema claro",
      "a11y.themeToDark": "Cambiar a tema oscuro",
      "a11y.historyRange": "Ventana de tiempo",
      "a11y.refreshHistory": "Actualizar historial",
      "a11y.refreshLogs": "Actualizar registros",
      "a11y.historyChart": "Gráfico de temperatura",
      "a11y.logout": "Cerrar sesión",
      "a11y.changePassword": "Cambiar mi contraseña",
      "chart.empty": "Aún no hay datos",
      "error.connection": "No se pudo contactar con el servidor.",
      "error.auth": "Autenticación requerida para ver el panel.",
      "error.logout": "No se pudo cerrar la sesión. Recarga la página e inténtalo de nuevo.",
      "proc.empty": "Sin datos de procesos.",
      "account.changePassword": "Cambiar mi contraseña",
      "account.changePasswordHint": "Se cerrarán tus otras sesiones.",
      "account.currentPassword": "Contraseña actual",
      "account.newPassword": "Nueva contraseña",
      "account.saved": "Contraseña actualizada. Vuelve a iniciar sesión.",
      "account.error": "No se pudo cambiar la contraseña.",
      "account.required": "Debes cambiar tu contraseña antes de continuar.",
      "account.errorCurrent": "La contraseña actual no es correcta.",
      "account.errorRate": "Demasiados intentos. Espera antes de volver a probar.",
      "roles.admin": "Administrador",
      "roles.viewer": "Viewer",
      "roles.guest": "Invitado",
      "nav.admin": "Administración",
      "demo.title": "MODO DEMOSTRACIÓN.",
      "demo.body": "Estás viendo datos ficticios de un servidor simulado. Ninguna métrica, nombre, proceso o registro corresponde al servidor real.",
      "login.title": "Acceso al panel",
      "login.heading": "Acceso al panel",
      "login.username": "Usuario",
      "login.password": "Contraseña",
      "login.submit": "Entrar",
      "login.foot": "El acceso está limitado a usuarios autorizados. Los intentos fallidos se registran y se limitan automáticamente.",
      "login.guestTitle": "¿Quieres conocer el proyecto?",
      "login.guestBody": "Ingresa con el usuario y contraseña de demostración:",
      "login.noscript": "Activa JavaScript para usar el formulario de acceso.",
      "admin.title": "Administración",
      "admin.heading": "Administración",
      "admin.back": "Volver al panel",
      "admin.users": "Usuarios",
      "admin.usersMeta": "Administradores y lectores",
      "admin.user": "Usuario",
      "admin.name": "Nombre",
      "admin.displayName": "Nombre visible",
      "admin.role": "Rol",
      "admin.active": "Activo",
      "common.yes": "Sí",
      "common.no": "No",
      "admin.lastLogin": "Último acceso",
      "admin.actions": "Acciones",
      "admin.loading": "Cargando…",
      "admin.createUser": "Crear usuario",
      "admin.initialPassword": "Contraseña inicial",
      "admin.mustChangeOnFirst": "Pedir cambio de contraseña en el primer acceso",
      "admin.tokens": "Tokens de API",
      "admin.tokensMeta": "Para Prometheus y automatizaciones",
      "admin.prefix": "Prefijo",
      "admin.created": "Creado",
      "admin.expires": "Expira",
      "admin.createToken": "Crear token",
      "admin.tokenHint": "El valor completo se muestra una sola vez. Un token hereda el rol de su usuario.",
      "admin.expiryDays": "Caducidad en días (opcional)",
      "admin.noExpiry": "Sin caducidad",
      "admin.tokenCreated": "Token creado. Guárdalo en un lugar seguro:",
      "admin.copy": "Copiar",
      "admin.settings": "Parámetros y alertas",
      "admin.thresholds": "Umbrales",
      "admin.thresholdHint": "Los cambios de umbral se agrupan en un solo mensaje por severidad. Usa «Prueba rápida» para comprobar los canales.",
      "admin.warn": "Aviso (°C)",
      "admin.crit": "Crítico (°C)",
      "admin.emergency": "Emergencia (°C)",
      "admin.cooldown": "Enfriamiento (s)",
      "admin.recovery": "Margen de recuperación (°C)",
      "admin.confirmSamples": "Muestras para confirmar",
      "admin.quiet": "Horas silenciosas",
      "admin.channels": "Canales de notificación",
      "admin.secrets": "Secretos de entrega",
      "admin.secretsHint": "Los valores actuales nunca se muestran. Escribe uno nuevo para reemplazarlo o marca «borrar» para volver al valor de configuración.",
      "admin.telegramToken": "Token de Telegram",
      "admin.telegramChat": "Chat ID de Telegram",
      "admin.ntfyTopic": "Topic de ntfy",
      "admin.ntfyServer": "Servidor de ntfy",
      "admin.discordWebhook": "Webhook de Discord",
      "admin.newSecret": "Nuevo valor",
      "admin.clearOverride": "Borrar override",
      "admin.testHint": "La prueba usa la configuración guardada. Si has cambiado algo, guarda antes.",
      "admin.quickTest": "Prueba rápida",
      "admin.saveApply": "Guardar y aplicar",
      "admin.resetOverrides": "Restablecer overrides",
      "admin.editUser": "Editar usuario",
      "admin.userLabel": "Usuario:",
      "admin.accountActive": "Cuenta activa",
      "admin.resetPassword": "Restablecer contraseña",
      "admin.newPassword": "Nueva contraseña",
      "admin.mustChangeNext": "Pedir cambio en el próximo acceso",
      "admin.update": "Actualizar",
      "admin.noscript": "La administración requiere JavaScript.",
      "admin.noUsers": "No hay usuarios.",
      "admin.system": "sistema",
      "admin.edit": "Editar",
      "admin.password": "Contraseña",
      "admin.delete": "Eliminar",
      "admin.userUpdated": "Usuario actualizado.",
      "admin.userCreated": "Usuario creado.",
      "admin.passwordUpdated": "Contraseña actualizada; sesiones del usuario revocadas.",
      "admin.confirmDelete": "¿Eliminar definitivamente a «{user}»?",
      "admin.userDeleted": "Usuario eliminado.",
      "admin.noTokens": "No hay tokens.",
      "admin.never": "nunca",
      "admin.revoke": "Revocar",
      "admin.revoked": "revocado",
      "admin.chooseUserAndName": "Elige un usuario y un nombre.",
      "admin.tokenCreatedShort": "Token creado. Cópialo ahora: no se volverá a mostrar.",
      "admin.confirmRevoke": "¿Revocar el token «{name}»?",
      "admin.tokenRevoked": "Token revocado.",
      "admin.configuredOverride": "configurado (override)",
      "admin.configured": "configurado",
      "admin.notConfigured": "sin configurar",
      "admin.overrides": "Valores con override: {keys}",
      "admin.noOverrides": "Sin overrides: se usan los valores de configuración.",
      "admin.settingsSaved": "Configuración guardada y aplicada.",
      "admin.confirmReset": "¿Restablecer todos los overrides guardados?",
      "admin.settingsReset": "Configuración restablecida.",
      "admin.sent": "enviado",
      "admin.deliveryFailed": "fallo de entrega",
      "admin.testOk": "Todo correcto: todos los canales recibieron la prueba.",
      "admin.testPartial": "La prueba no llegó a todos los canales seleccionados.",
      "admin.testing": "Probando canales…",
      "admin.testWait": "Espera unos segundos antes de volver a probar.",
      "admin.testNoChannel": "Marca al menos un canal de notificación y guarda antes de probar.",
      "admin.testError": "No se pudo ejecutar la prueba: {error}",
      "admin.tokenCopied": "Token copiado.",
      "admin.copyFailed": "No se pudo copiar; selecciónalo manualmente.",
      "admin.logoutFailed": "No se pudo cerrar la sesión. Recarga e inténtalo de nuevo.",
      "admin.toggleGuest": "Desactivar demo",
      "admin.toggleGuestOn": "Activar demo",
      "admin.guestUpdated": "Cuenta de invitado actualizada.",
      "admin.roleViewer": "Viewer (solo lectura)",
      "admin.roleAdmin": "Administrador",
      "roles.viewerLong": "Viewer (solo lectura)",
      "errors.username": "El usuario debe tener 3-32 caracteres con letras, números, «.», «_» o «-».",
      "errors.usernameTaken": "Ese nombre de usuario ya existe.",
      "errors.passwordMin": "La contraseña debe tener al menos 12 caracteres.",
      "errors.passwordMax": "La contraseña no puede superar los 256 caracteres.",
      "errors.passwordWhitespace": "La contraseña no puede empezar ni terminar con espacios.",
      "errors.passwordUsername": "La contraseña no puede ser igual al usuario.",
      "errors.passwordCommon": "La contraseña es demasiado común.",
      "errors.passwordDistinct": "La contraseña necesita al menos tres caracteres distintos.",
      "errors.displayName": "El nombre visible debe tener entre 1 y 64 caracteres imprimibles.",
      "errors.lastAdmin": "No se puede quedarse sin ningún administrador activo.",
      "errors.guestFixed": "La cuenta de invitado no se puede renombrar ni cambiar de rol.",
      "errors.forbidden": "No tienes permisos para esa acción.",
      "errors.validation": "Revisa los datos introducidos.",
      "errors.settings": "Revisa los valores de configuración.",
      "errors.invalidRequest": "La solicitud no es válida.",
      "errors.thresholds": "Los umbrales deben cumplir 0 < aviso < crítico < emergencia.",
      "errors.cooldown": "El enfriamiento debe estar entre 0 y 86400 segundos.",
      "errors.recovery": "El margen de recuperación debe estar entre 0 y 50 °C.",
      "errors.quiet": "Las horas silenciosas deben usar HH:MM-HH:MM.",
      "errors.webhook": "El webhook de Discord debe ser una URL oficial de Discord.",
      "errors.telegram": "El token o chat ID de Telegram no tiene un formato válido.",
    },
    en: {
      "status.connecting": "Connecting…",
      "status.live": "Live",
      "status.auth": "Authentication required",
      "status.error": "Connection error",
      "meta.updated": "updated {n}s ago",
      "meta.updatedMin": "updated {n}m ago",
      "meta.uptime": "Uptime",
      "section.vitals": "Vitals",
      "metric.cpu": "CPU",
      "metric.ram": "RAM",
      "metric.load": "Load",
      "metric.tempMax": "Max temp",
      "section.storage": "Storage",
      "section.temps": "Temperatures",
      "section.network": "Network",
      "section.processes": "Processes",
      "section.history": "History",
      "section.logs": "Logs",
      "section.battery": "Battery",
      "section.smart": "SMART health",
      "section.system": "System information",
      "storage.mount": "{n} mount",
      "storage.mounts": "{n} mounts",
      "temps.one": "{n} sensor",
      "temps.count": "{n} sensors",
      "temp.empty": "No sensors detected.",
      "table.pid": "PID",
      "table.name": "Name",
      "table.cpu": "CPU",
      "table.mem": "MEM",
      "logs.source": "Log source",
      "logs.system": "System",
      "logs.alerts": "Alerts",
      "logs.access": "Access",
      "logs.temp": "Temperature",
      "logs.empty": "No log lines yet.",
      "logs.error": "Unable to load logs.",
      "battery.plugged": "Plugged in",
      "battery.onBattery": "On battery",
      "smart.passed": "Passed",
      "smart.failed": "Failed",
      "smart.unknown": "Unavailable",
      "system.os": "OS",
      "system.kernel": "Kernel",
      "system.cpu": "CPU",
      "system.arch": "Architecture",
      "action.retry": "Retry",
      "action.cancel": "Cancel",
      "action.save": "Save",
      "a11y.language": "Language",
      "a11y.themeToLight": "Switch to light theme",
      "a11y.themeToDark": "Switch to dark theme",
      "a11y.historyRange": "Time window",
      "a11y.refreshHistory": "Refresh history",
      "a11y.refreshLogs": "Refresh logs",
      "a11y.historyChart": "Temperature chart",
      "a11y.logout": "Log out",
      "a11y.changePassword": "Change my password",
      "chart.empty": "No data yet",
      "error.connection": "Could not reach the server.",
      "error.auth": "Authentication required to view the dashboard.",
      "error.logout": "Could not sign out. Reload the page and try again.",
      "proc.empty": "No process data.",
      "account.changePassword": "Change my password",
      "account.changePasswordHint": "Your other sessions will be signed out.",
      "account.currentPassword": "Current password",
      "account.newPassword": "New password",
      "account.saved": "Password updated. Please sign in again.",
      "account.error": "Could not change the password.",
      "account.required": "You must change your password before continuing.",
      "account.errorCurrent": "The current password is incorrect.",
      "account.errorRate": "Too many attempts. Wait before trying again.",
      "roles.admin": "Administrator",
      "roles.viewer": "Viewer",
      "roles.guest": "Guest",
      "nav.admin": "Administration",
      "demo.title": "DEMO MODE.",
      "demo.body": "You are seeing fictional data from a simulated server. No metric, name, process or log belongs to the real server.",
      "login.title": "Sign in",
      "login.heading": "Sign in",
      "login.username": "Username",
      "login.password": "Password",
      "login.submit": "Sign in",
      "login.foot": "Access is limited to authorised users. Failed attempts are logged and rate limited automatically.",
      "login.guestTitle": "Want to explore the project?",
      "login.guestBody": "Sign in with the demo username and password:",
      "login.noscript": "Enable JavaScript to use the sign-in form.",
      "admin.title": "Administration",
      "admin.heading": "Administration",
      "admin.back": "Back to the dashboard",
      "admin.users": "Users",
      "admin.usersMeta": "Administrators and viewers",
      "admin.user": "User",
      "admin.name": "Name",
      "admin.displayName": "Display name",
      "admin.role": "Role",
      "admin.active": "Active",
      "common.yes": "Yes",
      "common.no": "No",
      "admin.lastLogin": "Last sign-in",
      "admin.actions": "Actions",
      "admin.loading": "Loading…",
      "admin.createUser": "Create user",
      "admin.initialPassword": "Initial password",
      "admin.mustChangeOnFirst": "Require a password change on first sign-in",
      "admin.tokens": "API tokens",
      "admin.tokensMeta": "For Prometheus and automation",
      "admin.prefix": "Prefix",
      "admin.created": "Created",
      "admin.expires": "Expires",
      "admin.createToken": "Create token",
      "admin.tokenHint": "The full value is shown only once. A token inherits its user's role.",
      "admin.expiryDays": "Expiry in days (optional)",
      "admin.noExpiry": "No expiry",
      "admin.tokenCreated": "Token created. Store it in a safe place:",
      "admin.copy": "Copy",
      "admin.settings": "Parameters and alerts",
      "admin.thresholds": "Thresholds",
      "admin.thresholdHint": "Threshold changes are grouped into one message per severity. Use Quick test to verify the channels.",
      "admin.warn": "Warning (°C)",
      "admin.crit": "Critical (°C)",
      "admin.emergency": "Emergency (°C)",
      "admin.cooldown": "Cooldown (s)",
      "admin.recovery": "Recovery margin (°C)",
      "admin.confirmSamples": "Samples to confirm",
      "admin.quiet": "Quiet hours",
      "admin.channels": "Notification channels",
      "admin.secrets": "Delivery secrets",
      "admin.secretsHint": "Current values are never shown. Type a new one to replace it or tick «clear» to fall back to the configuration value.",
      "admin.telegramToken": "Telegram token",
      "admin.telegramChat": "Telegram chat ID",
      "admin.ntfyTopic": "ntfy topic",
      "admin.ntfyServer": "ntfy server",
      "admin.discordWebhook": "Discord webhook",
      "admin.newSecret": "New value",
      "admin.clearOverride": "Clear override",
      "admin.testHint": "The test uses the saved configuration. If you changed something, save first.",
      "admin.quickTest": "Quick test",
      "admin.saveApply": "Save and apply",
      "admin.resetOverrides": "Reset overrides",
      "admin.editUser": "Edit user",
      "admin.userLabel": "User:",
      "admin.accountActive": "Account active",
      "admin.resetPassword": "Reset password",
      "admin.newPassword": "New password",
      "admin.mustChangeNext": "Require a change at next sign-in",
      "admin.update": "Update",
      "admin.noscript": "Administration requires JavaScript.",
      "admin.noUsers": "No users.",
      "admin.system": "system",
      "admin.edit": "Edit",
      "admin.password": "Password",
      "admin.delete": "Delete",
      "admin.userUpdated": "User updated.",
      "admin.userCreated": "User created.",
      "admin.passwordUpdated": "Password updated; the user's sessions were revoked.",
      "admin.confirmDelete": "Permanently delete «{user}»?",
      "admin.userDeleted": "User deleted.",
      "admin.noTokens": "No tokens.",
      "admin.never": "never",
      "admin.revoke": "Revoke",
      "admin.revoked": "revoked",
      "admin.chooseUserAndName": "Choose a user and a name.",
      "admin.tokenCreatedShort": "Token created. Copy it now: it will never be shown again.",
      "admin.confirmRevoke": "Revoke the token «{name}»?",
      "admin.tokenRevoked": "Token revoked.",
      "admin.configuredOverride": "configured (override)",
      "admin.configured": "configured",
      "admin.notConfigured": "not configured",
      "admin.overrides": "Overridden values: {keys}",
      "admin.noOverrides": "No overrides: configuration values are used.",
      "admin.settingsSaved": "Configuration saved and applied.",
      "admin.confirmReset": "Reset every saved override?",
      "admin.settingsReset": "Configuration reset.",
      "admin.sent": "sent",
      "admin.deliveryFailed": "delivery failed",
      "admin.testOk": "All good: every channel received the test.",
      "admin.testPartial": "The test did not reach every selected channel.",
      "admin.testing": "Testing channels…",
      "admin.testWait": "Wait a few seconds before testing again.",
      "admin.testNoChannel": "Tick at least one notification channel and save before testing.",
      "admin.testError": "Could not run the test: {error}",
      "admin.tokenCopied": "Token copied.",
      "admin.copyFailed": "Could not copy; select it manually.",
      "admin.logoutFailed": "Could not sign out. Reload and try again.",
      "admin.toggleGuest": "Disable demo",
      "admin.toggleGuestOn": "Enable demo",
      "admin.guestUpdated": "Guest account updated.",
      "admin.roleViewer": "Viewer (read only)",
      "admin.roleAdmin": "Administrator",
      "roles.viewerLong": "Viewer (read only)",
      "errors.username": "Username must be 3-32 characters using letters, digits, '.', '_' or '-'.",
      "errors.usernameTaken": "That username already exists.",
      "errors.passwordMin": "The password must be at least 12 characters.",
      "errors.passwordMax": "The password cannot be longer than 256 characters.",
      "errors.passwordWhitespace": "The password cannot start or end with whitespace.",
      "errors.passwordUsername": "The password cannot be the username.",
      "errors.passwordCommon": "The password is too common.",
      "errors.passwordDistinct": "The password needs at least three distinct characters.",
      "errors.displayName": "The display name must be 1-64 printable characters.",
      "errors.lastAdmin": "You cannot leave the system without an active administrator.",
      "errors.guestFixed": "The guest account cannot be renamed or change role.",
      "errors.forbidden": "You do not have permission for that action.",
      "errors.validation": "Check the values you entered.",
      "errors.settings": "Check the configuration values.",
      "errors.invalidRequest": "The request is not valid.",
      "errors.thresholds": "Thresholds must satisfy 0 < warning < critical < emergency.",
      "errors.cooldown": "Cooldown must be between 0 and 86400 seconds.",
      "errors.recovery": "The recovery margin must be between 0 and 50 °C.",
      "errors.quiet": "Quiet hours must use HH:MM-HH:MM.",
      "errors.webhook": "The Discord webhook must be an official Discord URL.",
      "errors.telegram": "The Telegram token or chat ID has an invalid format.",
    },
  };

  function normalize(value) {
    return String(value || "").toLowerCase().startsWith("en") ? "en" : "es";
  }

  function detectLanguage() {
    try {
      const stored = localStorage.getItem(LANG_KEY);
      if (stored === "es" || stored === "en") return stored;
    } catch (error) {
      /* storage is optional */
    }
    const match = document.cookie.match(/(?:^|;\s*)sm_lang=(es|en)/);
    if (match) return match[1];
    return normalize(navigator.language || "es");
  }

  let current = detectLanguage();

  function t(key, vars) {
    const dict = I18N[current] || I18N.es;
    let text = dict[key] !== undefined ? dict[key] : I18N.es[key];
    if (text === undefined) return key;
    if (vars) {
      Object.keys(vars).forEach((name) => {
        text = text.split(`{${name}}`).join(String(vars[name]));
      });
    }
    return text;
  }

  function setLanguage(language, persist) {
    current = normalize(language);
    document.documentElement.lang = current;
    if (!persist) return;
    try {
      localStorage.setItem(LANG_KEY, current);
    } catch (error) {
      /* storage is optional */
    }
    document.cookie = `sm_lang=${current}; Path=/; Max-Age=${LANG_MAX_AGE}; SameSite=Lax`;
  }

  function applyTranslations(root) {
    const scope = root || document;
    Array.from(scope.querySelectorAll("[data-i18n]")).forEach((node) => {
      node.textContent = t(node.dataset.i18n);
    });
    Array.from(scope.querySelectorAll("[data-i18n-label]")).forEach((node) => {
      node.setAttribute("aria-label", t(node.dataset.i18nLabel));
    });
    Array.from(scope.querySelectorAll("[data-i18n-title]")).forEach((node) => {
      node.setAttribute("title", t(node.dataset.i18nTitle));
    });
    Array.from(scope.querySelectorAll("[data-i18n-placeholder]")).forEach((node) => {
      node.setAttribute("placeholder", t(node.dataset.i18nPlaceholder));
    });
  }

  function updateSwitches() {
    Array.from(document.querySelectorAll("[data-lang]")).forEach((button) => {
      button.setAttribute("aria-pressed", String(button.dataset.lang === current));
    });
  }

  function initLanguageSwitches(onChange) {
    updateSwitches();
    Array.from(document.querySelectorAll("[data-lang]")).forEach((button) => {
      button.addEventListener("click", () => {
        setLanguage(button.dataset.lang, true);
        updateSwitches();
        applyTranslations();
        if (onChange) onChange(current);
      });
    });
  }

  function locale() {
    return current === "es" ? "es-ES" : "en-US";
  }

  const ERROR_MESSAGES = [
    ["current password is incorrect", "account.errorCurrent"],
    ["username must be", "errors.username"],
    ["already exists", "errors.usernameTaken"],
    ["password must be at least", "errors.passwordMin"],
    ["password must be at most", "errors.passwordMax"],
    ["whitespace", "errors.passwordWhitespace"],
    ["password cannot be the username", "errors.passwordUsername"],
    ["too common", "errors.passwordCommon"],
    ["distinct characters", "errors.passwordDistinct"],
    ["display name must be", "errors.displayName"],
    ["last active administrator", "errors.lastAdmin"],
    ["guest account", "errors.guestFixed"],
    ["forbidden", "errors.forbidden"],
  ];

  function serverError(code, message) {
    if (code === "password_incorrect") return t("account.errorCurrent");
    if (code === "password_rate_limited") return t("account.errorRate");
    if (code === "password_policy") return policyError(message);
    if (code === "duplicate_username") return t("errors.usernameTaken");
    if (code === "last_admin") return t("errors.lastAdmin");
    if (code === "forbidden") return t("errors.forbidden");
    if (code === "rate_limited") return t("admin.testWait");
    if (code === "no_channels") return t("admin.testNoChannel");
    if (code === "settings_invalid") return settingsError(message);
    if (code === "validation") return policyError(message);
    if (code === "invalid_request") return t("errors.invalidRequest");
    const text = String(message || "");
    for (const [needle, key] of ERROR_MESSAGES) {
      if (text.toLowerCase().includes(needle)) return t(key);
    }
    return text || t("errors.validation");
  }

  function policyError(message) {
    const text = String(message || "").toLowerCase();
    if (text.includes("display name")) return t("errors.displayName");
    if (text.includes("password cannot be the username")) {
      return t("errors.passwordUsername");
    }
    if (text.includes("username must be")) return t("errors.username");
    if (text.includes("at least")) return t("errors.passwordMin");
    if (text.includes("at most")) return t("errors.passwordMax");
    if (text.includes("whitespace")) return t("errors.passwordWhitespace");
    if (text.includes("common")) return t("errors.passwordCommon");
    if (text.includes("distinct")) return t("errors.passwordDistinct");
    return t("errors.validation");
  }

  function settingsError(message) {
    const text = String(message || "").toLowerCase();
    if (text.includes("threshold")) return t("errors.thresholds");
    if (text.includes("cooldown")) return t("errors.cooldown");
    if (text.includes("recovery_margin")) return t("errors.recovery");
    if (text.includes("quiet_hours")) return t("errors.quiet");
    if (text.includes("discord")) return t("errors.webhook");
    if (text.includes("telegram") || text.includes("ntfy")) {
      return t("errors.telegram");
    }
    return t("errors.settings");
  }

  window.SM_I18N = {
    t, locale, detectLanguage, setLanguage, applyTranslations,
    initLanguageSwitches, serverError, normalize,
    getLanguage: () => current,
    LANG_KEY,
    THEME_KEY,
  };
})();
