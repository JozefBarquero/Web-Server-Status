from __future__ import annotations

import time

import pytest

import passwords
from authdb import AuthDB
from config import Config
from passwords import (
    dummy_verify, hash_password, validate_password, validate_username,
    verify_password,
)
from web.auth import (
    AuthError, Principal, authenticate, check_login_csrf, effective_scheme,
    get_client_ip, hsts_enabled, parse_cookies, rate_limit, rate_limit_key,
    require_csrf, require_role, reset_rate_limits, secure_cookies,
)


class FakeHandler:
    def __init__(self, headers: dict[str, str] | None = None,
                 command: str = "GET",
                 client: tuple[str, int] = ("127.0.0.1", 5000)) -> None:
        self.headers = headers or {}
        self.command = command
        self.client_address = client


# ------------------------------------------------------------------ passwords

def test_hash_and_verify():
    stored = hash_password("correct horse battery staple")
    assert stored.startswith("scrypt$N=")
    assert "correct horse battery staple" not in stored
    ok, rehash = verify_password("correct horse battery staple", stored)
    assert ok and not rehash


def test_verify_wrong_password():
    stored = hash_password("correct horse battery staple")
    ok, _ = verify_password("wrong password entirely", stored)
    assert not ok


def test_verify_reports_weaker_hash(monkeypatch):
    monkeypatch.setattr(passwords, "SCRYPT_N", 2 ** 11)
    stored = hash_password("correct horse battery staple", n=2 ** 10)
    ok, rehash = verify_password("correct horse battery staple", stored)
    assert ok and rehash


def test_malformed_hashes_are_rejected():
    for stored in ("", "plaintext", "scrypt$bad$x$y$z", None):
        ok, rehash = verify_password("anything", stored)
        assert not ok and not rehash


def test_production_scrypt_parameters_fit_memory_budget():
    # Regression: OpenSSL defaults to a 32 MiB cap, which is the exact working
    # set of the production parameters and made account creation fail with
    # "memory limit exceeded".
    stored = hash_password("correct horse battery staple", n=2 ** 15)
    ok, _ = verify_password("correct horse battery staple", stored)
    assert ok


def test_dummy_verify_is_harmless():
    dummy_verify("")
    dummy_verify("some password")


def test_empty_password_still_runs_kdf(monkeypatch):
    stored = hash_password("Strong-Pass-123")
    calls = []
    real_scrypt = passwords.hashlib.scrypt

    def spy(*args, **kwargs):
        calls.append(1)
        return real_scrypt(*args, **kwargs)

    monkeypatch.setattr(passwords.hashlib, "scrypt", spy)
    assert verify_password("", stored) == (False, False)
    assert len(calls) == 1


def test_username_policy():
    assert validate_username("  admin  ") == "admin"
    for bad in ("ab", "has space", "ñandú", "a" * 33, ""):
        with pytest.raises(ValueError):
            validate_username(bad)


def test_password_policy():
    validate_password("Good-Password-123", "admin")
    for bad in (
        "short",
        "password1234",
        "adminadmin12",
        "aaaaaaaaaaaaaaaa",
        " leading-space-123",
    ):
        with pytest.raises(ValueError):
            validate_password(bad, "admin")


# --------------------------------------------------------------- rate limits

def test_rate_limit_blocks_after_limit():
    reset_rate_limits()
    results = [rate_limit("10.0.0.1", 60) for _ in range(61)]
    assert all(results[:60])
    assert results[60] is False


def test_rate_limit_per_key_is_independent():
    reset_rate_limits()
    assert rate_limit_key("a", 1)
    assert not rate_limit_key("a", 1)
    assert rate_limit_key("b", 1)


# ------------------------------------------------------------------- cookies

def test_parse_cookies():
    assert parse_cookies("a=1; b=hello%20world; bad") == {
        "a": "1", "b": "hello world",
    }


def test_login_csrf_cookie_must_match(tmp_config):
    token = "a" * 32
    handler = FakeHandler({"Cookie": f"sm_login_csrf={token}"})
    assert check_login_csrf(handler, token, tmp_config)
    assert not check_login_csrf(handler, "nope", tmp_config)
    assert not check_login_csrf(handler, "b" * 32, tmp_config)
    assert not check_login_csrf(FakeHandler(), token, tmp_config)
    assert not check_login_csrf(
        FakeHandler({"Cookie": "sm_login_csrf=%C3%B1" * 32}), "ñ" * 32, tmp_config
    )


def test_secure_cookies_tls_and_proxy(tmp_config):
    assert not secure_cookies(tmp_config)
    tmp_config.cookie_secure = True
    assert secure_cookies(tmp_config)
    tmp_config.cookie_secure = False
    tmp_config.trust_proxy = True
    handler = FakeHandler({"X-Forwarded-Proto": "https"})
    assert secure_cookies(tmp_config, handler)


def test_effective_scheme_ignores_forwarded_headers_without_trust(tmp_config):
    handler = FakeHandler({"X-Forwarded-Proto": "https"})
    assert effective_scheme(tmp_config, handler) == "http"
    tmp_config.trust_proxy = True
    assert effective_scheme(tmp_config, handler) == "https"
    assert hsts_enabled(tmp_config, handler)


def test_effective_scheme_reads_cf_visitor(tmp_config):
    tmp_config.trust_proxy = True
    handler = FakeHandler({"CF-Visitor": '{"scheme":"https"}'})
    assert effective_scheme(tmp_config, handler) == "https"
    malformed = FakeHandler({"CF-Visitor": "not-json"})
    assert effective_scheme(tmp_config, malformed) == "http"


def test_effective_scheme_tls_and_cookie_secure(tmp_config):
    tmp_config.cookie_secure = True
    assert effective_scheme(tmp_config) == "https"
    tmp_config.cookie_secure = False
    tmp_config.tls_cert = "cert.pem"
    tmp_config.tls_key = "key.pem"
    assert effective_scheme(tmp_config) == "https"


# ---------------------------------------------------------------- identity

def test_authenticate_api_token(tmp_config, authdb, admin_user):
    token, _ = authdb.create_api_token(admin_user["id"], "prometheus")
    principal = authenticate(
        FakeHandler({"Authorization": f"Bearer {token}"}), tmp_config, authdb
    )
    assert principal is not None
    assert principal.role == "admin"
    assert principal.via == "token"


def test_authenticate_rejects_bad_token(tmp_config, authdb):
    with pytest.raises(AuthError) as exc:
        authenticate(FakeHandler({"Authorization": "Bearer nope"}),
                     tmp_config, authdb)
    assert exc.value.status == 401


def test_authenticate_session(tmp_config, authdb, viewer_user):
    session = authdb.create_session(viewer_user["id"], 3600, 600)
    principal = authenticate(
        FakeHandler({"Cookie": f"sm_session={session['token']}"}),
        tmp_config, authdb,
    )
    assert principal is not None
    assert principal.role == "viewer"
    assert principal.csrf_token == session["csrf_token"]


def test_anonymous_request(tmp_config, authdb):
    assert authenticate(FakeHandler(), tmp_config, authdb) is None


def test_expired_session_is_rejected(tmp_config, authdb, viewer_user):
    session = authdb.create_session(viewer_user["id"], 60, 60)
    token = session["token"]
    authdb.conn.execute(
        "UPDATE sessions SET expires_at = ? WHERE token_hash = "
        "(SELECT token_hash FROM sessions)", (int(time.time()) - 1,)
    )
    authdb.conn.commit()
    assert authdb.get_session(token) is None


def test_require_role():
    principal = Principal(1, "u", "U", "viewer", csrf_token="x")
    require_role(principal, "viewer", "admin")
    with pytest.raises(AuthError) as exc:
        require_role(principal, "admin")
    assert exc.value.status == 403
    with pytest.raises(AuthError):
        require_role(None, "viewer")


CSRF_TOKEN = "c" * 43


def test_require_csrf_for_sessions():
    principal = Principal(1, "u", "U", "admin", csrf_token=CSRF_TOKEN)
    handler = FakeHandler({"X-CSRF-Token": CSRF_TOKEN}, command="POST")
    require_csrf(handler, Config(), principal)
    with pytest.raises(AuthError):
        require_csrf(FakeHandler({"X-CSRF-Token": "bad"}, command="POST"),
                     Config(), principal)
    with pytest.raises(AuthError):
        require_csrf(FakeHandler({"X-CSRF-Token": "ñ" * 43}, command="POST"),
                     Config(), principal)


def test_require_csrf_exempts_api_tokens():
    principal = Principal(1, "u", "U", "admin", via="token")
    require_csrf(FakeHandler(command="POST"), Config(), principal)


def test_require_csrf_accepts_origin_with_different_scheme():
    # Reverse proxies terminate TLS, so the app may believe it is plaintext
    # while the browser's Origin is https.  Same host must still be accepted.
    principal = Principal(1, "u", "U", "admin", csrf_token=CSRF_TOKEN)
    handler = FakeHandler({
        "X-CSRF-Token": CSRF_TOKEN,
        "Host": "monitor.example.com",
        "Origin": "https://monitor.example.com",
    }, command="POST")
    require_csrf(handler, Config(), principal)


def test_require_csrf_rejects_foreign_origin():
    principal = Principal(1, "u", "U", "admin", csrf_token=CSRF_TOKEN)
    for origin in (
        "https://evil.example",
        "http://monitor.example.com.evil.example",
        "null",
        "ftp://monitor.example.com",
        "http://[",
    ):
        handler = FakeHandler({
            "X-CSRF-Token": CSRF_TOKEN,
            "Host": "monitor.example.com",
            "Origin": origin,
        }, command="POST")
        with pytest.raises(AuthError):
            require_csrf(handler, Config(), principal)


def test_get_client_ip_prefers_cf_connecting_ip(tmp_config):
    tmp_config.trust_proxy = True
    tmp_config.trust_cloudflare = True
    handler = FakeHandler({
        "CF-Connecting-IP": "203.0.113.7",
        "X-Forwarded-For": "198.51.100.1, 10.0.0.1",
    })
    assert get_client_ip(handler, tmp_config) == "203.0.113.7"
    # An invalid Cloudflare header must not override a valid X-Forwarded-For.
    invalid = FakeHandler({
        "CF-Connecting-IP": "not-an-ip",
        "X-Forwarded-For": "198.51.100.2",
    })
    assert get_client_ip(invalid, tmp_config) == "198.51.100.2"


def test_get_client_ip_ignores_spoofed_xff_prefix(tmp_config):
    tmp_config.trust_proxy = True
    handler = FakeHandler({
        "X-Forwarded-For": "1.2.3.4, 203.0.113.5",
    })
    # The trusted proxy appends the real client address last.
    assert get_client_ip(handler, tmp_config) == "203.0.113.5"


def test_get_client_ip_respects_untrusted_proxy(tmp_config):
    handler = FakeHandler({"X-Forwarded-For": "203.0.113.5"})
    assert get_client_ip(handler, tmp_config) == "127.0.0.1"
    tmp_config.trust_proxy = True
    assert get_client_ip(handler, tmp_config) == "203.0.113.5"
    remote = FakeHandler({"X-Forwarded-For": "203.0.113.5"},
                         client=("198.51.100.9", 1))
    assert get_client_ip(remote, tmp_config) == "198.51.100.9"


def test_password_storage_never_contains_plaintext(tmp_config, authdb):
    user = authdb.create_user("alice", "Alice", "viewer", "Secret-Password-123")
    row = authdb.get_user_row(user["id"])
    assert row is not None
    assert "Secret-Password-123" not in row["password_hash"]


def test_guest_account_is_reserved(tmp_config, authdb):
    from authdb import GUEST_PASSWORD, GUEST_USERNAME
    assert authdb.verify_credentials(GUEST_USERNAME, GUEST_PASSWORD)
    guest = next(u for u in authdb.list_users() if u["role"] == "guest")
    with pytest.raises(ValueError):
        authdb.delete_user(guest["id"])
    with pytest.raises(ValueError):
        authdb.set_password(guest["id"], "Another-Password-123")
