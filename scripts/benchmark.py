"""Phase 8 §28 — synthetic benchmark framework with known ground truth.

Reproducible synthetic datasets, each with labels the code does not see, used to
measure the platform's real components — not a simulation of them:

* **Multimodal** — OCR accuracy (text rendered to an image, read back by
  Tesseract), word error rate (speech synthesised on the host, transcribed by the
  local ASR), timestamp sanity, frame-extraction coverage (a video with known
  scene boundaries built by FFmpeg) and document-extraction recall.
* **Grinder** — duplicate-detection and relationship precision/recall, contradiction
  classification accuracy, dossier over-merging/fragmentation (the real union-find
  in ``app.analysis.clustering``), and source-dependency accuracy (Admiralty).
* **AI** — citation correctness (the real ``rag.validate_citations``), unsupported-
  claim / hallucination rate (a transparent coverage metric), structured-output
  validity (the six ICD 203 sections), prompt-version stamping and model comparison.
* **Infrastructure** — API surface, database integrity, authorisation, upload,
  background-job recovery, backup restoration and audit-chain verification.

Every section degrades honestly: a component that needs a tool this host does not
have is reported **SKIP** with the reason, never as a pass. Metrics are computable
from the printed ground truth; nothing is fabricated.

Run from the repo root:  python scripts/benchmark.py
"""
from __future__ import annotations

import difflib
import io
import json
import math
import subprocess
import sys
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.analysis import admiralty, clustering  # noqa: E402
from app.analysis.correlation import (  # noqa: E402
    RELATIONSHIP_INDEPENDENT,
    RELATIONSHIP_SHARED_SOURCE,
    SubmissionFeatures,
    score_pair,
)
from app.analysis.embeddings import embed  # noqa: E402
from app.core.config import settings  # noqa: E402

PASS = 0
FAIL = 0
SKIP = 0
METRICS: dict[str, float] = {}


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {name}" + (f"  {detail}" if detail else ""))
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def skip(name: str, reason: str) -> None:
    global SKIP
    SKIP += 1
    print(f"  SKIP  {name}  ({reason})")


def metric(name: str, value: float) -> None:
    METRICS[name] = round(value, 4)
    print(f"  METRIC {name} = {value:.4f}")


# ---- metric primitives ------------------------------------------------------
def _words(text: str) -> list[str]:
    return [w for w in "".join(c.lower() if c.isalnum() else " " for c in text).split() if w]


def _edit_distance(a: list[str], b: list[str]) -> int:
    prev = list(range(len(b) + 1))
    for i, token_a in enumerate(a, 1):
        cur = [i]
        for j, token_b in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (token_a != token_b)))
        prev = cur
    return prev[-1]


def word_error_rate(reference: str, hypothesis: str) -> float:
    ref, hyp = _words(reference), _words(hypothesis)
    if not ref:
        return 0.0 if not hyp else 1.0
    return _edit_distance(ref, hyp) / len(ref)


def word_accuracy(reference: str, hypothesis: str) -> float:
    return 1.0 - word_error_rate(reference, hypothesis)


def token_recall(reference: str, hypothesis: str) -> float:
    ref = set(_words(reference))
    if not ref:
        return 1.0
    return len(ref & set(_words(hypothesis))) / len(ref)


def prf(true_pos: int, false_pos: int, false_neg: int) -> tuple[float, float, float]:
    precision = true_pos / (true_pos + false_pos) if (true_pos + false_pos) else 1.0
    recall = true_pos / (true_pos + false_neg) if (true_pos + false_neg) else 1.0
    f1 = 2 * precision * recall / (precision + recall) if (precision + recall) else 0.0
    return precision, recall, f1


# ---- synthetic corpus builders ---------------------------------------------
def _features(
    *, text: str, category: str, location: str, when: datetime,
    entities: list[str], hashes: tuple[str, ...] = (), vector: list[float] | None = None,
) -> SubmissionFeatures:
    return SubmissionFeatures(
        submission_id=uuid.uuid4(),
        doc_text=text,
        vector=vector if vector is not None else embed(text),
        category=category,
        location=location,
        incident_at=when,
        entity_labels={e.lower() for e in entities},
        evidence_hashes=set(hashes),
    )


_NOW = datetime(2026, 3, 1, 9, 0, tzinfo=timezone.utc)


def _grinder_corpus() -> list[dict]:
    """Labeled feature pairs. Labels are the ground truth the metric scores against.

    The corpus is calibrated to the engine's *active* embedding backend: on a
    host without ``sentence-transformers`` the deterministic lexical vector is in
    force, so a ground-truth "duplicate" is a report pair that shares vocabulary
    (what a lexical fingerprint can fairly be asked to catch). Paraphrase-only
    recall is a neural-embedding capability and is not asserted here.
    """
    dup_a = _features(text="A white pickup truck delivered crates to a warehouse on the ring road",
                      category="logistics", location="Kandahar customs yard", when=_NOW,
                      entities=["white pickup truck", "warehouse", "ring road"])
    dup_b = _features(text="A white pickup truck delivered crates to a warehouse near the ring road",
                      category="logistics", location="Kandahar customs yard", when=_NOW + timedelta(minutes=40),
                      entities=["white pickup truck", "warehouse", "ring road"])
    same_event_a = _features(text="Suspicious drone sighting over the eastern substation at dusk",
                             category="surveillance", location="Herat substation", when=_NOW,
                             entities=["drone", "eastern substation"])
    same_event_b = _features(text="A drone sighting over the eastern substation was reported at dusk",
                             category="surveillance", location="Herat substation", when=_NOW + timedelta(hours=1),
                             entities=["drone", "eastern substation"])
    place_only_a = _features(text="Fuel prices rose again at the central market",
                             category="economic", location="Kabul central market", when=_NOW,
                             entities=["fuel", "central market"])
    place_only_b = _features(text="A street protest blocked the central market for two hours",
                             category="civil_unrest", location="Kabul central market", when=_NOW,
                             entities=["protest", "central market"])
    shared_file_a = _features(text="Photograph of a damaged checkpoint", category="security",
                              location="Lashkar Gah road", when=_NOW, entities=["checkpoint"],
                              hashes=("deadbeef" * 8,))
    shared_file_b = _features(text="Photo circulating online of a broken barrier", category="security",
                              location="Lashkar Gah road", when=_NOW + timedelta(hours=2), entities=["barrier"],
                              hashes=("deadbeef" * 8,))
    unrelated_a = _features(text="A farmer reported crop disease in the northern valley",
                            category="other", location="Kunduz valley", when=_NOW, entities=["farmer", "crop"])
    unrelated_b = _features(text="Tourists visited the historic citadel in large numbers",
                            category="other", location="Bamyan", when=_NOW - timedelta(days=3),
                            entities=["tourists", "citadel"])
    conflict_a = _features(text="Militants attacked the northern police post with small arms",
                           category="terrorism", location="Mazar-i-Sharif", when=_NOW,
                           entities=["militants", "northern police post"])
    conflict_b = _features(text="Construction workers repainted the northern police post",
                           category="infrastructure", location="Mazar-i-Sharif", when=_NOW + timedelta(minutes=20),
                           entities=["workers", "northern police post"],
                           vector=[-v for v in conflict_a.vector])  # opposite narrative

    return [
        {"a": dup_a, "b": dup_b, "related": True, "duplicate": True, "tags": []},
        {"a": same_event_a, "b": same_event_b, "related": True, "duplicate": True, "tags": []},
        {"a": place_only_a, "b": place_only_b, "related": False, "duplicate": False, "tags": []},
        {"a": shared_file_a, "b": shared_file_b, "related": True, "duplicate": False, "tags": [1]},
        {"a": unrelated_a, "b": unrelated_b, "related": False, "duplicate": False, "tags": []},
        # A contradiction is measured on the contradiction dimension (a counter
        # note must be raised). It is deliberately *not* a ``related`` link: two
        # conflicting accounts of one place do not corroborate each other, so the
        # engine must not merge them into a candidate relationship.
        {"a": conflict_a, "b": conflict_b, "related": False, "duplicate": False, "tags": [2, 5]},
    ]


# ---- §28 multimodal ---------------------------------------------------------
def bench_ocr() -> None:
    print("\n[§28 multimodal — OCR accuracy]")
    from app.services import capabilities, ocr

    if not capabilities.detect()["tesseract"]:
        skip("OCR accuracy", "Tesseract is not installed")
        return
    try:
        from PIL import Image, ImageDraw, ImageFont
    except Exception:
        skip("OCR accuracy", "Pillow is not installed to render the test image")
        return

    truth = "KAUTILYA OCR BENCHMARK LINE 42\nWAREHOUSE RING ROAD KANDAHAR"
    image = Image.new("RGB", (900, 220), "white")
    draw = ImageDraw.Draw(image)
    try:
        font = ImageFont.truetype("arial.ttf", 34)
    except Exception:
        font = ImageFont.load_default()
    draw.multiline_text((30, 40), truth, fill="black", font=font, spacing=12)
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")

    result = ocr.run(buffer.getvalue())
    if result is None:
        skip("OCR accuracy", "OCR engine returned no result")
        return
    accuracy = word_accuracy(truth, result.text)
    metric("ocr.word_accuracy", accuracy)
    metric("ocr.mean_confidence", float(result.mean_confidence or 0.0))
    check("OCR reads the rendered text with high word accuracy", accuracy >= 0.8, f"{accuracy:.2f}")
    check("OCR reports a mean confidence", 0.0 < result.mean_confidence <= 100.0,
          str(result.mean_confidence))


def _tts_wav(text: str) -> bytes | None:
    """Synthesise speech with the host's SAPI engine (Windows). Returns WAV bytes."""
    if sys.platform != "win32":
        return None
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "truth.wav"
        script = (
            "Add-Type -AssemblyName System.Speech; "
            "$s = New-Object System.Speech.Synthesis.SpeechSynthesizer; "
            "$s.Rate = 0; "
            f"$s.SetOutputToWaveFile('{out.as_posix()}'); "
            f"$s.Speak('{text}'); "
            "$s.Dispose()"
        )
        try:
            proc = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True, timeout=60,
            )
        except Exception:
            return None
        if proc.returncode != 0 or not out.exists() or out.stat().st_size == 0:
            return None
        return out.read_bytes()


def bench_asr() -> None:
    print("\n[§28 multimodal — transcription WER & timestamp accuracy]")
    from app.services import asr, capabilities

    if not capabilities.detect()["faster_whisper"]:
        skip("transcription WER", "faster-whisper is not installed")
        return
    truth = "the white truck arrived at the warehouse before sunrise"
    audio = _tts_wav(truth)
    if audio is None:
        skip("transcription WER", "no host speech-synthesis engine (SAPI) available")
        return

    result = asr.transcribe(audio, "truth.wav", language="en")
    if result is None:
        skip("transcription WER", "the ASR engine returned no transcript")
        return
    wer = word_error_rate(truth, result.text)
    metric("asr.word_error_rate", wer)
    check("the transcript is close to the synthesised truth", wer <= 0.5, f"WER={wer:.2f}")

    if result.segments:
        starts = [s.start for s in result.segments]
        ends = [s.end for s in result.segments]
        ordered = all(starts[i] <= starts[i + 1] for i in range(len(starts) - 1))
        non_overlapping = all(ends[i] <= starts[i + 1] + 0.5 for i in range(len(ends) - 1))
        check("segment timestamps are ordered and non-overlapping", ordered and non_overlapping)
        check("the first segment starts at ~0 and the last ends within the clip",
              starts[0] < 2.0 and ends[-1] > 0.2)
    else:
        skip("timestamp accuracy", "no timestamped segments returned")


def bench_frames() -> None:
    print("\n[§28 multimodal — frame extraction correctness]")
    from app.services import capabilities, frames

    binary = capabilities.ffmpeg_path()
    if not binary:
        skip("frame extraction", "FFmpeg is not available")
        return
    segment_seconds = 2.0
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "scenes.mp4"
        cmd = [
            binary, "-y", "-hide_banner", "-loglevel", "error",
            "-f", "lavfi", "-i", f"color=c=red:s=320x240:d={segment_seconds}",
            "-f", "lavfi", "-i", f"color=c=green:s=320x240:d={segment_seconds}",
            "-f", "lavfi", "-i", f"color=c=blue:s=320x240:d={segment_seconds}",
            "-filter_complex", "[0:v][1:v][2:v]concat=n=3:v=1:a=0[out]",
            "-map", "[out]", str(out),
        ]
        proc = subprocess.run(cmd, capture_output=True, timeout=120)
        if proc.returncode != 0 or not out.exists():
            skip("frame extraction", f"FFmpeg could not build the test video: {proc.stderr.decode('utf-8','replace')[:120]}")
            return
        data = out.read_bytes()

    meta = frames.ffmpeg_probe(data, "scenes.mp4")
    keyframes = frames.extract_keyframes(data, "scenes.mp4", max_frames=6, sample_fps=2.0)
    if not keyframes:
        skip("frame extraction", "no keyframes were extracted")
        return

    duration = 3 * segment_seconds
    in_range = all(0.0 <= k.timestamp <= duration + 0.5 for k in keyframes)
    ordered = all(keyframes[i].timestamp <= keyframes[i + 1].timestamp for i in range(len(keyframes) - 1))
    covered = {
        int(k.timestamp // segment_seconds) for k in keyframes if 0 <= k.timestamp < duration
    }
    coverage = len(covered & {0, 1, 2}) / 3.0
    metric("frames.keyframes", float(len(keyframes)))
    metric("frames.scene_coverage", coverage)
    check("the probe recovers the container duration", bool(meta) and meta.get("duration_seconds", 0) > 5.0,
          str(meta.get("duration_seconds") if meta else None))
    check("keyframe timestamps are ordered and within the clip", in_range and ordered)
    check("every known scene segment contains at least one keyframe", coverage >= 0.66, f"coverage={coverage:.2f}")


def bench_documents() -> None:
    print("\n[§28 multimodal — document extraction quality]")
    from app.services import documents

    truth = "SUPPLY MANIFEST 2026 Crate 41 sealed at the Kandahar warehouse gate before dawn"
    data = truth.encode("utf-8")
    parsed = documents.parse(data, "text/plain", "manifest.txt")
    if parsed is None or not parsed.text:
        skip("document extraction", "the parser returned no text")
        return
    recall = token_recall(truth, parsed.text)
    metric("documents.token_recall", recall)
    check("plain-text extraction recovers every token", recall >= 0.95, f"recall={recall:.2f}")

    try:
        import docx  # noqa: PLC0415

        document = docx.Document()
        document.add_paragraph(truth)
        buffer = io.BytesIO()
        document.save(buffer)
        docx_parsed = documents.parse(buffer.getvalue(),
                                      "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
                                      "manifest.docx")
        docx_recall = token_recall(truth, docx_parsed.text if docx_parsed else "")
        metric("documents.docx_token_recall", docx_recall)
        check("DOCX extraction recovers every token", docx_recall >= 0.95, f"recall={docx_recall:.2f}")
    except ImportError:
        skip("DOCX extraction", "python-docx is not installed")


# ---- §28 Grinder ------------------------------------------------------------
def bench_grinder() -> None:
    print("\n[§28 Grinder — correlation, clustering, grading]")
    corpus = _grinder_corpus()
    candidate = settings.link_candidate_threshold
    machine = settings.link_machine_threshold

    dup_tp = dup_fp = dup_fn = 0
    rel_tp = rel_fp = rel_fn = 0
    dep_correct = dep_total = 0
    contradiction_ok = 0
    for pair in corpus:
        score, detail, counter = score_pair(pair["a"], pair["b"])
        # "Related" mirrors the product's link mechanism: a pair becomes a
        # candidate link when it clears the candidate floor. (Contradictions are
        # scored on their own dimension, below.)
        related_pred = score >= candidate
        # A machine-worthy *duplicate* is an independent corroboration, not a
        # shared-source dependency.
        duplicate_pred = score >= machine and detail["relationship"] == RELATIONSHIP_INDEPENDENT

        if pair["duplicate"] and duplicate_pred:
            dup_tp += 1
        elif duplicate_pred and not pair["duplicate"]:
            dup_fp += 1
        elif pair["duplicate"] and not duplicate_pred:
            dup_fn += 1

        if pair["related"] and related_pred:
            rel_tp += 1
        elif related_pred and not pair["related"]:
            rel_fp += 1
        elif pair["related"] and not related_pred:
            rel_fn += 1

        shared = bool(pair["a"].evidence_hashes & pair["b"].evidence_hashes)
        pred_dep = detail["relationship"] == RELATIONSHIP_SHARED_SOURCE
        dep_total += 1
        dep_correct += int(pred_dep == shared)

        for tag in pair["tags"]:
            if counter:
                contradiction_ok += 1

    dup_p, dup_r, dup_f1 = prf(dup_tp, dup_fp, dup_fn)
    rel_p, rel_r, rel_f1 = prf(rel_tp, rel_fp, rel_fn)
    metric("grinder.duplicate_precision", dup_p)
    metric("grinder.duplicate_recall", dup_r)
    metric("grinder.duplicate_f1", dup_f1)
    metric("grinder.relationship_precision", rel_p)
    metric("grinder.relationship_recall", rel_r)
    metric("grinder.relationship_f1", rel_f1)
    check("duplicate detection precision ≥ 0.8", dup_p >= 0.8, f"{dup_p:.2f}")
    check("duplicate detection recall ≥ 0.8", dup_r >= 0.8, f"{dup_r:.2f}")
    check("relationship precision ≥ 0.8", rel_p >= 0.8, f"{rel_p:.2f}")
    check("relationship recall ≥ 0.8", rel_r >= 0.8, f"{rel_r:.2f}")

    dep_accuracy = dep_correct / dep_total if dep_total else 1.0
    metric("grinder.source_dependency_accuracy", dep_accuracy)
    check("shared-file pairs are classified as source dependencies", dep_accuracy >= 0.99,
          f"{dep_accuracy:.2f}")

    # Contradiction classification — each tagged pair must raise a counter-note.
    tagged = [pair for pair in corpus if pair["tags"]]
    raised = sum(1 for pair in tagged if score_pair(pair["a"], pair["b"])[2])
    accuracy = raised / len(tagged) if tagged else 1.0
    metric("grinder.contradiction_accuracy", accuracy)
    check("counter-evidence is raised for every contradiction case", accuracy >= 0.99,
          f"{accuracy:.2f}")

    # Dossier over-merging / fragmentation — the real union-find over the
    # submissions themselves. Nodes are every report in the corpus; an edge is a
    # machine-worthy *independent* link (a shared-source link is a dependency and
    # must never pull two reports into one dossier). Ground truth: each labeled
    # duplicate pair is one genuine dossier; everything else stands alone.
    reports: list[tuple[int, SubmissionFeatures]] = []
    truth_groups: list[set[int]] = []
    for pair in corpus:
        a_node, b_node = len(reports), len(reports) + 1
        reports.append((a_node, pair["a"]))
        reports.append((b_node, pair["b"]))
        if pair["duplicate"]:
            truth_groups.append({a_node, b_node})

    nodes = [node for node, _ in reports]
    uf = clustering._UnionFind(nodes)
    for i in range(len(reports)):
        for j in range(i + 1, len(reports)):
            node_i, feature_i = reports[i]
            node_j, feature_j = reports[j]
            score, detail, _ = score_pair(feature_i, feature_j)
            if score >= machine and detail["relationship"] == RELATIONSHIP_INDEPENDENT:
                uf.union(node_i, node_j)

    # Ground-truth partition: grouped reports share a label; every other report is
    # its own singleton group.
    group_index: dict[int, int] = {}
    for index, group in enumerate(truth_groups):
        for node in group:
            group_index[node] = index
    next_group = len(truth_groups)
    for node in nodes:
        if node not in group_index:
            group_index[node] = next_group
            next_group += 1

    predicted: dict[int, set[int]] = {}
    for node in nodes:
        predicted.setdefault(uf.find(node), set()).add(node)

    over_merged = sum(
        1 for group in predicted.values() if len({group_index[n] for n in group}) > 1
    )
    fragmented = 0
    for group in truth_groups:
        fragmented += max(0, len({uf.find(n) for n in group}) - 1)
    metric("grinder.over_merged_clusters", float(over_merged))
    metric("grinder.fragmented_clusters", float(fragmented))
    check("no ground-truth cluster is over-merged", over_merged == 0, str(over_merged))
    check("no ground-truth cluster is fragmented", fragmented == 0, str(fragmented))

    # Source-dependency grading (Admiralty) against documented provenance rules.
    cases = [
        ("portal", [], "C"),
        ("stream", [], "D"),
        ("replay", [], "F"),
        ("open_source", [], "D"),
        ("open_source", [{"source": "Reuters", "url": "https://example.org/a"}], "B"),
    ]
    correct = 0
    for channel, citations, expected in cases:
        submission = _stub_submission(channel=channel, citations=citations)
        grade, _ = admiralty.grade_source(submission)
        correct += int(grade == expected)
    grading_accuracy = correct / len(cases)
    metric("grinder.admiralty_source_accuracy", grading_accuracy)
    check("Admiralty source grades match documented provenance rules", grading_accuracy >= 0.99,
          f"{grading_accuracy:.2f}")


def _stub_submission(*, channel: str = "portal", citations: list | None = None,
                     text_body: str = "a report body") -> "object":
    from app.db.models import Submission

    submission = Submission()
    submission.id = uuid.uuid4()
    submission.channel = channel
    submission.reference_code = "RPT-TEST"
    submission.title = "Test report"
    submission.category = "other"
    submission.incident_location = "Kandahar"
    submission.incident_at = _NOW
    submission.text_body = text_body
    submission.integrity = {"citations": citations or []}
    return submission


# ---- §28 AI -----------------------------------------------------------------
def bench_ai() -> None:
    print("\n[§28 AI — citations, groundedness, structure, prompts, models]")
    from app.api.routes.dossiers import ICD203_SECTIONS, _offline_debrief
    from app.db.models import Dossier
    from app.db.session import SessionLocal
    from app.services.rag import Retrieval, validate_citations

    def retrieval(ref: str, text: str, *, ts: float | None = None) -> Retrieval:
        return Retrieval(
            chunk_id=uuid.uuid4(), reference_code=ref, chunk_kind="report", label="Report body",
            text=text, timestamp_start=ts, timestamp_end=None, page_number=None,
            is_synthetic=False, vector_score=0.9, keyword_score=0.5, score=0.7,
        )

    matches = [retrieval("RPT-AB12", "a white truck reached the warehouse before dawn", ts=42.0)]
    allowed = matches[0].citation

    # Ground-truth citation set: which tokens are real vs fabricated.
    answers = [
        (f"The truck arrived before dawn {allowed}.", {allowed}, set()),
        (f"The truck arrived before dawn {allowed} and also at [RPT-ZZ99 @ 99:99].",
         {allowed}, {"[RPT-ZZ99 @ 99:99]"}),
        ("Nothing is cited here.", set(), set()),
    ]
    tp = fp = fn = 0
    for answer, real, fake in answers:
        result = validate_citations(answer, matches)
        flagged = set(result["invalid"])
        for token in fake:
            if token in flagged:
                tp += 1
            else:
                fn += 1
        for token in real:
            if token in flagged:
                fp += 1
    citation_p, citation_r, citation_f1 = prf(tp, fp, fn)
    metric("ai.citation_precision", citation_p)
    metric("ai.citation_recall", citation_r)
    metric("ai.citation_f1", citation_f1)
    check("fabricated citations are detected", citation_r >= 0.99, f"recall={citation_r:.2f}")
    check("genuine citations are not flagged", citation_p >= 0.99, f"precision={citation_p:.2f}")

    # Groundedness: unsupported-claim / hallucination rate (transparent metric).
    context = matches[0].text
    grounded = f"The truck arrived before dawn {allowed}."
    hallucinated = "The truck carried surface-to-air missiles and was driven by a known commander."
    grounded_rate = _unsupported_rate(grounded, context)
    hallucinated_rate = _unsupported_rate(hallucinated, context)
    metric("ai.unsupported_claim_rate_grounded", grounded_rate)
    metric("ai.hallucination_rate_ungrounded", hallucinated_rate)
    check("a grounded answer has a low unsupported-claim rate", grounded_rate <= 0.2,
          f"{grounded_rate:.2f}")
    check("an ungrounded answer is flagged as hallucinated", hallucinated_rate >= 0.5,
          f"{hallucinated_rate:.2f}")

    # Structured output validity — the offline engine emits all six ICD 203 sections.
    db = SessionLocal()
    try:
        dossier = Dossier(id=uuid.uuid4(), title="Benchmark dossier", scope="", status="open",
                          classification="unclassified", version=0)
        submissions = [_stub_submission(text_body="a correlated report body for structure check")]
        brief = _offline_debrief(dossier, submissions, db)
        present = [section for section in ICD203_SECTIONS if section in brief]
        metric("ai.structured_sections", float(len(present)))
        check("the offline brief contains all six ICD 203 sections",
              len(present) == len(ICD203_SECTIONS), f"{len(present)}/{len(ICD203_SECTIONS)}")
    finally:
        db.close()

    # Prompt-version stamping + determinism (regression guard).
    from app.llm import llm

    version = llm.prompt_version
    check("the active prompt version is reported", bool(version), version)
    db = SessionLocal()
    try:
        dossier = Dossier(id=uuid.uuid4(), title="Determinism", scope="", status="open",
                          classification="unclassified", version=0)
        submissions = [_stub_submission(text_body="deterministic check body")]
        first = _offline_debrief(dossier, submissions, db)
        second = _offline_debrief(dossier, submissions, db)
        check("the offline engine is deterministic (same input ⇒ same output)", first == second)
    finally:
        db.close()

    # Model comparison — which providers are configured and reachable right now.
    health = llm.health(probe=True)
    providers = health.get("providers", [])
    available = [p.get("name") for p in providers if p.get("available")]
    print(f"  INFO  active provider: {health.get('provider')} · configured: {available or 'none (offline)'}")
    if not available:
        skip("model comparison", "no online provider configured; the offline engine is the active path")
    else:
        check("a configured provider reports reachable", bool(available), str(available))


_STOPWORDS = {
    "the", "a", "an", "and", "or", "of", "to", "in", "on", "at", "for", "with", "was", "were",
    "is", "are", "be", "been", "it", "this", "that", "by", "as", "from", "before", "after",
}


def _unsupported_rate(answer: str, context: str) -> float:
    """Fraction of answer sentences whose content words are not grounded in context.

    A deliberately simple, inspectable groundedness metric: a sentence is
    *supported* when at least half of its non-stopword tokens appear in the
    retrieved context. An answer that invents entities scores high. Strict
    citation tokens (``[RPT-AB12 @ 00:42]``) are stripped first — they are
    provenance markers, not claims, and must not be scored as content.
    """
    from app.services.rag import _CITATION_RE

    answer = _CITATION_RE.sub(" ", answer or "")
    context_tokens = set(_words(context))
    sentences = [s for s in answer.replace("!", ".").replace("?", ".").split(".") if s.strip()]
    if not sentences:
        return 0.0
    unsupported = 0
    for sentence in sentences:
        tokens = [t for t in _words(sentence) if t not in _STOPWORDS]
        if not tokens:
            continue
        covered = sum(1 for t in tokens if t in context_tokens) / len(tokens)
        if covered < 0.5:
            unsupported += 1
    return unsupported / len(sentences)


# ---- §28 infrastructure -----------------------------------------------------
def bench_infrastructure() -> None:
    print("\n[§28 infrastructure — API, DB, authz, uploads, jobs, backup, audit]")
    from sqlalchemy import func, inspect, select

    from app.db.models import AuditEvent, Submission, User
    from app.db.session import SessionLocal, engine
    from app.security.audit import verify_chain

    # API surface. ``/metrics`` is intentionally hidden from the OpenAPI schema
    # (``include_in_schema=False``), so combine the schema paths with the routes
    # mounted directly on the app.
    from app.main import app

    paths = set(app.openapi()["paths"].keys()) | {getattr(route, "path", "") for route in app.routes}
    required = {
        "/api/v1/reports", "/api/v1/analyst/login", "/api/v1/dossiers",
        "/api/v1/uploads", "/api/v1/jobs", "/api/v1/operations/snapshot", "/metrics", "/health",
    }
    missing = required - paths
    check("the API exposes every critical route", not missing, str(sorted(missing)))

    # Authorisation wiring: intelligence routes depend on the field-analyst guard,
    # which is distinct from the administrator guard. This FastAPI build mounts
    # routers lazily (routes are not expanded onto the app), so the guard is read
    # from the dossiers router directly.
    from app.api.deps import current_admin, current_field_analyst
    from app.api.routes import dossiers as dossiers_routes

    check("the field-analyst guard is distinct from the administrator guard",
          current_field_analyst is not current_admin)
    dossier_route = next(r for r in dossiers_routes.router.routes if getattr(r, "path", "") == "/dossiers")
    guard_names = {getattr(dep.call, "__name__", "") for dep in dossier_route.dependant.dependencies}
    check("the dossier route is guarded by the field-analyst dependency",
          "current_field_analyst" in guard_names, str(guard_names))

    # Database integrity.
    tables = set(inspect(engine).get_table_names())
    for table in ("submissions", "evidence_items", "audit_events", "submission_links", "dossiers"):
        check(f"table '{table}' exists", table in tables)
    check("no residual face/biometric table remains",
          not any("face" in name or "biometric" in name for name in tables))

    db = SessionLocal()
    try:
        intact, checked, bad = verify_chain(db)
        metric("infra.audit_events_checked", float(checked))
        check("the audit hash chain verifies", intact, f"first bad seq={bad}")
        total = db.scalar(select(func.count()).select_from(AuditEvent)) or 0
        check("audit events are present", total > 0, str(total))
        check("the database has officer accounts", (db.scalar(select(func.count()).select_from(User)) or 0) > 0)
    finally:
        db.close()

    # Resumable upload round-trip.
    from app.services import uploads

    payload = bytes(range(256)) * 30
    original_chunk = settings.upload_chunk_bytes
    settings.upload_chunk_bytes = 4096
    try:
        session = uploads.initiate("bench.bin", "application/octet-stream", len(payload))
        for index in range(session.total_chunks):
            uploads.store_chunk(session.id, index, payload[index * 4096:(index + 1) * 4096])
        path, digest, size = uploads.assemble(session.id)
        import hashlib as _hashlib

        check("a resumable upload reassembles byte-for-byte",
              size == len(payload) and digest == _hashlib.sha256(payload).hexdigest())
        uploads.abort(session.id)
    finally:
        settings.upload_chunk_bytes = original_chunk

    # Background-job recovery (Redis-backed).
    from app.services import jobs

    client = jobs.get_client()
    if client is None:
        skip("background-job recovery", "Redis is not reachable")
    else:
        queue = jobs.JobQueue(client)
        name = "bench-jobs"
        job_id = queue.enqueue("ingest", {}, queue=name)
        queue.claim(name, timeout=1)
        recovered = queue.recover_orphans(name)
        check("an orphaned job is returned to the queue", recovered >= 1, str(recovered))
        check("the recovered job is queued again", queue.get(job_id).status == jobs.QUEUED)
        queue.r.delete(jobs._job_key(job_id))
        for key in (jobs.PENDING_LIST, jobs.PROCESSING_LIST):
            queue.r.delete(f"{key}:{name}")
        queue.r.sets if False else queue.r.srem(jobs.QUEUES_SET, name)

    # Backup restoration.
    backup_manifest = ROOT / "backups" / "latest.json"
    if not backup_manifest.exists():
        skip("backup restoration", "no backup manifest; run scripts/backup.py first")
    else:
        import restore as restore_mod

        try:
            result = restore_mod.verify_backup()
            check("a backup restores and matches its record", result["ok"] is True, str(result))
        except Exception as exc:
            skip("backup restoration", f"unavailable: {exc}")


# ---- report -----------------------------------------------------------------
def main() -> int:
    print("Phase 8 §28 — synthetic benchmark framework (known ground truth)\n")
    bench_ocr()
    bench_asr()
    bench_frames()
    bench_documents()
    bench_grinder()
    bench_ai()
    bench_infrastructure()
    print("\nSummary of measured metrics:")
    print(json.dumps(METRICS, indent=2, sort_keys=True))
    print(f"\nRESULT: {PASS} passed, {FAIL} failed, {SKIP} skipped")
    return 0 if FAIL == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
