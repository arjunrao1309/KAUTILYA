"""Automated PostgreSQL + object-storage backup (Phase 7 §27).

A backup is not a copy of a running database — it is a consistent, restorable
archive. This script produces one:

* a plain-SQL ``pg_dump`` of the whole database, taken through the same
  credentials the application uses (the ``kautilya-postgres`` container when it is
  running, otherwise a local ``pg_dump`` on ``PATH``);
* a byte-for-byte snapshot of every object in the evidence bucket, each keyed by
  its content SHA-256 so corruption is detectable later;
* an exact per-table row count, so a later restore can be *proved* to match;
* the whole thing wrapped in a single ``.tar`` archive and — when a passphrase is
  supplied — sealed with the streaming AEAD in
  :mod:`app.services.backup_crypto`.

A JSON manifest is written to ``backups/latest.json`` describing the archive, its
size, whether it is encrypted and whether it has been restore-verified. That file
is what the operational snapshot (§26) reads for "backup status", and what
``scripts/restore.py --verify`` updates once restoration has actually been tested.

Run from the repo root::

    python scripts/backup.py
    python scripts/backup.py --passphrase <secret>     # or KAUTILYA_BACKUP_PASSPHRASE
    python scripts/backup.py --retain 7                # keep the newest 7 archives
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import subprocess
import sys
import tarfile
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.core.config import settings  # noqa: E402
from app.services import backup_crypto  # noqa: E402

BACKUP_DIR = ROOT / "backups"
MANIFEST = BACKUP_DIR / "latest.json"
PG_CONTAINER = "kautilya-postgres"
PASSPHRASE_ENV = "KAUTILYA_BACKUP_PASSPHRASE"


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _docker_pg_running() -> bool:
    if shutil.which("docker") is None:
        return False
    try:
        proc = subprocess.run(
            ["docker", "inspect", "-f", "{{.State.Running}}", PG_CONTAINER],
            capture_output=True, text=True, timeout=15,
        )
    except Exception:
        return False
    return proc.returncode == 0 and proc.stdout.strip() == "true"


def _pg_run(binary: str, args: list[str], *, input_bytes: bytes | None = None) -> subprocess.CompletedProcess:
    """Run a PostgreSQL client binary against the live database.

    Prefers ``docker exec`` into the running container (no host client install
    needed); falls back to a locally installed client, connecting over TCP.
    """
    if _docker_pg_running():
        cmd = [
            "docker", "exec", "-i",
            "-e", f"PGPASSWORD={settings.postgres_password}",
            PG_CONTAINER, binary, *args,
        ]
        env = None
    else:
        exe = shutil.which(binary)
        if exe is None:
            raise RuntimeError(
                f"{binary} is not available: no running {PG_CONTAINER} container and no client on PATH"
            )
        conn = ["-h", settings.postgres_host, "-p", str(settings.postgres_port)]
        cmd = [exe, *conn, *args]
        env = dict(os.environ, PGPASSWORD=settings.postgres_password)
    return subprocess.run(cmd, input=input_bytes, capture_output=True, env=env)


def _db_dump() -> bytes:
    proc = _pg_run(
        "pg_dump",
        ["-U", settings.postgres_user, "-d", settings.postgres_db, "--no-owner", "--no-privileges"],
    )
    if proc.returncode != 0:
        raise RuntimeError(f"pg_dump failed: {proc.stderr.decode('utf-8', 'replace')[:500]}")
    return proc.stdout


def _psql(dbname: str, sql: str) -> str:
    proc = _pg_run("psql", ["-U", settings.postgres_user, "-d", dbname, "-tA", "-c", sql])
    if proc.returncode != 0:
        raise RuntimeError(f"psql failed: {proc.stderr.decode('utf-8', 'replace')[:500]}")
    return proc.stdout.decode("utf-8", "replace")


def table_counts(dbname: str | None = None) -> dict[str, int]:
    """Exact row count for every table in the public schema (used to prove a restore)."""
    db = dbname or settings.postgres_db
    listing = _psql(db, "SELECT tablename FROM pg_tables WHERE schemaname='public' ORDER BY tablename")
    counts: dict[str, int] = {}
    for name in (line.strip() for line in listing.splitlines()):
        if not name:
            continue
        value = _psql(db, f'SELECT count(*) FROM "{name}"').strip()
        counts[name] = int(value or 0)
    return counts


def _snapshot_objects(stage: Path) -> tuple[list[dict], int]:
    from app.storage.object_store import get_store

    store = get_store()
    store.ensure_bucket()
    index: list[dict] = []
    total = 0
    for obj in store.list_objects():
        key = obj["key"]
        digest = store.download_file(key, stage / "objects" / key)
        index.append({"key": key, "size": obj["size"], "sha256": digest})
        total += obj["size"]
    return index, total


def build_backup(*, passphrase: str | None = None) -> dict:
    """Create one archive and write the manifest. Returns the manifest dict."""
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    BACKUP_DIR.mkdir(parents=True, exist_ok=True)
    stage = BACKUP_DIR / f"_stage-{stamp}"
    if stage.exists():
        shutil.rmtree(stage)
    (stage / "objects").mkdir(parents=True, exist_ok=True)

    dump = _db_dump()
    (stage / "db.sql").write_bytes(dump)
    counts = table_counts()
    objects, object_bytes = _snapshot_objects(stage)

    created_at = datetime.now(timezone.utc).isoformat()
    archive_meta = {
        "created_at": created_at,
        "database": settings.postgres_db,
        "database_bytes": len(dump),
        "tables": counts,
        "objects": objects,
        "object_count": len(objects),
        "object_bytes": object_bytes,
    }
    (stage / "backup.json").write_text(json.dumps(archive_meta, indent=2), encoding="utf-8")

    tar_path = BACKUP_DIR / f"kautilya-backup-{stamp}.tar"
    with tarfile.open(tar_path, "w") as tar:
        tar.add(stage, arcname=".")
    shutil.rmtree(stage)

    encrypted = bool(passphrase)
    final_path = tar_path
    crypto_meta: dict = {}
    if encrypted:
        if not backup_crypto.available():
            raise RuntimeError("a passphrase was given but the 'cryptography' package is not installed")
        enc_path = BACKUP_DIR / f"kautilya-backup-{stamp}.tar.enc"
        crypto_meta = backup_crypto.encrypt_file(tar_path, enc_path, passphrase)
        tar_path.unlink()
        final_path = enc_path

    manifest = {
        "created_at": created_at,
        "path": final_path.relative_to(ROOT).as_posix(),
        "encrypted": encrypted,
        "algorithm": crypto_meta.get("kdf") if encrypted else None,
        "verified": False,
        "database_bytes": len(dump),
        "objects": len(objects),
        "object_bytes": object_bytes,
        "archive_bytes": final_path.stat().st_size,
        "sha256": _sha256_file(final_path),
        "tables": counts,
    }
    MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return manifest


def prune(retain: int) -> list[str]:
    """Keep the newest ``retain`` archives (by mtime) and delete the rest."""
    if retain <= 0:
        return []
    archives = sorted(
        (p for p in BACKUP_DIR.glob("kautilya-backup-*") if p.is_file()),
        key=lambda p: p.stat().st_mtime,
        reverse=True,
    )
    removed = []
    for old in archives[retain:]:
        old.unlink()
        removed.append(old.name)
    return removed


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Create an encrypted, restorable KAUTILYA backup.")
    parser.add_argument("--passphrase", default=os.environ.get(PASSPHRASE_ENV),
                        help=f"encryption passphrase (or set {PASSPHRASE_ENV})")
    parser.add_argument("--retain", type=int, default=0,
                        help="keep only the newest N archives after this one (0 = keep all)")
    args = parser.parse_args(argv)

    print("Phase 7 §27 — backup\n")
    try:
        manifest = build_backup(passphrase=args.passphrase or None)
    except Exception as exc:
        print(f"FAIL  backup aborted: {exc}")
        return 1

    print(f"PASS  database dumped             : {manifest['database_bytes']} bytes")
    print(f"PASS  objects snapshotted         : {manifest['objects']} files, {manifest['object_bytes']} bytes")
    print(f"PASS  archive written             : {manifest['path']} ({manifest['archive_bytes']} bytes)")
    print(f"      encrypted                   : {manifest['encrypted']}"
          + (f" ({manifest['algorithm']})" if manifest["encrypted"] else " (set a passphrase to encrypt)"))
    print("      verified                    : False  (run: python scripts/restore.py --verify)")
    if args.retain:
        removed = prune(args.retain)
        if removed:
            print(f"      pruned {len(removed)} old archive(s): {', '.join(removed)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
