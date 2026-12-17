"""Real video processing (Phase 1).

Decodes a video container to recover what an analyst actually needs:

* container metadata — codec, resolution, frame-rate, duration, bit-rate — from
  the bundled/installed FFmpeg probe or, failing that, OpenCV;
* timestamped keyframes — real frames decoded from the video (OpenCV first,
  FFmpeg fallback), ranked by a genuine frame-difference (scene-change) score so
  the extracted set lands on shot boundaries rather than at arbitrary offsets;
* the audio track — demuxed to a normalised WAV for the ASR pipeline.

Every function returns ``None``/``[]`` when no decoder is available; the caller
then records an explicitly-labelled "codec unavailable" observation. Frames are
returned as PNG bytes with their exact timestamp so the caller can store them
and link each observation back to the second it came from. Original bytes are
only ever read, never modified.
"""
from __future__ import annotations

import json
import logging
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

from app.services import capabilities

logger = logging.getLogger(__name__)


@dataclass
class Frame:
    index: int
    timestamp: float
    png: bytes
    scene_score: float = 0.0


def _ffmpeg() -> str | None:
    return capabilities.ffmpeg_path()


def ffmpeg_probe(data: bytes, filename: str) -> dict | None:
    """Container metadata parsed from FFmpeg's own report of the file."""
    binary = _ffmpeg()
    if not binary:
        return None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (filename or "media.bin")
            path.write_bytes(data)
            proc = subprocess.run(
                [binary, "-hide_banner", "-i", str(path)],
                capture_output=True, timeout=60,
            )
            report = (proc.stderr or b"").decode("utf-8", errors="replace")
    except Exception as exc:
        logger.info("FFmpeg probe failed: %s", exc)
        return None

    result: dict = {"probe": "ffmpeg"}
    for line in report.splitlines():
        line = line.strip()
        if line.startswith("Duration:"):
            stamp = line.split("Duration:")[1].split(",")[0].strip()
            result["duration_seconds"] = _hms(stamp)
        if "Video:" in line and "Stream" in line:
            parts = [p.strip() for p in line.split("Video:")[1].split(",")]
            if parts:
                result["codec"] = parts[0].split(" ")[0].split("(")[0].strip()
            for part in parts:
                if "x" in part and any(ch.isdigit() for ch in part):
                    dims = part.split(" ")[0]
                    if "x" in dims and dims.replace("x", "").isdigit():
                        width, _, height = dims.partition("x")
                        result["width"], result["height"] = int(width), int(height)
                if "fps" in part:
                    result["fps"] = _safe_float(part.split(" ")[0])
        if "Audio:" in line and "Stream" in line:
            result["audio_codec"] = line.split("Audio:")[1].split(",")[0].strip().split(" ")[0]
    return result if len(result) > 1 else None


def _hms(stamp: str) -> float:
    try:
        hours, minutes, seconds = stamp.split(":")
        return round(int(hours) * 3600 + int(minutes) * 60 + float(seconds), 3)
    except Exception:
        return 0.0


def _safe_float(value: str) -> float | None:
    try:
        return round(float(value), 3)
    except Exception:
        return None


def opencv_probe(data: bytes, filename: str) -> dict | None:
    """Container metadata via OpenCV when FFmpeg is not available."""
    if not capabilities.detect()["opencv"]:
        return None
    cap, path, tmp = _opencv_open(data, filename)
    if cap is None:
        return None
    try:
        import cv2  # noqa: PLC0415

        fps = cap.get(cv2.CAP_PROP_FPS) or 0.0
        frames = cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0.0
        result = {
            "probe": "opencv",
            "width": int(cap.get(cv2.CAP_PROP_FRAME_WIDTH) or 0),
            "height": int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT) or 0),
            "fps": round(fps, 3) if fps else None,
        }
        if fps and frames:
            result["duration_seconds"] = round(frames / fps, 3)
        return result
    finally:
        _cleanup(cap, tmp)


def _opencv_open(data: bytes, filename: str):
    import cv2  # noqa: PLC0415

    tmp = tempfile.TemporaryDirectory()
    path = Path(tmp.name) / (filename or "media.bin")
    path.write_bytes(data)
    cap = cv2.VideoCapture(str(path))
    if not cap.isOpened():
        cap.release()
        tmp.cleanup()
        return None, None, None
    return cap, path, tmp


def _cleanup(cap, tmp) -> None:
    try:
        cap.release()
    except Exception:
        pass
    try:
        tmp.cleanup()
    except Exception:
        pass


def _encode_png(frame) -> bytes | None:
    try:
        import cv2  # noqa: PLC0415

        ok, buffer = cv2.imencode(".png", frame)
        return buffer.tobytes() if ok else None
    except Exception:
        return None


def extract_keyframes(data: bytes, filename: str, *, max_frames: int = 6, sample_fps: float = 1.0) -> list[Frame]:
    """Decode timestamped keyframes, ranked by real frame-difference scores.

    Frames are sampled at ``sample_fps`` across the clip; consecutive samples are
    compared with a grayscale mean-absolute-difference to score scene changes.
    The highest-scoring frames are kept (plus the first and last), giving an
    evidence set anchored to actual shot boundaries.
    """
    if capabilities.detect()["opencv"]:
        frames = _opencv_keyframes(data, filename, max_frames=max_frames, sample_fps=sample_fps)
        if frames:
            return frames
    return _ffmpeg_keyframes(data, filename, max_frames=max_frames)


def _opencv_keyframes(data: bytes, filename: str, *, max_frames: int, sample_fps: float) -> list[Frame]:
    import cv2  # noqa: PLC0415
    import numpy as np  # noqa: PLC0415

    cap, _, tmp = _opencv_open(data, filename)
    if cap is None:
        return []
    samples: list[tuple[float, bytes, "np.ndarray"]] = []
    try:
        fps = cap.get(cv2.CAP_PROP_FPS) or 25.0
        total = int(cap.get(cv2.CAP_PROP_FRAME_COUNT) or 0)
        step = max(1, int(round(fps / max(0.1, sample_fps))))
        previous_small = None
        index = 0
        while True:
            ok = cap.grab()
            if not ok:
                break
            if index % step == 0:
                ok, frame = cap.retrieve()
                if ok and frame is not None:
                    timestamp = round(index / fps, 3) if fps else 0.0
                    png = _encode_png(frame)
                    small = cv2.cvtColor(cv2.resize(frame, (64, 36)), cv2.COLOR_BGR2GRAY)
                    score = 0.0
                    if previous_small is not None:
                        score = float(np.mean(cv2.absdiff(small, previous_small)))
                    previous_small = small
                    if png:
                        samples.append((timestamp, png, np.array([score])))
            index += 1
            if total and index >= total:
                break
    except Exception as exc:
        logger.info("OpenCV frame extraction failed: %s", exc)
        return []
    finally:
        _cleanup(cap, tmp)

    if not samples:
        return []

    # Keep the highest scene-change samples plus the first and last frame.
    scored = [(i, ts, png, float(score[0])) for i, (ts, png, score) in enumerate(samples)]
    ranked = sorted(scored, key=lambda row: row[3], reverse=True)[:max_frames]
    chosen = {0, len(scored) - 1}
    chosen |= {row[0] for row in ranked}
    selected = sorted(scored[i] for i in chosen)
    return [
        Frame(index=order, timestamp=ts, png=png, scene_score=round(score, 3))
        for order, (_, ts, png, score) in enumerate(selected)
    ]


def _ffmpeg_keyframes(data: bytes, filename: str, *, max_frames: int) -> list[Frame]:
    """Fallback frame extraction through the (bundled) FFmpeg binary."""
    binary = _ffmpeg()
    if not binary:
        return []
    frames: list[Frame] = []
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (filename or "media.bin")
            path.write_bytes(data)
            pattern = str(Path(tmp) / "frame-%03d.png")
            subprocess.run(
                [binary, "-y", "-v", "quiet", "-i", str(path),
                 "-map", "0:v:0", "-vf", "fps=1,scale=640:-2", "-frames:v", str(max_frames), pattern],
                capture_output=True, timeout=180,
            )
            for order, png in enumerate(sorted(Path(tmp).glob("frame-*.png"))):
                frames.append(Frame(index=order, timestamp=float(order), png=png.read_bytes()))
    except Exception as exc:
        logger.info("FFmpeg frame extraction failed: %s", exc)
        return []
    return frames


def extract_audio_track(data: bytes, filename: str, *, target_format: str = "wav") -> bytes | None:
    """Demux the audio track to a normalised WAV, ready for ASR. ``None`` if absent."""
    binary = _ffmpeg()
    if not binary:
        return None
    try:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / (filename or "media.bin")
            path.write_bytes(data)
            out = Path(tmp) / f"audio.{target_format}"
            subprocess.run(
                [binary, "-y", "-v", "quiet", "-i", str(path),
                 "-vn", "-ac", "1", "-ar", "16000", "-f", target_format, str(out)],
                capture_output=True, timeout=180,
            )
            if out.exists() and out.stat().st_size > 0:
                return out.read_bytes()
    except Exception as exc:
        logger.info("Audio track extraction failed: %s", exc)
    return None
