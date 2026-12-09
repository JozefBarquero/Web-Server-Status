#!/usr/bin/env python3
"""server-monitor entry point.

Thin orchestrator: configuration -> logging -> account checks -> GUI/headless.
Run with no arguments for the safe defaults (loopback bind, login required).

Management commands (do not start the web server)::

    python monitor.py --init-admin admin
    python monitor.py --reset-password admin
"""
from __future__ import annotations

import getpass
import os
import sys

from authdb import AuthDB, GUEST_USERNAME
from cli import VERSION
from config import load_config
from logger import setup_logging
from runtime_settings import RuntimeSettings


def _read_password(cfg, *, confirm: bool) -> str:
    if cfg.password_stdin:
        line = sys.stdin.readline()
        if not line:
            raise ValueError("no password received on stdin")
        return line.rstrip("\r\n")
    first = getpass.getpass("Password: ")
    if confirm:
        second = getpass.getpass("Repeat password: ")
        if first != second:
            raise ValueError("passwords do not match")
    return first


def _write(message: str) -> None:
    sys.stderr.write(message + "\n")


def _init_admin(cfg, authdb: AuthDB) -> int:
    if authdb.has_admin():
        _write("FATAL: an active administrator already exists; use the admin panel")
        return 2
    username = cfg.init_admin.strip()
    try:
        password = _read_password(cfg, confirm=not cfg.password_stdin)
        user = authdb.create_user(
            username=username,
            display_name=username,
            role="admin",
            password=password,
            must_change_password=False,
        )
    except (ValueError, OSError) as exc:
        _write(f"FATAL: {exc}")
        return 2
    _write(f"Administrator {user['username']!r} created in {authdb.path}")
    return 0


def _reset_password(cfg, authdb: AuthDB) -> int:
    username = cfg.reset_password.strip()
    if username.lower() == GUEST_USERNAME.lower():
        _write("FATAL: the guest password is fixed by design")
        return 2
    try:
        user = next(
            (item for item in authdb.list_users()
             if item["username"].lower() == username.lower()), None
        )
        if user is None:
            _write(f"FATAL: user {username!r} does not exist")
            return 2
        password = _read_password(cfg, confirm=not cfg.password_stdin)
        authdb.set_password(int(user["id"]), password,
                            must_change_password=False)
        authdb.delete_user_sessions(int(user["id"]))
    except (ValueError, OSError) as exc:
        _write(f"FATAL: {exc}")
        return 2
    _write(f"Password reset for {user['username']!r}; sessions revoked")
    return 0


def main(argv: list[str] | None = None) -> int:
    cfg = load_config(sys.argv[1:] if argv is None else argv)
    log = setup_logging(cfg)
    log.info("server-monitor %s starting", VERSION)

    if os.environ.get("MONITOR_AUTH_TOKEN") or os.environ.get("MONITOR_AUTH_MODE"):
        log.warning(
            "MONITOR_AUTH_TOKEN/MONITOR_AUTH_MODE are obsolete and ignored; "
            "accounts now live in %s", cfg.auth_db,
        )

    try:
        authdb = AuthDB(cfg)
    except Exception as exc:
        log.error("cannot initialise auth database: %s", exc)
        return 2

    if cfg.init_admin:
        return _init_admin(cfg, authdb)
    if cfg.reset_password:
        return _reset_password(cfg, authdb)

    if not authdb.has_admin():
        log.error(
            "no active administrator account. Create one with: "
            "python monitor.py --init-admin <username>"
        )
        authdb.close()
        return 2

    settings = RuntimeSettings(cfg, authdb)
    settings.load()

    if cfg.no_gui or not os.environ.get("DISPLAY"):
        if not cfg.no_gui:
            log.warning("DISPLAY no detectado; forzando --no-gui")
        from headless import run
        return run(cfg, authdb, settings)

    try:
        from gui import run
        return run(cfg, authdb, settings)
    except Exception:
        log.exception("GUI unavailable; falling back to headless mode")
        from headless import run
        return run(cfg, authdb, settings)


if __name__ == "__main__":
    sys.exit(main())
