"""Password hashing and short lived signed session tokens."""
from __future__ import annotations

import base64
import hashlib
import hmac
import os
import secrets
import time

PBKDF2_ROUNDS = 310_000
TOKEN_TTL_SECONDS = 8 * 60 * 60


def _b64(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).decode("ascii").rstrip("=")


def _unb64(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PBKDF2_ROUNDS)
    return f"pbkdf2_sha256${PBKDF2_ROUNDS}${_b64(salt)}${_b64(digest)}"


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, rounds, salt, expected = encoded.split("$", 3)
        if algorithm != "pbkdf2_sha256":
            return False
        candidate = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), _unb64(salt), int(rounds))
        return hmac.compare_digest(candidate, _unb64(expected))
    except (ValueError, TypeError):
        return False


def _secret() -> bytes:
    configured = os.getenv("APP_SECRET_KEY")
    if configured:
        return configured.encode("utf-8")
    # Development-only fallback; setting APP_SECRET_KEY keeps sessions valid across restarts.
    return _process_secret


_process_secret = secrets.token_bytes(32)


def create_token(user_id: int) -> str:
    payload = f"{user_id}:{int(time.time()) + TOKEN_TTL_SECONDS}:{secrets.token_urlsafe(12)}".encode("utf-8")
    body = _b64(payload)
    signature = _b64(hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest())
    return f"{body}.{signature}"


def read_token(token: str) -> int | None:
    try:
        body, signature = token.split(".", 1)
        expected = _b64(hmac.new(_secret(), body.encode("ascii"), hashlib.sha256).digest())
        if not hmac.compare_digest(signature, expected):
            return None
        user_id, expires, _nonce = _unb64(body).decode("utf-8").split(":", 2)
        if int(expires) <= int(time.time()):
            return None
        return int(user_id)
    except (ValueError, TypeError, UnicodeDecodeError):
        return None


def token_digest(token: str) -> str:
    return hashlib.sha256(token.encode("utf-8")).hexdigest()
