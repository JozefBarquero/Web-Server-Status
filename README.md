# 🖥️ Server Monitor 3.0

Monitor ligero para Linux (Raspberry Pi, homelab, VPS pequeño) con dashboard
web, alertas inteligentes, histórico opcional, cuentas locales y modo headless.
**Cero frameworks web**: solo `psutil`, `requests` y, para la ventana de
escritorio opcional, `customtkinter`; el resto es biblioteca estándar.

![Dashboard de server-monitor](docs/dashboard.jpeg)

---

## ✨ Qué incluye

- **Login multiusuario persistente** con roles Admin, Viewer y Guest.
- **Contraseñas con scrypt** (salt por usuario, parámetros versionados) y
  política mínima de 12 caracteres. Nunca se guardan en claro.
- **Panel de administración** para crear usuarios, cambiar nombres, roles,
  estado, restablecer contraseñas, emitir/revocar tokens de API y editar
  umbrales, canales y secretos de alertas.
- **Secretos de solo escritura**: el panel muestra si Telegram, ntfy o Discord
  están configurados, pero **nunca** devuelve el valor actual.
- **Tokens de API personales** para Prometheus y scripts (`sm_…`, guardados
  como SHA-256, ligados al rol del usuario y revocables).
- **Modo invitado/demo**: usuario `Invitado` / contraseña `Invitado`, con datos
  ficticios y un aviso permanente. Nunca toca colectores, logs ni bases reales.
- **Dashboard en tiempo real** (fetch cada 5 s) con CPU, RAM, discos,
  temperaturas, load average, uptime, red, batería, SMART y top procesos.
- **Interfaz bilingüe ES/EN** en dashboard, login y administración, temas
  claro/oscuro y PWA para el shell estático.
- **Histórico** de temperatura en SQLite (opcional) o JSONL, con gráfica Canvas
  agregada por sensor y etiqueta.
- **Alertas** WARN / CRIT / EMERGENCY con confirmación de varias muestras,
  cooldown, hysteresis, recuperación, *digest* por ciclo, quiet hours y canales
  Telegram, ntfy y Discord. Varios sensores que cruzan a la vez generan un solo
  mensaje resumen.
- **Bot Telegram opcional** (`/status`, `/temp`, `/health`) con whitelist.
- **Seguridad por defecto**: loopback, sesiones opacas, CSRF, rate limiting,
  CSP, escape de HTML y TLS con mínimo TLSv1.2.
- **Modo headless**, apagado limpio con `SIGTERM`/`SIGINT` y **GUI
  CustomTkinter** opcional cuando hay `DISPLAY`.

> Filosofía: un solo proceso Python, sin Flask/FastAPI/Django, sin CDN, sin
> `eval`, sin `shell=True`, ejecutable en hardware modesto.

---

## 👥 Roles

| Rol | Dashboard / histórico / logs / export / `/metrics` | Panel `/admin` | Usuarios, tokens y ajustes |
|---|---|---|---|
| **Admin** | ✅ datos reales | ✅ | ✅ |
| **Viewer** | ✅ datos reales, solo lectura | ❌ | ❌ |
| **Guest** | ✅ **solo datos demo ficticios** | ❌ | ❌ |

El rol `guest` es una cuenta de sistema reservada: no se puede crear, borrar,
renombrar ni cambiar su contraseña. Un admin sí puede desactivarla desde
**Usuarios → Desactivar demo**.

---

## 📦 Requisitos

- Python **3.11+** (probado en 3.12 y 3.14).
- `psutil` y `requests`; `customtkinter` solo si usas la ventana de escritorio
  (`pip install -r requirements-gui.txt`).
- Opcionales del sistema: `lm-sensors` (temperaturas), `smartmontools` (SMART),
  Tk si usas la GUI de escritorio.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt       # headless / web
# o, si quieres la ventana de escritorio:
# pip install -r requirements-gui.txt
```

---

## 🚀 Inicio rápido

La autenticación es **obligatoria y fail-closed**. La primera vez hay que crear
un administrador (la contraseña se pide por terminal y no se escribe en el
historial):

```bash
# 1) Crea la base de cuentas y el primer admin
python monitor.py --init-admin admin

# 2) Arranca (loopback: 127.0.0.1:54001)
python monitor.py

# 3) Abre http://127.0.0.1:54001/login e inicia sesión
```

Sin `DISPLAY` arranca automáticamente en modo headless. Para forzarlo:

```bash
python monitor.py --no-gui
```

Si no existe ningún administrador activo, el proceso termina con código 2 y
explica cómo crear uno. `--init-admin` y `--reset-password` no arrancan el
servidor; solo hacen la gestión solicitada y salen.

### Invitado / demo

La propia página de login lo indica: se puede entrar con usuario **`Invitado`**
y contraseña **`Invitado`**. Tras el login, el dashboard muestra un aviso claro
de que **todos los datos son ficticios** (hostname, sensores, discos, procesos,
logs, histórico y métricas demo). El servidor enruta las sesiones guest a un
`DemoDataSource` y no invoca colectores, almacenamiento ni logs reales.

### Política de contraseñas

Mínimo 12 caracteres, máximo 256, sin espacios al principio/final, no igual al
usuario, no en una pequeña lista de contraseñas comunes y al menos tres
caracteres distintos. Los administradores pueden marcar “pedir cambio en el
próximo acceso”.

---

## 🔐 Cuentas, sesiones y CSRF

- Hash: `scrypt` (`N=32768, r=8, p=1`, `dklen=32`, salt de 16 bytes) con
  formato versionado y rehash automático si se suben los parámetros.
- Sesiones: token opaco aleatorio; en SQLite solo se guarda su SHA-256.
  Cookie `sm_session` con `HttpOnly`, `SameSite=Lax` y `Secure` cuando hay TLS
  (o `--cookie-secure` / proxy de confianza). Vida absoluta por defecto 12 h,
  inactividad 60 min.
- **CSRF**: obligatorio en mutaciones autenticadas por cookie
  (`X-CSRF-Token`). Los tokens Bearer de API están exentos.
- Login con rate limit por IP y por usuario, más un semáforo para no saturar
  el KDF. Los fallos se registran en `system.log` con el usuario saneado y
  nunca con la contraseña. El límite no es global por nombre: una cuenta no
  puede bloquearse desde otra IP.
- Si un administrador marca “pedir cambio de contraseña”, el servidor bloquea
  todas las APIs de datos y administración hasta que el cambio se complete;
  no es solo un aviso del navegador.
- Deshabilitar un usuario, cambiar su rol o restablecer su contraseña revoca
  sus sesiones; sus tokens de API también dejan de autenticar.

### Gestión por CLI

```bash
python monitor.py --init-admin admin
python monitor.py --reset-password viewer
# Automatización sin TTY (lee una línea de stdin):
printf '%s\n' "$NEW_PASSWORD" | python monitor.py --reset-password viewer --password-stdin
```

---

## ⚙️ Configuración

Precedencia efectiva:

```
override guardado desde /admin > CLI > entorno > TOML > defaults
```

Los ajustes operativos editables en `/admin` (umbrales, cooldown, margen de
recuperación, muestras de confirmación, quiet hours, canales y secretos de
entrega) se guardan en la misma base SQLite de cuentas. Los cambios se aplican
en caliente al motor de alertas y al bot de Telegram. Si un cambio de umbral
afecta a varios sensores, se envía un único mensaje resumen por severidad.
Los ajustes que requieren reinicio (bind, puerto, TLS, rutas) no se exponen en
la web.

El botón **Prueba rápida** de *Parámetros y alertas* envía un mensaje
«Todo correcto» por cada canal marcado y configurado, sin exponer tokens,
chat IDs, topics ni webhooks. Solo un administrador puede lanzarlo y está
limitado a tres pruebas por minuto.

Ruta por defecto del TOML: `~/.config/server-monitor/config.toml`
(o `--config RUTA`, o `MONITOR_CONFIG`). Ejemplo completo en
[`config.example.toml`](config.example.toml).

```toml
[server]
bind = "127.0.0.1"
port = 54001
auth_db = "/var/lib/server-monitor/auth.db"
tls_cert = ""
tls_key = ""
rate_limit_per_min = 60
session_hours = 12
session_idle_minutes = 60
cookie_secure = false
trust_proxy = false
trust_cloudflare = false

[alerts]
threshold_warn = 75.0
threshold_crit = 85.0
threshold_emergency = 90.0
cooldown_seconds = 300
recovery_margin = 5.0
confirm_samples = 2
channels = ["telegram"]
quiet_hours = ""

[telegram]
token = ""
chat_id = ""

[ntfy]
topic = ""
server = "https://ntfy.sh"

[discord]
webhook = ""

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
| `MONITOR_AUTH_DB` | SQLite de cuentas/sesiones/tokens/ajustes |
| `MONITOR_SESSION_HOURS`, `MONITOR_SESSION_IDLE_MINUTES` | Duración de sesión |
| `MONITOR_COOKIE_SECURE`, `MONITOR_TRUST_PROXY` | Cookies/proxy TLS |
| `MONITOR_TRUST_CLOUDFLARE` | Confiar en `CF-Connecting-IP` solo detrás de Cloudflare |
| `MONITOR_BIND`, `MONITOR_PORT` | Dirección y puerto |
| `MONITOR_TLS_CERT`, `MONITOR_TLS_KEY` | TLS (ambos o ninguno) |
| `MONITOR_I_KNOW_WHAT_IM_DOING` | Opt-in a HTTP plano no-loopback |
| `TG_TOKEN`, `TG_CHAT_ID` | Telegram |
| `NTFY_TOPIC`, `NTFY_SERVER` | ntfy |
| `DISCORD_WEBHOOK` | Discord |
| `MONITOR_CHANNELS` | Lista separada por comas |
| `MONITOR_QUIET_HOURS` | `HH:MM-HH:MM` |
| `MONITOR_ALERT_CONFIRM_SAMPLES` | Muestras consecutivas antes de avisar (por defecto 2) |
| `MONITOR_STORAGE`, `MONITOR_SQLITE_PATH` | Histórico |
| `MONITOR_LOG_DIR`, `MONITOR_LOG_LEVEL` | Logs |

Las variables obsoletas `MONITOR_AUTH_TOKEN` y `MONITOR_AUTH_MODE` se ignoran
con un warning; ya no existe autenticación por token único.

### CLI

```text
python monitor.py --help
python monitor.py --version                                  # server-monitor 3.0.1
python monitor.py --init-admin admin
python monitor.py --reset-password viewer
python monitor.py --session-hours 24 --session-idle-minutes 30
python monitor.py --threshold-warn 70 --threshold-crit 82 --threshold-emergency 90
python monitor.py --cooldown 120 --quiet-hours 02:00-08:00
python monitor.py --tls-cert cert.pem --tls-key key.pem
python monitor.py --no-storage
```

Si `/var/log/server-monitor` o `/var/lib/server-monitor` no son escribibles,
los logs usan `~/.local/state/server-monitor/logs` y la base de cuentas cae a
`~/.local/share/server-monitor/auth.db` (con warning). La base de histórico
mantiene su propio fallback.

---

## 🌐 Exponerlo en red de forma segura

**No cambies el bind a `0.0.0.0` sin TLS ni proxy.** Sin TLS, un bind no
loopback se rechaza salvo `--i-know-what-im-doing` (o
`MONITOR_I_KNOW_WHAT_IM_DOING=true`).

### Opción A — Caddy (TLS automático)

```caddyfile
monitor.example.com {
    reverse_proxy 127.0.0.1:54001
}
```

Arranca la app en loopback con `--trust-proxy --cookie-secure` (Caddy llega
desde loopback y envía `X-Forwarded-Proto: https`).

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
    }
}
```

### Opción C — TLS directo en la app

```bash
openssl req -x509 -newkey rsa:2048 -nodes -days 365 \
  -keyout key.pem -out cert.pem -subj "/CN=monitor.local"

python monitor.py --tls-cert cert.pem --tls-key key.pem
# https://127.0.0.1:54001/login
```

El servidor fuerza TLSv1.2 o superior y marca las cookies como `Secure`
automáticamente.

### Opción D — Cloudflare Tunnel

`cloudflared` sale hacia Cloudflare y entrega el tráfico a la app por loopback;
no hay que abrir ningún puerto. Deja la app en loopback sin TLS propio y activa
las dos opciones de proxy:

```toml
[server]
bind = "127.0.0.1"
port = 54001
trust_proxy = true
cookie_secure = true
```

`/etc/cloudflared/config.yml`:

```yaml
tunnel: TU-TUNNEL-UUID
credentials-file: /etc/cloudflared/TU-TUNNEL-UUID.json

ingress:
  - hostname: monitor.example.com
    service: http://127.0.0.1:54001
  - service: http_status:404
```

```bash
cloudflared tunnel login
cloudflared tunnel create server-monitor
cloudflared tunnel route dns server-monitor monitor.example.com
sudo cloudflared service install
sudo systemctl enable --now cloudflared
```

Con `trust_proxy`, la app lee `X-Forwarded-Proto`/`CF-Visitor`, marca las
cookies como `Secure`, envía HSTS y usa `CF-Connecting-IP` para el rate limit.
La comprobación CSRF de `Origin` compara solo el host, así que seguir
funcionando aunque TLS termine en Cloudflare. Si usas Docker, publica el
contenedor en `127.0.0.1:54001` y apunta el túnel ahí; nunca a
`0.0.0.0`.

### Reglas de oro

- `healthz` es el único endpoint sin auth y no filtra datos.
- Mantén `chmod 600` en `.env`/`config.toml` y `0600` en `auth.db`.
- No publiques el puerto directamente en el router.
- Revisa `access.log`; nunca contiene cookies ni `Authorization`.
- El rate limit es por IP y en memoria; reiniciar lo resetea (aceptable para
  homelab).

---

## 🔑 Tokens de API (Prometheus, scripts)

En `/admin` → **Tokens de API**, elige un usuario no-guest, un nombre y una
caducidad opcional. El valor `sm_…` se muestra **una sola vez**. Se guarda su
SHA-256 y hereda el rol del usuario: un token de viewer no puede administrar.
Se pueden revocar individualmente y dejar de funcionar al instante.

```bash
TOKEN="sm_..."
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:54001/api/data
curl -H "Authorization: Bearer $TOKEN" http://127.0.0.1:54001/metrics
```

Los tokens Bearer no necesitan CSRF porque no usan cookies.

---

## 🐳 Docker

```bash
cp .env.example .env
$EDITOR .env
docker compose up -d --build

# Crea el primer administrador dentro del contenedor:
docker compose exec server-monitor python monitor.py --init-admin admin
```

Compose publica solo en `127.0.0.1:54001`, usa volúmenes persistentes para
logs, histórico y `auth.db`, y un healthcheck contra `/healthz`. El
`--bind 0.0.0.0 --i-know-what-im-doing` del Dockerfile es intencional **dentro
del contenedor**; el host lo publica en loopback.

Alternativa manual:

```bash
docker build -t server-monitor:3.0.1 .
docker run --rm -p 127.0.0.1:54001:54001 --env-file .env \
  -v server-monitor-data:/var/lib/server-monitor server-monitor:3.0.1
docker exec -it <container> python monitor.py --init-admin admin
```

---

## 🧰 systemd

```bash
sudo make systemd-install
sudo install -m 600 .env.example /etc/server-monitor/env
sudoedit /etc/server-monitor/env
sudo -u server-monitor /opt/server-monitor/.venv/bin/python \
  /opt/server-monitor/monitor.py --init-admin admin
sudo systemctl enable --now server-monitor
systemctl status server-monitor
journalctl -u server-monitor -f
```

La unidad incluye hardening (`ProtectSystem=strict`, `NoNewPrivileges`,
`PrivateTmp`, `RestrictAddressFamilies`, `UMask=0077`, etc.) y escribe solo en
`/var/log/server-monitor` y `/var/lib/server-monitor`.

---

## 📡 API

| Ruta | Método | Roles | Descripción |
|---|---|---|---|
| `GET /` | GET | admin, viewer, guest | Dashboard HTML |
| `GET /login` | GET/POST | público | Formulario y login |
| `POST /logout` | POST | autenticado | Cierra la sesión |
| `GET /healthz` | GET | público | `ok` (sin datos) |
| `GET /api/me` | GET | autenticado | Identidad, rol y CSRF |
| `POST /api/account/password` | POST | admin, viewer | Cambio de contraseña propio |
| `GET /api/data` | GET | todos | Métricas actuales (demo para guest) |
| `GET /api/history?hours=24&sensor=coretemp` | GET | todos | Series agregadas por sensor y etiqueta |
| `GET /api/logs?source=alerts&lines=100` | GET | todos | Cola de logs (máx. 500) |
| `GET /api/export?from=ISO&to=ISO&format=csv` | GET | todos | Export (máx. 100k filas) |
| `GET /metrics` | GET | todos | Formato Prometheus |
| `GET /admin` | GET | admin | Panel de administración |
| `GET/POST /api/admin/users` | GET/POST | admin | Listar / crear usuarios |
| `POST /api/admin/users/<id>` | POST | admin | Nombre, rol, estado |
| `POST /api/admin/users/<id>/password` | POST | admin | Restablecer contraseña |
| `POST /api/admin/users/<id>/delete` | POST | admin | Borrar usuario |
| `GET/POST /api/admin/tokens` | GET/POST | admin | Listar / crear tokens |
| `POST /api/admin/tokens/<id>/revoke` | POST | admin | Revocar token |
| `GET/POST /api/admin/settings` | GET/POST | admin | Ajustes y secretos enmascarados |
| `POST /api/admin/settings/test` | POST | admin | Prueba rápida de canales configurados |
| `GET /static/<archivo>` | GET | público | Whitelist de assets |

Códigos esperados: `401` sin credenciales, `403` rol/CSRF insuficiente, `413`
payload/export demasiado grande, `429` rate limit, `400` ruta/valor inválido,
`503` sin storage. Las mutaciones por cookie requieren `X-CSRF-Token`.

---

## 📱 PWA

`web/static/manifest.json` y `sw.js` cachean **solo assets estáticos**. El HTML
autenticado, `/api/*` y las métricas nunca se sirven desde la caché; si no hay
red, el dashboard no muestra datos (y el modo demo tampoco inventa datos fuera
del servidor).

El panel arranca en español o inglés según `navigator.language`; el selector
`ES / EN` guarda la elección. El botón sol/luna alterna temas y también
persiste.

---

## 🧪 Tests y calidad

```bash
pip install -r requirements-dev.txt
pytest -q
pytest --cov=. --cov-report=term-missing --cov-fail-under=75
```

La suite cubre hashing/verificación, política de contraseñas, sesiones, CSRF,
tokens de API, roles, demo aislado, ajustes en caliente, TLS, headers, escape
HTML, cooldown/hysteresis/recuperación, quiet hours, rotación de logs, SQLite,
export, señales y servidor concurrente. La base de autenticación está protegida
por un lock reentrante para el uso multihilo de `ThreadingHTTPServer`.

Verificación manual rápida:

```bash
# bind por defecto
ss -tlnp | grep 54001                 # 127.0.0.1:54001

# sin administrador -> exit 2 con instrucciones
python monitor.py --no-gui

# página de login y credenciales de invitado
curl -s http://127.0.0.1:54001/login | grep -i invitado

# rate limit (configura --rate-limit 60)
for i in $(seq 1 61); do curl -s -o /dev/null -w "%{http_code}\n" \
  http://127.0.0.1:54001/login; done | tail -1   # 429
# /healthz queda exento para que el healthcheck no consuma el cupo
```

---

## 🔒 Checklist de seguridad

- [x] Sin secretos hardcodeados y sin tokens en claro en SQLite.
- [x] Sin `print()` fuera de tests.
- [x] Fail-closed si no existe administrador.
- [x] Bind por defecto `127.0.0.1`.
- [x] HTTP plano no-loopback rechazado sin opt-in explícito.
- [x] Login sin sesión → redirect a `/login`; APIs → `401`.
- [x] Role guards en dashboard, admin y cada API.
- [x] Guest enrutado exclusivamente a datos demo.
- [x] CSRF en mutaciones por sesión; Bearer exento.
- [x] Cookies `HttpOnly`, `SameSite=Lax`, `Secure` con TLS.
- [x] Secretos de alertas enmascarados y write-only.
- [x] Rate limit de login y de API.
- [x] 5 cabeceras de seguridad en toda respuesta.
- [x] TLS ≥ 1.2 cuando está activo.
- [x] `SIGTERM` → apagado limpio + alerta.
- [x] Headless sin `DISPLAY`.
- [x] `pytest --cov --cov-fail-under=75` verde.

Política completa: [`SECURITY.md`](SECURITY.md).

---

## 📚 Documentación

- [`docs/architecture.md`](docs/architecture.md) — módulos, hilos y flujo de auth.
- [`CHANGELOG.md`](CHANGELOG.md) — cambios, incluida la ruptura de auth 3.0.
- [`SECURITY.md`](SECURITY.md) — reporte de vulnerabilidades + hardening.

## 📄 Licencia

MIT. Ver [`LICENSE`](LICENSE).
