"""Threshold alert engine with cooldown, hysteresis, recovery and channels."""
from __future__ import annotations

import ipaddress
import json
import socket
import threading
import time
from dataclasses import asdict, dataclass, field
from datetime import datetime, time as dtime
from typing import TYPE_CHECKING, Any
from urllib.parse import urlparse

import requests

from collectors import (SensorReading, collect_all, get_temperature_readings)
from config import mask_secret
from logger import get_logger, log_temperature

if TYPE_CHECKING:  # pragma: no cover
    from config import Config
    from storage import Storage

log_alerts = get_logger("alerts")
log_system = get_logger("system")

LEVELS = ("OK", "WARN", "CRIT", "EMERGENCY")
_SEVERITY = {level: index for index, level in enumerate(LEVELS)}
_RECOVERY_REARM_SECONDS = 60.0

@dataclass
class SensorState:
    """Per-sensor alert state."""

    armed: bool = True
    last_fired_ts: float = 0.0
    last_level: str = "OK"
    pending_level: str | None = None
    pending_count: int = 0


@dataclass
class Alert:
    """An alert event emitted by the engine."""

    level: str
    sensor: str
    label: str
    temp: float
    message: str
    ts: float = field(default_factory=time.time)
    kind: str = "threshold"

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


def _redact(value: str, token: str) -> str:
    if token and token in value:
        return value.replace(token, mask_secret(token))
    return value


class Channel:
    """Delivery channel interface."""

    name = "channel"

    def send(self, alert: Alert) -> bool:  # pragma: no cover - interface
        raise NotImplementedError


class TelegramChannel(Channel):
    name = "telegram"

    def __init__(self, token: str, chat_id: str) -> None:
        self.token = token
        self.chat_id = chat_id

    def send(self, alert: Alert) -> bool:
        if not self.token or not self.chat_id:
            log_alerts.warning("telegram disabled: token/chat_id missing")
            return False
        url = f"https://api.telegram.org/bot{self.token}/sendMessage"
        try:
            response = requests.post(
                url,
                data={"chat_id": self.chat_id, "text": alert.message},
                timeout=5,
            )
            if 200 <= response.status_code < 300:
                return True
            log_alerts.error("telegram delivery failed with HTTP %s",
                             response.status_code)
        except requests.RequestException as exc:
            # Never log the raw exception: it contains the bot token in the URL.
            log_alerts.error("telegram delivery failed: %s",
                             _redact(str(exc), self.token))
        except Exception:  # pragma: no cover - defensive
            log_alerts.exception("telegram delivery failed")
        return False


def _resolve_host_ips(host: str, port: int
                      ) -> list[ipaddress.IPv4Address | ipaddress.IPv6Address]:
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    addresses = []
    for info in infos:
        try:
            addresses.append(ipaddress.ip_address(info[4][0]))
        except ValueError:
            continue
    return addresses


def _validated_ntfy_server(server: str) -> str:
    parsed = urlparse(server)
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if parsed.scheme != "https" or not parsed.netloc \
            or parsed.username or parsed.password \
            or parsed.query or parsed.fragment or not host:
        raise ValueError("invalid ntfy server URL")
    if host == "localhost" or host.endswith((".localhost", ".local", ".internal")) \
            or ("." not in host and ":" not in host):
        raise ValueError("ntfy server must be a public hostname")
    try:
        port = parsed.port or 443
    except ValueError as exc:
        raise ValueError("invalid ntfy server port") from exc
    try:
        addresses = _resolve_host_ips(host, port)
    except OSError as exc:
        raise ValueError("ntfy server host cannot be resolved") from exc
    if not addresses or any(not address.is_global for address in addresses):
        raise ValueError("ntfy server must resolve to a public address")
    return server.rstrip("/")


class NtfyChannel(Channel):
    name = "ntfy"

    def __init__(self, topic: str, server: str = "https://ntfy.sh") -> None:
        self.topic = topic
        self.server = server.rstrip("/")

    def send(self, alert: Alert) -> bool:
        if not self.topic:
            log_alerts.warning("ntfy disabled: topic missing")
            return False
        try:
            server = _validated_ntfy_server(self.server)
        except ValueError as exc:
            log_alerts.error("ntfy delivery blocked: %s", exc)
            return False
        url = f"{server}/{self.topic}"
        headers = {
            "Title": f"Server monitor {alert.level}",
            "Priority": "urgent" if alert.level in {"CRIT", "EMERGENCY"} else "default",
            "Tags": "white_check_mark" if alert.kind in {"RECOVERY", "test"}
                    else "warning",
        }
        try:
            response = requests.post(
                url, data=alert.message.encode("utf-8"),
                headers=headers, timeout=5,
                allow_redirects=False, verify=True,
            )
            if 200 <= response.status_code < 300:
                return True
            log_alerts.error("ntfy delivery failed with HTTP %s",
                             response.status_code)
        except requests.RequestException as exc:
            log_alerts.error("ntfy delivery failed: %s",
                             _redact(_redact(str(exc), self.topic),
                                     self.server))
        except Exception:  # pragma: no cover
            log_alerts.exception("ntfy delivery failed")
        return False


class DiscordChannel(Channel):
    name = "discord"

    def __init__(self, webhook: str) -> None:
        self.webhook = webhook

    def send(self, alert: Alert) -> bool:
        if not self.webhook:
            log_alerts.warning("discord disabled: webhook missing")
            return False
        try:
            response = requests.post(
                self.webhook, json={"content": alert.message}, timeout=5,
            )
            if 200 <= response.status_code < 300:
                return True
            log_alerts.error("discord delivery failed with HTTP %s",
                             response.status_code)
        except requests.RequestException as exc:
            log_alerts.error("discord delivery failed: %s",
                             _redact(str(exc), self.webhook))
        except Exception:  # pragma: no cover
            log_alerts.exception("discord delivery failed")
        return False


class AlertEngine:
    """Evaluate temperature readings and dispatch de-duplicated alerts."""

    def __init__(self, cfg: "Config", storage: "Storage | None" = None,
                 channels: list[Channel] | None = None) -> None:
        self.cfg = cfg
        self.storage = storage
        self.states: dict[tuple[str, str], SensorState] = {}
        self.queued_alerts: list[Alert] = []
        self._lock = threading.RLock()
        self._stop = threading.Event()
        if channels is not None:
            self.channels = channels
        else:
            self.channels = self._build_channels()

    def reload_channels(self) -> None:
        """Rebuild delivery channels after a runtime settings change."""
        with self._lock:
            self.channels = self._build_channels()

    def _build_channels(self) -> list[Channel]:
        wanted = [c.lower() for c in (self.cfg.channels or [])]
        channels: list[Channel] = []
        if "telegram" in wanted:
            if self.cfg.tg_token and self.cfg.tg_chat_id:
                channels.append(TelegramChannel(self.cfg.tg_token,
                                                self.cfg.tg_chat_id))
            else:
                log_system.warning("WARN telegram disabled (token/chat_id missing)")
        if "ntfy" in wanted and self.cfg.ntfy_topic:
            channels.append(NtfyChannel(self.cfg.ntfy_topic,
                                        self.cfg.ntfy_server))
        elif "ntfy" in wanted:
            log_system.warning("WARN ntfy disabled (topic missing)")
        if "discord" in wanted and self.cfg.discord_webhook:
            channels.append(DiscordChannel(self.cfg.discord_webhook))
        elif "discord" in wanted:
            log_system.warning("WARN discord disabled (webhook missing)")
        return channels

    # ------------------------------------------------------------------ levels
    def level_for(self, celsius: float) -> str:
        if celsius >= self.cfg.threshold_emergency:
            return "EMERGENCY"
        if celsius >= self.cfg.threshold_crit:
            return "CRIT"
        if celsius >= self.cfg.threshold_warn:
            return "WARN"
        return "OK"

    # ---------------------------------------------------------------- evaluate
    def evaluate(self, readings: list[SensorReading],
                 now: float | None = None) -> list[Alert]:
        """Return newly fired alerts after debounce, cooldown and hysteresis."""
        timestamp = time.time() if now is None else now
        required = max(1, int(getattr(self.cfg, "alert_confirm_samples", 2)))
        fired: list[Alert] = []
        with self._lock:
            for reading in readings:
                key = (reading.sensor, reading.label)
                state = self.states.setdefault(key, SensorState())
                level = self.level_for(reading.celsius)
                previous = state.last_level

                if level == previous:
                    state.pending_level = None
                    state.pending_count = 0
                    continue

                # A single noisy sample must never page anyone.  Two or more
                # consecutive samples at the new level are required first.
                if state.pending_level != level:
                    state.pending_level = level
                    state.pending_count = 1
                else:
                    state.pending_count += 1
                if state.pending_count < required:
                    continue

                if level == "OK":
                    recovery_limit = (self.cfg.threshold_warn
                                      - self.cfg.recovery_margin)
                    if previous not in {"WARN", "CRIT", "EMERGENCY"}:
                        state.last_level = "OK"
                        state.pending_level = None
                        state.pending_count = 0
                        continue
                    if reading.celsius > recovery_limit:
                        # Hysteresis band: hold the previous level and require
                        # a fresh confirmation once it really cools down.
                        state.pending_level = None
                        state.pending_count = 0
                        continue
                    message = (
                        f"✅ RECOVERY: {reading.sensor}/{reading.label} "
                        f"back to {reading.celsius:.1f}°C "
                        f"(from {previous})"
                    )
                    fired.append(Alert(
                        level="RECOVERY", sensor=reading.sensor,
                        label=reading.label, temp=reading.celsius,
                        message=message, ts=timestamp, kind="recovery",
                    ))
                    state.last_level = "OK"
                    # Keep the cooldown armed so the same sensor cannot fire
                    # again on the very next noisy sample.  A genuine new
                    # problem can still re-arm after a short grace period.
                    state.last_fired_ts = timestamp - max(
                        0.0, self.cfg.cooldown_seconds - _RECOVERY_REARM_SECONDS
                    )
                    state.pending_level = None
                    state.pending_count = 0
                    continue

                worsening = _SEVERITY[level] > _SEVERITY[previous]
                if not worsening:
                    state.last_level = level
                    state.pending_level = None
                    state.pending_count = 0
                    continue

                if timestamp - state.last_fired_ts < self.cfg.cooldown_seconds:
                    # Keep the confirmed transition pending; once the cooldown
                    # expires it fires without needing another full debounce.
                    continue

                icon = {"WARN": "⚠️", "CRIT": "🚨",
                        "EMERGENCY": "🔥"}[level]
                message = (
                    f"{icon} {level}: {reading.sensor}/{reading.label} "
                    f"at {reading.celsius:.1f}°C"
                )
                fired.append(Alert(
                    level=level, sensor=reading.sensor, label=reading.label,
                    temp=reading.celsius, message=message, ts=timestamp,
                ))
                state.last_level = level
                state.last_fired_ts = timestamp
                state.pending_level = None
                state.pending_count = 0
        return fired

    def send_recovery(self, reason: str) -> None:
        alert = Alert(
            level="RECOVERY", sensor="monitor", label="lifecycle", temp=0.0,
            message=f"✅ RECOVERY: {reason}", ts=time.time(),
            kind="recovery",
        )
        self.dispatch([alert])

    # ------------------------------------------------------------------ quiet
    def _quiet_window(self) -> tuple[dtime, dtime] | None:
        value = (self.cfg.quiet_hours or "").strip()
        if not value:
            return None
        try:
            start_s, end_s = value.split("-", 1)
            start = dtime.fromisoformat(start_s)
            end = dtime.fromisoformat(end_s)
        except ValueError:
            return None
        return start, end

    def in_quiet_hours(self, now: datetime | None = None) -> bool:
        window = self._quiet_window()
        if window is None:
            return False
        current = (now or datetime.now()).time()
        start, end = window
        if start <= end:
            return start <= current < end
        return current >= start or current < end

    def flush_quiet_queue(self, now: datetime | None = None) -> list[Alert]:
        if self.in_quiet_hours(now):
            return []
        with self._lock:
            pending = self.queued_alerts
            self.queued_alerts = []
        groups: dict[str, list[Alert]] = {}
        for alert in pending:
            groups.setdefault(alert.level, []).append(alert)
        for group in groups.values():
            self._deliver_group(group, prefix="[delayed] ")
        return pending

    # ----------------------------------------------------------------- dispatch
    def dispatch(self, alerts: list[Alert],
                 now: datetime | None = None) -> None:
        if not alerts:
            return
        quiet = self.in_quiet_hours(now)
        groups: dict[str, list[Alert]] = {}
        queued = 0
        for alert in alerts:
            if self.storage is not None:
                try:
                    self.storage.insert_alert(alert)
                except Exception:  # pragma: no cover - storage is best effort
                    log_system.warning("could not persist alert", exc_info=True)
            if alert.kind == "threshold" and alert.level == "WARN" and quiet:
                with self._lock:
                    self.queued_alerts.append(alert)
                queued += 1
                continue
            groups.setdefault(alert.level, []).append(alert)
        if queued:
            log_alerts.info("queued %d WARN alert(s) during quiet hours", queued)
        for group in groups.values():
            self._deliver_group(group)

    @staticmethod
    def _digest_text(alerts: list[Alert], prefix: str = "") -> str:
        level = alerts[0].level
        icon = {
            "WARN": "⚠️", "CRIT": "🚨", "EMERGENCY": "🔥",
            "RECOVERY": "✅",
        }.get(level, "ℹ️")
        if level == "RECOVERY":
            header = f"{icon} RECOVERY: {len(alerts)} sensors back to normal"
        elif level == "WARN":
            header = f"{icon} WARN: {len(alerts)} sensors at or above threshold"
        else:
            header = f"{icon} {level}: {len(alerts)} sensors"
        lines = [prefix + header]
        limit = 20
        for alert in alerts[:limit]:
            lines.append(
                f"• {alert.sensor}/{alert.label}: {alert.temp:.1f}°C"
            )
        if len(alerts) > limit:
            lines.append(f"… (+{len(alerts) - limit} more)")
        text = "\n".join(lines)
        return text if len(text) <= 1800 else text[:1790] + "…"

    def _deliver_group(self, alerts: list[Alert], *, prefix: str = "") -> None:
        if not alerts:
            return
        if len(alerts) == 1:
            alert = alerts[0]
            if prefix:
                alert.message = prefix + alert.message
            self._deliver(alert)
            return
        digest = Alert(
            level=alerts[0].level,
            sensor="multiple",
            label=f"{len(alerts)} sensors",
            temp=max(alert.temp for alert in alerts),
            message=self._digest_text(alerts, prefix),
            ts=max(alert.ts for alert in alerts),
            kind="digest",
        )
        self._deliver(digest)

    def _select_channels(self, alert: Alert) -> list[Channel]:
        if alert.level == "WARN":
            telegram = [c for c in self.channels if c.name == "telegram"]
            if telegram:
                return telegram
        return list(self.channels)

    def _deliver(self, alert: Alert) -> None:
        log_alerts.info("%s | %s/%s | %.1fC | %s", alert.level, alert.sensor,
                        alert.label, alert.temp, alert.message)
        for channel in self._select_channels(alert):
            try:
                channel.send(alert)
            except Exception:  # pragma: no cover - channel isolation
                log_alerts.exception("channel %s failed", channel.name)

    # ---------------------------------------------------------------- lifecycle
    def send_lifecycle(self, event: str, ip: str = "127.0.0.1",
                       port: int = 54001) -> None:
        message = f"LIFECYCLE {event} http://{ip}:{port}"
        alert = Alert(
            level="LIFECYCLE", sensor="monitor", label=event, temp=0.0,
            message=message, ts=time.time(), kind="lifecycle",
        )
        self._deliver(alert)

    # ------------------------------------------------------------------- loop
    def monitor_loop(self, interval: int = 30,
                     stop_event: threading.Event | None = None) -> None:
        stop = stop_event or self._stop
        log_system.info("Temperature monitor started (interval=%ss)", interval)
        while not stop.is_set():
            try:
                readings = get_temperature_readings()
                for reading in readings:
                    log_temperature(reading.sensor, reading.label,
                                    reading.celsius)
                if self.storage is not None and readings:
                    self.storage.insert_temperatures(readings)
                self.dispatch(self.evaluate(readings))
                self.flush_quiet_queue()
            except Exception:
                log_system.exception("monitor loop error")
            if stop.wait(interval):
                break

    def stop(self) -> None:
        self._stop.set()


class TelegramBot:
    """Optional bidirectional Telegram bot (whitelist by chat id).

    Commands: ``/status``, ``/temp``, ``/health``.  The polling thread is only
    started when both a token and a chat id are configured.
    """

    API = "https://api.telegram.org/bot{token}/{method}"

    def __init__(self, cfg: "Config", interval: float = 10.0) -> None:
        # Keep a reference to the live Config: runtime settings changes must
        # apply without restarting the bot thread.
        self.cfg = cfg
        self.interval = interval
        self.offset = 0
        self._stop = threading.Event()

    @property
    def token(self) -> str:
        return self.cfg.tg_token

    @property
    def chat_id(self) -> str:
        return str(self.cfg.tg_chat_id)

    @property
    def enabled(self) -> bool:
        return bool(self.token and self.chat_id)

    def _url(self, method: str) -> str:
        return self.API.format(token=self.token, method=method)

    def send(self, text: str) -> bool:
        if not self.enabled:
            return False
        try:
            response = requests.post(
                self._url("sendMessage"),
                data={"chat_id": self.chat_id, "text": text[:4000]},
                timeout=5,
            )
            return 200 <= response.status_code < 300
        except requests.RequestException as exc:
            log_alerts.error("telegram bot send failed: %s",
                             _redact(str(exc), self.token))
            return False

    def _status_text(self) -> str:
        data = collect_all(include_smart=False)
        summary = {
            "hostname": data.get("hostname"),
            "cpu_percent": data.get("cpu_usage"),
            "ram_percent": data.get("ram_usage"),
            "load": data.get("load"),
            "uptime_seconds": data.get("uptime_seconds"),
            "max_temperature": data.get("temperature_max"),
            "disks": [
                {"mount": d.get("mount"), "percent": d.get("percentage")}
                for d in data.get("disks", [])
            ],
        }
        return json.dumps(summary, ensure_ascii=False, default=str)

    def _temp_text(self) -> str:
        readings = get_temperature_readings()
        if not readings:
            return "No temperature sensors detected."
        return "\n".join(
            f"{r.sensor}/{r.label}: {r.celsius:.1f}°C" for r in readings
        )

    def handle_update(self, update: dict[str, Any]) -> str | None:
        message = update.get("message") or {}
        chat = message.get("chat") or {}
        if str(chat.get("id", "")) != self.chat_id:
            log_alerts.warning("telegram bot ignored message from foreign chat")
            return None
        text = (message.get("text") or "").strip()
        command = text.split()[0].lower() if text else ""
        if command == "/status":
            return self._status_text()
        if command == "/temp":
            return self._temp_text()
        if command == "/health":
            return "ok"
        if command in {"/start", "/help"}:
            return "Comandos: /status /temp /health"
        return None

    def poll_once(self) -> int:
        """Fetch pending updates; returns the number of replies sent."""
        if not self.enabled:
            return 0
        try:
            response = requests.get(
                self._url("getUpdates"),
                params={"offset": self.offset, "timeout": 0},
                timeout=10,
            )
        except requests.RequestException as exc:
            log_alerts.error("telegram bot poll failed: %s",
                             _redact(str(exc), self.token))
            return 0
        if not 200 <= response.status_code < 300:
            log_alerts.error("telegram bot poll HTTP %s", response.status_code)
            return 0
        try:
            updates = response.json().get("result", [])
        except ValueError:
            return 0
        sent = 0
        for update in updates:
            try:
                self.offset = max(self.offset, int(update["update_id"]) + 1)
            except (KeyError, TypeError, ValueError):
                continue
            reply = self.handle_update(update)
            if reply and self.send(reply):
                sent += 1
        return sent

    def run(self, stop_event: threading.Event | None = None) -> None:
        stop = stop_event or self._stop
        while not stop.is_set():
            if self.enabled:
                try:
                    self.poll_once()
                except Exception:  # pragma: no cover - defensive isolation
                    log_alerts.exception("telegram bot loop error")
            if stop.wait(self.interval):
                break

    def start(self, stop_event: threading.Event | None = None
              ) -> threading.Thread:
        # Always start the thread: an admin may configure credentials later
        # from the web UI without restarting the process.
        thread = threading.Thread(target=self.run, args=(stop_event,),
                                  name="telegram-bot", daemon=True)
        thread.start()
        return thread

    def stop(self) -> None:
        self._stop.set()


def send_telegram(message: str, token: str = "", chat_id: str = "") -> bool:
    """v1-compatible helper that sends a plain Telegram message."""
    return TelegramChannel(token, chat_id).send(Alert(
        level="INFO", sensor="monitor", label="message", temp=0.0,
        message=message,
    ))


TEST_MESSAGE = (
    "✅ Todo correcto — prueba rápida de notificaciones de Server Monitor"
)


def quick_test_notifications(cfg: "Config") -> list[dict[str, Any]]:
    """Send a test message through every selected, configured channel.

    Returns one result per selected channel without ever exposing credentials.
    """
    alert = Alert(
        level="TEST", sensor="monitor", label="test", temp=0.0,
        message=TEST_MESSAGE, kind="test",
    )
    selected = list(dict.fromkeys(
        str(name).lower() for name in (cfg.channels or [])
    ))
    results: list[dict[str, Any]] = []
    for name in selected:
        channel: Channel | None = None
        if name == "telegram" and cfg.tg_token and cfg.tg_chat_id:
            channel = TelegramChannel(cfg.tg_token, cfg.tg_chat_id)
        elif name == "ntfy" and cfg.ntfy_topic:
            channel = NtfyChannel(cfg.ntfy_topic, cfg.ntfy_server)
        elif name == "discord" and cfg.discord_webhook:
            channel = DiscordChannel(cfg.discord_webhook)

        if channel is None:
            results.append({
                "name": name, "configured": False, "sent": False,
                "reason": "not_configured",
            })
            continue
        try:
            sent = bool(channel.send(alert))
        except Exception:  # pragma: no cover - channel isolation
            log_alerts.exception("quick test channel %s failed", name)
            sent = False
        results.append({
            "name": name, "configured": True, "sent": sent,
            "reason": "ok" if sent else "delivery_failed",
        })
    return results


__all__ = [
    "Alert", "SensorState", "Channel", "TelegramChannel", "NtfyChannel",
    "DiscordChannel", "AlertEngine", "TelegramBot", "send_telegram",
    "TEST_MESSAGE", "quick_test_notifications",
]
