"""Procedural cinema SFX stem generator ($0, 100% local, 48kHz stereo WAV).

Synthesizes subtle, broadcast-clean theatrical sound design cues aligned to the
assembled video timeline (wind, temple bell, tension risers, climax sub-bass
impacts, hearth fire crackle, celestial shimmer, distant thunder) so the 4K
master audio has genuine blockbuster cinema depth without ever muddying vocals.
"""

from __future__ import annotations

import math
from pathlib import Path
import wave

import numpy as np

SR = 48000


def _fade_env(n: int, attack_s: float = 0.08, release_s: float = 0.35) -> np.ndarray:
    env = np.ones(n, dtype=np.float32)
    a = min(n, max(1, int(attack_s * SR)))
    r = min(n, max(1, int(release_s * SR)))
    env[:a] = np.linspace(0.0, 1.0, a, dtype=np.float32)
    env[-r:] *= np.linspace(1.0, 0.0, r, dtype=np.float32)
    return env


def _one_pole_lowpass(x: np.ndarray, cutoff_hz: float) -> np.ndarray:
    # Vectorized FFT low-pass filter (fast, zero scipy dependency)
    n = len(x)
    if n < 4:
        return x
    freqs = np.fft.rfftfreq(n, d=1.0 / SR)
    spec = np.fft.rfft(x)
    # Smooth 2nd-order rolloff
    gain = 1.0 / (1.0 + (freqs / max(20.0, cutoff_hz)) ** 4)
    return np.fft.irfft(spec * gain, n=n).astype(np.float32)


def _bandpass(x: np.ndarray, low_hz: float, high_hz: float) -> np.ndarray:
    n = len(x)
    if n < 4:
        return x
    freqs = np.fft.rfftfreq(n, d=1.0 / SR)
    spec = np.fft.rfft(x)
    hi = 1.0 / (1.0 + (freqs / max(30.0, high_hz)) ** 4)
    lo = (freqs / max(10.0, low_hz)) ** 4 / (1.0 + (freqs / max(10.0, low_hz)) ** 4)
    return np.fft.irfft(spec * hi * lo, n=n).astype(np.float32)


def _synth_cue(cue: str, dur_s: float, rng: np.random.Generator) -> tuple[np.ndarray, np.ndarray]:
    dur_s = max(0.8, min(12.0, float(dur_s)))
    n = int(dur_s * SR)
    t = np.linspace(0.0, dur_s, n, endpoint=False, dtype=np.float32)

    if cue == "ambient_wind":
        noise_l = _bandpass(rng.standard_normal(n).astype(np.float32), 140.0, 620.0)
        noise_r = _bandpass(rng.standard_normal(n).astype(np.float32), 160.0, 660.0)
        swell = 0.55 + 0.45 * np.sin(2.0 * math.pi * (0.22 * t + 0.1))
        env = _fade_env(n, 0.7, 0.9) * swell.astype(np.float32)
        return noise_l * env * 0.28, noise_r * env * 0.28

    if cue == "temple_bell":
        # Authentic bronze bell inharmonic partials with warm stereo beat
        decay = np.exp(-1.15 * t).astype(np.float32)
        attack = np.minimum(1.0, t / 0.015).astype(np.float32)
        env = decay * attack * _fade_env(n, 0.01, 0.35)
        l = (
            0.55 * np.sin(2.0 * math.pi * 432.0 * t)
            + 0.28 * np.sin(2.0 * math.pi * 864.0 * t)
            + 0.14 * np.sin(2.0 * math.pi * 1296.0 * t)
            + 0.08 * np.sin(2.0 * math.pi * 1732.0 * t)
        ).astype(np.float32) * env * 0.36
        r = (
            0.55 * np.sin(2.0 * math.pi * 433.2 * t)
            + 0.28 * np.sin(2.0 * math.pi * 865.5 * t)
            + 0.14 * np.sin(2.0 * math.pi * 1298.0 * t)
            + 0.08 * np.sin(2.0 * math.pi * 1735.0 * t)
        ).astype(np.float32) * env * 0.36
        return l, r

    if cue == "cinematic_riser":
        # Smooth blockbuster tension sweep rising toward end of the beat
        prog = (t / max(0.1, dur_s)).astype(np.float32)
        curve = prog ** 2.2
        phase = 2.0 * math.pi * (55.0 * t + 140.0 * (dur_s / 3.2) * (prog ** 3.2))
        tone = np.sin(phase).astype(np.float32) * 0.32
        air_l = _bandpass(rng.standard_normal(n).astype(np.float32), 260.0, 2200.0) * 0.45
        air_r = _bandpass(rng.standard_normal(n).astype(np.float32), 280.0, 2400.0) * 0.45
        env = curve * _fade_env(n, 0.25, 0.12)
        return (tone + air_l) * env * 0.42, (tone + air_r) * env * 0.42

    if cue == "climax_impact":
        # Deep Hans-Zimmer-style sub-bass boom (68 Hz -> 28 Hz) + warm atmospheric tail
        freq_t = 28.0 + 42.0 * np.exp(-2.8 * t)
        phase = 2.0 * math.pi * np.cumsum(freq_t) / SR
        sub = np.sin(phase).astype(np.float32) * np.exp(-0.95 * t).astype(np.float32)
        hit_noise = _one_pole_lowpass(rng.standard_normal(n).astype(np.float32), 420.0)
        hit = hit_noise * np.exp(-2.6 * t).astype(np.float32) * 0.55
        env = np.minimum(1.0, t / 0.012).astype(np.float32) * _fade_env(n, 0.01, 0.4)
        l = (sub * 0.72 + hit) * env * 0.65
        r = (sub * 0.72 + np.roll(hit, 48)) * env * 0.65
        return l, r

    if cue == "fire_crackle":
        # Warm hearth/dhuni low roar + subtle organic crackle pops
        roar_l = _bandpass(rng.standard_normal(n).astype(np.float32), 90.0, 420.0) * 0.24
        roar_r = _bandpass(rng.standard_normal(n).astype(np.float32), 95.0, 440.0) * 0.24
        pops = np.zeros(n, dtype=np.float32)
        num_pops = max(4, int(dur_s * 7))
        for _ in range(num_pops):
            pos = int(rng.integers(0, max(1, n - 180)))
            amp = float(rng.uniform(0.15, 0.45))
            pops[pos : pos + 160] += (
                rng.standard_normal(160).astype(np.float32)
                * np.exp(-np.linspace(0.0, 6.0, 160, dtype=np.float32))
                * amp
            )
        pops = _bandpass(pops, 900.0, 4500.0)
        env = _fade_env(n, 0.35, 0.5)
        return (roar_l + pops * 0.45) * env * 0.45, (roar_r + np.roll(pops, 120) * 0.45) * env * 0.45

    if cue == "celestial_shimmer":
        # Luminous airy fifth/octave harmonic shimmer chord
        env = _fade_env(n, 0.65, 0.95) * (0.65 + 0.35 * np.sin(2.0 * math.pi * 0.35 * t)).astype(np.float32)
        l = (
            0.35 * np.sin(2.0 * math.pi * 528.0 * t)
            + 0.25 * np.sin(2.0 * math.pi * 792.0 * t)
            + 0.20 * np.sin(2.0 * math.pi * 1056.0 * t)
        ).astype(np.float32) * env * 0.22
        r = (
            0.35 * np.sin(2.0 * math.pi * 529.5 * t)
            + 0.25 * np.sin(2.0 * math.pi * 793.5 * t)
            + 0.20 * np.sin(2.0 * math.pi * 1058.0 * t)
        ).astype(np.float32) * env * 0.22
        return l, r

    if cue == "thunder_swell":
        # Deep distant rolling theatrical thunder
        raw_l = _bandpass(rng.standard_normal(n).astype(np.float32), 32.0, 190.0)
        raw_r = _bandpass(rng.standard_normal(n).astype(np.float32), 34.0, 195.0)
        rumble = (0.5 + 0.5 * np.sin(2.0 * math.pi * 0.65 * t)) * np.exp(-0.35 * np.maximum(0.0, t - 0.5))
        env = _fade_env(n, 0.35, 1.0) * rumble.astype(np.float32)
        return raw_l * env * 0.85, raw_r * env * 0.85

    if cue == "sword_clash":
        # Crisp metallic steel blade impact + bright resonant ring
        impact_t = np.exp(-18.0 * t).astype(np.float32)
        ring_t = np.exp(-2.4 * t).astype(np.float32)
        scrape = _bandpass(rng.standard_normal(n).astype(np.float32), 2200.0, 7500.0) * impact_t * 0.65
        steel_l = (
            0.40 * np.sin(2.0 * math.pi * 1680.0 * t)
            + 0.30 * np.sin(2.0 * math.pi * 2890.0 * t)
            + 0.20 * np.sin(2.0 * math.pi * 4310.0 * t)
            + 0.12 * np.sin(2.0 * math.pi * 6120.0 * t)
        ).astype(np.float32) * ring_t * 0.42
        steel_r = (
            0.40 * np.sin(2.0 * math.pi * 1692.0 * t)
            + 0.30 * np.sin(2.0 * math.pi * 2905.0 * t)
            + 0.20 * np.sin(2.0 * math.pi * 4328.0 * t)
            + 0.12 * np.sin(2.0 * math.pi * 6145.0 * t)
        ).astype(np.float32) * ring_t * 0.42
        env = _fade_env(n, 0.005, 0.35)
        return (scrape + steel_l) * env * 0.55, (np.roll(scrape, 24) + steel_r) * env * 0.55

    if cue == "wing_whoosh":
        # Colossal eagle/creature wingbeat air-displacement swoosh with stereo pan
        peak_center = min(dur_s * 0.42, 1.4)
        whoosh_env = np.exp(-((t - peak_center) ** 2) / (2.0 * 0.26 ** 2)).astype(np.float32)
        whoosh_env2 = np.exp(-((t - (peak_center + 0.95)) ** 2) / (2.0 * 0.28 ** 2)).astype(np.float32) * 0.72
        beat_env = (whoosh_env + whoosh_env2) * _fade_env(n, 0.08, 0.35)
        air_l = _bandpass(rng.standard_normal(n).astype(np.float32), 75.0, 520.0)
        air_r = _bandpass(rng.standard_normal(n).astype(np.float32), 85.0, 560.0)
        thump = np.sin(2.0 * math.pi * 54.0 * t).astype(np.float32) * beat_env * 0.35
        pan = np.clip(t / max(0.5, dur_s), 0.15, 0.85).astype(np.float32)
        return (air_l * beat_env * (1.1 - pan) + thump) * 0.7, (air_r * beat_env * (0.2 + pan) + thump) * 0.7

    if cue == "war_horn":
        # Deep resonant ancient conch / battle horn swell
        env = _fade_env(n, 0.45, 0.95) * (0.75 + 0.25 * np.sin(2.0 * math.pi * 0.8 * t)).astype(np.float32)
        vib = 1.0 + 0.006 * np.sin(2.0 * math.pi * 4.5 * t)
        f0 = 110.0 * vib
        ph = 2.0 * math.pi * np.cumsum(f0) / SR
        horn = (
            0.55 * np.sin(ph)
            + 0.32 * np.sin(2.0 * ph)
            + 0.18 * np.sin(3.0 * ph)
            + 0.08 * np.sin(4.0 * ph)
        ).astype(np.float32) * env * 0.36
        breath = _bandpass(rng.standard_normal(n).astype(np.float32), 300.0, 1400.0) * env * 0.08
        return horn + breath, np.roll(horn, 64) + np.roll(breath, 32)

    if cue == "storm_roar":
        # High-altitude gale storm wind + deep cloud pressure
        gale_l = _bandpass(rng.standard_normal(n).astype(np.float32), 180.0, 1400.0) * 0.32
        gale_r = _bandpass(rng.standard_normal(n).astype(np.float32), 200.0, 1500.0) * 0.32
        sub_l = _bandpass(rng.standard_normal(n).astype(np.float32), 35.0, 140.0) * 0.55
        sub_r = _bandpass(rng.standard_normal(n).astype(np.float32), 38.0, 145.0) * 0.55
        gust = (0.55 + 0.45 * np.sin(2.0 * math.pi * 0.38 * t)).astype(np.float32)
        env = _fade_env(n, 0.5, 0.7) * gust
        return (gale_l + sub_l) * env * 0.65, (gale_r + sub_r) * env * 0.65

    if cue == "chariot_rumble":
        # Celestial flying vehicle / chariot low harmonic hum + airy rush
        hum = (0.5 * np.sin(2.0 * math.pi * 72.0 * t) + 0.25 * np.sin(2.0 * math.pi * 144.0 * t)).astype(np.float32)
        rush_l = _bandpass(rng.standard_normal(n).astype(np.float32), 110.0, 750.0) * 0.35
        rush_r = _bandpass(rng.standard_normal(n).astype(np.float32), 120.0, 780.0) * 0.35
        env = _fade_env(n, 0.45, 0.65)
        return (hum * 0.28 + rush_l) * env * 0.55, (hum * 0.28 + rush_r) * env * 0.55

    if cue == "water_cascade":
        # Lush waterfall / river cascade with bright mist shimmer
        body_l = _bandpass(rng.standard_normal(n).astype(np.float32), 160.0, 2600.0) * 0.34
        body_r = _bandpass(rng.standard_normal(n).astype(np.float32), 175.0, 2750.0) * 0.34
        env = _fade_env(n, 0.6, 0.8)
        return body_l * env * 0.45, body_r * env * 0.45

    return np.zeros(n, dtype=np.float32), np.zeros(n, dtype=np.float32)


def synthesize_cinematic_sfx_stem(
    cue_events: list[tuple[float, float, str]],
    total_duration: float,
    output_wav: Path,
) -> Path | None:
    """Render a stereo 48kHz WAV SFX stem for all scheduled (start_s, dur_s, cue) events.

    Returns output_wav if at least one valid cue was rendered, else None.
    """
    valid = [
        (float(st), float(dur), str(cue).strip().lower())
        for st, dur, cue in (cue_events or [])
        if str(cue or "").strip().lower() not in {"", "none"}
    ]
    if not valid or total_duration <= 0.5:
        return None

    total_n = int(math.ceil(float(total_duration) * SR))
    mix_l = np.zeros(total_n, dtype=np.float32)
    mix_r = np.zeros(total_n, dtype=np.float32)
    rng = np.random.default_rng(42 + len(valid))

    rendered = 0
    for start_s, dur_s, cue in valid:
        s_idx = max(0, int(round(start_s * SR)))
        if s_idx >= total_n - 100:
            continue
        l, r = _synth_cue(cue, min(dur_s, max(0.8, total_duration - start_s)), rng)
        end_idx = min(total_n, s_idx + len(l))
        seg = end_idx - s_idx
        if seg > 0:
            mix_l[s_idx:end_idx] += l[:seg]
            mix_r[s_idx:end_idx] += r[:seg]
            rendered += 1

    if rendered == 0:
        return None

    # Soft-clip normalize so SFX stem is rich, warm, and never clips
    peak = float(max(np.max(np.abs(mix_l)), np.max(np.abs(mix_r)), 1e-6))
    if peak > 0.85:
        scale = 0.85 / peak
        mix_l *= scale
        mix_r *= scale

    stereo = np.stack([mix_l, mix_r], axis=1)
    pcm = np.clip(stereo * 32767.0, -32767.0, 32767.0).astype("<i2")
    output_wav.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(output_wav), "wb") as wf:
        wf.setnchannels(2)
        wf.setsampwidth(2)
        wf.setframerate(SR)
        wf.writeframes(pcm.tobytes())
    return output_wav
