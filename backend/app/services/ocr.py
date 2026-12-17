"""Real optical character recognition (Phase 1).

Wraps Tesseract through :mod:`pytesseract` and returns *structured* results —
the recognised text plus one row per word with its bounding box and confidence —
so an OCR observation can cite the exact page or frame region it came from.

Nothing here is synthetic. When Tesseract (or its Python wrapper) is not
installed, :func:`available` is ``False`` and :func:`run` returns ``None``; the
caller then records an explicit "OCR unavailable" observation rather than
inventing text. The Tesseract executable is located by
:mod:`app.services.capabilities`, which also finds it at the standard Windows
install path even when it is not on ``PATH``.
"""
from __future__ import annotations

import functools
import io
import logging
from dataclasses import dataclass, field

from app.observability import metrics
from app.services import capabilities

logger = logging.getLogger(__name__)

# Languages we try to load; Tesseract silently degrades to English if a pack is
# missing, which is the safe behaviour for an evidence pipeline.
DEFAULT_LANG = "eng"


@dataclass
class OcrWord:
    text: str
    confidence: float
    bbox: list[int]  # [left, top, width, height] in pixels of the analysed image
    block: int = 0
    line: int = 0


@dataclass
class OcrLine:
    text: str
    confidence: float
    bbox: list[int]


@dataclass
class OcrResult:
    text: str
    words: list[OcrWord] = field(default_factory=list)
    mean_confidence: float = 0.0
    engine: str = "tesseract"
    version: str | None = None
    language: str = DEFAULT_LANG

    def lines(self) -> list[OcrLine]:
        """Group words into reading-order lines, preserving per-line confidence."""
        buckets: dict[tuple[int, int], list[OcrWord]] = {}
        order: list[tuple[int, int]] = []
        for word in self.words:
            key = (word.block, word.line)
            if key not in buckets:
                buckets[key] = []
                order.append(key)
            buckets[key].append(word)
        lines: list[OcrLine] = []
        for key in order:
            words = buckets[key]
            text = " ".join(w.text for w in words).strip()
            if not text:
                continue
            left = min(w.bbox[0] for w in words)
            top = min(w.bbox[1] for w in words)
            right = max(w.bbox[0] + w.bbox[2] for w in words)
            bottom = max(w.bbox[1] + w.bbox[3] for w in words)
            confidence = sum(w.confidence for w in words) / len(words)
            lines.append(
                OcrLine(text=text, confidence=confidence, bbox=[left, top, right - left, bottom - top])
            )
        return lines

    def serialize(self) -> dict:
        return {
            "engine": self.engine,
            "version": self.version,
            "language": self.language,
            "mean_confidence": round(self.mean_confidence, 3),
            "words": [
                {"text": w.text, "confidence": round(w.confidence, 3), "bbox": w.bbox}
                for w in self.words
            ],
        }


@functools.lru_cache(maxsize=1)
def _pytesseract():
    """Import and configure pytesseract once, or return ``None``."""
    if not capabilities.detect()["pytesseract"]:
        return None
    binary = capabilities.tesseract_path()
    if not binary:
        return None
    try:
        import pytesseract  # noqa: PLC0415

        pytesseract.pytesseract.tesseract_cmd = binary
        return pytesseract
    except Exception as exc:  # pragma: no cover - dependent on host install
        logger.warning("pytesseract configured but unusable: %s", exc)
        return None


def available() -> bool:
    return _pytesseract() is not None


@functools.lru_cache(maxsize=1)
def version() -> str | None:
    engine = _pytesseract()
    if engine is None:
        return None
    try:
        return str(engine.get_tesseract_version())
    except Exception:
        return None


def _preprocess(pil_image):
    """Grayscale and, for small images, upscale — both improve OCR accuracy."""
    from PIL import Image  # noqa: PLC0415

    image = pil_image.convert("L") if pil_image.mode not in ("L", "RGB") else pil_image.convert("L")
    if image.width < 400:
        scale = max(2, 400 // max(1, image.width))
        image = image.resize((image.width * scale, image.height * scale), Image.LANCZOS)
    return image


def run(image_bytes: bytes, *, lang: str = DEFAULT_LANG, preprocess: bool = True) -> OcrResult | None:
    """Run OCR over an image. Returns ``None`` when OCR is unavailable or fails.

    The input may be any format Pillow can read (PNG, JPEG, TIFF, BMP, WEBP); a
    video keyframe or a scanned-PDF page raster is handled the same way.
    """
    engine = _pytesseract()
    if engine is None:
        metrics.observe_ocr(False, unavailable=True)
        return None
    try:
        from PIL import Image  # noqa: PLC0415
        from pytesseract import Output  # noqa: PLC0415

        with Image.open(io.BytesIO(image_bytes)) as opened:
            image = _preprocess(opened) if preprocess else opened
            data = engine.image_to_data(image, lang=lang, output_type=Output.DICT)
    except Exception as exc:  # corrupt image / engine failure — never raise
        logger.info("OCR run failed: %s", exc)
        metrics.observe_ocr(False)
        return None

    words: list[OcrWord] = []
    texts: list[str] = []
    for index, raw in enumerate(data.get("text", [])):
        token = (raw or "").strip()
        if not token:
            continue
        try:
            confidence = float(data["conf"][index])
        except (KeyError, IndexError, TypeError, ValueError):
            confidence = -1.0
        if confidence < 0:
            continue
        bbox = [
            int(data["left"][index]), int(data["top"][index]),
            int(data["width"][index]), int(data["height"][index]),
        ]
        words.append(
            OcrWord(
                text=token, confidence=confidence / 100.0, bbox=bbox,
                block=int(data.get("block_num", [0])[index] or 0),
                line=int(data.get("line_num", [0])[index] or 0),
            )
        )
        texts.append(token)

    text = " ".join(texts).strip()
    mean = sum(w.confidence for w in words) / len(words) if words else 0.0
    metrics.observe_ocr(True)
    return OcrResult(text=text, words=words, mean_confidence=mean, version=version(), language=lang)
