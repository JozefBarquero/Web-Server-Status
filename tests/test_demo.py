from __future__ import annotations

import time

from demo import (
    DEMO_HOSTNAME, DEMO_SYSTEM_INFO, demo_api_data, demo_export_rows,
    demo_history, demo_logs, demo_metrics,
)


def test_demo_data_shape_and_no_real_identity():
    data = demo_api_data()
    assert data["demo"] is True
    assert data["hostname"] == DEMO_HOSTNAME
    assert data["temperature_readings"]
    assert all(item["sensor"].startswith("demo")
               for item in data["temperature_readings"])
    assert all(item["name"].startswith("demo") for item in data["top_proc"])
    assert all(item["iface"].startswith("demo") for item in data["net"])


def test_demo_system_info_is_synthetic():
    assert DEMO_SYSTEM_INFO["os"].startswith("Demo")
    assert "Demo" in DEMO_SYSTEM_INFO["cpu"]


def test_demo_history_is_bounded_and_sorted():
    points = demo_history(24, None)
    assert points
    stamps = [point[0] for point in points]
    assert stamps == sorted(stamps)
    assert all(point[1] > 0 for point in points)


def test_demo_history_unknown_sensor_falls_back():
    points = demo_history(1, "coretemp")
    assert points
    assert demo_history(0, None)


def test_demo_logs_are_synthetic():
    for source in ("system", "access", "alerts", "temp"):
        lines = demo_logs(source, 5)
        assert len(lines) == 5
        assert all(line.endswith("\n") for line in lines)
    assert len(demo_logs("system", 10_000)) == 500


def test_demo_export_rows():
    rows = demo_export_rows(limit=10)
    assert rows
    assert all(row[1].startswith("demo") for row in rows)
    assert [row[0] for row in rows] == sorted(row[0] for row in rows)


def test_demo_metrics():
    text = demo_metrics()
    assert "server_monitor_up 1" in text
    assert "demo data" in text
    assert "server_monitor_temp_c" in text
    assert "demo-node" not in text


def test_demo_data_is_stable_within_window(monkeypatch):
    real = time.time()
    monkeypatch.setattr(time, "time", lambda: (int(real // 30) + 1) * 30)
    first = demo_api_data()
    second = demo_api_data()
    assert first["hostname"] == second["hostname"]
    assert first["cpu_usage"] == second["cpu_usage"]
