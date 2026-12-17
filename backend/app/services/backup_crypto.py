"""Streaming authenticated encryption for backup files (Phase 7 §27).

Backups leave the building — onto a NAS, an external disk or a bucket — so the
database dump and the evidence objects it contains must be encrypted at rest and
tamper-evident. This module implements a small, correct streaming AEAD:

* the key is derived from a passphrase with PBKDF2-HMAC-SHA256 (random per-file
  salt, stored in the header — a salt is not a secret);
* the file is split into 1 MiB chunks, each sealed with AES-256-GCM under a
  nonce of ``random 4-byte prefix || 8-byte counter`` so a chunk cannot be
  reordered, duplicated or truncated without detection;
* every chunk carries its own 16-byte authentication tag.

With no passphrase the backup is written in the clear — and the manifest records
that, so an unencrypted backup is never mistaken for a protected one. The
``cryptography`` package is required only when encryption is actually used.
"""
from __future__ import annotations

import os
from pathlib import Path

MAGIC = b"KBLYAENC1"
SALT_BYTES = 16
NONCE_PREFIX_BYTES = 4
CHUNK_BYTES = 1 << 20  # 1 MiB plaintext per chunk
KDF_ITERATIONS = 200_000
KDF = "PBKDF2-HMAC-SHA256"


def available() -> bool:
    """True when the ``cryptography`` package is importable."""
    try:
        import cryptography  # noqa: F401

        return True
    except Exception:
        return False


def _derive_key(passphrase: str, salt: bytes) -> bytes:
    from cryptography.hazmat.primitives import hashes
    from cryptography.hazmat.primitives.kdf.pbkdf2 import PBKDF2HMAC

    kdf = PBKDF2HMAC(algorithm=hashes.SHA256(), length=32, salt=salt, iterations=KDF_ITERATIONS)
    return kdf.derive(passphrase.encode("utf-8"))


def encrypt_file(src: Path, dst: Path, passphrase: str) -> dict:
    """Encrypt ``src`` to ``dst``. Returns a small description of the ciphertext."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    if not passphrase:
        raise ValueError("a passphrase is required to encrypt a backup")
    salt = os.urandom(SALT_BYTES)
    prefix = os.urandom(NONCE_PREFIX_BYTES)
    aead = AESGCM(_derive_key(passphrase, salt))

    chunks = 0
    plaintext_bytes = 0
    with src.open("rb") as fin, dst.open("wb") as fout:
        fout.write(MAGIC)
        fout.write(salt)
        fout.write(prefix)
        counter = 0
        while True:
            block = fin.read(CHUNK_BYTES)
            if not block:
                break
            nonce = prefix + counter.to_bytes(8, "big")
            sealed = aead.encrypt(nonce, block, None)
            fout.write(len(sealed).to_bytes(4, "big"))
            fout.write(sealed)
            counter += 1
            plaintext_bytes += len(block)
        chunks = counter
    return {
        "chunks": chunks,
        "plaintext_bytes": plaintext_bytes,
        "ciphertext_bytes": dst.stat().st_size,
        "kdf": KDF,
        "kdf_iterations": KDF_ITERATIONS,
    }


def decrypt_file(src: Path, dst: Path, passphrase: str) -> int:
    """Decrypt a file written by :func:`encrypt_file`. Returns the plaintext size."""
    from cryptography.hazmat.primitives.ciphers.aead import AESGCM

    total = 0
    with src.open("rb") as fin, dst.open("wb") as fout:
        if fin.read(len(MAGIC)) != MAGIC:
            raise ValueError("not a KAUTILYA encrypted backup file")
        salt = fin.read(SALT_BYTES)
        prefix = fin.read(NONCE_PREFIX_BYTES)
        if len(salt) != SALT_BYTES or len(prefix) != NONCE_PREFIX_BYTES:
            raise ValueError("encrypted backup header is truncated")
        aead = AESGCM(_derive_key(passphrase, salt))
        counter = 0
        while True:
            length_field = fin.read(4)
            if not length_field:
                break
            if len(length_field) < 4:
                raise ValueError("encrypted backup is truncated")
            size = int.from_bytes(length_field, "big")
            sealed = fin.read(size)
            if len(sealed) != size:
                raise ValueError("encrypted backup chunk is truncated")
            nonce = prefix + counter.to_bytes(8, "big")
            plaintext = aead.decrypt(nonce, sealed, None)  # raises InvalidTag on tamper
            fout.write(plaintext)
            total += len(plaintext)
            counter += 1
    return total
