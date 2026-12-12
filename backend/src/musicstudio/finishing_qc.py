"""Objective media measurements. Perceptual findings remain explicit human review."""

import json
import math
import re

from musicstudio.media_processing import run


def probe(path, runner=run):
    return json.loads(
        runner(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)], 60
        ).stdout
    )


def finite(value):
    try:
        n = float(value)
        return n if math.isfinite(n) else None
    except (ValueError, TypeError):
        return None


def loudness(path, settings, prefix="", runner=run):
    result = runner(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-i",
            str(path),
            "-vn",
            "-af",
            prefix
            + f"loudnorm=I={settings.target_lufs}:TP={settings.true_peak_dbtp - 0.5}:LRA={settings.loudness_range_lu}:print_format=json",
            "-f",
            "null",
            "-",
        ],
        21600,
    )
    matches = re.findall(r'\{\s*"input_i".*?\}', result.stderr.decode(errors="replace"), re.S)
    if not matches:
        raise ValueError("Loudness measurement did not return valid statistics")
    return {
        key: finite(value) if key != "normalization_type" else value
        for key, value in json.loads(matches[-1]).items()
    }


def quality(path, recipe, settings, runner=run):
    data = probe(path, runner=runner)
    streams = data["streams"]
    videos = [s for s in streams if s["codec_type"] == "video"]
    audio = [s for s in streams if s["codec_type"] == "audio"]
    findings = []

    def add(code, severity, message):
        findings.append({"code": code, "severity": severity, "message": message})

    from musicstudio.finishing_contracts import dimensions

    w, h = dimensions(recipe, settings)
    if len(videos) != 1 or (videos[0].get("width"), videos[0].get("height")) != (w, h):
        add("resolution", "error", "Export dimensions do not match the chosen profile.")
    if len(audio) != 1 or audio[0].get("channels") != 2 or audio[0].get("sample_rate") != "48000":
        add("audio_format", "error", "Expected one 48 kHz stereo audio stream.")
    duration = finite(data.get("format", {}).get("duration"))
    if duration is None or abs(duration - recipe.duration_seconds) > max(0.12, 2 / recipe.fps):
        add("duration", "error", "Export duration differs from the approved timeline.")
    fps = None
    if videos:
        if videos[0].get("codec_name") != "h264":
            add("video_codec", "error", "Expected H.264 video.")
        parts = videos[0].get("avg_frame_rate", "0/1").split("/")
        fps = float(parts[0]) / max(1, float(parts[1]))
        if abs(fps - recipe.fps) > 0.01:
            add("frame_rate", "error", "Export frame rate differs from the edit.")
        if videos[0].get("pix_fmt") != "yuv420p":
            add("pixel_format", "error", "Expected SDR 8-bit YUV420p output.")
        if videos[0].get("sample_aspect_ratio") not in {None, "1:1"}:
            add("pixel_aspect", "error", "Pixels must be square.")
    # Full audio/video decode is a hard corruption gate, not just a container probe.
    runner(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-xerror",
            "-threads",
            "2",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-map",
            "0:a:0",
            "-f",
            "null",
            "-",
        ],
        21600,
    )
    levels = loudness(path, settings, runner=runner)
    integrated = levels.get("input_i")
    peak = levels.get("input_tp")
    if integrated is None or integrated < -60:
        add("silent_audio", "error", "Audio is silent or too quiet to measure reliably.")
    elif duration and duration >= 3 and abs(integrated - settings.target_lufs) > 1:
        add("loudness", "error", "Encoded loudness misses the target by more than 1 LU.")
    elif duration and duration < 3:
        add("short_loudness", "review", "Very short program: integrated loudness requires listening review.")
    if peak is None or peak > settings.true_peak_dbtp + 0.1:
        add("true_peak", "error", "Encoded true peak exceeds the selected ceiling or is unmeasurable.")
    if peak is not None and peak >= 0:
        add("clipping", "error", "Decoded audio reaches or exceeds digital full scale.")
    log = runner(
        [
            "ffmpeg",
            "-nostdin",
            "-hide_banner",
            "-nostats",
            "-threads",
            "2",
            "-i",
            str(path),
            "-vf",
            "fps=2,scale=320:-2,blackdetect=d=0.5:pix_th=0.1:pic_th=0.98,freezedetect=n=-50dB:d=2",
            "-af",
            "astats=metadata=0:reset=0:measure_perchannel=Peak_level+RMS_level+DC_offset:measure_overall=Peak_level+RMS_level",
            "-f",
            "null",
            "-",
        ],
        21600,
    ).stderr.decode(errors="replace")
    blacks = [
        {"start": float(a), "end": float(b), "duration": float(c)}
        for a, b, c in re.findall(r"black_start:([\d.]+) black_end:([\d.]+) black_duration:([\d.]+)", log)
    ]
    freezes = [float(v) for v in re.findall(r"freeze_start: ([\d.]+)", log)]
    if blacks:
        add(
            "black_frames",
            "review",
            f"{len(blacks)} sampled black intervals detected; confirm intentional fades/gaps.",
        )
    if freezes:
        add(
            "frozen_frames",
            "review",
            f"{len(freezes)} sampled stationary intervals detected; confirm still artwork or held shots.",
        )
    channels = {}
    current = None
    for line in log.splitlines():
        channel = re.search(r"Channel: (\d+)", line)
        if channel:
            current = channel.group(1)
            channels[current] = {}
        if "Overall" in line:
            current = None
        metric = re.search(r"(DC offset|Peak level dB|RMS level dB):\s*(\S+)", line)
        if current and metric:
            channels[current][metric.group(1)] = finite(metric.group(2))
    rms = [channels.get(str(i), {}).get("RMS level dB") for i in (1, 2)]
    balance = abs(rms[0] - rms[1]) if all(v is not None for v in rms) else None
    if balance is not None and balance > 6:
        add(
            "stereo_balance",
            "review",
            "Left/right RMS levels differ by more than 6 dB; inspect intentional panning.",
        )
    offsets = [finite(s.get("start_time", 0)) or 0 for s in videos + audio]
    if offsets and max(offsets) - min(offsets) > 0.1:
        add("stream_sync", "error", "Container audio/video start timestamps differ by over 100 ms.")
    return {
        "technical_status": "failed" if any(f["severity"] == "error" for f in findings) else "passed",
        "findings": findings,
        "encoded_audio": {
            "integrated_lufs": integrated,
            "true_peak_dbtp": peak,
            "loudness_range_lu": levels.get("input_lra"),
            "channels": channels,
            "stereo_rms_difference_db": balance,
        },
        "video": {
            "width": videos[0].get("width") if videos else None,
            "height": videos[0].get("height") if videos else None,
            "fps": fps,
            "duration_seconds": duration,
            "full_decode_passed": True,
            "sampled_visual_fps": 2,
            "black_intervals": blacks[:200],
            "freeze_starts": freezes[:200],
        },
        "limitations": [
            "Black/freeze detection samples at 2 fps; it does not certify every frame.",
            "Timestamp agreement is not perceptual lip-sync validation.",
            "Identity, costume, instruments, crowd repetition, flicker and vocal intelligibility require human review.",
        ],
    }
