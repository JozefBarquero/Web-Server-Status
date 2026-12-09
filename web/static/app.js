/* server-monitor dashboard: no framework, no CDN, CSP friendly. */
"use strict";

const $ = (id) => document.getElementById(id);
const $$ = (selector, root = document) =>
  Array.from(root.querySelectorAll(selector));

const THEME_KEY = "server-monitor-theme";
const SM = window.SM_I18N;

function t(key, vars) {
  return SM.t(key, vars);
}

const state = {
  lang: SM.getLanguage(),
  data: null,
  readings: [],
  history: [],
  historyLoaded: false,
  historyHours: 24,
  connection: { key: "status.connecting", ok: null },
  errorKey: null,
  errorSticky: false,
  lastUpdated: 0,
  hasLoaded: false,
  csrf: "",
  user: null,
  mustChange: false,
  loadingData: false,
  timers: [],
};

function locale() {
  return SM.locale();
}

function num(value, digits = 0) {
  const parsed = Number(value);
  const safe = Number.isFinite(parsed) ? parsed : 0;
  return safe.toLocaleString(locale(), {
    minimumFractionDigits: digits,
    maximumFractionDigits: digits,
    useGrouping: false,
  });
}

function compactNum(value, digits = 1) {
  const parsed = Number(value);
  const safe = Number.isFinite(parsed) ? parsed : 0;
  return safe.toLocaleString(locale(), {
    maximumFractionDigits: digits,
    useGrouping: false,
  });
}

function make(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function timedFetch(path, options) {
  const controller = new AbortController();
  const timer = window.setTimeout(() => controller.abort(), 15000);
  return fetch(path, Object.assign({}, options, { signal: controller.signal }))
    .finally(() => window.clearTimeout(timer));
}

function api(path) {
  return timedFetch(path, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  }).then(async (response) => {
    if (response.status === 401 && path !== "/api/me") {
      window.location.assign("/login");
      const error = new Error("authentication required");
      error.status = 401;
      throw error;
    }
    if (!response.ok) {
      const payload = await response.json().catch(() => ({}));
      const error = new Error(payload.error || `${response.status} ${response.statusText}`);
      error.status = response.status;
      error.code = payload.code || "";
      throw error;
    }
    return response.json();
  });
}

function post(path, payload) {
  return timedFetch(path, {
    method: "POST",
    credentials: "same-origin",
    headers: {
      Accept: "application/json",
      "Content-Type": "application/json",
      "X-CSRF-Token": state.csrf,
    },
    body: JSON.stringify(payload || {}),
  }).then(async (response) => {
    const data = await response.json().catch(() => ({}));
    if (response.status === 401) {
      window.location.assign("/login");
      throw new Error("authentication required");
    }
    if (!response.ok) {
      const error = new Error(data.error || `${response.status}`);
      error.status = response.status;
      error.code = data.code || "";
      throw error;
    }
    return data;
  });
}

/* ----------------------------------------------------------------- theme */

function effectiveTheme() {
  const attr = document.documentElement.dataset.theme;
  if (attr === "light" || attr === "dark") return attr;
  const query = window.matchMedia("(prefers-color-scheme: light)");
  return query.matches ? "light" : "dark";
}

function updateThemeUI() {
  const button = $("theme-toggle");
  if (!button) return;
  const label = t(effectiveTheme() === "dark" ? "a11y.themeToLight" : "a11y.themeToDark");
  button.setAttribute("aria-label", label);
  button.setAttribute("title", label);
}

function initTheme() {
  let stored = null;
  try {
    stored = localStorage.getItem(THEME_KEY);
  } catch (error) {
    stored = null;
  }
  if (stored === "light" || stored === "dark") {
    document.documentElement.dataset.theme = stored;
  } else {
    document.documentElement.removeAttribute("data-theme");
  }
  updateThemeUI();
  $("theme-toggle").addEventListener("click", () => {
    const next = effectiveTheme() === "dark" ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    try {
      localStorage.setItem(THEME_KEY, next);
    } catch (error) {
      /* preferences are optional */
    }
    updateThemeUI();
    drawHistory(state.history);
  });
  const query = window.matchMedia("(prefers-color-scheme: light)");
  if (typeof query.addEventListener === "function") {
    query.addEventListener("change", () => {
      updateThemeUI();
      drawHistory(state.history);
    });
  }
}

/* -------------------------------------------------------------- language */

function applyStaticTranslations() {
  SM.applyTranslations();
}

function setLanguage(lang, persist) {
  state.lang = SM.normalize(lang);
  SM.setLanguage(state.lang, persist);
  $$("#lang-switch [data-lang]").forEach((button) => {
    button.setAttribute("aria-pressed", String(button.dataset.lang === state.lang));
  });
  applyStaticTranslations();
  renderConnection();
  renderUpdated();
  renderError();
  updateThemeUI();
  renderDashboard();
  drawHistory(state.history);
}

function initLanguage() {
  setLanguage(SM.detectLanguage(), false);
  SM.initLanguageSwitches((lang) => setLanguage(lang, true));
}

/* ------------------------------------------------------------ connection */

function renderConnection() {
  const status = $("connection");
  const text = $("connection-text");
  if (!status || !text) return;
  text.textContent = t(state.connection.key);
  status.classList.toggle("ok", state.connection.ok === true);
  status.classList.toggle("bad", state.connection.ok === false);
}

function setConnection(key, ok) {
  if (state.connection.key === key && state.connection.ok === ok) return;
  state.connection = { key, ok };
  renderConnection();
}

function renderUpdated() {
  const node = $("updated");
  if (!node) return;
  if (!state.lastUpdated) {
    node.textContent = "—";
    return;
  }
  const seconds = Math.max(0, Math.round((Date.now() - state.lastUpdated) / 1000));
  node.textContent = seconds >= 60
    ? t("meta.updatedMin", { n: Math.floor(seconds / 60) })
    : t("meta.updated", { n: seconds });
}

function renderError() {
  const banner = $("error-banner");
  if (!banner) return;
  if (!state.errorKey) {
    banner.hidden = true;
    return;
  }
  $("error-text").textContent = t(state.errorKey);
  banner.hidden = false;
}

function showError(key, sticky = false) {
  state.errorKey = key;
  state.errorSticky = sticky;
  renderError();
}

function hideError() {
  if (state.errorSticky) return;
  state.errorKey = null;
  renderError();
}

/* ------------------------------------------------------------- formatters */

function formatDuration(totalSeconds) {
  const total = Math.max(0, Math.floor(Number(totalSeconds) || 0));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const suffix = state.lang === "es" ? [" d", " h", " min"] : ["d", "h", "m"];
  const parts = [];
  if (days > 0) parts.push(`${days}${suffix[0]}`);
  if (days > 0 || hours > 0) parts.push(`${hours}${suffix[1]}`);
  parts.push(`${minutes}${suffix[2]}`);
  return parts.join(" ");
}

function gbFromMb(megabytes) {
  return compactNum((Number(megabytes) || 0) / 1024, 1);
}

function formatRatePair(rx, tx) {
  const down = Number(rx) || 0;
  const up = Number(tx) || 0;
  const inMb = Math.max(down, up) >= 1;
  const scale = (value) => (inMb ? num(value, 2) : num(value * 1024, 0));
  return `↓ ${scale(down)} · ↑ ${scale(up)} ${inMb ? "MB/s" : "KB/s"}`;
}

/* ---------------------------------------------------------------- levels */

function percentLevel(value) {
  const parsed = Number(value) || 0;
  if (parsed >= 90) return "danger";
  if (parsed >= 70) return "warn";
  return "";
}

function tempLevel(value) {
  const parsed = Number(value) || 0;
  if (parsed >= 80) return "danger";
  if (parsed >= 70) return "warn";
  return "";
}

function setLevel(node, level) {
  if (!node) return;
  if (level) node.dataset.level = level;
  else delete node.dataset.level;
}

function setMeter(meter, bar, value) {
  const parsed = Math.max(0, Math.min(100, Number(value) || 0));
  if (bar) bar.style.width = `${parsed}%`;
  if (meter) setLevel(meter, percentLevel(parsed));
}

/* --------------------------------------------------------------- renderers */

function renderDashboard() {
  const data = state.data;
  if (!data) return;

  $("hostname").textContent = data.hostname || "—";
  document.title = data.hostname
    ? `${data.hostname} · Server Monitor`
    : "Server Monitor";

  const cpu = Number(data.cpu_usage) || 0;
  $("cpu-usage").textContent = `${compactNum(cpu, 1)}%`;
  setMeter($("cpu-meter"), $("cpu-bar"), cpu);

  const ram = Number(data.ram_usage) || 0;
  $("ram-usage").textContent = `${compactNum(ram, 1)}%`;
  setMeter($("ram-meter"), $("ram-bar"), ram);
  $("ram-detail").textContent = `${gbFromMb(data.ram_used_mb)} / ${gbFromMb(data.ram_total_mb)} GB`;

  const load = Array.isArray(data.load) ? data.load : [0, 0, 0];
  $("load-1").textContent = num(load[0], 2);
  $("load-5").textContent = num(load[1], 2);
  $("load-15").textContent = num(load[2], 2);

  renderMaxTemperature(data.temperature_readings, data.temperature_max);
  renderTemperatures(data.temperature_readings);
  renderDisks(data.disks);
  renderNetwork(data.net);
  renderProcesses(data.top_proc);
  renderBattery(data.battery);
  renderSmart(data.smart);
  $("uptime").textContent = formatDuration(data.uptime_seconds);
}

function renderMaxTemperature(readings, fallback) {
  const items = Array.isArray(readings) ? readings : [];
  const value = $("temp-max");
  const note = $("temp-max-note");
  if (!items.length) {
    value.textContent = "—";
    setLevel(value, "");
    note.textContent = t("temp.empty");
    return;
  }
  let hottest = 0;
  items.forEach((item) => {
    hottest = Math.max(hottest, Number(item.celsius) || 0);
  });
  if (typeof fallback === "number" && fallback > 0) {
    hottest = Math.max(hottest, fallback);
  }
  value.textContent = `${num(hottest, 1)} °C`;
  setLevel(value, tempLevel(hottest));
  note.textContent = items.length === 1
    ? t("temps.one", { n: 1 })
    : t("temps.count", { n: items.length });
}

function renderTemperatures(readings) {
  const section = $("temps-section");
  const items = Array.isArray(readings) ? readings : [];
  section.hidden = items.length === 0;
  $("temps-meta").textContent = items.length === 1
    ? t("temps.one", { n: 1 })
    : t("temps.count", { n: items.length });
  if (!items.length) {
    $("temp-list").replaceChildren();
    return;
  }
  const rows = items.map((reading) => {
    const row = make("li", "row");
    const main = make("div", "row-main");
    main.append(make("span", "row-title", reading.label || reading.sensor || "—"));
    if (reading.sensor && reading.sensor !== reading.label) {
      main.append(make("span", "row-sub", reading.sensor));
    }
    const value = make("span", "row-value", `${num(reading.celsius, 1)} °C`);
    setLevel(value, tempLevel(reading.celsius));
    row.append(main, value);
    return row;
  });
  $("temp-list").replaceChildren(...rows);
}

function groupDisks(disks) {
  const groups = new Map();
  disks.forEach((disk) => {
    const key = disk.device || disk.mount || "?";
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(disk);
  });
  return Array.from(groups.values());
}

function renderDisks(disks) {
  const section = $("storage-section");
  const items = Array.isArray(disks) ? disks : [];
  section.hidden = items.length === 0;
  const list = $("disk-list");
  if (!items.length) {
    list.replaceChildren();
    $("storage-meta").textContent = "—";
    return;
  }
  const rows = groupDisks(items).map((group) => {
    const disk = group.find((item) => item.mount === "/") || group[0];
    const row = make("li", "disk");
    const top = make("div", "disk-top");
    top.append(make("span", "disk-mount", disk.mount || "—"));
    const percent = make("span", "disk-pct", `${compactNum(disk.percentage, 1)}%`);
    setLevel(percent, percentLevel(disk.percentage));
    top.append(percent);
    const detail = make(
      "div",
      "disk-sub",
      Number(disk.total_gb) < 1
        ? `${disk.fstype || "?"} · < 1 GB`
        : `${disk.fstype || "?"} · ${compactNum(disk.used_gb, 1)} / ${compactNum(disk.total_gb, 1)} GB`,
    );
    const meter = make("div", "meter");
    const bar = make("i");
    bar.style.width = `${Math.max(0, Math.min(100, Number(disk.percentage) || 0))}%`;
    setLevel(meter, percentLevel(disk.percentage));
    meter.append(bar);
    row.append(top, detail, meter);

    const others = group.filter((item) => item !== disk);
    if (others.length) {
      const mounts = others.map((item) => item.mount).filter(Boolean);
      const more = make(
        "div",
        "disk-more",
        `${t("storage.mounts", { n: others.length })}: ${mounts.join(", ")}`,
      );
      more.title = mounts.join(", ");
      row.append(more);
    }
    return row;
  });
  list.replaceChildren(...rows);

  const root = items.find((disk) => disk.mount === "/");
  $("storage-meta").textContent = root
    ? `${compactNum(root.used_gb, 1)} / ${compactNum(root.total_gb, 1)} GB`
    : items.length === 1
      ? t("storage.mount", { n: 1 })
      : t("storage.mounts", { n: items.length });
}

function renderNetwork(interfaces) {
  const section = $("network-section");
  const items = Array.isArray(interfaces) ? interfaces : [];
  section.hidden = items.length === 0;
  const list = $("net-list");
  if (!items.length) {
    list.replaceChildren();
    return;
  }
  const rows = items.map((iface) => {
    const row = make("li", "row");
    const main = make("div", "row-main");
    main.append(make("span", "row-title", iface.iface || "—"));
    row.append(main, make("span", "row-value", formatRatePair(iface.rx_mb_s, iface.tx_mb_s)));
    return row;
  });
  list.replaceChildren(...rows);
}

function renderProcesses(processes) {
  const body = $("proc-body");
  const items = Array.isArray(processes) ? processes : [];
  if (!items.length) {
    const row = document.createElement("tr");
    const cell = make("td", "empty", t("proc.empty"));
    cell.colSpan = 4;
    row.append(cell);
    body.replaceChildren(row);
    return;
  }
  const rows = items.map((proc) => {
    const row = document.createElement("tr");
    row.append(make("td", "col-pid", String(proc.pid ?? "—")));
    const name = make("td", "name", proc.name || "—");
    name.title = proc.name || "";
    row.append(name);
    row.append(make("td", "num", `${compactNum(proc.cpu, 1)}%`));
    row.append(make("td", "num", `${compactNum(proc.mem, 1)}%`));
    return row;
  });
  body.replaceChildren(...rows);
}

function renderBattery(battery) {
  const section = $("battery-section");
  if (!battery || typeof battery.percent === "undefined") {
    section.hidden = true;
    return;
  }
  section.hidden = false;
  $("battery-value").textContent = `${compactNum(battery.percent, 0)}%`;
  $("battery-state").textContent = battery.plugged
    ? t("battery.plugged")
    : t("battery.onBattery");
}

function smartLabel(status) {
  if (status === "PASSED") return t("smart.passed");
  if (status === "FAILED") return t("smart.failed");
  return t("smart.unknown");
}

function renderSmart(disks) {
  const section = $("smart-section");
  const items = Array.isArray(disks) ? disks : [];
  section.hidden = items.length === 0;
  const list = $("smart-list");
  if (!items.length) {
    list.replaceChildren();
    return;
  }
  const rows = items.map((disk) => {
    const row = make("li", "row");
    const main = make("div", "row-main");
    main.append(make("span", "row-title", disk.device || "—"));
    const value = make("span", "row-value", smartLabel(disk.status));
    if (disk.status === "PASSED") setLevel(value, "ok");
    else if (disk.status === "FAILED") setLevel(value, "danger");
    row.append(main, value);
    return row;
  });
  list.replaceChildren(...rows);
}

/* ------------------------------------------------------------------ chart */

function drawHistory(series) {
  const canvas = $("history-canvas");
  if (!canvas) return;
  const rect = canvas.getBoundingClientRect();
  if (!rect.width) return;

  const dpr = Math.min(window.devicePixelRatio || 1, 3);
  const width = rect.width;
  const height = rect.height;
  canvas.width = Math.round(width * dpr);
  canvas.height = Math.round(height * dpr);
  const context = canvas.getContext("2d");
  if (!context) return;
  context.setTransform(dpr, 0, 0, dpr, 0, 0);
  context.clearRect(0, 0, width, height);

  const styles = getComputedStyle(document.documentElement);
  const css = (name, fallback) => styles.getPropertyValue(name).trim() || fallback;
  const textColor = css("--text-3", "#7c828c");
  const gridColor = css("--line", "#23262c");
  const seriesColors = [
    css("--chart-1", "#7ee787"),
    css("--chart-2", "#6cb6ff"),
    css("--chart-3", "#e3b341"),
  ];
  const colorFor = (index) => index < seriesColors.length
    ? seriesColors[index]
    : `hsl(${(index * 67) % 360} 60% 55%)`;

  const sets = (Array.isArray(series) ? series : [])
    .map((item) => ({
      sensor: item.sensor,
      label: item.label,
      points: Array.isArray(item.points) ? item.points : [],
    }))
    .filter((item) => item.points.length > 0);

  const compact = width < 480;
  const padding = {
    left: compact ? 38 : 46,
    right: compact ? 6 : 10,
    top: 10,
    bottom: compact ? 22 : 26,
  };
  const plotW = Math.max(1, width - padding.left - padding.right);
  const plotH = Math.max(1, height - padding.top - padding.bottom);

  if (!sets.length) {
    context.fillStyle = textColor;
    context.font = "12px sans-serif";
    context.textAlign = "center";
    context.textBaseline = "middle";
    context.fillText(t("chart.empty"), width / 2, height / 2);
    $("history-legend").replaceChildren();
    return;
  }

  let minTs = Infinity;
  let maxTs = -Infinity;
  let minC = Infinity;
  let maxC = -Infinity;
  sets.forEach((item) => {
    item.points.forEach((point) => {
      const stamp = Number(point[0]);
      const value = Number(point[1]);
      if (!Number.isFinite(stamp) || !Number.isFinite(value)) return;
      if (stamp < minTs) minTs = stamp;
      if (stamp > maxTs) maxTs = stamp;
      if (value < minC) minC = value;
      if (value > maxC) maxC = value;
    });
  });
  if (!Number.isFinite(minTs) || !Number.isFinite(maxTs)
      || !Number.isFinite(minC) || !Number.isFinite(maxC)) {
    $("history-legend").replaceChildren();
    return;
  }
  if (maxC - minC < 2) {
    minC -= 1;
    maxC += 1;
  }
  const now = Date.now() / 1000;
  const windowSeconds = Math.max(60, state.historyHours * 3600);
  const endTs = Math.max(maxTs, now);
  const startTs = Math.min(minTs, endTs - windowSeconds);
  const spanTs = Math.max(1, endTs - startTs);
  const spanC = Math.max(1, maxC - minC);
  const x = (ts) => padding.left + ((ts - startTs) / spanTs) * plotW;
  const y = (value) => padding.top + (1 - (value - minC) / spanC) * plotH;

  context.strokeStyle = gridColor;
  context.lineWidth = 1;
  context.fillStyle = textColor;
  context.font = "10px ui-monospace, monospace";
  context.textAlign = "right";
  context.textBaseline = "middle";
  const gridRows = compact ? 3 : 4;
  for (let i = 0; i <= gridRows; i += 1) {
    const value = minC + (spanC * i) / gridRows;
    const lineY = y(value);
    context.beginPath();
    context.moveTo(padding.left, lineY);
    context.lineTo(width - padding.right, lineY);
    context.stroke();
    context.fillText(`${num(value, 1)}°`, padding.left - 7, lineY);
  }

  const spanHours = spanTs / 3600;
  context.textBaseline = "top";
  for (let i = 0; i <= 3; i += 1) {
    const timestamp = startTs + (spanTs * i) / 3;
    const date = new Date(timestamp * 1000);
    const label = spanHours > 24
      ? date.toLocaleDateString(locale(), { day: "numeric", month: "short" })
      : date.toLocaleTimeString(locale(), { hour: "2-digit", minute: "2-digit" });
    context.textAlign = i === 0 ? "left" : i === 3 ? "right" : "center";
    context.fillText(label, x(timestamp), height - padding.bottom + 7);
  }

  const legend = [];
  sets.forEach((item, index) => {
    const color = colorFor(index);
    const step = Math.max(1, Math.ceil(item.points.length / 500));
    const points = item.points.filter(
      (point, pointIndex) =>
        pointIndex % step === 0 || pointIndex === item.points.length - 1,
    );
    context.strokeStyle = color;
    context.lineWidth = 1.5;
    context.lineJoin = "round";
    context.lineCap = "round";
    context.beginPath();
    points.forEach((point, pointIndex) => {
      const px = x(point[0]);
      const py = y(point[1]);
      if (pointIndex === 0) context.moveTo(px, py);
      else context.lineTo(px, py);
    });
    context.stroke();

    const last = points[points.length - 1];
    if (last) {
      context.fillStyle = color;
      context.beginPath();
      context.arc(x(last[0]), y(last[1]), 2, 0, Math.PI * 2);
      context.fill();
    }

    const entry = document.createElement("span");
    const swatch = document.createElement("i");
    swatch.style.background = color;
    entry.append(swatch, document.createTextNode(
      item.label ? `${item.sensor || "—"} / ${item.label}` : (item.sensor || "—"),
    ));
    legend.push(entry);
  });
  $("history-legend").replaceChildren(...legend);
}

function watchChartResize() {
  const frame = $("chart-frame");
  if (!frame || !("ResizeObserver" in window)) return;
  let pending = 0;
  const observer = new ResizeObserver(() => {
    cancelAnimationFrame(pending);
    pending = requestAnimationFrame(() => drawHistory(state.history));
  });
  observer.observe(frame);
}

/* --------------------------------------------------------------- fetching */

function setLoading(active) {
  const bar = $("loadbar");
  if (!bar) return;
  bar.hidden = state.hasLoaded || !active;
}

async function updateData() {
  if (state.mustChange || state.loadingData) return;
  state.loadingData = true;
  setLoading(true);
  try {
    const data = await api("/api/data");
    state.data = data;
    state.readings = Array.isArray(data.temperature_readings)
      ? data.temperature_readings
      : [];
    state.lastUpdated = Date.now();
    state.hasLoaded = true;
    hideError();
    setConnection("status.live", true);
    renderDashboard();
    renderUpdated();
    if (!state.historyLoaded) {
      state.historyLoaded = true;
      updateHistory();
    }
  } catch (error) {
    if (error.code === "password_change_required") {
      showMustChange();
      return;
    }
    if (error.status === 401) {
      setConnection("status.auth", false);
      showError("error.auth");
    } else {
      setConnection("status.error", false);
      showError("error.connection");
    }
  } finally {
    state.loadingData = false;
    setLoading(false);
  }
}

function historySensors() {
  return Array.from(
    new Set(
      state.readings
        .map((reading) => reading.sensor)
        .filter(Boolean),
    ),
  ).slice(0, 3);
}

async function updateHistory() {
  if (state.mustChange) return;
  const sensors = historySensors();
  if (!sensors.length) {
    state.history = [];
    drawHistory([]);
    return;
  }
  try {
    const results = await Promise.all(
      sensors.map(async (sensor) => {
        const payload = await api(
          `/api/history?hours=${state.historyHours}&sensor=${encodeURIComponent(sensor)}`,
        );
        const list = Array.isArray(payload.series) && payload.series.length
          ? payload.series
          : [{ sensor, points: payload.points || [] }];
        return list.map((item) => ({
          sensor: item.sensor || sensor,
          label: item.label || "",
          points: Array.isArray(item.points) ? item.points : [],
        }));
      }),
    );
    const merged = results.flat().filter((item) => item.points.length);
    state.history = merged.slice(0, 12);
    drawHistory(state.history);
  } catch (error) {
    state.history = [];
    drawHistory([]);
  }
}

async function updateLogs(force = false) {
  if (state.mustChange) return;
  const details = $("logs-details");
  if (!force && details && !details.open) return;
  const target = $("log-data");
  const source = $("log-source").value;
  try {
    const payload = await api(
      `/api/logs?source=${encodeURIComponent(source)}&lines=150`,
    );
    target.textContent = (payload.lines || []).join("") || t("logs.empty");
    target.scrollTop = target.scrollHeight;
  } catch (error) {
    target.textContent = error.status === 401 ? t("error.auth") : t("logs.error");
  }
}

/* ------------------------------------------------------------------- init */

function showMustChange() {
  state.mustChange = true;
  stopPolling();
  showError("account.required");
  const dialog = $("password-dialog");
  const cancel = $("password-cancel");
  if (cancel) cancel.hidden = true;
  if (!dialog) return;
  dialog.dataset.forced = "true";
  if (!dialog.dataset.cancelGuard) {
    dialog.dataset.cancelGuard = "true";
    dialog.addEventListener("cancel", (event) => {
      if (dialog.dataset.forced === "true") event.preventDefault();
    });
  }
  if (!dialog.open) dialog.showModal();
}

async function initAccount() {
  const logoutButton = $("logout-btn");
  if (logoutButton) {
    logoutButton.addEventListener("click", async () => {
      logoutButton.disabled = true;
      try {
        await post("/logout", {});
        window.location.assign("/login");
      } catch (error) {
        logoutButton.disabled = false;
        // Never pretend the session was closed: a failed logout used to look
        // exactly like a page reload because /login bounced back to "/".
        showError("error.logout", true);
      }
    });
  }

  const dialog = $("password-dialog");
  const passwordButton = $("password-btn");
  if (passwordButton && dialog) {
    passwordButton.addEventListener("click", () => {
      $("password-error").textContent = "";
      delete $("password-error").dataset.kind;
      $("password-form").reset();
      dialog.showModal();
    });
  }
  const cancel = $("password-cancel");
  if (cancel && dialog) {
    cancel.addEventListener("click", () => dialog.close());
  }
  const form = $("password-form");
  if (form) {
    form.addEventListener("submit", async (event) => {
      event.preventDefault();
      const data = new FormData(form);
      const message = $("password-error");
      try {
        await post("/api/account/password", {
          current_password: data.get("current_password"),
          new_password: data.get("new_password"),
        });
        message.dataset.kind = "ok";
        message.textContent = t("account.saved");
        window.setTimeout(() => window.location.assign("/login"), 900);
      } catch (error) {
        delete message.dataset.kind;
        message.textContent = SM.serverError(error.code, error.message)
          || t("account.error");
      }
    });
  }

  try {
    const me = await api("/api/me");
    state.user = me.user;
    state.csrf = me.csrf_token || "";
    const who = $("who");
    if (who && me.user) {
      who.textContent = `${me.user.display_name} · ${t(`roles.${me.user.role}`)}`;
    }
    if (me.demo) document.body.dataset.demo = "true";
    if (me.user && me.user.role === "guest") {
      const passwordButton = $("password-btn");
      if (passwordButton) passwordButton.hidden = true;
    }
    if (me.user && me.user.must_change_password) {
      showMustChange();
    }
  } catch (error) {
    /* unauthenticated requests are redirected by api() */
  }
}

function stopPolling() {
  state.timers.forEach((timer) => window.clearInterval(timer));
  state.timers = [];
}

function startPolling() {
  if (state.mustChange || state.timers.length) return;
  state.timers.push(setInterval(updateData, 5000));
  state.timers.push(setInterval(updateHistory, 60000));
  state.timers.push(setInterval(() => updateLogs(false), 30000));
  state.timers.push(setInterval(renderUpdated, 1000));
}

function refreshAll() {
  updateData();
  updateHistory();
  updateLogs();
}

async function init() {
  initLanguage();
  initTheme();
  await initAccount();

  $("history-refresh").addEventListener("click", updateHistory);
  $("log-refresh").addEventListener("click", () => updateLogs(true));
  $("log-source").addEventListener("change", () => updateLogs(true));
  $("retry-btn").addEventListener("click", refreshAll);

  $$("#history-range button").forEach((button) => {
    button.addEventListener("click", () => {
      state.historyHours = Number(button.dataset.hours) || 24;
      $$("#history-range button").forEach((item) => {
        item.setAttribute("aria-pressed", String(item === button));
      });
      updateHistory();
    });
  });

  const logs = $("logs-details");
  if (logs) {
    logs.addEventListener("toggle", () => {
      if (logs.open) updateLogs(true);
    });
    if (window.matchMedia("(min-width: 720px)").matches) {
      logs.open = true;
    }
  }

  watchChartResize();

  if (!state.mustChange) {
    refreshAll();
    startPolling();
  }
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) {
      stopPolling();
    } else if (!state.mustChange) {
      startPolling();
      refreshAll();
    }
  });

  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("/static/sw.js").catch(() => {});
  }
}

document.addEventListener("DOMContentLoaded", init);
