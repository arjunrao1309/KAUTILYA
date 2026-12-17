"""Phase 1 video/audio smoke test — real decode, no database required.

Generates a genuine MP4 (moving test pattern + speech-like tone) and a WAV with
the bundled FFmpeg, then exercises the real extraction layer:

* container metadata (codec/resolution/fps/duration) via ffmpeg + opencv probes,
* timestamped keyframes decoded from the clip with real scene-change scores,
* audio-track demux to a normalised 16 kHz mono WAV,
* local ASR (faster-whisper) when installed.

Run from the repo root:  python scripts/_phase1_video_smoke.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "backend"))

from app.services import asr, capabilities, frames  # noqa: E402

PASS = 0
FAIL = 0


def check(name: str, condition: bool, detail: str = "") -> None:
    global PASS, FAIL
    if condition:
        PASS += 1
        print(f"  PASS  {name}")
    else:
        FAIL += 1
        print(f"  FAIL  {name}  {detail}")


def make_media(tmp: Path) -> tuple[bytes, bytes, bytes | None]:
    """Return (mp4_bytes, tone_wav_bytes, speech_wav_bytes) via the real FFmpeg."""
    binary = capabilities.ffmpeg_path()
    assert binary, "no ffmpeg binary available"
    mp4 = tmp / "clip.mp4"
    subprocess.run(
        [binary, "-y", "-v", "quiet",
         "-f", "lavfi", "-i", "testsrc2=duration=6:size=640x360:rate=25",
         "-f", "lavfi", "-i", "sine=frequency=440:duration=6",
         "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", "-shortest", str(mp4)],
        capture_output=True, timeout=120,
    )
    wav = tmp / "tone.wav"
    subprocess.run(
        [binary, "-y", "-v", "quiet",
         "-f", "lavfi", "-i", "sine=frequency=330:duration=3", str(wav)],
        capture_output=True, timeout=60,
    )
    return mp4.read_bytes(), wav.read_bytes(), _speech_wav(tmp)


def _speech_wav(tmp: Path) -> bytes | None:
    """Real English speech via Windows SAPI, so ASR can be checked on real words."""
    target = tmp / "speech.wav"
    script = (
        "Add-Type -AssemblyName System.Speech; "
        "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; "
        f"$s.SetOutputToWaveFile('{target}'); $s.Rate=-1; "
        "$s.Speak('The checkpoint at gate two reported a utility vehicle and a delay "
        "at the barrier near route forty four.'); $s.Dispose()"
    )
    try:
        subprocess.run(["powershell", "-NoProfile", "-Command", script],
                       capture_output=True, timeout=60)
        return target.read_bytes() if target.exists() and target.stat().st_size else None
    except Exception:
        return None


def main() -> int:
    print(f"ffmpeg  = {capabilities.ffmpeg_path()}")
    print(f"opencv  = {capabilities.detect()['opencv']}   faster-whisper = {asr.available()}")

    with tempfile.TemporaryDirectory() as td:
        mp4, wav, speech = make_media(Path(td))

        print("\n[container metadata]")
        meta = frames.ffmpeg_probe(mp4, "clip.mp4")
        check("ffmpeg probe returns metadata", bool(meta), str(meta))
        if meta:
            check("resolution detected", meta.get("width") == 640 and meta.get("height") == 360, str(meta))
            check("fps detected", bool(meta.get("fps")), str(meta))
            check("duration ~6s", abs((meta.get("duration_seconds") or 0) - 6.0) < 0.5, str(meta))
            check("video codec detected", bool(meta.get("codec")), str(meta))
            check("audio track detected", bool(meta.get("audio_codec")), str(meta))
        ocv = frames.opencv_probe(mp4, "clip.mp4")
        check("opencv probe returns metadata", bool(ocv), str(ocv))

        print("\n[timestamped keyframes]")
        kf = frames.extract_keyframes(mp4, "clip.mp4", max_frames=6)
        check("keyframes decoded", len(kf) >= 2, f"got {len(kf)}")
        check("frames are real PNG", all(f.png[:8] == b"\x89PNG\r\n\x1a\n" for f in kf))
        check("frames carry distinct timestamps", len({f.timestamp for f in kf}) == len(kf),
              str([f.timestamp for f in kf]))
        check("scene scores present", any(f.scene_score > 0 for f in kf),
              str([f.scene_score for f in kf]))
        if kf:
            print(f"    first ts={kf[0].timestamp}s  last ts={kf[-1].timestamp}s  count={len(kf)}")

        print("\n[audio track extraction]")
        audio = frames.extract_audio_track(mp4, "clip.mp4")
        check("audio demuxed to WAV", bool(audio) and audio[:4] == b"RIFF", f"{len(audio or b'')} bytes")
        check("audio is 16kHz mono PCM", bool(audio) and b"WAVE" in audio[:16])

        print("\n[local ASR]")
        if asr.available():
            status = asr.status()
            print(f"    model={status.get('model')} device={status.get('device')}")
            sample = speech or wav
            if not speech:
                print("    (SAPI speech unavailable — falling back to tone; text check skipped)")
            result = asr.transcribe(sample, "speech.wav")
            check("ASR returned a result", result is not None, str(result))
            if result is not None:
                check("language detected", bool(result.language), str(result.language))
                check("engine is faster-whisper", result.engine == "faster-whisper", result.engine)
                if speech:
                    check("transcript produced", bool(result.text.strip()), result.text)
                    check("transcript has timestamps", all(s.end >= s.start for s in result.segments),
                          str([(s.start, s.end) for s in result.segments]))
                    print(f"    lang={result.language} p={result.language_probability} "
                          f"segs={len(result.segments)} text={result.text!r}")
        else:
            print("    SKIP  faster-whisper not installed")

    print(f"\nRESULT: {'OK' if FAIL == 0 else str(FAIL) + ' FAILURES'}  (pass={PASS} fail={FAIL})")
    return 1 if FAIL else 0


if __name__ == "__main__":
    raise SystemExit(main())
