"""Password hashing (scrypt), opaque SHA-256 Bearer tokens, and Origin checks."""

from __future__ import annotations

import hashlib
import hmac
import secrets


def hash_password(password: str, salt: bytes | None = None) -> str:
    """Hash a password with stdlib scrypt and return 'scrypt$salt_hex$hash_hex'."""
    if not password or len(password) < 6:
        raise ValueError("Password must be at least 6 characters long.")
    raw_salt = salt if salt is not None else secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=raw_salt, n=2**14, r=8, p=1, dklen=32)
    return f"scrypt${raw_salt.hex()}${derived.hex()}"


def verify_password(password: str, stored_hash: str) -> bool:
    """Constant-time verification against a stored scrypt hash."""
    parts = stored_hash.split("$")
    if len(parts) != 3 or parts[0] != "scrypt":
        return False
    _, salt_hex, expected_hex = parts
    try:
        raw_salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(expected_hex)
    except ValueError:
        return False
    derived = hashlib.scrypt(password.encode("utf-8"), salt=raw_salt, n=2**14, r=8, p=1, dklen=len(expected))
    return hmac.compare_digest(derived, expected)


def generate_bearer_token() -> tuple[str, str]:
    """Return (plaintext_opaque_token, sha256_hex_hash)."""
    token = f"twg_{secrets.token_urlsafe(32)}"
    return token, hash_token(token)


def hash_token(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def extract_bearer_token(authorization_header: str | None) -> str | None:
    if not authorization_header:
        return None
    parts = authorization_header.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer":
        return None
    token = parts[1].strip()
    return token or None


def is_origin_allowed(origin: str | None, allowed_origins: tuple[str, ...]) -> bool:
    """Allow requests with no Origin header (CLI/eval clients) or exact allowed origins."""
    if origin is None or not origin.strip():
        return True
    normalized = origin.strip().rstrip("/").lower()
    if normalized == "null":
        return False
    return normalized in {o.rstrip("/").lower() for o in allowed_origins}
