from __future__ import annotations

import os
import sqlite3
import time

import pytest

from authdb import (
    AuthDB, AuthDBError, DuplicateUserError, GUEST_PASSWORD, GUEST_USERNAME,
    LastAdminError, SCHEMA_VERSION,
)
from config import Config


def test_database_permissions(tmp_config):
    db = AuthDB(tmp_config)
    mode = os.stat(db.path).st_mode & 0o777
    assert mode == 0o600
    db.close()


def test_schema_version(tmp_config):
    db = AuthDB(tmp_config)
    version = db.conn.execute("PRAGMA user_version").fetchone()[0]
    assert version == SCHEMA_VERSION
    db.close()


def test_newer_schema_is_rejected(tmp_path):
    path = tmp_path / "auth.db"
    conn = sqlite3.connect(path)
    conn.execute(f"PRAGMA user_version = {SCHEMA_VERSION + 1}")
    conn.commit()
    conn.close()
    with pytest.raises(AuthDBError):
        AuthDB(Config(auth_db=str(path)))


def test_duplicate_usernames_are_case_insensitive(authdb):
    authdb.create_user("Alice", "Alice", "viewer", "Alice-Password-123")
    with pytest.raises(DuplicateUserError):
        authdb.create_user("alice", "Other", "viewer", "Other-Password-123")


def test_invalid_users_are_rejected(authdb):
    with pytest.raises(ValueError):
        authdb.create_user("x", "Too short", "viewer", "Viewer-Password-123")
    with pytest.raises(ValueError):
        authdb.create_user("bob", "Bob", "guest", "Viewer-Password-123")
    with pytest.raises(ValueError):
        authdb.create_user("bob", "Bob", "viewer", "short")


def test_update_user_and_last_admin(authdb, admin_user):
    updated = authdb.update_user(admin_user["id"], display_name="Root")
    assert updated["display_name"] == "Root"
    with pytest.raises(LastAdminError):
        authdb.update_user(admin_user["id"], role="viewer")
    authdb.create_user("second", "Second", "admin", "Second-Password-123")
    authdb.update_user(admin_user["id"], role="viewer")


def test_disable_user_revokes_sessions_and_tokens(authdb, viewer_user):
    session = authdb.create_session(viewer_user["id"], 3600, 600)
    token, _ = authdb.create_api_token(viewer_user["id"], "cli")
    authdb.update_user(viewer_user["id"], is_active=False)
    assert authdb.get_session(session["token"]) is None
    assert authdb.verify_api_token(token) is None
    assert authdb.verify_credentials("viewer", "Viewer-Password-123") is None


def test_password_policy_applies_to_set_password(authdb, viewer_user):
    with pytest.raises(ValueError):
        authdb.set_password(viewer_user["id"], "short")
    authdb.set_password(viewer_user["id"], "New-Viewer-Password-123")
    assert authdb.verify_credentials("viewer", "New-Viewer-Password-123")


def test_password_change_revokes_api_tokens(authdb, viewer_user):
    token, metadata = authdb.create_api_token(viewer_user["id"], "automation")
    authdb.set_password(viewer_user["id"], "New-Viewer-Password-123")
    assert authdb.verify_api_token(token) is None
    revoked = next(t for t in authdb.list_api_tokens() if t["id"] == metadata["id"])
    assert revoked["revoked"] is True


def test_role_change_revokes_api_tokens(authdb, viewer_user, admin_user):
    token, metadata = authdb.create_api_token(viewer_user["id"], "automation")
    authdb.update_user(viewer_user["id"], role="admin")
    assert authdb.verify_api_token(token) is None
    revoked = next(t for t in authdb.list_api_tokens() if t["id"] == metadata["id"])
    assert revoked["revoked"] is True


def test_own_password_change_requires_current(authdb, viewer_user):
    with pytest.raises(PermissionError):
        authdb.change_own_password(viewer_user["id"], "wrong", "New-Password-123")
    authdb.change_own_password(
        viewer_user["id"], "Viewer-Password-123", "New-Password-123"
    )
    assert authdb.verify_credentials("viewer", "New-Password-123")


def test_guest_is_protected(authdb):
    guest = next(user for user in authdb.list_users() if user["role"] == "guest")
    for call in (
        lambda: authdb.delete_user(guest["id"]),
        lambda: authdb.set_password(guest["id"], "Guest-Password-123"),
        lambda: authdb.update_user(guest["id"], role="viewer"),
        lambda: authdb.create_api_token(guest["id"], "nope"),
    ):
        with pytest.raises(ValueError):
            call()


def test_guest_can_be_disabled(authdb):
    guest = next(user for user in authdb.list_users() if user["role"] == "guest")
    authdb.update_user(guest["id"], is_active=False)
    assert authdb.guest_enabled() is False
    assert authdb.verify_credentials(GUEST_USERNAME, GUEST_PASSWORD) is None


def test_session_expiry_absolute(authdb, viewer_user):
    session = authdb.create_session(viewer_user["id"], 60, 60)
    authdb.conn.execute(
        "UPDATE sessions SET expires_at = ? WHERE id = ?",
        (int(time.time()) - 1, session["session_id"]),
    )
    authdb.conn.commit()
    assert authdb.get_session(session["token"]) is None
    assert authdb.purge_expired_sessions() == 0


def test_session_idle_expiry(authdb, viewer_user):
    session = authdb.create_session(viewer_user["id"], 3600, 60)
    authdb.conn.execute(
        "UPDATE sessions SET last_seen_at = ? WHERE id = ?",
        (int(time.time()) - 61, session["session_id"]),
    )
    authdb.conn.commit()
    assert authdb.get_session(session["token"]) is None


def test_api_token_expiry_and_revocation(authdb, admin_user):
    token, metadata = authdb.create_api_token(admin_user["id"], "ci")
    assert authdb.verify_api_token(token) is not None
    authdb.conn.execute(
        "UPDATE api_tokens SET expires_at = ? WHERE id = ?",
        (int(time.time()) - 1, metadata["id"]),
    )
    authdb.conn.commit()
    assert authdb.verify_api_token(token) is None
    authdb.revoke_api_token(metadata["id"])
    assert authdb.verify_api_token(token) is None
    with pytest.raises(KeyError):
        authdb.revoke_api_token(metadata["id"])


def test_api_token_validation(authdb, admin_user):
    with pytest.raises(ValueError):
        authdb.create_api_token(admin_user["id"], "")
    with pytest.raises(ValueError):
        authdb.create_api_token(admin_user["id"], "name\nforged", 7)
    with pytest.raises(ValueError):
        authdb.create_api_token(admin_user["id"], "name", 0)
    token, metadata = authdb.create_api_token(admin_user["id"], "name", 7)
    assert metadata["expires_at"] > metadata["created_at"]
    assert authdb.verify_api_token("not-a-token") is None


def test_empty_password_timing_parity(authdb, viewer_user, monkeypatch):
    import passwords
    passwords.dummy_verify("warm")
    calls = []
    real_scrypt = passwords.hashlib.scrypt

    def spy(*args, **kwargs):
        calls.append(1)
        return real_scrypt(*args, **kwargs)

    monkeypatch.setattr(passwords.hashlib, "scrypt", spy)
    assert authdb.verify_credentials("viewer", "") is None
    assert len(calls) == 1
    calls.clear()
    assert authdb.verify_credentials("missing", "") is None
    assert len(calls) == 1


def test_settings_overrides_roundtrip(authdb, admin_user):
    authdb.replace_setting_overrides(
        {"threshold_warn": "70"}, ["old"], admin_user["id"]
    )
    assert authdb.get_setting_overrides() == {"threshold_warn": "70"}
    authdb.replace_setting_overrides({}, ["threshold_warn"])
    assert authdb.get_setting_overrides() == {}


def test_delete_user_removes_sessions(authdb):
    user = authdb.create_user("temp", "Temp", "viewer", "Temp-Password-123")
    session = authdb.create_session(user["id"], 3600, 600)
    token, _ = authdb.create_api_token(user["id"], "temp")
    authdb.delete_user(user["id"])
    assert authdb.get_session(session["token"]) is None
    assert authdb.verify_api_token(token) is None
