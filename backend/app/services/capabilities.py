"""Runtime capability detection for the multimodal engine.

The engine is built so the platform never *requires* a heavy dependency: when
FFmpeg, Tesseract, OpenCV, pypdf, python-docx, faster-whisper or ChromaDB are
present they are used; when they are not, the engine produces clearly-labelled
deterministic **synthetic** observations instead of failing. This module is the
single place that answers "what can this machine actually do?", and the answer
is surfaced to the API and the analyst UI so a human always knows whether an
observation came from a real tool or from the offline stand-in.

Resolution order for the two native binaries is deliberate: an explicit
environment override first, then the system ``PATH``, then the well-known
install locations (and, for FFmpeg, the binary bundled inside the
``imageio-ffmpeg`` wheel). This lets a real tool be found when the operator
installed it but never added it to ``PATH``.
"""
from __future__ import annotations

import functools
import importlib.util
import os
import shutil
from pathlib import Path


def _module(name: str) -> bool:
    try:
        return importlib.util.find_spec(name) is not None
    except (ImportError, ValueError):
        return False


# Well-known install locations for the native binaries on Windows and POSIX.
_TESSERACT_CANDIDATES = (
    r"C:\Program Files\Tesseract-OCR\tesseract.exe",
    r"C:\Program Files (x86)\Tesseract-OCR\tesseract.exe",
    os.path.expandvars(r"%LOCALAPPDATA%\Tesseract-OCR\tesseract.exe"),
    os.path.expandvars(r"%LOCALAPPDATA%\Programs\Tesseract-OCR\tesseract.exe"),
    "/usr/bin/tesseract",
    "/usr/local/bin/tesseract",
    "/opt/homebrew/bin/tesseract",
)
_FFMPEG_CANDIDATES = (
    "/usr/bin/ffmpeg",
    "/usr/local/bin/ffmpeg",
    "/opt/homebrew/bin/ffmpeg",
)
_FFPROBE_CANDIDATES = (
    "/usr/bin/ffprobe",
    "/usr/local/bin/ffprobe",
    "/opt/homebrew/bin/ffprobe",
)


def _binary(name: str, env_var: str | None = None, candidates: tuple[str, ...] = ()) -> str | None:
    """Resolve a native binary: env override -> PATH -> known install paths."""
    if env_var:
        override = os.environ.get(env_var)
        if override and Path(override).exists():
            return override
    found = shutil.which(name)
    if found:
        return found
    for candidate in candidates:
        if candidate and Path(candidate).exists():
            return candidate
    return None


@functools.lru_cache(maxsize=1)
def _bundled_ffmpeg() -> str | None:
    """The static FFmpeg shipped by the ``imageio-ffmpeg`` wheel, if installed."""
    try:
        import imageio_ffmpeg

        path = imageio_ffmpeg.get_ffmpeg_exe()
        return path if path and Path(path).exists() else None
    except Exception:
        return None


def ffmpeg_path() -> str | None:
    """A usable FFmpeg executable (system, then bundled), or ``None``."""
    return _binary("ffmpeg", "KAUTILYA_FFMPEG", _FFMPEG_CANDIDATES) or _bundled_ffmpeg()


def ffprobe_path() -> str | None:
    """A usable FFprobe executable. Bundled FFmpeg has no ffprobe counterpart."""
    return _binary("ffprobe", "KAUTILYA_FFPROBE", _FFPROBE_CANDIDATES)


def tesseract_path() -> str | None:
    return _binary("tesseract", "KAUTILYA_TESSERACT", _TESSERACT_CANDIDATES)


def detect() -> dict:
    """Return a snapshot of which extraction tools are available on this host."""
    ffmpeg = ffmpeg_path()
    ffprobe = ffprobe_path()
    tesseract = tesseract_path()
    return {
        "ffmpeg": bool(ffmpeg),
        "ffprobe": bool(ffprobe),
        # FFmpeg can probe too; for capability reporting treat a bundled FFmpeg
        # as a usable probe when a standalone ffprobe is not present.
        "ffmpeg_probe": bool(ffmpeg),
        "tesseract": bool(tesseract),
        "tesseract_path": tesseract,
        "ffmpeg_path": ffmpeg,
        "opencv": _module("cv2"),
        "pillow": _module("PIL"),
        "numpy": _module("numpy"),
        "pypdf": _module("pypdf"),
        "python_docx": _module("docx"),
        "pytesseract": _module("pytesseract"),
        "sentence_transformers": _module("sentence_transformers"),
        "chromadb": _module("chromadb"),
        "faster_whisper": _module("faster_whisper"),
        "whisper": _module("whisper"),
    }


# Which capability each pipeline step needs, for a friendly report.
_STEP_REQUIREMENTS = {
    "video_metadata": ("ffprobe", "ffmpeg_probe"),
    "video_keyframes": ("ffmpeg", "opencv"),
    "video_transcript": ("faster_whisper", "whisper"),
    "video_ocr": ("tesseract",),
    "image_metadata": ("pillow",),
    "image_ocr": ("tesseract",),
    "image_thumbnail": ("pillow", "opencv"),
    "document_pdf": ("pypdf",),
    "document_docx": ("python_docx",),
    "neural_embeddings": ("sentence_transformers",),
    "vector_index": ("chromadb",),
}


def report() -> dict:
    """Capabilities plus a per-step verdict of real-vs-synthetic extraction."""
    caps = detect()

    def step(step_name: str) -> dict:
        required = _STEP_REQUIREMENTS[step_name]
        available = [r for r in required if caps.get(r)]
        # Any satisfied alternative (numpy/pillow in place of opencv, bundled
        # FFmpeg in place of ffprobe) counts as usable.
        usable = bool(available)
        return {
            "requires": list(required),
            "available": available,
            "mode": "real" if usable else "synthetic",
        }

    steps = {name: step(name) for name in _STEP_REQUIREMENTS}
    return {
        "tools": caps,
        "steps": steps,
        "synthetic_count": sum(1 for s in steps.values() if s["mode"] == "synthetic"),
        "real_count": sum(1 for s in steps.values() if s["mode"] == "real"),
    }
