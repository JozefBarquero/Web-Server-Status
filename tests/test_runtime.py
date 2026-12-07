from __future__ import annotations

import signal

import pytest

import monitor
from config import Config
from headless import HeadlessApp


def _cfg(tmp_path, **overrides) -> Config:
    cfg = Config(
        auth_mode="none",
        auth_token="",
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


def test_main_returns_headless_without_display(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.delenv("DISPLAY", raising=False)
    calls = []
    monkeypatch.setattr("headless.run", lambda c: calls.append(c) or 0)
    assert monitor.main([]) == 0
    assert calls == [cfg]


def test_main_gui_when_display_present(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path, no_gui=False)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.setenv("DISPLAY", ":0")
    calls = []
    monkeypatch.setattr("gui.run", lambda c: calls.append(c) or 0)
    assert monitor.main([]) == 0
    assert calls == [cfg]


def test_main_falls_back_when_gui_fails(tmp_path, monkeypatch):
    cfg = _cfg(tmp_path, no_gui=False)
    monkeypatch.setattr(monitor, "load_config", lambda argv: cfg)
    monkeypatch.setenv("DISPLAY", ":0")

    def boom(_cfg):
        raise RuntimeError("no Tk")

    monkeypatch.setattr("gui.run", boom)
    calls = []
    monkeypatch.setattr("headless.run", lambda c: calls.append(c) or 0)
    assert monitor.main([]) == 0
    assert calls == [cfg]


def test_headless_signal_handler_sets_event(tmp_path):
    app = HeadlessApp(_cfg(tmp_path))
    app._handle_signal(signal.SIGTERM, None)
    assert app.stop_event.is_set()
    app.storage.close()


def test_headless_install_and_restore_handlers(tmp_path):
    app = HeadlessApp(_cfg(tmp_path))
    original = signal.getsignal(signal.SIGTERM)
    app.install_signal_handlers()
    assert signal.getsignal(signal.SIGTERM) == app._handle_signal
    app.restore_signal_handlers()
    assert signal.getsignal(signal.SIGTERM) == original
    app.storage.close()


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
