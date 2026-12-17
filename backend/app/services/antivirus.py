"""Malware scanning for uploaded evidence (Phase 5 §21).

A small, dependency-free ClamAV client: it speaks clamd's ``INSTREAM`` protocol
over a TCP socket, so the platform needs no extra Python package and no shell
call. When a clamd daemon is not configured (the development default) the scan
reports ``unavailable`` and the caller decides what to do — the result is always
surfaced, never hidden, so an unscanned upload can never masquerade as a scanned
one.

clamd protocol reference: every command is ``z``-prefixed and NUL-terminated; an
INSTREAM upload is a series of big-endian uint32 length prefixes followed by that
many bytes, terminated by a zero-length chunk, and the reply is e.g.
``stream: OK`` or ``stream: Eicar-Test-Signature FOUND``.
"""
from __future__ import annotations

import socket
import struct
from dataclasses import dataclass
from typing import BinaryIO

from app.core.config import settings

CHUNK = 1024 * 1024


@dataclass(frozen=True)
class ScanResult:
    status: str  # clean | infected | unavailable | error
    engine: str = "clamav"
    signature: str | None = None
    detail: str | None = None

    @property
    def is_infected(self) -> bool:
        return self.status == "infected"

    @property
    def ok(self) -> bool:
        return self.status == "clean"


def _connect() -> socket.socket:
    return socket.create_connection(
        (settings.clamav_host, settings.clamav_port), timeout=settings.clamav_timeout_seconds
    )


def available() -> bool:
    """True when a clamd daemon answers PING."""
    if not settings.clamav_enabled:
        return False
    try:
        with _connect() as sock:
            sock.sendall(b"zPING\0")
            reply = sock.recv(64)
        return reply.startswith(b"PONG")
    except OSError:
        return False


def _parse(reply: str) -> ScanResult:
    reply = reply.strip().strip("\0").strip()
    if reply.endswith("OK") or reply == "stream: OK":
        return ScanResult(status="clean")
    if reply.endswith("FOUND"):
        signature = reply.split(":", 1)[-1].replace("FOUND", "").strip()
        return ScanResult(status="infected", signature=signature or "unknown", detail=reply)
    return ScanResult(status="error", detail=reply or "empty reply from clamd")


def scan_stream(stream: BinaryIO) -> ScanResult:
    """Stream a file-like object to clamd and report the verdict."""
    if not settings.clamav_enabled:
        return ScanResult(status="unavailable", detail="ClamAV scanning is disabled (clamav_enabled=false).")
    try:
        with _connect() as sock:
            sock.sendall(b"zINSTREAM\0")
            while True:
                block = stream.read(CHUNK)
                if not block:
                    break
                sock.sendall(struct.pack("!I", len(block)) + block)
            sock.sendall(struct.pack("!I", 0))  # zero-length chunk terminates the stream
            reply = sock.recv(4096).decode("utf-8", "replace")
        return _parse(reply)
    except OSError as exc:
        return ScanResult(status="unavailable", detail=f"clamd unreachable: {exc}")


def scan_bytes(data: bytes) -> ScanResult:
    import io

    return scan_stream(io.BytesIO(data))
