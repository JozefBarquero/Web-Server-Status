from __future__ import annotations

import re
import shutil
import subprocess
import sys
import threading
from pathlib import Path
from typing import Any

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

import passwords  # noqa: E402
from authdb import AuthDB  # noqa: E402
from config import Config  # noqa: E402
from logger import setup_logging  # noqa: E402
from runtime_settings import RuntimeSettings  # noqa: E402
from web.auth import reset_rate_limits  # noqa: E402
from web.server import create_server  # noqa: E402

ADMIN_USERNAME = "admin"
ADMIN_PASSWORD = "Admin-Password-123"
VIEWER_USERNAME = "viewer"
VIEWER_PASSWORD = "Viewer-Password-123"


@pytest.fixture(autouse=True)
def _clean_rate_limits():
    reset_rate_limits()
    yield
    reset_rate_limits()


@pytest.fixture(autouse=True)
def _fast_scrypt(monkeypatch):
    # Authentication logic is what matters here, not KDF latency.
    monkeypatch.setattr(passwords, "SCRYPT_N", 2 ** 10)


@pytest.fixture
def tmp_config(tmp_path: Path) -> Config:
    cfg = Config(
        auth_db=str(tmp_path / "auth.db"),
        bind="127.0.0.1",
        port=0,
        log_dir=str(tmp_path / "logs"),
        sqlite_path=str(tmp_path / "history.db"),
        storage_enabled=True,
        rate_limit_per_min=1000,
        channels=[],
        tg_token="",
        tg_chat_id="",
        ntfy_topic="",
        discord_webhook="",
        threshold_warn=75.0,
        threshold_crit=85.0,
        threshold_emergency=90.0,
        cooldown_seconds=300,
        recovery_margin=5.0,
        session_hours=12,
        session_idle_minutes=60,
    )
    setup_logging(cfg)
    return cfg


@pytest.fixture
def authdb(tmp_config: Config):
    db = AuthDB(tmp_config)
    yield db
    db.close()


@pytest.fixture
def admin_user(authdb: AuthDB) -> dict[str, Any]:
    return authdb.create_user(
        ADMIN_USERNAME, "Admin", "admin", ADMIN_PASSWORD,
        must_change_password=False,
    )


@pytest.fixture
def viewer_user(authdb: AuthDB) -> dict[str, Any]:
    return authdb.create_user(
        VIEWER_USERNAME, "Viewer", "viewer", VIEWER_PASSWORD,
        must_change_password=False,
    )


@pytest.fixture
def admin_token(authdb: AuthDB, admin_user: dict[str, Any]) -> str:
    token, _ = authdb.create_api_token(admin_user["id"], "tests")
    return token


@pytest.fixture
def auth_headers(admin_token: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {admin_token}"}


@pytest.fixture
def server_factory(tmp_config: Config):
    servers: list[tuple[Any, threading.Thread, AuthDB]] = []

    def start(cfg: Config | None = None, storage=None, engine=None,
              certfile: str | None = None, keyfile: str | None = None,
              authdb: AuthDB | None = None,
              settings: RuntimeSettings | None = None):
        active = cfg or tmp_config
        if certfile:
            active.tls_cert = certfile
            active.tls_key = keyfile or ""
        db = authdb
        owned = False
        if db is None:
            db = AuthDB(active)
            owned = True
        if settings is None:
            settings = RuntimeSettings(active, db)
            settings.load()
        server = create_server(active, storage, engine, port=0,
                               authdb=db, settings=settings)
        thread = threading.Thread(target=server.serve_forever,
                                  name="test-http", daemon=True)
        thread.start()
        servers.append((server, thread, db if owned else None))
        scheme = "https" if active.tls_enabled else "http"
        port = server.server_address[1]
        return server, f"{scheme}://127.0.0.1:{port}"

    yield start
    for server, thread, owned_db in servers:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)
        if owned_db is not None:
            owned_db.close()


@pytest.fixture
def tmp_server(server_factory):
    server, _ = server_factory()
    return server


@pytest.fixture
def base_url(server_factory, admin_user, viewer_user) -> str:
    _, url = server_factory()
    return url


@pytest.fixture
def storage(tmp_config: Config):
    from storage import Storage
    store = Storage(tmp_config)
    yield store
    store.close()


def extract_login_csrf(html: str) -> str:
    match = re.search(r'name="csrf_token" value="([^"]+)"', html)
    assert match, "login CSRF token not found"
    return match.group(1)


def login(session, url: str, username: str, password: str) -> None:
    page = session.get(f"{url}/login", timeout=5)
    assert page.status_code == 200, page.text
    token = extract_login_csrf(page.text)
    response = session.post(
        f"{url}/login",
        data={"username": username, "password": password, "csrf_token": token},
        allow_redirects=False,
        timeout=5,
    )
    assert response.status_code == 303, response.text


def csrf_token(session, url: str) -> str:
    response = session.get(f"{url}/api/me", timeout=5)
    assert response.status_code == 200, response.text
    return response.json()["csrf_token"]


@pytest.fixture
def login_as():
    return login


@pytest.fixture
def freeze_time():
    from freezegun import freeze_time as freezer

    def freeze(when: str):
        return freezer(when)

    return freeze


@pytest.fixture
def tls_cert(tmp_path: Path):
    if not shutil.which("openssl"):
        pytest.skip("openssl not available")
    cert = tmp_path / "cert.pem"
    key = tmp_path / "key.pem"
    subprocess.run(
        [
            "openssl", "req", "-x509", "-newkey", "rsa:2048", "-nodes",
            "-keyout", str(key), "-out", str(cert), "-days", "1",
            "-subj", "/CN=localhost",
        ],
        check=True, capture_output=True,
    )
    return str(cert), str(key)
