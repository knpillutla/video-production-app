"""FFmpeg audio inspection and a conservative, explicitly heuristic tempo estimate."""

import json
import math
import re
import subprocess
import tempfile
from pathlib import Path

import numpy as np


def run(args, timeout=240):
    completed = subprocess.run(
        args, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout, check=False
    )
    if completed.returncode:
        raise ValueError("Audio decoding failed; unsupported or corrupt media")
    return completed


def analyze_audio(payload, extension):
    with tempfile.TemporaryDirectory(prefix="musicstudio-audio-") as root:
        source = Path(root) / ("source" + extension)
        source.write_bytes(payload)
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
                ]
            ).stdout
        )
        streams = probe.get("streams", [])
        audio = [s for s in streams if s.get("codec_type") == "audio"]
        duration = float(probe.get("format", {}).get("duration", 0))
        formats = set(probe.get("format", {}).get("format_name", "").split(","))
        expected = {".wav": "wav", ".mp3": "mp3", ".flac": "flac", ".ogg": "ogg", ".m4a": "m4a"}[extension]
        if (
            not audio
            or len(audio) != 1
            or any(s.get("codec_type") == "video" for s in streams)
            or expected not in formats
        ):
            raise ValueError("Expected a matching audio-only file")
        channels = int(audio[0].get("channels", 0))
        rate = int(audio[0].get("sample_rate", 0))
        if not 0.1 <= duration <= 1600 or not 1 <= channels <= 8 or not 8000 <= rate <= 192000:
            raise ValueError("Audio exceeds duration, channel or sample-rate limits")
        pcm = run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(source),
                "-t",
                "1601",
                "-map",
                "0:a:0",
                "-vn",
                "-ac",
                "1",
                "-ar",
                "16000",
                "-f",
                "s16le",
                "pipe:1",
            ]
        ).stdout
        if len(pcm) > 1600 * 16000 * 2:
            raise ValueError("Decoded audio exceeds twenty-six minutes")
        samples = np.frombuffer(pcm, dtype="<i2").astype(np.float32) / 32768.0
        window = 160
        usable = (len(samples) // window) * window
        energy = (
            np.sqrt(np.mean(samples[:usable].reshape(-1, window) ** 2, axis=1)) if usable else np.zeros(1)
        )
        waveform = [
            round(float(np.max(np.abs(v))), 4)
            for v in np.array_split(samples, min(512, len(samples)))
            if len(v)
        ]
        onset = np.maximum(np.diff(energy, prepend=energy[0]), 0)
        onset -= onset.mean()
        bpm = None
        beats = []
        confidence = 0.0
        if np.max(np.abs(samples)) > 0.001 and float(np.std(onset)) > 0.0001:
            size = 1 << (2 * len(onset) - 1).bit_length()
            spectrum = np.fft.rfft(onset, n=size)
            corr = np.fft.irfft(spectrum * np.conj(spectrum), n=size)
            low, high = 25, min(200, len(corr) - 1)
            lag = low + int(np.argmax(corr[low : high + 1]))
            bpm = round(6000 / lag, 2)
            start = int(np.argmax(onset[: min(len(onset), lag)])) / 100
            beats = [
                round(start + i * lag / 100, 3)
                for i in range(min(2000, int(duration * 100 / lag) + 1))
                if start + i * lag / 100 < duration
            ]
            confidence = 0.35
        loud = run(
            [
                "ffmpeg",
                "-hide_banner",
                "-nostats",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(source),
                "-t",
                "1601",
                "-af",
                "loudnorm=I=-14:TP=-1:LRA=11:print_format=json",
                "-f",
                "null",
                "-",
            ]
        ).stderr.decode(errors="replace")
        matches = re.findall(r'\{\s*"input_i".*?\}', loud, re.S)
        levels = json.loads(matches[-1]) if matches else {}

        def finite(name):
            try:
                v = float(levels[name])
                return v if math.isfinite(v) else None
            except (KeyError, ValueError):
                return None

        proxy = Path(root) / "preview.mp3"
        run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-protocol_whitelist",
                "file,pipe",
                "-i",
                str(source),
                "-t",
                "1601",
                "-map",
                "0:a:0",
                "-vn",
                "-map_metadata",
                "-1",
                "-ac",
                "1",
                "-ar",
                "22050",
                "-b:a",
                "64k",
                str(proxy),
            ]
        )
        peak = finite("input_tp")
        report = {
            "duration_seconds": round(duration, 3),
            "sample_rate": rate,
            "channels": channels,
            "codec": audio[0].get("codec_name"),
            "integrated_lufs": finite("input_i"),
            "true_peak_dbtp": peak,
            "loudness_range_lu": finite("input_lra"),
            "clipping_risk": peak >= 0 if peak is not None else None,
            "waveform": waveform,
            "tempo_bpm": bpm,
            "tempo_confidence": confidence,
            "beat_positions": beats,
            "markers": [],
            "method": "FFprobe/FFmpeg loudness analysis; RMS-onset autocorrelation for tempo (heuristic, not calibrated)",
            "limitations": [
                "Tempo may be half/double the true tempo; manually correct it",
                "No transcription, singer detection, emotional inference or word/syllable alignment ran",
                "Approved original audio was not modified",
                "Beat suggestions are capped at 2000",
            ],
        }
        return report, proxy.read_bytes()
