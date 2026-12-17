"""Checks PostgreSQL and object storage end to end. Safe to re-run: it cleans up after itself."""
import hashlib
import os
import sys
import uuid

from sqlalchemy import text

from app.db.session import engine
from app.storage.object_store import ObjectStore


def check_database() -> bool:
    try:
        with engine.connect() as conn:
            version = conn.execute(text("SHOW server_version")).scalar_one()
            tables = conn.execute(
                text("SELECT count(*) FROM pg_tables WHERE schemaname = 'public'")
            ).scalar_one()
    except Exception as exc:
        print(f"FAIL  PostgreSQL: {exc!r}")
        return False
    print(f"PASS  PostgreSQL {version} reachable ({tables} tables in the public schema)")
    return True


def check_storage() -> bool:
    try:
        store = ObjectStore()
        store.ensure_bucket()
    except Exception as exc:
        print(f"FAIL  object storage: {exc!r}")
        return False

    run = uuid.uuid4()
    hindi_text = "\u0928\u092e\u0938\u094d\u0924\u0947 - suspicious activity near the station"
    cases = [
        ("text, Hindi + English (UTF-8)", "text/plain; charset=utf-8", hindi_text.encode("utf-8")),
        ("binary 12 MiB (multipart upload)", "video/mp4", os.urandom(12 * 1024 * 1024)),
    ]

    all_ok = True
    for label, content_type, data in cases:
        key = f"selftest/{run}/{uuid.uuid4()}"
        expected = hashlib.sha256(data).hexdigest()
        ok = False
        detail = ""
        try:
            stored = store.put_bytes(key, data, content_type)
            ok = (
                stored.sha256 == expected
                and stored.size_bytes == len(data)
                and store.stat(key) == len(data)
                and store.sha256_of(key) == expected
                and store.get_bytes(key) == data
            )
            if not ok:
                detail = "hash or size mismatch after round trip"
        except Exception as exc:
            detail = repr(exc)
        finally:
            try:
                store.delete(key)
            except Exception:
                pass
        if ok and store.exists(key):
            ok = False
            detail = "object still present after delete"
        if ok:
            print(f"PASS  stored and verified: {label} ({len(data)} bytes)")
        else:
            print(f"FAIL  {label}: {detail}")
            all_ok = False
    return all_ok


def main() -> int:
    db_ok = check_database()
    storage_ok = check_storage()
    if db_ok and storage_ok:
        print("INFRA OK")
        return 0
    print("INFRA FAILED")
    return 1


if __name__ == "__main__":
    sys.exit(main())
