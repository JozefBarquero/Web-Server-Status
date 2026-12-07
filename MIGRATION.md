# Migrating from v1 (single `monitor.py`) to v2

v1 kept the Telegram token and chat id in the source file and served the
dashboard unauthenticated on `0.0.0.0:54001`. v2 is fail-closed and modular.

## 1. Keep a backup

```bash
cp monitor.py monitor.v1.py.bak
cp -a . ../web-server-status-v1-backup
```

## 2. Move secrets out of the code

v1:

```python
TOKEN = "123456:ABC..."
CHAT_ID = "-100123..."
TEMP_THRESHOLD = 80.0
```

v2 — choose one of:

**Environment (recommended for systemd/docker):**

```bash
export TG_TOKEN="123456:ABC..."
export TG_CHAT_ID="-100123..."
export MONITOR_AUTH_TOKEN="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"
```

**TOML (`~/.config/server-monitor/config.toml`, chmod 600):**

```toml
[server]
auth_mode = "bearer"
auth_token = "change-me"

[telegram]
token = "123456:ABC..."
chat_id = "-100123..."

[alerts]
threshold_warn = 75.0
threshold_crit = 85.0
threshold_emergency = 90.0
cooldown_seconds = 300
```

`TEMP_THRESHOLD = 80` maps to `threshold_crit = 80` if you want to preserve the
old behaviour exactly; `threshold_warn` should be lower.

## 3. Adjust how you launch it

| v1 | v2 |
|---|---|
| `python monitor.py` (Tkinter + web) | `MONITOR_AUTH_TOKEN=… python monitor.py` (same, loopback only) |
| edit `start_server(port)` call | `--port 54001 --bind 127.0.0.1` |
| no headless option | `--no-gui` or run without `DISPLAY` |
| no auth | bearer/basic by default; `--auth-mode none` only on loopback |

## 4. Update clients

v1 clients could call `http://host:54001/api/data` directly. v2 requires a
token and the default bind is loopback:

```bash
curl -H "Authorization: Bearer $MONITOR_AUTH_TOKEN" \
     http://127.0.0.1:54001/api/data
```

If remote devices need access, do **not** switch to `0.0.0.0` blindly. Put
Caddy or Nginx in front with TLS (see README) and keep the app on loopback.

## 5. New paths

| Data | v1 | v2 default |
|---|---|---|
| logs | stdout only | `/var/log/server-monitor/{system,access,alerts,temperature}.log` |
| history | none | `/var/lib/server-monitor/history.db` (optional) |
| config | source code | `~/.config/server-monitor/config.toml` + env |

If `/var/log` or `/var/lib` is not writable (running as a normal user), v2
falls back to `~/.local/state/server-monitor/logs` and
`~/.local/share/server-monitor/history.db` with a warning instead of crashing.

## 6. Verify

```bash
MONITOR_AUTH_TOKEN=test python monitor.py --no-gui --port 54001
curl -s http://127.0.0.1:54001/healthz
curl -sI http://127.0.0.1:54001/        # must be 401
pytest --cov --cov-fail-under=75
```

The old file is no longer imported; you can delete `monitor.v1.py.bak` once the
new service is healthy.
