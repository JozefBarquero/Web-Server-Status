# Security policy

## Supported versions

| Version | Supported |
|---|---|
| 3.x | ✅ |
| 2.x | ❌ (single shared token, no accounts/roles/CSRF) |
| 1.x | ❌ (hardcoded secrets, no auth) |

## Reporting a vulnerability

Please **do not open a public issue** for security problems.

1. Email the maintainer (replace with your real address before publishing):
   `security@example.invalid`
2. Include: affected version, a short description, reproduction steps, and the
   impact you observed.
3. You will receive an acknowledgement within 72 hours. A coordinated
   disclosure date will be agreed before any public write-up.

Never include real passwords, API tokens, bot tokens, chat ids, private keys or
full log files in a report; redact them as `****abcd`.

## Authentication model (3.0)

- **Accounts** live in a dedicated SQLite database (default
  `/var/lib/server-monitor/auth.db`, env `MONITOR_AUTH_DB`), separate from the
  optional history database. The file is created `0600`; its parent directory
  is created `0700`.
- **Passwords** use stdlib `scrypt` with a random 16-byte salt per user and a
  versioned format (`scrypt$N=32768,r=8,p=1$salt$hash`). Parameters can be
  raised later; successful logins rehash automatically. Passwords are never
  logged or stored in clear text.
- **Sessions** are opaque random tokens stored as SHA-256 in SQLite. The
  cookie is `HttpOnly`, `SameSite=Lax`, `Path=/`, and `Secure` under TLS or an
  explicit proxy configuration. Defaults: 12 h absolute lifetime and 60 min
  idle timeout; both configurable.
- **CSRF** is mandatory for cookie-authenticated mutations via the
  `X-CSRF-Token` header, plus an Origin check when the browser sends one: the
  Origin host must match the `Host` header (the scheme is not compared, so TLS
  may terminate at a trusted proxy). Bearer API tokens are exempt because
  browsers do not attach them automatically.
- **API tokens** (`sm_…`) are personal, role-bound, SHA-256 at rest, optionally
  expiring, individually revocable, and forbidden for the guest role. Resetting
  a password or changing a role/active state revokes all of that user's tokens.
- **Roles** are enforced before every handler:
  - `admin`: dashboard, admin panel, users, tokens, settings.
  - `viewer`: read-only dashboard, history, logs, export and `/metrics`.
  - `guest`: exactly the same read surface, but exclusively through
    `DemoDataSource`; real collectors, logs and databases are never touched.
- **Guest** is a reserved system account (`Invitado` / `Invitado`). It cannot
  be created, deleted, renamed, given another role/password, or issued an API
  token. An admin may deactivate it.
- **Login throttling** applies per IP and per IP+username, with a bounded
  semaphore around password verification. Unknown usernames still pay a dummy
  scrypt verification to reduce user enumeration by timing. There is no
  global per-username lock, so an unauthenticated attacker cannot lock a known
  account out from another IP.
- **Secrets edited from the admin panel** (Telegram token/chat, ntfy topic and
  server, Discord webhook) are write-only. The API reports only whether a
  secret is configured/overridden, never its value.
- **Transport**: a non-loopback bind without TLS is refused unless
  `--i-know-what-im-doing` / `MONITOR_I_KNOW_WHAT_IM_DOING=true`. TLS enforces
  at least TLSv1.2 and automatically marks cookies `Secure`.
- **Proxy headers**: with `trust_proxy`, only the last `X-Forwarded-For` hop
  (the address appended by the trusted loopback proxy) is used, and it must be
  a valid IP. `CF-Connecting-IP` is ignored unless `trust_cloudflare` is
  explicitly enabled, preventing visitors from spoofing their IP or bypassing
  rate limits through a regular reverse proxy.
- **Forced password change**: `must_change_password` blocks every data and
  administration API until the user changes the password; only the dashboard
  shell, `/api/me`, logout and the password-change endpoint remain available.
- **Legacy auth** (`MONITOR_AUTH_TOKEN`, `MONITOR_AUTH_MODE`, `--auth-mode`,
  `--no-auth`) is removed. Existing environments get a warning and must create
  accounts instead.

## Threat model

The monitor is designed for a trusted homelab host with multiple local users
and a small number of remote readers:

- The host and its OS accounts are trusted; compromised root is out of scope.
- The network path is untrusted unless TLS is enabled.
- Admin credentials grant full application control; protect them accordingly.
- Guest/demo sessions are assumed to be public and are deliberately isolated
  from real data.
- Out of scope: kernel exploits, physical access, DoS from a host that can open
  unlimited connections, and reverse-proxy misconfiguration that bypasses the
  app (e.g. publishing the backend port).

## Security checklist (release gate)

- [x] No hardcoded secrets; no clear-text passwords/session/API tokens in SQLite.
- [x] Unknown usernames spend a dummy scrypt verification.
- [x] Login is rate limited per IP and per IP+user, without a global lockout.
- [x] Forced password changes are enforced server-side.
- [x] Session cookies are `HttpOnly`, `SameSite=Lax`, `Secure` under TLS.
- [x] CSRF is required for cookie-authenticated POSTs.
- [x] Role guards on dashboard, admin page and every admin API.
- [x] Guest requests only reach synthetic demo data.
- [x] Admin secrets are masked and write-only.
- [x] API tokens are hashed at rest, role-bound and revocable.
- [x] Default bind is `127.0.0.1`; remote plaintext requires explicit opt-in.
- [x] TLS enabled → `openssl s_client` negotiates ≥ TLSv1.2.
- [x] Start without an admin → exit code 2 with instructions.
- [x] `GET /` without a session → redirect to `/login`; APIs → `401`.
- [x] `/healthz` without auth → `200 ok` and no data.
- [x] Five security headers on every response.
- [x] Rate limiting: 61 rapid requests → 61st is `429` (health checks exempt).
- [x] Request body limit (1 MiB → `413`) and path traversal/NUL rejection.
- [x] Loggers never include passwords, cookies or `Authorization` headers.
- [x] Alert cooldown respected; recovery alert emitted on normalisation.
- [x] `SIGTERM` → clean shutdown log + stop alert, no orphan server.
- [x] Headless: `unset DISPLAY` → starts without a GUI toolkit.
- [x] `pytest --cov --cov-fail-under=75` → green.
- [x] `systemd-analyze verify deploy/server-monitor.service` → OK.
- [x] No `shell=True`, no `pickle`, no `eval`/`exec` on config/request data.

## Hardening recommendations

1. Keep the default loopback bind and put Caddy/Nginx in front for TLS.
2. Run as the dedicated `server-monitor` user (systemd unit does this).
3. Create the first admin interactively; never pass passwords on a command line
   (use `--password-stdin` for automation).
4. Use one account per person and API token per integration; revoke rather than
   share credentials.
5. Set a short `--session-hours` for shared machines and keep
   `--session-idle-minutes` conservative.
6. Behind a loopback reverse proxy, enable `--trust-proxy --cookie-secure`.
7. Mount `/var/log/server-monitor` and `/var/lib/server-monitor` with the least
   privileges required; keep `auth.db*` at `0600`.
8. Rotate alert secrets periodically from `/admin`; old values are never shown.
9. Keep `smartmontools` optional: it needs read access to block devices.
10. Disable the guest account with `is_active=false` if the demo is not wanted.
