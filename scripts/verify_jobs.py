"""Phase 5 verification — background processing and upload reliability (§20–§21).

Runs against the real services: the live Redis for the job queue, the real
filesystem for resumable upload sessions, the live database and object store for
evidence intake. Sections that need an unavailable dependency (Redis, S3, the
database) are reported as skipped rather than failed.

* §20 job queue: enqueue, idempotency, claim/dispatch, progress, retries,
  dead-lettering, cancellation, worker heartbeats and orphan recovery;
* §20 job API: the inspection endpoints the workstation calls;
* §21 content validation: declared MIME vs the bytes actually uploaded;
* §21 malware scanning: the clamd client and the reject/quarantine policy;
* §21 resumable uploads: chunked staging, resume information and integrity.

Run from the repo root:  python scripts/verify_jobs.py
"""
from __future__ import annotations

import hashlib
import io
import sys
import uuid
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from sqlalchemy import select  # noqa: E402

from app.core.config import settings  # noqa: E402
from app.db.models import EvidenceItem, Submission, User  # noqa: E402
from app.db.session import SessionLocal  # noqa: E402
from app.services import antivirus, file_validation, jobs, uploads  # noqa: E402
from app.services import job_handlers  # noqa: E402,F401  (registers ingest/embed/reindex/cluster)
from app.services.evidence_intake import EvidenceRejected, store_evidence  # noqa: E402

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


# ---- §21 content validation -------------------------------------------------
def verify_file_validation() -> None:
    print("[§21 content validation]")
    pdf = b"%PDF-1.7\n" + b"x" * 64
    png = b"\x89PNG\r\n\x1a\n" + b"rest"
    jpeg = b"\xff\xd8\xff\xe0" + b"rest"
    mp4 = b"\x00\x00\x00\x18ftypmp42" + b"rest"
    zipf = b"PK\x03\x04" + b"rest"
    text = b"a plain report body\n"
    blob = bytes(range(1, 40))

    v = file_validation.validate(pdf, "application/pdf", len(pdf), max_bytes=10_000)
    check("a PDF is detected as a PDF", v.detected_type == "application/pdf" and v.ok, str(v))
    v = file_validation.validate(png, "image/png", len(png), max_bytes=10_000)
    check("a PNG is detected as an image", v.detected_kind == "image" and v.ok)
    v = file_validation.validate(jpeg, "image/jpeg", len(jpeg), max_bytes=10_000)
    check("a JPEG is detected as an image", v.detected_type == "image/jpeg" and v.ok)
    v = file_validation.validate(mp4, "video/mp4", len(mp4), max_bytes=10_000)
    check("an MP4 is detected as video", v.detected_kind == "video" and v.ok)
    v = file_validation.validate(zipf, "application/zip", len(zipf), max_bytes=10_000)
    check("a ZIP/OOXML is detected as a document", v.detected_kind == "document" and v.ok)
    v = file_validation.validate(text, "text/plain", len(text), max_bytes=10_000)
    check("plain text is detected as text", v.detected_kind == "text" and v.ok)

    # A PDF masquerading as a PNG must be refused.
    v = file_validation.validate(pdf, "image/png", len(pdf), max_bytes=10_000)
    check("a mislabelled file is refused", not v.ok and "does not match" in (v.reason or ""), str(v.reason))
    # An empty file is refused.
    v = file_validation.validate(b"", "text/plain", 0, max_bytes=10_000)
    check("an empty file is refused", not v.ok)
    # An oversize file is refused before any transfer.
    v = file_validation.validate(text, "text/plain", 20_000, max_bytes=10_000)
    check("an oversize file is refused", not v.ok)
    # An unclassifiable blob under a generic type is accepted but warned about.
    v = file_validation.validate(blob, "application/octet-stream", len(blob), max_bytes=10_000)
    check("an unclassifiable generic upload is accepted with a warning",
          v.ok and v.warnings, str(v.warnings))


# ---- §21 malware scanning ---------------------------------------------------
def verify_antivirus() -> None:
    print("\n[§21 malware scanning]")
    result = antivirus.scan_bytes(b"nothing dangerous here")
    if not settings.clamav_enabled:
        check("scanning reports 'unavailable' when clamd is not configured",
              result.status == "unavailable", result.status)
        check("a disabled scan never claims the file is clean", not result.ok)
        check("antivirus.available() is False when disabled", antivirus.available() is False)
    elif antivirus.available():
        check("a benign buffer scans clean", result.ok, result.status)
        eicar = (b"X5O!P%@AP[4\\PZX54(P^)7CC)7}$EICAR-STANDARD-ANTIVIRUS-TEST-FILE!$H+H*")
        infected = antivirus.scan_bytes(eicar)
        check("the EICAR test string is detected", infected.is_infected, infected.status)
    else:
        skip("live clamd scan", "clamav_enabled=true but clamd is unreachable")


# ---- §21 resumable uploads --------------------------------------------------
def verify_uploads() -> None:
    print("\n[§21 resumable uploads]")
    payload = bytes(range(256)) * 40  # 10240 bytes
    chunk = 4096
    original_chunk = settings.upload_chunk_bytes
    settings.upload_chunk_bytes = chunk
    session = uploads.initiate("big.bin", "application/octet-stream", len(payload))
    total = session.total_chunks
    check("session reports the chunk size and count",
          session.chunk_bytes == chunk and total == 3, str(total))

    # Upload chunks out of order, and re-send one to prove a retry is safe.
    pieces = [payload[i : i + chunk] for i in range(0, len(payload), chunk)]
    uploads.store_chunk(session.id, 2, pieces[2])
    uploads.store_chunk(session.id, 0, pieces[0])
    uploads.store_chunk(session.id, 0, pieces[0])  # duplicate retry
    mid = uploads.get(session.id)
    check("resume information lists the missing chunk",
          mid.received == [0, 2] and 1 in (set(range(total)) - set(mid.received)), str(mid.received))

    # Assembling before it is complete must fail.
    try:
        uploads.assemble(session.id)
        check("assembling an incomplete upload is refused", False, "no error raised")
    except uploads.UploadError as exc:
        check("assembling an incomplete upload is refused", exc.code == "incomplete", exc.code)

    uploads.store_chunk(session.id, 1, pieces[1])
    path, digest, size = uploads.assemble(session.id)
    check("the assembled file matches the original size", size == len(payload), str(size))
    check("the assembled file matches the original bytes", path.read_bytes() == payload)
    check("the assembled checksum is correct", digest == hashlib.sha256(payload).hexdigest())

    # A declared checksum that does not match must be caught.
    bad = uploads.initiate("bad.bin", "application/octet-stream", len(pieces[0]), checksum="0" * 64)
    uploads.store_chunk(bad.id, 0, pieces[0])
    try:
        uploads.assemble(bad.id)
        check("a checksum mismatch is caught", False, "no error raised")
    except uploads.UploadError as exc:
        check("a checksum mismatch is caught", exc.code == "integrity", exc.code)
    uploads.abort(bad.id)

    check("aborting a session removes its staged bytes",
          uploads.abort(session.id) and not (uploads._session_dir(session.id).exists()))
    check("cleaning up expired sessions runs",
          isinstance(uploads.cleanup_expired(), int))
    settings.upload_chunk_bytes = original_chunk


# ---- §20 job queue ----------------------------------------------------------
def _redis_queue():
    client = jobs.get_client()
    return jobs.JobQueue(client) if client is not None else None


def verify_job_queue() -> None:
    print("\n[§20 job queue]")
    queue_obj = _redis_queue()
    if queue_obj is None:
        skip("job queue mechanics", "Redis is not reachable")
        return

    queue = "verify-jobs"
    idem = f"verify-{uuid.uuid4().hex}"
    job_id = queue_obj.enqueue("ingest", {"submission_id": "x"}, queue=queue, idempotency_key=idem,
                               target_type="submission", target_id="x")
    again = queue_obj.enqueue("ingest", {"submission_id": "x"}, queue=queue, idempotency_key=idem)
    check("enqueueing with the same idempotency key returns the same job", job_id == again)

    job = queue_obj.get(job_id)
    check("a new job is queued with zero attempts",
          job is not None and job.status == jobs.QUEUED and job.attempts == 0, str(job.status))

    claimed = queue_obj.claim(queue, timeout=1)
    check("a worker claims the queued job", claimed == job_id, str(claimed))
    queue_obj.start(job_id, "verifier-worker", attempts=1)
    queue_obj.set_progress(job_id, 55, "halfway")
    job = queue_obj.get(job_id)
    check("progress and running status are recorded",
          job.status == jobs.RUNNING and job.progress == 55 and job.worker == "verifier-worker",
          f"{job.status}/{job.progress}")
    queue_obj.mark_succeeded(job_id, queue, {"ok": True})
    job = queue_obj.get(job_id)
    check("a finished job is marked succeeded with its result",
          job.status == jobs.SUCCEEDED and job.result == {"ok": True} and job.progress == 100)

    # Retry then dead-letter.
    retry_id = queue_obj.enqueue("ingest", {}, queue=queue, max_attempts=2)
    queue_obj.claim(queue, timeout=1)
    state = queue_obj.mark_failed_or_retry(retry_id, queue, "boom", attempts=1, max_attempts=2)
    check("a first failure schedules a retry", state == jobs.QUEUED)
    check("the retry is on the delayed set", queue_obj.r.zcard(f"{jobs.RETRY_ZSET}:{queue}") >= 1)
    queue_obj.mark_failed_or_retry(retry_id, queue, "boom again", attempts=2, max_attempts=2)
    check("exhausting attempts dead-letters the job",
          queue_obj.get(retry_id).status == jobs.DEAD)

    # Cancellation flag.
    cancel_id = queue_obj.enqueue("ingest", {}, queue=queue)
    check("a cancel request is recorded", queue_obj.request_cancel(cancel_id) and queue_obj.is_cancelled(cancel_id))
    queue_obj.claim(queue, timeout=1)  # pull it out of the pending list
    queue_obj.mark_cancelled(cancel_id, queue, "done")
    check("a terminal job cannot be cancelled again", not queue_obj.request_cancel(cancel_id))

    # Worker health and orphan recovery.
    queue_obj.register_worker("verify-worker", [queue])
    queue_obj.heartbeat("verify-worker")
    workers = queue_obj.workers()
    check("a registered worker is reported alive",
          any(w["worker_id"] == "verify-worker" and w["alive"] for w in workers), str(workers))

    orphan = queue_obj.enqueue("ingest", {}, queue=queue)
    check("the orphan-to-be is claimed into processing", queue_obj.claim(queue, timeout=1) == orphan)
    queue_obj.deregister_worker("verify-worker")
    recovered = queue_obj.recover_orphans(queue)
    check("an orphaned job is returned to the queue", recovered >= 1, str(recovered))
    check("the recovered job is queued again", queue_obj.get(orphan).status == jobs.QUEUED)

    check("queue stats list the queue with depths", any(s["queue"] == queue for s in queue_obj.stats()))

    # Inline fallback: force the backend to 'inline' and run a handler with no queue.
    original = settings.jobs_backend
    try:
        jobs.register("verify-noop", lambda ctx, payload: {"ok": True, "echo": payload})  # noqa: ARG005
        settings.jobs_backend = "inline"
        outcome = jobs.submit("verify-noop", {"hello": "world"}, queue=queue)
        check("submit falls back to inline execution when configured",
              outcome["mode"] == "inline" and outcome["status"] == jobs.SUCCEEDED
              and outcome["result"]["echo"] == {"hello": "world"}, str(outcome))

        # Auto mode with Redis up but nobody serving this queue: run inline rather
        # than leaving the job queued forever with no worker.
        settings.jobs_backend = "auto"
        outcome = jobs.submit("verify-noop", {"hello": "auto"}, queue=queue)
        check("submit runs inline in auto mode when no live worker serves the queue",
              outcome["mode"] == "inline" and outcome["status"] == jobs.SUCCEEDED
              and outcome["result"]["echo"] == {"hello": "auto"}, str(outcome))

        # Once a live worker serves the queue, auto mode queues the job as usual.
        queue_obj.register_worker("verify-auto-worker", [queue])
        auto_job = None
        try:
            outcome = jobs.submit("verify-noop", {"hello": "worker"}, queue=queue)
            auto_job = outcome.get("job_id")
            check("submit queues in auto mode when a live worker serves the queue",
                  outcome["mode"] == "queued" and auto_job, str(outcome))
        finally:
            queue_obj.deregister_worker("verify-auto-worker")
            if auto_job:
                queue_obj.r.delete(jobs._job_key(auto_job))
                queue_obj.r.lrem(f"{jobs.PENDING_LIST}:{queue}", 1, auto_job)
    finally:
        settings.jobs_backend = original

    # Tidy up this script's keys.
    for jid in (job_id, retry_id, cancel_id, orphan):
        queue_obj.r.delete(jobs._job_key(jid))
    for key in (jobs.PENDING_LIST, jobs.PROCESSING_LIST, jobs.RETRY_ZSET, jobs.DEAD_LIST):
        queue_obj.r.delete(f"{key}:{queue}")
    queue_obj.r.srem(jobs.QUEUES_SET, queue)


# ---- §20 job API ------------------------------------------------------------
def verify_job_api() -> None:
    print("\n[§20 job API]")
    from app.api.routes import jobs as jobs_api

    db = SessionLocal()
    analyst = db.scalars(select(User).where(User.is_active.is_(True))).first()
    if analyst is None:
        skip("job API endpoints", "no officer account in the database")
        db.close()
        return

    listing = jobs_api.list_jobs(analyst=analyst)
    check("the job listing answers", "jobs" in listing)
    stats = jobs_api.job_stats(analyst=analyst)
    check("the stats endpoint reports registered kinds",
          "registered_kinds" in stats and set(stats.get("registered_kinds", [])) >= {"ingest", "embed"},
          str(stats.get("registered_kinds")))
    workers = jobs_api.job_workers(analyst=analyst)
    check("the workers endpoint answers", "workers" in workers)
    check("the kinds endpoint lists the handlers",
          set(jobs_api.job_kinds(analyst=analyst)["kinds"]) >= {"ingest", "embed", "reindex", "cluster"})

    queue_obj = _redis_queue()
    if queue_obj is None:
        skip("job detail and cancellation", "Redis is not reachable")
        db.close()
        return

    job_id = queue_obj.enqueue("ingest", {}, queue="verify-jobs")
    detail = jobs_api.job_detail(job_id, analyst=analyst)
    check("a single job can be inspected", detail["id"] == job_id and detail["kind"] == "ingest")

    admin = db.scalars(select(User).where(User.role == settings.admin_role)).first()
    if admin is None:
        skip("job cancellation endpoint", "no administrator account in the database")
    else:
        result = jobs_api.cancel_job(job_id, analyst=admin, db=db)
        check("an administrator can request cancellation", result["status"] == "cancel_requested")
    queue_obj.r.delete(jobs._job_key(job_id))
    queue_obj.r.delete(f"{jobs.PENDING_LIST}:verify-jobs")
    queue_obj.r.srem(jobs.QUEUES_SET, "verify-jobs")
    db.close()


# ---- §21 evidence intake end-to-end (database + object store) ---------------
def verify_evidence_intake() -> None:
    print("\n[§21 evidence intake: validation + scan + store]")
    try:
        from app.storage.object_store import get_store

        get_store().ensure_bucket()
    except Exception as exc:  # object storage or database unavailable
        skip("evidence intake end-to-end", f"object storage unavailable: {type(exc).__name__}")
        return

    db = SessionLocal()
    submission = Submission(
        id=uuid.uuid4(),
        channel="portal",
        status="received",
        reference_code=f"KA-VERIFY-{uuid.uuid4().hex[:8].upper()}",
        title="verify_jobs intake probe",
        category="other",
        text_body="phase 5 intake verification",
    )
    submission_id = submission.id
    db.add(submission)
    db.flush()

    made: list[EvidenceItem] = []
    patched = False
    original_scan = antivirus.scan_stream
    original_policy = settings.malware_policy
    try:
        # Happy path: a real text file is accepted and its scan verdict recorded.
        item = store_evidence(
            db, submission,
            filename="note.txt", declared_type="text/plain",
            stream=io.BytesIO(b"a genuine evidence note\n"), origin="verify",
        )
        made.append(item)
        check("a valid text file is stored as text evidence", item.kind == "text")
        check("the scan verdict is recorded on the item", "scan" in (item.source_metadata or {}))
        check("the validation verdict is recorded on the item", "validation" in (item.source_metadata or {}))

        # Rejection: content that does not match its declared type.
        try:
            store_evidence(db, submission, filename="fake.png", declared_type="image/png",
                           stream=io.BytesIO(b"%PDF-1.7 not an image"), origin="verify")
            check("a mislabelled upload is rejected at intake", False, "no error raised")
        except EvidenceRejected as exc:
            check("a mislabelled upload is rejected at intake", exc.code == "invalid", exc.code)

        # Policy: an infected upload is rejected under 'reject' ...
        def _infected(stream):  # noqa: ARG001 — mirrors the clamd client signature
            return antivirus.ScanResult(status="infected", signature="Eicar-Test-Signature")

        antivirus.scan_stream = _infected
        patched = True
        settings.malware_policy = "reject"
        try:
            store_evidence(db, submission, filename="virus.bin", declared_type="application/octet-stream",
                           stream=io.BytesIO(b"pretend malware"), origin="verify")
            check("an infected upload is rejected under the reject policy", False, "no error raised")
        except EvidenceRejected as exc:
            check("an infected upload is rejected under the reject policy", exc.code == "malware", exc.code)

        # ... and quarantined (kept but sealed) under the quarantine policy.
        settings.malware_policy = "quarantine"
        quarantined = store_evidence(db, submission, filename="virus2.bin",
                                     declared_type="application/octet-stream",
                                     stream=io.BytesIO(b"pretend malware two"), origin="verify")
        made.append(quarantined)
        check("an infected upload is quarantined under the quarantine policy",
              (quarantined.source_metadata or {}).get("quarantined") is True)

        # Integrity: a wrong expected checksum is caught and nothing is committed.
        try:
            store_evidence(db, submission, filename="sum.txt", declared_type="text/plain",
                           stream=io.BytesIO(b"checksum me"), origin="verify", expected_sha256="0" * 64)
            check("a checksum mismatch at intake is caught", False, "no error raised")
        except EvidenceRejected as exc:
            check("a checksum mismatch at intake is caught", exc.code == "integrity", exc.code)

        db.commit()
    finally:
        if patched:
            antivirus.scan_stream = original_scan
        settings.malware_policy = original_policy
        db.rollback()
        try:
            store = get_store()
            for item in made:
                store.delete(item.storage_key)
        except Exception:
            pass
        db.query(EvidenceItem).filter(EvidenceItem.submission_id == submission_id).delete()
        db.query(Submission).filter(Submission.id == submission_id).delete()
        db.commit()
        db.close()


# ---- §20 worker end-to-end dispatch ----------------------------------------
def _cleanup_submission(db, submission_id: uuid.UUID) -> None:
    """Remove a probe submission and everything the pipeline derived from it."""
    from sqlalchemy import delete, func, or_, select as _select

    from app.db import models

    dossier_id = db.scalar(
        _select(models.Submission.dossier_id).where(models.Submission.id == submission_id)
    )
    db.execute(
        delete(models.SubmissionLink).where(
            or_(
                models.SubmissionLink.submission_a_id == submission_id,
                models.SubmissionLink.submission_b_id == submission_id,
            )
        )
    )
    claim_ids = db.scalars(
        _select(models.Claim.id).where(models.Claim.submission_id == submission_id)
    ).all()
    if claim_ids:
        db.execute(delete(models.ClaimEntity).where(models.ClaimEntity.claim_id.in_(claim_ids)))
    for model in (models.Claim, models.EvidenceChunk, models.SubmissionEmbedding,
                  models.MediaObservation, models.EvidenceItem):
        db.execute(delete(model).where(model.submission_id == submission_id))
    db.execute(delete(models.Submission).where(models.Submission.id == submission_id))
    db.flush()

    # Only remove the dossier if this probe was its sole member.
    if dossier_id is not None:
        remaining = db.scalar(
            _select(func.count()).select_from(models.Submission).where(
                models.Submission.dossier_id == dossier_id
            )
        )
        if not remaining:
            db.execute(delete(models.DossierVersion).where(models.DossierVersion.dossier_id == dossier_id))
            db.execute(delete(models.AnalysisResult).where(models.AnalysisResult.dossier_id == dossier_id))
            db.execute(delete(models.EntityRelationship).where(models.EntityRelationship.dossier_id == dossier_id))
            db.execute(delete(models.Dossier).where(models.Dossier.id == dossier_id))
    db.commit()


def verify_worker_dispatch() -> None:
    print("\n[§20 worker end-to-end dispatch]")
    queue_obj = _redis_queue()
    if queue_obj is None:
        skip("worker dispatches a real ingest job", "Redis is not reachable")
        return
    try:
        from app.storage.object_store import get_store

        get_store().ensure_bucket()
    except Exception as exc:  # object storage unavailable
        skip("worker dispatches a real ingest job", f"object storage unavailable: {type(exc).__name__}")
        return

    from sqlalchemy import func, select as _select

    from app.db import models
    from app.worker import _dispatch

    db = SessionLocal()
    submission = Submission(
        id=uuid.uuid4(),
        channel="api",
        status="received",
        reference_code=f"KA-WRK-{uuid.uuid4().hex[:8].upper()}",
        title="worker dispatch probe",
        category="other",
        incident_location="Kandahar customs yard",
        text_body=(
            "A lone courier was seen moving a sealed crate through the Kandahar "
            "customs yard at first light; the crate carried no manifest."
        ),
    )
    submission_id = submission.id
    db.add(submission)
    db.commit()

    queue = "verify-jobs-worker"
    job_id = queue_obj.enqueue(
        "ingest",
        {"submission_id": str(submission_id)},
        queue=queue,
        idempotency_key=f"verify-worker:{submission_id}",
        target_type="submission",
        target_id=str(submission_id),
    )
    try:
        claimed = queue_obj.claim(queue, timeout=1)
        check("the worker claims the queued ingest job", claimed == job_id, str(claimed))
        _dispatch(queue_obj, queue, job_id, "verify-worker")

        job = queue_obj.get(job_id)
        check("the dispatched job succeeds", job.status == jobs.SUCCEEDED, str(job.error))
        check("the job result names the submission",
              (job.result or {}).get("submission_id") == str(submission_id), str(job.result))
        check("the job reports full progress", job.progress == 100, str(job.progress))

        db.expire_all()
        refreshed = db.get(Submission, submission_id)
        check("the submission reached 'processed'", refreshed.status == "processed", refreshed.status)
        check("the pipeline recorded its stage summary",
              "pipeline" in (refreshed.integrity or {}), str(refreshed.integrity))
        check("an embedding was written for the submission",
              db.scalar(_select(models.SubmissionEmbedding.id).where(
                  models.SubmissionEmbedding.submission_id == submission_id)) is not None)
        check("retrievable chunks were indexed for the submission",
              (db.scalar(_select(func.count()).select_from(models.EvidenceChunk).where(
                  models.EvidenceChunk.submission_id == submission_id)) or 0) > 0)
    finally:
        _cleanup_submission(db, submission_id)
        queue_obj.r.delete(jobs._job_key(job_id))
        for key in (jobs.PENDING_LIST, jobs.PROCESSING_LIST):
            queue_obj.r.delete(f"{key}:{queue}")
        queue_obj.r.srem(jobs.QUEUES_SET, queue)
        db.close()


def main() -> int:
    print("Phase 5 — background processing & upload reliability verification (§20–§21)\n")
    verify_file_validation()
    verify_antivirus()
    verify_uploads()
    verify_job_queue()
    verify_job_api()
    verify_worker_dispatch()
    verify_evidence_intake()
    print(f"\nRESULT: {PASS} passed, {FAIL} failed, {SKIP} skipped")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
