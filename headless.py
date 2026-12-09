"""Headless runtime: HTTP server + alert loop + clean signal handling."""
from __future__ import annotations

import signal
import threading
from typing import TYPE_CHECKING

from alerts import AlertEngine, TelegramBot
from authdb import AuthDB
from collectors import get_ip
from logger import get_logger
from runtime_settings import RuntimeSettings
from storage import Storage
from web.server import create_server

if TYPE_CHECKING:  # pragma: no cover
    from config import Config

log_system = get_logger("system")


class HeadlessApp:
    """Owns every long-lived component and shuts them down in order."""

    def __init__(self, cfg: "Config", authdb: "AuthDB | None" = None,
                 settings: "RuntimeSettings | None" = None) -> None:
        self.cfg = cfg
        self.stop_event = threading.Event()
        self.storage = Storage(cfg)
        self.authdb = authdb or AuthDB(cfg)
        if settings is None:
            settings = RuntimeSettings(cfg, self.authdb)
            settings.load()
        self.settings = settings
        self.engine = AlertEngine(cfg, self.storage)
        self.bot = TelegramBot(cfg)
        self.settings.attach(self.engine, self.bot)
        self.server = create_server(cfg, self.storage, self.engine,
                                    authdb=self.authdb, settings=self.settings)
        self._old_handlers: dict[int, object] = {}
        self._bot_thread: threading.Thread | None = None

    def install_signal_handlers(self) -> None:
        for signum in (signal.SIGTERM, signal.SIGINT):
            try:
                self._old_handlers[signum] = signal.getsignal(signum)
                signal.signal(signum, self._handle_signal)
                log_system.debug("installed handler for %s -> %r", signum,
                                 signal.getsignal(signum))
            except (ValueError, OSError) as exc:  # not main thread / unsupported
                log_system.warning("cannot install handler for %s: %s",
                                   signum, exc)

    def restore_signal_handlers(self) -> None:
        for signum, handler in self._old_handlers.items():
            try:
                signal.signal(signum, handler)  # type: ignore[arg-type]
            except (ValueError, OSError):
                continue

    def _handle_signal(self, signum: int, frame: object) -> None:
        try:
            name = signal.Signals(signum).name
        except ValueError:  # pragma: no cover
            name = str(signum)
        log_system.info("Señal %s recibida; apagando", name)
        self.stop_event.set()

    def run(self) -> int:
        self.install_signal_handlers()
        self.storage.start_retention_thread()

        server_thread = threading.Thread(
            target=self.server.serve_forever, name="http-server", daemon=True,
        )
        server_thread.start()

        monitor_thread = threading.Thread(
            target=self.engine.monitor_loop, kwargs={"interval": 30},
            name="temperature-monitor", daemon=True,
        )
        monitor_thread.start()
        self._bot_thread = self.bot.start(self.stop_event)

        ip = get_ip()
        self.engine.send_lifecycle("started", ip, self.cfg.port)
        log_system.info("server-monitor ready at http://%s:%s", ip,
                        self.cfg.port)

        try:
            while not self.stop_event.wait(1.0):
                pass
        finally:
            log_system.info("Shutting down: stopping HTTP server and monitor")
            # Never let an unreachable webhook delay shutdown beyond ~2 s.
            recovery = threading.Thread(
                target=self.engine.send_recovery,
                args=("monitor detenido",), name="shutdown-alert", daemon=True,
            )
            recovery.start()
            recovery.join(timeout=2.0)
            self.bot.stop()
            if self._bot_thread is not None:
                self._bot_thread.join(timeout=1.0)
            self.engine.stop()
            self.server.shutdown()
            self.server.server_close()
            server_thread.join(timeout=3)
            monitor_thread.join(timeout=3)
            self.storage.close()
            self.authdb.close()
            self.restore_signal_handlers()
        return 0


def run(cfg: "Config", authdb: "AuthDB | None" = None,
        settings: "RuntimeSettings | None" = None) -> int:
    return HeadlessApp(cfg, authdb, settings).run()


__all__ = ["HeadlessApp", "run"]
