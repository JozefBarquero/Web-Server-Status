from __future__ import annotations

import shutil
import subprocess
import sys
import threading
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from config import Config  # noqa: E402
from logger import setup_logging  # noqa: E402
from web.auth import reset_rate_limits  # noqa: E402
from web.server import create_server  # noqa: E402


@pytest.fixture(autouse=True)
def _clean_rate_limits():
    reset_rate_limits()
    yield
    reset_rate_limits()


@pytest.fixture
def tmp_config(tmp_path: Path) -> Config:
    cfg = Config(
        auth_token="test-token",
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
    )
    setup_logging(cfg)
    return cfg


@pytest.fixture
def auth_headers() -> dict[str, str]:
    return {"Authorization": "Bearer test-token"}


@pytest.fixture
def server_factory(tmp_config: Config):
    servers = []

    def start(cfg: Config | None = None, storage=None, engine=None,
              certfile: str | None = None, keyfile: str | None = None):
        active = cfg or tmp_config
        if certfile:
            active.tls_cert = certfile
            active.tls_key = keyfile or ""
        server = create_server(active, storage, engine, port=0)
        thread = threading.Thread(target=server.serve_forever,
                                  name="test-http", daemon=True)
        thread.start()
        servers.append((server, thread))
        scheme = "https" if active.tls_enabled else "http"
        port = server.server_address[1]
        return server, f"{scheme}://127.0.0.1:{port}"

    yield start
    for server, thread in servers:
        server.shutdown()
        server.server_close()
        thread.join(timeout=3)


@pytest.fixture
def tmp_server(server_factory):
    server, _ = server_factory()
    return server


@pytest.fixture
def base_url(server_factory) -> str:
    _, url = server_factory()
    return url


@pytest.fixture
def storage(tmp_config: Config):
    from storage import Storage
    store = Storage(tmp_config)
    yield store
    store.close()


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
