"""Role-aware data providers.

``RealDataSource`` is the only path that touches the host.  ``DemoDataSource``
implements exactly the same interface with synthetic values, so a guest route
cannot accidentally fall back to real collectors.
"""
from __future__ import annotations

import copy
import csv
import io
import json
import threading
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any

from collectors import collect_api_data, get_system_info
from demo import (
    DEMO_SYSTEM_INFO, demo_api_data, demo_export_rows, demo_history,
    demo_history_series, demo_logs, demo_metrics,
)

if TYPE_CHECKING:  # pragma: no cover
    from config import Config
    from storage import Storage

MAX_LOG_LINES = 500
MAX_EXPORT_ROWS = 100_000
MAX_HISTORY_POINTS = 600
MAX_HISTORY_SERIES = 32
DATA_CACHE_TTL = 5.5
_TAIL_CHUNK = 64 * 1024
_TAIL_MAX_BYTES = 4 * 1024 * 1024

LOG_SOURCES = {
    "system": "system.log",
    "access": "access.log",
    "alerts": "alerts.log",
    "temp": "temperature.log",
}


def _read_tail(path: Path, lines: int) -> list[str]:
    """Return the last ``lines`` lines without reading the whole file."""
    if lines <= 0 or not path.exists():
        return []
    try:
        with path.open("rb") as fh:
            fh.seek(0, 2)
            position = fh.tell()
            data = b""
            newlines = 0
            while position > 0 and newlines <= lines \
                    and len(data) < _TAIL_MAX_BYTES:
                size = min(_TAIL_CHUNK, position)
                position -= size
                fh.seek(position)
                chunk = fh.read(size)
                data = chunk + data
                newlines += chunk.count(b"\n")
    except OSError:
        return []
    text = data.decode("utf-8", errors="replace")
    found = text.splitlines(keepends=True)
    return found[-lines:] if len(found) > lines else found


def _prom_escape(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ")


def _format_temp_line(line: str) -> str:
    try:
        record = json.loads(line)
        return (
            f"{record['ts']} | {record['sensor']}/{record['label']} | "
            f"{float(record['c']):.2f} °C\n"
        )
    except (ValueError, KeyError, TypeError):
        return line


class DataSource:
    """Read-only data interface used by HTTP routes."""

    demo = False

    def system_info(self) -> dict[str, str]:
        raise NotImplementedError

    def api_data(self) -> dict[str, Any]:
        raise NotImplementedError

    def history(self, hours: int, sensor: str | None) -> list[list[float]]:
        raise NotImplementedError

    def history_series(self, hours: int, sensor: str | None,
                       max_points: int = MAX_HISTORY_POINTS
                       ) -> list[dict[str, Any]]:
        raise NotImplementedError

    def logs(self, source: str, lines: int) -> list[str]:
        raise NotImplementedError

    def export_rows(self, start: str | None, end: str | None,
                    limit: int) -> list[tuple[int, str, str, float]]:
        raise NotImplementedError

    def metrics(self) -> str:
        raise NotImplementedError

    def render_export(self, rows: list[tuple[int, str, str, float]],
                      fmt: str) -> tuple[str, str, str]:
        """Return ``(body, content_type, filename)`` for CSV/JSON exports."""
        if fmt == "json":
            payload = [
                {"ts": row[0], "sensor": row[1], "label": row[2], "c": row[3]}
                for row in rows
            ]
            return (
                json.dumps(payload, ensure_ascii=False),
                "application/json; charset=utf-8",
                "history.json",
            )
        buffer = io.StringIO()
        writer = csv.writer(buffer)
        writer.writerow(["ts", "sensor", "label", "c"])
        writer.writerows(rows)
        return buffer.getvalue(), "text/csv; charset=utf-8", "history.csv"


class RealDataSource(DataSource):
    demo = False

    def __init__(self, cfg: "Config", storage: "Storage | None" = None) -> None:
        self.cfg = cfg
        self.storage = storage
        self._lock = threading.Lock()
        self._cache: dict[bool, tuple[float, dict[str, Any]]] = {}

    def system_info(self) -> dict[str, str]:
        return get_system_info()

    def _snapshot(self, include_smart: bool) -> dict[str, Any]:
        """Collect at most once per TTL and share the result between viewers.

        Persistence is owned by the monitor loop, not by request handlers.
        """
        now = time.monotonic()
        with self._lock:
            cached = self._cache.get(include_smart)
            if cached is not None and now - cached[0] < DATA_CACHE_TTL:
                return copy.deepcopy(cached[1])
            data = collect_api_data(include_smart=include_smart)
            self._cache[include_smart] = (now, data)
            return data

    def api_data(self) -> dict[str, Any]:
        return self._snapshot(True)

    def history(self, hours: int, sensor: str | None) -> list[list[float]]:
        if self.storage is not None and self.storage.enabled:
            points = self.storage.history(hours, sensor)
            if points:
                return points
        return _history_from_temp_log(
            Path(self.cfg.log_dir) / "temperature.log", hours, sensor
        )

    def history_series(self, hours: int, sensor: str | None,
                       max_points: int = MAX_HISTORY_POINTS
                       ) -> list[dict[str, Any]]:
        if self.storage is not None and self.storage.enabled:
            series = self.storage.history_series(hours, sensor, max_points)
            if series:
                return series
        return _history_series_from_temp_log(
            Path(self.cfg.log_dir) / "temperature.log",
            hours, sensor, max_points,
        )

    def logs(self, source: str, lines: int) -> list[str]:
        path = Path(self.cfg.log_dir) / LOG_SOURCES[source]
        raw = _read_tail(path, lines)
        if source == "temp":
            return [_format_temp_line(line) for line in raw]
        return raw

    def export_rows(self, start: str | None, end: str | None,
                    limit: int) -> list[tuple[int, str, str, float]]:
        if self.storage is None or not self.storage.enabled:
            raise RuntimeError("storage disabled")
        return self.storage.export_rows(start, end, limit)

    def metrics(self) -> str:
        return _metrics_from(self._snapshot(False))


class DemoDataSource(DataSource):
    demo = True

    def system_info(self) -> dict[str, str]:
        return dict(DEMO_SYSTEM_INFO)

    def api_data(self) -> dict[str, Any]:
        return demo_api_data()

    def history(self, hours: int, sensor: str | None) -> list[list[float]]:
        return demo_history(hours, sensor)

    def history_series(self, hours: int, sensor: str | None,
                       max_points: int = MAX_HISTORY_POINTS
                       ) -> list[dict[str, Any]]:
        return demo_history_series(hours, sensor, max_points)

    def logs(self, source: str, lines: int) -> list[str]:
        return demo_logs(source, lines)

    def export_rows(self, start: str | None, end: str | None,
                    limit: int) -> list[tuple[int, str, str, float]]:
        return demo_export_rows(start, end, limit)

    def metrics(self) -> str:
        return demo_metrics()


def _history_from_temp_log(path: Path, hours: int,
                           sensor: str | None) -> list[list[float]]:
    series = _history_series_from_temp_log(path, hours, sensor)
    points = [point for item in series for point in item["points"]]
    points.sort(key=lambda item: item[0])
    return points[-5000:]


def _history_series_from_temp_log(path: Path, hours: int, sensor: str | None,
                                  max_points: int) -> list[dict[str, Any]]:
    if not path.exists():
        return []
    hours = max(1, int(hours))
    max_points = max(10, int(max_points))
    cutoff = time.time() - hours * 3600
    bucket = max(1, (hours * 3600) // max_points)
    series: dict[tuple[str, str], dict[int, list[float]]] = {}
    try:
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for line in fh:
                try:
                    record = json.loads(line)
                    if sensor and record.get("sensor") != sensor:
                        continue
                    stamp = datetime.strptime(
                        record["ts"], "%Y-%m-%dT%H:%M:%SZ"
                    ).replace(tzinfo=timezone.utc).timestamp()
                    if stamp < cutoff:
                        continue
                    key = (str(record.get("sensor") or ""),
                           str(record.get("label") or ""))
                    slot = (int(stamp) // bucket) * bucket
                    entry = series.setdefault(key, {}).setdefault(slot, [0.0, 0])
                    entry[0] += float(record["c"])
                    entry[1] += 1
                except (ValueError, KeyError, TypeError):
                    continue
    except OSError:
        return []
    result: list[dict[str, Any]] = []
    for (name, label), buckets in list(series.items())[:MAX_HISTORY_SERIES]:
        points = [[stamp, round(total / count, 2)]
                  for stamp, (total, count) in sorted(buckets.items())]
        result.append({"sensor": name, "label": label,
                       "points": points[:max_points]})
    return result


def _metrics_from(data: dict[str, Any]) -> str:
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
    return "\n".join(lines) + "\n"


__all__ = [
    "DataSource", "RealDataSource", "DemoDataSource", "LOG_SOURCES",
    "MAX_LOG_LINES", "MAX_EXPORT_ROWS", "MAX_HISTORY_POINTS",
    "MAX_HISTORY_SERIES",
]
