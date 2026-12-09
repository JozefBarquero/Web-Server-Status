"""Logging setup: four rotating, non-propagating loggers.

``system``  -> system.log        size 5 MB x 5
``access``  -> access.log        daily x 7
``alerts``  -> alerts.log        daily x 7
``temp``    -> temperature.log   size 20 MB x 10, JSON Lines

Every logger also writes to stderr so journald / docker logs work out of the
box.  If the configured directory is not writable (for example because a
regular user cannot create ``/var/log/server-monitor``) we fall back to the
XDG state directory instead of aborting.
"""
from __future__ import annotations

import json
import logging
import os
import sys
from datetime import datetime, timezone
from logging import Handler, Logger
from logging.handlers import RotatingFileHandler, TimedRotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from config import Config

LOG_FORMAT = "%(asctime)s | %(levelname)-7s | %(name)s | %(message)s"
DATE_FORMAT = "%Y-%m-%d %H:%M:%S"

_LOGGERS = ("system", "access", "alerts", "temp")


def _fallback_log_dir() -> Path:
    state = os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state")
    return Path(state) / "server-monitor" / "logs"


def resolve_log_dir(preferred: str) -> Path:
    """Return a writable log directory, falling back to the user's state dir."""
    candidates = [Path(os.path.expanduser(preferred)), _fallback_log_dir()]
    for candidate in candidates:
        try:
            candidate.mkdir(parents=True, exist_ok=True)
            probe = candidate / ".write-test"
            probe.write_text("", encoding="utf-8")
            probe.unlink()
            try:
                os.chmod(candidate, 0o700)
            except OSError:
                pass
            return candidate
        except OSError:
            continue
    # Last resort: current directory.  Never crash because of logging.
    try:
        fallback = Path.cwd() / "server-monitor-logs"
        fallback.mkdir(parents=True, exist_ok=True)
        return fallback
    except OSError:
        return Path.cwd()


def _remove_handlers(logger: Logger) -> None:
    for handler in list(logger.handlers):
        logger.removeHandler(handler)
        try:
            handler.close()
        except Exception:
            pass


def _console_handler(level: int) -> Handler:
    handler = logging.StreamHandler(sys.stderr)
    handler.setLevel(level)
    handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))
    return handler


def setup_logging(cfg: "Config") -> Logger:
    """Configure all loggers.  Idempotent: safe to call repeatedly (tests)."""
    os.umask(0o077)
    preferred = Path(os.path.expanduser(cfg.log_dir))
    log_dir = resolve_log_dir(cfg.log_dir)
    cfg.log_dir = str(log_dir)
    level = getattr(logging, cfg.log_level.upper(), logging.INFO)

    loggers: dict[str, Logger] = {}
    for name in _LOGGERS:
        logger = logging.getLogger(name)
        logger.setLevel(logging.DEBUG if name == "temp" else level)
        logger.propagate = False
        _remove_handlers(logger)
        loggers[name] = logger

    # system: size rotation 5 MB x 5
    system = loggers["system"]
    system.addHandler(_console_handler(level))
    try:
        system.addHandler(RotatingFileHandler(
            log_dir / "system.log", maxBytes=5 * 1024 * 1024, backupCount=5,
            encoding="utf-8",
        ))
    except OSError as exc:
        system.warning("system log file unavailable: %s", exc)
    for handler in system.handlers:
        handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))

    # access / alerts: daily rotation x 7
    for name, filename in (("access", "access.log"), ("alerts", "alerts.log")):
        logger = loggers[name]
        logger.addHandler(_console_handler(level))
        try:
            logger.addHandler(TimedRotatingFileHandler(
                log_dir / filename, when="midnight", backupCount=7,
                encoding="utf-8",
            ))
        except OSError as exc:
            logger.warning("%s log file unavailable: %s", name, exc)
        for handler in logger.handlers:
            handler.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))

    # temp: 20 MB x 10, JSONL payloads, DEBUG level
    temp = loggers["temp"]
    try:
        temp.addHandler(RotatingFileHandler(
            log_dir / "temperature.log", maxBytes=20 * 1024 * 1024,
            backupCount=10, encoding="utf-8",
        ))
        temp_handler = temp.handlers[-1]
        temp_handler.setFormatter(logging.Formatter("%(message)s"))
    except OSError as exc:
        temp.warning("temperature log file unavailable: %s", exc)
    console = _console_handler(level)
    console.setFormatter(logging.Formatter(LOG_FORMAT, DATE_FORMAT))
    temp.addHandler(console)

    system.info("Logging initialised in %s", log_dir)
    if preferred != log_dir:
        system.warning("WARN log dir %s not writable; using %s", preferred,
                       log_dir)
    return system


def get_logger(name: str) -> Logger:
    """Return an application logger by short name."""
    return logging.getLogger(name)


def log_temperature(sensor: str, label: str, celsius: float) -> None:
    """Append one JSONL record to temperature.log."""
    record = {
        "ts": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "sensor": sensor,
        "label": label,
        "c": round(float(celsius), 2),
    }
    get_logger("temp").debug(json.dumps(record, separators=(",", ":")))


__all__ = ["setup_logging", "get_logger", "log_temperature", "resolve_log_dir"]
