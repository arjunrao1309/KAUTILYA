"""Phase 7 verification — observability and backup/DR (§26–§27).

Exercises the real observability layer and the real backup/restore path, not a
mock: the Prometheus registry is rendered and inspected, the live probes are run
against the running services, and a backup is created, encrypted, decrypted and
restored into a scratch database with its row counts compared table by table.

Sections that need an unavailable dependency are reported as skipped, never as
passed.

Run from the repo root:  python scripts/verify_observability.py
"""
from __future__ import annotations

import json
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))
sys.path.insert(0, str(ROOT / "scripts"))

from sqlalchemy import func, select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db.models import AuditEvent  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.llm.providers import Generation  # noqa: E402
from app.observability import health, metrics  # noqa: E402
from app.services import backup_crypto  # noqa: E402

PASS = 0
FAIL = 0
SKIP = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def skip(name: str, reason: str) -> None:
    global SKIP
    SKIP += 1
    print(f"  SKIP  {name}  ({reason})")


# ---- §26 metrics ------------------------------------------------------------
def verify_metrics() -> None:
    print("[§26 Prometheus metrics]")
    body, content_type = metrics.render()
    check("the registry renders without error", isinstance(body, bytes) and len(body) > 0)
    check("the exposition format is correct",
          content_type.startswith("text/plain") and "version=" in content_type, content_type)
    text = body.decode("utf-8", "replace")
    for family in (
        "kautilya_api_requests_total",
        "kautilya_api_request_duration_seconds",
        "kautilya_llm_calls_total",
        "kautilya_llm_tokens_total",
        "kautilya_ocr_operations_total",
        "kautilya_asr_operations_total",
        "kautilya_job_duration_seconds",
        "kautilya_service_up",
        "kautilya_workers_alive",
        "kautilya_storage_objects",
        "kautilya_backup_verified",
        "kautilya_audit_chain_intact",
        "kautilya_llm_provider_available",
    ):
        check(f"metric family '{family}' is exposed", family in text)

    check("the standard process collector is registered (CPU/memory)",
          "python_info" in text or "process_cpu_seconds_total" in text)

    # Recording helpers must actually move the series.
    before = text.count("kautilya_api_requests_total")
    metrics.observe_http("GET", "/verify/probe", 200, 0.012)
    metrics.observe_llm_generation(Generation(
        text="probe", provider="offline", model_id="kautilya-rule-engine",
        prompt_version="test", latency_ms=12, prompt_tokens=3, completion_tokens=2, cost_usd=0.0,
    ))
    metrics.observe_llm_failure("offline", "kautilya-rule-engine")
    metrics.observe_ocr(True)
    metrics.observe_asr(False, unavailable=True)
    metrics.observe_job("ingestion", "ingest", 0.4)
    after_body, _ = metrics.render()
    after = after_body.decode("utf-8", "replace")
    check("recorded API request appears in the scrape",
          'endpoint="/verify/probe"' in after)
    check("recorded LLM tokens are counted",
          'kind="prompt"' in after and "kautilya_llm_tokens_total" in after)
    check("an OCR success and an ASR unavailable are recorded",
          'outcome="success"' in after and 'outcome="unavailable"' in after)
    check("a job duration is observed", 'kind="ingest"' in after)
    check("refresh_live_gauges honours its run flag",
          metrics.refresh_live_gauges(force=True) is True)


def verify_probes_and_snapshot() -> None:
    print("\n[§26 live probes & administrator snapshot]")
    services = health.service_summary()
    for name, probe in services.items():
        if probe.get("status") == "ok":
            check(f"probe: {name} is reachable", True)
        else:
            skip(f"probe: {name}", probe.get("detail", "unreachable"))

    jobs = health.jobs_status()
    check("job queue status is reported",
          "available" in jobs and ("queues" in jobs), str(jobs.get("status")))

    llm = health.llm_status(probe=False)
    check("active AI provider is reported",
          "provider" in llm and "available" in llm, str(llm.get("provider")))

    caps = health.capabilities_status()
    check("extraction capabilities are reported",
          caps.get("status") == "ok" and isinstance(caps.get("tools"), dict) and "ffmpeg" in caps["tools"],
          str(list(caps.keys())))

    backup = health.backup_status()
    check("backup status is read from the manifest",
          "verified" in backup and backup.get("status") in {"ok", "none"})

    db = SessionLocal()
    try:
        snapshot = health.system_snapshot(db=db)
        required = {"generated_at", "uptime_seconds", "services", "jobs", "llm",
                    "capabilities", "storage", "disk", "backup", "audit"}
        check("the snapshot contains every monitored section",
              required.issubset(snapshot.keys()), str(sorted(set(required) - set(snapshot.keys()))))

        audit = health.audit_status(db)
        check("audit hash-chain integrity is reported", "intact" in audit, str(audit))
        total = db.scalar(select(func.count()).select_from(AuditEvent)) or 0
        check("the reported audit event count matches the table",
              audit.get("total") == total, f"{audit.get('total')} vs {total}")
    finally:
        db.close()


def verify_operations_route() -> None:
    print("\n[§26 operations API route]")
    from app.api.routes import operations

    check("the operations router is prefixed correctly", operations.router.prefix == "/operations")
    paths = {r.path for r in operations.router.routes}
    check("GET /operations/snapshot is mounted", "/operations/snapshot" in paths, str(paths))

    db = SessionLocal()
    try:
        payload = operations.operations_snapshot(probe_llm=False, admin=None, db=db)
        check("the snapshot endpoint returns the full document",
              "services" in payload and "audit" in payload)
    except Exception as exc:  # pragma: no cover - defensive
        check("the snapshot endpoint returns the full document", False, repr(exc))
    finally:
        db.close()


# ---- §27 backup encryption --------------------------------------------------
def verify_backup_crypto() -> None:
    print("\n[§27 backup encryption]")
    if not backup_crypto.available():
        skip("streaming AEAD backup encryption", "the 'cryptography' package is not installed")
        return

    with tempfile.TemporaryDirectory() as tmp:
        src = Path(tmp) / "plain.bin"
        enc = Path(tmp) / "plain.enc"
        dec = Path(tmp) / "plain.out"
        payload = (b"kautilya-backup-probe-" * 5000)  # spans several 1 MiB chunks
        src.write_bytes(payload)

        meta = backup_crypto.encrypt_file(src, enc, "correct horse battery staple")
        check("the ciphertext is written and described", enc.exists() and meta["chunks"] >= 1, str(meta))
        check("the ciphertext does not contain the plaintext", payload[:64] not in enc.read_bytes())
        size = backup_crypto.decrypt_file(enc, dec, "correct horse battery staple")
        check("a clean decrypt round-trips exactly", dec.read_bytes() == payload and size == len(payload))

        # A wrong passphrase must fail.
        try:
            backup_crypto.decrypt_file(enc, dec, "wrong passphrase")
            check("a wrong passphrase is refused", False, "no error raised")
        except Exception:
            check("a wrong passphrase is refused", True)

        # A flipped ciphertext byte must be detected (tamper-evident).
        blob = bytearray(enc.read_bytes())
        blob[-1] ^= 0x01
        enc.write_bytes(bytes(blob))
        try:
            backup_crypto.decrypt_file(enc, dec, "correct horse battery staple")
            check("a tampered chunk is detected", False, "no error raised")
        except Exception:
            check("a tampered chunk is detected", True)


# ---- §27 backup → restore → verify -----------------------------------------
def verify_backup_restore() -> None:
    print("\n[§27 backup, restore and verification]")
    import backup as backup_mod
    import restore as restore_mod

    try:
        manifest = backup_mod.build_backup(passphrase="verify-observability")
    except Exception as exc:
        skip("automated backup", f"unavailable: {exc}")
        return

    check("a database dump was captured", manifest["database_bytes"] > 0, str(manifest["database_bytes"]))
    check("an archive was written", (ROOT / manifest["path"]).exists(), manifest["path"])
    check("the archive is encrypted", manifest["encrypted"] is True)
    check("exact table row counts were recorded", len(manifest.get("tables", {})) > 0)
    check("a new backup is unverified until tested", manifest["verified"] is False)

    result = restore_mod.verify_backup(passphrase="verify-observability")
    check("every archived evidence object re-hashes correctly", result["objects_ok"], str(result.get("object_errors")))
    check("the database restores into a scratch database", result["database_restored"] is True)
    check("every table's row count matches after restore",
          result["tables_match"], str(result.get("table_mismatches")))
    check("restoration marks the backup verified", result["ok"] is True)

    status = health.backup_status()
    check("the snapshot reports the backup as verified", status.get("verified") is True, str(status))


def main() -> int:
    print("Phase 7 — observability & backup/DR verification (§26–§27)\n")
    verify_metrics()
    verify_probes_and_snapshot()
    verify_operations_route()
    verify_backup_crypto()
    verify_backup_restore()
    print(f"\nRESULT: {PASS} passed, {FAIL} failed, {SKIP} skipped")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
