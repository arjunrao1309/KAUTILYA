"""Resumable, chunked evidence uploads (Phase 5 §21).

The client opens a session, pushes numbered chunks (re-sending only the ones the
server reports missing after an interruption), then finalises. Finalisation
stitches the chunks together and verifies their integrity; the assembled file is
then handed to the report-intake path, which validates its content and scans it
for malware before it becomes evidence. A session can be abandoned at any time
and its staged bytes are removed immediately.
"""
from __future__ import annotations

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.api.deps import current_citizen
from app.core.config import settings
from app.services import uploads

router = APIRouter(prefix="/uploads", tags=["uploads"])


class UploadInitRequest(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    content_type: str | None = Field(default=None, max_length=128)
    size_bytes: int | None = Field(default=None, ge=0)
    checksum: str | None = Field(default=None, max_length=64)


class UploadSessionOut(BaseModel):
    id: str
    filename: str
    declared_type: str
    size_bytes: int | None
    chunk_bytes: int
    total_chunks: int | None
    received: list[int]
    missing: list[int]
    status: str


class UploadAssembledOut(BaseModel):
    id: str
    filename: str
    declared_type: str
    size_bytes: int
    sha256: str
    ready: bool


def _out(session: uploads.UploadSession) -> UploadSessionOut:
    missing: list[int] = []
    if session.total_chunks is not None:
        missing = sorted(set(range(session.total_chunks)) - set(session.received))
    return UploadSessionOut(
        id=session.id,
        filename=session.filename,
        declared_type=session.declared_type,
        size_bytes=session.size_bytes,
        chunk_bytes=session.chunk_bytes,
        total_chunks=session.total_chunks,
        received=session.received,
        missing=missing,
        status=session.status,
    )


def _fail(exc: uploads.UploadError) -> HTTPException:
    return HTTPException(exc.status, detail=exc.detail)


@router.post("", response_model=UploadSessionOut, status_code=status.HTTP_201_CREATED)
def initiate_upload(body: UploadInitRequest, citizen=Depends(current_citizen)) -> UploadSessionOut:
    """Open a chunked upload session and report the chunk size to use."""
    try:
        session = uploads.initiate(body.filename, body.content_type or "", body.size_bytes, body.checksum)
    except uploads.UploadError as exc:
        raise _fail(exc) from exc
    return _out(session)


@router.get("/{upload_id}", response_model=UploadSessionOut)
def upload_status(upload_id: str, citizen=Depends(current_citizen)) -> UploadSessionOut:
    """Report which chunks are present, so an interrupted client can resume."""
    try:
        return _out(uploads.get(upload_id))
    except uploads.UploadError as exc:
        raise _fail(exc) from exc


@router.put("/{upload_id}/chunks/{index}", response_model=UploadSessionOut)
async def put_chunk(
    upload_id: str, index: int, request: Request, citizen=Depends(current_citizen)
) -> UploadSessionOut:
    """Store one chunk. Re-sending an index overwrites it, so retries are safe."""
    data = await request.body()
    if len(data) > settings.upload_chunk_bytes:
        raise HTTPException(
            status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
            detail=f"Chunk exceeds the negotiated {settings.upload_chunk_bytes // (1024 * 1024)} MiB size.",
        )
    try:
        return _out(uploads.store_chunk(upload_id, index, data))
    except uploads.UploadError as exc:
        raise _fail(exc) from exc


@router.post("/{upload_id}/complete", response_model=UploadAssembledOut)
def complete_upload(upload_id: str, citizen=Depends(current_citizen)) -> UploadAssembledOut:
    """Assemble and verify the chunks, ready for the file to be attached to a report."""
    try:
        _, sha256, size = uploads.assemble(upload_id)
        session = uploads.get(upload_id)
    except uploads.UploadError as exc:
        raise _fail(exc) from exc
    return UploadAssembledOut(
        id=session.id,
        filename=session.filename,
        declared_type=session.declared_type,
        size_bytes=size,
        sha256=sha256,
        ready=True,
    )


@router.delete("/{upload_id}", status_code=status.HTTP_204_NO_CONTENT)
def abort_upload(upload_id: str, citizen=Depends(current_citizen)) -> None:
    """Abandon a session and delete every byte it staged."""
    uploads.abort(upload_id)
