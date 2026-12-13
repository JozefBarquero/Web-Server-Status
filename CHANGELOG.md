# Changelog

All notable changes to this project are documented here.
The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/)
and the project adheres to [Semantic Versioning](https://semver.org/).

## [3.0.1] — 2026-12-12

### Fixed

- Alerts no longer flood after a threshold change: sensors crossing together
  are delivered as one digest message per severity instead of one message per
  sensor.
- A recovery no longer resets the cooldown, so a sensor hovering around the
  threshold cannot fire WARN → RECOVERY → WARN in consecutive samples. A
  genuine new problem can re-arm after a 60 s grace period.
- Level transitions (including CRIT/EMERGENCY and RECOVERY) require
  `alert_confirm_samples` consecutive readings (default 2, configurable via
  config and the admin panel) before a notification is delivered.
- Multiple sensors crossing in the same evaluation cycle are sent as a single
  digest message per severity instead of one message per sensor.

## [3.0.0] — 2026-12-09

**Breaking:** the single shared HTTP token and `--no-auth` mode are gone.
Authentication is now account-based, persistent and multi-user.

### Added

- Local accounts with roles **admin**, **viewer** and **guest**, stored in a
  dedicated SQLite database (`MONITOR_AUTH_DB`, default
  `/var/lib/server-monitor/auth.db`, file mode `0600`).
- stdlib **scrypt** password hashing with per-user salt, versioned parameters
  and automatic rehash; minimum 12-character password policy and dummy
  verification for unknown usernames.
- Login page (ES) with CSRF-protected form, per-IP/per-user/global rate
  limiting and a bounded verification semaphore.
- Opaque sessions stored as SHA-256, cookie `sm_session` (`HttpOnly`,
  `SameSite=Lax`, `Secure` under TLS), 12 h absolute / 60 min idle defaults.
- **CSRF** (`X-CSRF-Token` + Origin check) for cookie-authenticated mutations.
- **Personal API tokens** (`sm_…`) for Prometheus and scripts: hashed at rest,
  role-bound, optionally expiring and individually revocable.
- Admin panel at `/admin`: users (create, rename, role, active, reset password,
  delete), API tokens, alert thresholds, channels, quiet hours and delivery
  secrets.
- Quick notification test from the admin settings panel: sends “Todo correcto”
  through every selected, configured channel without exposing credentials,
  limited to three tests per minute per admin.
- Admin-editable settings stored as SQLite overrides with precedence
  `DB > CLI > env > TOML > defaults`, validated atomically and applied hot to
  the alert engine and Telegram bot.
- Write-only secrets: the API only reports `configured`/`overridden`, never the
  current Telegram/ntfy/Discord value.
- **Guest demo mode**: username `Invitado` / password `Invitado`; the login page
  advertises it and every guest response comes from `DemoDataSource` with a
  permanent “datos ficticios” banner. Real collectors, logs, history and
  storage are never touched.
- `--init-admin USER`, `--reset-password USER` and `--password-stdin` for
  first-admin bootstrap and recovery; startup fails closed (exit 2) when no
  active admin exists.
- New config/env fields: `auth_db`, `session_hours`,
  `session_idle_minutes`, `cookie_secure`, `trust_proxy` and
  `i_know_what_im_doing`.
- `RuntimeSettings`/`DemoDataSource`/`passwords`/`authdb` modules and a
  `web/http_utils` request/response layer.
- Self-service password change from the dashboard; session and API-token
  invalidation on password, role or active-state changes.
- CustomTkinter desktop window replacing the previous inline Tkinter UI.

### Changed

- Viewer gets the full read-only dashboard: data, history, logs, export and
  `/metrics`, but no `admin` access.
- `/` and `/admin` redirect to `/login` without a session; APIs return `401`.
- A non-loopback bind without TLS is refused unless explicitly opted in;
  `tls_enabled` automatically marks cookies `Secure`.
- The Telegram bot thread now always runs and reads the live `Config`, so
  credentials can be configured later from the admin panel.
- PWA service worker caches only static assets; authenticated HTML and APIs are
  never served from cache.
- Docker image, Makefile and compose updated to 3.0.0; container init requires
  the explicit plaintext opt-in and a persistent `auth.db` volume.
- Version bumped to 3.0.0 because the authentication contract is incompatible.

### Removed

- `MONITOR_AUTH_TOKEN`, `MONITOR_AUTH_MODE`, `auth_token`, `auth_mode`,
  `--auth-mode`, `--no-auth` and Basic/Bearer single-token middleware.
- Pre-caching of the authenticated `/` page in the service worker.

### Fixed

- SQLite auth access is fully serialized with a reentrant lock, avoiding
  concurrent connection misuse under `ThreadingHTTPServer`.
- scrypt now receives an explicit memory budget; OpenSSL's implicit 32 MiB cap
  made account creation fail with "memory limit exceeded" at the default
  `N=32768, r=8` parameters.
- Malformed scrypt hashes are rejected instead of being silently accepted.
- Invalid stored settings overrides are discarded instead of poisoning every
  later update.
- Logout (and every cookie-authenticated POST) no longer fails behind a TLS
  proxy such as Cloudflare Tunnel: the CSRF `Origin` check compares the host
  only instead of forcing an `http`/`https` scheme the app cannot always know.
- HSTS is now sent and session cookies are marked `Secure` when a trusted
  proxy reports HTTPS, not only when TLS terminates inside the app.
- Client IP detection prefers `CF-Connecting-IP` behind Cloudflare, since the
  first `X-Forwarded-For` entry can be spoofed by the visitor.
- A failed logout is reported in the UI instead of silently bouncing back to
  the dashboard.

[3.0.1]: https://example.invalid/server-monitor/releases/3.0.1
[3.0.0]: https://example.invalid/server-monitor/releases/3.0.0

### Security hardening

- Login throttling is per IP and per IP+user only; the global per-username
  lock was removed so an attacker cannot lock a known account out.
- `trust_proxy` now uses only the last `X-Forwarded-For` hop and validates it;
  `CF-Connecting-IP` requires the new opt-in `trust_cloudflare`.
- `must_change_password` is enforced for every data/admin API, not only
  `/api/admin/*`.
- ntfy delivery failures redact the topic and server in logs.
- Self-service password changes share the scrypt semaphore and a per-user
  rate limit.
- Auth/history SQLite files, WAL/SHM siblings and log files are created `0600`.
- The login CSRF nonce is reused across tabs instead of rotating on every GET.

### Performance

- `/api/history` aggregates in SQL per sensor **and label**, capped at ~600
  points per series; the browser no longer spreads huge arrays.
- `/api/logs` reads from the end of the file instead of loading it whole.
- `/api/data` and `/metrics` share a 5.5 s snapshot cache; only the monitor
  loop writes temperature history.
- Removed the unused per-request SQLite insert.
- HTTP/1.1 keep-alive, gzip and ETag for static assets.
- Rate-limiter buckets are pruned and `/healthz` no longer consumes the quota.

### UX and fixes

- Login and admin panel are fully ES/EN; theme preference applies everywhere.
- Guest demo can be toggled from the admin UI.
- History chart separates CPU cores sharing a driver name.
- Service worker uses network-first with offline fallback.
- Admin page returns an HTML 403 instead of JSON when a viewer opens it.
- Polling pauses when the tab is hidden and logs load only when expanded.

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
- Redesigned dashboard shell: centered mobile-first layout, bilingual ES/EN
  selector persisted in `localStorage`, hand-tuned dark and light themes,
  collapsible logs/system panels, and empty sections hidden automatically.
- Optional SQLite history with retention and CSV/JSON export.
- `/healthz`, `/api/data`, `/api/history`, `/api/export`, `/api/logs`,
  `/metrics` (Prometheus text format).
- PWA shell (manifest + service worker) that works offline for static assets.
- systemd unit with hardening, Dockerfile, docker-compose example, Makefile.
- Test suite (113 tests) with ~89 % coverage and a 75 % CI gate.

### Changed

- `python monitor.py` still works with no arguments, but now requires
  `MONITOR_AUTH_TOKEN` by default (fail-closed) and binds to loopback.
- v1 hardcoded `TOKEN`, `CHAT_ID` and `TEMP_THRESHOLD` were removed.
- The inline HTML/JS/CSS was split into `web/static/{index.html,style.css,app.js}`.

### Fixed

- `smartctl` JSON errors such as "Permission denied" are reported as
  `UNKNOWN` instead of a false `FAILED` verdict.

### Removed

- Unauthenticated `0.0.0.0` HTTP server.
- Silent access logging (`log_message` no longer discards requests).

[2.0.0]: https://example.invalid/server-monitor/releases/2.0.0
