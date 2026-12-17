"""Original-evidence storage on an S3-compatible server (SeaweedFS in development).

The database keeps metadata and references only. Every original upload lives here,
byte for byte, under a key that does not depend on the uploader's filename.
"""
import hashlib
import io
import uuid
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import BinaryIO

import boto3
from boto3.s3.transfer import TransferConfig
from botocore.client import Config
from botocore.exceptions import ClientError

from app.core.config import settings

MiB = 1024 * 1024


@dataclass(frozen=True)
class StoredObject:
    key: str
    sha256: str
    size_bytes: int


class _HashingReader:
    """Wraps a readable stream and hashes and counts the bytes as they are uploaded."""

    def __init__(self, stream: BinaryIO) -> None:
        self._stream = stream
        self._hash = hashlib.sha256()
        self.size = 0

    def read(self, amount: int = -1) -> bytes:
        chunk = self._stream.read(amount)
        self._hash.update(chunk)
        self.size += len(chunk)
        return chunk

    @property
    def hexdigest(self) -> str:
        return self._hash.hexdigest()


def evidence_key(submission_id: uuid.UUID, evidence_id: uuid.UUID) -> str:
    """Storage key for one evidence file. Never contains user-supplied text."""
    return f"submissions/{submission_id}/{evidence_id}"


class ObjectStore:
    def __init__(self) -> None:
        self.bucket = settings.s3_bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key,
            region_name=settings.s3_region,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                # Third-party S3 servers do not all accept boto3's newer default checksums.
                request_checksum_calculation="when_required",
                response_checksum_validation="when_required",
                retries={"max_attempts": 3, "mode": "standard"},
                connect_timeout=5,
                read_timeout=60,
            ),
        )
        self._transfer = TransferConfig(
            multipart_threshold=8 * MiB,
            multipart_chunksize=8 * MiB,
            max_concurrency=4,
        )

    def ensure_bucket(self) -> None:
        try:
            self._client.head_bucket(Bucket=self.bucket)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code not in {"404", "NoSuchBucket", "NotFound"}:
                raise
            self._client.create_bucket(Bucket=self.bucket)

    def put_stream(
        self, key: str, stream: BinaryIO, content_type: str = "application/octet-stream"
    ) -> StoredObject:
        """Upload a stream (any size) and return its SHA-256 and byte count."""
        reader = _HashingReader(stream)
        self._client.upload_fileobj(
            reader,
            self.bucket,
            key,
            ExtraArgs={"ContentType": content_type},
            Config=self._transfer,
        )
        return StoredObject(key=key, sha256=reader.hexdigest, size_bytes=reader.size)

    def put_bytes(
        self, key: str, data: bytes, content_type: str = "application/octet-stream"
    ) -> StoredObject:
        return self.put_stream(key, io.BytesIO(data), content_type)

    def stat(self, key: str) -> int:
        """Size in bytes of a stored object. Raises ClientError if it does not exist."""
        return int(self._client.head_object(Bucket=self.bucket, Key=key)["ContentLength"])

    def exists(self, key: str) -> bool:
        try:
            self.stat(key)
        except ClientError as exc:
            code = str(exc.response.get("Error", {}).get("Code", ""))
            if code in {"404", "NoSuchKey", "NotFound"}:
                return False
            raise
        return True

    def get_bytes(self, key: str) -> bytes:
        return self._client.get_object(Bucket=self.bucket, Key=key)["Body"].read()

    def sha256_of(self, key: str) -> str:
        """Re-read a stored object and hash it (integrity verification)."""
        digest = hashlib.sha256()
        body = self._client.get_object(Bucket=self.bucket, Key=key)["Body"]
        for chunk in body.iter_chunks(chunk_size=1 * MiB):
            digest.update(chunk)
        return digest.hexdigest()

    def delete(self, key: str) -> None:
        self._client.delete_object(Bucket=self.bucket, Key=key)

    def list_objects(self, prefix: str = "") -> list[dict]:
        """Metadata (key, size, etag, last_modified) for every stored object.

        Used by the operational inventory and the object-storage backup so both
        read the store through the same S3 client and credentials.
        """
        out: list[dict] = []
        paginator = self._client.get_paginator("list_objects_v2")
        for page in paginator.paginate(Bucket=self.bucket, Prefix=prefix):
            for obj in page.get("Contents", []):
                out.append(
                    {
                        "key": obj["Key"],
                        "size": int(obj.get("Size", 0)),
                        "etag": str(obj.get("ETag", "")).strip('"'),
                        "last_modified": obj["LastModified"].isoformat()
                        if obj.get("LastModified")
                        else None,
                    }
                )
        return out

    def usage(self) -> dict:
        """Object count and total stored bytes for capacity reporting."""
        objects = self.list_objects()
        return {"objects": len(objects), "bytes": sum(o["size"] for o in objects)}

    def download_file(self, key: str, dest: Path) -> str:
        """Stream an object to a local path, returning its SHA-256 as written."""
        dest.parent.mkdir(parents=True, exist_ok=True)
        digest = hashlib.sha256()
        body = self._client.get_object(Bucket=self.bucket, Key=key)["Body"]
        with dest.open("wb") as out:
            for chunk in body.iter_chunks(chunk_size=1 * MiB):
                out.write(chunk)
                digest.update(chunk)
        return digest.hexdigest()

    def upload_file(self, key: str, src: Path, content_type: str = "application/octet-stream") -> StoredObject:
        """Upload a local file to ``key`` (used when restoring a backup)."""
        return self.put_stream(key, src.open("rb"), content_type)


@lru_cache(maxsize=1)
def get_store() -> ObjectStore:
    """Process-wide object store. Constructing it does not open a connection."""
    return ObjectStore()
