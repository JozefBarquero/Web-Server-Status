"""Admin-editable runtime settings backed by SQLite overrides.

Effective value precedence is::

    SQLite override > CLI > environment > TOML > defaults

Only operational alert/delivery settings are exposed.  Anything that requires
a restart (bind, port, TLS, database paths) stays out of the web UI.

Secrets are write-only: they can be replaced or cleared/reset, but the API only
ever reports whether they are configured.
"""
from __future__ import annotations

import functools
import ipaddress
import json
import math
import re
import threading
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

from logger import get_logger

if TYPE_CHECKING:  # pragma: no cover
    from authdb import AuthDB
    from config import Config

log_system = get_logger("system")

_QUIET_RE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d-([01]\d|2[0-3]):[0-5]\d$")
_TG_TOKEN_RE = re.compile(r"^\d{5,20}:[A-Za-z0-9_-]{30,}$")
_TG_CHAT_RE = re.compile(r"^-?\d{3,20}$")
_NTFY_TOPIC_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")

VISIBLE_SETTINGS: dict[str, str] = {
    "threshold_warn": "float",
    "threshold_crit": "float",
    "threshold_emergency": "float",
    "cooldown_seconds": "int",
    "recovery_margin": "float",
    "alert_confirm_samples": "int",
    "quiet_hours": "str",
    "channels": "list",
}

SECRET_SETTINGS: dict[str, str] = {
    "tg_token": "str",
    "tg_chat_id": "str",
    "ntfy_topic": "str",
    "ntfy_server": "str",
    "discord_webhook": "str",
}

ALL_SETTINGS = {**VISIBLE_SETTINGS, **SECRET_SETTINGS}


class SettingsError(ValueError):
    """Raised when an admin-supplied setting is invalid."""


def _synchronized(method):
    """Serialize read-modify-write cycles on the settings object."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


def _decode(key: str, raw: str) -> Any:
    try:
        value = json.loads(raw)
    except (TypeError, ValueError) as exc:
        raise SettingsError(f"invalid stored value for {key}") from exc
    return _coerce(key, value)


def _coerce(key: str, value: Any) -> Any:
    kind = ALL_SETTINGS[key]
    if kind == "float":
        try:
            number = float(value)
        except (TypeError, ValueError) as exc:
            raise SettingsError(f"{key} must be a number") from exc
        if not math.isfinite(number):
            raise SettingsError(f"{key} must be finite")
        return number
    if kind == "int":
        try:
            if isinstance(value, bool):
                raise ValueError
            return int(value)
        except (TypeError, ValueError) as exc:
            raise SettingsError(f"{key} must be an integer") from exc
    if kind == "list":
        if isinstance(value, str):
            value = [item.strip() for item in value.split(",") if item.strip()]
        if not isinstance(value, (list, tuple)):
            raise SettingsError(f"{key} must be a list")
        return [str(item) for item in value]
    if value is None:
        raise SettingsError(f"{key} must be a string")
    return str(value)


def _validate_url(value: str, key: str, *, allow_http: bool = True) -> str:
    value = value.strip()
    if not value:
        raise SettingsError(f"{key} cannot be empty")
    if len(value) > 200:
        raise SettingsError(f"{key} is too long")
    parsed = urlparse(value)
    if parsed.scheme not in ({"http", "https"} if allow_http else {"https"}):
        raise SettingsError(f"{key} must use {'http or https' if allow_http else 'https'}")
    if not parsed.netloc or parsed.username or parsed.password:
        raise SettingsError(f"{key} must be a URL without embedded credentials")
    return value.rstrip("/")


def _validate_ntfy_server(value: str) -> str:
    server = _validate_url(value, "ntfy_server", allow_http=False)
    parsed = urlparse(server)
    if parsed.query or parsed.fragment:
        raise SettingsError("ntfy_server must not contain a query or fragment")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        raise SettingsError("ntfy_server must name a host")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")) \
            or ("." not in host and ":" not in host):
        raise SettingsError("ntfy_server must use a public hostname")
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        pass
    else:
        if not address.is_global:
            raise SettingsError("ntfy_server must resolve to a public address")
    return server


def _validate_secret(key: str, value: str) -> str:
    if len(value) > 512:
        raise SettingsError(f"{key} is too long")
    if key == "tg_token" and value and not _TG_TOKEN_RE.match(value):
        raise SettingsError("telegram token has an invalid format")
    if key == "tg_chat_id" and value and not _TG_CHAT_RE.match(value):
        raise SettingsError("telegram chat id must be numeric")
    if key == "ntfy_topic" and value and not _NTFY_TOPIC_RE.match(value):
        raise SettingsError("ntfy topic contains invalid characters")
    if key == "ntfy_server":
        return _validate_ntfy_server(value)
    if key == "discord_webhook" and value:
        parsed = urlparse(value)
        host = (parsed.hostname or "").lower()
        allowed = {"discord.com", "discordapp.com", "ptb.discord.com",
                   "canary.discord.com"}
        if parsed.scheme != "https" or host not in allowed \
                or not parsed.path.startswith("/api/webhooks/"):
            raise SettingsError("discord webhook must be an official Discord URL")
    return value


def _validate_all(values: dict[str, Any]) -> None:
    warn = float(values["threshold_warn"])
    crit = float(values["threshold_crit"])
    emergency = float(values["threshold_emergency"])
    if not (0 < warn < crit < emergency <= 200):
        raise SettingsError(
            "thresholds must satisfy 0 < warn < crit < emergency <= 200"
        )
    cooldown = int(values["cooldown_seconds"])
    if not 0 <= cooldown <= 86400:
        raise SettingsError("cooldown_seconds must be between 0 and 86400")
    confirm = int(values["alert_confirm_samples"])
    if not 1 <= confirm <= 10:
        raise SettingsError("alert_confirm_samples must be between 1 and 10")
    margin = float(values["recovery_margin"])
    if not 0 <= margin <= 50:
        raise SettingsError("recovery_margin must be between 0 and 50")
    quiet = str(values["quiet_hours"]).strip()
    if quiet and not _QUIET_RE.match(quiet):
        raise SettingsError("quiet_hours must use HH:MM-HH:MM or be empty")

    channels = values["channels"]
    if not isinstance(channels, list):
        raise SettingsError("channels must be a list")
    allowed = {"telegram", "ntfy", "discord"}
    cleaned: list[str] = []
    for item in channels:
        name = str(item).strip().lower()
        if name not in allowed:
            raise SettingsError(f"unknown channel {name!r}")
        if name not in cleaned:
            cleaned.append(name)
    values["channels"] = cleaned

    for key in SECRET_SETTINGS:
        values[key] = _validate_secret(key, str(values[key]))


class RuntimeSettings:
    """Owns DB overrides and applies them to the shared ``Config`` instance."""

    def __init__(self, cfg: "Config", authdb: "AuthDB") -> None:
        self.cfg = cfg
        self.authdb = authdb
        self._lock = threading.RLock()
        self._base: dict[str, Any] = {
            key: getattr(cfg, key) for key in ALL_SETTINGS
        }
        self._overrides: dict[str, str] = {}
        self._engine: Any = None

    # --------------------------------------------------------------- lifecycle
    @_synchronized
    def load(self) -> None:
        raw = self.authdb.get_setting_overrides()
        known = {key: value for key, value in raw.items() if key in ALL_SETTINGS}
        for key in raw:
            if key not in ALL_SETTINGS:
                log_system.warning("ignoring unknown settings override %r", key)
        self._overrides = known
        if not known:
            return
        try:
            values = self._effective(known)
            _validate_all(values)
            self._apply(values)
            log_system.info("applied %s runtime setting override(s)", len(known))
        except (SettingsError, TypeError, ValueError) as exc:
            log_system.error(
                "invalid runtime settings overrides discarded (fix them in the "
                "admin panel): %s", exc,
            )
            # Self-heal: a corrupt override must never poison every future
            # startup or update.  The remaining defaults stay active.
            try:
                self.authdb.replace_setting_overrides({}, known.keys())
            except Exception:  # pragma: no cover - defensive
                log_system.exception("could not discard invalid overrides")
            self._overrides = {}

    @_synchronized
    def attach(self, engine: Any = None, bot: Any = None) -> None:
        self._engine = engine
        if engine is not None:
            try:
                engine.reload_channels()
            except Exception:  # pragma: no cover - defensive
                log_system.exception("could not reload alert channels")

    def _effective(self, overrides: dict[str, str]) -> dict[str, Any]:
        values = {key: self._base[key] for key in ALL_SETTINGS}
        for key, raw in overrides.items():
            if key in ALL_SETTINGS:
                values[key] = _decode(key, raw)
        return values

    def _apply(self, values: dict[str, Any]) -> None:
        for key, value in values.items():
            if key == "channels":
                setattr(self.cfg, key, list(value))
            else:
                setattr(self.cfg, key, value)
        if self._engine is not None:
            self._engine.reload_channels()

    # -------------------------------------------------------------------- read
    @_synchronized
    def masked_view(self) -> dict[str, Any]:
        values = {
            key: getattr(self.cfg, key) for key in VISIBLE_SETTINGS
        }
        secrets = {
            key: {
                "configured": bool(str(getattr(self.cfg, key) or "")),
                "overridden": key in self._overrides,
            }
            for key in SECRET_SETTINGS
        }
        return {
            "values": values,
            "secrets": secrets,
            "overrides": sorted(self._overrides),
        }

    # ------------------------------------------------------------------ update
    @_synchronized
    def update(self, payload: dict[str, Any], actor_id: int | None = None
               ) -> dict[str, Any]:
        if not isinstance(payload, dict):
            raise SettingsError("payload must be an object")
        set_values = payload.get("set") or {}
        reset = payload.get("reset") or []
        if not isinstance(set_values, dict):
            raise SettingsError("set must be an object")
        if not isinstance(reset, list):
            raise SettingsError("reset must be a list")
        unknown = set(set_values) - set(ALL_SETTINGS)
        if unknown:
            raise SettingsError(f"unknown setting(s): {', '.join(sorted(unknown))}")
        unknown_reset = [key for key in reset if key not in ALL_SETTINGS]
        if unknown_reset:
            raise SettingsError(
                f"unknown setting(s): {', '.join(sorted(unknown_reset))}"
            )
        if any(value is None for value in set_values.values()):
            raise SettingsError("null is not a valid value; use reset instead")
        overlap = set(set_values) & set(reset)
        if overlap:
            raise SettingsError(
                f"cannot set and reset the same setting(s): "
                f"{', '.join(sorted(overlap))}"
            )

        candidate = dict(self._overrides)
        for key, value in set_values.items():
            coerced = _coerce(key, value)
            if key in SECRET_SETTINGS:
                coerced = _validate_secret(key, str(coerced))
                if key == "ntfy_server" and not str(coerced).strip():
                    raise SettingsError("ntfy_server cannot be empty")
            candidate[key] = json.dumps(coerced)
        for key in reset:
            candidate.pop(key, None)

        values = self._effective(candidate)
        _validate_all(values)

        # Persist the normalised values that were actually validated/applied.
        encoded = {key: json.dumps(values[key]) for key in set_values}
        # Persist first; apply only after validation and a successful commit.
        self.authdb.replace_setting_overrides(encoded, reset, actor_id)
        candidate.update(encoded)
        self._overrides = candidate
        self._apply(values)
        log_system.info(
            "AUDIT settings_updated actor=%s changed=%s reset=%s",
            actor_id, sorted(set_values), sorted(reset),
        )
        return self.masked_view()

    @_synchronized
    def reset_all(self, actor_id: int | None = None) -> dict[str, Any]:
        keys = list(self._overrides)
        self.authdb.replace_setting_overrides({}, keys, actor_id)
        self._overrides = {}
        values = self._effective({})
        self._apply(values)
        return self.masked_view()


__all__ = [
    "RuntimeSettings", "SettingsError", "VISIBLE_SETTINGS", "SECRET_SETTINGS",
    "ALL_SETTINGS",
]
