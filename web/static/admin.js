/* Admin panel: users, API tokens, delivery settings. No frameworks, no CDN. */
"use strict";

const $ = (id) => document.getElementById(id);
const $$ = (selector, root = document) =>
  Array.from(root.querySelectorAll(selector));
const SM = window.SM_I18N;

function t(key, vars) {
  return SM.t(key, vars);
}

const state = {
  csrf: "",
  users: [],
  tokens: [],
  settings: null,
  me: null,
};

function timedFetch(path, options) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 15000);
  return fetch(path, Object.assign({}, options, { signal: controller.signal }))
    .finally(() => window.clearTimeout(timer));
}

function api(path, options = {}) {
  const headers = Object.assign(
    { Accept: "application/json" },
    options.headers || {},
  );
  let body = options.body;
  if (body !== undefined && typeof body !== "string") {
    body = JSON.stringify(body);
    headers["Content-Type"] = "application/json";
  }
  if (options.method && options.method !== "GET") {
    headers["X-CSRF-Token"] = state.csrf;
  }
  return timedFetch(path, {
    method: options.method || "GET",
    credentials: "same-origin",
    headers,
    body,
  }).then(async (response) => {
    if (response.status === 401) {
      window.location.assign("/login");
      throw new Error("authentication required");
    }
    const payload = await response.json().catch(() => ({}));
    if (!response.ok) {
      const error = new Error(payload.error || `${response.status}`);
      error.status = response.status;
      error.code = payload.code || "";
      error.payload = payload;
      throw error;
    }
    return payload;
  });
}

function setStatus(message, kind = "") {
  const node = $("admin-status");
  if (!node) return;
  node.textContent = message || "";
  node.dataset.kind = kind;
  if (!message) return;
  clearTimeout(setStatus.timer);
  setStatus.timer = setTimeout(() => {
    node.textContent = "";
    node.dataset.kind = "";
  }, 6000);
}

function setError(id, message) {
  const node = $(id);
  if (!node) return;
  node.textContent = message || "";
}

function fmtDate(seconds) {
  if (!seconds) return t("admin.never");
  return new Date(seconds * 1000).toLocaleString(SM.locale());
}

/* ------------------------------------------------------------------ users */

async function loadUsers() {
  const payload = await api("/api/admin/users");
  state.users = payload.users || [];
  renderUsers();
}

function renderUsers() {
  const body = $("users-body");
  if (!body) return;
  if (!state.users.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 6;
    cell.className = "empty";
    cell.textContent = t("admin.noUsers");
    row.append(cell);
    body.replaceChildren(row);
    return;
  }
  body.replaceChildren(...state.users.map((user) => {
    const row = document.createElement("tr");
    if (!user.is_active) row.classList.add("inactive");

    const name = document.createElement("td");
    name.textContent = user.username;
    if (user.is_system) {
      const badge = document.createElement("span");
      badge.className = "badge";
      badge.textContent = t("admin.system");
      name.append(" ", badge);
    }
    row.append(name);

    const display = document.createElement("td");
    display.textContent = user.display_name;
    row.append(display);

    const role = document.createElement("td");
    role.textContent = t(`roles.${user.role}`);
    row.append(role);

    const active = document.createElement("td");
    active.textContent = user.is_active ? t("common.yes") : t("common.no");
    row.append(active);

    const last = document.createElement("td");
    last.className = "num";
    last.textContent = fmtDate(user.last_login_at);
    row.append(last);

    const actions = document.createElement("td");
    actions.className = "row-actions";
    if (!user.is_system) {
      actions.append(
        actionButton(t("admin.edit"), () => editUser(user)),
        actionButton(t("admin.password"), () => openPassword(user)),
        actionButton(t("admin.delete"), () => deleteUser(user), "danger"),
      );
    } else {
      actions.append(actionButton(
        user.is_active ? t("admin.toggleGuest") : t("admin.toggleGuestOn"),
        () => toggleGuest(user),
        user.is_active ? "danger" : "",
      ));
    }
    row.append(actions);
    return row;
  }));
}

function actionButton(label, handler, kind = "") {
  const button = document.createElement("button");
  button.type = "button";
  button.className = `btn ${kind}`.trim();
  button.textContent = label;
  button.addEventListener("click", handler);
  return button;
}

function editUser(user) {
  $("user-edit-id").value = String(user.id);
  $("user-edit-username").textContent = user.username;
  $("user-display-name").value = user.display_name;
  $("user-role").value = user.role === "guest" ? "guest" : user.role;
  $("user-active").checked = user.is_active;
  $("user-role").disabled = user.is_system;
  $("user-active").disabled = user.is_system;
  setError("user-edit-error", "");
  $("user-dialog").showModal();
}

async function saveUser(event) {
  event.preventDefault();
  const id = Number($("user-edit-id").value);
  const payload = {
    display_name: $("user-display-name").value,
  };
  const user = state.users.find((item) => item.id === id);
  if (!user || !user.is_system) {
    payload.role = $("user-role").value;
    payload.is_active = $("user-active").checked;
  }
  try {
    await api(`/api/admin/users/${id}`, { method: "POST", body: payload });
    $("user-dialog").close();
    setStatus(t("admin.userUpdated"));
    await loadUsers();
  } catch (error) {
    setError("user-edit-error", SM.serverError(error.code, error.message));
  }
}

async function createUser(event) {
  event.preventDefault();
  const payload = {
    username: $("new-username").value,
    display_name: $("new-display-name").value || $("new-username").value,
    role: $("new-role").value,
    password: $("new-password").value,
    must_change_password: $("new-must-change").checked,
  };
  try {
    await api("/api/admin/users", { method: "POST", body: payload });
    $("new-username").value = "";
    $("new-display-name").value = "";
    $("new-password").value = "";
    setError("user-create-error", "");
    setStatus(t("admin.userCreated"));
    await loadUsers();
  } catch (error) {
    setError("user-create-error", SM.serverError(error.code, error.message));
  }
}

async function toggleGuest(user) {
  const active = !user.is_active;
  const label = active ? t("admin.toggleGuestOn") : t("admin.toggleGuest");
  if (!window.confirm(`${label} (${user.username})`)) return;
  try {
    await api(`/api/admin/users/${user.id}`, {
      method: "POST",
      body: { is_active: active },
    });
    setStatus(t("admin.guestUpdated"));
    await loadUsers();
  } catch (error) {
    setStatus(SM.serverError(error.code, error.message), "error");
  }
}

function openPassword(user) {
  $("password-user-id").value = String(user.id);
  $("password-username").textContent = user.username;
  $("admin-new-password").value = "";
  $("password-must-change").checked = true;
  setError("password-admin-error", "");
  $("password-dialog").showModal();
}

async function savePassword(event) {
  event.preventDefault();
  const id = Number($("password-user-id").value);
  try {
    await api(`/api/admin/users/${id}/password`, {
      method: "POST",
      body: {
        password: $("admin-new-password").value,
        must_change_password: $("password-must-change").checked,
      },
    });
    $("password-dialog").close();
    setStatus(t("admin.passwordUpdated"));
    await loadUsers();
  } catch (error) {
    setError("password-admin-error", SM.serverError(error.code, error.message));
  }
}

async function deleteUser(user) {
  if (!window.confirm(t("admin.confirmDelete", { user: user.username }))) return;
  try {
    await api(`/api/admin/users/${user.id}/delete`, { method: "POST", body: {} });
    setStatus(t("admin.userDeleted"));
    await loadUsers();
  } catch (error) {
    setStatus(SM.serverError(error.code, error.message), "error");
  }
}

/* ----------------------------------------------------------------- tokens */

async function loadTokens() {
  const payload = await api("/api/admin/tokens");
  state.tokens = payload.tokens || [];
  renderTokens();
  const select = $("token-user");
  select.replaceChildren(
    ...state.users
      .filter((user) => user.role !== "guest" && user.is_active)
      .map((user) => {
        const option = document.createElement("option");
        option.value = String(user.id);
        option.textContent = `${user.username} (${t(`roles.${user.role}`)})`;
        return option;
      }),
  );
}

function renderTokens() {
  const body = $("tokens-body");
  if (!body) return;
  if (!state.tokens.length) {
    const row = document.createElement("tr");
    const cell = document.createElement("td");
    cell.colSpan = 6;
    cell.className = "empty";
    cell.textContent = t("admin.noTokens");
    row.append(cell);
    body.replaceChildren(row);
    return;
  }
  body.replaceChildren(...state.tokens.map((token) => {
    const row = document.createElement("tr");
    if (token.revoked) row.classList.add("inactive");
    row.append(
      cell(token.name),
      cell(token.username),
      cell(`${token.prefix}…`),
      cell(fmtDate(token.created_at)),
      cell(token.expires_at ? fmtDate(token.expires_at) : t("admin.never")),
    );
    const actions = document.createElement("td");
    actions.className = "row-actions";
    if (!token.revoked) {
      actions.append(actionButton(t("admin.revoke"), () => revokeToken(token), "danger"));
    } else {
      actions.textContent = t("admin.revoked");
    }
    row.append(actions);
    return row;
  }));
}

function cell(text) {
  const node = document.createElement("td");
  node.textContent = text;
  return node;
}

async function createToken(event) {
  event.preventDefault();
  const userID = Number($("token-user").value);
  const name = $("token-name").value;
  if (!userID || !name) {
    setError("token-create-error", t("admin.chooseUserAndName"));
    return;
  }
  const expiresRaw = $("token-expires").value;
  try {
    const payload = await api("/api/admin/tokens", {
      method: "POST",
      body: {
        user_id: userID,
        name,
        expires_days: expiresRaw ? Number(expiresRaw) : null,
      },
    });
    setError("token-create-error", "");
    $("token-name").value = "";
    $("token-expires").value = "";
    $("token-result").hidden = false;
    $("token-value").textContent = payload.token;
    setStatus(t("admin.tokenCreatedShort"));
    await loadTokens();
  } catch (error) {
    setError("token-create-error", SM.serverError(error.code, error.message));
  }
}

async function revokeToken(token) {
  if (!window.confirm(t("admin.confirmRevoke", { name: token.name }))) return;
  try {
    await api(`/api/admin/tokens/${token.id}/revoke`, {
      method: "POST",
      body: {},
    });
    setStatus(t("admin.tokenRevoked"));
    await loadTokens();
  } catch (error) {
    setStatus(SM.serverError(error.code, error.message), "error");
  }
}

/* --------------------------------------------------------------- settings */

async function loadSettings() {
  state.settings = await api("/api/admin/settings");
  renderSettings();
}

function renderSettings() {
  const view = state.settings;
  if (!view) return;
  $$("[data-setting]").forEach((input) => {
    const key = input.dataset.setting;
    if (!(key in view.values)) return;
    const value = view.values[key];
    if (input.type === "checkbox") input.checked = Boolean(value);
    else if (Array.isArray(value)) input.value = value.join(", ");
    else input.value = value;
  });
  const channels = Array.isArray(view.values.channels) ? view.values.channels : [];
  $$("[data-channel]").forEach((input) => {
    input.checked = channels.includes(input.value);
  });
  $$("[data-secret]").forEach((node) => {
    const key = node.dataset.secret;
    const info = view.secrets[key] || {};
    const status = node.querySelector(".secret-status");
    if (status) {
      status.textContent = info.configured
        ? (info.overridden
          ? t("admin.configuredOverride") : t("admin.configured"))
        : t("admin.notConfigured");
      status.dataset.kind = info.configured ? "ok" : "";
    }
    const reset = node.querySelector("input[type=checkbox]");
    if (reset) reset.checked = false;
  });
  renderOverrides();
}

function renderOverrides() {
  const node = $("settings-overrides");
  if (!node) return;
  const keys = (state.settings && state.settings.overrides) || [];
  node.textContent = keys.length
    ? t("admin.overrides", { keys: keys.join(", ") })
    : t("admin.noOverrides");
}

function collectSettings() {
  const set = {};
  const current = (state.settings && state.settings.values) || {};
  const changed = (key, value) => {
    const before = current[key];
    if (Array.isArray(before) || Array.isArray(value)) {
      return JSON.stringify(before || []) !== JSON.stringify(value || []);
    }
    return String(before ?? "") !== String(value ?? "");
  };
  $$("[data-setting]").forEach((input) => {
    const key = input.dataset.setting;
    let value;
    if (input.type === "number") {
      if (input.value === "") return;
      value = Number(input.value);
    } else if (input.type === "checkbox") {
      value = input.checked;
    } else {
      value = input.value;
    }
    if (changed(key, value)) set[key] = value;
  });
  const channels = $$("[data-channel]")
    .filter((input) => input.checked)
    .map((input) => input.value);
  if (changed("channels", channels)) set.channels = channels;
  $$("[data-secret-input]").forEach((input) => {
    if (input.value !== "") set[input.dataset.secretInput] = input.value;
  });
  const reset = [];
  $$("[data-secret]").forEach((node) => {
    const key = node.dataset.secret;
    const checkbox = node.querySelector("input[type=checkbox]");
    if (checkbox && checkbox.checked) reset.push(key);
  });
  return { set, reset };
}

async function saveSettings(event) {
  event.preventDefault();
  try {
    state.settings = await api("/api/admin/settings", {
      method: "POST",
      body: collectSettings(),
    });
    $$("[data-secret-input]").forEach((input) => {
      input.value = "";
    });
    renderSettings();
    setError("settings-error", "");
    setStatus(t("admin.settingsSaved"));
  } catch (error) {
    setError("settings-error", SM.serverError(error.code, error.message));
  }
}

async function resetSettings() {
  if (!window.confirm(t("admin.confirmReset"))) return;
  try {
    state.settings = await api("/api/admin/settings", {
      method: "POST",
      body: { set: {}, reset: state.settings.overrides },
    });
    renderSettings();
    setStatus(t("admin.settingsReset"));
  } catch (error) {
    setStatus(SM.serverError(error.code, error.message), "error");
  }
}

const CHANNEL_LABELS = {
  telegram: "Telegram",
  ntfy: "ntfy",
  discord: "Discord",
};

function renderTestResult(payload) {
  const result = $("settings-test-result");
  const rows = (payload.channels || []).map((channel) => {
    const item = document.createElement("p");
    const label = CHANNEL_LABELS[channel.name] || channel.name;
    let icon = "✅";
    let detail = t("admin.sent");
    item.className = "test-item ok";
    if (!channel.sent) {
      icon = channel.configured ? "❌" : "⚠️";
      detail = channel.configured
        ? t("admin.deliveryFailed") : t("admin.notConfigured");
      item.className = `test-item ${channel.configured ? "fail" : "warn"}`;
    }
    item.textContent = `${icon} ${label}: ${detail}`;
    return item;
  });
  const summary = document.createElement("p");
  summary.className = "test-summary";
  summary.textContent = payload.ok
    ? t("admin.testOk") : t("admin.testPartial");
  result.replaceChildren(summary, ...rows);
  result.dataset.kind = payload.ok ? "ok" : "warn";
  result.hidden = false;
}

function renderTestError(message) {
  const result = $("settings-test-result");
  const item = document.createElement("p");
  item.className = "test-item warn";
  item.textContent = message;
  result.replaceChildren(item);
  result.dataset.kind = "warn";
  result.hidden = false;
}

async function testSettings() {
  const button = $("settings-test");
  button.disabled = true;
  const result = $("settings-test-result");
  result.replaceChildren();
  const pending = document.createElement("p");
  pending.className = "test-item";
  pending.textContent = t("admin.testing");
  result.replaceChildren(pending);
  result.dataset.kind = "";
  result.hidden = false;
  try {
    const payload = await api("/api/admin/settings/test", {
      method: "POST",
      body: {},
    });
    renderTestResult(payload);
  } catch (error) {
    if (error.status === 429) {
      renderTestError(t("admin.testWait"));
    } else if (error.status === 400) {
      renderTestError(t("admin.testNoChannel"));
    } else {
      renderTestError(t("admin.testError", { error: error.message }));
    }
  } finally {
    button.disabled = false;
  }
}

/* ------------------------------------------------------------------- init */

async function init() {
  SM.setLanguage(SM.getLanguage(), false);
  SM.applyTranslations();
  SM.initLanguageSwitches(() => window.location.reload());
  document.title = `${t("admin.title")} · Server Monitor`;
  try {
    const me = await api("/api/me");
    state.me = me.user;
    state.csrf = me.csrf_token || "";
    $("admin-who").textContent = `${me.user.display_name} · ${t(`roles.${me.user.role}`)}`;
  } catch (error) {
    return;
  }

  $("user-create-form").addEventListener("submit", createUser);
  $("user-edit-form").addEventListener("submit", saveUser);
  $("password-admin-form").addEventListener("submit", savePassword);
  $("token-create-form").addEventListener("submit", createToken);
  $("settings-form").addEventListener("submit", saveSettings);
  $("settings-reset").addEventListener("click", resetSettings);
  $("settings-test").addEventListener("click", testSettings);
  $("copy-token").addEventListener("click", async () => {
    try {
      await navigator.clipboard.writeText($("token-value").textContent || "");
      setStatus(t("admin.tokenCopied"));
    } catch (error) {
      setStatus(t("admin.copyFailed"), "error");
    }
  });
  $$("[data-close]").forEach((button) => {
    button.addEventListener("click", () => {
      const dialog = button.closest("dialog");
      if (dialog) dialog.close();
    });
  });
  $("logout-btn").addEventListener("click", async () => {
    try {
      await api("/logout", { method: "POST", body: {} });
    } catch (error) {
      setStatus(t("admin.logoutFailed"), "error");
      return;
    }
    window.location.assign("/login");
  });

  try {
    await loadUsers();
    await Promise.all([loadTokens(), loadSettings()]);
  } catch (error) {
    setStatus(SM.serverError(error.code, error.message), "error");
  }
}

document.addEventListener("DOMContentLoaded", init);
