"""Logins. CLIPDESK_USERS="anna:<hash>,ben:<hash>"; make a hash with scripts/hash_password.py."""
import hashlib
import hmac
import os
import secrets


def hash_password(password: str, salt: str | None = None) -> str:
    salt = salt or secrets.token_hex(8)
    return f"{salt}${hashlib.pbkdf2_hmac('sha256', password.encode(), salt.encode(), 600_000).hex()}"


def users() -> dict[str, str]:
    pairs = (item.strip().split(":", 1) for item in os.environ.get("CLIPDESK_USERS", "").split(",") if ":" in item)
    return dict(pairs)


def check(name: str, password: str) -> bool:
    stored = users().get(name, "")
    if "$" not in stored:
        return False
    return hmac.compare_digest(hash_password(password, stored.split("$", 1)[0]), stored)
