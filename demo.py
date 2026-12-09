"""Deterministic fake data for the public guest/demo role.

Nothing in this module touches psutil, subprocess, the filesystem or the real
database.  Every value is synthetic so a guest session can never leak the host
identity, sensor names, logs or metrics.
"""
from __future__ import annotations

import random
import time
from datetime import datetime, timedelta, timezone
from typing import Any

DEMO_HOSTNAME = "demo-node"
DEMO_SYSTEM_INFO = {
    "os": "Demo Linux 1.0",
    "kernel": "6.8.0-demo",
    "cpu": "Demo CPU 4 cores",
    "arch": "x86_64",
}

DEMO_SENSORS = (("demo-cpu", "Demo CPU package"), ("demo-nvme", "Demo NVMe"))


def _bucket(seconds: int = 30) -> int:
    return int(time.time()) // max(1, seconds)


def _rng(salt: int = 0) -> random.Random:
    # Stable within a short time window, different across windows.
    return random.Random((_bucket() << 16) ^ salt)


def demo_api_data() -> dict[str, Any]:
    rng = _rng(1)
    cpu = round(18 + rng.random() * 22, 1)
    ram_total = 8192
    ram_used = int(ram_total * (0.28 + rng.random() * 0.18))
    cpu_temp = round(44 + rng.random() * 9, 1)
    nvme_temp = round(35 + rng.random() * 6, 1)
    readings = [
        {"sensor": DEMO_SENSORS[0][0], "label": DEMO_SENSORS[0][1],
         "celsius": cpu_temp},
        {"sensor": DEMO_SENSORS[1][0], "label": DEMO_SENSORS[1][1],
         "celsius": nvme_temp},
    ]
    return {
        "demo": True,
        "temperatures": (
            "- Sensor: demo-cpu\n   └─ Demo CPU package: "
            f"{cpu_temp:.1f} °C\n- Sensor: demo-nvme\n   └─ Demo NVMe: "
            f"{nvme_temp:.1f} °C"
        ),
        "temperature_max": max(cpu_temp, nvme_temp),
        "temperature_readings": readings,
        "cpu_usage": cpu,
        "ram_usage": round(ram_used / ram_total * 100, 1),
        "ram_used_mb": ram_used,
        "ram_total_mb": ram_total,
        "disks": [
            {
                "mount": "/", "percentage": 41.0 + rng.randint(0, 4),
                "used_gb": 37, "total_gb": 93, "device": "/dev/demo0",
                "fstype": "ext4",
            },
            {
                "mount": "/srv/demo", "percentage": 63.0 + rng.randint(0, 5),
                "used_gb": 291, "total_gb": 465, "device": "/dev/demo1",
                "fstype": "xfs",
            },
        ],
        "top_proc": [
            {"pid": 1201, "name": "demo-web", "cpu": round(rng.random() * 8, 1),
             "mem": round(rng.random() * 4, 1)},
            {"pid": 1420, "name": "demo-worker", "cpu": round(rng.random() * 5, 1),
             "mem": round(rng.random() * 6, 1)},
            {"pid": 88, "name": "demo-db", "cpu": round(rng.random() * 3, 1),
             "mem": round(rng.random() * 9, 1)},
            {"pid": 2100, "name": "demo-cache", "cpu": round(rng.random() * 2, 1),
             "mem": round(rng.random() * 3, 1)},
            {"pid": 41, "name": "demo-agent", "cpu": round(rng.random() * 1, 1),
             "mem": round(rng.random() * 1, 1)},
        ],
        "load": [
            round(0.4 + rng.random() * 0.7, 2),
            round(0.5 + rng.random() * 0.5, 2),
            round(0.6 + rng.random() * 0.4, 2),
        ],
        "uptime_seconds": 4 * 86400 + _bucket(3600) % 86400,
        "net": [
            {"iface": "demo0", "rx_mb_s": round(rng.random() * 1.5, 4),
             "tx_mb_s": round(rng.random() * 0.4, 4)},
        ],
        "battery": {"percent": 92, "plugged": True},
        "smart": [{"device": "/dev/demo1", "status": "PASSED"}],
        "hostname": DEMO_HOSTNAME,
    }


def demo_history(hours: int, sensor: str | None) -> list[list[float]]:
    series = demo_history_series(hours, sensor, max_points=5000)
    points = [point for item in series for point in item["points"]]
    points.sort(key=lambda item: item[0])
    return points[-5000:]


def demo_history_series(hours: int, sensor: str | None,
                        max_points: int = 600) -> list[dict[str, Any]]:
    hours = max(1, min(int(hours), 24 * 30))
    valid = {item[0] for item in DEMO_SENSORS}
    chosen = [sensor] if sensor in valid else [item[0] for item in DEMO_SENSORS]
    labels = dict(DEMO_SENSORS)
    now = int(time.time())
    start = now - hours * 3600
    step = 300 if hours <= 24 * 7 else 900
    max_points = max(10, int(max_points))
    result: list[dict[str, Any]] = []
    for current in chosen:
        seed = int(current == DEMO_SENSORS[1][0]) * 7919
        base = {DEMO_SENSORS[0][0]: 48.0, DEMO_SENSORS[1][0]: 37.0}[current]
        points: list[list[float]] = []
        for stamp in range(start, now + 1, step):
            rng = random.Random(stamp // step + seed)
            value = base + (rng.random() - 0.5) * 7.0
            points.append([stamp, round(value, 2)])
            if len(points) >= max_points:
                break
        result.append({"sensor": current, "label": labels[current],
                       "points": points})
    return result


def demo_logs(source: str, lines: int) -> list[str]:
    lines = max(1, min(int(lines), 500))
    now = datetime.now(timezone.utc)
    templates = {
        "system": [
            "INFO    | demo | simulated scheduler tick",
            "INFO    | demo | simulated collector completed",
            "WARNING | demo | synthetic warning for demonstration",
        ],
        "access": [
            '198.51.100.10 GET /api/data 200 "demo-browser"',
            '198.51.100.23 GET / 200 "demo-browser"',
        ],
        "alerts": [
            "INFO | demo | simulated alert engine heartbeat",
            "WARN | demo | synthetic temperature warning",
        ],
        "temp": [
            "demo-cpu/Demo CPU package | 48.2 °C",
            "demo-nvme/Demo NVMe | 37.1 °C",
        ],
    }
    pool = templates.get(source, templates["system"])
    result = []
    for index in range(lines):
        stamp = now - timedelta(seconds=(lines - index) * 7)
        result.append(
            f"{stamp.strftime('%Y-%m-%d %H:%M:%S')} | {pool[index % len(pool)]}\n"
        )
    return result


def demo_export_rows(start: str | None = None, end: str | None = None,
                     limit: int = 1000) -> list[tuple[int, str, str, float]]:
    now = int(time.time())
    start_ts = now - 86400
    end_ts = now
    if start:
        try:
            start_ts = int(_parse_stamp(start))
        except ValueError:
            start_ts = now - 86400
    if end:
        try:
            end_ts = int(_parse_stamp(end))
        except ValueError:
            end_ts = now
    rows: list[tuple[int, str, str, float]] = []
    for sensor in (item[0] for item in DEMO_SENSORS):
        for index in range(min(limit, 500)):
            stamp = start_ts + index * 300
            if stamp > end_ts:
                break
            rng = random.Random(stamp + (1 if sensor == "demo-nvme" else 0))
            base = 48.0 if sensor == "demo-cpu" else 37.0
            rows.append((stamp, sensor, "Demo sensor",
                         round(base + (rng.random() - 0.5) * 6, 2)))
    rows.sort(key=lambda item: item[0])
    return rows[:limit]


def _parse_stamp(value: str) -> float:
    raw = value.strip().replace("Z", "+00:00")
    try:
        return datetime.fromisoformat(raw).timestamp()
    except ValueError:
        return float(value)


def demo_metrics() -> str:
    data = demo_api_data()
    lines = [
        "# HELP server_monitor_up 1 if the monitor is running (demo data)",
        "# TYPE server_monitor_up gauge",
        "server_monitor_up 1",
        "# TYPE server_monitor_cpu_percent gauge",
        f"server_monitor_cpu_percent {data['cpu_usage']}",
        "# TYPE server_monitor_ram_percent gauge",
        f"server_monitor_ram_percent {data['ram_usage']}",
        "# TYPE server_monitor_uptime_seconds gauge",
        f"server_monitor_uptime_seconds {data['uptime_seconds']}",
    ]
    for reading in data["temperature_readings"]:
        lines.append(
            'server_monitor_temp_c{sensor="%s",label="%s"} %s'
            % (reading["sensor"], reading["label"], reading["celsius"])
        )
    for disk in data["disks"]:
        lines.append('server_monitor_disk_percent{mount="%s"} %s'
                     % (disk["mount"], disk["percentage"]))
    return "\n".join(lines) + "\n"


__all__ = [
    "DEMO_HOSTNAME", "DEMO_SYSTEM_INFO", "DEMO_SENSORS", "demo_api_data",
    "demo_history", "demo_history_series", "demo_logs", "demo_export_rows",
    "demo_metrics",
]
