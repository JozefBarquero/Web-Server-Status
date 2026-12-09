"""Login/logout, identity and self-service password routes."""
from __future__ import annotations

import html
import threading
from pathlib import Path
from typing import TYPE_CHECKING, Any

from logger import get_logger
from web.auth import (
    LOGIN_CSRF_COOKIE, Principal, check_login_csrf, clear_session_cookie,
    get_client_ip, hsts_enabled, issue_login_csrf, login_csrf_cookie,
    parse_cookies, rate_limit_key, reset_rate_limit_key, secure_cookies,
    session_cookie,
)
from web.http_utils import (
    HTTPRequestError, json_response, parse_json, redirect, send,
)
from web.i18n import request_lang, translate

if TYPE_CHECKING:  # pragma: no cover
    from authdb import AuthDB
    from config import Config

log_system = get_logger("system")

LOGIN_IP_LIMIT = 12
LOGIN_IP_WINDOW = 300.0
LOGIN_USER_LIMIT = 6
LOGIN_USER_WINDOW = 900.0
MAX_LOGIN_USERNAME = 64
PASSWORD_CHANGE_LIMIT = 5
PASSWORD_CHANGE_WINDOW = 900.0

_verify_semaphore = threading.BoundedSemaphore(4)

_GUEST_HINT = (
    '<p class="guest-hint">'
    '<strong data-i18n="login.guestTitle">{title}</strong><br>'
    '<span data-i18n="login.guestBody">{body}</span> '
    '<code>Invitado</code> / <code>Invitado</code></p>'
)


def _lang_cookie(lang: str) -> str:
    return (
        f"sm_lang={lang}; Path=/; Max-Age=31536000; SameSite=Lax"
    )


def _guest_hint(lang: str) -> str:
    return _GUEST_HINT.format(
        title=html.escape(translate(lang, "login.guestTitle")),
        body=html.escape(translate(lang, "login.guestBody")),
    )


def _safe_log(value: str, limit: int = 48) -> str:
    cleaned = "".join(char for char in str(value) if char.isprintable())
    return cleaned[:limit]


def _valid_login_nonce(value: str) -> bool:
    return bool(value) and len(value) <= 128 and all(
        char.isalnum() or char in "-_" for char in value
    )


class AuthAPI:
    def __init__(self, cfg: "Config", authdb: "AuthDB") -> None:
        self.cfg = cfg
        self.authdb = authdb
        self._login_template: str | None = None

    # ---------------------------------------------------------------- template
    def _template(self) -> str:
        if self._login_template is None:
            path = Path(self.cfg.static_dir) / "login.html"
            self._login_template = path.read_text(encoding="utf-8")
        return self._login_template

    def render_login(self, handler: Any, *, head_only: bool = False,
                     status: int = 200, error: str = "",
                     lang: str | None = None) -> None:
        lang = request_lang(handler, lang)
        # Reuse the browser's login nonce so two tabs rendered in parallel stay
        # valid.  Rotating it on every GET made the oldest tab fail on submit.
        existing = parse_cookies(
            handler.headers.get("Cookie", "")
        ).get(LOGIN_CSRF_COOKIE, "")
        csrf = existing if _valid_login_nonce(existing) \
            else issue_login_csrf(handler, self.cfg)
        rendered = self._template()
        rendered = rendered.replace("{{LANG}}", lang)
        rendered = rendered.replace("{{LOGIN_TITLE}}",
                                    html.escape(translate(lang, "login.title")))
        rendered = rendered.replace("{{LOGIN_USERNAME}}",
                                    html.escape(translate(lang, "login.username")))
        rendered = rendered.replace("{{LOGIN_PASSWORD}}",
                                    html.escape(translate(lang, "login.password")))
        rendered = rendered.replace("{{LOGIN_SUBMIT}}",
                                    html.escape(translate(lang, "login.submit")))
        rendered = rendered.replace("{{LOGIN_FOOT}}",
                                    html.escape(translate(lang, "login.foot")))
        rendered = rendered.replace("{{LOGIN_NOSCRIPT}}",
                                    html.escape(translate(lang, "login.noscript")))
        rendered = rendered.replace("{{LOGIN_CSRF}}", html.escape(csrf))
        rendered = rendered.replace(
            "{{GUEST_HINT}}", _guest_hint(lang) if self.authdb.guest_enabled() else ""
        )
        rendered = rendered.replace("{{LOGIN_ERROR}}", html.escape(error))
        cookie = login_csrf_cookie(
            self.cfg, csrf, secure=secure_cookies(self.cfg, handler)
        )
        send(
            handler, status, rendered, "text/html; charset=utf-8",
            {"Cache-Control": "no-store", "Content-Language": lang,
             "Set-Cookie": [cookie, _lang_cookie(lang)]},
            head_only, hsts=hsts_enabled(self.cfg, handler),
        )

    # ------------------------------------------------------------------- login
    def login(self, handler: Any, body: bytes, *, head_only: bool = False) -> None:
        try:
            from web.http_utils import parse_form
            form = parse_form(body)
        except HTTPRequestError as exc:
            self.render_login(handler, head_only=head_only, status=exc.status,
                              error=str(exc))
            return

        lang = request_lang(handler, form.get("lang"))
        if not check_login_csrf(handler, form.get("csrf_token", ""), self.cfg):
            self.render_login(
                handler, head_only=head_only, status=403,
                error=translate(lang, "login.csrfExpired"), lang=lang,
            )
            return

        ip = get_client_ip(handler, self.cfg)
        for key in (
            f"login-ip:{ip}",
        ):
            if not rate_limit_key(key, LOGIN_IP_LIMIT, LOGIN_IP_WINDOW):
                self._rate_limited(handler, head_only, lang)
                return

        username = (form.get("username") or "").strip()
        password = form.get("password") or ""
        if len(username) > MAX_LOGIN_USERNAME:
            log_system.warning(
                "AUDIT login_failed ip=%s username=%s",
                ip, _safe_log(username),
            )
            self.render_login(
                handler, head_only=head_only, status=401,
                error=translate(lang, "login.invalid"), lang=lang,
            )
            return
        user_key = f"login-user:{ip}:{username.lower()}"
        if not rate_limit_key(user_key, LOGIN_USER_LIMIT, LOGIN_USER_WINDOW):
            self._rate_limited(handler, head_only, lang)
            return

        if not _verify_semaphore.acquire(blocking=False):
            self._rate_limited(handler, head_only, lang)
            return
        try:
            user = self.authdb.verify_credentials(username, password)
        finally:
            _verify_semaphore.release()

        if user is None:
            log_system.warning(
                "AUDIT login_failed ip=%s username=%s", ip, _safe_log(username)
            )
            self.render_login(
                handler, head_only=head_only, status=401,
                error=translate(lang, "login.invalid"), lang=lang,
            )
            return

        reset_rate_limit_key(user_key)
        session = self.authdb.create_session(
            int(user["id"]),
            ttl_seconds=int(self.cfg.session_hours) * 3600,
            idle_seconds=int(self.cfg.session_idle_minutes) * 60,
            ip=ip,
            user_agent=handler.headers.get("User-Agent", ""),
        )
        log_system.info(
            "AUDIT login_ok ip=%s username=%s role=%s",
            ip, user["username"], user["role"],
        )
        cookie = session_cookie(
            self.cfg, session["token"],
            secure=secure_cookies(self.cfg, handler),
        )
        send(
            handler, 303, b"", extra={
                "Location": "/",
                "Set-Cookie": [cookie, _lang_cookie(lang)],
            },
            head_only=head_only, hsts=hsts_enabled(self.cfg, handler),
        )

    def _rate_limited(self, handler: Any, head_only: bool,
                      lang: str | None = None) -> None:
        lang = request_lang(handler, lang)
        self.render_login(
            handler, head_only=head_only, status=429,
            error=translate(lang, "login.rateLimited"), lang=lang,
        )

    # ------------------------------------------------------------------ identity
    def me(self, handler: Any, principal: Principal, *,
           head_only: bool = False) -> None:
        json_response(handler, 200, {
            "user": {
                "id": principal.user_id,
                "username": principal.username,
                "display_name": principal.display_name,
                "role": principal.role,
                "must_change_password": principal.must_change_password,
            },
            "csrf_token": principal.csrf_token,
            "demo": principal.demo,
            "guest_enabled": self.authdb.guest_enabled(),
            "via": principal.via,
        }, {"Cache-Control": "no-store"}, head_only,
            hsts=hsts_enabled(self.cfg, handler))

    # -------------------------------------------------------------------- logout
    def logout(self, handler: Any, principal: Principal, *,
               head_only: bool = False) -> None:
        if principal.via == "session" and principal.session_token:
            self.authdb.delete_session(principal.session_token)
        log_system.info("AUDIT logout username=%s", principal.username)
        cookie = clear_session_cookie(
            self.cfg, secure=secure_cookies(self.cfg, handler)
        )
        json_response(handler, 200, {"ok": True},
                      {"Set-Cookie": cookie, "Cache-Control": "no-store"},
                      head_only, hsts=hsts_enabled(self.cfg, handler))

    # ----------------------------------------------------------- own password
    def change_password(self, handler: Any, principal: Principal, body: bytes,
                        *, head_only: bool = False) -> None:
        if principal.role == "guest":
            json_response(handler, 403, {"error": "forbidden"}, head_only=head_only)
            return
        try:
            payload = parse_json(body)
        except HTTPRequestError as exc:
            json_response(handler, exc.status, {"error": str(exc)},
                          head_only=head_only)
            return
        current = str(payload.get("current_password") or "")
        new = str(payload.get("new_password") or "")
        limit_key = f"pwd-change:{principal.user_id}"
        if not rate_limit_key(limit_key, PASSWORD_CHANGE_LIMIT,
                              PASSWORD_CHANGE_WINDOW):
            json_response(handler, 429,
                          {"error": "too many password attempts",
                           "code": "password_rate_limited"},
                          {"Retry-After": "900"}, head_only=head_only)
            return
        if not _verify_semaphore.acquire(blocking=False):
            json_response(handler, 429,
                          {"error": "too many password attempts",
                           "code": "password_rate_limited"},
                          {"Retry-After": "60"}, head_only=head_only)
            return
        try:
            self.authdb.change_own_password(
                principal.user_id, current, new
            )
        except PermissionError:
            json_response(handler, 403,
                          {"error": "current password is incorrect",
                           "code": "password_incorrect"},
                          head_only=head_only)
            return
        except (KeyError, ValueError) as exc:
            json_response(handler, 400,
                          {"error": str(exc), "code": "password_policy"},
                          head_only=head_only)
            return
        finally:
            _verify_semaphore.release()
        reset_rate_limit_key(limit_key)
        self.authdb.delete_user_sessions(principal.user_id)
        cookie = clear_session_cookie(
            self.cfg, secure=secure_cookies(self.cfg, handler)
        )
        log_system.info("AUDIT self_password_changed username=%s",
                        principal.username)
        json_response(handler, 200, {"ok": True, "relogin": True},
                      {"Set-Cookie": cookie}, head_only,
                      hsts=hsts_enabled(self.cfg, handler))


__all__ = ["AuthAPI"]
