"""Real automatic speech recognition (Phase 1).

A genuine ASR back-end via ``faster-whisper`` (CTranslate2 Whisper), running
locally. It returns timestamped segments and a language identification, so an
analyst can click a transcript line and seek the player to the second it was
spoken. Speakers are *not* identified — only turn boundaries are marked.

If ``faster-whisper`` is not installed, :func:`available` is ``False`` and
:func:`transcribe` returns ``None``. The caller then tries a configured cloud
provider (Groq Whisper) and, failing that, records an explicit "ASR unavailable"
observation. A transcript is never invented to look like a real reading.

The model is loaded lazily and cached for the process; it is chosen by
``ASR_MODEL`` (default ``base``) and can be pinned with ``ASR_DEVICE`` /
``ASR_COMPUTE_TYPE``.
"""
from __future__ import annotations

import logging
import os
import subprocess
import tempfile
import threading
from dataclasses import dataclass, field
from pathlib import Path

from app.observability import metrics
from app.services import capabilities

logger = logging.getLogger(__name__)

SAMPLE_RATE = 16000

ASR_MODEL = os.environ.get("KAUTILYA_ASR_MODEL", "base")
ASR_DEVICE = os.environ.get("KAUTILYA_ASR_DEVICE", "cpu")
ASR_COMPUTE_TYPE = os.environ.get("KAUTILYA_ASR_COMPUTE_TYPE", "int8")

_lock = threading.Lock()
_model = None
_model_loaded = False


@dataclass
class AsrSegment:
    start: float
    end: float
    text: str


@dataclass
class AsrResult:
    text: str
    segments: list[AsrSegment] = field(default_factory=list)
    language: str | None = None
    language_probability: float | None = None
    engine: str = "faster-whisper"
    model: str = ASR_MODEL


def available() -> bool:
    return capabilities.detect()["faster_whisper"]


def _load_model():
    global _model, _model_loaded
    if _model_loaded:
        return _model
    with _lock:
        if _model_loaded:
            return _model
        _model_loaded = True
        if not available():
            _model = None
            return None
        try:  # pragma: no cover - depends on the heavy runtime dependency
            from faster_whisper import WhisperModel

            _model = WhisperModel(ASR_MODEL, device=ASR_DEVICE, compute_type=ASR_COMPUTE_TYPE)
        except Exception as exc:
            logger.warning("faster-whisper model load failed: %s", exc)
            _model = None
    return _model


def _decode_pcm(audio_bytes: bytes, filename: str):
    """Decode arbitrary audio/container bytes to 16 kHz mono float32 via FFmpeg.

    PyAV — the decoder ``faster-whisper`` uses internally — must match that
    library's exact API and breaks across ``av`` releases. Decoding here with
    the FFmpeg binary we already require and handing Whisper a numpy array keeps
    ASR independent of the ``av`` version. Returns ``None`` if FFmpeg is absent.
    """
    binary = capabilities.ffmpeg_path()
    if not binary:
        return None
    try:
        import numpy as np  # noqa: PLC0415

        with tempfile.NamedTemporaryFile(suffix=Path(filename or "audio.bin").suffix or ".bin", delete=False) as handle:
            handle.write(audio_bytes)
            src = handle.name
        try:
            proc = subprocess.run(
                [binary, "-v", "quiet", "-i", src, "-vn",
                 "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"],
                capture_output=True, timeout=300,
            )
        finally:
            try:
                os.unlink(src)
            except Exception:
                pass
        if proc.returncode != 0 or not proc.stdout:
            return None
        pcm = np.frombuffer(proc.stdout, dtype=np.int16)
        return pcm.astype(np.float32) / 32768.0
    except Exception as exc:
        logger.info("FFmpeg audio decode failed: %s", exc)
        return None


def transcribe(audio_bytes: bytes, filename: str = "audio.wav", *, language: str | None = None) -> AsrResult | None:
    """Transcribe audio locally. Returns ``None`` when ASR is unavailable."""
    model = _load_model()
    if model is None:
        metrics.observe_asr(False, unavailable=True)
        return None
    audio = _decode_pcm(audio_bytes, filename)
    if audio is None or audio.size == 0:
        logger.info("No decodable audio for ASR.")
        metrics.observe_asr(False)
        return None
    try:
        segments_iter, info = model.transcribe(audio, beam_size=5, language=language, vad_filter=True)
        segments = [
            AsrSegment(start=round(seg.start, 3), end=round(seg.end, 3), text=(seg.text or "").strip())
            for seg in segments_iter
            if (seg.text or "").strip()
        ]
    except Exception as exc:
        logger.info("ASR transcription failed: %s", exc)
        metrics.observe_asr(False)
        return None

    metrics.observe_asr(True)
    return AsrResult(
        text=" ".join(seg.text for seg in segments).strip(),
        segments=segments,
        language=getattr(info, "language", None),
        language_probability=round(float(getattr(info, "language_probability", 0.0) or 0.0), 3),
        model=ASR_MODEL,
    )


def status() -> dict:
    return {
        "available": available(),
        "model": ASR_MODEL,
        "device": ASR_DEVICE,
        "compute_type": ASR_COMPUTE_TYPE,
    }
