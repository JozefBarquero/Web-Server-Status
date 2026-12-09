"""Minimal server-side translations for HTML rendered before JavaScript runs."""
from __future__ import annotations

from typing import Any
from urllib.parse import parse_qs, urlsplit

SUPPORTED = ("es", "en")

_MESSAGES: dict[str, dict[str, str]] = {
    "es": {
        "login.csrfExpired": "La sesión del formulario expiró. Inténtalo de nuevo.",
        "login.invalid": "Credenciales inválidas.",
        "login.rateLimited": "Demasiados intentos. Espera unos minutos e inténtalo de nuevo.",
        "login.title": "Acceso al panel",
        "login.username": "Usuario",
        "login.password": "Contraseña",
        "login.submit": "Entrar",
        "login.foot": (
            "El acceso está limitado a usuarios autorizados. Los intentos "
            "fallidos se registran y se limitan automáticamente."
        ),
        "login.guestTitle": "¿Quieres conocer el proyecto?",
        "login.guestBody": (
            "Ingresa con el usuario y contraseña de demostración:"
        ),
        "login.noscript": "Activa JavaScript para usar el formulario de acceso.",
        "demo.title": "MODO DEMOSTRACIÓN.",
        "demo.body": (
            "Estás viendo datos ficticios de un servidor simulado. Ninguna "
            "métrica, nombre, proceso o registro corresponde al servidor real."
        ),
        "roles.admin": "Administrador",
        "roles.viewer": "Viewer",
        "roles.guest": "Invitado",
        "nav.admin": "Administración",
        "forbidden.title": "Acceso denegado",
        "forbidden.body": "Tu cuenta no tiene permisos para esta página.",
        "forbidden.back": "Volver al panel",
    },
    "en": {
        "login.csrfExpired": "The form session expired. Please try again.",
        "login.invalid": "Invalid credentials.",
        "login.rateLimited": "Too many attempts. Wait a few minutes and try again.",
        "login.title": "Sign in",
        "login.username": "Username",
        "login.password": "Password",
        "login.submit": "Sign in",
        "login.foot": (
            "Access is limited to authorised users. Failed attempts are logged "
            "and rate limited automatically."
        ),
        "login.guestTitle": "Want to explore the project?",
        "login.guestBody": "Sign in with the demo username and password:",
        "login.noscript": "Enable JavaScript to use the sign-in form.",
        "demo.title": "DEMO MODE.",
        "demo.body": (
            "You are seeing fictional data from a simulated server. No "
            "metric, name, process or log belongs to the real server."
        ),
        "roles.admin": "Administrator",
        "roles.viewer": "Viewer",
        "roles.guest": "Guest",
        "nav.admin": "Administration",
        "forbidden.title": "Access denied",
        "forbidden.body": "Your account cannot open this page.",
        "forbidden.back": "Back to the dashboard",
    },
}


def normalize_lang(value: str | None) -> str:
    if not value:
        return "es"
    return "en" if str(value).strip().lower().startswith("en") else "es"


def request_lang(handler: Any, explicit: str | None = None) -> str:
    """Pick Spanish or English from a form value, ``?lang``, cookie, or header."""
    if explicit:
        return normalize_lang(explicit)
    query = parse_qs(urlsplit(getattr(handler, "path", "") or "").query)
    if query.get("lang"):
        return normalize_lang(query["lang"][0])
    headers = getattr(handler, "headers", None)
    if headers is not None:
        cookie = headers.get("Cookie") or ""
        for part in cookie.split(";"):
            name, _, raw = part.strip().partition("=")
            if name == "sm_lang":
                return normalize_lang(raw)
        return normalize_lang(headers.get("Accept-Language"))
    return "es"


def translate(lang: str, key: str, **values: Any) -> str:
    table = _MESSAGES.get(normalize_lang(lang), _MESSAGES["es"])
    text = table.get(key, _MESSAGES["es"].get(key, key))
    for name, value in values.items():
        text = text.replace("{" + name + "}", str(value))
    return text


def role_label(lang: str, role: str) -> str:
    return translate(lang, f"roles.{role}")


__all__ = [
    "SUPPORTED", "normalize_lang", "request_lang", "translate", "role_label",
]
