from __future__ import annotations

import pytest

from authdb import AuthDB
from config import Config
from runtime_settings import RuntimeSettings, SettingsError


class FakeEngine:
    def __init__(self) -> None:
        self.reloads = 0

    def reload_channels(self) -> None:
        self.reloads += 1


def _settings(tmp_config: Config, authdb: AuthDB) -> RuntimeSettings:
    settings = RuntimeSettings(tmp_config, authdb)
    settings.load()
    return settings


def test_defaults_are_masked(tmp_config, authdb):
    settings = _settings(tmp_config, authdb)
    view = settings.masked_view()
    assert view["values"]["threshold_warn"] == 75.0
    assert view["secrets"]["tg_token"]["configured"] is False
    assert "secret" not in view


def test_update_applies_and_persists(tmp_config, authdb):
    settings = _settings(tmp_config, authdb)
    view = settings.update(
        {"set": {"threshold_warn": 71.5, "channels": ["NTFY", "ntfy"]},
         "reset": []}
    )
    assert tmp_config.threshold_warn == 71.5
    assert tmp_config.channels == ["ntfy"]
    assert view["values"]["channels"] == ["ntfy"]
    assert "threshold_warn" in view["overrides"]


def test_secrets_are_write_only(tmp_config, authdb):
    settings = _settings(tmp_config, authdb)
    settings.update({
        "set": {"tg_token": "123456789:AAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAA"},
        "reset": [],
    })
    view = settings.masked_view()
    assert view["secrets"]["tg_token"]["configured"] is True
    assert "123456789" not in str(view)


def test_reset_restores_base(tmp_config, authdb):
    settings = _settings(tmp_config, authdb)
    settings.update({"set": {"threshold_warn": 70}, "reset": []})
    settings.reset_all()
    assert tmp_config.threshold_warn == 75.0
    assert settings.masked_view()["overrides"] == []


def test_invalid_updates_are_rejected_atomically(tmp_config, authdb):
    settings = _settings(tmp_config, authdb)
    with pytest.raises(SettingsError):
        settings.update({"set": {"threshold_warn": 95}, "reset": []})
    assert tmp_config.threshold_warn == 75.0
    assert authdb.get_setting_overrides() == {}
    with pytest.raises(SettingsError):
        settings.update({"set": {"unknown": 1}, "reset": []})
    with pytest.raises(SettingsError):
        settings.update({"set": {"channels": ["bogus"]}, "reset": []})
    with pytest.raises(SettingsError):
        settings.update({"set": {}, "reset": ["unknown"]})
    with pytest.raises(SettingsError):
        settings.update({"set": {"threshold_warn": 70},
                         "reset": ["threshold_warn"]})


def test_secret_url_validation(tmp_config, authdb):
    settings = _settings(tmp_config, authdb)
    with pytest.raises(SettingsError):
        settings.update({"set": {"discord_webhook": "http://evil.example/x"},
                         "reset": []})
    for bad in (
        "ftp://example",
        "http://ntfy.sh",
        "https://127.0.0.1",
        "https://[::1]",
        "https://169.254.169.254",
        "https://localhost",
        "https://printer.local",
        "https://ntfy.sh/?x=1",
    ):
        with pytest.raises(SettingsError):
            settings.update({"set": {"ntfy_server": bad}, "reset": []})
    accepted = settings.update({
        "set": {"ntfy_server": "https://ntfy.example.com/base"}, "reset": []
    })
    assert accepted["secrets"]["ntfy_server"]["overridden"] is True


def test_attach_reloads_channels(tmp_config, authdb):
    settings = _settings(tmp_config, authdb)
    engine = FakeEngine()
    settings.attach(engine)
    assert engine.reloads == 1
    settings.update({"set": {"channels": ["discord"]}, "reset": []})
    assert engine.reloads == 2


def test_stored_overrides_are_loaded(tmp_config, authdb):
    authdb.replace_setting_overrides(
        {"threshold_warn": "60.0", "channels": '["ntfy"]'}, []
    )
    settings = _settings(tmp_config, authdb)
    assert tmp_config.threshold_warn == 60.0
    assert tmp_config.channels == ["ntfy"]
    assert settings.masked_view()["overrides"] == ["channels", "threshold_warn"]


def test_invalid_stored_overrides_do_not_break_startup(tmp_config, authdb):
    authdb.replace_setting_overrides({"threshold_warn": "not-json"}, [])
    settings = _settings(tmp_config, authdb)
    assert tmp_config.threshold_warn == 75.0
    assert settings.masked_view()["overrides"] == []
