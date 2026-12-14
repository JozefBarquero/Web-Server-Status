from __future__ import annotations

import http.client
import re
import ssl
import time
from concurrent.futures import ThreadPoolExecutor

import pytest
import requests
import responses
import urllib3

from authdb import GUEST_PASSWORD, GUEST_USERNAME
from collectors import SensorReading
from storage import Storage

urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)


def _csrf(session, url: str) -> str:
    response = session.get(f"{url}/api/me", timeout=5)
    assert response.status_code == 200
    return response.json()["csrf_token"]


def _session():
    return requests.Session()


# -------------------------------------------------------------------- basics

def test_healthz_without_auth(base_url):
    response = requests.get(f"{base_url}/healthz", timeout=5)
    assert response.status_code == 200
    assert response.text == "ok"


def test_root_redirects_to_login(base_url):
    response = requests.get(f"{base_url}/", allow_redirects=False, timeout=5)
    assert response.status_code == 302
    assert response.headers["Location"] == "/login"


def test_empty_responses_have_no_body_headers(base_url):
    for method, path in (("OPTIONS", "/healthz"), ("GET", "/favicon.ico")):
        response = requests.request(method, f"{base_url}{path}", timeout=5)
        assert response.status_code == 204
        assert "Content-Length" not in response.headers
        assert "Content-Type" not in response.headers


def test_login_page_mentions_guest_account(base_url):
    response = requests.get(f"{base_url}/login", timeout=5)
    assert response.status_code == 200
    assert "<code>Invitado</code>" in response.text
    assert 'name="csrf_token"' in response.text
    assert "no-store" in response.headers["Cache-Control"]
    cookie = response.headers["Set-Cookie"]
    assert "sm_login_csrf=" in cookie
    assert "SameSite=Lax" in cookie
    assert "HttpOnly" in cookie


def test_invalid_login_is_rejected(base_url, login_as):
    session = _session()
    page = session.get(f"{base_url}/login", timeout=5)
    import re
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    response = session.post(
        f"{base_url}/login",
        data={"username": "admin", "password": "wrong", "csrf_token": token},
        timeout=5,
    )
    assert response.status_code == 401
    assert "Credenciales inválidas" in response.text


def test_login_csrf_is_required(base_url):
    response = requests.post(
        f"{base_url}/login",
        data={"username": "admin", "password": "x"},
        timeout=5,
    )
    assert response.status_code == 403


def test_login_rejects_non_ascii_csrf(base_url):
    session = _session()
    session.get(f"{base_url}/login", timeout=5)
    response = session.post(
        f"{base_url}/login",
        data={"username": "admin", "password": "x", "csrf_token": "ñ" * 32},
        timeout=5,
    )
    assert response.status_code == 403


def test_login_replaces_non_ascii_cookie_nonce(base_url):
    response = requests.get(
        f"{base_url}/login",
        headers={"Cookie": "sm_login_csrf=%D0%B4"},
        timeout=5,
    )
    assert response.status_code == 200
    match = re.search(r'name="csrf_token" value="([^"]+)"', response.text)
    assert match
    assert match.group(1).isascii()
    assert "Set-Cookie" in response.headers
    assert "sm_login_csrf=%D0%B4" not in response.headers["Set-Cookie"]


def test_login_csrf_is_stable_across_tabs(base_url):
    session = _session()
    first = session.get(f"{base_url}/login", timeout=5)
    second = session.get(f"{base_url}/login", timeout=5)
    pattern = r'name="csrf_token" value="([^"]+)"'
    token_a = re.search(pattern, first.text).group(1)
    token_b = re.search(pattern, second.text).group(1)
    assert token_a == token_b


def test_admin_login_and_dashboard(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    response = session.get(f"{base_url}/", timeout=5)
    assert response.status_code == 200
    assert "/static/app.js" in response.text
    assert "Administración" in response.text
    assert "MODO DEMOSTRACIÓN" not in response.text
    assert "sm_session=" in response.headers.get("Set-Cookie", "") or \
        session.cookies.get("sm_session")


def test_forced_password_change_blocks_admin_api(base_url, authdb, login_as):
    authdb.create_user(
        "forceadmin", "Force Admin", "admin", "Force-Password-123",
        must_change_password=True,
    )
    session = _session()
    login_as(session, base_url, "forceadmin", "Force-Password-123")
    csrf = _csrf(session, base_url)
    blocked = session.get(f"{base_url}/api/admin/users", timeout=5)
    assert blocked.status_code == 403
    assert blocked.json()["code"] == "password_change_required"
    for path in ("/api/data", "/api/logs?source=system", "/api/history"):
        response = session.get(f"{base_url}{path}", timeout=5)
        assert response.status_code == 403
        assert response.json()["code"] == "password_change_required"
    assert session.get(f"{base_url}/", timeout=5).status_code == 200
    assert session.get(f"{base_url}/api/me", timeout=5).status_code == 200

    changed = session.post(
        f"{base_url}/api/account/password",
        json={"current_password": "Force-Password-123",
              "new_password": "Force-Password-456"},
        headers={"X-CSRF-Token": csrf},
        timeout=5,
    )
    assert changed.status_code == 200 and changed.json()["relogin"] is True
    assert session.get(f"{base_url}/api/me", timeout=5).status_code == 401

    fresh = _session()
    login_as(fresh, base_url, "forceadmin", "Force-Password-456")
    allowed = fresh.get(f"{base_url}/api/admin/users", timeout=5)
    assert allowed.status_code == 200


def test_header_and_controls(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    response = session.get(f"{base_url}/", timeout=5)
    text = response.text
    assert 'lang="es"' in text
    assert 'data-lang="es"' in text
    assert 'id="theme-toggle"' in text
    assert 'id="logout-btn"' in text
    assert 'id="password-dialog"' in text
    assert "viewport-fit=cover" in text


def test_session_cookie_is_httponly(base_url):
    session = _session()
    page = session.get(f"{base_url}/login", timeout=5)
    import re
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    response = session.post(
        f"{base_url}/login",
        data={"username": "admin", "password": "Admin-Password-123",
              "csrf_token": token},
        allow_redirects=False,
        timeout=5,
    )
    cookie = response.headers["Set-Cookie"]
    assert "HttpOnly" in cookie
    assert "SameSite=Lax" in cookie
    assert "Path=/" in cookie
    assert response.headers.get("Cache-Control") == "no-store"


def test_logout_clears_session(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    response = session.post(f"{base_url}/logout",
                            headers={"X-CSRF-Token": csrf}, json={},
                            timeout=5)
    assert response.status_code == 200
    follow = session.get(f"{base_url}/", allow_redirects=False, timeout=5)
    assert follow.status_code == 302


def test_logout_accepts_https_origin_behind_proxy(base_url, login_as):
    # Regression: the browser sends Origin: https://... when TLS terminates at
    # Cloudflare/Caddy/Nginx while the app still speaks plaintext to loopback.
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    host = base_url.split("://", 1)[1]
    response = session.post(
        f"{base_url}/logout",
        headers={"X-CSRF-Token": csrf, "Origin": f"https://{host}"},
        json={}, timeout=5,
    )
    assert response.status_code == 200, response.text
    follow = session.get(f"{base_url}/", allow_redirects=False, timeout=5)
    assert follow.status_code == 302


def test_logout_rejects_foreign_origin(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    response = session.post(
        f"{base_url}/logout",
        headers={"X-CSRF-Token": csrf, "Origin": "https://evil.example"},
        json={}, timeout=5,
    )
    assert response.status_code == 403
    # The session must survive a rejected logout.
    assert session.get(f"{base_url}/", timeout=5).status_code == 200


def test_logout_rejects_malformed_origin_and_non_ascii_csrf(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    malformed_origin = session.post(
        f"{base_url}/logout",
        headers={"X-CSRF-Token": csrf, "Origin": "http://["},
        json={}, timeout=5,
    )
    assert malformed_origin.status_code == 403
    non_ascii = session.post(
        f"{base_url}/logout",
        headers={"X-CSRF-Token": "ñ" * 43},
        json={}, timeout=5,
    )
    assert non_ascii.status_code == 403
    assert session.get(f"{base_url}/api/me", timeout=5).status_code == 200


def test_https_proxy_marks_cookies_secure_and_sends_hsts(base_url, tmp_config):
    tmp_config.trust_proxy = True
    proxied = requests.get(
        f"{base_url}/login",
        headers={"X-Forwarded-Proto": "https"}, timeout=5,
    )
    assert proxied.status_code == 200
    assert "Secure" in proxied.headers["Set-Cookie"]
    assert proxied.headers.get("Strict-Transport-Security")

    plain = requests.get(f"{base_url}/login", timeout=5)
    assert "Strict-Transport-Security" not in plain.headers
    assert "Secure" not in plain.headers["Set-Cookie"]


def test_https_proxy_sends_hsts_on_admin_api_and_errors(base_url, tmp_config,
                                                         login_as):
    tmp_config.trust_proxy = True
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    headers = {"X-Forwarded-Proto": "https"}
    ok = session.get(f"{base_url}/api/admin/users", headers=headers, timeout=5)
    assert ok.status_code == 200
    assert ok.headers.get("Strict-Transport-Security")
    bad = session.get(f"{base_url}/api/logs?source=bogus", headers=headers,
                      timeout=5)
    assert bad.status_code == 400
    assert bad.headers.get("Strict-Transport-Security")


def test_logout_behind_https_proxy_clears_secure_cookie(base_url, tmp_config):
    # requests refuses to store/send Secure cookies over the plaintext test
    # server, so emulate the browser by carrying the Cookie header ourselves.
    tmp_config.trust_proxy = True
    headers = {"X-Forwarded-Proto": "https"}
    host = base_url.split("://", 1)[1]
    page = requests.get(f"{base_url}/login", headers=headers, timeout=5)
    token = re.search(r'name="csrf_token" value="([^"]+)"', page.text).group(1)
    login_csrf = page.cookies.get("sm_login_csrf")
    assert login_csrf
    login = requests.post(
        f"{base_url}/login",
        data={"username": "admin", "password": "Admin-Password-123",
              "csrf_token": token},
        headers={**headers, "Cookie": f"sm_login_csrf={login_csrf}"},
        allow_redirects=False, timeout=5,
    )
    assert login.status_code == 303, login.text
    assert "Secure" in login.headers["Set-Cookie"]
    session_token = login.cookies.get("sm_session")
    assert session_token
    cookie = {"Cookie": f"sm_session={session_token}"}

    me = requests.get(f"{base_url}/api/me", headers={**headers, **cookie},
                      timeout=5)
    assert me.status_code == 200
    csrf = me.json()["csrf_token"]
    logout = requests.post(
        f"{base_url}/logout",
        headers={**headers, **cookie, "X-CSRF-Token": csrf,
                 "Origin": f"https://{host}"},
        json={}, timeout=5,
    )
    assert logout.status_code == 200, logout.text
    cleared = logout.headers["Set-Cookie"]
    assert "Max-Age=0" in cleared
    assert "Secure" in cleared
    follow = requests.get(f"{base_url}/", headers={**headers, **cookie},
                          allow_redirects=False, timeout=5)
    assert follow.status_code == 302


# -------------------------------------------------------------------- roles

def test_viewer_can_read_but_not_admin(base_url, login_as):
    session = _session()
    login_as(session, base_url, "viewer", "Viewer-Password-123")
    assert session.get(f"{base_url}/", timeout=5).status_code == 200
    assert session.get(f"{base_url}/api/data", timeout=5).status_code == 200
    assert session.get(f"{base_url}/api/logs?source=system", timeout=5).status_code == 200
    assert session.get(f"{base_url}/api/history?hours=1", timeout=5).status_code == 200
    assert session.get(f"{base_url}/metrics", timeout=5).status_code == 200
    assert session.get(f"{base_url}/admin", timeout=5).status_code == 403
    assert session.get(f"{base_url}/api/admin/users", timeout=5).status_code == 403


def test_guest_sees_only_demo_data(base_url, login_as):
    session = _session()
    login_as(session, base_url, GUEST_USERNAME, GUEST_PASSWORD)
    page = session.get(f"{base_url}/", timeout=5)
    assert page.status_code == 200
    assert "MODO DEMOSTRACIÓN" in page.text
    assert "datos ficticios" in page.text
    assert "Administración" not in page.text

    data = session.get(f"{base_url}/api/data", timeout=5).json()
    assert data["demo"] is True
    assert data["hostname"] == "demo-node"
    assert all(
        reading["sensor"].startswith("demo")
        for reading in data["temperature_readings"]
    )

    logs = session.get(f"{base_url}/api/logs?source=system", timeout=5).json()
    assert any("simulated" in line for line in logs["lines"])

    history = session.get(f"{base_url}/api/history?hours=1", timeout=5).json()
    assert history["points"]

    metrics = session.get(f"{base_url}/metrics", timeout=5).text
    assert "demo data" in metrics

    export = session.get(f"{base_url}/api/export?format=csv", timeout=5)
    assert export.status_code == 200
    assert "demo-cpu" in export.text

    assert session.get(f"{base_url}/admin", timeout=5).status_code == 403
    assert session.get(f"{base_url}/api/admin/users", timeout=5).status_code == 403


def test_guest_never_touches_real_storage(tmp_config, authdb, server_factory,
                                          login_as):
    class ExplodingStorage:
        enabled = True

        def insert_temperatures(self, *args, **kwargs):
            raise AssertionError("guest request reached real storage")

        def history(self, *args, **kwargs):
            raise AssertionError("guest request reached real history")

        def export_rows(self, *args, **kwargs):
            raise AssertionError("guest request reached real export")

    _, url = server_factory(tmp_config, ExplodingStorage(), authdb=authdb)
    session = _session()
    login_as(session, url, GUEST_USERNAME, GUEST_PASSWORD)
    assert session.get(f"{url}/api/data", timeout=5).status_code == 200
    assert session.get(f"{url}/api/history?hours=1", timeout=5).status_code == 200
    assert session.get(f"{url}/api/export", timeout=5).status_code == 200


def test_admin_page_and_user_management(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    page = session.get(f"{base_url}/admin", timeout=5)
    assert page.status_code == 200
    assert "Usuarios" in page.text
    assert "/static/admin.js" in page.text

    csrf = _csrf(session, base_url)
    headers = {"X-CSRF-Token": csrf}

    created = session.post(
        f"{base_url}/api/admin/users", headers=headers, timeout=5,
        json={"username": "operator", "display_name": "Operator",
              "role": "viewer", "password": "Operator-Password-123",
              "must_change_password": False},
    )
    assert created.status_code == 201, created.text
    user = created.json()["user"]
    assert user["role"] == "viewer"

    updated = session.post(
        f"{base_url}/api/admin/users/{user['id']}", headers=headers,
        json={"display_name": "Renamed", "role": "admin", "is_active": True},
        timeout=5,
    )
    assert updated.status_code == 200
    assert updated.json()["user"]["display_name"] == "Renamed"

    password = session.post(
        f"{base_url}/api/admin/users/{user['id']}/password", headers=headers,
        json={"password": "New-Operator-Password-123"}, timeout=5,
    )
    assert password.status_code == 200

    listing = session.get(f"{base_url}/api/admin/users", timeout=5)
    assert any(item["username"] == "operator"
               for item in listing.json()["users"])

    deleted = session.post(
        f"{base_url}/api/admin/users/{user['id']}/delete", headers=headers,
        json={}, timeout=5,
    )
    assert deleted.status_code == 200


def test_admin_cannot_remove_last_admin(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    me = session.get(f"{base_url}/api/me", timeout=5).json()["user"]
    response = session.post(
        f"{base_url}/api/admin/users/{me['id']}", timeout=5,
        headers={"X-CSRF-Token": csrf},
        json={"role": "viewer"},
    )
    assert response.status_code == 400


def test_admin_creates_and_revokes_api_token(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    me = session.get(f"{base_url}/api/me", timeout=5).json()["user"]

    created = session.post(
        f"{base_url}/api/admin/tokens",
        headers={"X-CSRF-Token": csrf},
        json={"user_id": me["id"], "name": "prometheus",
              "expires_days": 30},
        timeout=5,
    )
    assert created.status_code == 201, created.text
    token = created.json()["token"]
    token_id = created.json()["api_token"]["id"]
    assert token.startswith("sm_")

    headers = {"Authorization": f"Bearer {token}"}
    assert requests.get(f"{base_url}/api/data", headers=headers,
                        timeout=5).status_code == 200
    assert requests.get(f"{base_url}/metrics", headers=headers,
                        timeout=5).status_code == 200
    assert requests.get(f"{base_url}/", headers=headers,
                        timeout=5).status_code == 200

    revoked = session.post(
        f"{base_url}/api/admin/tokens/{token_id}/revoke",
        headers={"X-CSRF-Token": csrf}, json={}, timeout=5,
    )
    assert revoked.status_code == 200
    assert requests.get(f"{base_url}/api/data", headers=headers,
                        timeout=5).status_code == 401


def test_admin_settings_and_secret_masking(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    headers = {"X-CSRF-Token": csrf}

    current = session.get(f"{base_url}/api/admin/settings", timeout=5)
    assert current.status_code == 200
    assert "threshold_warn" in current.json()["values"]
    assert "value" not in current.json()["secrets"]["tg_token"]

    response = session.post(
        f"{base_url}/api/admin/settings",
        headers=headers, timeout=5,
        json={"set": {
            "threshold_warn": 70,
            "channels": ["ntfy"],
            "ntfy_topic": "private-test-topic",
            "tg_token": "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA",
        }, "reset": []},
    )
    assert response.status_code == 200, response.text
    view = response.json()
    assert view["values"]["threshold_warn"] == 70
    assert view["values"]["channels"] == ["ntfy"]
    assert view["secrets"]["tg_token"]["configured"] is True
    assert view["secrets"]["ntfy_topic"]["configured"] is True
    assert "private-test-topic" not in response.text
    assert "AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA" not in response.text

    reset = session.post(
        f"{base_url}/api/admin/settings",
        headers=headers, timeout=5,
        json={"set": {}, "reset": ["tg_token", "ntfy_topic"]},
    )
    assert reset.status_code == 200
    assert reset.json()["secrets"]["tg_token"]["configured"] is False


def test_admin_settings_reject_invalid_thresholds(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    response = session.post(
        f"{base_url}/api/admin/settings",
        headers={"X-CSRF-Token": csrf}, timeout=5,
        json={"set": {"threshold_warn": 95}, "reset": []},
    )
    assert response.status_code == 400


def test_admin_settings_reject_internal_ntfy_server(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    for server in (
        "http://127.0.0.1:8080",
        "https://127.0.0.1:8080",
        "https://169.254.169.254",
        "https://localhost",
    ):
        response = session.post(
            f"{base_url}/api/admin/settings",
            headers={"X-CSRF-Token": csrf}, timeout=5,
            json={"set": {"ntfy_server": server}, "reset": []},
        )
        assert response.status_code == 400, (server, response.text)


@responses.activate
def test_admin_quick_test_sends_telegram(base_url, tmp_config, login_as):
    responses.add(
        responses.POST, "https://api.telegram.org/botTOKEN/sendMessage",
        json={"ok": True}, status=200,
    )
    responses.add_passthru(re.compile(r"^http://127\.0\.0\.1:\d+/"))
    tmp_config.channels = ["telegram"]
    tmp_config.tg_token = "TOKEN"
    tmp_config.tg_chat_id = "123"

    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    response = session.post(
        f"{base_url}/api/admin/settings/test",
        headers={"X-CSRF-Token": csrf}, json={}, timeout=5,
    )
    assert response.status_code == 200, response.text
    assert response.json() == {
        "ok": True,
        "channels": [{
            "name": "telegram", "configured": True, "sent": True,
            "reason": "ok",
        }],
    }
    assert "TOKEN" not in response.text
    assert "\"123\"" not in response.text


def test_admin_quick_test_reports_unconfigured_channel(base_url, tmp_config,
                                                       login_as):
    tmp_config.channels = ["ntfy"]
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    response = session.post(
        f"{base_url}/api/admin/settings/test",
        headers={"X-CSRF-Token": csrf}, json={}, timeout=5,
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["ok"] is False
    assert body["channels"] == [{
        "name": "ntfy", "configured": False, "sent": False,
        "reason": "not_configured",
    }]


def test_admin_quick_test_without_channels(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    response = session.post(
        f"{base_url}/api/admin/settings/test",
        headers={"X-CSRF-Token": csrf}, json={}, timeout=5,
    )
    assert response.status_code == 400


def test_admin_quick_test_requires_csrf(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    response = session.post(
        f"{base_url}/api/admin/settings/test", json={}, timeout=5,
    )
    assert response.status_code == 403


@pytest.mark.parametrize("username,password", [
    ("viewer", "Viewer-Password-123"),
    (GUEST_USERNAME, GUEST_PASSWORD),
])
def test_admin_quick_test_is_admin_only(base_url, login_as, username,
                                        password):
    session = _session()
    login_as(session, base_url, username, password)
    csrf = _csrf(session, base_url)
    response = session.post(
        f"{base_url}/api/admin/settings/test",
        headers={"X-CSRF-Token": csrf}, json={}, timeout=5,
    )
    assert response.status_code == 403


def test_admin_quick_test_rate_limited(base_url, tmp_config, login_as):
    tmp_config.channels = ["ntfy"]
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    csrf = _csrf(session, base_url)
    headers = {"X-CSRF-Token": csrf}
    for _ in range(3):
        response = session.post(
            f"{base_url}/api/admin/settings/test",
            headers=headers, json={}, timeout=5,
        )
        assert response.status_code == 200
    blocked = session.post(
        f"{base_url}/api/admin/settings/test",
        headers=headers, json={}, timeout=5,
    )
    assert blocked.status_code == 429
    assert blocked.headers["Retry-After"] == "60"


def test_admin_page_has_quick_test_button(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    page = session.get(f"{base_url}/admin", timeout=5)
    assert page.status_code == 200
    assert 'id="settings-test"' in page.text
    assert 'id="settings-test-result"' in page.text


def test_csrf_is_required_for_session_writes(base_url, login_as):
    session = _session()
    login_as(session, base_url, "admin", "Admin-Password-123")
    response = session.post(
        f"{base_url}/api/admin/users", timeout=5,
        json={"username": "nobody", "display_name": "Nobody",
              "role": "viewer", "password": "Nobody-Password-123"},
    )
    assert response.status_code == 403


# ------------------------------------------------------------------- data API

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


def test_api_logs_requires_auth(base_url):
    assert requests.get(f"{base_url}/api/logs?source=alerts",
                        timeout=5).status_code == 401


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
        "web.datasource.get_system_info",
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
    series = response.json()["series"]
    assert series and series[0]["label"] == "Core 0"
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
    assert response.json()[0]["sensor"] == "cpu"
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


# ----------------------------------------------------------------- misc HTTP

def test_404(base_url, auth_headers):
    assert requests.get(f"{base_url}/nope", headers=auth_headers,
                        timeout=5).status_code == 404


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
    assert "Server" not in response.headers


def test_unsupported_method_has_security_headers(base_url):
    parsed = base_url.split(":")
    host = parsed[1].replace("//", "")
    port = int(parsed[2])
    with socket_create(host, port) as raw:
        raw.sendall(
            b"TRACE / HTTP/1.1\r\nHost: x\r\nConnection: close\r\n\r\n"
        )
        data = b""
        while True:
            chunk = raw.recv(4096)
            if not chunk:
                break
            data += chunk
    head = data.split(b"\r\n\r\n", 1)[0].decode("latin1")
    assert head.startswith("HTTP/1.1 501")
    lower = head.lower()
    for header in (
        "x-content-type-options:",
        "x-frame-options:",
        "referrer-policy:",
        "content-security-policy:",
        "permissions-policy:",
    ):
        assert header in lower
    assert "\r\nserver:" not in lower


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


def test_static_app_js(base_url, auth_headers):
    response = requests.get(f"{base_url}/static/app.js", headers=auth_headers,
                            timeout=5)
    assert response.status_code == 200
    assert "javascript" in response.headers["Content-Type"]
    assert "/api/account/password" in response.text


def test_static_service_worker_does_not_cache_pages(base_url, auth_headers):
    response = requests.get(f"{base_url}/static/sw.js", headers=auth_headers,
                            timeout=5)
    assert response.status_code == 200
    assert '"/"' not in response.text
    assert "startsWith(\"/static/\")" in response.text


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


def test_rate_limit_returns_429(tmp_config, server_factory):
    tmp_config.rate_limit_per_min = 2
    _, url = server_factory(tmp_config)
    first = requests.get(f"{url}/login", timeout=5)
    second = requests.get(f"{url}/login", timeout=5)
    third = requests.get(f"{url}/login", timeout=5)
    assert first.status_code == 200
    assert second.status_code == 200
    assert third.status_code == 429
    assert third.headers["Retry-After"] == "60"
    # Health checks must not consume the visitor rate-limit budget.
    assert requests.get(f"{url}/healthz", timeout=5).status_code == 200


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


def test_tls_stalled_handshake_does_not_block_requests(tmp_config,
                                                       server_factory,
                                                       tls_cert):
    cert, key = tls_cert
    _, url = server_factory(tmp_config, certfile=cert, keyfile=key)
    parsed = url.replace("https://", "").split(":")
    stalled = socket_create(parsed[0], int(parsed[1]))
    try:
        time.sleep(0.2)
        response = requests.get(f"{url}/healthz", verify=False, timeout=3)
        assert response.status_code == 200
    finally:
        stalled.close()


def socket_create(host: str, port: int):
    import socket
    return socket.create_connection((host, port), timeout=5)
