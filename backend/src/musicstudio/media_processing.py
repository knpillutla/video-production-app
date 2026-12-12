"""File-backed inspection/proxies. Originals are never rewritten."""

import json
import math
import subprocess
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps


def run(args, timeout=780):
    result = subprocess.run(
        args,
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=timeout,
        check=False,
    )
    if result.returncode:
        raise ValueError("Media processing failed; inspect format and source integrity")
    return result


def ffmpeg(*args, timeout=780):
    return run(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-loglevel",
            "error",
            "-threads",
            "2",
            "-filter_threads",
            "1",
            *map(str, args),
        ],
        timeout,
    )


def inspect_media(source: Path, kind: str, root: Path):
    if kind == "image":
        with Image.open(source) as original:
            if original.format not in {"PNG", "JPEG", "WEBP"} or original.width * original.height > 40000000:
                raise ValueError("Unsupported or oversized image")
            width, height = original.size
            image = ImageOps.exif_transpose(original).convert("RGB")
            image.thumbnail((1280, 720))
            proxy = root / "proxy.jpg"
            image.save(proxy, quality=85)
        return (
            {
                "width": width,
                "height": height,
                "duration_seconds": 300,
                "has_audio": False,
                "native_4k_verified": False,
                "proxy_width": image.width,
                "proxy_height": image.height,
                "waveform": [],
                "envelope": [],
                "provenance_note": "Still image; duration is an editor hold limit, not captured motion",
            },
            proxy,
            proxy,
        )
    probe = json.loads(
        run(
            [
                "ffprobe",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-show_format",
                "-show_streams",
                "-of",
                "json",
                str(source),
            ],
            60,
        ).stdout
    )
    streams = probe.get("streams", [])
    videos = [s for s in streams if s["codec_type"] == "video"]
    audios = [s for s in streams if s["codec_type"] == "audio"]
    duration = float(probe.get("format", {}).get("duration", 0))
    if not math.isfinite(duration) or not 0.1 <= duration <= 1800:
        raise ValueError("Media must be between 0.1 seconds and thirty minutes")
    if kind == "video" and (
        len(videos) != 1 or int(videos[0].get("width", 0)) * int(videos[0].get("height", 0)) > 9500000
    ):
        raise ValueError("Expected a single video stream up to 4K")
    if kind == "audio" and (videos or len(audios) != 1):
        raise ValueError("Expected audio-only media")
    if any(int(a.get("channels", 0)) > 8 for a in audios) or len(audios) > 1:
        raise ValueError("Import separate audio streams/stems independently")
    report = {
        "duration_seconds": round(duration, 6),
        "has_audio": bool(audios),
        "width": 0,
        "height": 0,
        "fps": None,
        "native_4k_verified": False,
        "embedded_timecode": probe.get("format", {}).get("tags", {}).get("timecode"),
        "waveform": [],
        "envelope": [],
        "sync_confidence": None,
        "sync_method": "Manual timecode/offset; optional coarse waveform cross-correlation",
    }
    poster = None
    if kind == "video":
        v = videos[0]
        w, h = int(v["width"]), int(v["height"])
        rate = v.get("avg_frame_rate", "0/1").split("/")
        report.update(
            width=w,
            height=h,
            fps=float(rate[0]) / max(1, float(rate[1])),
            original_4k_dimensions=(w >= 3840 and h >= 2160) or (w >= 2160 and h >= 3840),
            embedded_timecode=v.get("tags", {}).get("timecode") or report["embedded_timecode"],
        )
        proxy = root / "proxy.mp4"
        poster = root / "poster.jpg"
        ffmpeg(
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            source,
            "-t",
            "1800",
            "-map",
            "0:v:0",
            "-map",
            "0:a:0?",
            "-vf",
            "scale=1280:720:force_original_aspect_ratio=decrease:force_divisible_by=2,setsar=1",
            "-r",
            "25",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-preset",
            "veryfast",
            "-crf",
            "28",
            "-maxrate",
            "1000k",
            "-bufsize",
            "2000k",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "96k",
            "-map_metadata",
            "-1",
            "-movflags",
            "+faststart",
            "-y",
            proxy,
        )
        ffmpeg("-i", proxy, "-frames:v", "1", "-vf", "scale=480:-2", "-y", poster, timeout=45)
    else:
        proxy = root / "proxy.mp3"
        ffmpeg(
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            source,
            "-t",
            "1800",
            "-vn",
            "-map_metadata",
            "-1",
            "-ar",
            "44100",
            "-ac",
            "2",
            "-b:a",
            "96k",
            "-y",
            proxy,
        )
    if audios:
        pcm = ffmpeg(
            "-protocol_whitelist",
            "file,pipe",
            "-i",
            source,
            "-t",
            "1800",
            "-map",
            "0:a:0",
            "-vn",
            "-ac",
            "1",
            "-ar",
            "4000",
            "-f",
            "s16le",
            "pipe:1",
            timeout=120,
        ).stdout
        if len(pcm) > 1800 * 4000 * 2:
            raise ValueError("Decoded media exceeds thirty minutes")
        a = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768
        if len(a):
            report["waveform"] = [
                round(float(np.max(np.abs(part))), 4) for part in np.array_split(a, min(512, len(a)))
            ]
            count = len(a) // 400
            report["envelope"] = [
                round(float(v), 5) for v in np.sqrt(np.mean(a[: count * 400].reshape(-1, 400) ** 2, axis=1))
            ]
            report["envelope_hz"] = 10
    return report, proxy, poster


def crop_audio(source: Path, output: Path, start: float, duration: float):
    ffmpeg(
        "-protocol_whitelist",
        "file,pipe",
        "-ss",
        start,
        "-i",
        source,
        "-t",
        duration,
        "-vn",
        "-ac",
        "1",
        "-ar",
        "24000",
        "-c:a",
        "pcm_s16le",
        "-y",
        output,
        timeout=60,
    )


def crop_video(source: Path, output: Path, start: float, duration: float):
    ffmpeg(
        "-protocol_whitelist",
        "file,pipe",
        "-ss",
        start,
        "-i",
        source,
        "-t",
        duration,
        "-an",
        "-vf",
        "scale=960:540:force_original_aspect_ratio=decrease:force_divisible_by=2",
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-crf",
        "26",
        "-pix_fmt",
        "yuv420p",
        "-movflags",
        "+faststart",
        "-y",
        output,
        timeout=90,
    )


def sync_suggestion(a, b):
    left = np.array(a[:1200], dtype=float)
    right = np.array(b[:1200], dtype=float)
    if min(len(left), len(right)) < 20:
        return {"offset_seconds": None, "confidence": 0, "status": "manual_review_required"}
    left -= left.mean()
    right -= right.mean()
    denom = float(np.linalg.norm(left) * np.linalg.norm(right))
    if denom < 0.000001:
        return {"offset_seconds": None, "confidence": 0, "status": "manual_review_required"}
    corr = np.correlate(left, right, "full")
    lags = np.arange(-len(right) + 1, len(left))
    valid = np.abs(lags) <= 300
    index = int(np.argmax(corr[valid]))
    lag = int(lags[valid][index])
    score = max(0, min(1, float(corr[valid][index]) / denom))
    return {
        "offset_seconds": lag / 10,
        "confidence": round(score, 3),
        "resolution_seconds": 0.1,
        "status": "manual_review_required",
        "method": "Coarse normalized envelope correlation; not frame-accurate or calibrated confidence",
    }
