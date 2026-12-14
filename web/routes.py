"""Request routing for dashboard, data APIs, login and administration.

All authorization decisions happen here, before a handler runs.  The guest role
is routed to :class:`web.datasource.DemoDataSource`; that is the only data path
a guest can reach, so real collectors are never invoked for demo sessions.
"""
from __future__ import annotations

import html
import re
from pathlib import Path
from typing import TYPE_CHECKING, Any
from urllib.parse import parse_qs, unquote, urlparse

from cli import VERSION
from logger import get_logger
from web.admin_routes import AdminAPI
from web.assets import STATIC_FILES, serve_static
from web.auth import (
    AuthError, authenticate, get_client_ip, hsts_enabled, rate_limit,
    require_csrf, require_role,
)
from web.auth_routes import AuthAPI
from web.datasource import (
    LOG_SOURCES, MAX_EXPORT_ROWS, MAX_HISTORY_POINTS, MAX_HISTORY_SERIES,
    MAX_LOG_LINES, DemoDataSource, RealDataSource,
)
from web.http_utils import (
    HTTPRequestError, MAX_AUTH_BODY, MAX_BODY, SECURITY_HEADERS, bad_request,
    json_response, read_body, redirect, send,
)
from web.i18n import request_lang, role_label, translate

if TYPE_CHECKING:  # pragma: no cover
    from authdb import AuthDB
    from config import Config
    from runtime_settings import RuntimeSettings
    from storage import Storage

log_system = get_logger("system")

MAX_HISTORY_HOURS = 24 * 30

_DEMO_BANNER = (
    '<div class="demo-banner" role="alert">'
    '<strong data-i18n="demo.title">{title}</strong> '
    '<span data-i18n="demo.body">{body}</span>'
    '</div>'
)


def _demo_banner(lang: str) -> str:
    return _DEMO_BANNER.format(
        title=html.escape(translate(lang, "demo.title")),
        body=html.escape(translate(lang, "demo.body")),
    )


class Routes:
    def __init__(self, cfg: "Config", storage: "Storage | None" = None,
                 engine: Any = None, authdb: "AuthDB | None" = None,
                 settings: "RuntimeSettings | None" = None) -> None:
        self.cfg = cfg
        self.storage = storage
        self.engine = engine
        self.authdb = authdb
        self.settings = settings
        self._index_cache: str | None = None
        self._admin_cache: str | None = None
        self.real_source = RealDataSource(cfg, storage)
        self.demo_source = DemoDataSource()
        self.auth_api = AuthAPI(cfg, authdb) if authdb is not None else None
        self.admin_api = (
            AdminAPI(cfg, authdb, settings)
            if authdb is not None and settings is not None else None
        )

    # ------------------------------------------------------------------ entry
    def handle(self, handler: Any) -> None:
        handler._hsts = hsts_enabled(self.cfg, handler)
        head_only = handler.command == "HEAD"
        method = handler.command.upper()

        parsed = urlparse(handler.path)
        raw_path = parsed.path or "/"
        decoded = unquote(raw_path)
        if "\x00" in decoded or "%00" in raw_path.lower() \
                or ".." in decoded or "\\" in decoded:
            bad_request(handler, "invalid path", head_only, close=True)
            return

        ip = get_client_ip(handler, self.cfg)
        handler._client_ip = ip
        public_asset = decoded.startswith("/static/") \
            or decoded == "/favicon.ico"
        if decoded != "/healthz" and not public_asset \
                and not rate_limit(ip, self.cfg.rate_limit_per_min):
            json_response(handler, 429, {"error": "rate limit exceeded"},
                          {"Retry-After": "60"}, head_only,
                          hsts=hsts_enabled(self.cfg, handler), close=True)
            return

        announced = 0
        transfer = (handler.headers.get("Transfer-Encoding") or "").strip()
        if transfer:
            json_response(handler, 400,
                          {"error": "Transfer-Encoding is not supported"},
                          head_only, hsts=hsts_enabled(self.cfg, handler),
                          close=True)
            return
        raw_length = handler.headers.get("Content-Length")
        if raw_length is not None:
            try:
                announced = int(raw_length)
            except ValueError:
                json_response(handler, 400, {"error": "invalid Content-Length"},
                              head_only, hsts=hsts_enabled(self.cfg, handler),
                              close=True)
                return
            if announced < 0:
                json_response(handler, 400, {"error": "invalid Content-Length"},
                              head_only, hsts=hsts_enabled(self.cfg, handler),
                              close=True)
                return
            if announced > MAX_BODY:
                json_response(handler, 413, {"error": "payload too large"},
                              head_only, hsts=hsts_enabled(self.cfg, handler),
                              close=True)
                return

        body = b""
        if method == "POST":
            limit = MAX_AUTH_BODY if (
                decoded == "/login"
                or decoded.startswith("/api/admin/")
                or decoded == "/api/account/password"
                or decoded == "/logout"
            ) else MAX_BODY
            try:
                body = read_body(handler, limit)
            except HTTPRequestError as exc:
                json_response(handler, exc.status, {"error": str(exc)},
                              head_only, hsts=hsts_enabled(self.cfg, handler),
                              close=True)
                return
        elif method in {"GET", "HEAD"}:
            # Drain a rare GET/HEAD body so HTTP/1.1 keep-alive framing stays
            # correct instead of parsing those bytes as the next request.
            if announced:
                try:
                    read_body(handler, MAX_BODY)
                except HTTPRequestError as exc:
                    json_response(handler, exc.status, {"error": str(exc)},
                                  head_only,
                                  hsts=hsts_enabled(self.cfg, handler),
                                  close=True)
                    return
        else:
            self._method_not_allowed(handler, head_only)
            return

        if decoded == "/healthz":
            send(handler, 200, "ok", head_only=head_only,
                 hsts=hsts_enabled(self.cfg, handler))
            return

        if decoded == "/login":
            self.login(handler, method, body, head_only)
            return

        if decoded.startswith("/static/") or decoded == "/favicon.ico":
            self.static(handler, decoded, head_only)
            return

        try:
            principal = authenticate(handler, self.cfg, self.authdb) \
                if self.authdb is not None else None
        except AuthError as exc:
            json_response(handler, exc.status, {"error": str(exc) or "unauthorized"},
                          exc.headers, head_only, hsts=hsts_enabled(self.cfg, handler))
            return

        if principal is None:
            if method == "GET" and decoded in {"/", "/admin"}:
                redirect(handler, "/login", head_only=head_only,
                         hsts=hsts_enabled(self.cfg, handler))
                return
            json_response(handler, 401, {"error": "authentication required"},
                          head_only, hsts=hsts_enabled(self.cfg, handler))
            return

        if method == "POST":
            try:
                require_csrf(handler, self.cfg, principal)
            except AuthError as exc:
                json_response(handler, exc.status, {"error": str(exc)},
                              head_only, hsts=hsts_enabled(self.cfg, handler))
                return

        if principal.must_change_password and decoded not in {
            "/", "/api/me", "/api/account/password", "/logout",
        }:
            json_response(
                handler, 403,
                {"error": "password change required",
                 "code": "password_change_required"},
                head_only, hsts=hsts_enabled(self.cfg, handler),
            )
            return

        try:
            query = parse_qs(parsed.query)
            if decoded == "/":
                self.index(handler, principal, head_only)
            elif decoded == "/admin":
                self.admin_page(handler, principal, head_only)
            elif decoded == "/api/me":
                self.auth_api.me(handler, principal, head_only=head_only)  # type: ignore[union-attr]
            elif decoded == "/logout":
                self._require_method(method, "POST", handler, head_only)
                if method == "POST":
                    self.auth_api.logout(  # type: ignore[union-attr]
                        handler, principal, head_only=head_only
                    )
            elif decoded == "/api/account/password":
                self._require_method(method, "POST", handler, head_only)
                if method == "POST":
                    self.auth_api.change_password(  # type: ignore[union-attr]
                        handler, principal, body, head_only=head_only
                    )
            elif decoded.startswith("/api/admin/"):
                require_role(principal, "admin")
                self._require_methods(method, {"GET", "POST"}, handler, head_only)
                if method in {"GET", "POST"}:
                    self.admin_api.route(  # type: ignore[union-attr]
                        handler, method, decoded, body, principal,
                        head_only=head_only,
                    )
            elif decoded == "/api/data":
                self._require_methods(method, {"GET", "HEAD"}, handler, head_only)
                if method in {"GET", "HEAD"}:
                    self.api_data(handler, principal, head_only)
            elif decoded == "/api/logs":
                self._require_methods(method, {"GET", "HEAD"}, handler, head_only)
                if method in {"GET", "HEAD"}:
                    self.api_logs(handler, principal, query, head_only)
            elif decoded == "/api/history":
                self._require_methods(method, {"GET", "HEAD"}, handler, head_only)
                if method in {"GET", "HEAD"}:
                    self.api_history(handler, principal, query, head_only)
            elif decoded == "/api/export":
                self._require_methods(method, {"GET", "HEAD"}, handler, head_only)
                if method in {"GET", "HEAD"}:
                    self.api_export(handler, principal, query, head_only)
            elif decoded == "/metrics":
                self._require_methods(method, {"GET", "HEAD"}, handler, head_only)
                if method in {"GET", "HEAD"}:
                    self.metrics(handler, principal, head_only)
            else:
                json_response(handler, 404, {"error": "not found"},
                              head_only, hsts=hsts_enabled(self.cfg, handler))
        except AuthError as exc:
            json_response(handler, exc.status, {"error": str(exc) or "forbidden"},
                          exc.headers, head_only, hsts=hsts_enabled(self.cfg, handler))
        except (BrokenPipeError, ConnectionResetError):
            return
        except Exception:
            log_system.exception("unhandled request error for %s", decoded)
            json_response(handler, 500, {"error": "internal error"},
                          head_only, hsts=hsts_enabled(self.cfg, handler))

    # ----------------------------------------------------------------- helpers
    def _require_method(self, method: str, expected: str, handler: Any,
                        head_only: bool) -> None:
        if method != expected:
            raise AuthError("method not allowed", status=405,
                            headers={"Allow": expected})

    def _require_methods(self, method: str, expected: set[str], handler: Any,
                         head_only: bool) -> None:
        if method not in expected:
            self._method_not_allowed(handler, head_only)

    def _method_not_allowed(self, handler: Any, head_only: bool) -> None:
        json_response(handler, 405, {"error": "method not allowed"},
                      {"Allow": "GET, HEAD, POST"}, head_only,
                      hsts=hsts_enabled(self.cfg, handler))

    def source_for(self, principal: Any) -> Any:
        return self.demo_source if principal.demo else self.real_source

    def login(self, handler: Any, method: str, body: bytes,
              head_only: bool) -> None:
        if method == "GET":
            if self.authdb is not None:
                try:
                    principal = authenticate(handler, self.cfg, self.authdb)
                except AuthError:
                    principal = None
                if principal is not None:
                    redirect(handler, "/", head_only=head_only,
                             hsts=hsts_enabled(self.cfg, handler))
                    return
            if self.auth_api is not None:
                self.auth_api.render_login(handler, head_only=head_only)
            else:
                send(handler, 503, "login unavailable", head_only=head_only)
            return
        if method == "POST":
            if self.auth_api is None:
                send(handler, 503, "login unavailable", head_only=head_only)
                return
            self.auth_api.login(handler, body, head_only=head_only)
            return
        self._method_not_allowed(handler, head_only)

    # ------------------------------------------------------------------ pages
    def index(self, handler: Any, principal: Any, head_only: bool) -> None:
        source = self.source_for(principal)
        info = source.system_info()
        lang = request_lang(handler)
        rendered = self._template()
        demo_banner = _demo_banner(lang) if principal.demo else ""
        admin_link = (
            f'<a class="btn ghost" href="/admin">'
            f'{html.escape(translate(lang, "nav.admin"))}</a>'
            if principal.role == "admin" and not principal.must_change_password
            else ""
        )
        replacements = {
            "OS": info["os"], "KERNEL": info["kernel"], "CPU": info["cpu"],
            "ARCH": info["arch"], "VERSION": VERSION,
            "USER_NAME": principal.display_name,
            "USER_ROLE": role_label(lang, principal.role),
            "DEMO_BANNER": demo_banner,
            "ADMIN_LINK": admin_link,
            "LANG": lang,
            "MUST_CHANGE": "true" if principal.must_change_password else "false",
        }
        trusted = {"DEMO_BANNER", "ADMIN_LINK"}

        def _sub(match: "re.Match[str]") -> str:
            key = match.group(1)
            if key not in replacements:
                return match.group(0)
            value = replacements[key]
            return value if key in trusted else html.escape(value)

        rendered = re.sub(r"\{\{([A-Z_]+)\}\}", _sub, rendered)
        send(handler, 200, rendered, "text/html; charset=utf-8",
             {"Cache-Control": "no-store", "Content-Language": lang},
             head_only, hsts=hsts_enabled(self.cfg, handler))

    def admin_page(self, handler: Any, principal: Any, head_only: bool) -> None:
        if principal.role != "admin":
            self._forbidden_page(handler, principal, head_only)
            return
        if self.cfg.dev or self._admin_cache is None:
            self._admin_cache = (
                Path(self.cfg.static_dir) / "admin.html"
            ).read_text(encoding="utf-8")
        lang = request_lang(handler)
        rendered = self._admin_cache.replace("{{LANG}}", lang)
        send(handler, 200, rendered, "text/html; charset=utf-8",
             {"Cache-Control": "no-store", "Content-Language": lang},
             head_only, hsts=hsts_enabled(self.cfg, handler))

    def _forbidden_page(self, handler: Any, principal: Any,
                        head_only: bool) -> None:
        lang = request_lang(handler)
        body = f"""<!DOCTYPE html>
<html lang="{lang}">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>{html.escape(translate(lang, "forbidden.title"))} · Server Monitor</title>
<link rel="icon" href="/static/icon.svg" type="image/svg+xml">
<link rel="stylesheet" href="/static/style.css">
<script src="/static/theme.js"></script>
</head>
<body class="auth-page">
<main class="auth-shell">
<section class="auth-card" aria-labelledby="denied-title">
<p class="auth-eyebrow">server-monitor</p>
<h1 id="denied-title">{html.escape(translate(lang, "forbidden.title"))}</h1>
<p class="muted">{html.escape(translate(lang, "forbidden.body"))}</p>
<p><a class="btn" href="/">{html.escape(translate(lang, "forbidden.back"))}</a></p>
</section>
</main>
</body>
</html>"""
        send(handler, 403, body, "text/html; charset=utf-8",
             {"Cache-Control": "no-store", "Content-Language": lang},
             head_only, hsts=hsts_enabled(self.cfg, handler))

    def _template(self) -> str:
        if self.cfg.dev or self._index_cache is None:
            path = Path(self.cfg.static_dir) / "index.html"
            self._index_cache = path.read_text(encoding="utf-8")
        return self._index_cache

    # ------------------------------------------------------------------- data
    def api_data(self, handler: Any, principal: Any, head_only: bool) -> None:
        data = self.source_for(principal).api_data()
        json_response(handler, 200, data, {"Cache-Control": "no-store"},
                      head_only, hsts=hsts_enabled(self.cfg, handler))

    def api_logs(self, handler: Any, principal: Any,
                 query: dict[str, list[str]], head_only: bool) -> None:
        source_name = (query.get("source", ["system"])[0] or "system").lower()
        if source_name not in LOG_SOURCES:
            bad_request(handler, "unknown log source", head_only)
            return
        try:
            lines = int(query.get("lines", ["100"])[0])
        except ValueError:
            bad_request(handler, "lines must be an integer", head_only)
            return
        lines = max(1, min(lines, MAX_LOG_LINES))
        payload = {
            "lines": self.source_for(principal).logs(source_name, lines),
            "source": source_name,
        }
        json_response(handler, 200, payload, {"Cache-Control": "no-store"},
                      head_only, hsts=hsts_enabled(self.cfg, handler))

    def api_history(self, handler: Any, principal: Any,
                    query: dict[str, list[str]], head_only: bool) -> None:
        try:
            hours = int(query.get("hours", ["24"])[0])
        except ValueError:
            bad_request(handler, "hours must be an integer", head_only)
            return
        hours = max(1, min(hours, MAX_HISTORY_HOURS))
        sensor = query.get("sensor", [None])[0] or None
        if sensor is not None and len(sensor) > 64:
            bad_request(handler, "sensor name is too long", head_only)
            return
        series = self.source_for(principal).history_series(
            hours, sensor, MAX_HISTORY_POINTS
        )[:MAX_HISTORY_SERIES]
        for item in series:
            item["points"] = item.get("points", [])[:MAX_HISTORY_POINTS]
        primary = max(series, key=lambda item: len(item["points"])) \
            if series else {"points": []}
        json_response(handler, 200, {
            "series": series,
            "points": primary["points"],
            "sensor": sensor,
            "hours": hours,
        }, {"Cache-Control": "no-store"}, head_only,
            hsts=hsts_enabled(self.cfg, handler))

    def api_export(self, handler: Any, principal: Any,
                   query: dict[str, list[str]], head_only: bool) -> None:
        start = query.get("from", [None])[0]
        end = query.get("to", [None])[0]
        fmt = (query.get("format", ["csv"])[0] or "csv").lower()
        if fmt not in {"csv", "json"}:
            bad_request(handler, "format must be csv or json", head_only)
            return
        source = self.source_for(principal)
        try:
            rows = source.export_rows(start, end, MAX_EXPORT_ROWS)
        except RuntimeError:
            json_response(handler, 503, {"error": "storage disabled"},
                          head_only=head_only, hsts=hsts_enabled(self.cfg, handler))
            return
        except (ValueError, TypeError):
            bad_request(handler, "invalid from/to timestamp", head_only)
            return
        if len(rows) > MAX_EXPORT_ROWS:
            json_response(handler, 413, {"error": "export too large"},
                          head_only=head_only, hsts=hsts_enabled(self.cfg, handler))
            return
        out, content_type, filename = source.render_export(rows, fmt)
        send(handler, 200, out, content_type, {
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
        }, head_only, hsts=hsts_enabled(self.cfg, handler))

    def metrics(self, handler: Any, principal: Any, head_only: bool) -> None:
        body = self.source_for(principal).metrics()
        send(handler, 200, body, "text/plain; version=0.0.4; charset=utf-8",
             {"Cache-Control": "no-store"}, head_only,
             hsts=hsts_enabled(self.cfg, handler))

    # ----------------------------------------------------------------- static
    def static(self, handler: Any, path: str, head_only: bool) -> None:
        serve_static(handler, path, Path(self.cfg.static_dir), head_only,
                     hsts_enabled(self.cfg, handler))


__all__ = ["Routes", "SECURITY_HEADERS", "STATIC_FILES"]
