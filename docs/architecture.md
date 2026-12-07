# Arquitectura de server-monitor 2.0

## Visión general

El proceso principal solo orquesta. Cada responsabilidad vive en un módulo con
dependencias explícitas y sin frameworks web.

```mermaid
flowchart TD
    CLI[cli.py<br/>argparse] --> CFG[config.py<br/>CLI > env > TOML > defaults]
    CFG --> LOG[logger.py<br/>system/access/alerts/temp]
    CFG --> APP[monitor.py<br/>main]
    APP -->|DISPLAY + GUI| GUI[gui.py<br/>Tkinter]
    APP -->|--no-gui / sin DISPLAY| HEAD[headless.py<br/>señales + lifecycle]

    HEAD --> SRV[web/server.py<br/>ThreadingHTTPServer + TLS]
    GUI --> SRV
    HEAD --> ENGINE[alerts.py<br/>AlertEngine]
    GUI --> ENGINE

    SRV --> ROUTES[web/routes.py]
    ROUTES --> AUTH[web/auth.py<br/>bearer/basic + rate limit]
    ROUTES --> COLL[collectors.py<br/>CPU/RAM/disco/red/batería/SMART]
    ROUTES --> STORE[storage.py<br/>SQLite opcional]
    ROUTES --> STATIC[web/static/<br/>index.html · style.css · app.js]
    ENGINE --> COLL
    ENGINE --> STORE
    ENGINE --> CH[Canales<br/>Telegram · ntfy · Discord]
    ENGINE --> LOG

    STORE -. histórico .-> ROUTES
    LOG -. /api/logs .-> ROUTES
```

## Modelo de hilos

```
main thread
├── HeadlessApp.run()  (o Tkinter mainloop)
│   ├── signal handlers: SIGTERM/SIGINT → stop_event
│   └── espera stop_event; luego shutdown ordenado
├── http-server thread   → ThreadingHTTPServer.serve_forever()
│   └── N worker threads (daemon_threads=True), uno por conexión
├── temperature-monitor  → AlertEngine.monitor_loop() cada 30 s
├── telegram-bot         → getUpdates cada 10 s (solo si hay token/chat_id)
└── retention            → purge diario (solo si SQLite está activo)
```

- Las escrituras SQLite se serializan con `threading.Lock` y la conexión usa
  `check_same_thread=False`.
- El rate limiter usa un `Lock` y ventanas deslizantes en memoria.
- `SIGTERM`/`SIGINT` solo marcan un `Event`; la limpieza (alerta de parada,
  `server.shutdown()`, cierre de SQLite) ocurre en el hilo principal.

## Flujo de una petición

1. `MonitorHandler.do_GET/do_HEAD` registra `t0` y delega en `Routes.handle`.
2. Se valida `Content-Length`, se rechazan `..`, `\x00` y `%00`.
3. Rate limit por IP (`429` + `Retry-After: 60`).
4. `/healthz` responde sin auth; el resto pasa por `check_auth`.
5. El router sirve HTML renderizado/escapado, JSON, logs, métricas, histórico,
   export o estáticos con whitelist.
6. `_send_headers` añade las 5 cabeceras de seguridad a **toda** respuesta.
7. `log_message` escribe `access.log` (IP, método, path, status, ms, UA) y, si
   SQLite está activo, inserta la fila en `requests`.

## Máquina de estados de alertas

```
             temp >= warn            temp >= crit           temp >= emergency
   OK ───────────────────► WARN ───────────────────► CRIT ───────────────────► EMERGENCY
    ▲                       │                          │                          │
    │  temp <= warn-margin  │  temp <= warn-margin     │                          │
    └───────────────────────┴──────────────────────────┴──────────────────────────┘
                         RECOVERY (un único evento)
```

- **Cooldown**: una alerta del mismo sensor no se repite antes de
  `cooldown_seconds`.
- **Hysteresis**: para volver a OK hay que bajar de `warn - recovery_margin`;
  una oscilación alrededor del umbral no genera spam.
- **Recovery**: al normalizar se emite un evento `RECOVERY` y se rearma el
  sensor.
- **Quiet hours**: solo WARN se encola; CRIT/EMERGENCY siempre se envían.
- **Canales**: WARN → Telegram (si existe), CRIT/EMERGENCY → todos los canales
  configurados.

## Persistencia

```sql
temperatures(ts, sensor, label, c)  PRIMARY KEY(ts, sensor, label)
alerts(ts, level, sensor, temp, message)
requests(ts, ip, path, status, ms)
```

- `storage.enabled = false` o un error de disco → WARN y el monitor sigue
  funcionando con logs planos.
- Retención diaria (`retention_days`), export CSV/JSON con límite de 100 000
  filas.
- Sin SQLite, `/api/history` cae de forma transparente a `temperature.log`
  (JSONL).

## Estructura de archivos

```
monitor.py          entry-point delgado
cli.py              argparse (todos los flags)
config.py           dataclass Config + precedencia + validación fail-closed
logger.py           4 loggers con rotación + fallback XDG
collectors.py       sensores; nunca lanza por hardware ausente
alerts.py           AlertEngine + canales + quiet hours
storage.py          SQLite opcional con lock y retención
gui.py              Tkinter (solo si DISPLAY)
headless.py         runtime sin GUI + señales
web/
  server.py         ThreadingHTTPServer, TLS, access log
  auth.py           bearer/basic + rate limiting
  routes.py         rutas, headers, CSP, escape HTML
  static/           index.html, style.css, app.js, manifest, sw.js
tests/              105 tests, cobertura > 89 %
deploy/             systemd, Dockerfile, compose
```
