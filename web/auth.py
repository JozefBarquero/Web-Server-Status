"""HTTP authentication and in-memory rate limiting."""
from __future__ import annotations

import base64
import binascii
import secrets
import threading
import time
from collections import defaultdict
from typing import TYPE_CHECKING

if TYPE_CHECKING:  # pragma: no cover
    from config import Config


class AuthError(Exception):
    """Raised when a request is not authorized."""

    def __init__(self, message: str = "unauthorized", status: int = 401,
                 headers: dict[str, str] | None = None) -> None:
        super().__init__(message)
        self.status = status
        self.headers = headers or {}


_buckets: dict[str, list[float]] = defaultdict(list)
_lock = threading.Lock()


def rate_limit(ip: str, max_per_min: int) -> bool:
    """Simple sliding-window limiter.  Returns ``False`` when blocked."""
    now = time.monotonic()
    if max_per_min <= 0:
        return True
    with _lock:
        entries = [t for t in _buckets[ip] if now - t < 60]
        if len(entries) >= max_per_min:
            _buckets[ip] = entries
            return False
        entries.append(now)
        _buckets[ip] = entries
        return True


def reset_rate_limits() -> None:
    with _lock:
        _buckets.clear()


def _header_token(handler: object, scheme: str) -> str:
    raw = handler.headers.get("Authorization", "")  # type: ignore[attr-defined]
    if not raw:
        return ""
    prefix = scheme + " "
    if not raw.startswith(prefix):
        return ""
    return raw[len(prefix):].strip()


def _decode_basic(value: str) -> tuple[str, str] | None:
    try:
        decoded = base64.b64decode(value, validate=True).decode("utf-8")
    except (binascii.Error, UnicodeDecodeError, ValueError):
        return None
    if ":" not in decoded:
        return None
    user, password = decoded.split(":", 1)
    return user, password


def check_auth(handler: object, cfg: "Config") -> None:
    """Validate the request credentials.

    Raises :class:`AuthError` on failure.  ``auth_mode == "none"`` is a no-op
    but only reachable after explicit configuration validation.
    """
    mode = cfg.auth_mode
    if mode == "none":
        return

    expected = cfg.auth_token
    if not expected:
        raise AuthError("server has no auth token configured",
                        headers={"WWW-Authenticate": mode.capitalize()})

    if mode == "bearer":
        provided = _header_token(handler, "Bearer")
        if not provided or not secrets.compare_digest(provided, expected):
            raise AuthError(headers={"WWW-Authenticate": "Bearer"})
        return

    if mode == "basic":
        encoded = _header_token(handler, "Basic")
        decoded = _decode_basic(encoded) if encoded else None
        if decoded is None or not secrets.compare_digest(decoded[1], expected):
            raise AuthError(
                headers={"WWW-Authenticate": 'Basic realm="server-monitor"'},
            )
        return

    raise AuthError("unsupported auth mode",
                    headers={"WWW-Authenticate": "Bearer"})


__all__ = ["AuthError", "check_auth", "rate_limit", "reset_rate_limits"]
