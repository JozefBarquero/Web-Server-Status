# Security policy

## Supported versions

| Version | Supported |
|---|---|
| 2.x | ✅ |
| 1.x | ❌ (hardcoded secrets, no auth) |

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

1. Email the maintainer (replace with your real address before publishing):
   `security@example.invalid`
2. Include: affected version, a short description, reproduction steps, and the
   impact you observed.
3. You will receive an acknowledgement within 72 hours. A coordinated
   disclosure date will be agreed before any public write-up.

Never include real tokens, chat ids, private keys or full log files in a report;
redact them as `****abcd`.

## Threat model

The monitor is designed for a trusted homelab host. It assumes:

- The host and its local users are trusted.
- The network path is untrusted unless TLS is enabled.
- The HTTP API is **not** a multi-tenant service.

Out of scope: kernel exploits, physical access, compromised root, DoS from a
host that can open unlimited connections.

## Security checklist (release gate)

All items must be checked before a release:

- [x] `grep -rn "TOKEN\s*=\s*\"[^\"]" --include="*.py"` → 0 hardcoded secrets.
- [x] `grep -rn "print(" --include="*.py" --exclude-dir=tests` → 0.
- [x] `grep -rn "log_message.*pass" --include="*.py"` → 0.
- [x] Start without `MONITOR_AUTH_TOKEN` and without opt-out → exit code 2.
- [x] `ss -tlnp | grep 54001` → `127.0.0.1:54001` by default.
- [x] `curl http://127.0.0.1:54001/` without auth → `401` + `WWW-Authenticate`.
- [x] `curl http://127.0.0.1:54001/healthz` without auth → `200 ok`.
- [x] Authenticated `GET /` includes the 5 security headers.
- [x] TLS enabled → `openssl s_client` negotiates ≥ TLSv1.2.
- [x] Rate limiting: 61 rapid requests → 61st is `429`.
- [x] Logger creates 4 files in `--log-dir`.
- [x] Rotation: > 5 MB written to `system.log` produces `.1`.
- [x] `SIGTERM` → clean shutdown log + stop alert, no orphan server.
- [x] Headless: `unset DISPLAY` → starts without Tkinter.
- [x] `pytest --cov --cov-fail-under=75` → green (current: 109 tests, ~89 %).
- [x] `systemd-analyze verify deploy/server-monitor.service` → OK.
- [x] README contains hardening + reverse proxy instructions.
- [x] Alert cooldown respected; recovery alert emitted on normalisation.
- [x] No hardcoded `0.0.0.0` except the commented Dockerfile case.
- [x] No `shell=True`, no `pickle`, no `eval`/`exec` on config/request data.
- [x] `Authorization` headers are never logged.

## Hardening recommendations

1. Keep the default loopback bind and put Caddy/Nginx in front for TLS.
2. Run as the dedicated `server-monitor` user (systemd unit does this).
3. Use `auth_mode = "bearer"` for machine clients and `basic` for browsers,
   or terminate auth at the reverse proxy.
4. Set `MONITOR_RATE_LIMIT` below what your proxy allows.
5. Mount `/var/log/server-monitor` and `/var/lib/server-monitor` with the
   least privileges required.
6. Rotate tokens regularly; `chmod 600` the TOML/env files.
7. Keep `smartmontools` optional: it needs read access to block devices.
