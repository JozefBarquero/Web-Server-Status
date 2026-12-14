"""Small HTTP response/request helpers shared by every router module."""
from __future__ import annotations

import json
from typing import Any
from urllib.parse import parse_qs

MAX_BODY = 1_048_576
MAX_AUTH_BODY = 65_536

SECURITY_HEADERS = {
    "X-Content-Type-Options": "nosniff",
    "X-Frame-Options": "DENY",
    "Referrer-Policy": "no-referrer",
    "Content-Security-Policy": (
        "default-src 'self'; style-src 'self' 'unsafe-inline'; "
        "script-src 'self'; img-src 'self' data:; connect-src 'self'; "
        "object-src 'none'; base-uri 'none'; form-action 'self'; "
        "frame-ancestors 'none'"
    ),
    "Permissions-Policy": "geolocation=(), microphone=(), camera=()",
}


class HTTPRequestError(Exception):
    """Raised for malformed request bodies; carries an HTTP status."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


def send_headers(handler: Any, *, hsts: bool = False) -> None:
    for name, value in SECURITY_HEADERS.items():
        handler.send_header(name, value)
    if hsts or getattr(handler, "_hsts", False):
        handler.send_header(
            "Strict-Transport-Security", "max-age=31536000; includeSubDomains"
        )


def send(handler: Any, status: int, body: bytes | str,
         content_type: str = "text/plain; charset=utf-8",
         extra: dict[str, str] | None = None,
         head_only: bool = False, *, hsts: bool = False,
         close: bool = False) -> None:
    if isinstance(body, str):
        body = body.encode("utf-8")
    if close:
        handler.close_connection = True
    handler.send_response(status)
    # RFC 9110: 1xx/204/304 responses carry no Content-Type or body length.
    if status not in {204, 304}:
        handler.send_header("Content-Type", content_type)
        handler.send_header("Content-Length", str(len(body)))
    if close:
        handler.send_header("Connection", "close")
    for name, value in (extra or {}).items():
        if isinstance(value, (list, tuple)):
            for item in value:
                handler.send_header(name, item)
        else:
            handler.send_header(name, value)
    send_headers(handler, hsts=hsts)
    handler.end_headers()
    if not head_only and status not in {204, 304}:
        try:
            handler.wfile.write(body)
        except (BrokenPipeError, ConnectionResetError):
            pass


def json_response(handler: Any, status: int, payload: Any,
                  extra: dict[str, str] | None = None,
                  head_only: bool = False, *, hsts: bool = False,
                  close: bool = False) -> None:
    send(
        handler, status,
        json.dumps(payload, ensure_ascii=False, default=str),
        "application/json; charset=utf-8", extra, head_only, hsts=hsts,
        close=close,
    )


def bad_request(handler: Any, message: str, head_only: bool = False,
                *, close: bool = False) -> None:
    json_response(handler, 400, {"error": message}, head_only=head_only,
                  close=close)


def redirect(handler: Any, location: str, status: int = 302,
             head_only: bool = False, *, hsts: bool = False,
             close: bool = False) -> None:
    send(handler, status, b"", extra={"Location": location},
         head_only=head_only, hsts=hsts, close=close)


def read_body(handler: Any, limit: int = MAX_BODY) -> bytes:
    """Read exactly Content-Length bytes, rejecting chunked/invalid bodies."""
    transfer = (handler.headers.get("Transfer-Encoding") or "").lower()
    if transfer:
        raise HTTPRequestError("Transfer-Encoding is not supported", 400)
    raw_length = handler.headers.get("Content-Length")
    if raw_length is None:
        return b""
    try:
        length = int(raw_length)
    except ValueError as exc:
        raise HTTPRequestError("invalid Content-Length", 400) from exc
    if length < 0:
        raise HTTPRequestError("invalid Content-Length", 400)
    if length > limit:
        raise HTTPRequestError("payload too large", 413)
    if length == 0:
        return b""
    body = handler.rfile.read(length)
    if len(body) != length:
        raise HTTPRequestError("incomplete request body", 400)
    return body


def parse_json(body: bytes) -> dict[str, Any]:
    if not body:
        raise HTTPRequestError("JSON body required", 400)
    try:
        payload = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, ValueError) as exc:
        raise HTTPRequestError("invalid JSON", 400) from exc
    if not isinstance(payload, dict):
        raise HTTPRequestError("JSON object required", 400)
    return payload


def parse_form(body: bytes) -> dict[str, str]:
    try:
        text = body.decode("utf-8")
    except UnicodeDecodeError as exc:
        raise HTTPRequestError("invalid form encoding", 400) from exc
    parsed = parse_qs(text, keep_blank_values=True, strict_parsing=False)
    return {key: values[0] if values else "" for key, values in parsed.items()}


__all__ = [
    "MAX_BODY", "MAX_AUTH_BODY", "SECURITY_HEADERS", "HTTPRequestError",
    "send", "json_response", "bad_request", "redirect", "read_body",
    "parse_json", "parse_form",
]
