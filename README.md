# 🖥️ Server Monitor 2.0

Monitor ligero para Linux (Raspberry Pi, homelab, VPS pequeño) con dashboard
web, alertas inteligentes, histórico opcional y modo headless. **Cero
frameworks web**: solo `psutil`, `requests` y la biblioteca estándar.

![Dashboard de server-monitor](docs/dashboard.jpeg)

---

## ✨ Qué incluye

- **Dashboard en tiempo real** (fetch cada 5 s) con CPU, RAM, discos,
  temperaturas, load average, uptime, red, batería, SMART y top procesos.
- **Histórico** de temperatura en SQLite (opcional) o JSONL, con gráfica Canvas
  escrita a mano.
- **Alertas** WARN / CRIT / EMERGENCY con cooldown, hysteresis, recuperación,
  quiet hours y canales Telegram, ntfy y Discord.
- **Bot Telegram opcional** (`/status`, `/temp`, `/health`) con whitelist por
  `chat_id`.
- **Seguridad por defecto**: bind a `127.0.0.1`, autenticación obligatoria,
  TLS opcional, rate limiting, CSP y escape de HTML.
- **Logs persistentes** con rotación (`system`, `access`, `alerts`, `temp`).
- **Modo headless** y apagado limpio con `SIGTERM`/`SIGINT`.
- **GUI Tkinter** opcional cuando hay `DISPLAY`.
- **PWA** (manifest + service worker) para el shell estático.

> Filosofía: un solo proceso Python, sin Flask/FastAPI/Django, sin CDN, sin
> `eval`, sin `shell=True`, ejecutable en hardware modesto.

---

## 📦 Requisitos

- Python **3.11+** (probado en 3.12 y 3.14).
- `psutil` y `requests`.
- Opcionales del sistema: `lm-sensors` (temperaturas), `smartmontools` (SMART).
- Tkinter solo si quieres la ventana de escritorio.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
```

---

## 🚀 Inicio rápido

La configuración es **fail-closed**: sin token el servidor no arranca.

```bash
# 1) Genera un token y expórtalo
export MONITOR_AUTH_TOKEN="$(python -c 'import secrets;print(secrets.token_urlsafe(32))')"

# 2) Arranca (loopback: 127.0.0.1:54001)
python monitor.py

# 3) Comprueba
curl http://127.0.0.1:54001/healthz          # -> ok  (sin auth)
curl -H "Authorization: Bearer $MONITOR_AUTH_TOKEN" \
     http://127.0.0.1:54001/api/data
```

Sin `DISPLAY` arranca automáticamente en modo headless. Para forzarlo:

```bash
python monitor.py --no-gui
```

Para desactivar auth **solo en loopback** (opt-in explícito):

```bash
python monitor.py --auth-mode none
# o, equivalente pero con confirmación extra:
python monitor.py --no-auth --i-know-what-im-doing
```

Abrir el dashboard en un navegador: con `auth_mode = "basic"` el navegador
pide usuario/contraseña. Con `bearer`, usa `curl` o un reverse proxy que
inyecte la cabecera; los navegadores no piden tokens Bearer de forma nativa.

---

## ⚙️ Configuración

Precedencia: **CLI > variables de entorno > TOML > defaults**.

Ruta por defecto del TOML: `~/.config/server-monitor/config.toml`
(o `--config RUTA`, o `MONITOR_CONFIG`). Ejemplo completo en
[`config.example.toml`](config.example.toml).

```toml
[server]
bind = "127.0.0.1"
port = 54001
auth_mode = "bearer"        # bearer | basic | none
auth_token = ""             # mejor usar MONITOR_AUTH_TOKEN
tls_cert = ""
tls_key = ""
rate_limit_per_min = 60

[alerts]
threshold_warn = 75.0
threshold_crit = 85.0
threshold_emergency = 90.0
cooldown_seconds = 300
recovery_margin = 5.0
channels = ["telegram"]     # telegram, ntfy, discord
quiet_hours = ""            # "02:00-08:00"

[telegram]
token = ""
chat_id = ""

[storage]
enabled = true
sqlite_path = "/var/lib/server-monitor/history.db"
retention_days = 30

[logging]
dir = "/var/log/server-monitor"
level = "INFO"
```

### Variables de entorno principales

| Variable | Para qué |
|---|---|
| `MONITOR_AUTH_TOKEN` | Token HTTP (obligatorio salvo `none`) |
| `MONITOR_AUTH_MODE` | `bearer` / `basic` / `none` |
| `MONITOR_BIND`, `MONITOR_PORT` | Dirección y puerto |
| `MONITOR_TLS_CERT`, `MONITOR_TLS_KEY` | TLS (ambos o ninguno) |
| `TG_TOKEN`, `TG_CHAT_ID` | Telegram |
| `NTFY_TOPIC`, `NTFY_SERVER` | ntfy |
| `DISCORD_WEBHOOK` | Discord |
| `MONITOR_CHANNELS` | Lista separada por comas |
| `MONITOR_QUIET_HOURS` | `HH:MM-HH:MM` |
| `MONITOR_STORAGE`, `MONITOR_SQLITE_PATH` | Histórico |
| `MONITOR_LOG_DIR`, `MONITOR_LOG_LEVEL` | Logs |

Todas están documentadas en [`.env.example`](.env.example).

### CLI

```text
python monitor.py --help
python monitor.py --version                      # server-monitor 2.0.0
python monitor.py --bind 0.0.0.0 --port 54001    # opt-in explícito
python monitor.py --threshold-warn 70 --threshold-crit 82 --threshold-emergency 90
python monitor.py --cooldown 120 --quiet-hours 02:00-08:00
python monitor.py --tls-cert cert.pem --tls-key key.pem
python monitor.py --no-storage
```

Si `/var/log/server-monitor` o `/var/lib/server-monitor` no son escribibles,
se usa `~/.local/state/server-monitor/logs` y
`~/.local/share/server-monitor/history.db` (con warning), nunca se aborta por
eso.

---

## 🌐 Exponerlo en red de forma segura

**No cambies el bind a `0.0.0.0` sin más.** El orden recomendado es:

1. Mantén la app en `127.0.0.1`.
2. Termina TLS en Caddy/Nginx.
3. Añade autenticación (la app ya la tiene) y firewall.

### Opción A — Caddy (TLS automático)

```caddyfile
monitor.example.com {
    reverse_proxy 127.0.0.1:54001
}
```

Caddy obtiene el certificado de Let's Encrypt y hace de proxy. La app sigue
pidiendo Bearer/Basic. Para navegador, configura `auth_mode = "basic"`.

### Opción B — Nginx + TLS

```nginx
server {
    listen 443 ssl http2;
    server_name monitor.example.com;

    ssl_certificate     /etc/letsencrypt/live/monitor.example.com/fullchain.pem;
    ssl_certificate_key /etc/letsencrypt/live/monitor.example.com/privkey.pem;
    ssl_protocols TLSv1.2 TLSv1.3;

    location / {
        proxy_pass http://127.0.0.1:54001;
        proxy_set_header Host $host;
        proxy_set_header X-Real-IP $remote_addr;
        proxy_set_header X-Forwarded-For $proxy_add_x_forwarded_for;
        proxy_set_header X-Forwarded-Proto $scheme;
        # Si prefieres auth solo en el proxy:
        # auth_basic "server monitor";
        # auth_basic_user_file /etc/nginx/.htpasswd;
    }
}
```

### Opción C — TLS directo en la app (sin proxy)

```bash
openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
  -keyout key.pem -out cert.pem -subj "/CN=monitor.local"

python monitor.py --tls-cert cert.pem --tls-key key.pem
# https://127.0.0.1:54001/healthz
```

El servidor fuerza TLSv1.2 o superior. Un certificado autofirmado sirve para
LAN, pero el navegador avisará; para uso serio, usa Caddy/Nginx con un
certificado válido.

### Reglas de oro

- `healthz` es el único endpoint sin auth y no filtra datos.
- Rota el token y usa `chmod 600` en `.env`/`config.toml`.
- No publiques el puerto directamente en el router.
- Revisa `access.log`; nunca contiene el header `Authorization`.
- El rate limit es por IP y en memoria; reiniciar lo resetea (aceptable para
  homelab).

---

## 🐳 Docker

```bash
cp .env.example .env
$EDITOR .env                     # MONITOR_AUTH_TOKEN obligatorio
docker compose up -d --build
curl http://127.0.0.1:54001/healthz
```

Compose publica solo en `127.0.0.1:54001`, usa volúmenes para logs/histórico y
un healthcheck contra `/healthz`. El `--bind 0.0.0.0` del Dockerfile es
intencional **dentro del contenedor**; el host lo publica en loopback.

Alternativa manual:

```bash
docker build -t server-monitor:2.0.0 .
docker run --rm -p 127.0.0.1:54001:54001 --env-file .env server-monitor:2.0.0
```

---

## 🧰 systemd

```bash
sudo make systemd-install
sudo install -m 600 .env.example /etc/server-monitor/env
sudoedit /etc/server-monitor/env          # rellena MONITOR_AUTH_TOKEN
sudo systemctl enable --now server-monitor
systemctl status server-monitor
journalctl -u server-monitor -f
```

La unidad incluye hardening (`ProtectSystem=strict`, `NoNewPrivileges`,
`PrivateTmp`, `RestrictAddressFamilies`, etc.) y escribe solo en
`/var/log/server-monitor` y `/var/lib/server-monitor`.

---

## 📡 API

| Ruta | Auth | Descripción |
|---|---|---|
| `GET /` | ✅ | Dashboard HTML |
| `GET /healthz` | ❌ | `ok` (sin datos) |
| `GET /api/data` | ✅ | Métricas actuales en JSON |
| `GET /api/history?hours=24&sensor=coretemp` | ✅ | Serie temporal |
| `GET /api/logs?source=alerts&lines=100` | ✅ | Cola de logs (máx. 500) |
| `GET /api/export?from=ISO&to=ISO&format=csv` | ✅ | Export (máx. 100k filas) |
| `GET /metrics` | ✅ | Formato Prometheus |
| `GET /static/<archivo>` | ✅ | Whitelist de assets |

```bash
T="$MONITOR_AUTH_TOKEN"
curl -H "Authorization: Bearer $T" http://127.0.0.1:54001/api/data
curl -H "Authorization: Bearer $T" http://127.0.0.1:54001/metrics
```

Códigos esperados: `401` sin credenciales, `403` no aplica, `413` payload/export
demasiado grande, `429` rate limit, `400` ruta inválida, `503` sin storage.

---

## 📱 PWA

`web/static/manifest.json` y `sw.js` cachean el shell (HTML, CSS, JS) para que
el dashboard abra sin red; los datos de `/api/*` siempre van a la red.

```bash
# Requiere HTTPS o localhost (contexto seguro para service workers).
npx lighthouse http://127.0.0.1:54001 --view
```

En Chrome/Chromium: menú → "Instalar Server Monitor" (o el icono de instalar de
la barra de direcciones). El shell seguirá disponible offline; las métricas no.

---

## 🧪 Logs e histórico

```text
$MONITOR_LOG_DIR/
├── system.log          # 5 MB × 5
├── access.log          # diario × 7
├── alerts.log          # diario × 7
└── temperature.log     # 20 MB × 10, JSONL
```

Ejemplo JSONL:

```json
{"ts":"2026-12-06T14:40:00Z","sensor":"coretemp","label":"Core 0","c":55.0}
```

SQLite (opcional) guarda `temperatures`, `alerts` y `requests`, con purga
diaria según `retention_days`. Si falla, se desactiva con un WARN.

---

## ✅ Tests y calidad

```bash
pip install -r requirements-dev.txt
pytest -q
pytest --cov=. --cov-report=term-missing --cov-fail-under=75
```

Estado actual: **109 tests, ~89 % de cobertura**. Los tests cubren auth,
rate limit, TLS, headers, escape HTML, cooldown/hysteresis/recuperación,
quiet hours, rotación de logs, SQLite, export, señales y servidor concurrente.

Verificación manual rápida:

```bash
# bind por defecto
ss -tlnp | grep 54001                 # 127.0.0.1:54001

# sin token -> exit 2
env -u MONITOR_AUTH_TOKEN python monitor.py --no-gui

# headers
curl -sI -H "Authorization: Bearer $T" http://127.0.0.1:54001/

# rate limit (configura --rate-limit 60)
for i in $(seq 1 61); do curl -s -o /dev/null -w "%{http_code}\n" \
  http://127.0.0.1:54001/healthz; done | tail -1   # 429

# TLS
openssl s_client -connect 127.0.0.1:54001 </dev/null 2>/dev/null | grep Protocol
```

---

## 🔒 Checklist de seguridad

- [x] Sin secretos hardcodeados (`TOKEN = "..."` → 0).
- [x] Sin `print()` fuera de tests.
- [x] Sin `log_message` silenciado.
- [x] Arranque sin token → exit 2 (fail-closed).
- [x] Bind por defecto `127.0.0.1`.
- [x] `/` sin auth → 401 + `WWW-Authenticate`.
- [x] `/healthz` sin auth → 200.
- [x] 5 cabeceras de seguridad en toda respuesta.
- [x] TLS ≥ 1.2 cuando está activo.
- [x] Rate limit 61 req → 429.
- [x] 4 logs con rotación.
- [x] `SIGTERM` → apagado limpio + alerta.
- [x] Headless sin `DISPLAY`.
- [x] `pytest --cov --cov-fail-under=75` verde.
- [x] `systemd-analyze verify` OK.
- [x] Cooldown y recuperación verificados.
- [x] `0.0.0.0` solo en Dockerfile (comentado) y en tests.

Política completa: [`SECURITY.md`](SECURITY.md).

---

## 🤝 Migrar desde v1

Consulta [`MIGRATION.md`](MIGRATION.md): secretos al entorno/TOML, bind seguro,
clientes con token y nuevas rutas de logs/histórico.

## 📚 Documentación

- [`docs/architecture.md`](docs/architecture.md) — diagrama y modelo de hilos.
- [`CHANGELOG.md`](CHANGELOG.md) — cambios de la versión 2.0.0.
- [`SECURITY.md`](SECURITY.md) — reporte de vulnerabilidades + hardening.

## 📄 Licencia

MIT. Ver [`LICENSE`](LICENSE).
