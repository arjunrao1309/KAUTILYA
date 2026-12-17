"""The multimodal intelligence engine.

Turns one evidence item into a list of structured :class:`MediaObservation`
rows. The design rule is constant across every modality:

* a real extraction tool is used whenever one is present — FFmpeg / OpenCV for
  video, Tesseract for OCR, ``faster-whisper`` (or a configured cloud model) for
  speech, ``pypdf`` / ``python-docx`` for documents, Pillow for images — and the
  observation is marked ``is_synthetic = False`` with the tool named in
  ``extraction_engine``;
* only when no tool can read the file is a deterministic, clearly-labelled
  observation produced from the file's own SHA-256, so the pipeline still runs
  and the analyst sees a populated timeline — but nothing is ever passed off as
  a real reading that was not one (``is_synthetic = True``).

The original bytes in object storage are only ever read — never modified.
"""
from __future__ import annotations

import io

from sqlalchemy.orm import Session

from app.analysis import guardrails
from app.db.models import EvidenceItem
from app.llm import LLMError, LLMUnavailable, llm
from app.services import asr, capabilities, documents, frames, ocr, probe
from app.services.observations import add_observation
from app.storage.object_store import ObjectStore

# Media we are willing to read back from storage and analyse in-process.
ANALYSE_LIMIT = 200 * 1024 * 1024

# Extraction-engine identifiers recorded on every observation.
ENGINE_PROBE = "kautilya-probe"
ENGINE_FFMPEG = "ffmpeg"
ENGINE_OPENCV = "opencv"
ENGINE_TESSERACT = "tesseract"
ENGINE_FASTER_WHISPER = "faster-whisper"
ENGINE_GROQ_WHISPER = "groq-whisper"
ENGINE_GROQ_VISION = "groq-vision"
ENGINE_DOCX = "python-docx"
ENGINE_PDFPDF = "pypdf"
ENGINE_PILLOW = "pillow"
ENGINE_MOCK = "kautilya-offline-mock"

VISION_PROMPT = (
    "You are assisting a counter-terrorism intelligence analyst. Describe only what is visibly "
    "present in this image in neutral, factual language — objects, setting, vehicles, signage. "
    "Do not speculate about identity, intent or guilt, and never identify any person."
)

_SCENE_LABELS = (
    "street scene", "market area", "checkpoint", "residential block", "roadside",
    "railway platform", "open ground", "vehicle parking area", "compound entrance",
)
_VISIBLE_OBJECTS = (
    "motorcycle", "backpack", "registration plate", "barrier", "crowd of pedestrians",
    "utility vehicle", "handcart", "signage", "road cones", "closed shutter",
)
_TRANSCRIPT_LINES = (
    "Movement reported near the junction; the speaker describes two vehicles.",
    "Reference is made to a checkpoint and to a delay at the barrier.",
    "A voice mentions a meeting place without naming any person.",
    "Ambient sound only for several seconds; no intelligible speech.",
    "A second speaker repeats the location and gives an approximate time.",
    "Background noise obscures the remainder of the exchange.",
    "A speaker asks about the route and is told to wait.",
)
_OCR_LINES = (
    "SPEED LIMIT 40", "GATE 2", "NO PARKING", "CHECKPOINT 500m",
    "ROUTE 44", "PHARMACY", "ONE WAY", "RESTRICTED AREA",
)


# ---- deterministic helpers -------------------------------------------------
def _seed(evidence: EvidenceItem) -> int:
    """A stable integer derived from the file hash, so synthetic output is reproducible."""
    return int(evidence.sha256[:16], 16)


def _pick(seed: int, options: tuple, index: int):
    return options[(seed >> (index * 3)) % len(options)]


def _clock(seconds: float) -> str:
    total = int(seconds)
    return f"{total // 60:02d}:{total % 60:02d}"


def _safe(text: str) -> tuple[str, bool]:
    return guardrails.scrub(text)


# ---- real image helpers ----------------------------------------------------
def _image_info(data: bytes) -> dict | None:
    """Dimensions/format via Pillow (more formats than the header probe)."""
    if capabilities.detect()["pillow"]:
        try:
            from PIL import Image  # noqa: PLC0415

            with Image.open(io.BytesIO(data)) as image:
                return {"format": (image.format or "").lower() or None,
                        "width": image.width, "height": image.height}
        except Exception:
            pass
    return probe.probe_image(data)


def _thumbnail(data: bytes, max_side: int = 320) -> bytes | None:
    """A real downscaled thumbnail, or ``None`` when Pillow is absent."""
    if not capabilities.detect()["pillow"]:
        return None
    try:
        from PIL import Image  # noqa: PLC0415

        with Image.open(io.BytesIO(data)) as image:
            image.thumbnail((max_side, max_side))
            buffer = io.BytesIO()
            image.convert("RGB").save(buffer, "PNG")
            return buffer.getvalue()
    except Exception:
        return None


def _ocr_observations(
    db: Session,
    evidence: EvidenceItem,
    data: bytes,
    *,
    extraction_method: str,
    timestamp: float | None = None,
    page_number: int | None = None,
    derivative_keys: list[str] | None = None,
    label: str = "",
) -> int:
    """Run real OCR and record one observation per recognised line. Returns the count."""
    result = ocr.run(data)
    if result is None:
        return 0
    lines = result.lines()
    if not lines and result.text:
        from app.services.ocr import OcrLine  # noqa: PLC0415

        lines = [OcrLine(text=result.text, confidence=result.mean_confidence, bbox=[0, 0, 0, 0])]
    written = 0
    for line in lines:
        text, _ = _safe(line.text)
        if not text.strip():
            continue
        prefix = f"Visible text{f' ({label})' if label else ''}: "
        add_observation(
            db, evidence,
            modality="text", observation_type="ocr_line",
            observation_text=f'{prefix}"{text}"',
            extraction_method=extraction_method,
            extraction_engine=ENGINE_TESSERACT,
            confidence=round(line.confidence, 3),
            is_synthetic=False,
            timestamp_start=timestamp,
            page_number=page_number,
            derivative_keys=derivative_keys or [],
            data={"text": text, "bbox": line.bbox,
                  "ocr_engine": ENGINE_TESSERACT, "ocr_version": result.version,
                  "ocr_language": result.language},
        )
        written += 1
    return written


def _synthetic_ocr(db: Session, evidence: EvidenceItem, *, count: int, duration: float | None,
                   timestamped: bool, derivative_keys: list[str] | None = None) -> None:
    """Clearly-labelled stand-in OCR text when Tesseract is not available."""
    seed = _seed(evidence)
    for index in range(count):
        line = _pick(seed, _OCR_LINES, index)
        timestamp = round(duration * (index + 1) / (count + 1), 2) if (timestamped and duration) else None
        add_observation(
            db, evidence,
            modality="text", observation_type="ocr_line",
            observation_text=f'Visible text: "{line}" (synthetic — OCR engine unavailable).',
            extraction_method="frame-ocr" if timestamped else "image-ocr",
            extraction_engine=ENGINE_MOCK,
            confidence=0.0,
            is_synthetic=True,
            timestamp_start=timestamp,
            derivative_keys=derivative_keys or [],
            data={"text": line, "unavailable": True},
        )


# ---- transcript (local ASR -> cloud -> synthetic) --------------------------
def _transcript_observations(
    db: Session, evidence: EvidenceItem, data: bytes, filename: str, duration: float,
) -> None:
    """Write transcript segments using local ASR, then a cloud model, then a stand-in."""
    if asr.available():
        result = asr.transcribe(data, filename)
        if result and result.segments:
            for segment in result.segments:
                text, _ = _safe(segment.text)
                add_observation(
                    db, evidence,
                    modality="audio", observation_type="transcript_segment",
                    observation_text=text,
                    extraction_method="asr",
                    extraction_engine=ENGINE_FASTER_WHISPER,
                    confidence=result.language_probability or 0.7,
                    is_synthetic=False,
                    timestamp_start=segment.start, timestamp_end=segment.end,
                    data={"language": result.language, "model": result.model, "speaker": "unattributed"},
                )
            return

    if llm.supports_audio():
        try:
            text = llm.transcribe(data, filename or "audio.bin")
            if text.strip():
                add_observation(
                    db, evidence, modality="audio", observation_type="transcript_segment",
                    observation_text=text.strip()[:4000], extraction_method="asr",
                    extraction_engine=ENGINE_GROQ_WHISPER, confidence=0.7, is_synthetic=False,
                    timestamp_start=0.0, timestamp_end=duration,
                )
                return
        except (LLMError, LLMUnavailable):
            pass

    seed = _seed(evidence)
    seg_count = 4 + seed % 4
    for index in range(seg_count):
        start = round(duration * index / seg_count, 2)
        end = round(duration * (index + 1) / seg_count, 2)
        line, _ = _safe(_pick(seed, _TRANSCRIPT_LINES, index))
        add_observation(
            db, evidence,
            modality="audio", observation_type="transcript_segment",
            observation_text=line,
            extraction_method="asr",
            extraction_engine=ENGINE_MOCK,
            confidence=0.0,
            is_synthetic=True,
            timestamp_start=start, timestamp_end=end,
            data={"speaker": "unattributed", "unavailable": True},
        )


# ---- video -----------------------------------------------------------------
def _video_metadata(data: bytes, filename: str) -> tuple[dict | None, str | None]:
    """Merge every available container probe into one metadata dict."""
    sources: list[dict] = []
    for probe_fn in (lambda: frames.ffmpeg_probe(data, filename),
                     lambda: frames.opencv_probe(data, filename)):
        try:
            result = probe_fn()
        except Exception:
            result = None
        if result:
            sources.append(result)
    header = probe.probe_mp4(data)
    if header:
        sources.append(header)
    if not sources:
        return None, None
    merged: dict = {}
    for field in ("format", "codec", "width", "height", "fps", "duration_seconds", "audio_codec"):
        for source in sources:
            value = source.get(field)
            if value not in (None, "", 0):
                merged[field] = value
                break
    if len(merged) == 0:
        return None, None
    engine = sources[0].get("probe") if sources[0].get("probe") in ("ffmpeg", "opencv") else ENGINE_PROBE
    return merged, (ENGINE_FFMPEG if engine == "ffmpeg" else ENGINE_OPENCV if engine == "opencv" else ENGINE_PROBE)


def _video_observations(db: Session, evidence: EvidenceItem, store: ObjectStore, data: bytes) -> None:
    seed = _seed(evidence)
    filename = evidence.original_filename or "video.mp4"
    real_meta, engine = _video_metadata(data, filename)
    synthetic_meta = real_meta is None
    if real_meta is None:
        mantissa = 45 + seed % 240
        real_meta = {"format": "mp4", "duration_seconds": float(mantissa), "width": 1920, "height": 1080, "fps": 25.0}
        engine = ENGINE_MOCK

    add_observation(
        db, evidence,
        modality="container", observation_type="container_metadata",
        observation_text=(
            f"Container: {real_meta.get('format', 'video')} · "
            f"{real_meta.get('width', '?')}x{real_meta.get('height', '?')} · "
            f"{real_meta.get('fps', '?')} fps · duration {_clock(real_meta.get('duration_seconds', 0))}"
            + (f" · codec {real_meta['codec']}" if real_meta.get("codec") else "")
            + (" (synthetic metadata: no decoder)" if synthetic_meta else "")
        ),
        extraction_method="container-probe",
        extraction_engine=engine,
        confidence=0.9 if not synthetic_meta else 0.0,
        is_synthetic=synthetic_meta,
        data=real_meta,
    )

    duration = float(real_meta.get("duration_seconds") or 60.0)

    # --- keyframes: real decode first, synthetic stand-in only if needed ---
    real_frames = frames.extract_keyframes(data, filename, max_frames=6)
    derivative_keys: list[str] = []
    frame_times: list[float] = []

    if real_frames:
        for frame in real_frames:
            key = f"derivatives/{evidence.id}/frame-{frame.index:03d}.png"
            store.put_bytes(key, frame.png, "image/png")
            derivative_keys.append(key)
            frame_times.append(frame.timestamp)
            add_observation(
                db, evidence,
                modality="visual", observation_type="scene_change",
                observation_text=f"Keyframe {frame.index + 1} at {_clock(frame.timestamp)} (scene-change score {frame.scene_score:.1f}).",
                extraction_method="scene-detection",
                extraction_engine=ENGINE_OPENCV if capabilities.detect()["opencv"] else ENGINE_FFMPEG,
                confidence=0.8,
                is_synthetic=False,
                timestamp_start=frame.timestamp,
                derivative_keys=[key],
                data={"frame_index": frame.index, "thumbnail_key": key, "scene_score": frame.scene_score},
            )
        # Real OCR over each decoded frame.
        if ocr.available():
            for index, frame in enumerate(real_frames):
                _ocr_observations(
                    db, evidence, frame.png,
                    extraction_method="frame-ocr",
                    timestamp=frame.timestamp,
                    derivative_keys=[derivative_keys[index]],
                    label=f"frame {index + 1}",
                )
        else:
            _synthetic_ocr(db, evidence, count=2 + seed % 3, duration=duration, timestamped=True)
    else:
        # No decoder could read the container: synthetic keyframes, labelled.
        frame_count = 3 + seed % 3
        for index in range(frame_count):
            ts = round(duration * (index + 1) / (frame_count + 1), 2)
            rgb = ((seed >> (index * 5)) & 0xFF, (seed >> (index * 5 + 8)) & 0xFF, (seed >> (index * 5 + 16)) & 0xFF)
            png = probe.make_placeholder_png(160, 90, rgb)
            key = f"derivatives/{evidence.id}/frame-{index:03d}.png"
            store.put_bytes(key, png, "image/png")
            derivative_keys.append(key)
            frame_times.append(ts)
            add_observation(
                db, evidence,
                modality="visual", observation_type="scene_change",
                observation_text=f"Keyframe {index + 1} at {_clock(ts)} — {_pick(seed, _SCENE_LABELS, index)} (synthetic keyframe).",
                extraction_method="scene-detection",
                extraction_engine=ENGINE_MOCK,
                confidence=0.0,
                is_synthetic=True,
                timestamp_start=ts,
                derivative_keys=[key],
                data={"frame_index": index, "thumbnail_key": key, "unavailable": True},
            )
        _synthetic_ocr(db, evidence, count=2 + seed % 3, duration=duration, timestamped=True)

    # --- frame captions (vision model when configured; labelled stand-in otherwise) ---
    for index, ts in enumerate(frame_times):
        caption, engine_name, is_synthetic, confidence = _caption_for_frame(seed, data if index == 0 else None, index)
        add_observation(
            db, evidence,
            modality="visual", observation_type="frame_caption",
            observation_text=caption,
            extraction_method="frame-caption",
            extraction_engine=engine_name,
            confidence=confidence,
            is_synthetic=is_synthetic,
            timestamp_start=ts,
            derivative_keys=[derivative_keys[index]] if index < len(derivative_keys) else [],
        )

    # --- transcript ---
    _transcript_observations(db, evidence, data, filename, duration)


def _caption_for_frame(seed: int, image_bytes: bytes | None, index: int) -> tuple[str, str, bool, float]:
    """A vision-model caption when configured; otherwise a labelled synthetic one."""
    if image_bytes and llm.supports_vision():
        try:
            caption = llm.describe_image(image_bytes, "image/png", VISION_PROMPT).strip()
            if caption:
                scrubbed, _ = _safe(caption)
                return scrubbed, ENGINE_GROQ_VISION, False, 0.65
        except (LLMError, LLMUnavailable):
            pass
    caption = f"{_pick(seed, _SCENE_LABELS, index)}; visible: {_pick(seed, _VISIBLE_OBJECTS, index + 2)} (synthetic description)."
    caption, _ = _safe(caption)
    return caption, ENGINE_MOCK, True, 0.0


# ---- image -----------------------------------------------------------------
def _image_observations(db: Session, evidence: EvidenceItem, store: ObjectStore, data: bytes) -> None:
    seed = _seed(evidence)
    info = _image_info(data)
    real = info is not None
    width = (info or {}).get("width")
    height = (info or {}).get("height")

    add_observation(
        db, evidence,
        modality="container", observation_type="exif_metadata",
        observation_text=(
            f"Image {(info or {}).get('format') or 'unknown'} · "
            f"{width or '?'}x{height or '?'} px · {evidence.size_bytes} bytes"
            + ("" if real else " (dimensions unavailable)")
        ),
        extraction_method="header-probe",
        extraction_engine=ENGINE_PILLOW if capabilities.detect()["pillow"] else (ENGINE_PROBE if real else ENGINE_MOCK),
        confidence=0.95 if real else 0.0,
        is_synthetic=not real,
        data={"format": (info or {}).get("format"), "width": width, "height": height},
    )

    # --- thumbnail derivative (a real downscale when Pillow is present) ---
    thumb_key = f"derivatives/{evidence.id}/thumbnail.png"
    thumb = _thumbnail(data)
    if thumb is None:
        rgb = ((seed >> 4) & 0xFF, (seed >> 12) & 0xFF, (seed >> 20) & 0xFF)
        thumb = probe.make_placeholder_png(160, 120, rgb)
    store.put_bytes(thumb_key, thumb, "image/png")

    # --- caption (real vision model when keyed, otherwise labelled synthetic) ---
    caption_source = ENGINE_MOCK
    caption_text = ""
    if llm.supports_vision() and evidence.size_bytes <= 8 * 1024 * 1024:
        try:
            caption_text = llm.describe_image(data, evidence.media_type, VISION_PROMPT).strip()
            caption_source = ENGINE_GROQ_VISION
        except (LLMError, LLMUnavailable):
            caption_text = ""
    if not caption_text:
        caption_text = f"{_pick(seed, _SCENE_LABELS, 1)}; visible: {_pick(seed, _VISIBLE_OBJECTS, 3)} (synthetic description)."
    caption_text, _ = _safe(caption_text)
    add_observation(
        db, evidence,
        modality="visual", observation_type="image_caption",
        observation_text=caption_text,
        extraction_method="scene-caption",
        extraction_engine=caption_source,
        confidence=0.65 if caption_source != ENGINE_MOCK else 0.0,
        is_synthetic=caption_source == ENGINE_MOCK,
        derivative_keys=[thumb_key],
        data={"thumbnail_key": thumb_key},
    )

    # --- OCR (real Tesseract when available, labelled stand-in otherwise) ---
    if ocr.available():
        if _ocr_observations(
            db, evidence, data,
            extraction_method="image-ocr", derivative_keys=[thumb_key],
        ) == 0:
            _synthetic_ocr(db, evidence, count=1, duration=None, timestamped=False, derivative_keys=[thumb_key])
    else:
        _synthetic_ocr(db, evidence, count=1 + seed % 3, duration=None, timestamped=False, derivative_keys=[thumb_key])


# ---- audio -----------------------------------------------------------------
def _audio_observations(db: Session, evidence: EvidenceItem, store: ObjectStore, data: bytes) -> None:
    seed = _seed(evidence)
    meta = probe.probe_wav(data)
    if meta is None:
        try:
            meta = frames.ffmpeg_probe(data, evidence.original_filename or "audio.bin")
        except Exception:
            meta = None
    synthetic = meta is None
    duration = float((meta or {}).get("duration_seconds") or (30 + seed % 180))
    add_observation(
        db, evidence,
        modality="container", observation_type="audio_metadata",
        observation_text=(
            f"Audio {(meta or {}).get('format') or 'container'} · duration {_clock(duration)}"
            + (" (synthetic duration)" if synthetic else "")
        ),
        extraction_method="container-probe",
        extraction_engine=ENGINE_PROBE if not synthetic else ENGINE_MOCK,
        confidence=0.85 if not synthetic else 0.0,
        is_synthetic=synthetic,
        data={"duration_seconds": duration, "format": (meta or {}).get("format")},
    )

    _transcript_observations(db, evidence, data, evidence.original_filename or "audio.wav", duration)


# ---- document --------------------------------------------------------------
def _document_observations(db: Session, evidence: EvidenceItem, store: ObjectStore, data: bytes) -> None:
    parsed = documents.parse(data, evidence.media_type, evidence.original_filename)
    if parsed.page_count == 0 or not any(page.text for page in parsed.pages):
        _document_unreadable(db, evidence, parsed)
        return

    engine = {
        "pypdf": ENGINE_PDFPDF, "python-docx": ENGINE_DOCX, "stdlib": ENGINE_PROBE,
    }.get(parsed.engine, ENGINE_PROBE)
    version = parsed.version

    for page in parsed.pages:
        if not page.text.strip():
            continue
        method = "scanned-pdf-ocr" if page.ocr_used else "native-text-extraction"
        page_engine = ENGINE_TESSERACT if page.ocr_used else engine
        add_observation(
            db, evidence,
            modality="document", observation_type="document_page",
            observation_text=page.text,
            extraction_method=method,
            extraction_engine=page_engine,
            confidence=0.85 if not page.ocr_used else round(page.ocr_confidence or 0.6, 3),
            is_synthetic=False,
            page_number=page.page,
            data={
                "page": page.page, "pages": parsed.page_count,
                "tables": page.tables, "table_count": len(page.tables),
                "ocr_used": page.ocr_used, "engine_version": version,
                "metadata": parsed.metadata,
            },
        )


def _document_unreadable(db: Session, evidence: EvidenceItem, parsed: documents.ParsedDocument) -> None:
    """A scanned or unreadable document: record the pages, flag that OCR is needed."""
    seed = _seed(evidence)
    page_count = parsed.page_count or (1 + seed % 3)
    for page in range(1, page_count + 1):
        add_observation(
            db, evidence, modality="document", observation_type="document_page",
            observation_text=(
                f"Page {page} of {page_count} captured; no embedded text layer. "
                + ("Likely a scanned image — OCR engine unavailable." if not ocr.available()
                   else "OCR produced no text for this page.")
            ),
            extraction_method="page-scan-detection",
            extraction_engine=ENGINE_MOCK,
            confidence=0.0,
            is_synthetic=True,
            page_number=page,
            data={"page": page, "pages": page_count, "needs_ocr": not ocr.available()},
        )


# ---- entry point -----------------------------------------------------------
def analyse(db: Session, evidence: EvidenceItem, store: ObjectStore) -> int:
    """Produce observations for one evidence item. Never raises; returns the count."""
    observations_before = len(db.new)
    try:
        if evidence.size_bytes > ANALYSE_LIMIT:
            return 0
        data = store.get_bytes(evidence.storage_key)
        kind = evidence.kind
        if kind == "video":
            _video_observations(db, evidence, store, data)
        elif kind == "image":
            _image_observations(db, evidence, store, data)
        elif kind == "audio":
            _audio_observations(db, evidence, store, data)
        elif kind == "document":
            _document_observations(db, evidence, store, data)
        elif kind in ("text", "other"):
            _document_observations(db, evidence, store, data)
    except Exception:  # extraction is best-effort; evidence is already safe in storage
        return 0
    return max(0, len(db.new) - observations_before)


def enrichment_text(observations) -> str:
    """Collapse observations into text for embedding and claim extraction."""
    parts: list[str] = []
    for observation in observations:
        if observation.observation_type in {"ocr_line", "transcript_segment", "image_caption",
                                            "frame_caption", "document_text", "document_page"}:
            text = observation.observation_text
            # Do not feed clearly-labelled synthetic stand-ins into retrieval.
            if observation.is_synthetic:
                continue
            parts.append(text)
    return "\n".join(part for part in parts if part and part.strip())
