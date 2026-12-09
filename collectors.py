"""Read-only hardware and operating-system sensors.

Every function degrades gracefully: a missing sensor (battery, lm-sensors,
smartctl, temperature files) yields ``None``/an empty list instead of raising.
"""
from __future__ import annotations

import json
import os
import platform
import shutil
import socket
import subprocess
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any

import psutil


@dataclass(frozen=True)
class SensorReading:
    """One temperature sensor sample."""

    sensor: str
    label: str
    celsius: float

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


@dataclass(frozen=True)
class DiskInfo:
    """Usage information for one mounted filesystem."""

    mount: str
    percentage: float
    used_gb: int
    total_gb: int
    device: str = ""
    fstype: str = ""

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


_SKIP_FSTYPES = {"", "squashfs", "tmpfs", "devtmpfs", "overlay", "proc",
                 "sysfs", "devpts", "cgroup", "cgroup2", "ramfs"}

_net_lock = threading.Lock()
_last_net: dict[str, tuple[float, int, int]] = {}

_smart_lock = threading.Lock()
_smart_cache: tuple[float, list[dict[str, Any]] | None] = (0.0, None)
_SMART_TTL = 60.0

_proc_warmed = False


def _collect_temperatures() -> tuple[float | None, str,
                                     list["SensorReading"]]:
    """Read the sensors once and derive both the report and the readings."""
    try:
        temps = psutil.sensors_temperatures()
    except Exception as exc:  # pragma: no cover - defensive hardware path
        return None, f"Error getting temperature: {exc}", []
    if not temps:
        return None, "No temperature sensors detected.", []
    max_temp = 0.0
    report = ""
    readings: list[SensorReading] = []
    for name, sensors in temps.items():
        report += f"- Sensor: {name}\n"
        for sensor in sensors:
            try:
                label = sensor.label or "General"
                current = float(sensor.current)
            except (TypeError, ValueError):
                continue
            report += f"   ├─ {label}: {current:.1f} °C\n"
            if current > max_temp:
                max_temp = current
            readings.append(SensorReading(
                sensor=name, label=label, celsius=round(current, 2),
            ))
        report += "\n"
    return max_temp, report.strip(), readings


def get_temperature_data() -> tuple[float | None, str]:
    """Return ``(max_temperature, human_report)``; preserve v1 output shape."""
    maximum, report, _ = _collect_temperatures()
    return maximum, report


def get_temperature_readings() -> list[SensorReading]:
    """Return all temperature sensors as structured readings."""
    _, _, readings = _collect_temperatures()
    return readings


def get_system_info() -> dict[str, str]:
    """OS / kernel / CPU / architecture summary for the dashboard."""
    distro = "Unknown"
    if os.path.exists("/etc/os-release"):
        try:
            with open("/etc/os-release", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if line.startswith("PRETTY_NAME="):
                        distro = line.split("=", 1)[1].strip().strip('"')
                        break
        except OSError:
            pass

    if distro == "Unknown":
        distro = f"{platform.system()} {platform.release()}"

    cpu_model = platform.processor()
    if not cpu_model and os.path.exists("/proc/cpuinfo"):
        try:
            with open("/proc/cpuinfo", encoding="utf-8", errors="replace") as fh:
                for line in fh:
                    if "model name" in line:
                        cpu_model = line.split(":", 1)[1].strip()
                        break
        except (OSError, IndexError):
            pass

    if not cpu_model:
        try:
            cpu_model = f"CPU x{psutil.cpu_count(logical=True)}"
        except Exception:  # pragma: no cover
            cpu_model = "CPU"

    return {
        "os": distro,
        "kernel": platform.release(),
        "cpu": cpu_model,
        "arch": platform.machine(),
    }


def get_ip() -> str:
    """Best-effort local IP address (no traffic is actually sent)."""
    sock = None
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.connect(("8.8.8.8", 80))
        return str(sock.getsockname()[0])
    except OSError:
        return "127.0.0.1"
    finally:
        if sock is not None:
            sock.close()


def get_disks() -> list[DiskInfo]:
    """Mounted real filesystems with their usage."""
    disks: list[DiskInfo] = []
    for part in psutil.disk_partitions(all=False):
        if part.fstype in _SKIP_FSTYPES:
            continue
        try:
            usage = psutil.disk_usage(part.mountpoint)
        except (PermissionError, OSError):
            continue
        disks.append(DiskInfo(
            mount=part.mountpoint,
            percentage=round(float(usage.percent), 1),
            used_gb=usage.used // (1024 ** 3),
            total_gb=usage.total // (1024 ** 3),
            device=part.device,
            fstype=part.fstype,
        ))
    return disks


def get_memory() -> dict[str, float | int]:
    mem = psutil.virtual_memory()
    return {
        "ram_usage": round(float(mem.percent), 1),
        "ram_used_mb": mem.used // (1024 ** 2),
        "ram_total_mb": mem.total // (1024 ** 2),
    }


def get_top_processes(n: int = 5) -> list[dict[str, Any]]:
    """Top processes by combined CPU and memory footprint."""
    global _proc_warmed
    if n < 1:
        return []
    if not _proc_warmed:
        # psutil needs a previous sample per process; prime it once so the
        # first dashboard load does not report 0 % CPU for every process.
        list(psutil.process_iter(["pid", "cpu_percent"]))
        time.sleep(0.05)
        _proc_warmed = True
    rows: list[dict[str, Any]] = []
    for proc in psutil.process_iter(["pid", "name", "cpu_percent",
                                     "memory_percent"]):
        try:
            info = proc.info
            cpu = float(info.get("cpu_percent") or 0.0)
            mem = float(info.get("memory_percent") or 0.0)
            rows.append({
                "pid": int(info.get("pid") or 0),
                "name": str(info.get("name") or "?"),
                "cpu": round(cpu, 1),
                "mem": round(mem, 1),
                "_score": cpu + mem,
            })
        except (psutil.NoSuchProcess, psutil.AccessDenied,
                psutil.ZombieProcess, TypeError, ValueError):
            continue
    rows.sort(key=lambda row: (row["_score"], row["mem"]), reverse=True)
    for row in rows:
        row.pop("_score", None)
    return rows[:n]


def get_load_uptime() -> dict[str, Any]:
    try:
        load = [round(v, 2) for v in os.getloadavg()]
    except (OSError, AttributeError):
        load = [0.0, 0.0, 0.0]
    try:
        uptime = max(0, int(time.time() - psutil.boot_time()))
    except Exception:  # pragma: no cover - defensive
        uptime = 0
    return {"load": load, "uptime_seconds": uptime}


def get_network_rates() -> list[dict[str, Any]]:
    """RX/TX rate per interface since the previous call (MB/s)."""
    now = time.monotonic()
    try:
        counters = psutil.net_io_counters(pernic=True)
    except Exception:  # pragma: no cover - defensive
        return []

    result: list[dict[str, Any]] = []
    with _net_lock:
        for iface, stats in (counters or {}).items():
            if iface == "lo":
                continue
            sent = int(getattr(stats, "bytes_sent", 0))
            recv = int(getattr(stats, "bytes_recv", 0))
            previous = _last_net.get(iface)
            rx_rate = tx_rate = 0.0
            if previous is not None:
                prev_ts, prev_sent, prev_recv = previous
                elapsed = now - prev_ts
                if elapsed > 0:
                    rx_rate = max(0.0, (recv - prev_recv) / elapsed / (1024 ** 2))
                    tx_rate = max(0.0, (sent - prev_sent) / elapsed / (1024 ** 2))
            _last_net[iface] = (now, sent, recv)
            result.append({
                "iface": iface,
                "rx_mb_s": round(rx_rate, 4),
                "tx_mb_s": round(tx_rate, 4),
            })
    return result


def reset_network_state() -> None:
    """Clear cached counters (mainly for tests)."""
    with _net_lock:
        _last_net.clear()


def get_battery() -> dict[str, Any] | None:
    """Battery status, or ``None`` on machines without a battery."""
    getter = getattr(psutil, "sensors_battery", None)
    if getter is None:
        return None
    try:
        battery = getter()
    except (NotImplementedError, AttributeError, OSError):
        return None
    if battery is None:
        return None
    return {
        "percent": int(round(battery.percent)),
        "plugged": bool(battery.power_plugged),
    }


def get_smart_health() -> list[dict[str, Any]] | None:
    """Query ``smartctl`` for every real block device.

    Only devices starting with ``/dev/`` are considered and ``shell=True`` is
    never used.  Returns ``None`` when smartctl is unavailable.
    """
    executable = shutil.which("smartctl")
    if not executable:
        return None

    devices: list[str] = []
    for disk in get_disks():
        device = disk.device or ""
        if device.startswith("/dev/") and device not in devices:
            devices.append(device)

    if not devices:
        return None

    results: list[dict[str, Any]] = []
    for device in devices:
        try:
            completed = subprocess.run(
                [executable, "-H", "--json", device],
                capture_output=True, text=True, timeout=5, check=False,
            )
        except (OSError, subprocess.SubprocessError):
            continue
        status = "UNKNOWN"
        payload = (completed.stdout or "").strip()
        parsed_json = False
        if payload:
            try:
                parsed = json.loads(payload)
                parsed_json = True
                smart_status = parsed.get("smart_status", {})
                passed = smart_status.get("passed")
                if passed is True:
                    status = "PASSED"
                elif passed is False:
                    status = "FAILED"
            except (ValueError, AttributeError):
                pass
        if status == "UNKNOWN" and not parsed_json:
            # Plain-text fallback only when smartctl emitted no JSON; scanning
            # arbitrary JSON messages would turn "device open failed" (e.g.
            # permission denied) into a bogus FAILED verdict.
            upper = payload.upper()
            if "PASSED" in upper:
                status = "PASSED"
            elif "FAILED" in upper:
                status = "FAILED"
        results.append({"device": device, "status": status})
    return results or None


def get_smart_health_cached() -> list[dict[str, Any]] | None:
    """Cache smartctl results for a minute (it spawns processes)."""
    global _smart_cache
    now = time.monotonic()
    with _smart_lock:
        age = now - _smart_cache[0]
        if _smart_cache[0] and age < _SMART_TTL:
            return _smart_cache[1]
    value = get_smart_health()
    with _smart_lock:
        _smart_cache = (now, value)
    return value


def collect_all(include_smart: bool = True) -> dict[str, Any]:
    """Aggregate every metric used by ``/api/data``."""
    max_temp, report, readings = _collect_temperatures()
    memory = get_memory()
    load_uptime = get_load_uptime()
    try:
        cpu = round(float(psutil.cpu_percent(interval=None)), 1)
    except Exception:  # pragma: no cover
        cpu = 0.0

    data: dict[str, Any] = {
        "temperatures": report if report else "No sensors detected.",
        "temperature_max": max_temp,
        "temperature_readings": [r.as_dict() for r in readings],
        "cpu_usage": cpu,
        **memory,
        "disks": [d.as_dict() for d in get_disks()],
        "top_proc": get_top_processes(5),
        **load_uptime,
        "net": get_network_rates(),
        "battery": get_battery(),
        "smart": get_smart_health_cached() if include_smart else None,
        "hostname": socket.gethostname(),
    }
    return data


def collect_api_data(include_smart: bool = True) -> dict[str, Any]:
    """Public facade used by the web routes."""
    return collect_all(include_smart=include_smart)


__all__ = [
    "SensorReading", "DiskInfo", "get_temperature_data",
    "get_temperature_readings", "get_system_info", "get_ip", "get_disks",
    "get_memory", "get_top_processes", "get_load_uptime",
    "get_network_rates", "reset_network_state", "get_battery",
    "get_smart_health", "get_smart_health_cached", "collect_all",
    "collect_api_data",
]
