from __future__ import annotations

from datetime import datetime
from ipaddress import ip_address

import pytest
import requests
import responses

import alerts
from alerts import (
    Alert,
    AlertEngine,
    Channel,
    DiscordChannel,
    NtfyChannel,
    TelegramBot,
    TelegramChannel,
    quick_test_notifications,
    send_telegram,
)
from collectors import SensorReading


@pytest.fixture(autouse=True)
def _public_ntfy_dns(monkeypatch):
    monkeypatch.setattr(
        alerts, "_resolve_host_ips",
        lambda host, port: [ip_address("93.184.216.34")],
    )


class Recorder(Channel):
    name = "recorder"

    def __init__(self) -> None:
        self.sent: list[Alert] = []

    def send(self, alert: Alert) -> bool:
        self.sent.append(alert)
        return True


def test_ntfy_failure_redacts_topic_in_logs(monkeypatch):
    topic = "my-secret-topic-123"
    messages: list[str] = []

    def fail(*args, **kwargs):
        raise requests.ConnectionError(f"failed https://ntfy.sh/{topic}")

    monkeypatch.setattr(alerts.requests, "post", fail)
    monkeypatch.setattr(alerts.log_alerts, "error",
                        lambda msg, *args: messages.append(msg % args if args else msg))
    channel = NtfyChannel(topic)
    alert = Alert("WARN", "cpu", "Core", 80.0, "hot")
    assert channel.send(alert) is False
    assert messages
    assert all(topic not in message for message in messages)


def test_ntfy_blocks_non_public_resolution(monkeypatch):
    monkeypatch.setattr(
        alerts, "_resolve_host_ips",
        lambda host, port: [ip_address("127.0.0.1")],
    )

    def fail_http(*args, **kwargs):
        raise AssertionError("HTTP called")

    monkeypatch.setattr(alerts.requests, "post", fail_http)
    assert NtfyChannel("topic", "https://internal.example").send(
        Alert("WARN", "cpu", "Core", 80.0, "hot")
    ) is False


def test_ntfy_blocks_plain_http_and_literal_private_hosts():
    alert = Alert("WARN", "cpu", "Core", 80.0, "hot")
    for server in (
        "http://ntfy.sh",
        "https://127.0.0.1",
        "https://[::1]",
        "https://localhost",
    ):
        assert NtfyChannel("topic", server).send(alert) is False


def test_ntfy_disables_redirects(monkeypatch):
    captured = {}

    class Response:
        status_code = 200

    def fake_post(url, **kwargs):
        captured.update(kwargs)
        return Response()

    monkeypatch.setattr(alerts.requests, "post", fake_post)
    assert NtfyChannel("topic", "https://ntfy.sh").send(
        Alert("WARN", "cpu", "Core", 80.0, "hot")
    ) is True
    assert captured["allow_redirects"] is False
    assert captured["verify"] is True


def _reading(value: float, label: str = "Core 0") -> SensorReading:
    return SensorReading("coretemp", label, value)


def test_levels(tmp_config):
    engine = AlertEngine(tmp_config, channels=[])
    assert engine.level_for(10) == "OK"
    assert engine.level_for(75) == "WARN"
    assert engine.level_for(85) == "CRIT"
    assert engine.level_for(90) == "EMERGENCY"


def test_cooldown_blocks_duplicates(tmp_config):
    tmp_config.alert_confirm_samples = 1
    engine = AlertEngine(tmp_config, channels=[])
    first = engine.evaluate([_reading(80)], now=1000)
    second = engine.evaluate([_reading(80)], now=1001)
    third = engine.evaluate([_reading(82)], now=1002)
    assert len(first) == 1
    assert second == []
    assert third == []


def test_recovery_emitted(tmp_config):
    tmp_config.alert_confirm_samples = 1
    engine = AlertEngine(tmp_config, channels=[])
    hot = engine.evaluate([_reading(86)], now=1000)
    cool = engine.evaluate([_reading(60)], now=1001)
    assert [alert.level for alert in hot + cool] == ["CRIT", "RECOVERY"]
    assert cool[0].kind == "recovery"


def test_hysteresis_no_flapping(tmp_config):
    tmp_config.alert_confirm_samples = 1
    engine = AlertEngine(tmp_config, channels=[])
    events = []
    events += engine.evaluate([_reading(76)], now=1000)
    events += engine.evaluate([_reading(74)], now=1010)
    events += engine.evaluate([_reading(76)], now=1020)
    assert len(events) == 1
    assert events[0].level == "WARN"


def test_recovery_requires_hysteresis_margin(tmp_config):
    tmp_config.alert_confirm_samples = 1
    engine = AlertEngine(tmp_config, channels=[])
    engine.evaluate([_reading(86)], now=1000)
    # 72 is below WARN but above warn - margin (70): stay armed, no event.
    assert engine.evaluate([_reading(72)], now=1001) == []


def test_cooldown_delays_escalation(tmp_config):
    tmp_config.alert_confirm_samples = 1
    engine = AlertEngine(tmp_config, channels=[])
    assert len(engine.evaluate([_reading(76)], now=1000)) == 1
    assert engine.evaluate([_reading(88)], now=1100) == []
    assert len(engine.evaluate([_reading(88)], now=1400)) == 1


def test_confirmation_samples_suppress_single_spike(tmp_config):
    engine = AlertEngine(tmp_config, channels=[])
    assert engine.evaluate([_reading(80)], now=1000) == []
    assert len(engine.evaluate([_reading(80)], now=1030)) == 1
    assert engine.evaluate([_reading(80)], now=1060) == []


def test_recovery_does_not_reset_cooldown(tmp_config):
    tmp_config.alert_confirm_samples = 1
    engine = AlertEngine(tmp_config, channels=[])
    assert len(engine.evaluate([_reading(80)], now=1000)) == 1
    assert len(engine.evaluate([_reading(60)], now=1010)) == 1
    # Back in WARN immediately after a recovery: the cooldown still applies.
    assert engine.evaluate([_reading(80)], now=1020) == []
    # A genuine new problem can re-arm after the short recovery grace period.
    assert len(engine.evaluate([_reading(80)], now=1075)) == 1


def test_digest_groups_multiple_sensors(tmp_config):
    recorder = Recorder()
    engine = AlertEngine(tmp_config, channels=[recorder])
    alerts = [
        Alert("WARN", "coretemp", "Core 0", 76.0, "warm", ts=1000),
        Alert("WARN", "coretemp", "Core 1", 77.0, "warm", ts=1000),
        Alert("WARN", "nvme", "Composite", 80.0, "warm", ts=1000),
    ]
    engine.dispatch(alerts)
    assert len(recorder.sent) == 1
    message = recorder.sent[0].message
    assert "3 sensors" in message
    assert "Core 0" in message and "Composite" in message


@responses.activate
def test_multi_channel(tmp_config):
    tmp_config.alert_confirm_samples = 1
    responses.add(
        responses.POST, "https://api.telegram.org/botTOKEN/sendMessage",
        json={"ok": True}, status=200,
    )
    responses.add(responses.POST, "https://ntfy.sh/topic", status=200)
    engine = AlertEngine(tmp_config, channels=[
        TelegramChannel("TOKEN", "123"),
        NtfyChannel("topic"),
    ])
    alerts = engine.evaluate([_reading(91)], now=1000)
    engine.dispatch(alerts)
    assert len(responses.calls) == 2
    assert alerts[0].level == "EMERGENCY"


def test_warn_only_goes_to_telegram(tmp_config):
    tmp_config.alert_confirm_samples = 1
    class Other(Recorder):
        name = "ntfy"

    telegram = Recorder()
    telegram.name = "telegram"
    other = Other()
    engine = AlertEngine(tmp_config, channels=[telegram, other])
    engine.dispatch(engine.evaluate([_reading(80)], now=1000))
    assert len(telegram.sent) == 1
    assert other.sent == []


def test_quiet_hours_queues(tmp_config):
    tmp_config.quiet_hours = "02:00-08:00"
    recorder = Recorder()
    engine = AlertEngine(tmp_config, channels=[recorder])
    alert = Alert("WARN", "coretemp", "Core 0", 80.0, "warm", ts=1.0)
    engine.dispatch([alert], now=datetime(2026, 1, 1, 3, 0))
    assert recorder.sent == []
    assert len(engine.queued_alerts) == 1
    engine.flush_quiet_queue(now=datetime(2026, 1, 1, 9, 0))
    assert len(recorder.sent) == 1
    assert recorder.sent[0].message.startswith("[delayed]")


def test_critical_ignores_quiet_hours(tmp_config):
    tmp_config.quiet_hours = "02:00-08:00"
    recorder = Recorder()
    engine = AlertEngine(tmp_config, channels=[recorder])
    alert = Alert("CRIT", "coretemp", "Core 0", 88.0, "hot", ts=1.0)
    engine.dispatch([alert], now=datetime(2026, 1, 1, 3, 0))
    assert len(recorder.sent) == 1


def test_quiet_hours_overnight(tmp_config):
    tmp_config.quiet_hours = "23:00-07:00"
    engine = AlertEngine(tmp_config, channels=[])
    assert engine.in_quiet_hours(datetime(2026, 1, 1, 23, 30))
    assert engine.in_quiet_hours(datetime(2026, 1, 1, 3, 0))
    assert not engine.in_quiet_hours(datetime(2026, 1, 1, 12, 0))


def test_lifecycle_is_logged(tmp_config):
    engine = AlertEngine(tmp_config, channels=[])
    engine.send_lifecycle("started", "127.0.0.1", 54001)
    logfile = tmp_config.log_dir + "/alerts.log"
    content = open(logfile, encoding="utf-8").read()
    assert "LIFECYCLE started http://127.0.0.1:54001" in content


def test_telegram_missing_config_is_disabled(tmp_config):
    tmp_config.channels = ["telegram"]
    engine = AlertEngine(tmp_config)
    assert engine.channels == []


def test_send_telegram_helper_without_config():
    assert send_telegram("hello") is False


@responses.activate
def test_channel_http_failure_returns_false(tmp_config):
    responses.add(
        responses.POST, "https://api.telegram.org/botTOKEN/sendMessage",
        status=500,
    )
    channel = TelegramChannel("TOKEN", "123")
    alert = Alert("WARN", "cpu", "Core", 80.0, "warm")
    assert channel.send(alert) is False


def test_monitor_loop_stops(tmp_config, monkeypatch):
    engine = AlertEngine(tmp_config, channels=[])
    monkeypatch.setattr(
        "alerts.get_temperature_readings",
        lambda: [SensorReading("cpu", "Core", 50.0)],
    )
    engine.stop()
    engine.monitor_loop(interval=1)
    # Reaching this point means the stop event was honoured.
    assert engine._stop.is_set()


def test_telegram_bot_disabled_without_config(tmp_config):
    bot = TelegramBot(tmp_config)
    assert bot.enabled is False
    thread = bot.start()
    assert thread is not None
    bot.stop()
    thread.join(timeout=1)
    assert bot.poll_once() == 0
    assert bot.send("hello") is False


def test_telegram_bot_whitelist_and_commands(tmp_config, monkeypatch):
    tmp_config.tg_token = "TOKEN"
    tmp_config.tg_chat_id = "123"
    bot = TelegramBot(tmp_config)
    assert bot.enabled

    monkeypatch.setattr("alerts.collect_all", lambda include_smart=False: {
        "hostname": "host", "cpu_usage": 5.0, "ram_usage": 20.0,
        "load": [1, 1, 1], "uptime_seconds": 10, "temperature_max": 50.0,
        "disks": [{"mount": "/", "percentage": 40.0}],
    })
    monkeypatch.setattr("alerts.get_temperature_readings",
                        lambda: [SensorReading("cpu", "Core", 50.0)])

    assert bot.handle_update({"message": {"chat": {"id": 999},
                                          "text": "/status"}}) is None
    status = bot.handle_update({"message": {"chat": {"id": 123},
                                            "text": "/status"}})
    assert '"hostname": "host"' in status
    temp = bot.handle_update({"message": {"chat": {"id": 123},
                                          "text": "/temp"}})
    assert "cpu/Core: 50.0" in temp
    assert bot.handle_update({"message": {"chat": {"id": 123},
                                          "text": "/health"}}) == "ok"
    assert "/status" in bot.handle_update({"message": {
        "chat": {"id": 123}, "text": "/help"}})
    assert bot.handle_update({"message": {"chat": {"id": 123},
                                          "text": "/nope"}}) is None


@responses.activate
def test_telegram_bot_poll_once(tmp_config, monkeypatch):
    tmp_config.tg_token = "TOKEN"
    tmp_config.tg_chat_id = "123"
    bot = TelegramBot(tmp_config)
    monkeypatch.setattr(bot, "handle_update", lambda update: "ok")
    responses.add(
        responses.GET, "https://api.telegram.org/botTOKEN/getUpdates",
        json={"ok": True, "result": [
            {"update_id": 7, "message": {"chat": {"id": 123},
                                         "text": "/health"}},
        ]}, status=200,
    )
    responses.add(
        responses.POST, "https://api.telegram.org/botTOKEN/sendMessage",
        json={"ok": True}, status=200,
    )
    assert bot.poll_once() == 1
    assert bot.offset == 8
    assert len(responses.calls) == 2


@responses.activate
def test_telegram_bot_ignores_foreign_chat(tmp_config):
    tmp_config.tg_token = "TOKEN"
    tmp_config.tg_chat_id = "123"
    bot = TelegramBot(tmp_config)
    responses.add(
        responses.GET, "https://api.telegram.org/botTOKEN/getUpdates",
        json={"ok": True, "result": [
            {"update_id": 1, "message": {"chat": {"id": 999},
                                         "text": "/status"}},
        ]}, status=200,
    )
    assert bot.poll_once() == 0
    assert len(responses.calls) == 1


# ------------------------------------------------------------- quick test

@responses.activate
def test_quick_test_sends_only_selected_configured_channels(tmp_config):
    responses.add(
        responses.POST, "https://api.telegram.org/botTOKEN/sendMessage",
        json={"ok": True}, status=200,
    )
    responses.add(responses.POST, "https://ntfy.sh/topic", status=200)
    tmp_config.channels = ["telegram", "ntfy"]
    tmp_config.tg_token = "TOKEN"
    tmp_config.tg_chat_id = "123"
    tmp_config.ntfy_topic = "topic"
    results = quick_test_notifications(tmp_config)
    assert [item["name"] for item in results] == ["telegram", "ntfy"]
    assert all(item["sent"] and item["configured"] for item in results)
    assert all(item["reason"] == "ok" for item in results)
    assert "Todo+correcto" in str(responses.calls[0].request.body)
    assert len(responses.calls) == 2


@responses.activate
def test_quick_test_reports_missing_credentials_without_request(tmp_config):
    tmp_config.channels = ["telegram", "ntfy", "discord"]
    results = quick_test_notifications(tmp_config)
    assert len(responses.calls) == 0
    assert [item["reason"] for item in results] == ["not_configured"] * 3
    assert all(item["configured"] is False for item in results)
    assert all(item["sent"] is False for item in results)


@responses.activate
def test_quick_test_reports_delivery_failure(tmp_config):
    responses.add(
        responses.POST, "https://api.telegram.org/botTOKEN/sendMessage",
        status=500,
    )
    tmp_config.channels = ["telegram"]
    tmp_config.tg_token = "TOKEN"
    tmp_config.tg_chat_id = "123"
    results = quick_test_notifications(tmp_config)
    assert results == [{
        "name": "telegram", "configured": True, "sent": False,
        "reason": "delivery_failed",
    }]


@responses.activate
def test_quick_test_discord_and_ntfy_success(tmp_config):
    responses.add(
        responses.POST,
        "https://discord.com/api/webhooks/123/TOKEN",
        status=204,
    )
    responses.add(responses.POST, "https://ntfy.sh/topic", status=200)
    tmp_config.channels = ["ntfy", "discord"]
    tmp_config.ntfy_topic = "topic"
    tmp_config.discord_webhook = (
        "https://discord.com/api/webhooks/123/TOKEN"
    )
    results = quick_test_notifications(tmp_config)
    assert [item["sent"] for item in results] == [True, True]
    assert len(responses.calls) == 2


@responses.activate
def test_quick_test_never_includes_credentials(tmp_config):
    responses.add(
        responses.POST, "https://api.telegram.org/botTOKEN/sendMessage",
        json={"ok": True}, status=200,
    )
    tmp_config.channels = ["telegram"]
    tmp_config.tg_token = "TOKEN"
    tmp_config.tg_chat_id = "123"
    results = quick_test_notifications(tmp_config)
    rendered = repr(results)
    assert "TOKEN" not in rendered
    assert "123" not in rendered
    assert "Todo correcto" not in rendered


def test_quick_test_deduplicates_channels(tmp_config):
    tmp_config.channels = ["ntfy", "ntfy"]
    results = quick_test_notifications(tmp_config)
    assert [item["name"] for item in results] == ["ntfy"]
