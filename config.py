"""Configuration loading with explicit precedence.

CLI arguments > environment variables > TOML file > safe defaults.

The loader is *fail-closed*: unless ``auth_mode`` is explicitly ``none`` an
authentication token is mandatory.  Secrets are never printed.
"""
from __future__ import annotations

import ipaddress
import os
import re
import sys
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, NoReturn

from cli import VERSION, parse_args

try:  # Python >= 3.11
    import tomllib as _toml
except ModuleNotFoundError:  # pragma: no cover - exercised on Python < 3.11
    import tomli as _toml  # type: ignore[no-redef]

DEFAULT_CONFIG_PATH = "~/.config/server-monitor/config.toml"
DEFAULT_LOG_DIR = "/var/log/server-monitor"
DEFAULT_DB_PATH = "/var/lib/server-monitor/history.db"

_QUIET_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")

# environment variable -> Config attribute
_ENV_MAP: dict[str, str] = {
    "TG_TOKEN": "tg_token",
    "TG_CHAT_ID": "tg_chat_id",
    "MONITOR_AUTH_TOKEN": "auth_token",
    "MONITOR_BIND": "bind",
    "MONITOR_PORT": "port",
    "MONITOR_AUTH_MODE": "auth_mode",
    "MONITOR_TLS_CERT": "tls_cert",
    "MONITOR_TLS_KEY": "tls_key",
    "MONITOR_RATE_LIMIT": "rate_limit_per_min",
    "MONITOR_LOG_DIR": "log_dir",
    "MONITOR_LOG_LEVEL": "log_level",
    "MONITOR_SQLITE_PATH": "sqlite_path",
    "MONITOR_RETENTION_DAYS": "retention_days",
    "MONITOR_STORAGE": "storage_enabled",
    "MONITOR_CHANNELS": "channels",
    "MONITOR_QUIET_HOURS": "quiet_hours",
    "NTFY_TOPIC": "ntfy_topic",
    "NTFY_SERVER": "ntfy_server",
    "DISCORD_WEBHOOK": "discord_webhook",
}

_INT_FIELDS = {"port", "rate_limit_per_min", "retention_days"}
_FLOAT_FIELDS = {
    "threshold_warn",
    "threshold_crit",
    "threshold_emergency",
    "recovery_margin",
    "cooldown_seconds",
}
_BOOL_FIELDS = {"storage_enabled"}


@dataclass
class Config:
    """Fully resolved runtime configuration."""

    # services / secrets
    tg_token: str = ""
    tg_chat_id: str = ""
    ntfy_topic: str = ""
    ntfy_server: str = "https://ntfy.sh"
    discord_webhook: str = ""

    # HTTP server
    auth_token: str = ""
    bind: str = "127.0.0.1"
    port: int = 54001
    auth_mode: str = "bearer"
    tls_cert: str = ""
    tls_key: str = ""
    rate_limit_per_min: int = 60

    # alerts
    threshold_warn: float = 75.0
    threshold_crit: float = 85.0
    threshold_emergency: float = 90.0
    cooldown_seconds: int = 300
    recovery_margin: float = 5.0
    channels: list[str] = field(default_factory=lambda: ["telegram"])
    quiet_hours: str = ""

    # storage
    storage_enabled: bool = True
    sqlite_path: str = DEFAULT_DB_PATH
    retention_days: int = 30

    # logging
    log_dir: str = DEFAULT_LOG_DIR
    log_level: str = "INFO"

    # runtime
    no_gui: bool = False
    dev: bool = False
    config_path: str = ""
    i_know_what_im_doing: bool = False

    @property
    def tls_enabled(self) -> bool:
        return bool(self.tls_cert and self.tls_key)

    @property
    def loopback(self) -> bool:
        try:
            return ipaddress.ip_address(self.bind).is_loopback
        except ValueError:
            return False

    @property
    def static_dir(self) -> Path:
        return Path(__file__).resolve().parent / "web" / "static"


def mask_secret(value: str, keep: int = 4) -> str:
    """Return a safe representation of a secret (last ``keep`` chars only)."""
    if not value:
        return "<unset>"
    if len(value) <= keep:
        return "*" * len(value)
    return "*" * (len(value) - keep) + value[-keep:]


def _fail(message: str) -> NoReturn:
    sys.stderr.write(f"FATAL: {message}\n")
    raise SystemExit(2)


def _read_toml(path: Path, explicit: bool) -> dict[str, Any]:
    if not path.exists():
        if explicit:
            _fail(f"config file not found: {path}")
        return {}
    try:
        with path.open("rb") as fh:
            return _toml.load(fh)
    except (OSError, ValueError) as exc:
        _fail(f"cannot read config {path}: {exc}")
    return {}


def _toml_value(data: dict[str, Any], section: str, key: str) -> Any:
    value = data.get(section, {})
    if not isinstance(value, dict):
        return None
    return value.get(key)


def _coerce(attr: str, value: Any) -> Any:
    if value is None:
        return None
    try:
        if attr in _INT_FIELDS:
            return int(value)
        if attr in _FLOAT_FIELDS:
            return float(value)
        if attr in _BOOL_FIELDS:
            if isinstance(value, str):
                lowered = value.strip().lower()
                if lowered in {"1", "true", "yes", "on"}:
                    return True
                if lowered in {"0", "false", "no", "off"}:
                    return False
                raise ValueError(f"invalid boolean {value!r}")
            return bool(value)
        if attr == "channels":
            if isinstance(value, str):
                return [c.strip() for c in value.split(",") if c.strip()]
            return [str(c) for c in value]
        return str(value)
    except (TypeError, ValueError) as exc:
        raise ValueError(f"invalid value for {attr}: {value!r}") from exc


def _apply_toml(cfg: Config, data: dict[str, Any]) -> None:
    mapping = {
        "bind": ("server", "bind"),
        "port": ("server", "port"),
        "tls_cert": ("server", "tls_cert"),
        "tls_key": ("server", "tls_key"),
        "auth_mode": ("server", "auth_mode"),
        "auth_token": ("server", "auth_token"),
        "rate_limit_per_min": ("server", "rate_limit_per_min"),
        "threshold_warn": ("alerts", "threshold_warn"),
        "threshold_crit": ("alerts", "threshold_crit"),
        "threshold_emergency": ("alerts", "threshold_emergency"),
        "cooldown_seconds": ("alerts", "cooldown_seconds"),
        "recovery_margin": ("alerts", "recovery_margin"),
        "channels": ("alerts", "channels"),
        "quiet_hours": ("alerts", "quiet_hours"),
        "tg_token": ("telegram", "token"),
        "tg_chat_id": ("telegram", "chat_id"),
        "ntfy_topic": ("ntfy", "topic"),
        "ntfy_server": ("ntfy", "server"),
        "discord_webhook": ("discord", "webhook"),
        "storage_enabled": ("storage", "enabled"),
        "sqlite_path": ("storage", "sqlite_path"),
        "retention_days": ("storage", "retention_days"),
        "log_dir": ("logging", "dir"),
        "log_level": ("logging", "level"),
    }
    for attr, (section, key) in mapping.items():
        raw = _toml_value(data, section, key)
        if raw is None:
            continue
        try:
            setattr(cfg, attr, _coerce(attr, raw))
        except ValueError as exc:
            _fail(str(exc))


def _apply_env(cfg: Config) -> None:
    for env_name, attr in _ENV_MAP.items():
        raw = os.environ.get(env_name)
        if raw is None or raw == "":
            continue
        try:
            setattr(cfg, attr, _coerce(attr, raw))
        except ValueError as exc:
            _fail(str(exc))


def _apply_cli(cfg: Config, args: Any) -> None:
    mapping = {
        "bind": "bind",
        "port": "port",
        "auth_mode": "auth_mode",
        "threshold_warn": "threshold_warn",
        "threshold_crit": "threshold_crit",
        "threshold_emergency": "threshold_emergency",
        "cooldown": "cooldown_seconds",
        "recovery_margin": "recovery_margin",
        "quiet_hours": "quiet_hours",
        "log_dir": "log_dir",
        "log_level": "log_level",
        "tls_cert": "tls_cert",
        "tls_key": "tls_key",
        "sqlite_path": "sqlite_path",
        "retention_days": "retention_days",
        "rate_limit": "rate_limit_per_min",
        "storage": "storage_enabled",
        "no_gui": "no_gui",
        "dev": "dev",
        "i_know_what_im_doing": "i_know_what_im_doing",
    }
    for src, attr in mapping.items():
        value = getattr(args, src, None)
        if value is not None:
            setattr(cfg, attr, value)

    # --no-auth is a shorthand that still requires explicit confirmation.
    if getattr(args, "no_auth", None):
        if not getattr(args, "i_know_what_im_doing", False):
            _fail("--no-auth requires --i-know-what-im-doing")
        cfg.auth_mode = "none"


def _validate(cfg: Config) -> None:
    if cfg.auth_mode not in {"bearer", "basic", "none"}:
        _fail("auth_mode must be one of: bearer, basic, none")
    if cfg.auth_mode != "none" and not cfg.auth_token:
        _fail("AUTH_TOKEN required (set MONITOR_AUTH_TOKEN, config auth_token, "
              "or explicitly opt out with --auth-mode none)")
    if not 1 <= int(cfg.port) <= 65535:
        _fail("port must be between 1 and 65535")
    try:
        ipaddress.ip_address(cfg.bind)
    except ValueError:
        _fail(f"bind must be a valid IP address, got {cfg.bind!r}")
    if bool(cfg.tls_cert) != bool(cfg.tls_key):
        _fail("tls_cert and tls_key must be provided together")
    if not (0 < cfg.threshold_warn < cfg.threshold_crit < cfg.threshold_emergency):
        _fail("thresholds must satisfy 0 < warn < crit < emergency")
    if cfg.cooldown_seconds < 0:
        _fail("cooldown must be >= 0")
    if cfg.recovery_margin < 0:
        _fail("recovery_margin must be >= 0")
    if not 1 <= int(cfg.rate_limit_per_min) <= 100000:
        _fail("rate_limit_per_min must be >= 1")
    if not 1 <= int(cfg.retention_days) <= 36500:
        _fail("retention_days must be >= 1")
    if cfg.log_level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
        _fail("log_level must be DEBUG, INFO, WARNING or ERROR")
    if cfg.quiet_hours and not _QUIET_RE.match(cfg.quiet_hours):
        _fail("quiet_hours must use HH:MM-HH:MM")
    if cfg.auth_mode == "none" and not cfg.loopback \
            and not cfg.i_know_what_im_doing:
        _fail("auth_mode=none on a non-loopback address requires "
              "--i-know-what-im-doing")


def default_config_path() -> Path:
    return Path(os.path.expanduser(
        os.environ.get("MONITOR_CONFIG") or DEFAULT_CONFIG_PATH
    ))


def load_config(argv: list[str] | None = None) -> Config:
    """Load config applying CLI > env > TOML > defaults, then validate."""
    args = parse_args(sys.argv[1:] if argv is None else argv)
    explicit = bool(args.config) or bool(os.environ.get("MONITOR_CONFIG"))
    path = Path(os.path.expanduser(args.config)) if args.config else default_config_path()
    data = _read_toml(path, explicit=explicit)

    cfg = Config(config_path=str(path))
    _apply_toml(cfg, data)
    _apply_env(cfg)
    _apply_cli(cfg, args)
    _validate(cfg)
    return cfg


def redacted(cfg: Config) -> dict[str, Any]:
    """Config as a dict safe for logging (secrets masked)."""
    out: dict[str, Any] = {}
    for f in fields(cfg):
        value = getattr(cfg, f.name)
        if f.name in {"auth_token", "tg_token", "discord_webhook"}:
            value = mask_secret(str(value))
        out[f.name] = value
    return out


__all__ = ["Config", "load_config", "mask_secret", "redacted", "VERSION"]
