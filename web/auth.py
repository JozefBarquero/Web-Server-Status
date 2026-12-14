"""HTTP authentication: sessions, CSRF, API tokens, roles and rate limiting.

The web server performs no authentication by itself; every route asks this
module for a :class:`Principal` and then checks the role.  Session tokens and
CSRF tokens are opaque random values; only hashes live in SQLite.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import re
import secrets
import threading
import time
from collections import defaultdict
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any
from urllib.parse import unquote, urlsplit

if TYPE_CHECKING:  # pragma: no cover
    from authdb import AuthDB
    from config import Config

SESSION_COOKIE = "sm_session"
LOGIN_CSRF_COOKIE = "sm_login_csrf"
LOGIN_CSRF_MAX_AGE = 600

_TOKEN_RE = re.compile(r"^[A-Za-z0-9_-]{32,128}$")

_buckets: dict[str, list[float]] = defaultdict(list)
_lock = threading.Lock()
_last_prune = 0.0
_PRUNE_INTERVAL = 60.0
_MAX_RATE_WINDOW = 900.0
_MAX_BUCKETS = 20_000


class AuthError(Exception):
    """Raised when a request is not authenticated or lacks a role."""

    def __init__(self, message: str = "unauthorized", status: int = 401,
                 headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.headers = headers or {}


@dataclass(frozen=True)
class Principal:
    """Authenticated identity attached to a request."""

    user_id: int
    username: str
    display_name: str
    role: str
    csrf_token: str | None = None
    must_change_password: bool = False
    via: str = "session"
    session_id: int | None = None
    session_token: str | None = None

    @property
    def demo(self) -> bool:
        return self.role == "guest"

    @property
    def can_admin(self) -> bool:
        return self.role == "admin"


# ------------------------------------------------------------------ rate limit
def _prune_buckets(now: float) -> None:
    """Drop stale keys so hostile traffic cannot grow the limiter forever."""
    global _last_prune
    if now - _last_prune < _PRUNE_INTERVAL and len(_buckets) < _MAX_BUCKETS:
        return
    _last_prune = now
    for key in list(_buckets):
        entries = [stamp for stamp in _buckets[key]
                   if now - stamp < _MAX_RATE_WINDOW]
        if entries:
            _buckets[key] = entries
        else:
            del _buckets[key]


def rate_limit_key(key: str, limit: int, window: float = 60.0) -> bool:
    """Sliding-window limiter for an arbitrary key.  ``False`` means blocked."""
    if limit <= 0:
        return True
    now = time.monotonic()
    with _lock:
        _prune_buckets(now)
        entries = [stamp for stamp in _buckets[key] if now - stamp < window]
        if len(entries) >= limit:
            _buckets[key] = entries
            return False
        entries.append(now)
        _buckets[key] = entries
        return True


def rate_limit(ip: str, max_per_min: int) -> bool:
    """Backwards-compatible per-IP one-minute limiter."""
    return rate_limit_key(f"ip:{ip}", max_per_min, 60.0)


def reset_rate_limit_key(key: str) -> None:
    with _lock:
        _buckets.pop(key, None)


def reset_rate_limits() -> None:
    global _last_prune
    with _lock:
        _buckets.clear()
        _last_prune = 0.0


# ------------------------------------------------------------------- cookies
def parse_cookies(header: str) -> dict[str, str]:
    cookies: dict[str, str] = {}
    if not header:
        return cookies
    for part in header.split(";"):
        if "=" not in part:
            continue
        name, value = part.split("=", 1)
        name = name.strip()
        if not name:
            continue
        try:
            cookies[name] = unquote(value.strip())
        except ValueError:
            cookies[name] = value.strip()
    return cookies


def _cookie(name: str, value: str, *, max_age: int, path: str,
            secure: bool, http_only: bool = True,
            same_site: str = "Lax") -> str:
    parts = [
        f"{name}={value}",
        f"Path={path}",
        f"Max-Age={max(0, int(max_age))}",
        f"SameSite={same_site}",
    ]
    if http_only:
        parts.append("HttpOnly")
    if secure:
        parts.append("Secure")
    return "; ".join(parts)


def _last_header_value(handler: Any, name: str) -> str:
    return (handler.headers.get(name) or "").rsplit(",", 1)[-1].strip()


def _forwarded_scheme(handler: Any) -> str:
    """Best-effort client scheme advertised by a trusted reverse proxy."""
    proto = _last_header_value(handler, "X-Forwarded-Proto").lower()
    if proto in {"http", "https"}:
        return proto
    visitor = handler.headers.get("CF-Visitor") or ""
    if visitor:
        try:
            scheme = str(json.loads(visitor).get("scheme") or "").lower()
        except (ValueError, AttributeError):
            scheme = ""
        if scheme in {"http", "https"}:
            return scheme
    return ""


def effective_scheme(cfg: "Config", handler: Any | None = None) -> str:
    """Scheme the browser used, accounting for TLS termination at a proxy.

    A request forwarded by a trusted proxy carries ``X-Forwarded-Proto`` (and
    Cloudflare also sends ``CF-Visitor``).  Without those headers the app falls
    back to its own TLS state; ``cookie_secure`` is treated as an explicit
    declaration that HTTPS is in use.
    """
    if cfg.tls_enabled:
        return "https"
    if handler is not None and cfg.trust_proxy:
        forwarded = _forwarded_scheme(handler)
        if forwarded:
            return forwarded
    if cfg.cookie_secure:
        return "https"
    return "http"


def secure_cookies(cfg: "Config", handler: Any | None = None) -> bool:
    return effective_scheme(cfg, handler) == "https"


def hsts_enabled(cfg: "Config", handler: Any | None = None) -> bool:
    """True when the browser reached us over HTTPS (directly or via proxy)."""
    return effective_scheme(cfg, handler) == "https"


def session_cookie(cfg: "Config", token: str, *, secure: bool) -> str:
    return _cookie(
        SESSION_COOKIE, token, max_age=int(cfg.session_hours) * 3600,
        path="/", secure=secure,
    )


def clear_session_cookie(cfg: "Config", *, secure: bool) -> str:
    return _cookie(SESSION_COOKIE, "", max_age=0, path="/", secure=secure)


def issue_login_csrf(handler: Any, cfg: "Config") -> str:
    value = secrets.token_urlsafe(24)
    handler._login_csrf = value  # consumed by the response helper
    return value


def login_csrf_cookie(cfg: "Config", value: str, *,
                      secure: bool) -> str:
    return _cookie(
        LOGIN_CSRF_COOKIE, value, max_age=LOGIN_CSRF_MAX_AGE,
        path="/login", secure=secure,
    )


def valid_login_nonce(value: str) -> bool:
    """Accept only the ASCII token format generated by issue_login_csrf()."""
    return isinstance(value, str) and bool(_TOKEN_RE.fullmatch(value))


def _tokens_equal(left: str, right: str) -> bool:
    if not valid_login_nonce(left) or not valid_login_nonce(right):
        return False
    return hmac.compare_digest(left.encode("ascii"), right.encode("ascii"))


def check_login_csrf(handler: Any, provided: str, cfg: "Config") -> bool:
    stored = parse_cookies(handler.headers.get("Cookie", "")).get(
        LOGIN_CSRF_COOKIE, ""
    )
    return _tokens_equal(stored, provided if isinstance(provided, str) else "")


# ------------------------------------------------------------------ identity
def _as_ip(value: str) -> str | None:
    try:
        return str(ipaddress.ip_address(value.strip()))
    except ValueError:
        return None


def get_client_ip(handler: Any, cfg: "Config") -> str:
    peer = str(handler.client_address[0])
    if cfg.trust_proxy:
        try:
            trusted = ipaddress.ip_address(peer).is_loopback
        except ValueError:
            trusted = False
        if trusted:
            # CF-Connecting-IP is only trustworthy when the deployment
            # explicitly says a Cloudflare proxy fronts the app.  Otherwise a
            # regular reverse proxy would forward a visitor-supplied header.
            if cfg.trust_cloudflare:
                candidate = _as_ip(
                    handler.headers.get("CF-Connecting-IP") or ""
                )
                if candidate:
                    return candidate[:64]
            # A chain such as "spoofed, real-client" is common: the trusted
            # proxy appends the address it actually saw, so only the last hop
            # can be trusted.  Never take the leftmost value.
            forwarded = _as_ip(_last_header_value(handler, "X-Forwarded-For"))
            if forwarded:
                return forwarded[:64]
    return peer


def authenticate(handler: Any, cfg: "Config", authdb: "AuthDB"
                 ) -> Principal | None:
    """Resolve an API token or session cookie into a principal."""
    raw = handler.headers.get("Authorization", "")
    if raw:
        if not raw.startswith("Bearer "):
            raise AuthError("unsupported authorization scheme",
                            headers={"WWW-Authenticate": "Bearer"})
        token = raw[len("Bearer "):].strip()
        verified = authdb.verify_api_token(token)
        if verified is None:
            raise AuthError("invalid api token",
                            headers={"WWW-Authenticate": "Bearer"})
        user = verified["user"]
        return Principal(
            user_id=int(user["id"]), username=user["username"],
            display_name=user["display_name"], role=user["role"],
            must_change_password=bool(user.get("must_change_password")),
            via="token",
        )

    cookies = parse_cookies(handler.headers.get("Cookie", ""))
    token = cookies.get(SESSION_COOKIE, "")
    if not token:
        return None
    session = authdb.get_session(token)
    if session is None:
        return None
    user = session["user"]
    return Principal(
        user_id=int(user["id"]), username=user["username"],
        display_name=user["display_name"], role=user["role"],
        csrf_token=session["csrf_token"],
        must_change_password=bool(user.get("must_change_password")),
        via="session", session_id=session["session_id"], session_token=token,
    )


def require_role(principal: Principal | None, *roles: str) -> None:
    if principal is None:
        raise AuthError("authentication required")
    if principal.role not in roles:
        raise AuthError("forbidden", status=403)


def require_csrf(handler: Any, cfg: "Config", principal: Principal) -> None:
    """Validate CSRF for cookie-authenticated state-changing requests."""
    if principal.via == "token":
        return
    if handler.command in {"GET", "HEAD", "OPTIONS"}:
        return
    provided = handler.headers.get("X-CSRF-Token", "")
    if not principal.csrf_token or not _tokens_equal(provided, principal.csrf_token):
        raise AuthError("invalid csrf token", status=403)
    origin = handler.headers.get("Origin")
    if origin:
        # The CSRF token above is the primary defence.  The Origin check is a
        # second barrier: it must name the same host serving the request.  The
        # scheme is intentionally not compared, because the app cannot always
        # know whether TLS terminated at a proxy (Cloudflare, Caddy, Nginx),
        # and a scheme mismatch used to break every POST behind those proxies.
        try:
            parsed = urlsplit(origin)
        except ValueError as exc:
            raise AuthError("origin mismatch", status=403) from exc
        host = handler.headers.get("Host", "")
        if cfg.trust_proxy:
            forwarded_host = _last_header_value(handler, "X-Forwarded-Host")
            if forwarded_host:
                host = forwarded_host
        if parsed.scheme not in {"http", "https"} \
                or not host \
                or parsed.netloc.lower() != host.lower():
            raise AuthError("origin mismatch", status=403)


def require_https_for_credentials(cfg: "Config",
                                  handler: Any | None = None) -> bool:
    """True when cookies must be marked Secure (TLS or explicit proxy)."""
    return effective_scheme(cfg, handler) == "https"


__all__ = [
    "AuthError", "Principal", "authenticate", "require_role",
    "require_csrf", "rate_limit", "rate_limit_key", "reset_rate_limit_key",
    "reset_rate_limits", "parse_cookies", "get_client_ip", "secure_cookies",
    "effective_scheme", "hsts_enabled",
    "session_cookie", "clear_session_cookie", "issue_login_csrf",
    "login_csrf_cookie", "check_login_csrf", "valid_login_nonce",
    "require_https_for_credentials", "SESSION_COOKIE", "LOGIN_CSRF_COOKIE",
]
