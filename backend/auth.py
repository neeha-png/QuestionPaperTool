"""
Password hashing + session helpers for real auth (Phase 1b).

Session cookies, not JWT -- simpler to reason about and trivially revocable (delete the
row = instant logout) for a single-process/SQLite deployment. Passwords hashed with
stdlib hashlib.scrypt (no new dependency). No `Secure` cookie flag yet, since this
serves over plain http://localhost -- flip it on in app.py's Set-Cookie call the moment
this is ever hosted over HTTPS; serving a login cookie over plain HTTP to the public
internet is a real credential-theft risk, not a style choice.
"""

import hashlib
import os
import secrets
from datetime import datetime, timedelta, timezone

SESSION_COOKIE = "session"
SESSION_DAYS = 30
_SCRYPT_PARAMS = dict(n=2**14, r=8, p=1, dklen=64)


def hash_password(password: str) -> str:
    salt = os.urandom(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, **_SCRYPT_PARAMS)
    return f"{salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str) -> bool:
    try:
        salt_hex, digest_hex = stored.split("$", 1)
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
    except ValueError:
        return False
    actual = hashlib.scrypt(password.encode("utf-8"), salt=salt, **_SCRYPT_PARAMS)
    return secrets.compare_digest(actual, expected)


def new_session_token() -> str:
    return secrets.token_hex(32)


def session_expiry_iso() -> str:
    return (datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).isoformat()


def now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def new_join_code() -> str:
    return secrets.token_hex(4).upper()


def get_current_user(conn, request):
    """Looks up the user for this request's session cookie, if any. Returns the
    sqlite3.Row for `users`, or None -- never raises, since some routes (upload) allow
    both guests and logged-in users. Also prunes the session row if it's expired."""
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    row = conn.execute(
        "SELECT sessions.expires_at, users.* FROM sessions "
        "JOIN users ON users.id = sessions.user_id WHERE sessions.token = ?",
        (token,),
    ).fetchone()
    if row is None:
        return None
    if row["expires_at"] < now_iso():
        conn.execute("DELETE FROM sessions WHERE token = ?", (token,))
        conn.commit()
        return None
    return row
