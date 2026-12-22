"""Password hashing and roles. Passwords are stored only as bcrypt hashes."""
import bcrypt

ROLE_REVIEWER = "reviewer"   # can approve or reject invoices
ROLE_ADMIN = "admin"         # manages accounts only; cannot approve or reject
ROLES = (ROLE_REVIEWER, ROLE_ADMIN)

MIN_PASSWORD_LENGTH = 12
MAX_PASSWORD_BYTES = 72  # bcrypt ignores anything beyond 72 bytes, so we refuse longer passwords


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