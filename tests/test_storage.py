from __future__ import annotations

import time
from pathlib import Path

from alerts import Alert
from collectors import SensorReading
from config import Config
from storage import Storage


def test_insert_and_history_roundtrip(storage):
    now = int(time.time())
    storage.insert_temperatures([
        SensorReading("coretemp", "Core 0", 55.0),
        SensorReading("nvme", "Composite", 38.0),
    ], ts=now)
    history = storage.history(24, "coretemp")
    assert history == [[now, 55.0]]
    assert len(storage.history(24)) == 2


def test_retention_purges(storage):
    old = int(time.time()) - 10 * 86400
    storage.insert_temperatures([SensorReading("cpu", "Core", 50.0)], ts=old)
    storage.insert_alert(Alert("CRIT", "cpu", "Core", 90.0, "hot", ts=old))
    storage.insert_request(old, "127.0.0.1", "/", 200, 1.0)
    removed = storage.purge_older_than(1)
    assert removed >= 3
    assert storage.history(24 * 30) == []


def test_export_rows_and_filters(storage):
    now = int(time.time())
    storage.insert_temperatures([SensorReading("cpu", "Core", 50.0)], ts=now)
    rows = storage.export_rows()
    assert rows and rows[0][1] == "cpu"
    filtered = storage.export_rows(start="2000-01-01T00:00:00Z",
                                   end="2999-01-01T00:00:00Z")
    assert filtered
    future = storage.export_rows(start="2999-01-01T00:00:00Z")
    assert future == []


def test_storage_disabled(tmp_config):
    tmp_config.storage_enabled = False
    store = Storage(tmp_config)
    assert store.enabled is False
    store.insert_temperatures([SensorReading("cpu", "Core", 50.0)])
    assert store.history() == []
    assert store.export_rows() == []
    assert store.purge_older_than(1) == 0
    store.close()


def test_storage_falls_back_when_path_is_bad(tmp_config, tmp_path, monkeypatch):
    blocked = tmp_path / "blocked"
    blocked.write_text("file, not dir", encoding="utf-8")
    data_home = tmp_path / "data"
    monkeypatch.setenv("XDG_DATA_HOME", str(data_home))
    tmp_config.sqlite_path = str(blocked / "history.db")
    store = Storage(tmp_config)
    assert store.enabled
    assert str(data_home) in store.path
    store.close()


def test_history_series_groups_labels_and_bounds(storage):
    now = int(time.time())
    storage.insert_temperatures([
        SensorReading("coretemp", "Core 0", 55.0),
        SensorReading("coretemp", "Core 1", 75.0),
        SensorReading("coretemp", "Core 2", 65.0),
    ], ts=now)
    series = storage.history_series(24, "coretemp", max_points=100)
    assert {item["label"] for item in series} == {"Core 0", "Core 1", "Core 2"}
    assert all(len(item["points"]) == 1 for item in series)

    for index in range(20):
        storage.insert_temperatures(
            [SensorReading("coretemp", "Core 0", 50.0 + index)],
            ts=now - 3600 + index * 3,
        )
    bounded = storage.history_series(24, "coretemp", max_points=5)
    core0 = next(item for item in bounded if item["label"] == "Core 0")
    assert len(core0["points"]) <= 5


def test_history_sensor_filter(storage):
    now = int(time.time())
    storage.insert_temperatures([
        SensorReading("a", "one", 40.0),
        SensorReading("b", "two", 60.0),
    ], ts=now)
    assert storage.history(1, "a") == [[now, 40.0]]
    assert storage.history(1, "missing") == []
