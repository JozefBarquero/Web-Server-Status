from __future__ import annotations

import io
import signal

import pytest

import monitor
from authdb import AuthDB, GUEST_PASSWORD, GUEST_USERNAME
from config import Config
from headless import HeadlessApp


def _cfg(tmp_path, **overrides) -> Config:
    cfg = Config(
        auth_db=str(tmp_path / "auth.db"),
        no_gui=True,
        log_dir=str(tmp_path / "logs"),
        sqlite_path=str(tmp_path / "history.db"),
        storage_enabled=False,
        channels=[],
        rate_limit_per_min=1000,
        port=0,
    )
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def _seed_admin(cfg: Config, username: str = "admin") -> AuthDB:
    db = AuthDB(cfg)
    db.create_user(username, "Admin", "admin", "Admin-Password-123",
                   must_change_password=False)
    return db


def test_main_fails_closed_without_admin(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.delenv("DISPLAY", raising=False)
    assert monitor.main([]) == 2
    db = AuthDB(cfg)
    assert not db.has_admin()
    db.close()


def test_init_admin_with_stdin(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path, init_admin="root", password_stdin=True)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.setattr("sys.stdin", io.StringIO("Root-Password-123\n"))
    assert monitor.main([]) == 0
    db = AuthDB(cfg)
    assert db.has_admin()
    assert db.verify_credentials("root", "Root-Password-123")
    db.close()


def test_init_admin_refuses_when_admin_exists(tmp_path, monkeypatch):
    db = _seed_admin(_cfg(tmp_path))
    db.close()
    cfg = _cfg(tmp_path, init_admin="second", password_stdin=True)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.setattr("sys.stdin", io.StringIO("Second-Password-123\n"))
    assert monitor.main([]) == 2


def test_reset_password(tmp_path, monkeypatch):
    db = _seed_admin(_cfg(tmp_path))
    db.close()
    cfg = _cfg(tmp_path, reset_password="admin", password_stdin=True)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.setattr("sys.stdin", io.StringIO("New-Admin-Password-123\n"))
    assert monitor.main([]) == 0
    db = AuthDB(cfg)
    assert db.verify_credentials("admin", "New-Admin-Password-123")
    db.close()


def test_reset_password_refuses_guest(tmp_path, monkeypatch):
    db = _seed_admin(_cfg(tmp_path))
    db.close()
    cfg = _cfg(tmp_path, reset_password=GUEST_USERNAME, password_stdin=True)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.setattr("sys.stdin", io.StringIO("Guest-Password-123\n"))
    assert monitor.main([]) == 2


def test_main_returns_headless_without_display(tmp_path, monkeypatch):
    db = _seed_admin(_cfg(tmp_path))
    db.close()
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.delenv("DISPLAY", raising=False)
    calls = []
    monkeypatch.setattr(
        "headless.run",
        lambda c, a=None, s=None: calls.append((c, a, s)) or 0,
    )
    assert monitor.main([]) == 0
    assert calls and calls[0][0] is cfg
    assert calls[0][1] is not None
    assert calls[0][2] is not None


def test_main_gui_when_display_present(tmp_path, monkeypatch):
    db = _seed_admin(_cfg(tmp_path))
    db.close()
    cfg = _cfg(tmp_path, no_gui=False)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.setenv("DISPLAY", ":0")
    calls = []
    monkeypatch.setattr(
        "gui.run", lambda c, a=None, s=None: calls.append((c, a, s)) or 0
    )
    assert monitor.main([]) == 0
    assert calls and calls[0][0] is cfg


def test_main_falls_back_when_gui_fails(tmp_path, monkeypatch):
    db = _seed_admin(_cfg(tmp_path))
    db.close()
    cfg = _cfg(tmp_path, no_gui=False)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.setenv("DISPLAY", ":0")

    def boom(*args, **kwargs):
        raise RuntimeError("no display toolkit")

    monkeypatch.setattr("gui.run", boom)
    calls = []
    monkeypatch.setattr(
        "headless.run", lambda c, a=None, s=None: calls.append((c, a, s)) or 0
    )
    assert monitor.main([]) == 0
    assert calls and calls[0][0] is cfg


def test_headless_signal_handler_sets_event(tmp_path):
    app = HeadlessApp(_cfg(tmp_path))
    app._handle_signal(signal.SIGTERM, None)
    assert app.stop_event.is_set()
    app.storage.close()
    app.authdb.close()


def test_headless_install_and_restore_handlers(tmp_path):
    app = HeadlessApp(_cfg(tmp_path))
    original = signal.getsignal(signal.SIGTERM)
    app.install_signal_handlers()
    assert signal.getsignal(signal.SIGTERM) == app._handle_signal
    app.restore_signal_handlers()
    assert signal.getsignal(signal.SIGTERM) == original
    app.storage.close()
    app.authdb.close()


def test_headless_run_shuts_down(tmp_path, monkeypatch):
    app = HeadlessApp(_cfg(tmp_path))

    class FakeServer:
        def __init__(self):
            self.shutdown_called = False
            self.closed = False

        def serve_forever(self):
            return None

        def shutdown(self):
            self.shutdown_called = True

        def server_close(self):
            self.closed = True

    fake = FakeServer()
    app.server = fake
    monkeypatch.setattr(app.engine, "monitor_loop", lambda interval=30: None)
    monkeypatch.setattr(app.engine, "send_lifecycle", lambda *a, **k: None)
    monkeypatch.setattr(app.engine, "send_recovery", lambda *a, **k: None)
    app.stop_event.set()
    assert app.run() == 0
    assert fake.shutdown_called and fake.closed
