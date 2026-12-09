"""Admin-only JSON API: users, API tokens and runtime settings."""
from __future__ import annotations

from typing import TYPE_CHECKING, Any

from authdb import DuplicateUserError, LastAdminError
from alerts import quick_test_notifications
from logger import get_logger
from runtime_settings import SettingsError
from web.auth import Principal, rate_limit_key
from web.http_utils import (
    HTTPRequestError, json_response, parse_json,
)

if TYPE_CHECKING:  # pragma: no cover
    from authdb import AuthDB
    from config import Config
    from runtime_settings import RuntimeSettings

log_system = get_logger("system")


def _body(handler: Any, body: bytes, *, required: bool = True,
          head_only: bool = False) -> dict[str, Any] | None:
    try:
        if not body and not required:
            return {}
        return parse_json(body)
    except HTTPRequestError as exc:
        json_response(handler, exc.status,
                      {"error": str(exc), "code": "invalid_request"},
                      head_only=head_only)
        return None


def _as_bool(value: Any, field: str, *, default: bool) -> bool:
    if value is None:
        return default
    if isinstance(value, bool):
        return value
    if isinstance(value, str):
        lowered = value.strip().lower()
        if lowered in {"1", "true", "yes", "on"}:
            return True
        if lowered in {"0", "false", "no", "off"}:
            return False
    raise ValueError(f"{field} must be a boolean")


class AdminAPI:
    def __init__(self, cfg: "Config", authdb: "AuthDB",
                 settings: "RuntimeSettings") -> None:
        self.cfg = cfg
        self.authdb = authdb
        self.settings = settings

    # ------------------------------------------------------------------ routing
    def route(self, handler: Any, method: str, path: str,
               body: bytes, principal: Principal, *,
               head_only: bool = False) -> None:
        if principal.role != "admin":
            json_response(handler, 403,
                          {"error": "forbidden", "code": "forbidden"},
                          head_only=head_only)
            return
        method = method.upper()
        if path == "/api/admin/users":
            if method == "GET":
                self.list_users(handler, head_only)
            elif method == "POST":
                self.create_user(handler, body, principal, head_only)
            else:
                self._method(handler, head_only, "GET, POST")
            return
        if path == "/api/admin/tokens":
            if method == "GET":
                self.list_tokens(handler, head_only)
            elif method == "POST":
                self.create_token(handler, body, principal, head_only)
            else:
                self._method(handler, head_only, "GET, POST")
            return
        if path == "/api/admin/settings":
            if method == "GET":
                self.get_settings(handler, head_only)
            elif method == "POST":
                self.update_settings(handler, body, principal, head_only)
            else:
                self._method(handler, head_only, "GET, POST")
            return
        if path == "/api/admin/settings/test":
            if method == "POST":
                self.test_settings(handler, principal, head_only)
            else:
                self._method(handler, head_only, "POST")
            return

        parts = [part for part in path.split("/") if part]
        # api/admin/users/<id>[/action]
        if len(parts) >= 4 and parts[:3] == ["api", "admin", "users"]:
            try:
                user_id = int(parts[3])
            except ValueError:
                json_response(handler, 404, {"error": "not found"},
                              head_only=head_only)
                return
            action = parts[4] if len(parts) > 4 else ""
            if action == "" and method == "POST":
                self.update_user(handler, user_id, body, principal, head_only)
            elif action == "password" and method == "POST":
                self.reset_password(handler, user_id, body, principal, head_only)
            elif action == "delete" and method == "POST":
                self.delete_user(handler, user_id, principal, head_only)
            elif action == "" and method == "GET":
                user = self.authdb.get_user(user_id)
                if user is None:
                    json_response(handler, 404, {"error": "user not found"},
                                  head_only=head_only)
                else:
                    json_response(handler, 200, {"user": user},
                                  head_only=head_only)
            else:
                self._method(handler, head_only, "GET, POST")
            return

        if len(parts) == 5 and parts[:3] == ["api", "admin", "tokens"] \
                and parts[4] == "revoke":
            try:
                token_id = int(parts[3])
            except ValueError:
                json_response(handler, 404, {"error": "not found"},
                              head_only=head_only)
                return
            if method != "POST":
                self._method(handler, head_only, "POST")
                return
            self.revoke_token(handler, token_id, head_only)
            return

        json_response(handler, 404, {"error": "not found"}, head_only=head_only)

    def _method(self, handler: Any, head_only: bool, allow: str) -> None:
        json_response(handler, 405, {"error": "method not allowed"},
                      {"Allow": allow}, head_only)

    # -------------------------------------------------------------------- users
    def list_users(self, handler: Any, head_only: bool) -> None:
        json_response(handler, 200, {"users": self.authdb.list_users()},
                      {"Cache-Control": "no-store"}, head_only)

    def create_user(self, handler: Any, body: bytes, principal: Principal,
                    head_only: bool) -> None:
        payload = _body(handler, body, head_only=head_only)
        if payload is None:
            return
        try:
            user = self.authdb.create_user(
                username=str(payload.get("username") or ""),
                display_name=str(payload.get("display_name") or ""),
                role=str(payload.get("role") or "viewer"),
                password=str(payload.get("password") or ""),
                must_change_password=_as_bool(
                    payload.get("must_change_password"), "must_change_password",
                    default=True,
                ),
            )
        except DuplicateUserError as exc:
            json_response(handler, 409,
                          {"error": str(exc), "code": "duplicate_username"},
                          head_only=head_only)
            return
        except ValueError as exc:
            json_response(handler, 400,
                          {"error": str(exc), "code": "validation"},
                          head_only=head_only)
            return
        log_system.info("AUDIT admin user_created actor=%s target=%s",
                        principal.username, user["username"])
        json_response(handler, 201, {"user": user},
                      {"Cache-Control": "no-store"}, head_only)

    def update_user(self, handler: Any, user_id: int, body: bytes,
                    principal: Principal, head_only: bool) -> None:
        payload = _body(handler, body, head_only=head_only)
        if payload is None:
            return
        if user_id == principal.user_id and (
            "role" in payload or "is_active" in payload
        ):
            json_response(
                handler, 400,
                {"error": "you cannot change your own role or active state",
                 "code": "forbidden"},
                head_only=head_only,
            )
            return
        try:
            user = self.authdb.update_user(
                user_id,
                display_name=(str(payload["display_name"])
                              if "display_name" in payload else None),
                role=(str(payload["role"]) if "role" in payload else None),
                is_active=(_as_bool(payload["is_active"], "is_active",
                                    default=True)
                           if "is_active" in payload else None),
            )
        except KeyError:
            json_response(handler, 404,
                          {"error": "user not found", "code": "not_found"},
                          head_only=head_only)
            return
        except LastAdminError as exc:
            json_response(handler, 409,
                          {"error": str(exc), "code": "last_admin"},
                          head_only=head_only)
            return
        except ValueError as exc:
            json_response(handler, 400,
                          {"error": str(exc), "code": "validation"},
                          head_only=head_only)
            return
        if "role" in payload or "is_active" in payload:
            self.authdb.delete_user_sessions(user_id)
        log_system.info("AUDIT admin user_updated actor=%s target=%s",
                        principal.username, user_id)
        json_response(handler, 200, {"user": user},
                      {"Cache-Control": "no-store"}, head_only)

    def reset_password(self, handler: Any, user_id: int, body: bytes,
                       principal: Principal, head_only: bool) -> None:
        payload = _body(handler, body, head_only=head_only)
        if payload is None:
            return
        try:
            self.authdb.set_password(
                user_id, str(payload.get("password") or ""),
                must_change_password=_as_bool(
                    payload.get("must_change_password"), "must_change_password",
                    default=True,
                ),
            )
        except KeyError:
            json_response(handler, 404,
                          {"error": "user not found", "code": "not_found"},
                          head_only=head_only)
            return
        except ValueError as exc:
            json_response(handler, 400,
                          {"error": str(exc), "code": "validation"},
                          head_only=head_only)
            return
        self.authdb.delete_user_sessions(user_id)
        log_system.info("AUDIT admin password_reset actor=%s target=%s",
                        principal.username, user_id)
        json_response(handler, 200, {"ok": True}, head_only=head_only)

    def delete_user(self, handler: Any, user_id: int, principal: Principal,
                    head_only: bool) -> None:
        if user_id == principal.user_id:
            json_response(handler, 400,
                          {"error": "you cannot delete your own account",
                           "code": "forbidden"},
                          head_only=head_only)
            return
        try:
            self.authdb.delete_user(user_id)
        except KeyError:
            json_response(handler, 404,
                          {"error": "user not found", "code": "not_found"},
                          head_only=head_only)
            return
        except LastAdminError as exc:
            json_response(handler, 409,
                          {"error": str(exc), "code": "last_admin"},
                          head_only=head_only)
            return
        except ValueError as exc:
            json_response(handler, 400,
                          {"error": str(exc), "code": "validation"},
                          head_only=head_only)
            return
        log_system.info("AUDIT admin user_deleted actor=%s target=%s",
                        principal.username, user_id)
        json_response(handler, 200, {"ok": True}, head_only=head_only)

    # ------------------------------------------------------------------- tokens
    def list_tokens(self, handler: Any, head_only: bool) -> None:
        json_response(handler, 200, {"tokens": self.authdb.list_api_tokens()},
                      {"Cache-Control": "no-store"}, head_only)

    def create_token(self, handler: Any, body: bytes, principal: Principal,
                     head_only: bool) -> None:
        payload = _body(handler, body, head_only=head_only)
        if payload is None:
            return
        try:
            user_id = int(payload.get("user_id"))
        except (TypeError, ValueError):
            json_response(handler, 400,
                          {"error": "user_id is required",
                           "code": "validation"},
                          head_only=head_only)
            return
        expires = payload.get("expires_days")
        try:
            expires_days = None if expires in (None, "") else int(expires)
            token, metadata = self.authdb.create_api_token(
                user_id, str(payload.get("name") or ""), expires_days
            )
        except (KeyError, ValueError) as exc:
            json_response(handler, 400,
                          {"error": str(exc), "code": "validation"},
                          head_only=head_only)
            return
        log_system.info("AUDIT admin api_token_created actor=%s target=%s",
                        principal.username, user_id)
        json_response(handler, 201, {"token": token, "api_token": metadata},
                      {"Cache-Control": "no-store"}, head_only)

    def revoke_token(self, handler: Any, token_id: int, head_only: bool) -> None:
        try:
            self.authdb.revoke_api_token(token_id)
        except KeyError:
            json_response(handler, 404, {"error": "token not found"},
                          head_only=head_only)
            return
        json_response(handler, 200, {"ok": True}, head_only=head_only)

    # ----------------------------------------------------------------- settings
    def get_settings(self, handler: Any, head_only: bool) -> None:
        json_response(handler, 200, self.settings.masked_view(),
                      {"Cache-Control": "no-store"}, head_only)

    def update_settings(self, handler: Any, body: bytes, principal: Principal,
                        head_only: bool) -> None:
        payload = _body(handler, body, head_only=head_only)
        if payload is None:
            return
        try:
            view = self.settings.update(payload, actor_id=principal.user_id)
        except SettingsError as exc:
            json_response(handler, 400,
                          {"error": str(exc), "code": "settings_invalid"},
                          head_only=head_only)
            return
        log_system.info("AUDIT admin settings_updated actor=%s",
                        principal.username)
        json_response(handler, 200, view, {"Cache-Control": "no-store"},
                      head_only)

    def test_settings(self, handler: Any, principal: Principal,
                      head_only: bool) -> None:
        limit_key = f"settings-test:{principal.user_id}"
        if not rate_limit_key(limit_key, 3, 60.0):
            json_response(handler, 429,
                          {"error": "too many test requests; try again later",
                           "code": "rate_limited"},
                          {"Retry-After": "60"}, head_only)
            return
        results = quick_test_notifications(self.cfg)
        if not results:
            json_response(handler, 400,
                          {"error": "no notification channels selected",
                           "code": "no_channels"},
                          head_only)
            return
        ok = all(item["configured"] and item["sent"] for item in results)
        log_system.info(
            "AUDIT settings_test actor=%s channels=%s ok=%s",
            principal.username, ",".join(item["name"] for item in results), ok,
        )
        json_response(handler, 200, {"ok": ok, "channels": results},
                      {"Cache-Control": "no-store"}, head_only)


__all__ = ["AdminAPI"]
