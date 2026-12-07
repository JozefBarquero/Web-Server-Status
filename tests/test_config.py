from __future__ import annotations

from pathlib import Path

import pytest

from config import Config, load_config, mask_secret, redacted

ENV_KEYS = [
    "MONITOR_AUTH_TOKEN", "MONITOR_BIND", "MONITOR_PORT", "MONITOR_AUTH_MODE",
    "MONITOR_CONFIG", "MONITOR_RATE_LIMIT", "MONITOR_LOG_DIR", "TG_TOKEN",
    "TG_CHAT_ID", "MONITOR_CHANNELS", "MONITOR_QUIET_HOURS",
]


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setenv("MONITOR_AUTH_TOKEN", "secret-token-value")
    yield


def _write_toml(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[server]
bind = "127.0.0.1"
port = 55001
auth_mode = "bearer"
rate_limit_per_min = 10

[alerts]
threshold_warn = 70.0
threshold_crit = 80.0
""",
        encoding="utf-8",
    )
    return path


def test_precedence_cli_env_toml_defaults(tmp_path, monkeypatch):
    path = _write_toml(tmp_path)
    monkeypatch.setenv("MONITOR_PORT", "55002")
    monkeypatch.setenv("MONITOR_RATE_LIMIT", "20")

    cfg = load_config(["--config", str(path), "--port", "55003",
                       "--threshold-warn", "65"])

    assert cfg.port == 55003                    # CLI wins
    assert cfg.rate_limit_per_min == 20         # env wins over TOML
    assert cfg.threshold_warn == 65.0           # CLI wins
    assert cfg.threshold_crit == 80.0           # TOML wins over default
    assert cfg.bind == "127.0.0.1"              # default
    assert cfg.auth_token == "secret-token-value"


def test_missing_explicit_config_fails(tmp_path):
    with pytest.raises(SystemExit) as exc:
        load_config(["--config", str(tmp_path / "nope.toml")])
    assert exc.value.code == 2


def test_auth_token_required(monkeypatch):
    monkeypatch.delenv("MONITOR_AUTH_TOKEN")
    with pytest.raises(SystemExit) as exc:
        load_config(["--no-gui"])
    assert exc.value.code == 2


def test_explicit_none_auth_is_allowed(monkeypatch):
    monkeypatch.delenv("MONITOR_AUTH_TOKEN")
    cfg = load_config(["--auth-mode", "none", "--no-gui"])
    assert cfg.auth_mode == "none"


def test_no_auth_requires_confirmation(monkeypatch):
    monkeypatch.delenv("MONITOR_AUTH_TOKEN")
    with pytest.raises(SystemExit) as exc:
        load_config(["--no-auth", "--no-gui"])
    assert exc.value.code == 2


def test_no_auth_with_confirmation(monkeypatch):
    monkeypatch.delenv("MONITOR_AUTH_TOKEN")
    cfg = load_config(["--no-auth", "--i-know-what-im-doing", "--no-gui"])
    assert cfg.auth_mode == "none"


@pytest.mark.parametrize("argv", [
    ["--port", "0"],
    ["--port", "70000"],
    ["--bind", "not-an-ip"],
    ["--tls-cert", "/tmp/cert.pem"],
    ["--threshold-warn", "90", "--threshold-crit", "80"],
    ["--log-level", "INFO"],
])
def test_validation_failures(argv):
    if argv == ["--log-level", "INFO"]:
        # this one is valid, included to assert no accidental failure
        cfg = load_config(argv)
        assert cfg.log_level == "INFO"
        return
    with pytest.raises(SystemExit) as exc:
        load_config(argv)
    assert exc.value.code == 2


def test_none_auth_on_public_bind_requires_confirmation(monkeypatch):
    monkeypatch.delenv("MONITOR_AUTH_TOKEN")
    with pytest.raises(SystemExit):
        load_config(["--auth-mode", "none", "--bind", "0.0.0.0"])
    cfg = load_config(["--auth-mode", "none", "--bind", "0.0.0.0",
                       "--i-know-what-im-doing"])
    assert cfg.auth_mode == "none"


def test_bad_quiet_hours():
    with pytest.raises(SystemExit):
        load_config(["--quiet-hours", "25:00-08:00"])


def test_bad_env_value(monkeypatch):
    monkeypatch.setenv("MONITOR_PORT", "not-a-number")
    with pytest.raises(SystemExit):
        load_config([])


def test_mask_secret():
    assert mask_secret("") == "<unset>"
    assert mask_secret("abcd") == "****"
    assert mask_secret("1234567890") == "******7890"


def test_redacted_masks_secrets():
    cfg = Config(auth_token="supersecret", tg_token="telegram-token",
                 discord_webhook="https://discord/webhook/secret")
    payload = redacted(cfg)
    assert "supersecret" not in str(payload)
    assert "telegram-token" not in str(payload)
    assert "secret" not in payload["discord_webhook"]
    assert payload["auth_token"].endswith("cret")


def test_toml_channels_and_optional_sections(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        """
[alerts]
channels = "telegram,ntfy"
quiet_hours = "01:00-03:00"
[ntfy]
topic = "abc"
""",
        encoding="utf-8",
    )
    cfg = load_config(["--config", str(path)])
    assert cfg.channels == ["telegram", "ntfy"]
    assert cfg.ntfy_topic == "abc"
    assert cfg.quiet_hours == "01:00-03:00"
