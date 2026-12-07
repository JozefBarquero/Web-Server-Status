"""Optional SQLite history storage.

Writes are serialised with a lock and connections use
``check_same_thread=False`` because the HTTP server is threaded.  Any failure
degrades to "storage disabled" with a warning: the monitor must keep running.
"""
from __future__ import annotations

import os
import sqlite3
import threading
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

from collectors import SensorReading
from logger import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from alerts import Alert
    from config import Config

log_system = get_logger("system")

SCHEMA = """
CREATE TABLE IF NOT EXISTS temperatures (
    ts INTEGER NOT NULL, sensor TEXT, label TEXT, c REAL,
    PRIMARY KEY (ts, sensor, label)
);
CREATE TABLE IF NOT EXISTS alerts (
    ts INTEGER, level TEXT, sensor TEXT, temp REAL, message TEXT
);
CREATE TABLE IF NOT EXISTS requests (
    ts INTEGER, ip TEXT, path TEXT, status INTEGER, ms REAL
);
CREATE INDEX IF NOT EXISTS idx_temp_ts ON temperatures(ts);
CREATE INDEX IF NOT EXISTS idx_alert_ts ON alerts(ts);
"""


def _fallback_db_path() -> Path:
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(data) / "server-monitor" / "history.db"


class Storage:
    """Small, dependency-free persistence layer."""

    def __init__(self, cfg: "Config") -> None:
        self.cfg = cfg
        self.conn: sqlite3.Connection | None = None
        self.path: str = ""
        self._lock = threading.Lock()
        self._stop = threading.Event()
        if not cfg.storage_enabled:
            log_system.info("storage disabled by configuration")
            return
        self._open(Path(os.path.expanduser(cfg.sqlite_path)))

    @property
    def enabled(self) -> bool:
        return self.conn is not None

    def _open(self, preferred: Path) -> None:
        candidates = [preferred]
        if preferred != _fallback_db_path():
            candidates.append(_fallback_db_path())
        for candidate in candidates:
            try:
                candidate.parent.mkdir(parents=True, exist_ok=True)
                conn = sqlite3.connect(str(candidate),
                                       check_same_thread=False, timeout=5)
                conn.executescript(SCHEMA)
                conn.commit()
                self.conn = conn
                self.path = str(candidate)
                log_system.info("storage enabled at %s", self.path)
                return
            except (OSError, sqlite3.Error) as exc:
                log_system.warning("storage unavailable at %s: %s",
                                   candidate, exc)
        log_system.warning("WARN storage disabled; continuing with plain logs")

    # ------------------------------------------------------------------ writes
    def insert_temperatures(self, readings: Iterable[SensorReading],
                            ts: int | None = None) -> None:
        if self.conn is None:
            return
        stamp = int(time.time()) if ts is None else int(ts)
        rows = [(stamp, r.sensor, r.label, float(r.celsius))
                for r in readings]
        if not rows:
            return
        with self._lock:
            try:
                self.conn.executemany(
                    "INSERT OR REPLACE INTO temperatures(ts,sensor,label,c) "
                    "VALUES (?,?,?,?)", rows,
                )
                self.conn.commit()
            except sqlite3.Error as exc:
                log_system.warning("temperature insert failed: %s", exc)

    def insert_alert(self, alert: "Alert") -> None:
        if self.conn is None:
            return
        with self._lock:
            try:
                self.conn.execute(
                    "INSERT INTO alerts(ts,level,sensor,temp,message) "
                    "VALUES (?,?,?,?,?)",
                    (int(alert.ts), alert.level, alert.sensor,
                     float(alert.temp), alert.message),
                )
                self.conn.commit()
            except sqlite3.Error as exc:
                log_system.warning("alert insert failed: %s", exc)

    def insert_request(self, ts: float, ip: str, path: str, status: int,
                       ms: float) -> None:
        if self.conn is None:
            return
        with self._lock:
            try:
                self.conn.execute(
                    "INSERT INTO requests(ts,ip,path,status,ms) "
                    "VALUES (?,?,?,?,?)",
                    (int(ts), ip, path, int(status), float(ms)),
                )
                self.conn.commit()
            except sqlite3.Error as exc:
                log_system.warning("request insert failed: %s", exc)

    # ------------------------------------------------------------------- reads
    def history(self, hours: int = 24,
                sensor: str | None = None) -> list[list[float]]:
        """Return ``[[unix_ts, celsius], ...]`` for the last ``hours``."""
        if self.conn is None:
            return []
        cutoff = int(time.time()) - max(1, int(hours)) * 3600
        query = ("SELECT ts, c FROM temperatures WHERE ts >= ?")
        params: list[Any] = [cutoff]
        if sensor:
            query += " AND sensor = ?"
            params.append(sensor)
        query += " ORDER BY ts ASC"
        with self._lock:
            try:
                rows = self.conn.execute(query, params).fetchall()
            except sqlite3.Error as exc:
                log_system.warning("history query failed: %s", exc)
                return []
        return [[int(row[0]), round(float(row[1]), 2)] for row in rows]

    def export_rows(self, start: str | None = None, end: str | None = None,
                    limit: int = 100_000) -> list[tuple[int, str, str, float]]:
        if self.conn is None:
            return []
        query = "SELECT ts,sensor,label,c FROM temperatures"
        clauses: list[str] = []
        params: list[Any] = []
        if start:
            clauses.append("ts >= ?")
            params.append(int(_parse_iso(start)))
        if end:
            clauses.append("ts <= ?")
            params.append(int(_parse_iso(end)))
        if clauses:
            query += " WHERE " + " AND ".join(clauses)
        query += " ORDER BY ts ASC LIMIT ?"
        params.append(limit + 1)
        with self._lock:
            try:
                return list(self.conn.execute(query, params).fetchall())
            except sqlite3.Error as exc:
                log_system.warning("export query failed: %s", exc)
                return []

    def purge_older_than(self, days: int) -> int:
        if self.conn is None:
            return 0
        cutoff = int(time.time()) - max(1, int(days)) * 86400
        removed = 0
        with self._lock:
            try:
                for table in ("temperatures", "alerts", "requests"):
                    cursor = self.conn.execute(
                        f"DELETE FROM {table} WHERE ts < ?", (cutoff,))
                    removed += cursor.rowcount if cursor.rowcount > 0 else 0
                self.conn.commit()
            except sqlite3.Error as exc:
                log_system.warning("retention purge failed: %s", exc)
        if removed:
            log_system.info("purged %s old rows", removed)
        return removed

    # --------------------------------------------------------------- retention
    def start_retention_thread(self) -> None:
        if not self.enabled:
            return
        thread = threading.Thread(target=self._retention_loop,
                                  name="retention", daemon=True)
        thread.start()

    def _retention_loop(self) -> None:
        while not self._stop.wait(86400):
            self.purge_older_than(self.cfg.retention_days)

    def stop(self) -> None:
        self._stop.set()

    def close(self) -> None:
        self.stop()
        if self.conn is not None:
            with self._lock:
                try:
                    self.conn.close()
                finally:
                    self.conn = None


def _parse_iso(value: str) -> float:
    raw = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return float(value)


def iso_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iso_days_ago(days: int) -> str:
    return (datetime.now(timezone.utc) - timedelta(days=days)).strftime(
        "%Y-%m-%dT%H:%M:%SZ")


__all__ = ["Storage", "iso_now", "iso_days_ago"]
