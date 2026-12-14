"""Password hashing and policy for local accounts.

Passwords are never stored in clear text.  The default KDF is ``scrypt`` from
the Python standard library, with a per-password random salt and a versioned
text format so the parameters can be raised later without breaking existing
accounts::

    scrypt$N=32768,r=8,p=1$<salt_b64>$<hash_b64>

The module also hosts the small password policy used by the CLI and the admin
API.  The public guest account is intentionally the only exception.
"""
from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import os
import re
import secrets
import threading

SCRYPT_N = 2 ** 15
SCRYPT_R = 8
SCRYPT_P = 1
SCRYPT_DKLEN = 32
SALT_BYTES = 16

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_LENGTH = 256

_PREFIX = "scrypt"
_PARAMS_RE = re.compile(r"^N=(\d+),r=(\d+),p=(\d+)$")
_USERNAME_RE = re.compile(r"^[A-Za-z0-9._-]{3,32}$")

# Small offline denylist: this is not a replacement for a probabilistic
# strength meter, but it blocks the most common lazy choices.
_COMMON_PASSWORDS = frozenset({
    "123456789012", "password1234", "passwordpassword", "qwertyuiop12",
    "administrator", "letmein12345", "welcome12345", "iloveyou1234",
    "servermonitor", "monitor12345", "adminadmin12", "changeme1234",
    "contraseña12", "contrasena12", "invitado1234",
})

_dummy_lock = threading.Lock()
_dummy_hash: str | None = None


def _scrypt_maxmem(n: int, r: int, p: int) -> int:
    """Return the memory budget scrypt needs for these parameters.

    OpenSSL defaults to a hard 32 MiB cap, which is *exactly* the working set
    of the production parameters (``N=32768, r=8``), so ``hashlib.scrypt``
    fails with "memory limit exceeded" unless the budget is passed
    explicitly.  Ask for the buffer plus a small overhead.
    """
    working_set = 128 * r * (n + p)
    return working_set + 1024 * 1024


def _b64encode(value: bytes) -> str:
    return base64.b64encode(value).decode("ascii")


def _b64decode(value: str) -> bytes:
    return base64.b64decode(value.encode("ascii"), validate=True)


def hash_password(password: str, *, n: int | None = None) -> str:
    """Return a versioned scrypt hash for ``password``.

    ``n`` exists so tests can use a cheap cost factor; production callers must
    leave it at ``None`` so :data:`SCRYPT_N` is used.
    """
    if not isinstance(password, str) or not password:
        raise ValueError("password must be a non-empty string")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError("password is too long")
    params_n = SCRYPT_N if n is None else int(n)
    if params_n < 2 ** 10 or params_n & (params_n - 1):
        raise ValueError("scrypt N must be a power of two >= 1024")
    salt = secrets.token_bytes(SALT_BYTES)
    derived = hashlib.scrypt(
        password.encode("utf-8"),
        salt=salt,
        n=params_n,
        r=SCRYPT_R,
        p=SCRYPT_P,
        dklen=SCRYPT_DKLEN,
        maxmem=_scrypt_maxmem(params_n, SCRYPT_R, SCRYPT_P),
    )
    return f"{_PREFIX}$N={params_n},r={SCRYPT_R},p={SCRYPT_P}${_b64encode(salt)}${_b64encode(derived)}"


def parse_hash(stored: str) -> tuple[int, int, int, bytes, bytes] | None:
    """Parse a stored hash; return ``None`` for anything malformed."""
    if not isinstance(stored, str):
        return None
    parts = stored.split("$")
    if len(parts) != 4 or parts[0] != _PREFIX:
        return None
    match = _PARAMS_RE.match(parts[1])
    if not match:
        return None
    try:
        n, r, p = (int(value) for value in match.groups())
        salt = _b64decode(parts[2])
        digest = _b64decode(parts[3])
    except (ValueError, binascii.Error):
        return None
    if n < 2 ** 10 or n & (n - 1) or r < 1 or p < 1 or not salt or not digest:
        return None
    return n, r, p, salt, digest


def verify_password(password: str, stored: str) -> tuple[bool, bool]:
    """Verify ``password`` and report whether the hash should be upgraded.

    The second element is ``True`` when the stored parameters are weaker than
    the current defaults, or when the hash format is older.
    """
    if not isinstance(password, str):
        return False, False
    parsed = parse_hash(stored)
    if parsed is None:
        return False, False
    n, r, p, salt, expected = parsed
    try:
        candidate = hashlib.scrypt(
            password.encode("utf-8"),
            salt=salt,
            n=n,
            r=r,
            p=p,
            dklen=len(expected),
            maxmem=_scrypt_maxmem(n, r, p),
        )
    except (ValueError, MemoryError, OverflowError):
        return False, False
    ok = hmac.compare_digest(candidate, expected)
    needs_rehash = ok and (n < SCRYPT_N or r < SCRYPT_R or p < SCRYPT_P)
    return ok, needs_rehash


def warm_dummy_hash() -> None:
    """Build the dummy hash once so the first unknown login is not slower."""
    global _dummy_hash
    if _dummy_hash is None:
        with _dummy_lock:
            if _dummy_hash is None:
                _dummy_hash = hash_password(
                    "dummy-password-that-is-never-valid", n=SCRYPT_N
                )


def dummy_verify(password: str) -> None:
    """Spend the same time as a real verification for unknown usernames."""
    warm_dummy_hash()
    assert _dummy_hash is not None
    verify_password(password if isinstance(password, str) else "", _dummy_hash)


def validate_username(username: str) -> str:
    value = (username or "").strip()
    if not _USERNAME_RE.match(value):
        raise ValueError(
            "username must be 3-32 characters using letters, digits, '.', '_' or '-'"
        )
    return value


def validate_password(password: str, username: str = "") -> str:
    """Validate a new password, raising ``ValueError`` with a readable reason."""
    if not isinstance(password, str):
        raise ValueError("password must be a string")
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password) > MAX_PASSWORD_LENGTH:
        raise ValueError(f"password must be at most {MAX_PASSWORD_LENGTH} characters")
    if password.strip() != password:
        raise ValueError("password cannot start or end with whitespace")
    if username and password.lower() == username.lower():
        raise ValueError("password cannot be the username")
    if password.lower() in _COMMON_PASSWORDS:
        raise ValueError("password is too common")
    if len(set(password)) < 3:
        raise ValueError("password needs at least three distinct characters")
    return password


def generate_password(length: int = 24) -> str:
    """Generate a strong URL-safe password (useful for automation/tests)."""
    if length < MIN_PASSWORD_LENGTH:
        raise ValueError("generated password would be too short")
    return secrets.token_urlsafe(length)[:length]


__all__ = [
    "hash_password", "verify_password", "dummy_verify", "warm_dummy_hash",
    "validate_username", "validate_password", "generate_password",
    "parse_hash", "MIN_PASSWORD_LENGTH", "MAX_PASSWORD_LENGTH", "SCRYPT_N",
]
