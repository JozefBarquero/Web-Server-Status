"""Static asset whitelist, gzip and ETag handling."""
from __future__ import annotations

import gzip
from pathlib import Path
from typing import Any

from web.http_utils import bad_request, json_response, send

STATIC_FILES = {
    "style.css": "text/css; charset=utf-8",
    "app.js": "application/javascript; charset=utf-8",
    "i18n.js": "application/javascript; charset=utf-8",
    "theme.js": "application/javascript; charset=utf-8",
    "login.js": "application/javascript; charset=utf-8",
    "admin.js": "application/javascript; charset=utf-8",
    "manifest.json": "application/manifest+json; charset=utf-8",
    "sw.js": "application/javascript; charset=utf-8",
    "icon.svg": "image/svg+xml",
    "icon-192.png": "image/png",
    "icon-512.png": "image/png",
}


def serve_static(handler: Any, path: str, static_dir: Path,
                 head_only: bool, hsts: bool) -> None:
    if path == "/favicon.ico":
        send(handler, 204, b"", head_only=head_only)
        return
    name = path[len("/static/"):]
    if name not in STATIC_FILES:
        bad_request(handler, "unknown static asset", head_only)
        return
    file_path = static_dir / name
    if not file_path.is_file():
        json_response(handler, 404, {"error": "not found"}, head_only=head_only)
        return
    stat = file_path.stat()
    etag = f'"{stat.st_mtime_ns:x}-{stat.st_size:x}"'
    if_none = handler.headers.get("If-None-Match", "").strip()
    if if_none in {etag, etag + "-gz"}:
        send(handler, 304, b"", extra={"ETag": if_none},
             head_only=head_only, hsts=hsts)
        return
    body = file_path.read_bytes()
    extra = {
        "Cache-Control": "no-cache" if name == "sw.js"
        else "public, max-age=3600",
        "ETag": etag,
    }
    if len(body) > 1024 and not name.endswith((".png", ".svg")) \
            and "gzip" in (handler.headers.get("Accept-Encoding") or ""):
        body = gzip.compress(body, compresslevel=6)
        extra["Content-Encoding"] = "gzip"
        extra["Vary"] = "Accept-Encoding"
        extra["ETag"] = etag + "-gz"
    send(handler, 200, body, STATIC_FILES[name], extra, head_only, hsts=hsts)


__all__ = ["STATIC_FILES", "serve_static"]
