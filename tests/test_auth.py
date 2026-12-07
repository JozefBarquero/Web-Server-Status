from __future__ import annotations

import base64

import pytest

from config import Config
from web.auth import AuthError, check_auth, rate_limit, reset_rate_limits


class FakeHandler:
    def __init__(self, headers: dict[str, str]) -> None:
        self.headers = headers


def _cfg(mode: str, token: str = "s3cret") -> Config:
    return Config(auth_mode=mode, auth_token=token)


def test_bearer_valid():
    check_auth(FakeHandler({"Authorization": "Bearer s3cret"}),
               _cfg("bearer"))


def test_bearer_invalid():
    with pytest.raises(AuthError) as exc:
        check_auth(FakeHandler({"Authorization": "Bearer wrong"}),
                   _cfg("bearer"))
    assert exc.value.status == 401
    assert exc.value.headers["WWW-Authenticate"] == "Bearer"


def test_bearer_missing():
    with pytest.raises(AuthError):
        check_auth(FakeHandler({}), _cfg("bearer"))


def test_basic_valid():
    token = base64.b64encode(b"user:s3cret").decode()
    check_auth(FakeHandler({"Authorization": f"Basic {token}"}), _cfg("basic"))


def test_basic_invalid_password():
    token = base64.b64encode(b"user:nope").decode()
    with pytest.raises(AuthError) as exc:
        check_auth(FakeHandler({"Authorization": f"Basic {token}"}),
                   _cfg("basic"))
    assert "Basic" in exc.value.headers["WWW-Authenticate"]


def test_basic_malformed_base64():
    with pytest.raises(AuthError):
        check_auth(FakeHandler({"Authorization": "Basic !!!"}), _cfg("basic"))


def test_auth_none_is_noop():
    check_auth(FakeHandler({}), _cfg("none"))


def test_server_without_token_rejects():
    with pytest.raises(AuthError):
        check_auth(FakeHandler({}), _cfg("bearer", token=""))


def test_rate_limit_blocks_after_60():
    reset_rate_limits()
    results = [rate_limit("10.0.0.1", 60) for _ in range(61)]
    assert all(results[:60])
    assert results[60] is False


def test_rate_limit_per_ip_is_independent():
    reset_rate_limits()
    assert rate_limit("10.0.0.1", 1)
    assert not rate_limit("10.0.0.1", 1)
    assert rate_limit("10.0.0.2", 1)
