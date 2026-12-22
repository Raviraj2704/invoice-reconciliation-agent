"""Accounts, passwords and sign-in sessions for Ledger Gate.

Passwords are stored only as bcrypt hashes. A session is a signed cookie holding the user id
and the time it was issued. Every request re-checks the account in the database, so a
deactivated user loses access at once. Sessions end after SESSION_MAX_AGE seconds.

SESSION_SECRET (in .env) signs the cookies and is required when APP_ENV=production.
Generate one with:  python -c "import secrets; print(secrets.token_urlsafe(48))"
"""
import hashlib
import hmac
import os
import secrets
import time
from pathlib import Path

import bcrypt
from dotenv import load_dotenv
from sqlalchemy import text

load_dotenv(Path(__file__).parent / ".env")

ROLE_REVIEWER = "reviewer"  # can approve or reject invoices
ROLE_ADMIN = "admin"        # manages accounts only; cannot approve or reject
ROLES = (ROLE_REVIEWER, ROLE_ADMIN)

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_BYTES = 72  # bcrypt ignores anything beyond 72 bytes, so longer passwords are refused

SESSION_COOKIE = "ledger_gate_session"
SESSION_MAX_AGE = 8 * 60 * 60  # seconds; after this the user signs in again

_configured_secret = os.getenv("SESSION_SECRET")
if _configured_secret:
    SECRET = _configured_secret.encode("utf-8")
elif os.getenv("APP_ENV") == "production":
    raise RuntimeError("Set SESSION_SECRET in .env when APP_ENV=production")
else:
    SECRET = secrets.token_bytes(32)  # development only: sessions end when the server restarts

# Checked when a username does not exist, so an unknown account takes as long as a wrong password.
_DUMMY_HASH = bcrypt.hashpw(b"placeholder-never-matches", bcrypt.gensalt()).decode("ascii")


def hash_password(password):
    if len(password) < MIN_PASSWORD_LENGTH:
        raise ValueError(f"Password must be at least {MIN_PASSWORD_LENGTH} characters")
    if len(password.encode("utf-8")) > MAX_PASSWORD_BYTES:
        raise ValueError(f"Password must be at most {MAX_PASSWORD_BYTES} bytes")
    return bcrypt.hashpw(password.encode("utf-8"), bcrypt.gensalt()).decode("ascii")


def verify_password(password, password_hash):
    try:
        return bcrypt.checkpw(password.encode("utf-8"), password_hash.encode("ascii"))
    except ValueError:
        return False


def authenticate(session, username, password):
    """Return the account's details if the credentials are right and the account is active, else None."""
    username = (username or "").strip().lower()[:100]
    password = password or ""
    row = session.execute(
        text("SELECT id, username, full_name, role, is_active, password_hash "
             "FROM users WHERE username = :u"),
        {"u": username},
    ).mappings().first()
    if row is None:
        verify_password(password, _DUMMY_HASH)
        return None
    if not verify_password(password, row["password_hash"]) or not row["is_active"]:
        return None
    return {"id": row["id"], "username": row["username"],
            "full_name": row["full_name"], "role": row["role"]}


def load_user(session, user_id):
    """Return the active account with this id, or None if it is missing or deactivated."""
    row = session.execute(
        text("SELECT id, username, full_name, role, is_active FROM users WHERE id = :id"),
        {"id": user_id},
    ).mappings().first()
    if row is None or not row["is_active"]:
        return None
    return {"id": row["id"], "username": row["username"],
            "full_name": row["full_name"], "role": row["role"]}


def _sign(body):
    return hmac.new(SECRET, body.encode("utf-8"), hashlib.sha256).hexdigest()


def make_token(user_id, now=None):
    """Build a signed session token: user id, issue time, signature."""
    issued = int(now if now is not None else time.time())
    body = f"{int(user_id)}.{issued}"
    return f"{body}.{_sign(body)}"


def read_token(token, now=None):
    """Return the user id in a valid, unexpired session token, or None."""
    if not token:
        return None
    parts = token.split(".")
    if len(parts) != 3:
        return None
    user_part, issued_part, signature = parts
    if not (user_part.isdigit() and issued_part.isdigit()):
        return None
    expected = _sign(f"{user_part}.{issued_part}")
    if not hmac.compare_digest(signature.encode("ascii", "ignore"), expected.encode("ascii")):
        return None
    current = int(now if now is not None else time.time())
    if current - int(issued_part) > SESSION_MAX_AGE:
        return None
    return int(user_part)