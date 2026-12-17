"""Time-based one-time passwords (RFC 6238) for analyst multi-factor sign-in.

Implemented with the standard library only, so there is no hard dependency on a
third-party TOTP package: ``hmac`` + ``base32`` are all that is required. The
secret is a base32 string compatible with any authenticator app (Google
Authenticator, 1Password, Aegis, …), and the provisioning URI uses the standard
``otpauth://totp/`` scheme so enrolment works by scanning a QR code.

This module performs *authentication factor verification only*. It stores no
biometric data and identifies no person.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

DEFAULT_DIGITS = 6
DEFAULT_STEP = 30
DEFAULT_WINDOW = 1  # accept the previous and next step to tolerate clock drift


def generate_secret(byte_length: int = 20) -> str:
    """A fresh base32 secret (no padding), the conventional TOTP length."""
    return base64.b32encode(secrets.token_bytes(byte_length)).decode("ascii").rstrip("=")


def _key(secret: str) -> bytes:
    normalised = secret.strip().replace(" ", "").upper()
    padding = "=" * (-len(normalised) % 8)
    return base64.b32decode(normalised + padding, casefold=True)


def _hotp(secret: str, counter: int, digits: int) -> str:
    digest = hmac.new(_key(secret), struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    truncated = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return f"{truncated % (10 ** digits):0{digits}d}"


def now_code(secret: str, *, at: float | None = None, digits: int = DEFAULT_DIGITS,
             step: int = DEFAULT_STEP) -> str:
    counter = int((at if at is not None else time.time()) // step)
    return _hotp(secret, counter, digits)


def matched_step(secret: str, code: str, *, at: float | None = None, window: int = DEFAULT_WINDOW,
                 digits: int = DEFAULT_DIGITS, step: int = DEFAULT_STEP) -> int | None:
    """Return the counter (time-step) a code actually matches, or None.

    Exposing the matched step lets a caller refuse a replay of a specific code
    while still accepting a genuinely new code from an adjacent step.
    """
    if not secret or not code:
        return None
    candidate = code.strip().replace(" ", "")
    if not candidate.isdigit() or len(candidate) != digits:
        return None
    counter = int((at if at is not None else time.time()) // step)
    for offset in range(-window, window + 1):
        if hmac.compare_digest(_hotp(secret, counter + offset, digits), candidate):
            return counter + offset
    return None


def verify(secret: str, code: str, *, at: float | None = None, window: int = DEFAULT_WINDOW,
           digits: int = DEFAULT_DIGITS, step: int = DEFAULT_STEP) -> bool:
    """True when ``code`` matches the current step (or within ±``window`` steps)."""
    return matched_step(secret, code, at=at, window=window, digits=digits, step=step) is not None


def provisioning_uri(secret: str, account: str, issuer: str = "KAUTILYA",
                     digits: int = DEFAULT_DIGITS, step: int = DEFAULT_STEP) -> str:
    """The ``otpauth://`` URI an authenticator app imports (rendered as a QR code)."""
    label = quote(f"{issuer}:{account}", safe="")
    params = f"secret={secret}&issuer={quote(issuer)}&algorithm=SHA1&digits={digits}&period={step}"
    return f"otpauth://totp/{label}?{params}"
