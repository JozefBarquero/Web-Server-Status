# Arquitectura de server-monitor 3.0

## Visión general

El proceso principal solo orquesta. Cada responsabilidad vive en un módulo con
dependencias explícitas y sin frameworks web.

```mermaid
flowchart TD
    CLI[cli.py<br/>argparse] --> CFG[config.py<br/>CLI > env > TOML > defaults]
    CFG --> LOG[logger.py<br/>system/access/alerts/temp]
    CFG --> APP[monitor.py<br/>main + bootstrap de cuentas]
    APP --> DB[(authdb.py<br/>auth.db SQLite)]
    APP --> RS[runtime_settings.py<br/>overrides + hot reload]
    APP -->|DISPLAY + GUI| GUI[gui.py<br/>CustomTkinter]
    APP -->|--no-gui / sin DISPLAY| HEAD[headless.py<br/>señales + lifecycle]

    HEAD --> SRV[web/server.py<br/>ThreadingHTTPServer + TLS]
    GUI --> SRV
    HEAD --> ENGINE[alerts.py<br/>AlertEngine]
    GUI --> ENGINE

    SRV --> ROUTES[web/routes.py<br/>router + roles + HTTP]
    ROUTES --> HUTIL[web/http_utils.py<br/>body/JSON/cookies/headers]
    ROUTES --> AUTH[web/auth.py<br/>sesión · CSRF · API tokens]
    ROUTES --> AROUTES[web/auth_routes.py<br/>login/logout/password]
    ROUTES --> ADM[web/admin_routes.py<br/>usuarios · tokens · ajustes]
    ROUTES --> DSEL{rol guest?}
    DSEL -->|sí| DEMO[web/datasource.py<br/>DemoDataSource] --> DEMODATA[demo.py<br/>datos sintéticos]
    DSEL -->|no| REAL[web/datasource.py<br/>RealDataSource]
    REAL --> COLL[collectors.py<br/>CPU/RAM/disco/red/batería/SMART]
    REAL --> STORE[storage.py<br/>SQLite histórico opcional]
    ROUTES --> STATIC[web/static/<br/>login · index · admin · assets]
    ENGINE --> COLL
    ENGINE --> STORE
    ENGINE --> CH[Canales<br/>Telegram · ntfy · Discord]
    ENGINE --> LOG

    AUTH --> DB
    AROUTES --> DB
    ADM --> DB
    ADM --> RS
    RS --> DB
    RS -->|reload_channels| ENGINE
    STORE -. histórico .-> ROUTES
    LOG -. /api/logs .-> ROUTES
```

## Modelo de hilos

```
main thread
├── monitor.py
│   ├── gestión --init-admin / --reset-password (sale sin servidor)
│   ├── AuthDB + RuntimeSettings.load()
│   └── HeadlessApp.run()  (o CustomTkinter mainloop)
│       ├── signal handlers: SIGTERM/SIGINT → stop_event
│       └── espera stop_event; luego shutdown ordenado
├── http-server thread   → ThreadingHTTPServer.serve_forever()
│   └── N worker threads (daemon_threads=True), uno por conexión
├── temperature-monitor  → AlertEngine.monitor_loop() cada 30 s
├── telegram-bot         → getUpdates cada 10 s (lee Config en vivo)
└── retention            → purge diario (solo si SQLite está activo)
```

- La conexión SQLite de cuentas usa `check_same_thread=False` y **todas** las
  operaciones públicas de `AuthDB` pasan por un `RLock` reentrenante. Esto evita
  el uso simultáneo de la conexión desde workers HTTP.
- `RuntimeSettings` serializa sus ciclos leer-modificar-escribir con un `RLock`
  reentrante; dos administradores editando a la vez no pierden cambios.
- La conexión SQLite de histórico usa WAL, `busy_timeout`, un lock propio y
  permisos `0600`. La gráfica agrega en SQL por `sensor` y `label`, limitada a
  unos 600 puntos por serie, para que una consulta de 30 días no cargue todas
  las filas en memoria.
- El rate limiter usa un `Lock` y ventanas deslizantes en memoria.
- `SIGTERM`/`SIGINT` solo marcan un `Event`; la limpieza (alerta de parada,
  `server.shutdown()`, cierre de ambas bases) ocurre en el hilo principal.

## Flujo de una petición

1. `MonitorHandler.do_GET/HEAD/POST` delega en `Routes.handle`.
2. Se rechazan paths con `..`, `\x00`, `%00` o `\`.
3. Precheck de `Content-Length` (1 MiB → `413`) y rate limit por IP.
4. `POST` lee el cuerpo con un límite distinto para login/admin.
5. `/healthz`, `/login` y `/static/*` se resuelven sin sesión.
6. `web.auth.authenticate` resuelve, por este orden:
   `Authorization: Bearer sm_…` → token de API; si no, cookie `sm_session` →
   sesión SQLite. Un Bearer inválido es `401` (no cae a cookie).
7. Sin principal: `GET /` y `/admin` redirigen a `/login`; el resto es `401`.
8. En `POST` autenticado por cookie se exige `X-CSRF-Token`; si el navegador
   envía `Origin`, su host debe coincidir con `Host` (no se compara el
   esquema, porque TLS puede terminar en un proxy de confianza).
9. `must_change_password` bloquea todas las APIs de datos y administración;
   solo deja pasar `/`, `/api/me`, `/logout` y el cambio de contraseña.
10. El router elige `DemoDataSource` para guest o `RealDataSource` para el
    resto, y aplica guards de rol antes de tocar datos.
11. Las respuestas usan `web.http_utils` y reciben las 5 cabeceras de
    seguridad; el HTML se escapa por campo.
12. `log_message` escribe `access.log` (IP, método, path, status, ms, UA).
    El histórico de peticiones ya no se escribe en SQLite: era coste sin
    lectores y competía por el lock con las métricas.

## Autenticación y sesiones

```
POST /login
  form + csrf de login (cookie sm_login_csrf)
        │
        ├─ rate limit IP / usuario
        ├─ verify_credentials → scrypt + rehash si procede
        ├─ create_session → token opaco (solo SHA-256 en DB)
        └─ Set-Cookie: sm_session=…; HttpOnly; SameSite=Lax; [Secure]

POST /api/admin/*  (cookie)
  ├─ authenticate → Principal
  ├─ require_csrf → X-CSRF-Token == sesión.csrf_token
  └─ require_role(admin)

Authorization: Bearer sm_…
  └─ api_tokens.token_hash == SHA-256(token), usuario activo, no expirado/revocado
```

### Esquema `auth.db`

```sql
users(id, username UNIQUE NOCASE, display_name, role CHECK admin|viewer|guest,
      password_hash, password_changed_at, must_change_password, is_active,
      is_system, created_at, updated_at, last_login_at)

sessions(id, token_hash UNIQUE, user_id → users, csrf_token, created_at,
         last_seen_at, idle_seconds, expires_at, ip, user_agent)

api_tokens(id, user_id → users, name, token_hash UNIQUE, token_prefix,
           created_at, last_used_at, expires_at, revoked_at)

settings(key PRIMARY KEY, value JSON, updated_at, updated_by → users)
```

- `PRAGMA foreign_keys=ON`, WAL y `user_version` para migraciones.
- El hash de contraseña tiene formato versionado; subir parámetros no invalida
  cuentas.
- La cuenta guest se crea de forma idempotente al abrir la base.

## Ajustes en caliente

Precedencia efectiva:

```
override SQLite > CLI > entorno > TOML > defaults
```

`RuntimeSettings` guarda los valores base, carga los overrides al arrancar y,
tras validar un cambio, lo persiste y lo aplica al `Config` compartido. Después
llama a `AlertEngine.reload_channels()`. El bot de Telegram conserva una
referencia al `Config` vivo, por lo que también adopta credenciales nuevas sin
reiniciar. Los secretos nunca salen hacia el cliente: solo
`{configured, overridden}`. Si un cambio de umbral hace cruzar a varios
sensores, el motor los agrupa en un único mensaje por severidad.

La prueba rápida (`POST /api/admin/settings/test`) reutiliza los mismos
`TelegramChannel`/`NtfyChannel`/`DiscordChannel` y el `Config` vivo, y devuelve
solo nombre, `configured`, `sent` y el motivo (`ok`, `not_configured`,
`delivery_failed`). Nunca incluye credenciales.

## Máquina de estados de alertas

```
             temp >= warn            temp >= crit           temp >= emergency
   OK ───────────────────► WARN ───────────────────► CRIT ───────────────────► EMERGENCY
    ▲                       │                          │                          │
    │  temp <= warn-margin  │  temp <= warn-margin     │                          │
    └───────────────────────┴──────────────────────────┴──────────────────────────┘
                         RECOVERY (un único evento)
```

- **Confirmación**: un cambio de nivel debe mantenerse
  `alert_confirm_samples` lecturas consecutivas (por defecto 2). Un pico
  aislado no genera aviso.
- **Cooldown**: una alerta del mismo sensor no se repite antes de
  `cooldown_seconds`. La recuperación deja el cooldown armado y solo permite
  rearmar el sensor tras una ventana de gracia de 60 s, evitando
  WARN → RECOVERY → WARN en muestras consecutivas.
- **Hysteresis**: para volver a OK hay que bajar de `warn - recovery_margin`.
- **Digest**: si varios sensores cruzan en el mismo ciclo, se envía un solo
  mensaje por severidad con la lista, no un mensaje por sensor.
- **Quiet hours**: solo WARN se encola; CRIT/EMERGENCY siempre se envían.
- **Cambio de umbrales**: los sensores que cruzan en el mismo ciclo se agrupan
  en un solo mensaje por severidad; no se envía uno por sensor.
- **Canales**: WARN → Telegram (si existe), CRIT/EMERGENCY → todos los canales
  configurados.

## Persistencia

```sql
-- history.db (independiente de auth.db)
temperatures(ts, sensor, label, c)  PRIMARY KEY(ts, sensor, label)
alerts(ts, level, sensor, temp, message)
requests(ts, ip, path, status, ms)  -- legado; ya no se escribe
```

- `storage.enabled = false` o un error de disco → WARN y el monitor sigue
  funcionando con logs planos.
- Retención diaria (`retention_days`), export CSV/JSON con límite de 100 000
  filas.
- Sin SQLite, `/api/history` cae de forma transparente a `temperature.log`
  (JSONL).
- Guest nunca escribe ni lee estas tablas: `DemoDataSource` genera todo en
  memoria.

## Estructura de archivos

```
monitor.py          entry-point + bootstrap/gestión de cuentas
cli.py              argparse (todos los flags)
config.py           dataclass Config + precedencia + validación fail-closed
passwords.py        scrypt, política y dummy verify
authdb.py           usuarios, sesiones, tokens, overrides SQLite
runtime_settings.py overrides validados + hot reload
logger.py           4 loggers con rotación + fallback XDG
collectors.py       sensores; nunca lanza por hardware ausente
alerts.py           AlertEngine + canales + quiet hours
storage.py          SQLite opcional de histórico con lock y retención
demo.py             datos sintéticos deterministas
gui.py              CustomTkinter (solo si DISPLAY)
headless.py         runtime sin GUI + señales
web/
  server.py         ThreadingHTTPServer, TLS, access log
  http_utils.py     cuerpos, JSON, cookies, cabeceras de seguridad
  auth.py           sesión/API token, CSRF, roles, rate limit
  auth_routes.py    login/logout/password/me
  admin_routes.py   usuarios, tokens, ajustes
  datasource.py     RealDataSource / DemoDataSource
  routes.py         router, CSP, escape HTML, estáticos
  static/           login.html, index.html, admin.html, CSS/JS, PWA
tests/              auth, roles, demo, settings, HTTP, alertas, storage…
deploy/             systemd, Dockerfile, compose
```
