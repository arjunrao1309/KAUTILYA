"""Resumable, chunked upload sessions (Phase 5 §21).

A large file is uploaded as an ordered series of chunks so a dropped connection
never means starting over: the client asks which chunks are already present and
re-sends only the gaps. A chunk put twice simply overwrites, so a retry is always
safe.

State lives on disk under a per-upload directory (``meta.json`` plus a
``chunks/<n>.part`` file each), never in memory, so an interrupted upload
survives an API restart. Nothing is committed to object storage until
:func:`assemble` has stitched the chunks back together and verified the byte
count — and optionally the client's SHA-256 — so a partial upload can never be
mistaken for a complete one.
"""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import time
from dataclasses import asdict, dataclass, field
from pathlib import Path

from app.core.config import settings

_ROOT_NAME = "kautilya-uploads"
_META = "meta.json"


class UploadError(Exception):
    """A resumable upload problem the caller surfaces as an HTTP error."""

    def __init__(self, detail: str, *, code: str = "upload_error", status: int = 400) -> None:
        super().__init__(detail)
        self.detail = detail
        self.code = code
        self.status = status


@dataclass
class UploadSession:
    id: str
    filename: str
    declared_type: str
    size_bytes: int | None
    chunk_bytes: int
    total_chunks: int | None
    received: list[int] = field(default_factory=list)
    checksum: str | None = None
    status: str = "open"  # open | assembled | aborted
    created_at: float = 0.0
    updated_at: float = 0.0


def _root() -> Path:
    base = Path(settings.upload_temp_dir) if settings.upload_temp_dir else Path(tempfile.gettempdir())
    return base / _ROOT_NAME


def _session_dir(upload_id: str) -> Path:
    # The id is a uuid4 hex the server generated, never client text, so it is a
    # safe single path component.
    return _root() / upload_id


def _meta_path(upload_id: str) -> Path:
    return _session_dir(upload_id) / _META


def _save(session: UploadSession) -> None:
    session.updated_at = time.time()
    _meta_path(session.id).write_text(json.dumps(asdict(session)), encoding="utf-8")


def _load(upload_id: str) -> UploadSession:
    path = _meta_path(upload_id)
    if not path.exists():
        raise UploadError("Unknown or expired upload session.", code="not_found", status=404)
    data = json.loads(path.read_text(encoding="utf-8"))
    session = UploadSession(**data)
    if time.time() - session.updated_at > settings.upload_session_ttl_seconds:
        abort(upload_id)
        raise UploadError("This upload session has expired.", code="expired", status=410)
    return session


def initiate(
    filename: str,
    declared_type: str,
    size_bytes: int | None,
    checksum: str | None = None,
) -> UploadSession:
    """Open a new upload session and report the chunking the client should use."""
    if size_bytes is not None and size_bytes > settings.evidence_max_bytes:
        raise UploadError(
            f"'{filename}' exceeds the {settings.evidence_max_bytes // (1024 * 1024)} MiB limit.",
            code="too_large",
            status=413,
        )
    import uuid

    chunk_bytes = max(1, settings.upload_chunk_bytes)
    total = None
    if size_bytes is not None:
        total = max(1, (size_bytes + chunk_bytes - 1) // chunk_bytes)
    session = UploadSession(
        id=uuid.uuid4().hex,
        filename=(filename or "upload")[:255],
        declared_type=(declared_type or "application/octet-stream"),
        size_bytes=size_bytes,
        chunk_bytes=chunk_bytes,
        total_chunks=total,
        checksum=(checksum.lower() if checksum else None),
        created_at=time.time(),
        updated_at=time.time(),
    )
    _session_dir(session.id).mkdir(parents=True, exist_ok=True)
    (_session_dir(session.id) / "chunks").mkdir(exist_ok=True)
    _save(session)
    return session


def get(upload_id: str) -> UploadSession:
    return _load(upload_id)


def store_chunk(upload_id: str, index: int, data: bytes) -> UploadSession:
    """Write one chunk; an existing chunk index is overwritten (safe retry)."""
    session = _load(upload_id)
    if session.status != "open":
        raise UploadError(f"Upload is {session.status}; chunks are no longer accepted.", status=409)
    if index < 0:
        raise UploadError("Chunk index must be zero or greater.", code="bad_index")
    if session.total_chunks is not None and index >= session.total_chunks:
        raise UploadError(
            f"Chunk {index} is beyond the expected {session.total_chunks} chunk(s).", code="bad_index"
        )
    if len(data) > session.chunk_bytes:
        raise UploadError("Chunk exceeds the negotiated chunk size.", code="chunk_too_large", status=413)

    chunk_path = _session_dir(upload_id) / "chunks" / f"{index}.part"
    tmp_path = chunk_path.with_suffix(".tmp")
    tmp_path.write_bytes(data)
    os.replace(tmp_path, chunk_path)  # atomic: a torn write never becomes the chunk

    if index not in session.received:
        session.received.append(index)
        session.received.sort()
    _save(session)
    return session


def _ordered_chunk_files(upload_id: str) -> list[Path]:
    directory = _session_dir(upload_id) / "chunks"
    files: list[tuple[int, Path]] = []
    for path in directory.glob("*.part"):
        try:
            files.append((int(path.stem), path))
        except ValueError:
            continue
    files.sort(key=lambda pair: pair[0])
    return [path for _, path in files]


def assemble(upload_id: str) -> tuple[Path, str, int]:
    """Stitch the chunks into one file, verify size + checksum, return (path, sha256, size)."""
    session = _load(upload_id)
    chunk_files = _ordered_chunk_files(upload_id)
    if not chunk_files:
        raise UploadError("No chunks have been uploaded for this session.", code="empty")
    if session.total_chunks is not None and len(chunk_files) != session.total_chunks:
        missing = sorted(set(range(session.total_chunks)) - set(session.received))
        raise UploadError(
            f"Upload is incomplete; {len(missing)} chunk(s) missing (e.g. {missing[:5]}).",
            code="incomplete",
        )

    target = _session_dir(upload_id) / "assembled.bin"
    digest = hashlib.sha256()
    total = 0
    with target.open("wb") as out:
        for chunk_path in chunk_files:
            with chunk_path.open("rb") as handle:
                while True:
                    block = handle.read(1024 * 1024)
                    if not block:
                        break
                    digest.update(block)
                    total += len(block)
                    out.write(block)

    if session.size_bytes is not None and total != session.size_bytes:
        raise UploadError(
            f"Assembled size {total} does not match the declared {session.size_bytes} bytes.",
            code="size_mismatch",
        )
    if session.checksum and digest.hexdigest() != session.checksum:
        raise UploadError("The assembled file failed its checksum verification.", code="integrity")

    session.status = "assembled"
    _save(session)
    return target, digest.hexdigest(), total


def abort(upload_id: str) -> bool:
    """Discard a session and every byte it staged."""
    directory = _session_dir(upload_id)
    if not directory.exists():
        return False
    shutil.rmtree(directory, ignore_errors=True)
    return True


def assembled_path(upload_id: str) -> Path:
    """Path to an already-assembled file (raises if it is not assembled)."""
    session = _load(upload_id)
    target = _session_dir(upload_id) / "assembled.bin"
    if session.status != "assembled" or not target.exists():
        raise UploadError("This upload has not been assembled yet.", code="not_assembled", status=409)
    return target


def cleanup_expired() -> int:
    """Remove session directories that have outlived the TTL. Returns how many."""
    root = _root()
    if not root.exists():
        return 0
    removed = 0
    now = time.time()
    for directory in root.iterdir():
        if not directory.is_dir():
            continue
        meta = directory / _META
        try:
            data = json.loads(meta.read_text(encoding="utf-8")) if meta.exists() else {}
            updated = float(data.get("updated_at", 0))
        except (OSError, ValueError):
            updated = 0.0
        if now - updated > settings.upload_session_ttl_seconds:
            shutil.rmtree(directory, ignore_errors=True)
            removed += 1
    return removed
