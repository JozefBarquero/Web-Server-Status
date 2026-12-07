"""Request routing, response helpers and the dashboard template.

This module intentionally uses only ``http.server`` primitives: no framework.
Every response carries the security headers from T1.7 and every dynamic value
inserted into HTML is escaped.
"""
from __future__ import annotations

import csv
import html
import io
import json
import time
from collections import deque
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlparse

from collectors import collect_api_data, get_system_info
from logger import get_logger
from web.auth import AuthError, check_auth, rate_limit

if TYPE_CHECKING:  # pragma: no cover
    from config import Config
    from storage import Storage

log_access = get_logger("access")
log_system = get_logger("system")

MAX_BODY = 1_048_576
MAX_LOG_LINES = 500
MAX_HISTORY_HOURS = 720
MAX_EXPORT_ROWS = 100_000

STATIC_FILES = {
    "index.html": "text/html; charset=utf-8",
    "style.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
    "manifest.json": "application/manifest+json; charset=utf-8",
    "sw.js": "application/javascript; charset=utf-8",
    "icon.svg": "image/svg+xml",
}

LOG_SOURCES = {
    "system": "system.log",
    "access": "access.log",
    "alerts": "alerts.log",
    "temp": "temperature.log",
}

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'"
    ),
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}


def _send_headers(handler: Any) -> None:
    """Emit the mandatory security headers on every response."""
    for name, value in SECURITY_HEADERS.items():
        handler.send_header(name, value)


def _send(handler: Any, status: int, body: bytes | str,
          content_type: str = "text/plain; charset=utf-8",
          extra: dict[str, str] | None = None,
          head_only: bool = False) -> None:
    if isinstance(body, str):
        body = body.encode("utf-8")
    handler.send_response(status)
    handler.send_header("Content-Type", content_type)
    handler.send_header("Content-Length", str(len(body)))
    for name, value in (extra or {}).items():
        handler.send_header(name, value)
    _send_headers(handler)
    handler.end_headers()
    if not head_only:
        try:
            handler.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def _json(handler: Any, status: int, payload: Any,
          extra: dict[str, str] | None = None, head_only: bool = False) -> None:
    _send(handler, status,
          json.dumps(payload, ensure_ascii=False, default=str),
          "application/json; charset=utf-8", extra, head_only)


def _bad_request(handler: Any, message: str, head_only: bool = False) -> None:
    _json(handler, 400, {"error": message}, head_only=head_only)


def _read_tail(path: Path, lines: int) -> list[str]:
    if lines <= 0 or not path.exists():
        return []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        return list(deque(fh, maxlen=lines))


class Routes:
    """Callable router shared by ``do_GET`` and ``do_HEAD``."""

    def __init__(self, cfg: "Config", storage: "Storage | None" = None,
                 engine: Any = None) -> None:
        self.cfg = cfg
        self.storage = storage
        self.engine = engine
        self._index_cache: str | None = None

    # ------------------------------------------------------------------ entry
    def handle(self, handler: Any) -> None:
        head_only = handler.command == "HEAD"
        try:
            length = int(handler.headers.get("Content-Length") or 0)
        except ValueError:
            _bad_request(handler, "invalid Content-Length", head_only)
            return
        if length > MAX_BODY:
            _json(handler, 413, {"error": "payload too large"},
                  head_only=head_only)
            return

        parsed = urlparse(handler.path)
        raw_path = parsed.path or "/"
        decoded = unquote(raw_path)
        if "\x00" in decoded or "%00" in raw_path.lower() \
                or ".." in decoded or "\\" in decoded:
            _bad_request(handler, "invalid path", head_only)
            return

        ip = handler.client_address[0]
        if not rate_limit(ip, self.cfg.rate_limit_per_min):
            _json(handler, 429, {"error": "rate limit exceeded"},
                  {"Retry-After": "60"}, head_only)
            return

        if decoded == "/healthz":
            _send(handler, 200, "ok", "text/plain; charset=utf-8",
                  head_only=head_only)
            return

        try:
            check_auth(handler, self.cfg)
        except AuthError as exc:
            _json(handler, exc.status, {"error": str(exc) or "unauthorized"},
                  exc.headers, head_only)
            return

        query = parse_qs(parsed.query)
        try:
            if decoded == "/":
                self.index(handler, head_only)
            elif decoded == "/api/data":
                self.api_data(handler, head_only)
            elif decoded == "/api/logs":
                self.api_logs(handler, query, head_only)
            elif decoded == "/api/history":
                self.api_history(handler, query, head_only)
            elif decoded == "/api/export":
                self.api_export(handler, query, head_only)
            elif decoded == "/metrics":
                self.metrics(handler, head_only)
            elif decoded.startswith("/static/"):
                self.static(handler, decoded[len("/static/"):], head_only)
            elif decoded == "/favicon.ico":
                _send(handler, 204, b"", head_only=head_only)
            else:
                _json(handler, 404, {"error": "not found"}, head_only=head_only)
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            log_system.exception("unhandled request error for %s", decoded)
            _json(handler, 500, {"error": "internal error"},
                  head_only=head_only)

    # ----------------------------------------------------------------- routes
    def index(self, handler: Any, head_only: bool) -> None:
        template = self._template()
        info = get_system_info()
        rendered = template
        for key, value in {
            "OS": info["os"],
            "KERNEL": info["kernel"],
            "CPU": info["cpu"],
            "ARCH": info["arch"],
            "VERSION": "2.0.0",
        }.items():
            rendered = rendered.replace("{{" + key + "}}", html.escape(value))
        _send(handler, 200, rendered, "text/html; charset=utf-8",
              {"Cache-Control": "no-cache"}, head_only)

    def api_data(self, handler: Any, head_only: bool) -> None:
        data = collect_api_data()
        if self.storage is not None:
            self.storage.insert_temperatures(_readings_from(data))
        _json(handler, 200, data, {"Cache-Control": "no-store"}, head_only)

    def api_logs(self, handler: Any, query: dict[str, list[str]],
                 head_only: bool) -> None:
        source = (query.get("source", ["system"])[0] or "system").lower()
        if source not in LOG_SOURCES:
            _bad_request(handler, "unknown log source", head_only)
            return
        try:
            lines = int(query.get("lines", ["100"])[0])
        except ValueError:
            _bad_request(handler, "lines must be an integer", head_only)
            return
        lines = max(1, min(lines, MAX_LOG_LINES))
        path = Path(self.cfg.log_dir) / LOG_SOURCES[source]
        payload = {"lines": _read_tail(path, lines), "source": source}
        _json(handler, 200, payload, {"Cache-Control": "no-store"}, head_only)

    def api_history(self, handler: Any, query: dict[str, list[str]],
                    head_only: bool) -> None:
        try:
            hours = int(query.get("hours", ["24"])[0])
        except ValueError:
            _bad_request(handler, "hours must be an integer", head_only)
            return
        hours = max(1, min(hours, MAX_HISTORY_HOURS))
        sensor = query.get("sensor", [None])[0] or None
        points = self._history_points(hours, sensor)
        _json(handler, 200, {"points": points, "sensor": sensor,
                             "hours": hours},
              {"Cache-Control": "no-store"}, head_only)

    def api_export(self, handler: Any, query: dict[str, list[str]],
                   head_only: bool) -> None:
        if self.storage is None or not self.storage.enabled:
            _json(handler, 503, {"error": "storage disabled"}, head_only=head_only)
            return
        start = query.get("from", [None])[0]
        end = query.get("to", [None])[0]
        fmt = (query.get("format", ["csv"])[0] or "csv").lower()
        if fmt not in {"csv", "json"}:
            _bad_request(handler, "format must be csv or json", head_only)
            return
        try:
            rows = self.storage.export_rows(start, end, MAX_EXPORT_ROWS)
        except (ValueError, TypeError):
            _bad_request(handler, "invalid from/to timestamp", head_only)
            return
        if len(rows) > MAX_EXPORT_ROWS:
            _json(handler, 413, {"error": "export too large"}, head_only=head_only)
            return

        if fmt == "json":
            payload = [
                {"ts": row[0], "sensor": row[1], "label": row[2], "c": row[3]}
                for row in rows
            ]
            body = json.dumps(payload, ensure_ascii=False)
            content_type = "application/json; charset=utf-8"
            filename = "history.json"
        else:
            buffer = io.StringIO()
            writer = csv.writer(buffer)
            writer.writerow(["ts", "sensor", "label", "c"])
            writer.writerows(rows)
            body = buffer.getvalue()
            content_type = "text/csv; charset=utf-8"
            filename = "history.csv"
        _send(handler, 200, body, content_type, {
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        }, head_only)

    def metrics(self, handler: Any, head_only: bool) -> None:
        data = collect_api_data(include_smart=False)
        lines = [
            "# HELP server_monitor_up 1 if the monitor is running",
            "# TYPE server_monitor_up gauge",
            "server_monitor_up 1",
            "# TYPE server_monitor_cpu_percent gauge",
            f"server_monitor_cpu_percent {data.get('cpu_usage', 0)}",
            "# TYPE server_monitor_ram_percent gauge",
            f"server_monitor_ram_percent {data.get('ram_usage', 0)}",
            "# TYPE server_monitor_uptime_seconds gauge",
            f"server_monitor_uptime_seconds {data.get('uptime_seconds', 0)}",
        ]
        for reading in data.get("temperature_readings", []):
            sensor = _prom_escape(str(reading.get("sensor", "")))
            label = _prom_escape(str(reading.get("label", "")))
            lines.append(
                'server_monitor_temp_c{sensor="%s",label="%s"} %s'
                % (sensor, label, reading.get("celsius", 0))
            )
        for disk in data.get("disks", []):
            mount = _prom_escape(str(disk.get("mount", "")))
            lines.append('server_monitor_disk_percent{mount="%s"} %s'
                         % (mount, disk.get("percentage", 0)))
        body = "\n".join(lines) + "\n"
        _send(handler, 200, body, "text/plain; version=0.0.4; charset=utf-8",
              {"Cache-Control": "no-store"}, head_only)

    def static(self, handler: Any, name: str, head_only: bool) -> None:
        if name not in STATIC_FILES:
            _bad_request(handler, "unknown static asset", head_only)
            return
        path = self.cfg.static_dir / name
        if not path.is_file():
            _json(handler, 404, {"error": "not found"}, head_only=head_only)
            return
        body = path.read_bytes()
        cache = ("no-cache" if name == "index.html"
                 else "public, max-age=3600")
        _send(handler, 200, body, STATIC_FILES[name],
              {"Cache-Control": cache}, head_only)

    # --------------------------------------------------------------- helpers
    def _template(self) -> str:
        if self.cfg.dev or self._index_cache is None:
            path = self.cfg.static_dir / "index.html"
            self._index_cache = path.read_text(encoding="utf-8")
        return self._index_cache

    def _history_points(self, hours: int,
                        sensor: str | None) -> list[list[float]]:
        if self.storage is not None and self.storage.enabled:
            points = self.storage.history(hours, sensor)
            if points:
                return points
        return _history_from_temp_log(Path(self.cfg.log_dir) / "temperature.log",
                                      hours, sensor)


def _readings_from(data: dict[str, Any]) -> list[Any]:
    from collectors import SensorReading
    readings = []
    for item in data.get("temperature_readings", []):
        try:
            readings.append(SensorReading(
                sensor=str(item["sensor"]), label=str(item["label"]),
                celsius=float(item["celsius"]),
            ))
        except (KeyError, TypeError, ValueError):
            continue
    return readings


def _history_from_temp_log(path: Path, hours: int,
                           sensor: str | None) -> list[list[float]]:
    if not path.exists():
        return []
    cutoff = time.time() - hours * 3600
    points: list[list[float]] = []
    with path.open("r", encoding="utf-8", errors="replace") as fh:
        for line in fh:
            try:
                record = json.loads(line)
                if sensor and record.get("sensor") != sensor:
                    continue
                stamp = datetime.strptime(
                    record["ts"], "%Y-%m-%dT%H:%M:%SZ"
                ).replace(tzinfo=timezone.utc).timestamp()
                if stamp >= cutoff:
                    points.append([int(stamp), round(float(record["c"]), 2)])
            except (ValueError, KeyError, TypeError):
                continue
    points.sort(key=lambda item: item[0])
    return points[-5000:]


def _prom_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


__all__ = ["Routes", "SECURITY_HEADERS", "STATIC_FILES"]
