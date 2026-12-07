#!/usr/bin/env python3
"""server-monitor 2.0 entry point.

Thin orchestrator: configuration -> logging -> GUI or headless runtime.
Run with no arguments for the safe defaults (loopback bind, auth required).
"""
from __future__ import annotations

import os
import sys

from cli import VERSION
from config import load_config
from logger import setup_logging


def main(argv: list[str] | None = None) -> int:
    cfg = load_config(sys.argv[1:] if argv is None else argv)
    log = setup_logging(cfg)
    log.info("server-monitor %s starting", VERSION)

    if cfg.no_gui or not os.environ.get("DISPLAY"):
        if not cfg.no_gui:
            log.warning("DISPLAY no detectado; forzando --no-gui")
        from headless import run
        return run(cfg)

    try:
        from gui import run
        return run(cfg)
    except Exception:
        log.exception("GUI unavailable; falling back to headless mode")
        from headless import run
        return run(cfg)


if __name__ == "__main__":
    sys.exit(main())
