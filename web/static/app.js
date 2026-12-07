/* server-monitor dashboard: no framework, no CDN, CSP friendly. */
"use strict";

const $ = (id) => document.getElementById(id);
const state = { readings: [], history: [], timers: [], historyLoaded: false };
const SERIES_COLORS = ["#bb86fc", "#03dac6", "#ffb74d"];

async function api(path) {
  const response = await fetch(path, {
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
  if (response.status === 401) {
    const error = new Error("authentication required");
    error.status = 401;
    throw error;
  }
  if (!response.ok) {
    throw new Error(`${response.status} ${response.statusText}`);
  }
  return response.json();
}

function setConnection(text, ok) {
  const pill = $("connection");
  pill.textContent = text;
  pill.classList.toggle("ok", Boolean(ok));
  pill.classList.toggle("bad", !ok);
}

function textCell(value) {
  const td = document.createElement("td");
  td.textContent = value;
  return td;
}

function replaceChildren(node, children) {
  node.replaceChildren(...children);
}

function formatUptime(seconds) {
  const total = Math.max(0, Math.floor(seconds || 0));
  const days = Math.floor(total / 86400);
  const hours = Math.floor((total % 86400) / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  if (days > 0) return `${days}d ${hours}h ${minutes}m`;
  if (hours > 0) return `${hours}h ${minutes}m`;
  return `${minutes}m`;
}

function renderProcesses(rows) {
  const body = $("proc-body");
  if (!rows || rows.length === 0) {
    const tr = document.createElement("tr");
    const td = textCell("No process data");
    td.colSpan = 4;
    tr.appendChild(td);
    replaceChildren(body, [tr]);
    return;
  }
  const rendered = rows.map((row) => {
    const tr = document.createElement("tr");
    tr.appendChild(textCell(row.pid));
    tr.appendChild(textCell(row.name));
    tr.appendChild(textCell(`${row.cpu}%`));
    tr.appendChild(textCell(`${row.mem}%`));
    return tr;
  });
  replaceChildren(body, rendered);
}

function renderDisks(disks) {
  const list = $("disk-list");
  if (!disks || disks.length === 0) {
    const li = document.createElement("li");
    li.textContent = "No mounted filesystems detected";
    replaceChildren(list, [li]);
    return;
  }
  const items = disks.map((disk) => {
    const li = document.createElement("li");
    const left = document.createElement("span");
    left.textContent = `${disk.mount} · ${disk.fstype || "?"}`;
    const right = document.createElement("b");
    right.textContent = `${disk.percentage}% (${disk.used_gb} / ${disk.total_gb} GB)`;
    li.append(left, right);
    return li;
  });
  replaceChildren(list, items);
}

function renderNetwork(interfaces) {
  const list = $("net-list");
  if (!interfaces || interfaces.length === 0) {
    const li = document.createElement("li");
    li.textContent = "No interfaces";
    replaceChildren(list, [li]);
    return;
  }
  const items = interfaces.map((iface) => {
    const li = document.createElement("li");
    const left = document.createElement("span");
    left.textContent = iface.iface;
    const right = document.createElement("b");
    right.textContent = `↓ ${iface.rx_mb_s} MB/s · ↑ ${iface.tx_mb_s} MB/s`;
    li.append(left, right);
    return li;
  });
  replaceChildren(list, items);
}

function renderSmart(disks) {
  const list = $("smart-list");
  if (!disks || disks.length === 0) {
    const li = document.createElement("li");
    li.textContent = "smartctl not available or no disks";
    replaceChildren(list, [li]);
    return;
  }
  const items = disks.map((disk) => {
    const li = document.createElement("li");
    const left = document.createElement("span");
    left.textContent = disk.device;
    const right = document.createElement("b");
    right.textContent = disk.status;
    right.className = disk.status === "PASSED" ? "ok" : "bad";
    li.append(left, right);
    return li;
  });
  replaceChildren(list, items);
}

function renderBattery(battery) {
  if (!battery) {
    $("battery").textContent = "—";
    $("battery-state").textContent = "not detected";
    return;
  }
  $("battery").textContent = `${battery.percent}%`;
  $("battery-state").textContent = battery.plugged ? "plugged in" : "on battery";
}

async function updateData() {
  try {
    const data = await api("/api/data");
    state.readings = data.temperature_readings || [];
    $("hostname").textContent = data.hostname || "—";
    $("temp-data").textContent = data.temperatures || "No sensors detected.";
    $("cpu-usage").textContent = data.cpu_usage;
    $("cpu-bar").style.width = `${Math.min(100, data.cpu_usage)}%`;
    $("ram-usage").textContent = data.ram_usage;
    $("ram-bar").style.width = `${Math.min(100, data.ram_usage)}%`;
    $("ram-detail").textContent = `${data.ram_used_mb} MB / ${data.ram_total_mb} MB`;
    $("load").textContent = (data.load || [0, 0, 0]).join(" · ");
    $("uptime").textContent = formatUptime(data.uptime_seconds);
    renderDisks(data.disks);
    renderProcesses(data.top_proc);
    renderNetwork(data.net);
    renderSmart(data.smart);
    renderBattery(data.battery);
    setConnection("live", true);
    if (!state.historyLoaded) {
      state.historyLoaded = true;
      updateHistory();
    }
  } catch (error) {
    if (error.status === 401) {
      setConnection("auth required", false);
    } else {
      setConnection("connection error", false);
    }
  }
}

function drawHistory(series) {
  const canvas = $("history-canvas");
  const context = canvas.getContext("2d");
  const dpr = window.devicePixelRatio || 1;
  const rect = canvas.getBoundingClientRect();
  const width = Math.max(320, rect.width);
  const height = 260;
  canvas.width = width * dpr;
  canvas.height = height * dpr;
  context.setTransform(dpr, 0, 0, dpr, 0, 0);
  context.clearRect(0, 0, width, height);

  const styles = getComputedStyle(document.documentElement);
  const muted = styles.getPropertyValue("--muted").trim() || "#888";
  const border = styles.getPropertyValue("--border").trim() || "#333";
  const accent = styles.getPropertyValue("--accent-2").trim() || "#03dac6";

  const allPoints = series.flatMap((item) => item.points || []);
  if (allPoints.length < 1) {
    context.fillStyle = muted;
    context.font = "14px monospace";
    context.fillText("No history yet", 20, 30);
    $("history-legend").replaceChildren();
    return;
  }

  const padding = { left: 52, right: 16, top: 16, bottom: 34 };
  const minTs = Math.min(...allPoints.map((point) => point[0]));
  const maxTs = Math.max(...allPoints.map((point) => point[0]));
  const temps = allPoints.map((point) => point[1]);
  let minC = Math.min(...temps);
  let maxC = Math.max(...temps);
  if (maxC - minC < 2) {
    minC -= 1;
    maxC += 1;
  }
  const spanTs = Math.max(1, maxTs - minTs);
  const spanC = Math.max(1, maxC - minC);
  const plotW = width - padding.left - padding.right;
  const plotH = height - padding.top - padding.bottom;

  const x = (ts) => padding.left + ((ts - minTs) / spanTs) * plotW;
  const y = (celsius) => padding.top + (1 - (celsius - minC) / spanC) * plotH;

  context.strokeStyle = border;
  context.lineWidth = 1;
  context.fillStyle = muted;
  context.font = "11px monospace";
  context.textAlign = "right";
  for (let i = 0; i <= 4; i += 1) {
    const value = minC + (spanC * i) / 4;
    const yy = y(value);
    context.beginPath();
    context.moveTo(padding.left, yy);
    context.lineTo(width - padding.right, yy);
    context.stroke();
    context.fillText(`${value.toFixed(1)}°`, padding.left - 8, yy + 4);
  }

  context.textAlign = "center";
  for (let i = 0; i <= 3; i += 1) {
    const ts = minTs + (spanTs * i) / 3;
    const label = new Date(ts * 1000).toLocaleTimeString([], {
      hour: "2-digit", minute: "2-digit",
    });
    context.fillText(label, x(ts), height - 10);
  }

  const legend = [];
  series.forEach((item, index) => {
    const color = SERIES_COLORS[index % SERIES_COLORS.length];
    const points = item.points || [];
    if (points.length === 0) return;
    context.strokeStyle = color;
    context.lineWidth = 2;
    context.beginPath();
    points.forEach((point, pointIndex) => {
      const px = x(point[0]);
      const py = y(point[1]);
      if (pointIndex === 0) context.moveTo(px, py);
      else context.lineTo(px, py);
    });
    context.stroke();

    const entry = document.createElement("span");
    const swatch = document.createElement("i");
    swatch.style.background = color;
    entry.append(swatch, document.createTextNode(item.sensor));
    legend.push(entry);
  });
  $("history-legend").replaceChildren(...legend);
  void accent;
}

async function updateHistory() {
  const hours = $("history-hours").value;
  const sensors = [...new Set(state.readings.map((reading) => reading.sensor))]
    .slice(0, 3);
  if (sensors.length === 0) {
    drawHistory([]);
    return;
  }
  try {
    const results = await Promise.all(sensors.map(async (sensor) => {
      const payload = await api(
        `/api/history?hours=${encodeURIComponent(hours)}&sensor=${encodeURIComponent(sensor)}`,
      );
      return { sensor, points: payload.points || [] };
    }));
    state.history = results;
    drawHistory(results);
  } catch (error) {
    drawHistory([]);
  }
}

async function updateLogs() {
  const source = $("log-source").value;
  const target = $("log-data");
  try {
    const payload = await api(
      `/api/logs?source=${encodeURIComponent(source)}&lines=150`,
    );
    target.textContent = (payload.lines || []).join("") || "No log lines yet.";
    target.scrollTop = target.scrollHeight;
  } catch (error) {
    target.textContent = error.status === 401
      ? "Authentication required to read logs."
      : "Unable to load logs.";
  }
}

function initTheme() {
  const stored = localStorage.getItem("server-monitor-theme");
  const prefersLight = window.matchMedia("(prefers-color-scheme: light)").matches;
  const theme = stored || (prefersLight ? "light" : "dark");
  document.documentElement.dataset.theme = theme;
  $("theme-toggle").textContent = theme === "dark" ? "🌙" : "☀️";
  $("theme-toggle").addEventListener("click", () => {
    const next = document.documentElement.dataset.theme === "dark"
      ? "light" : "dark";
    document.documentElement.dataset.theme = next;
    localStorage.setItem("server-monitor-theme", next);
    $("theme-toggle").textContent = next === "dark" ? "🌙" : "☀️";
    drawHistory(state.history);
  });
}

function init() {
  initTheme();
  $("history-refresh").addEventListener("click", updateHistory);
  $("log-refresh").addEventListener("click", updateLogs);
  $("history-hours").addEventListener("change", updateHistory);
  $("log-source").addEventListener("change", updateLogs);
  window.addEventListener("resize", () => drawHistory(state.history));

  updateData();
  updateHistory();
  updateLogs();
  state.timers.push(setInterval(updateData, 5000));
  state.timers.push(setInterval(updateHistory, 60000));
  state.timers.push(setInterval(updateLogs, 30000));

  if ("serviceWorker" in navigator && window.isSecureContext) {
    navigator.serviceWorker.register("/static/sw.js").catch(() => {});
  }
}

document.addEventListener("DOMContentLoaded", init);
