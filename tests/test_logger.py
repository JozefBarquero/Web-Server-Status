from __future__ import annotations

import json
from pathlib import Path

from logger import get_logger, log_temperature, setup_logging


def test_all_files_created(tmp_config):
    logs = Path(tmp_config.log_dir)
    assert (logs / "system.log").exists()
    assert (logs / "access.log").exists()
    assert (logs / "alerts.log").exists()
    assert (logs / "temperature.log").exists()


def test_rotation_by_size(tmp_config):
    setup_logging(tmp_config)
    log = get_logger("system")
    log.info("x" * (6 * 1024 * 1024))
    logs = Path(tmp_config.log_dir)
    assert (logs / "system.log.1").exists()


def test_temp_log_jsonl(tmp_config):
    log_temperature("coretemp", "Core 0", 55.0)
    log_temperature("nvme", "Composite", 37.9)
    path = Path(tmp_config.log_dir) / "temperature.log"
    lines = [line for line in path.read_text(encoding="utf-8").splitlines()
             if line.strip()]
    assert len(lines) >= 2
    for line in lines:
        payload = json.loads(line)
        assert set(payload) == {"ts", "sensor", "label", "c"}
    assert lines[-1].startswith("{")


def test_setup_logging_is_idempotent(tmp_config):
    setup_logging(tmp_config)
    setup_logging(tmp_config)
    assert len(get_logger("system").handlers) == 2


def test_loggers_do_not_propagate(tmp_config):
    for name in ("system", "access", "alerts", "temp"):
        assert get_logger(name).propagate is False


def test_log_dir_fallback(tmp_path, monkeypatch):
    from logger import resolve_log_dir

    state = tmp_path / "state"
    monkeypatch.setenv("XDG_STATE_HOME", str(state))
    blocked = tmp_path / "blocked"
    blocked.write_text("this is a file, not a directory", encoding="utf-8")
    resolved = resolve_log_dir(str(blocked))
    assert resolved == state / "server-monitor" / "logs"
    assert resolved.is_dir()
