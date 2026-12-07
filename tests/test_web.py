from __future__ import annotations

import http.client
import json
import ssl
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests
import urllib3

from collectors import SensorReading
from storage import Storage

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def test_healthz_without_auth(base_url):
    response = requests.get(f"{base_url}/healthz", timeout=5)
    assert response.status_code == 200
    assert response.text == "ok"


def test_root_requires_auth(base_url):
    response = requests.get(f"{base_url}/", timeout=5)
    assert response.status_code == 401
    assert response.headers["WWW-Authenticate"] == "Bearer"


def test_root_with_bearer(base_url, auth_headers):
    response = requests.get(f"{base_url}/", headers=auth_headers, timeout=5)
    assert response.status_code == 200
    assert "/static/style.css" in response.text
    assert "/static/app.js" in response.text
    assert '<script src="/static/app.js" defer></script>' in response.text


def test_head_request(base_url, auth_headers):
    response = requests.head(f"{base_url}/", headers=auth_headers, timeout=5)
    assert response.status_code == 200
    assert response.content == b""


def test_security_headers(base_url, auth_headers):
    response = requests.get(f"{base_url}/", headers=auth_headers, timeout=5)
    expected = {
        "X-Content-Type-Options": "nosniff",
        "X-Frame-Options": "DENY",
        "Referrer-Policy": "no-referrer",
        "Content-Security-Policy": None,
        "Permissions-Policy": None,
    }
    for header, value in expected.items():
        assert header in response.headers
        if value is not None:
            assert response.headers[header] == value
    csp = response.headers["Content-Security-Policy"]
    assert "script-src 'self'" in csp
    assert "script-src 'self' 'unsafe-inline'" not in csp


def test_concurrent_requests(base_url, auth_headers):
    def fetch(_):
        start = time.perf_counter()
        response = requests.get(f"{base_url}/api/data", headers=auth_headers,
                                timeout=10)
        return response.status_code, time.perf_counter() - start

    with ThreadPoolExecutor(max_workers=10) as pool:
        results = list(pool.map(fetch, range(10)))
    assert all(status == 200 for status, _ in results)
    assert all(elapsed < 2 for _, elapsed in results)


def test_static_css(base_url, auth_headers):
    response = requests.get(f"{base_url}/static/style.css",
                            headers=auth_headers, timeout=5)
    assert response.status_code == 200
    assert "text/css" in response.headers["Content-Type"]
    assert "max-age=3600" in response.headers["Cache-Control"]


def test_static_whitelist_blocks_traversal(base_url, auth_headers):
    response = requests.get(f"{base_url}/static/..%2fetc%2fpasswd",
                            headers=auth_headers, timeout=5)
    assert response.status_code == 400
    response = requests.get(f"{base_url}/static/evil.js",
                            headers=auth_headers, timeout=5)
    assert response.status_code == 400


def test_api_data_shape(base_url, auth_headers):
    response = requests.get(f"{base_url}/api/data", headers=auth_headers,
                            timeout=5)
    assert response.status_code == 200
    data = response.json()
    for key in ("temperatures", "cpu_usage", "ram_usage", "ram_used_mb",
                "ram_total_mb", "disks", "top_proc", "load",
                "uptime_seconds", "net"):
        assert key in data
    assert data["uptime_seconds"] >= 0


def test_api_logs_auth_required(base_url):
    response = requests.get(f"{base_url}/api/logs?source=alerts", timeout=5)
    assert response.status_code == 401


def test_api_logs_returns_lines(base_url, auth_headers):
    import logging
    logging.getLogger("alerts").info("unit-test-alert-line")
    response = requests.get(f"{base_url}/api/logs?source=alerts&lines=10",
                            headers=auth_headers, timeout=5)
    assert response.status_code == 200
    payload = response.json()
    assert payload["source"] == "alerts"
    assert any("unit-test-alert-line" in line for line in payload["lines"])


def test_api_logs_whitelist(base_url, auth_headers):
    response = requests.get(f"{base_url}/api/logs?source=../../etc/passwd",
                            headers=auth_headers, timeout=5)
    assert response.status_code == 400


def test_api_logs_bad_lines(base_url, auth_headers):
    response = requests.get(f"{base_url}/api/logs?source=system&lines=abc",
                            headers=auth_headers, timeout=5)
    assert response.status_code == 400


def test_escape_html(base_url, auth_headers, monkeypatch):
    monkeypatch.setattr(
        "web.routes.get_system_info",
        lambda: {
            "os": "<script>alert(1)</script>",
            "kernel": "6.0",
            "cpu": "CPU",
            "arch": "x86_64",
        },
    )
    response = requests.get(f"{base_url}/", headers=auth_headers, timeout=5)
    assert "&lt;script&gt;alert(1)&lt;/script&gt;" in response.text
    assert "<script>alert(1)</script>" not in response.text


def test_api_history_from_sqlite(tmp_config, server_factory, auth_headers):
    store = Storage(tmp_config)
    store.insert_temperatures(
        [SensorReading("coretemp", "Core 0", 55.0)],
        ts=int(time.time()),
    )
    _, url = server_factory(tmp_config, store)
    response = requests.get(
        f"{url}/api/history?hours=24&sensor=coretemp",
        headers=auth_headers, timeout=5,
    )
    assert response.status_code == 200
    points = response.json()["points"]
    assert points and points[-1][1] == 55.0
    store.close()


def test_api_history_from_temp_log(tmp_config, base_url, auth_headers):
    from logger import log_temperature
    log_temperature("coretemp", "Core 0", 44.0)
    response = requests.get(
        f"{base_url}/api/history?hours=1&sensor=coretemp",
        headers=auth_headers, timeout=5,
    )
    assert response.status_code == 200
    assert response.json()["points"]


def test_export_csv(tmp_config, server_factory, auth_headers):
    store = Storage(tmp_config)
    store.insert_temperatures([SensorReading("cpu", "Core", 50.0)])
    _, url = server_factory(tmp_config, store)
    response = requests.get(f"{url}/api/export?format=csv",
                            headers=auth_headers, timeout=5)
    assert response.status_code == 200
    assert "attachment" in response.headers["Content-Disposition"]
    assert "history.csv" in response.headers["Content-Disposition"]
    assert response.text.startswith("ts,sensor,label,c")
    store.close()


def test_export_json(tmp_config, server_factory, auth_headers):
    store = Storage(tmp_config)
    store.insert_temperatures([SensorReading("cpu", "Core", 50.0)])
    _, url = server_factory(tmp_config, store)
    response = requests.get(f"{url}/api/export?format=json",
                            headers=auth_headers, timeout=5)
    assert response.status_code == 200
    payload = response.json()
    assert payload[0]["sensor"] == "cpu"
    store.close()


def test_export_requires_storage(base_url, auth_headers):
    response = requests.get(f"{base_url}/api/export", headers=auth_headers,
                            timeout=5)
    assert response.status_code == 503


def test_export_too_large(tmp_config, server_factory, auth_headers,
                          monkeypatch):
    store = Storage(tmp_config)
    monkeypatch.setattr(store, "export_rows",
                        lambda *args, **kwargs: [(0, "a", "b", 1.0)] * 3)
    monkeypatch.setattr("web.routes.MAX_EXPORT_ROWS", 2)
    _, url = server_factory(tmp_config, store)
    response = requests.get(f"{url}/api/export", headers=auth_headers,
                            timeout=5)
    assert response.status_code == 413
    store.close()


def test_metrics(base_url, auth_headers):
    response = requests.get(f"{base_url}/metrics", headers=auth_headers,
                            timeout=5)
    assert response.status_code == 200
    assert "server_monitor_up 1" in response.text
    assert "server_monitor_cpu_percent" in response.text
    assert "text/plain" in response.headers["Content-Type"]


def test_metrics_requires_auth(base_url):
    assert requests.get(f"{base_url}/metrics", timeout=5).status_code == 401


def test_404(base_url, auth_headers):
    response = requests.get(f"{base_url}/nope", headers=auth_headers,
                            timeout=5)
    assert response.status_code == 404


def test_payload_too_large(base_url, auth_headers):
    parsed = base_url.split(":")
    host = parsed[1].replace("//", "")
    port = int(parsed[2])
    connection = http.client.HTTPConnection(host, port, timeout=5)
    connection.putrequest("GET", "/")
    connection.putheader("Authorization", auth_headers["Authorization"])
    connection.putheader("Content-Length", str(2_000_000))
    connection.endheaders()
    response = connection.getresponse()
    assert response.status == 413
    connection.close()


def test_rate_limit_returns_429(tmp_config, server_factory, auth_headers):
    tmp_config.rate_limit_per_min = 2
    _, url = server_factory(tmp_config)
    first = requests.get(f"{url}/healthz", timeout=5)
    second = requests.get(f"{url}/healthz", timeout=5)
    third = requests.get(f"{url}/healthz", timeout=5)
    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert third.headers["Retry-After"] == "60"


def test_basic_auth_mode(tmp_config, server_factory):
    tmp_config.auth_mode = "basic"
    _, url = server_factory(tmp_config)
    response = requests.get(f"{url}/", auth=("user", "test-token"), timeout=5)
    assert response.status_code == 200
    assert requests.get(f"{url}/", timeout=5).status_code == 401


def test_tls_handshake(tmp_config, server_factory, tls_cert):
    cert, key = tls_cert
    _, url = server_factory(tmp_config, certfile=cert, keyfile=key)
    response = requests.get(f"{url}/healthz", verify=False, timeout=5)
    assert response.status_code == 200

    parsed = url.replace("https://", "").split(":")
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    context.check_hostname = False
    context.verify_mode = ssl.CERT_NONE
    with socket_create(parsed[0], int(parsed[1])) as raw:
        with context.wrap_socket(raw) as tls:
            assert tls.version() in {"TLSv1.2", "TLSv1.3"}


def socket_create(host: str, port: int):
    import socket
    return socket.create_connection((host, port), timeout=5)


def test_static_index_exists(base_url, auth_headers):
    response = requests.get(f"{base_url}/static/app.js", headers=auth_headers,
                            timeout=5)
    assert response.status_code == 200
    assert "javascript" in response.headers["Content-Type"]
    assert "server-monitor" in response.text
