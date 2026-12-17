"""Password hashing with scrypt from the standard library."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import threading

MIN_LENGTH = 12
_N, _R, _P = 2**16, 8, 1
# Each hash needs 64 MB; many sign-ins at once must not exhaust the memory.
_slots = threading.Semaphore(2)


def _derive(password: str, salt: bytes, n: int, r: int, p: int) -> bytes:
    with _slots:
        return hashlib.scrypt(password.encode(), salt=salt, n=n, r=r, p=p, maxmem=256 * n * r, dklen=32)


def hash_password(password: str) -> str:
    salt = secrets.token_bytes(16)
    parts = (base64.b64encode(x).decode() for x in (salt, _derive(password, salt, _N, _R, _P)))
    return "$".join(["scrypt", str(_N), str(_R), str(_P), *parts])


# Compared when the account does not exist, so that the answer takes equally long.
_NOBODY = hash_password(secrets.token_urlsafe())


def verify_password(password: str, stored: str | None) -> bool:
    _, n, r, p, salt, expected = (stored or _NOBODY).split("$")
    actual = _derive(password, base64.b64decode(salt), int(n), int(r), int(p))
    return hmac.compare_digest(actual, base64.b64decode(expected)) and stored is not None
