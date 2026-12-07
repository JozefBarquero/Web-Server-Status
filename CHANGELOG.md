# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/).

## [2.0.0] — 2026-12-06

Complete rewrite of the v1 single-file script into a modular, secure,
headless-capable monitor while keeping the "no web framework" philosophy.

### Security

- Secrets removed from source code; configuration comes from CLI, environment
  (`TG_TOKEN`, `MONITOR_AUTH_TOKEN`, …) or TOML.
- Fail-closed authentication: the server exits with code 2 when no token is
  configured unless `--auth-mode none` is explicit (or `--no-auth` plus
  `--i-know-what-im-doing`).
- Bearer and Basic HTTP authentication with `secrets.compare_digest`.
- Loopback (`127.0.0.1`) bind by default; public binds are opt-in.
- Optional TLS with a minimum of TLSv1.2.
- Per-IP sliding-window rate limiting (`429` + `Retry-After`).
- Security headers on every response: CSP, `nosniff`, `DENY`, no-referrer,
  permissions policy.
- HTML escaped before rendering; static assets restricted to a whitelist.
- Request size limit (1 MiB → `413`), path traversal / NUL rejection, socket
  timeouts, real access logs without `Authorization` headers.
- `smartctl` is invoked without a shell and only on `/dev/*` block devices.
- Telegram/Discord/ntfy errors are logged with secrets redacted.

### Logging

- Four dedicated loggers with rotation: `system.log` (5 MB × 5),
  `access.log` and `alerts.log` (daily × 7), `temperature.log` (20 MB × 10).
- `temperature.log` is JSON Lines for easy parsing.
- Console output to stderr for journald.
- Every `print()` removed.
- Protected `/api/logs` endpoint with source whitelist and 500-line cap.

### Features

- Modular layout: `config`, `logger`, `collectors`, `alerts`, `storage`, `cli`,
  `gui`, `headless`, `web/`.
- Headless mode (`--no-gui` or missing `DISPLAY`) with clean SIGTERM/SIGINT
  shutdown and lifecycle alerts.
- Intelligent alerts: WARN/CRIT/EMERGENCY levels, cooldown, hysteresis,
  recovery notifications, quiet hours, and multi-channel delivery
  (Telegram, ntfy, Discord).
- Optional bidirectional Telegram bot with a strict chat-id whitelist
  (`/status`, `/temp`, `/health`).
- Enriched dashboard: system summary, CPU/RAM, disks, temperatures, top
  processes, load average, uptime, network throughput, battery, SMART,
  hand-written Canvas history chart, light/dark theme, logs viewer.
- Optional SQLite history with retention and CSV/JSON export.
- `/healthz`, `/api/data`, `/api/history`, `/api/export`, `/api/logs`,
  `/metrics` (Prometheus text format).
- PWA shell (manifest + service worker) that works offline for static assets.
- systemd unit with hardening, Dockerfile, docker-compose example, Makefile.
- Test suite (109 tests) with ~89 % coverage and a 75 % CI gate.

### Changed

- `python monitor.py` still works with no arguments, but now requires
  `MONITOR_AUTH_TOKEN` by default (fail-closed) and binds to loopback.
- v1 hardcoded `TOKEN`, `CHAT_ID` and `TEMP_THRESHOLD` were removed.
- The inline HTML/JS/CSS was split into `web/static/{index.html,style.css,app.js}`.

### Removed

- Unauthenticated `0.0.0.0` HTTP server.
- Silent access logging (`log_message` no longer discards requests).

[2.0.0]: https://example.invalid/server-monitor/releases/2.0.0
