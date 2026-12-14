"""SQLite storage for local accounts, sessions, API tokens and overrides.

This database is deliberately separate from the optional history database:
authentication must keep working when history is disabled, purged or moved.
The file is created with restrictive permissions and never stores clear-text
passwords or session/API tokens (only SHA-256 digests).
"""
from __future__ import annotations

import functools
import hashlib
import os
import secrets
import sqlite3
import threading
import time
from pathlib import Path
from typing import TYPE_CHECKING, Any, Iterable

from logger import get_logger
from passwords import (
    dummy_verify, hash_password, validate_password, validate_username,
    verify_password, warm_dummy_hash,
)

if TYPE_CHECKING:  # pragma: no cover
    from config import Config

log_system = get_logger("system")

GUEST_USERNAME = "Invitado"
GUEST_PASSWORD = "Invitado"
GUEST_DISPLAY_NAME = "Invitado (demo)"

ROLES = ("admin", "viewer", "guest")
USERNAME_MAX = 32
DISPLAY_NAME_MAX = 64
API_TOKEN_NAME_MAX = 64

SCHEMA_VERSION = 1

_SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    username TEXT NOT NULL UNIQUE COLLATE NOCASE,
    display_name TEXT NOT NULL,
    role TEXT NOT NULL CHECK (role IN ('admin','viewer','guest')),
    password_hash TEXT NOT NULL,
    password_changed_at INTEGER NOT NULL,
    must_change_password INTEGER NOT NULL DEFAULT 0,
    is_active INTEGER NOT NULL DEFAULT 1,
    is_system INTEGER NOT NULL DEFAULT 0,
    created_at INTEGER NOT NULL,
    updated_at INTEGER NOT NULL,
    last_login_at INTEGER
);

CREATE TABLE IF NOT EXISTS sessions (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    token_hash TEXT NOT NULL UNIQUE,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    csrf_token TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    last_seen_at INTEGER NOT NULL,
    idle_seconds INTEGER NOT NULL,
    expires_at INTEGER NOT NULL,
    ip TEXT,
    user_agent TEXT
);
CREATE INDEX IF NOT EXISTS idx_sessions_user ON sessions(user_id);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS api_tokens (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
    name TEXT NOT NULL,
    token_hash TEXT NOT NULL UNIQUE,
    token_prefix TEXT NOT NULL,
    created_at INTEGER NOT NULL,
    last_used_at INTEGER,
    expires_at INTEGER,
    revoked_at INTEGER
);
CREATE INDEX IF NOT EXISTS idx_api_tokens_user ON api_tokens(user_id);

CREATE TABLE IF NOT EXISTS settings (
    key TEXT PRIMARY KEY,
    value TEXT NOT NULL,
    updated_at INTEGER NOT NULL,
    updated_by INTEGER REFERENCES users(id) ON DELETE SET NULL
);
"""


class AuthDBError(Exception):
    """Base class for account-store errors."""


class DuplicateUserError(AuthDBError):
    """Raised when the username already exists."""


class LastAdminError(AuthDBError):
    """Raised when an operation would leave no active administrator."""


def _synchronized(method):
    """Serialize access to the single shared SQLite connection."""

    @functools.wraps(method)
    def wrapper(self, *args, **kwargs):
        with self._lock:
            return method(self, *args, **kwargs)

    return wrapper


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def _secure_sqlite_files(path: Path) -> None:
    for candidate in (path, Path(str(path) + "-wal"), Path(str(path) + "-shm")):
        try:
            os.chmod(candidate, 0o600)
        except OSError:
            continue


def _fallback_path() -> Path:
    data = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return Path(data) / "server-monitor" / "auth.db"


def _public_user(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": int(row["id"]),
        "username": row["username"],
        "display_name": row["display_name"],
        "role": row["role"],
        "is_active": bool(row["is_active"]),
        "is_system": bool(row["is_system"]),
        "must_change_password": bool(row["must_change_password"]),
        "created_at": int(row["created_at"]),
        "updated_at": int(row["updated_at"]),
        "last_login_at": (int(row["last_login_at"])
                          if row["last_login_at"] is not None else None),
    }


class AuthDB:
    """Thread-safe account/session/token/settings store."""

    def __init__(self, cfg: "Config", path: str | None = None) -> None:
        self.cfg = cfg
        self._lock = threading.RLock()
        self.conn: sqlite3.Connection | None = None
        self._last_purge = 0.0
        preferred = Path(os.path.expanduser(path or cfg.auth_db))
        self.path = ""
        self._open(preferred)
        self.purge_expired_sessions()
        self._last_purge = time.time()
        self.ensure_guest()
        warm_dummy_hash()

    # --------------------------------------------------------------- lifecycle
    def _open(self, preferred: Path) -> None:
        candidates = [preferred]
        fallback = _fallback_path()
        if preferred != fallback:
            candidates.append(fallback)
        last_error: Exception | None = None
        for candidate in candidates:
            try:
                if candidate.is_symlink():
                    raise OSError(f"refusing symlink: {candidate}")
                parent_existed = candidate.parent.exists()
                candidate.parent.mkdir(parents=True, exist_ok=True)
                if not parent_existed:
                    os.chmod(candidate.parent, 0o700)
                conn = sqlite3.connect(
                    str(candidate), check_same_thread=False, timeout=5
                )
                conn.row_factory = sqlite3.Row
                conn.execute("PRAGMA foreign_keys = ON")
                conn.execute("PRAGMA busy_timeout = 5000")
                try:
                    conn.execute("PRAGMA journal_mode = WAL")
                except sqlite3.Error:
                    pass
                self._migrate(conn)
                os.chmod(candidate, 0o600)
                _secure_sqlite_files(candidate)
                self.conn = conn
                self.path = str(candidate)
                log_system.info("auth database enabled at %s", self.path)
                if candidate != preferred:
                    log_system.warning(
                        "WARN auth database path %s not usable; using %s",
                        preferred, candidate,
                    )
                return
            except (OSError, sqlite3.Error) as exc:
                last_error = exc
                log_system.warning("auth database unavailable at %s: %s",
                                   candidate, exc)
        raise AuthDBError(
            f"cannot open auth database (last error: {last_error})"
        )

    def _migrate(self, conn: sqlite3.Connection) -> None:
        version = int(conn.execute("PRAGMA user_version").fetchone()[0])
        if version > SCHEMA_VERSION:
            raise AuthDBError(
                f"auth database schema {version} is newer than supported "
                f"{SCHEMA_VERSION}"
            )
        if version == 0:
            conn.executescript(_SCHEMA)
            conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION}")
            conn.commit()

    @property
    @_synchronized
    def enabled(self) -> bool:
        return self.conn is not None

    @_synchronized
    def close(self) -> None:
        if self.conn is not None:
            try:
                self.conn.close()
            finally:
                self.conn = None

    # ----------------------------------------------------------------- helpers
    def _conn(self) -> sqlite3.Connection:
        if self.conn is None:
            raise AuthDBError("auth database is closed")
        return self.conn

    def _one(self, query: str, params: Iterable[Any] = ()) -> sqlite3.Row | None:
        return self._conn().execute(query, tuple(params)).fetchone()

    def _all(self, query: str, params: Iterable[Any] = ()) -> list[sqlite3.Row]:
        return list(self._conn().execute(query, tuple(params)).fetchall())

    # -------------------------------------------------------------- guest user
    @_synchronized
    def ensure_guest(self) -> None:
        row = self._one("SELECT * FROM users WHERE username = ? COLLATE NOCASE",
                        (GUEST_USERNAME,))
        if row is not None:
            if row["role"] != "guest" or not row["is_system"]:
                raise AuthDBError(
                    f"username {GUEST_USERNAME!r} exists but is not the guest account"
                )
            return
        now = int(time.time())
        with self._conn():
            self._conn().execute(
                "INSERT INTO users(username, display_name, role, password_hash,"
                " password_changed_at, must_change_password, is_active, is_system,"
                " created_at, updated_at) VALUES (?,?,?,?,?,?,?,?,?,?)",
                (GUEST_USERNAME, GUEST_DISPLAY_NAME, "guest",
                 hash_password(GUEST_PASSWORD), now, 0, 1, 1, now, now),
            )
        log_system.info("guest demo account ensured")

    @_synchronized
    def guest_enabled(self) -> bool:
        row = self._one(
            "SELECT is_active FROM users WHERE role = 'guest' AND is_system = 1"
        )
        return bool(row and row["is_active"])

    # -------------------------------------------------------------------- users
    @_synchronized
    def has_admin(self) -> bool:
        row = self._one(
            "SELECT COUNT(*) AS n FROM users WHERE role = 'admin' AND is_active = 1"
        )
        return bool(row and row["n"] > 0)

    @_synchronized
    def get_user(self, user_id: int) -> dict[str, Any] | None:
        row = self._one("SELECT * FROM users WHERE id = ?", (int(user_id),))
        return _public_user(row) if row else None

    @_synchronized
    def get_user_row(self, user_id: int) -> sqlite3.Row | None:
        return self._one("SELECT * FROM users WHERE id = ?", (int(user_id),))

    @_synchronized
    def list_users(self) -> list[dict[str, Any]]:
        rows = self._all(
            "SELECT * FROM users ORDER BY is_system DESC, role, username COLLATE NOCASE"
        )
        return [_public_user(row) for row in rows]

    def _validate_display_name(self, value: str) -> str:
        display = (value or "").strip()
        if not display or len(display) > DISPLAY_NAME_MAX:
            raise ValueError(
                f"display name must be 1-{DISPLAY_NAME_MAX} characters"
            )
        if any(ord(char) < 32 for char in display):
            raise ValueError("display name contains control characters")
        return display

    @_synchronized
    def create_user(self, username: str, display_name: str, role: str,
                    password: str, *, must_change_password: bool = True,
                    is_active: bool = True) -> dict[str, Any]:
        username = validate_username(username)
        display = self._validate_display_name(display_name or username)
        if role not in {"admin", "viewer"}:
            raise ValueError("role must be admin or viewer")
        validate_password(password, username)
        now = int(time.time())
        try:
            with self._conn():
                cursor = self._conn().execute(
                    "INSERT INTO users(username, display_name, role,"
                    " password_hash, password_changed_at, must_change_password,"
                    " is_active, is_system, created_at, updated_at)"
                    " VALUES (?,?,?,?,?,?,?,0,?,?)",
                    (username, display, role, hash_password(password), now,
                     int(bool(must_change_password)), int(bool(is_active)),
                     now, now),
                )
        except sqlite3.IntegrityError as exc:
            raise DuplicateUserError(f"username {username!r} already exists") from exc
        row = self.get_user_row(int(cursor.lastrowid))
        assert row is not None
        log_system.info("AUDIT user_created id=%s username=%s role=%s",
                        row["id"], username, role)
        return _public_user(row)

    @_synchronized
    def update_user(self, user_id: int, *, display_name: str | None = None,
                    role: str | None = None, is_active: bool | None = None
                    ) -> dict[str, Any]:
        row = self.get_user_row(user_id)
        if row is None:
            raise KeyError("user not found")
        is_system = bool(row["is_system"])
        if is_system:
            if display_name is not None or role is not None:
                raise ValueError("the guest account role and name are fixed")
        if role is not None and role not in ROLES:
            raise ValueError("invalid role")
        if role == "guest" and not is_system:
            raise ValueError("guest is a reserved system role")
        if display_name is not None:
            display_name = self._validate_display_name(display_name)
        new_role = row["role"] if role is None else role
        new_active = bool(row["is_active"]) if is_active is None else bool(is_active)
        losing_admin = (
            row["role"] == "admin"
            and (new_role != "admin" or not new_active)
        )
        if losing_admin:
            other = self._one(
                "SELECT COUNT(*) AS n FROM users WHERE role = 'admin'"
                " AND is_active = 1 AND id != ?", (int(user_id),)
            )
            if not other or other["n"] == 0:
                raise LastAdminError("cannot remove the last active administrator")
        fields: list[str] = []
        params: list[Any] = []
        if display_name is not None:
            fields.append("display_name = ?")
            params.append(display_name)
        if role is not None:
            fields.append("role = ?")
            params.append(role)
        if is_active is not None:
            fields.append("is_active = ?")
            params.append(int(bool(is_active)))
        if fields:
            fields.append("updated_at = ?")
            params.append(int(time.time()))
            params.append(int(user_id))
            with self._conn():
                self._conn().execute(
                    f"UPDATE users SET {', '.join(fields)} WHERE id = ?", params
                )
            log_system.info(
                "AUDIT user_updated id=%s role=%s active=%s",
                user_id, new_role, new_active,
            )
            if role is not None or is_active is not None:
                self.revoke_user_tokens(user_id)
        updated = self.get_user_row(user_id)
        assert updated is not None
        return _public_user(updated)

    @_synchronized
    def set_password(self, user_id: int, password: str, *,
                     must_change_password: bool = False) -> None:
        row = self.get_user_row(user_id)
        if row is None:
            raise KeyError("user not found")
        if row["is_system"]:
            raise ValueError("the guest account password is fixed")
        validate_password(password, row["username"])
        now = int(time.time())
        with self._conn():
            self._conn().execute(
                "UPDATE users SET password_hash = ?, password_changed_at = ?,"
                " must_change_password = ?, updated_at = ? WHERE id = ?",
                (hash_password(password), now, int(bool(must_change_password)),
                 now, int(user_id)),
            )
        # A password change invalidates every derived credential for that user.
        self.revoke_user_tokens(user_id)
        log_system.info("AUDIT password_changed id=%s", user_id)

    @_synchronized
    def change_own_password(self, user_id: int, current_password: str,
                            new_password: str) -> None:
        row = self.get_user_row(user_id)
        if row is None:
            raise KeyError("user not found")
        if row["is_system"]:
            raise ValueError("the guest account password is fixed")
        ok, _ = verify_password(current_password or "", row["password_hash"])
        if not ok:
            raise PermissionError("current password is incorrect")
        validate_password(new_password, row["username"])
        self.set_password(user_id, new_password, must_change_password=False)

    @_synchronized
    def delete_user(self, user_id: int) -> None:
        row = self.get_user_row(user_id)
        if row is None:
            raise KeyError("user not found")
        if row["is_system"]:
            raise ValueError("the guest account cannot be deleted")
        if row["role"] == "admin" and row["is_active"]:
            other = self._one(
                "SELECT COUNT(*) AS n FROM users WHERE role = 'admin'"
                " AND is_active = 1 AND id != ?", (int(user_id),)
            )
            if not other or other["n"] == 0:
                raise LastAdminError("cannot delete the last active administrator")
        with self._conn():
            self._conn().execute("DELETE FROM users WHERE id = ?", (int(user_id),))
        log_system.info("AUDIT user_deleted id=%s", user_id)

    @_synchronized
    def verify_credentials(self, username: str, password: str
                           ) -> dict[str, Any] | None:
        """Verify a login.  Always spends KDF time to avoid user enumeration."""
        row = self._one("SELECT * FROM users WHERE username = ? COLLATE NOCASE",
                        ((username or "").strip(),))
        if row is None:
            dummy_verify(password)
            return None
        ok, needs_rehash = verify_password(password or "", row["password_hash"])
        if not ok:
            return None
        if not row["is_active"]:
            return None
        now = int(time.time())
        updates = ["last_login_at = ?"]
        params: list[Any] = [now]
        if needs_rehash:
            updates.append("password_hash = ?")
            params.append(hash_password(password))
        params.append(int(row["id"]))
        with self._conn():
            self._conn().execute(
                f"UPDATE users SET {', '.join(updates)} WHERE id = ?", params
            )
        updated = self.get_user_row(int(row["id"]))
        return _public_user(updated) if updated else None

    # ----------------------------------------------------------------- sessions
    @_synchronized
    def create_session(self, user_id: int, ttl_seconds: int, idle_seconds: int,
                       ip: str = "", user_agent: str = "") -> dict[str, Any]:
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        now = int(time.time())
        expires = now + max(60, int(ttl_seconds))
        if now - self._last_purge >= 3600:
            self.purge_expired_sessions()
            self._last_purge = now
        with self._conn():
            cursor = self._conn().execute(
                "INSERT INTO sessions(token_hash, user_id, csrf_token, created_at,"
                " last_seen_at, idle_seconds, expires_at, ip, user_agent)"
                " VALUES (?,?,?,?,?,?,?,?,?)",
                (_token_hash(token), int(user_id), csrf, now, now,
                 max(60, int(idle_seconds)), expires, ip, user_agent[:512]),
            )
        user = self.get_user(user_id)
        if user is None:
            raise KeyError("user not found")
        return {
            "token": token,
            "csrf_token": csrf,
            "session_id": int(cursor.lastrowid),
            "expires_at": expires,
            "user": user,
        }

    @_synchronized
    def get_session(self, token: str) -> dict[str, Any] | None:
        if not token:
            return None
        row = self._one(
            "SELECT s.*, u.username, u.display_name, u.role, u.is_active,"
            " u.must_change_password, u.is_system"
            " FROM sessions s JOIN users u ON u.id = s.user_id"
            " WHERE s.token_hash = ?", (_token_hash(token),)
        )
        if row is None:
            return None
        now = int(time.time())
        expired = now >= int(row["expires_at"])
        idle = now - int(row["last_seen_at"]) >= int(row["idle_seconds"])
        if expired or idle or not row["is_active"]:
            self.delete_session(token)
            return None
        if now - int(row["last_seen_at"]) >= 60:
            with self._conn():
                self._conn().execute(
                    "UPDATE sessions SET last_seen_at = ? WHERE id = ?",
                    (now, int(row["id"])),
                )
        return {
            "session_id": int(row["id"]),
            "user_id": int(row["user_id"]),
            "csrf_token": row["csrf_token"],
            "expires_at": int(row["expires_at"]),
            "user": {
                "id": int(row["user_id"]),
                "username": row["username"],
                "display_name": row["display_name"],
                "role": row["role"],
                "is_active": bool(row["is_active"]),
                "is_system": bool(row["is_system"]),
                "must_change_password": bool(row["must_change_password"]),
            },
        }

    @_synchronized
    def delete_session(self, token: str) -> None:
        if not token:
            return
        with self._conn():
            self._conn().execute("DELETE FROM sessions WHERE token_hash = ?",
                                 (_token_hash(token),))

    @_synchronized
    def delete_session_by_id(self, session_id: int) -> None:
        with self._conn():
            self._conn().execute("DELETE FROM sessions WHERE id = ?",
                                 (int(session_id),))

    @_synchronized
    def delete_user_sessions(self, user_id: int,
                             except_session_id: int | None = None) -> int:
        query = "DELETE FROM sessions WHERE user_id = ?"
        params: list[Any] = [int(user_id)]
        if except_session_id is not None:
            query += " AND id != ?"
            params.append(int(except_session_id))
        with self._conn():
            cursor = self._conn().execute(query, params)
        return max(0, cursor.rowcount)

    @_synchronized
    def purge_expired_sessions(self) -> int:
        now = int(time.time())
        with self._conn():
            cursor = self._conn().execute(
                "DELETE FROM sessions WHERE expires_at <= ?"
                " OR last_seen_at + idle_seconds <= ?", (now, now)
            )
        return max(0, cursor.rowcount)

    # -------------------------------------------------------------- API tokens
    @_synchronized
    def create_api_token(self, user_id: int, name: str,
                         expires_days: int | None = None
                         ) -> tuple[str, dict[str, Any]]:
        user = self.get_user(user_id)
        if user is None:
            raise KeyError("user not found")
        if not user["is_active"]:
            raise ValueError("cannot create a token for an inactive user")
        if user["role"] == "guest":
            raise ValueError("guest accounts cannot have API tokens")
        label = (name or "").strip()
        if not label or len(label) > API_TOKEN_NAME_MAX:
            raise ValueError(f"token name must be 1-{API_TOKEN_NAME_MAX} characters")
        if any(ord(char) < 32 for char in label):
            raise ValueError("token name contains control characters")
        if expires_days is not None:
            expires_days = int(expires_days)
            if not 1 <= expires_days <= 3650:
                raise ValueError("expiry must be between 1 and 3650 days")
        token = "sm_" + secrets.token_urlsafe(32)
        now = int(time.time())
        expires = now + expires_days * 86400 if expires_days else None
        with self._conn():
            cursor = self._conn().execute(
                "INSERT INTO api_tokens(user_id, name, token_hash, token_prefix,"
                " created_at, expires_at) VALUES (?,?,?,?,?,?)",
                (int(user_id), label, _token_hash(token), token[:11], now, expires),
            )
        log_system.info("AUDIT api_token_created id=%s user=%s name=%s",
                        cursor.lastrowid, user_id, label)
        return token, {
            "id": int(cursor.lastrowid),
            "user_id": int(user_id),
            "username": user["username"],
            "name": label,
            "prefix": token[:11],
            "created_at": now,
            "expires_at": expires,
        }

    @_synchronized
    def verify_api_token(self, token: str) -> dict[str, Any] | None:
        if not token or not token.startswith("sm_"):
            return None
        row = self._one(
            "SELECT t.*, u.username, u.display_name, u.role, u.is_active,"
            " u.must_change_password, u.is_system"
            " FROM api_tokens t JOIN users u ON u.id = t.user_id"
            " WHERE t.token_hash = ?", (_token_hash(token),)
        )
        if row is None or row["revoked_at"] is not None or not row["is_active"]:
            return None
        now = int(time.time())
        if row["expires_at"] is not None and now >= int(row["expires_at"]):
            return None
        if row["last_used_at"] is None or now - int(row["last_used_at"]) >= 60:
            with self._conn():
                self._conn().execute(
                    "UPDATE api_tokens SET last_used_at = ? WHERE id = ?",
                    (now, int(row["id"])),
                )
        return {
            "token_id": int(row["id"]),
            "user": {
                "id": int(row["user_id"]),
                "username": row["username"],
                "display_name": row["display_name"],
                "role": row["role"],
                "is_active": bool(row["is_active"]),
                "is_system": bool(row["is_system"]),
                "must_change_password": bool(row["must_change_password"]),
            },
        }

    @_synchronized
    def list_api_tokens(self) -> list[dict[str, Any]]:
        rows = self._all(
            "SELECT t.id, t.user_id, t.name, t.token_prefix, t.created_at,"
            " t.last_used_at, t.expires_at, t.revoked_at, u.username"
            " FROM api_tokens t JOIN users u ON u.id = t.user_id"
            " ORDER BY t.created_at DESC"
        )
        return [
            {
                "id": int(row["id"]),
                "user_id": int(row["user_id"]),
                "username": row["username"],
                "name": row["name"],
                "prefix": row["token_prefix"],
                "created_at": int(row["created_at"]),
                "last_used_at": (int(row["last_used_at"])
                                 if row["last_used_at"] is not None else None),
                "expires_at": (int(row["expires_at"])
                               if row["expires_at"] is not None else None),
                "revoked": row["revoked_at"] is not None,
            }
            for row in rows
        ]

    @_synchronized
    def revoke_user_tokens(self, user_id: int) -> int:
        """Revoke every live API token of a user (password/role changes)."""
        with self._conn():
            cursor = self._conn().execute(
                "UPDATE api_tokens SET revoked_at = ?"
                " WHERE user_id = ? AND revoked_at IS NULL",
                (int(time.time()), int(user_id)),
            )
        count = max(0, cursor.rowcount)
        if count:
            log_system.info("AUDIT api_tokens_revoked user=%s count=%s",
                            user_id, count)
        return count

    @_synchronized
    def revoke_api_token(self, token_id: int) -> None:
        with self._conn():
            cursor = self._conn().execute(
                "UPDATE api_tokens SET revoked_at = ? WHERE id = ? AND revoked_at IS NULL",
                (int(time.time()), int(token_id)),
            )
        if cursor.rowcount == 0:
            raise KeyError("token not found or already revoked")
        log_system.info("AUDIT api_token_revoked id=%s", token_id)

    # ----------------------------------------------------------------- settings
    @_synchronized
    def get_setting_overrides(self) -> dict[str, str]:
        rows = self._all("SELECT key, value FROM settings")
        return {row["key"]: row["value"] for row in rows}

    @_synchronized
    def replace_setting_overrides(self, set_values: dict[str, str],
                                  reset_keys: Iterable[str],
                                  actor_id: int | None = None) -> None:
        now = int(time.time())
        with self._conn():
            for key, value in set_values.items():
                self._conn().execute(
                    "INSERT INTO settings(key, value, updated_at, updated_by)"
                    " VALUES (?,?,?,?) ON CONFLICT(key) DO UPDATE SET"
                    " value = excluded.value, updated_at = excluded.updated_at,"
                    " updated_by = excluded.updated_by",
                    (key, value, now, actor_id),
                )
            for key in reset_keys:
                self._conn().execute("DELETE FROM settings WHERE key = ?", (key,))


__all__ = [
    "AuthDB", "AuthDBError", "DuplicateUserError", "LastAdminError",
    "GUEST_USERNAME", "GUEST_PASSWORD", "ROLES",
]
