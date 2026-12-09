"""Threaded HTTP(S) server for the dashboard and API."""
from __future__ import annotations

import ssl
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

from logger import get_logger
from web.http_utils import send
from web.routes import Routes

if TYPE_CHECKING:  # pragma: no cover
    from authdb import AuthDB
    from config import Config
    from runtime_settings import RuntimeSettings
    from storage import Storage

log_system = get_logger("system")
log_access = get_logger("access")


class MonitorHTTPServer(ThreadingHTTPServer):
    """Threading server with graceful reuse and daemon worker threads."""

    daemon_threads = True
    allow_reuse_address = True
    request_queue_size = 64

    def __init__(self, address: tuple[str, int], handler: type,
                 cfg: "Config", storage: "Storage | None" = None,
                 engine: Any = None, authdb: "AuthDB | None" = None,
                 settings: "RuntimeSettings | None" = None) -> None:
        self.cfg = cfg
        self.storage = storage
        self.engine = engine
        self.authdb = authdb
        self.settings = settings
        super().__init__(address, handler)
        # One router per server: its template caches and data source are reused
        # by every worker thread.
        self.routes = Routes(cfg, storage, engine, authdb, settings)

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Client disconnects are routine; do not print tracebacks for them."""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError, ssl.SSLError)):
            log_system.debug("client connection ended: %s", exc)
            return
        super().handle_error(request, client_address)


class MonitorHandler(BaseHTTPRequestHandler):
    """Thin adapter: all routing lives in :class:`web.routes.Routes`."""

    server_version = "server-monitor/3.0"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 10

    def version_string(self) -> str:
        return self.server_version

    def _handle(self) -> None:
        self._t0 = time.perf_counter()
        self._status = 0
        self.server.routes.handle(self)  # type: ignore[attr-defined]

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        self._handle()

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle()

    def _method_not_allowed(self) -> None:
        send(self, 405, "method not allowed",
             extra={"Allow": "GET, HEAD, POST"},
             head_only=self.command == "HEAD", close=True)

    def do_POST(self) -> None:  # noqa: N802
        self._handle()

    def do_PUT(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_DELETE(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_PATCH(self) -> None:  # noqa: N802
        self._method_not_allowed()

    def do_OPTIONS(self) -> None:  # noqa: N802
        send(self, 204, b"", extra={"Allow": "GET, HEAD, POST"}, close=True)

    def send_response(self, code: int, message: str | None = None) -> None:
        self._status = code
        super().send_response(code, message)

    def log_message(self, fmt: str, *args: Any) -> None:
        """Real access log: never includes request headers or tokens."""
        elapsed_ms = (time.perf_counter() - getattr(self, "_t0", time.perf_counter())) * 1000
        status = getattr(self, "_status", 0)
        user_agent = self.headers.get("User-Agent", "-") or "-"
        ip = getattr(self, "_client_ip", None) or self.client_address[0]
        log_access.info('%s %s %s %s %.1fms "%s"', ip, self.command[:32],
                        (self.path or "-")[:2048], status, elapsed_ms,
                        user_agent[:512])


def create_server(cfg: "Config", storage: "Storage | None" = None,
                  engine: Any = None, port: int | None = None,
                  host: str | None = None,
                  authdb: "AuthDB | None" = None,
                  settings: "RuntimeSettings | None" = None) -> MonitorHTTPServer:
    """Create (but do not start) the HTTP server, applying TLS if configured."""
    address = (host or cfg.bind, cfg.port if port is None else port)
    server = MonitorHTTPServer(address, MonitorHandler, cfg, storage, engine,
                               authdb, settings)
    if cfg.tls_enabled:
        context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        context.minimum_version = ssl.TLSVersion.TLSv1_2
        context.load_cert_chain(cfg.tls_cert, cfg.tls_key)
        server.socket = context.wrap_socket(server.socket, server_side=True)
        log_system.info("TLS enabled (minimum TLSv1.2)")
    log_system.info("HTTP server listening on %s://%s:%s",
                    "https" if cfg.tls_enabled else "http",
                    address[0], address[1])
    return server


def start_server(cfg: "Config", storage: "Storage | None" = None,
                 engine: Any = None, authdb: "AuthDB | None" = None,
                 settings: "RuntimeSettings | None" = None) -> MonitorHTTPServer:
    """v1-compatible blocking entry point."""
    server = create_server(cfg, storage, engine, authdb=authdb, settings=settings)
    try:
        server.serve_forever()
    finally:
        server.server_close()
    return server


__all__ = ["MonitorHTTPServer", "MonitorHandler", "create_server", "start_server"]
