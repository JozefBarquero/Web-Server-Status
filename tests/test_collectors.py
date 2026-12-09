from __future__ import annotations

from types import SimpleNamespace

import collectors
from collectors import (
    DiskInfo,
    SensorReading,
    get_battery,
    get_disks,
    get_ip,
    get_load_uptime,
    get_network_rates,
    get_smart_health,
    get_system_info,
    get_temperature_data,
    get_temperature_readings,
    get_top_processes,
    reset_network_state,
)


def test_temperature_data_and_readings(monkeypatch):
    fake = {
        "coretemp": [
            SimpleNamespace(label="Core 0", current=55.0),
            SimpleNamespace(label="", current=61.5),
        ]
    }
    monkeypatch.setattr(collectors.psutil, "sensors_temperatures",
                        lambda: fake)
    maximum, report = get_temperature_data()
    assert maximum == 61.5
    assert "Core 0" in report and "General" in report
    readings = get_temperature_readings()
    assert len(readings) == 2
    assert readings[0] == SensorReading("coretemp", "Core 0", 55.0)


def test_temperature_absent(monkeypatch):
    monkeypatch.setattr(collectors.psutil, "sensors_temperatures",
                        lambda: {})
    assert get_temperature_data() == (None, "No temperature sensors detected.")
    assert get_temperature_readings() == []


def test_temperature_error_is_graceful(monkeypatch):
    def boom():
        raise RuntimeError("sensor exploded")

    monkeypatch.setattr(collectors.psutil, "sensors_temperatures", boom)
    maximum, report = get_temperature_data()
    assert maximum is None
    assert "sensor exploded" in report
    assert get_temperature_readings() == []


def test_system_info_shape():
    info = get_system_info()
    assert set(info) == {"os", "kernel", "cpu", "arch"}
    assert all(isinstance(value, str) for value in info.values())


def test_get_ip_fallback(monkeypatch):
    class BoomSocket:
        def __init__(self, *args, **kwargs):
            raise OSError("no network")

    monkeypatch.setattr(collectors.socket, "socket", BoomSocket)
    assert get_ip() == "127.0.0.1"


def test_get_disks_filters_and_shapes(monkeypatch):
    partitions = [
        SimpleNamespace(device="/dev/sda1", mountpoint="/", fstype="ext4"),
        SimpleNamespace(device="tmpfs", mountpoint="/run", fstype="tmpfs"),
        SimpleNamespace(device="/dev/sdb1", mountpoint="/mnt/secret",
                        fstype="ext4"),
    ]
    monkeypatch.setattr(collectors.psutil, "disk_partitions",
                        lambda all=False: partitions)

    def usage(mount):
        if mount == "/mnt/secret":
            raise PermissionError
        return SimpleNamespace(percent=42.0, used=10 * 1024 ** 3,
                               total=100 * 1024 ** 3)

    monkeypatch.setattr(collectors.psutil, "disk_usage", usage)
    disks = get_disks()
    assert len(disks) == 1
    assert disks[0].mount == "/"
    assert disks[0].used_gb == 10
    assert disks[0].device == "/dev/sda1"


def test_top_processes_shape(monkeypatch):
    class Proc:
        def __init__(self, info):
            self.info = info

    processes = [
        Proc({"pid": 1, "name": "init", "cpu_percent": 1.0,
              "memory_percent": 0.5}),
        Proc({"pid": 2, "name": "worker", "cpu_percent": 30.0,
              "memory_percent": 2.0}),
        Proc({"pid": 3, "name": "bad", "cpu_percent": None,
              "memory_percent": None}),
    ]
    monkeypatch.setattr(collectors.psutil, "process_iter",
                        lambda attrs: iter(processes))
    rows = get_top_processes(2)
    assert len(rows) == 2
    assert rows[0]["name"] == "worker"
    assert set(rows[0]) == {"pid", "name", "cpu", "mem"}


def test_load_uptime():
    data = get_load_uptime()
    assert len(data["load"]) == 3
    assert data["uptime_seconds"] >= 0


def test_network_rates_delta(monkeypatch):
    reset_network_state()
    samples = [
        {"eth0": SimpleNamespace(bytes_sent=100, bytes_recv=200)},
        {"eth0": SimpleNamespace(bytes_sent=100 + 1024 ** 2,
                                 bytes_recv=200 + 2 * 1024 ** 2)},
    ]
    monkeypatch.setattr(collectors.psutil, "net_io_counters",
                        lambda pernic=True: samples.pop(0))
    times = iter([100.0, 102.0])
    monkeypatch.setattr(collectors.time, "monotonic", lambda: next(times))

    first = get_network_rates()
    assert first[0]["rx_mb_s"] == 0.0
    second = get_network_rates()
    assert second[0]["rx_mb_s"] == 1.0
    assert second[0]["tx_mb_s"] == 0.5
    reset_network_state()


def test_battery_absent(monkeypatch):
    monkeypatch.setattr(collectors.psutil, "sensors_battery", lambda: None,
                        raising=False)
    assert get_battery() is None


def test_battery_present(monkeypatch):
    monkeypatch.setattr(
        collectors.psutil, "sensors_battery",
        lambda: SimpleNamespace(percent=87.4, power_plugged=True),
        raising=False,
    )
    assert get_battery() == {"percent": 87, "plugged": True}


def test_smart_not_installed(monkeypatch):
    monkeypatch.setattr(collectors.shutil, "which", lambda name: None)
    assert get_smart_health() is None


def test_smart_parses_passed_and_failed(monkeypatch):
    monkeypatch.setattr(collectors.shutil, "which", lambda name: "/usr/bin/smartctl")
    monkeypatch.setattr(collectors, "get_disks", lambda: [
        DiskInfo("/", 10.0, 1, 10, device="/dev/sda", fstype="ext4"),
        DiskInfo("/data", 10.0, 1, 10, device="/dev/sdb", fstype="ext4"),
    ])
    outputs = iter([
        '{"smart_status": {"passed": true}}',
        '{"smart_status": {"passed": false}}',
    ])
    monkeypatch.setattr(
        collectors.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(stdout=next(outputs),
                                                returncode=0),
    )
    result = get_smart_health()
    assert result == [
        {"device": "/dev/sda", "status": "PASSED"},
        {"device": "/dev/sdb", "status": "FAILED"},
    ]


def test_smart_text_fallback(monkeypatch):
    monkeypatch.setattr(collectors.shutil, "which", lambda name: "smartctl")
    monkeypatch.setattr(collectors, "get_disks", lambda: [
        DiskInfo("/", 10.0, 1, 10, device="/dev/sda", fstype="ext4"),
    ])
    monkeypatch.setattr(
        collectors.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(
            stdout="SMART overall-health self-assessment test result: PASSED",
            returncode=0),
    )
    assert get_smart_health()[0]["status"] == "PASSED"


def test_smart_json_error_is_unknown(monkeypatch):
    """A permission failure must not be reported as FAILED."""
    monkeypatch.setattr(collectors.shutil, "which", lambda name: "smartctl")
    monkeypatch.setattr(collectors, "get_disks", lambda: [
        DiskInfo("/", 10.0, 1, 10, device="/dev/sda", fstype="ext4"),
    ])
    monkeypatch.setattr(
        collectors.subprocess, "run",
        lambda *args, **kwargs: SimpleNamespace(
            stdout=(
                '{"smartctl": {"exit_status": 2, "messages": ['
                '{"string": "Smartctl open device: /dev/sda failed: '
                'Permission denied"}]}}'
            ),
            returncode=2),
    )
    assert get_smart_health()[0]["status"] == "UNKNOWN"


def test_collect_all_shape(monkeypatch):
    monkeypatch.setattr(collectors, "get_temperature_data",
                        lambda: (50.0, "report"))
    monkeypatch.setattr(collectors, "get_temperature_readings",
                        lambda: [SensorReading("cpu", "Core", 50.0)])
    monkeypatch.setattr(collectors, "get_disks", lambda: [])
    monkeypatch.setattr(collectors, "get_top_processes", lambda n=5: [])
    monkeypatch.setattr(collectors, "get_network_rates", lambda: [])
    monkeypatch.setattr(collectors, "get_battery", lambda: None)
    monkeypatch.setattr(collectors, "get_smart_health_cached", lambda: None)
    data = collectors.collect_all()
    for key in ("temperatures", "cpu_usage", "ram_usage", "disks",
                "top_proc", "load", "uptime_seconds", "net", "battery",
                "smart", "temperature_readings"):
        assert key in data
