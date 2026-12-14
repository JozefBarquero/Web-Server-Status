"""Threaded HTTP(S) server for the dashboard and API."""
from __future__ import annotations

import ssl
import sys
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import TYPE_CHECKING, Any

from logger import get_logger
from web.auth import hsts_enabled
from web.http_utils import json_response, send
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
    ssl_context: ssl.SSLContext | None = None
    handshake_timeout = 10.0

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

    def finish_request(self, request: Any, client_address: Any) -> None:
        """Perform the TLS handshake in the worker thread, never in accept()."""
        if self.ssl_context is None:
            super().finish_request(request, client_address)
            return
        try:
            request.settimeout(self.handshake_timeout)
            tls_request = self.ssl_context.wrap_socket(
                request, server_side=True, do_handshake_on_connect=True
            )
        except (ssl.SSLError, OSError):
            return
        try:
            super().finish_request(tls_request, client_address)
        finally:
            try:
                tls_request.close()
            except OSError:
                pass

    def handle_error(self, request: Any, client_address: Any) -> None:
        """Client disconnects are routine; do not print tracebacks for them."""
        exc = sys.exc_info()[1]
        if isinstance(exc, (ConnectionError, TimeoutError, ssl.SSLError)):
            log_system.debug("client connection ended: %s", exc)
            return
        super().handle_error(request, client_address)


class MonitorHandler(BaseHTTPRequestHandler):
    """Thin adapter: all routing lives in :class:`web.routes.Routes`."""

    server_version = "server-monitor"
    sys_version = ""
    protocol_version = "HTTP/1.1"
    timeout = 10

    def version_string(self) -> str:
        return self.server_version

    def _handle(self) -> None:
        self._t0 = time.perf_counter()
        self._status = 0
        self._response_started = False
        try:
            self.server.routes.handle(self)  # type: ignore[attr-defined]
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            log_system.exception("unhandled request error")
            if not self._response_started:
                try:
                    json_response(
                        self, 500, {"error": "internal error"},
                        head_only=getattr(self, "command", "") == "HEAD",
                        hsts=bool(getattr(self, "_hsts", False)), close=True,
                    )
                except Exception:
                    log_system.exception("could not send error response")

    def do_GET(self) -> None:  # noqa: N802 - http.server API
        self._handle()

    def do_HEAD(self) -> None:  # noqa: N802
        self._handle()

    def _method_not_allowed(self) -> None:
        self._hsts = hsts_enabled(self.server.cfg, self)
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
        self._hsts = hsts_enabled(self.server.cfg, self)
        send(self, 204, b"", extra={"Allow": "GET, HEAD, POST"}, close=True)

    def send_response(self, code: int, message: str | None = None) -> None:
        self._status = code
        self._response_started = True
        self.log_request(code)
        self.send_response_only(code, message)
        self.send_header("Date", self.date_time_string())

    def send_error(self, code: int, message: str | None = None,
                   explain: str | None = None) -> None:
        hsts = bool(getattr(self, "_hsts", False))
        cfg = getattr(getattr(self, "server", None), "cfg", None)
        if cfg is not None and getattr(self, "headers", None) is not None:
            hsts = hsts_enabled(cfg, self)
        json_response(
            self, int(code), {"error": message or "request error"},
            head_only=getattr(self, "command", "") == "HEAD",
            hsts=hsts, close=True,
        )

    def log_message(self, fmt: str, *args: Any) -> None:
        """Real access log: never includes request headers or tokens."""
        elapsed_ms = (time.perf_counter() - getattr(self, "_t0", time.perf_counter())) * 1000
        status = getattr(self, "_status", 0)
        headers = getattr(self, "headers", None)
        user_agent = (headers.get("User-Agent", "-") if headers else "-") or "-"
        ip = getattr(self, "_client_ip", None) or self.client_address[0]
        command = getattr(self, "command", None) or "-"
        path = getattr(self, "path", None) or "-"

        def clean(value: str, limit: int) -> str:
            return "".join(char if char.isprintable() else "?"
                           for char in str(value))[:limit]

        log_access.info('%s %s %s %s %.1fms "%s"', ip,
                        clean(command, 32), clean(path, 2048), status,
                        elapsed_ms, clean(user_agent, 512))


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
        server.ssl_context = context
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
