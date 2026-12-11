from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import time
import uuid


class AuthTokenSecretUnavailable(RuntimeError):
    """Raised when token signing cannot use a sufficiently long secret."""


def auth_token_secret() -> str:
    secret = os.getenv("AUTH_TOKEN_SECRET", "")
    if len(secret) < 32:
        raise AuthTokenSecretUnavailable("AUTH_TOKEN_SECRET must contain at least 32 characters")
    return secret


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    derived = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return "scrypt$16384$8$1$%s$%s" % (
        base64.urlsafe_b64encode(salt).decode(),
        base64.urlsafe_b64encode(derived).decode(),
    )


def verify_password(password: str, encoded: str) -> bool:
    try:
        algorithm, n, r, p, salt_text, digest_text = encoded.split("$")
        if algorithm != "scrypt":
            return False
        salt = base64.urlsafe_b64decode(salt_text)
        expected = base64.urlsafe_b64decode(digest_text)
        actual = hashlib.scrypt(password.encode("utf-8"), salt=salt,
                                n=int(n), r=int(r), p=int(p), dklen=len(expected))
        return hmac.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


def issue_token(user_id: str, email: str) -> str:
    secret = auth_token_secret()
    payload = json.dumps({"sub": user_id, "email": email,
                          "exp": int(time.time()) + 60 * 60 * 24},
                         separators=(",", ":")).encode()
    body = base64.urlsafe_b64encode(payload).decode().rstrip("=")
    signature = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
    return body + "." + base64.urlsafe_b64encode(signature).decode().rstrip("=")


def verify_token(token: str) -> dict | None:
    try:
        secret = auth_token_secret()
    except AuthTokenSecretUnavailable:
        return None
    try:
        body, signature_text = token.split(".", 1)
        signature = base64.urlsafe_b64decode(signature_text + "=" * (-len(signature_text) % 4))
        expected = hmac.new(secret.encode(), body.encode(), hashlib.sha256).digest()
        if not hmac.compare_digest(signature, expected):
            return None
        payload = json.loads(base64.urlsafe_b64decode(body + "=" * (-len(body) % 4)))
        if payload["exp"] <= int(time.time()):
            return None
        uuid.UUID(payload["sub"])
        return payload
    except (ValueError, KeyError, TypeError, json.JSONDecodeError):
        return None
