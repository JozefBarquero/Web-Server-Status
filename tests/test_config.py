from __future__ import annotations

from pathlib import Path

import pytest

import config as config_module
from config import Config, load_config, mask_secret, redacted

ENV_KEYS = [
    "MONITOR_AUTH_TOKEN", "MONITOR_AUTH_MODE", "MONITOR_AUTH_DB",
    "MONITOR_BIND", "MONITOR_PORT", "MONITOR_CONFIG", "MONITOR_RATE_LIMIT",
    "MONITOR_LOG_DIR", "TG_TOKEN", "TG_CHAT_ID", "MONITOR_CHANNELS",
    "MONITOR_QUIET_HOURS", "MONITOR_COOKIE_SECURE", "MONITOR_TRUST_PROXY",
    "MONITOR_SESSION_HOURS", "MONITOR_SESSION_IDLE_MINUTES",
    "MONITOR_I_KNOW_WHAT_IM_DOING",
]


@pytest.fixture(autouse=True)
def _isolated_env(monkeypatch, tmp_path):
    for key in ENV_KEYS:
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(
        config_module, "DEFAULT_CONFIG_PATH", str(tmp_path / "missing.toml")
    )
    yield


def _write_toml(tmp_path: Path) -> Path:
    path = tmp_path / "config.toml"
    path.write_text(
        """
[server]
bind = "127.0.0.1"
port = 55001
auth_db = "/tmp/auth.db"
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
    assert cfg.bind == "127.0.0.1"
    assert cfg.auth_db == "/tmp/auth.db"


def test_defaults_need_no_token():
    cfg = load_config(["--no-gui"])
    assert cfg.auth_db.endswith("auth.db")
    assert cfg.session_hours == 12
    assert not cfg.tls_enabled


def test_legacy_auth_env_is_ignored(monkeypatch):
    monkeypatch.setenv("MONITOR_AUTH_TOKEN", "obsolete")
    monkeypatch.setenv("MONITOR_AUTH_MODE", "none")
    cfg = load_config(["--no-gui"])
    assert not hasattr(cfg, "auth_token")
    assert not hasattr(cfg, "auth_mode")


def test_missing_explicit_config_fails(tmp_path):
    with pytest.raises(SystemExit) as exc:
        load_config(["--config", str(tmp_path / "nope.toml")])
    assert exc.value.code == 2


def test_tls_is_mandatory_for_remote_binds():
    with pytest.raises(SystemExit) as exc:
        load_config(["--bind", "0.0.0.0", "--no-gui"])
    assert exc.value.code == 2


def test_remote_plaintext_opt_in():
    cfg = load_config(["--bind", "0.0.0.0", "--i-know-what-im-doing",
                       "--no-gui"])
    assert cfg.i_know_what_im_doing


def test_remote_plaintext_opt_in_from_toml(tmp_path):
    path = tmp_path / "config.toml"
    path.write_text(
        '[server]\nbind = "0.0.0.0"\ni_know_what_im_doing = true\n',
        encoding="utf-8",
    )
    cfg = load_config(["--config", str(path), "--no-gui"])
    assert cfg.i_know_what_im_doing
    assert cfg.bind == "0.0.0.0"


def test_tls_enables_secure_cookies(tmp_path):
    cfg = load_config(["--tls-cert", "/tmp/cert.pem",
                       "--tls-key", "/tmp/key.pem", "--no-gui"])
    assert cfg.tls_enabled and cfg.cookie_secure


@pytest.mark.parametrize("argv", [
    ["--port", "0"],
    ["--port", "70000"],
    ["--bind", "not-an-ip"],
    ["--tls-cert", "/tmp/cert.pem"],
    ["--threshold-warn", "90", "--threshold-crit", "80"],
    ["--session-hours", "0"],
    ["--session-hours", "2", "--session-idle-minutes", "180"],
    ["--init-admin", "root", "--reset-password", "root"],
])
def test_validation_failures(argv):
    with pytest.raises(SystemExit) as exc:
        load_config(argv)
    assert exc.value.code == 2


def test_log_level_is_validated():
    assert load_config(["--log-level", "DEBUG"]).log_level == "DEBUG"


def test_session_settings_from_env(monkeypatch):
    monkeypatch.setenv("MONITOR_SESSION_HOURS", "24")
    monkeypatch.setenv("MONITOR_SESSION_IDLE_MINUTES", "15")
    cfg = load_config(["--no-gui"])
    assert cfg.session_hours == 24
    assert cfg.session_idle_minutes == 15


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
    cfg = Config(tg_token="telegram-token", tg_chat_id="123456789",
                 ntfy_topic="private-topic",
                 discord_webhook="https://discord.com/api/webhooks/secret")
    payload = redacted(cfg)
    assert "telegram-token" not in str(payload)
    assert "private-topic" not in str(payload)
    assert "secret" not in payload["discord_webhook"]
    assert payload["tg_token"].endswith("oken")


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
