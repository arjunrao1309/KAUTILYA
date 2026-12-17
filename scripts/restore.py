"""Restore a KAUTILYA backup — and *prove* it restores (Phase 7 §27).

The report is explicit: *"A backup is not considered verified until restoration
has actually been tested."* So this script has two jobs:

``--verify`` (default)
    Recreate the archive in a throwaway database and compare it, table by table,
    against the exact row counts captured when the backup was taken; re-hash every
    archived evidence object against the SHA-256 recorded for it. Nothing in the
    live database or the live object store is touched. On success the manifest is
    stamped ``verified: true``.

``--restore --force``
    The disaster-recovery path: reconstruct the live database from the dump and
    re-upload every evidence object. This is destructive, so it refuses to run
    without ``--force``.

Run from the repo root::

    python scripts/restore.py --verify
    python scripts/restore.py --verify --path backups/kautilya-backup-<stamp>.tar.enc
    python scripts/restore.py --restore --force
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tarfile
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
sys.path.insert(0, str(ROOT / "backend"))

import backup as backup_mod  # noqa: E402  (reuses the pg client plumbing + table counter)
from app.core.config import settings  # noqa: E402
from app.services import backup_crypto  # noqa: E402


def _load_manifest() -> dict:
    if not backup_mod.MANIFEST.exists():
        raise FileNotFoundError(f"no manifest at {backup_mod.MANIFEST}; run scripts/backup.py first")
    return json.loads(backup_mod.MANIFEST.read_text(encoding="utf-8"))


def _resolve_archive(manifest: dict, path: str | None) -> Path:
    if path:
        candidate = Path(path)
        if not candidate.is_absolute():
            candidate = ROOT / candidate
    else:
        candidate = ROOT / manifest["path"]
    if not candidate.exists():
        raise FileNotFoundError(f"archive not found: {candidate}")
    return candidate


def _materialise_tar(archive: Path, encrypted: bool, passphrase: str | None, workdir: Path) -> Path:
    """Return a plaintext ``.tar`` path, decrypting first when the archive is sealed."""
    if not encrypted:
        return archive
    if not passphrase:
        raise ValueError("this archive is encrypted; pass --passphrase or set "
                         f"{backup_mod.PASSPHRASE_ENV}")
    if not backup_crypto.available():
        raise RuntimeError("the 'cryptography' package is required to decrypt this archive")
    out = workdir / "archive.tar"
    backup_crypto.decrypt_file(archive, out, passphrase)
    return out


def _extract(tar_path: Path, workdir: Path) -> Path:
    dest = workdir / "restored"
    dest.mkdir(parents=True, exist_ok=True)
    with tarfile.open(tar_path, "r") as tar:
        try:
            tar.extractall(dest, filter="data")  # Python 3.12 safe-extraction filter
        except TypeError:  # pragma: no cover - older runtimes
            tar.extractall(dest)
    return dest


def _verify_objects(restored: Path, index: list[dict]) -> tuple[bool, int, list[str]]:
    bad: list[str] = []
    for obj in index:
        local = restored / "objects" / obj["key"]
        if not local.exists():
            bad.append(f"{obj['key']}: missing")
            continue
        digest = backup_mod._sha256_file(local)
        if digest != obj["sha256"] or local.stat().st_size != obj["size"]:
            bad.append(f"{obj['key']}: hash/size mismatch")
    return (not bad), len(index), bad


def _restore_database(restored: Path, target_db: str, *, fresh: bool) -> None:
    dump = (restored / "db.sql").read_bytes()
    if fresh:
        backup_mod._psql("postgres", f'DROP DATABASE IF EXISTS "{target_db}" WITH (FORCE)')
        backup_mod._psql("postgres", f'CREATE DATABASE "{target_db}"')
    proc = backup_mod._pg_run(
        "psql",
        ["-U", settings.postgres_user, "-d", target_db, "-v", "ON_ERROR_STOP=1"],
        input_bytes=dump,
    )
    if proc.returncode != 0:
        raise RuntimeError(f"psql restore into {target_db} failed: "
                           f"{proc.stderr.decode('utf-8', 'replace')[:600]}")


def verify_backup(path: str | None = None, *, passphrase: str | None = None,
                  mark_manifest: bool = True) -> dict:
    """Recreate the backup in a scratch database and compare it to its record."""
    manifest = _load_manifest()
    archive = _resolve_archive(manifest, path)
    encrypted = bool(manifest.get("encrypted"))
    if path:  # an explicit archive: trust its extension over the manifest
        encrypted = encrypted or archive.suffix == ".enc"

    workdir = Path(tempfile.mkdtemp(prefix="kautilya-restore-"))
    scratch = f"kautilya_restore_{uuid.uuid4().hex[:12]}"
    result: dict = {"ok": False, "archive": archive.relative_to(ROOT).as_posix(),
                    "encrypted": encrypted}
    try:
        tar_path = _materialise_tar(archive, encrypted, passphrase, workdir)
        restored = _extract(tar_path, workdir)
        meta = json.loads((restored / "backup.json").read_text(encoding="utf-8"))

        objects_ok, objects_checked, bad = _verify_objects(restored, meta.get("objects", []))
        result["objects_checked"] = objects_checked
        result["objects_ok"] = objects_ok
        result["object_errors"] = bad

        _restore_database(restored, scratch, fresh=True)
        expected = {k: int(v) for k, v in (meta.get("tables") or {}).items()}
        actual = backup_mod.table_counts(scratch)
        mismatches = {t: {"expected": n, "actual": actual.get(t)}
                      for t, n in expected.items() if actual.get(t) != n}
        result["tables_checked"] = len(expected)
        result["tables_match"] = not mismatches
        result["table_mismatches"] = mismatches

        result["database_restored"] = True
        result["ok"] = objects_ok and not mismatches
    finally:
        try:
            backup_mod._psql("postgres", f'DROP DATABASE IF EXISTS "{scratch}" WITH (FORCE)')
        except Exception:
            pass
        shutil.rmtree(workdir, ignore_errors=True)

    if mark_manifest and not path:
        manifest["verified"] = bool(result["ok"])
        manifest["verified_at"] = datetime.now(timezone.utc).isoformat() if result["ok"] else None
        manifest["verification"] = {k: result[k] for k in
                                    ("objects_checked", "objects_ok", "tables_checked", "tables_match")}
        backup_mod.MANIFEST.write_text(json.dumps(manifest, indent=2), encoding="utf-8")
    return result


def restore_live(passphrase: str | None = None) -> dict:
    """Restore the live database and re-upload every evidence object."""
    manifest = _load_manifest()
    archive = _resolve_archive(manifest, None)
    workdir = Path(tempfile.mkdtemp(prefix="kautilya-restore-live-"))
    summary: dict = {"database": False, "objects": 0}
    try:
        tar_path = _materialise_tar(archive, bool(manifest.get("encrypted")), passphrase, workdir)
        restored = _extract(tar_path, workdir)
        meta = json.loads((restored / "backup.json").read_text(encoding="utf-8"))

        _restore_database(restored, settings.postgres_db, fresh=False)
        summary["database"] = True

        from app.storage.object_store import get_store

        store = get_store()
        store.ensure_bucket()
        for obj in meta.get("objects", []):
            local = restored / "objects" / obj["key"]
            stored = store.upload_file(obj["key"], local)
            if stored.sha256 != obj["sha256"]:
                raise RuntimeError(f"object {obj['key']} does not match after restore")
            summary["objects"] += 1
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify or perform a KAUTILYA restore.")
    parser.add_argument("--verify", action="store_true", help="recreate the backup and compare (default)")
    parser.add_argument("--restore", action="store_true", help="restore into the live database (destructive)")
    parser.add_argument("--force", action="store_true", help="required with --restore")
    parser.add_argument("--path", default=None, help="explicit archive path (defaults to the manifest)")
    parser.add_argument("--passphrase", default=os.environ.get(backup_mod.PASSPHRASE_ENV))
    args = parser.parse_args(argv)

    print("Phase 7 §27 — restore & verification\n")
    try:
        if args.restore:
            if not args.force:
                print("FAIL  --restore is destructive; re-run with --force to proceed")
                return 1
            summary = restore_live(passphrase=args.passphrase or None)
            print(f"PASS  live database restored")
            print(f"PASS  evidence objects restored   : {summary['objects']}")
            return 0

        result = verify_backup(args.path, passphrase=args.passphrase or None)
        print(f"      archive                     : {result['archive']}"
              + ("  (encrypted)" if result["encrypted"] else ""))
        print(f"{'PASS' if result['objects_ok'] else 'FAIL'}  evidence objects re-hashed : "
              f"{result['objects_checked']} checked")
        if result.get("object_errors"):
            for line in result["object_errors"][:10]:
                print(f"        - {line}")
        print(f"{'PASS' if result['database_restored'] else 'FAIL'}  database restored to scratch database")
        print(f"{'PASS' if result['tables_match'] else 'FAIL'}  table row counts match     : "
              f"{result['tables_checked']} tables")
        if result.get("table_mismatches"):
            for table, diff in list(result["table_mismatches"].items())[:10]:
                print(f"        - {table}: expected {diff['expected']}, got {diff['actual']}")
        print(f"\nRESULT: {'backup VERIFIED' if result['ok'] else 'backup NOT verified'}")
        return 0 if result["ok"] else 1
    except Exception as exc:
        print(f"FAIL  restore aborted: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
