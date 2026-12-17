"""Theatrical post-production polish: audio-peak sync, unified 70mm grade, and cinema lower-thirds."""

from __future__ import annotations

from pathlib import Path
import subprocess

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont


def find_musical_climax_seconds(audio_path: Path, total_duration: float) -> float | None:
    """Fast (<0.5s) RMS energy peak detector via FFmpeg PCM pipe + NumPy.

    Finds the exact timestamp of the song's biggest musical crescendo/beat-drop
    inside the 35%-85% window so the 4K assembler can land the climax shot right on it.
    """
    if total_duration < 20.0 or not audio_path.exists():
        return None
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-i",
                str(audio_path),
                "-ac",
                "1",
                "-ar",
                "8000",
                "-f",
                "f32le",
                "-",
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        samples = np.frombuffer(proc.stdout, dtype=np.float32)
        if samples.size < 8000 * 10:
            return None
        win = 4000  # 0.5s windows at 8kHz
        n_win = samples.size // win
        if n_win < 10:
            return None
        blocks = samples[: n_win * win].reshape(n_win, win)
        rms = np.sqrt(np.mean(blocks * blocks, axis=1))
        lo = max(1, int(n_win * 0.35))
        hi = max(lo + 1, int(n_win * 0.85))
        peak_idx = lo + int(np.argmax(rms[lo:hi]))
        return round(peak_idx * 0.5, 2)
    except Exception:
        return None


def detect_musical_beat_onsets(
    audio_path: Path,
    total_duration: float,
    min_spacing_s: float = 0.45,
) -> list[float]:
    """Fast (<0.5s) percussive beat & drum-transient detector via FFmpeg PCM + NumPy.

    Returns sorted timestamps (in seconds) of strong drum hits, bass drops, and
    orchestral swells so Assemble 4K can snap combat/building cuts directly onto beats.
    """
    if total_duration < 8.0 or not audio_path.exists():
        return []
    try:
        proc = subprocess.run(
            [
                "ffmpeg",
                "-hide_banner",
                "-loglevel",
                "error",
                "-nostdin",
                "-i",
                str(audio_path),
                "-ac",
                "1",
                "-ar",
                "8000",
                "-af",
                "highpass=f=45,lowpass=f=2400",
                "-f",
                "f32le",
                "-",
            ],
            check=True,
            capture_output=True,
            timeout=30,
        )
        samples = np.frombuffer(proc.stdout, dtype=np.float32)
        if samples.size < 8000 * 4:
            return []
        hop = 400  # 50 ms resolution (20 Hz envelope)
        n_frames = samples.size // hop
        if n_frames < 20:
            return []
        blocks = samples[: n_frames * hop].reshape(n_frames, hop)
        env = np.sqrt(np.mean(blocks * blocks, axis=1))
        # Positive half-wave rectified energy flux (sharp drum/transient hits)
        flux = np.maximum(0.0, np.diff(env, prepend=env[0]))
        # Local adaptive threshold (rolling ~1.2s window)
        win = 24
        kernel = np.ones(win, dtype=np.float32) / float(win)
        local_mean = np.convolve(flux, kernel, mode="same")
        local_std = np.sqrt(np.maximum(0.0, np.convolve((flux - local_mean) ** 2, kernel, mode="same")))
        thresh = local_mean + 1.15 * local_std + 1e-4

        onsets: list[float] = []
        last_t = -min_spacing_s
        for idx in range(1, len(flux) - 1):
            if flux[idx] >= thresh[idx] and flux[idx] >= flux[idx - 1] and flux[idx] >= flux[idx + 1]:
                t_sec = round(idx * 0.05, 2)
                if 0.8 <= t_sec <= total_duration - 0.5 and (t_sec - last_t) >= min_spacing_s:
                    onsets.append(t_sec)
                    last_t = t_sec
        return onsets
    except Exception:
        return []


def ensure_concert_crowd_cheer_stem(
    fal_key: str,
    media_hosts: set[str],
    out_wav: Path,
) -> Path | None:
    """Generate and permanently cache a 12s authentic live stadium crowd cheer & clapping WAV
    via fal-ai/mmaudio-v2/text-to-audio (~$0.01 once ever, then $0 / 0s for every concert).

    Returns `out_wav` on success, or None so caller falls back gracefully to procedural crowd ambience.
    """
    if out_wav.exists() and out_wav.stat().st_size > 16384:
        return out_wav
    if not fal_key:
        return None
    try:
        from musicstudio.media_providers import download_media, poll_fal, submit_fal

        body = {
            "prompt": (
                "Authentic live arena concert crowd cheering enthusiastically, thousands of fans clapping hands "
                "and cheering with excited whistles and warm stadium room ambience, pure audience reaction only"
            ),
            "negative_prompt": "music, singing, vocals, guitar, drums, beat, synthesizer, microphone feedback, talking",
            "duration": 12,
            "num_steps": 25,
            "cfg_strength": 4.5,
        }
        task_id = submit_fal(fal_key, "fal-ai/mmaudio-v2/text-to-audio", body)
        result = None
        for _ in range(40):
            result = poll_fal(fal_key, "fal-ai/mmaudio-v2/text-to-audio", task_id)
            if result is not None:
                break
            _time.sleep(1.5)
        if not isinstance(result, dict):
            return None
        media_url = (
            (result.get("audio") or {}).get("url")
            or (result.get("video") or {}).get("url")
            or ""
        )
        if not media_url:
            return None
        with _tempfile.TemporaryDirectory(prefix="crowd-cheer-") as td:
            raw_dl = Path(td) / "crowd_raw.bin"
            download_media(media_url, media_hosts, raw_dl, limit=64 * 1024 * 1024)
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            tmp_wav = out_wav.with_suffix(".tmp.wav")
            subprocess.run(
                [
                    "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                    "-i", str(raw_dl),
                    "-vn", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
                    str(tmp_wav),
                ],
                check=True, capture_output=True, timeout=60,
            )
            tmp_wav.replace(out_wav)
        return out_wav if out_wav.exists() and out_wav.stat().st_size > 16384 else None
    except Exception:
        return None


def generate_clip_foley_mmaudio(
    fal_key: str,
    clip_path: Path,
    foley_prompt: str,
    duration_s: float,
    out_wav: Path,
    media_hosts: set[str],
) -> Path | None:
    """Generate frame-synced cinema foley & impact SFX for a single video clip via fal-ai/mmaudio-v2.

    Caches the 48kHz stereo WAV at `out_wav` so re-assembling never pays twice.
    Returns `out_wav` on success or None on graceful fallback.
    """
    if out_wav.exists() and out_wav.stat().st_size > 4096:
        return out_wav
    if not fal_key or not clip_path.exists():
        return None
    clean_prompt = str(foley_prompt or "").strip()
    if not clean_prompt:
        return None
    import time as _time
    import tempfile as _tempfile
    from musicstudio.media_providers import download_media, poll_fal, submit_fal, upload_fal_file

    try:
        video_url = upload_fal_file(fal_key, clip_path.read_bytes(), clip_path.name, "video/mp4")
        req_dur = round(max(2.0, min(10.0, float(duration_s or 5.0))), 2)
        body = {
            "video_url": video_url,
            "prompt": clean_prompt[:280],
            "negative_prompt": "music, singing, vocals, speech, dialogue, narration, background score, soundtrack, melody",
            "duration": req_dur,
            "cfg_strength": 4.5,
            "num_steps": 25,
        }
        task_id = submit_fal(fal_key, "fal-ai/mmaudio-v2", body)
        result = None
        for _ in range(40):
            result = poll_fal(fal_key, "fal-ai/mmaudio-v2", task_id)
            if result is not None:
                break
            _time.sleep(1.5)
        if not isinstance(result, dict):
            return None
        media_url = (
            (result.get("audio") or {}).get("url")
            or (result.get("video") or {}).get("url")
            or ""
        )
        if not media_url:
            return None
        with _tempfile.TemporaryDirectory(prefix="mmaudio-") as td:
            raw_dl = Path(td) / "foley_raw.bin"
            download_media(media_url, media_hosts, raw_dl, limit=64 * 1024 * 1024)
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            tmp_wav = out_wav.with_suffix(".tmp.wav")
            subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-y",
                    "-i",
                    str(raw_dl),
                    "-vn",
                    "-af",
                    "highpass=f=35,dynaudnorm=f=150:g=11,alimiter=limit=0.92",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s16le",
                    str(tmp_wav),
                ],
                check=True,
                capture_output=True,
                timeout=60,
            )
            tmp_wav.replace(out_wav)
        return out_wav if out_wav.exists() and out_wav.stat().st_size > 4096 else None
    except Exception:
        return None


def build_foley_audio_track(
    clip_events: list[tuple[float, float, Path]],
    total_duration: float,
    out_wav: Path,
) -> Path | None:
    """Assemble per-clip MMAudio foley WAVs into one timeline-synced stereo stem."""
    valid = [(t, d, p) for (t, d, p) in clip_events if p.exists() and p.stat().st_size > 4096 and d > 0.3]
    if not valid or total_duration <= 1.0:
        return None
    try:
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
        cmd += ["-f", "lavfi", "-t", f"{total_duration:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
        for _, _, p in valid:
            cmd += ["-i", str(p)]
        filters = []
        mix_labels = ["[0:a]"]
        for idx, (start_t, dur_s, _) in enumerate(valid, start=1):
            delay_ms = max(0, int(round(start_t * 1000.0)))
            fade_out_st = max(0.1, dur_s - 0.20)
            filters.append(
                f"[{idx}:a]atrim=0:{dur_s:.3f},asetpts=PTS-STARTPTS,"
                f"afade=t=in:st=0:d=0.15,afade=t=out:st={fade_out_st:.3f}:d=0.20,"
                f"adelay={delay_ms}|{delay_ms}[f{idx}]"
            )
            mix_labels.append(f"[f{idx}]")
        filters.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0,alimiter=limit=0.95[fout]"
        )
        cmd += [
            "-filter_complex",
            ";".join(filters),
            "-map",
            "[fout]",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "pcm_s16le",
            str(out_wav),
        ]
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(cmd, check=True, capture_output=True, timeout=180)
        return out_wav if out_wav.exists() and out_wav.stat().st_size > 4096 else None
    except Exception:
        return None


def _pick_font(size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    candidates = (
        [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        ]
        if bold
        else [
            "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
            "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        ]
    )
    for fp in candidates:
        if Path(fp).exists():
            try:
                return ImageFont.truetype(fp, size)
            except Exception:
                pass
    return ImageFont.load_default()


def render_lower_third_png(
    width: int,
    height: int,
    label: str,
    out_png: Path,
    rank_badge: str = "",
    fact_callout: str = "",
) -> Path | None:
    """Render a luxury National-Geographic / Netflix gold-accent lower-third + optional upper-right Fact/Stat Callout PNG overlay."""
    clean_label = str(label or "").strip()
    clean_fact = str(fact_callout or "").strip()
    if not clean_label and not clean_fact:
        return None
    scale = width / 1920.0
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    font_main = _pick_font(max(20, int(36 * scale)), bold=True)
    font_badge = _pick_font(max(16, int(24 * scale)), bold=True)

    pad_x = int(28 * scale)
    pad_y = int(18 * scale)
    bar_w = max(4, int(7 * scale))
    margin_left = int(76 * scale)
    margin_bottom = int(96 * scale)

    if clean_label:
        bbox = draw.textbbox((0, 0), clean_label, font=font_main)
        tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]

        badge_w = 0
        badge_h = 0
        if rank_badge:
            bb = draw.textbbox((0, 0), rank_badge, font=font_badge)
            badge_w = (bb[2] - bb[0]) + int(24 * scale)
            badge_h = (bb[3] - bb[1]) + int(12 * scale)

        box_w = min(int(width * 0.78), bar_w + pad_x * 2 + tw + (badge_w + int(16 * scale) if badge_w else 0))
        box_h = max(th + pad_y * 2, badge_h + pad_y)
        x0 = margin_left
        y0 = height - margin_bottom - box_h

        # Translucent dark cinema glass card
        draw.rounded_rectangle(
            [x0, y0, x0 + box_w, y0 + box_h],
            radius=int(10 * scale),
            fill=(12, 15, 22, 188),
        )
        # Molten gold vertical accent bar
        draw.rectangle(
            [x0, y0 + int(6 * scale), x0 + bar_w, y0 + box_h - int(6 * scale)],
            fill=(238, 192, 92, 245),
        )

        cur_x = x0 + bar_w + pad_x
        if rank_badge:
            by0 = y0 + (box_h - badge_h) // 2
            draw.rounded_rectangle(
                [cur_x, by0, cur_x + badge_w, by0 + badge_h],
                radius=int(6 * scale),
                fill=(238, 192, 92, 235),
            )
            draw.text(
                (cur_x + int(12 * scale), by0 + int(4 * scale)),
                rank_badge,
                font=font_badge,
                fill=(18, 16, 12, 255),
            )
            cur_x += badge_w + int(16 * scale)

        ty = y0 + (box_h - th) // 2 - int(3 * scale)
        draw.text((cur_x + 2, ty + 2), clean_label, font=font_main, fill=(0, 0, 0, 175))
        draw.text((cur_x, ty), clean_label, font=font_main, fill=(248, 245, 236, 250))

    if clean_fact:
        import textwrap as _tw
        font_eyebrow = _pick_font(max(13, int(19 * scale)), bold=True)
        font_fact = _pick_font(max(17, int(27 * scale)), bold=False)
        wrapped_lines = _tw.wrap(clean_fact, width=36)[:3]
        f_pad_x = int(24 * scale)
        f_pad_y = int(16 * scale)
        line_gap = int(8 * scale)
        eb_txt = "EDUCATIONAL FACT"
        eb_bb = draw.textbbox((0, 0), eb_txt, font=font_eyebrow)
        eb_w, eb_h = eb_bb[2] - eb_bb[0], eb_bb[3] - eb_bb[1]
        line_dims = [draw.textbbox((0, 0), ln, font=font_fact) for ln in wrapped_lines]
        max_lw = max([eb_w] + [b[2] - b[0] for b in line_dims])
        line_h = max([b[3] - b[1] for b in line_dims] or [int(28 * scale)])
        f_box_w = min(int(width * 0.40), bar_w + f_pad_x * 2 + max_lw)
        f_box_h = f_pad_y * 2 + eb_h + line_gap + len(wrapped_lines) * (line_h + line_gap)
        fx0 = width - int(72 * scale) - f_box_w
        fy0 = int(68 * scale)
        draw.rounded_rectangle(
            [fx0, fy0, fx0 + f_box_w, fy0 + f_box_h],
            radius=int(10 * scale),
            fill=(12, 15, 22, 192),
        )
        draw.rectangle(
            [fx0, fy0 + int(6 * scale), fx0 + bar_w, fy0 + f_box_h - int(6 * scale)],
            fill=(238, 192, 92, 245),
        )
        tx = fx0 + bar_w + f_pad_x
        ty_cur = fy0 + f_pad_y
        draw.text((tx, ty_cur), eb_txt, font=font_eyebrow, fill=(238, 192, 92, 245))
        ty_cur += eb_h + line_gap
        for ln in wrapped_lines:
            draw.text((tx + 1, ty_cur + 1), ln, font=font_fact, fill=(0, 0, 0, 165))
            draw.text((tx, ty_cur), ln, font=font_fact, fill=(246, 244, 238, 250))
            ty_cur += line_h + line_gap

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, "PNG")
    return out_png


def render_webseries_endcard_png(
    width: int,
    height: int,
    out_png: Path,
    text: str = "TO BE CONTINUED...",
) -> Path:
    """Render a dramatic prestige-webseries closing overlay card."""
    scale = width / 1920.0
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    font = _pick_font(max(26, int(54 * scale)), bold=True)
    bbox = draw.textbbox((0, 0), text, font=font)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    tx = (width - tw) // 2
    ty = height - int(150 * scale) - th
    pad_x = int(40 * scale)
    pad_y = int(20 * scale)
    draw.rounded_rectangle(
        [tx - pad_x, ty - pad_y, tx + tw + pad_x, ty + th + pad_y],
        radius=int(10 * scale),
        fill=(10, 12, 18, 190),
    )
    draw.text((tx + 2, ty + 2), text, font=font, fill=(0, 0, 0, 200))
    draw.text((tx, ty), text, font=font, fill=(242, 206, 124, 255))
    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, "PNG")
    return out_png


def render_epic_title_card_png(
    width: int,
    height: int,
    title: str,
    subtitle: str,
    out_png: Path,
) -> Path | None:
    """Render a theatrical embossed molten-gold opening title card PNG overlay (transparent background)."""
    clean_title = str(title or "").strip().upper()
    if not clean_title:
        return None
    clean_sub = str(subtitle or "").strip()
    scale = width / 1920.0
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    # Subtle bottom-third dark gradient band so gold lettering pops cleanly over bright clouds/sky
    band_top = int(height * 0.56)
    band_bot = int(height * 0.90)
    for y in range(band_top, band_bot):
        prog = (y - band_top) / max(1, (band_bot - band_top))
        alpha = int(135 * np.sin(prog * np.pi))
        draw.line([(0, y), (width, y)], fill=(8, 10, 16, alpha))

    font_size = max(36, int(78 * scale))
    font_title = _pick_font(font_size, bold=True)
    # Shrink font cleanly if title is wide
    while font_size > max(24, int(40 * scale)):
        bb = draw.textbbox((0, 0), clean_title, font=font_title)
        if (bb[2] - bb[0]) <= int(width * 0.84):
            break
        font_size -= max(2, int(4 * scale))
        font_title = _pick_font(font_size, bold=True)

    bb = draw.textbbox((0, 0), clean_title, font=font_title)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    tx = (width - tw) // 2
    ty = int(height * 0.68) - th // 2

    # Subtle molten-gold ornamental divider rule above/below title
    rule_w = min(int(width * 0.42), max(int(220 * scale), int(tw * 0.55)))
    rx0 = (width - rule_w) // 2
    ry_top = ty - int(22 * scale)
    draw.rectangle([rx0, ry_top, rx0 + rule_w, ry_top + max(2, int(3 * scale))], fill=(238, 192, 92, 215))

    # Drop shadow + warm golden emboss highlight + rich gold face
    sh = max(2, int(4 * scale))
    draw.text((tx + sh, ty + sh), clean_title, font=font_title, fill=(0, 0, 0, 220))
    draw.text((tx - 1, ty - 1), clean_title, font=font_title, fill=(255, 240, 195, 190))
    draw.text((tx, ty), clean_title, font=font_title, fill=(242, 202, 114, 255))

    if clean_sub:
        font_sub = _pick_font(max(18, int(28 * scale)), bold=False)
        sbb = draw.textbbox((0, 0), clean_sub, font=font_sub)
        sw = sbb[2] - sbb[0]
        sx = (width - sw) // 2
        sy = ty + th + int(22 * scale)
        draw.text((sx + 2, sy + 2), clean_sub, font=font_sub, fill=(0, 0, 0, 210))
        draw.text((sx, sy), clean_sub, font=font_sub, fill=(244, 236, 218, 235))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, "PNG")
    return out_png


def render_epilogue_card_png(
    width: int,
    height: int,
    line: str,
    out_png: Path,
) -> Path | None:
    """Render a poetic closing epilogue/verse overlay card for the final fade-out."""
    clean = str(line or "").strip()
    if not clean:
        return None
    scale = width / 1920.0
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    band_top = int(height * 0.64)
    band_bot = int(height * 0.90)
    for y in range(band_top, band_bot):
        prog = (y - band_top) / max(1, (band_bot - band_top))
        alpha = int(145 * np.sin(prog * np.pi))
        draw.line([(0, y), (width, y)], fill=(8, 10, 16, alpha))

    font_size = max(22, int(40 * scale))
    font = _pick_font(font_size, bold=False)
    while font_size > max(16, int(24 * scale)):
        bb = draw.textbbox((0, 0), clean, font=font)
        if (bb[2] - bb[0]) <= int(width * 0.84):
            break
        font_size -= max(2, int(3 * scale))
        font = _pick_font(font_size, bold=False)

    bb = draw.textbbox((0, 0), clean, font=font)
    tw, th = bb[2] - bb[0], bb[3] - bb[1]
    tx = (width - tw) // 2
    ty = int(height * 0.76) - th // 2

    draw.text((tx + 2, ty + 2), clean, font=font, fill=(0, 0, 0, 220))
    draw.text((tx, ty), clean, font=font, fill=(246, 224, 168, 248))

    out_png.parent.mkdir(parents=True, exist_ok=True)
    img.save(out_png, "PNG")
    return out_png


# Unified 70mm theatrical cinema color-grade FFmpeg filter:
# subtle filmic S-curve, warm sunlit highlights / cool deep shadows, crisp micro-contrast, and fine 35mm organic grain
UNIFIED_CINEMA_GRADE_VF = (
    "curves=m='0/0 0.12/0.095 0.5/0.515 0.88/0.915 1/1',"
    "colorbalance=rs=-0.018:gs=0.0:bs=0.025:rh=0.025:gh=0.01:bh=-0.018,"
    "eq=contrast=1.04:saturation=1.07:gamma=1.01,"
    "unsharp=5:5:0.65:3:3:0.0,"
    "noise=alls=3:allf=t"
)

# Optional 2.39:1 IMAX / CinemaScope anamorphic letterbox overlay (clean black mattes top & bottom)
CINEMASCOPE_239_VF = (
    "drawbox=x=0:y=0:w=iw:h=trunc(ih*0.122):color=black@1:t=fill,"
    "drawbox=x=0:y=ih-trunc(ih*0.122):w=iw:h=trunc(ih*0.122):color=black@1:t=fill"
)

# Broadcast studio audio mastering & light hiss-reduction chain for Suno/AI audio (-14 LUFS, zero clipping)
CLEAN_STUDIO_AUDIO_AF = (
    "highpass=f=28,"
    "afftdn=nf=-28:nr=10:nt=w,"
    "equalizer=f=3200:t=q:w=1.8:g=1.2,"
    "equalizer=f=12500:t=q:w=1.2:g=-1.5,"
    "loudnorm=I=-14:TP=-1.0:LRA=11"
)


def master_clean_audio_bytes(
    raw_bytes: bytes,
    output_format: str = "wav",
    sample_rate: int = 48000,
) -> bytes:
    """Apply a fast (<1.5s) surgical studio denoise & -14 LUFS broadcast mastering pass.

    Defaults to uncompressed 48 kHz stereo PCM WAV (zero extra MP3 compression before 4K video editing),
    with an optional compressed 320k MP3 mode when `output_format == 'mp3'`.
    """
    import tempfile

    if not raw_bytes or len(raw_bytes) < 2048:
        return raw_bytes
    fmt = "mp3" if str(output_format or "wav").strip().lower() == "mp3" else "wav"
    sr = int(sample_rate or 48000)
    try:
        with tempfile.TemporaryDirectory(prefix="studio-audio-clean-") as td:
            src = Path(td) / "in.audio"
            dst = Path(td) / f"out.{fmt}"
            src.write_bytes(raw_bytes)
            codec_args = (
                ["-c:a", "libmp3lame", "-b:a", "320k"]
                if fmt == "mp3"
                else ["-c:a", "pcm_s16le"]
            )
            subprocess.run(
                [
                    "ffmpeg",
                    "-hide_banner",
                    "-loglevel",
                    "error",
                    "-nostdin",
                    "-y",
                    "-i",
                    str(src),
                    "-af",
                    CLEAN_STUDIO_AUDIO_AF,
                    *codec_args,
                    "-ar",
                    str(sr),
                    "-ac",
                    "2",
                    str(dst),
                ],
                check=True,
                capture_output=True,
                timeout=90,
            )
            cleaned = dst.read_bytes()
            return cleaned if len(cleaned) > 2048 else raw_bytes
    except Exception:
        return raw_bytes


CHARACTER_VOICE_CATALOG: dict[str, dict[str, list[dict[str, str]]]] = {
    "en": {
        "male": [
            {"id": "en-US-AndrewNeural|0|+0Hz", "voice": "en-US-AndrewNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Andrew (US · Warm Lead Male)"},
            {"id": "en-US-BrianNeural|0|+0Hz", "voice": "en-US-BrianNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Brian (US · Friendly Supporting Male)"},
            {"id": "en-US-GuyNeural|+3|+2Hz", "voice": "en-US-GuyNeural", "rate": "+3%", "pitch": "+2Hz", "label": "Guy (US · Energetic Comic Male)"},
            {"id": "en-GB-RyanNeural|-2|-2Hz", "voice": "en-GB-RyanNeural", "rate": "-2%", "pitch": "-2Hz", "label": "Ryan (UK · Deep Mature Male)"},
            {"id": "en-AU-WilliamNeural|0|+0Hz", "voice": "en-AU-WilliamNeural", "rate": "+0%", "pitch": "+0Hz", "label": "William (AU · Casual Male)"},
            {"id": "en-CA-LiamNeural|0|+0Hz", "voice": "en-CA-LiamNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Liam (CA · Natural Male)"},
        ],
        "female": [
            {"id": "en-US-AriaNeural|0|+0Hz", "voice": "en-US-AriaNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Aria (US · Expressive Lead Female)"},
            {"id": "en-US-JennyNeural|0|+0Hz", "voice": "en-US-JennyNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Jenny (US · Warm Supporting Female)"},
            {"id": "en-US-AvaNeural|+2|+1Hz", "voice": "en-US-AvaNeural", "rate": "+2%", "pitch": "+1Hz", "label": "Ava (US · Playful Female)"},
            {"id": "en-GB-SoniaNeural|-2|-1Hz", "voice": "en-GB-SoniaNeural", "rate": "-2%", "pitch": "-1Hz", "label": "Sonia (UK · Poised Female)"},
            {"id": "en-AU-NatashaNeural|0|+0Hz", "voice": "en-AU-NatashaNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Natasha (AU · Bright Female)"},
            {"id": "en-CA-ClaraNeural|0|+0Hz", "voice": "en-CA-ClaraNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Clara (CA · Gentle Female)"},
        ],
    },
    "te": {
        "male": [
            {"id": "te-IN-MohanNeural|0|+0Hz", "voice": "te-IN-MohanNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Mohan (Telugu · Warm Lead Male)"},
            {"id": "te-IN-MohanNeural|-3|-5Hz", "voice": "te-IN-MohanNeural", "rate": "-3%", "pitch": "-5Hz", "label": "Mohan Deep (Telugu · Elder / Supporting Male)"},
            {"id": "te-IN-MohanNeural|+5|+5Hz", "voice": "te-IN-MohanNeural", "rate": "+5%", "pitch": "+5Hz", "label": "Mohan Lively (Telugu · Friend / Comic Male)"},
            {"id": "en-IN-PrabhatNeural|0|+0Hz", "voice": "en-IN-PrabhatNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Prabhat (Indian English · Supporting Male)"},
        ],
        "female": [
            {"id": "te-IN-ShrutiNeural|0|+0Hz", "voice": "te-IN-ShrutiNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Shruti (Telugu · Expressive Lead Female)"},
            {"id": "te-IN-ShrutiNeural|-3|-4Hz", "voice": "te-IN-ShrutiNeural", "rate": "-3%", "pitch": "-4Hz", "label": "Shruti Warm (Telugu · Mother / Supporting Female)"},
            {"id": "te-IN-ShrutiNeural|+4|+5Hz", "voice": "te-IN-ShrutiNeural", "rate": "+4%", "pitch": "+5Hz", "label": "Shruti Bright (Telugu · Friend / Younger Female)"},
            {"id": "en-IN-NeerjaNeural|0|+0Hz", "voice": "en-IN-NeerjaNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Neerja (Indian English · Supporting Female)"},
        ],
    },
    "hi": {
        "male": [
            {"id": "hi-IN-MadhurNeural|0|+0Hz", "voice": "hi-IN-MadhurNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Madhur (Hindi · Warm Lead Male)"},
            {"id": "hi-IN-MadhurNeural|-3|-5Hz", "voice": "hi-IN-MadhurNeural", "rate": "-3%", "pitch": "-5Hz", "label": "Madhur Deep (Hindi · Elder / Supporting Male)"},
            {"id": "hi-IN-MadhurNeural|+5|+5Hz", "voice": "hi-IN-MadhurNeural", "rate": "+5%", "pitch": "+5Hz", "label": "Madhur Lively (Hindi · Friend / Comic Male)"},
        ],
        "female": [
            {"id": "hi-IN-SwaraNeural|0|+0Hz", "voice": "hi-IN-SwaraNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Swara (Hindi · Expressive Lead Female)"},
            {"id": "hi-IN-SwaraNeural|-3|-4Hz", "voice": "hi-IN-SwaraNeural", "rate": "-3%", "pitch": "-4Hz", "label": "Swara Warm (Hindi · Supporting Female)"},
            {"id": "hi-IN-SwaraNeural|+4|+5Hz", "voice": "hi-IN-SwaraNeural", "rate": "+4%", "pitch": "+5Hz", "label": "Swara Bright (Hindi · Younger Female)"},
        ],
    },
    "ta": {
        "male": [
            {"id": "ta-IN-ValluvarNeural|0|+0Hz", "voice": "ta-IN-ValluvarNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Valluvar (Tamil · Lead Male)"},
            {"id": "ta-IN-ValluvarNeural|-3|-5Hz", "voice": "ta-IN-ValluvarNeural", "rate": "-3%", "pitch": "-5Hz", "label": "Valluvar Deep (Tamil · Supporting Male)"},
            {"id": "ta-IN-ValluvarNeural|+5|+5Hz", "voice": "ta-IN-ValluvarNeural", "rate": "+5%", "pitch": "+5Hz", "label": "Valluvar Lively (Tamil · Friend Male)"},
        ],
        "female": [
            {"id": "ta-IN-PallaviNeural|0|+0Hz", "voice": "ta-IN-PallaviNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Pallavi (Tamil · Lead Female)"},
            {"id": "ta-IN-PallaviNeural|-3|-4Hz", "voice": "ta-IN-PallaviNeural", "rate": "-3%", "pitch": "-4Hz", "label": "Pallavi Warm (Tamil · Supporting Female)"},
            {"id": "ta-IN-PallaviNeural|+4|+5Hz", "voice": "ta-IN-PallaviNeural", "rate": "+4%", "pitch": "+5Hz", "label": "Pallavi Bright (Tamil · Younger Female)"},
        ],
    },
    "kn": {
        "male": [
            {"id": "kn-IN-GaganNeural|0|+0Hz", "voice": "kn-IN-GaganNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Gagan (Kannada · Lead Male)"},
            {"id": "kn-IN-GaganNeural|-3|-5Hz", "voice": "kn-IN-GaganNeural", "rate": "-3%", "pitch": "-5Hz", "label": "Gagan Deep (Kannada · Supporting Male)"},
        ],
        "female": [
            {"id": "kn-IN-SapnaNeural|0|+0Hz", "voice": "kn-IN-SapnaNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Sapna (Kannada · Lead Female)"},
            {"id": "kn-IN-SapnaNeural|-3|-4Hz", "voice": "kn-IN-SapnaNeural", "rate": "-3%", "pitch": "-4Hz", "label": "Sapna Warm (Kannada · Supporting Female)"},
        ],
    },
    "es": {
        "male": [
            {"id": "es-MX-JorgeNeural|0|+0Hz", "voice": "es-MX-JorgeNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Jorge (Spanish · Lead Male)"},
            {"id": "es-ES-AlvaroNeural|0|+0Hz", "voice": "es-ES-AlvaroNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Alvaro (Spanish · Supporting Male)"},
        ],
        "female": [
            {"id": "es-MX-DaliaNeural|0|+0Hz", "voice": "es-MX-DaliaNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Dalia (Spanish · Lead Female)"},
            {"id": "es-ES-ElviraNeural|0|+0Hz", "voice": "es-ES-ElviraNeural", "rate": "+0%", "pitch": "+0Hz", "label": "Elvira (Spanish · Supporting Female)"},
        ],
    },
}


def get_voice_options_for_language(language: str) -> list[dict[str, str]]:
    """Return all selectable neural voice presets for a language (with gender tags)."""
    lang = (language or "en").split("-")[0].strip().lower()
    cat = CHARACTER_VOICE_CATALOG.get(lang) or CHARACTER_VOICE_CATALOG["en"]
    out: list[dict[str, str]] = []
    for g in ("male", "female"):
        for item in cat.get(g, []):
            out.append({**item, "gender": g})
    return out


def assign_default_character_voices(
    characters: list[dict] | None,
    language: str,
    saved_overrides: dict[str, dict] | None = None,
) -> list[dict]:
    """Auto-assign distinct Lead vs Supporting voices by gender for every character, merging saved overrides."""
    lang = (language or "en").split("-")[0].strip().lower()
    cat = CHARACTER_VOICE_CATALOG.get(lang) or CHARACTER_VOICE_CATALOG["en"]
    overrides = saved_overrides if isinstance(saved_overrides, dict) else {}
    used_idx = {"male": 0, "female": 0}
    raw_chars = [c for c in (characters or []) if isinstance(c, dict) and str(c.get("name") or "").strip()]
    ordered = sorted(raw_chars, key=lambda c: 0 if str(c.get("billing") or "").lower() == "lead" else 1)
    by_name: dict[str, dict] = {}
    for ch in ordered:
        name = str(ch["name"]).strip()
        billing = str(ch.get("billing") or "supporting").strip().lower()
        gender_raw = str(ch.get("gender") or "male").strip().lower()
        gender = "female" if gender_raw == "female" else "male"
        pool = cat.get(gender) or CHARACTER_VOICE_CATALOG["en"][gender]
        if billing == "lead":
            pick = pool[0]
            used_idx[gender] = max(used_idx[gender], 1)
        else:
            slot = used_idx[gender] if len(pool) > 1 else 0
            pick = pool[slot % len(pool)]
            used_idx[gender] = slot + 1
        ov = overrides.get(name) or overrides.get(name.lower())
        if isinstance(ov, dict) and ov.get("voice"):
            chosen = {
                "voice_id": str(ov.get("voice_id") or f"{ov['voice']}|0|+0Hz"),
                "voice": str(ov["voice"]),
                "rate": str(ov.get("rate") or "+0%"),
                "pitch": str(ov.get("pitch") or "+0Hz"),
                "label": str(ov.get("label") or ov["voice"]),
            }
        else:
            chosen = {
                "voice_id": pick["id"],
                "voice": pick["voice"],
                "rate": pick["rate"],
                "pitch": pick["pitch"],
                "label": pick["label"],
            }
        by_name[name] = {
            "name": name,
            "billing": billing,
            "gender": gender,
            "role": str(ch.get("role") or ""),
            **chosen,
        }
    return [by_name[str(c["name"]).strip()] for c in raw_chars if str(c["name"]).strip() in by_name]


def synthesize_dialogue_track(
    dialogue_events: list[tuple[float, float, str, str]],
    characters: list[dict] | None,
    language: str,
    total_duration: float,
    out_wav: Path,
    character_voices: dict[str, dict] | None = None,
) -> Path | None:
    """Synthesize multi-character spoken dialogue lines with distinct neural voices per character & exact timeline placement.

    dialogue_events: list of (start_sec, max_dur_sec, speaker_name, line_text)
    """
    valid_events = [(t, d, sp.strip(), ln.strip()) for (t, d, sp, ln) in dialogue_events if ln and ln.strip()]
    if not valid_events or total_duration <= 1.0:
        return None
    import asyncio
    import tempfile
    try:
        import edge_tts
    except Exception:
        return None

    assigned_list = assign_default_character_voices(characters, language, saved_overrides=character_voices)
    assigned_map: dict[str, dict] = {a["name"].lower(): a for a in assigned_list}
    fallback_opts = get_voice_options_for_language(language)
    default_male = next((v for v in fallback_opts if v["gender"] == "male"), {"voice": "en-US-AndrewNeural", "rate": "+0%", "pitch": "+0Hz"})

    def _pick_voice_and_pitch(speaker: str) -> tuple[str, str, str]:
        sp_low = speaker.lower()
        prof = assigned_map.get(sp_low) or next((v for k, v in assigned_map.items() if k in sp_low or sp_low in k), None)
        if prof:
            return prof["voice"], prof.get("rate") or "+0%", prof.get("pitch") or "+0Hz"
        return default_male["voice"], default_male.get("rate") or "+0%", default_male.get("pitch") or "+0Hz"

    async def _gen_all(td_path: Path) -> list[tuple[float, float, Path]]:
        out_items: list[tuple[float, float, Path]] = []
        for idx, (st, md, sp, ln) in enumerate(valid_events):
            voice, rate, pitch = _pick_voice_and_pitch(sp)
            mp3_p = td_path / f"dlg-{idx}.mp3"
            try:
                comm = edge_tts.Communicate(ln, voice=voice, rate=rate, pitch=pitch)
                await asyncio.wait_for(comm.save(str(mp3_p)), timeout=35.0)
                if mp3_p.exists() and mp3_p.stat().st_size > 512:
                    out_items.append((st, md, mp3_p))
            except Exception:
                try:
                    comm = edge_tts.Communicate(ln, voice=voice, rate="+0%", pitch="+0Hz")
                    await asyncio.wait_for(comm.save(str(mp3_p)), timeout=35.0)
                    if mp3_p.exists() and mp3_p.stat().st_size > 512:
                        out_items.append((st, md, mp3_p))
                except Exception:
                    continue
        return out_items

    try:
        with tempfile.TemporaryDirectory(prefix="studio-dialogue-") as td:
            td_path = Path(td)
            items = asyncio.run(_gen_all(td_path))
            if not items:
                return None
            cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
            cmd += ["-f", "lavfi", "-t", f"{total_duration:.3f}", "-i", "anullsrc=r=48000:cl=stereo"]
            for _, _, p in items:
                cmd += ["-i", str(p)]
            filters = []
            mix_labels = ["[0:a]"]
            for idx, (st, md, _) in enumerate(items, start=1):
                delay_ms = max(0, int(round((st + 0.25) * 1000.0)))
                filters.append(
                    f"[{idx}:a]highpass=f=85,equalizer=f=3000:t=q:w=1.5:g=2.5,"
                    f"atrim=0:{max(1.5, md + 1.2):.3f},asetpts=PTS-STARTPTS,"
                    f"adelay={delay_ms}|{delay_ms}[d{idx}]"
                )
                mix_labels.append(f"[d{idx}]")
            filters.append(
                f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:normalize=0,alimiter=limit=0.95[dout]"
            )
            cmd += [
                "-filter_complex", ";".join(filters),
                "-map", "[dout]",
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le",
                str(out_wav),
            ]
            out_wav.parent.mkdir(parents=True, exist_ok=True)
            subprocess.run(cmd, check=True, capture_output=True, timeout=180)
            return out_wav if out_wav.exists() and out_wav.stat().st_size > 4096 else None
    except Exception:
        return None


def render_vertical_trailer_9x16(
    clip_paths: list[Path],
    audio_path: Path,
    timeline: list[dict],
    title: str,
    out_mp4: Path,
    target_seconds: float = 24.0,
) -> Path | None:
    """Auto-cut a punchy 20-30s 1080x1920 9:16 vertical trailer (YouTube Shorts / Reels) from top climax/building shots."""
    if not clip_paths or not audio_path.exists():
        return None
    import tempfile

    # Pick highest-impact shots (climax first, then building, then opening) while keeping chronological order
    scored: list[tuple[int, int]] = []
    for idx in range(len(clip_paths)):
        meta = timeline[idx] if idx < len(timeline) else {}
        pz = str(meta.get("pacing_zone") or "").strip().lower()
        score = 3 if pz == "climax" else (2 if pz == "building" else (1 if idx == 0 else 0))
        scored.append((score, idx))
    max_shots = max(3, min(len(clip_paths), int(round(target_seconds / 3.2))))
    top_indices = sorted([idx for _, idx in sorted(scored, key=lambda x: (-x[0], x[1]))[:max_shots]])
    if not top_indices:
        top_indices = list(range(min(5, len(clip_paths))))

    shot_dur = round(max(2.6, min(4.0, (target_seconds + 0.25 * (len(top_indices) - 1)) / len(top_indices))), 2)
    actual_dur = round(len(top_indices) * shot_dur - 0.25 * max(0, len(top_indices) - 1), 2)

    # Align trailer audio to the musical climax crescendo
    try:
        proc_d = subprocess.run(
            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(audio_path)],
            check=True, capture_output=True, text=True, timeout=15,
        )
        aud_total = float((proc_d.stdout or "60").strip())
    except Exception:
        aud_total = 60.0
    peak_s = find_musical_climax_seconds(audio_path, aud_total) or (aud_total * 0.45)
    aud_start = max(0.0, min(max(0.0, aud_total - actual_dur - 1.0), peak_s - actual_dur * 0.45))

    with tempfile.TemporaryDirectory(prefix="studio-vertical-") as td:
        td_path = Path(td)
        title_png = render_epic_title_card_png(1080, 1920, title, "OFFICIAL TRAILER", td_path / "title-9x16.png") if title else None

        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
        for idx in top_indices:
            cmd += ["-i", str(clip_paths[idx])]
        aud_idx = len(top_indices)
        cmd += ["-ss", f"{aud_start:.2f}", "-t", f"{actual_dur:.2f}", "-i", str(audio_path)]
        title_idx = None
        if title_png is not None and title_png.exists():
            title_idx = aud_idx + 1
            cmd += ["-loop", "1", "-i", str(title_png)]

        filters = []
        for k in range(len(top_indices)):
            filters.append(
                f"[{k}:v]scale=1080:1920:force_original_aspect_ratio=increase:flags=bicubic,"
                f"crop=1080:1920,setsar=1,fps=24,trim=0:{shot_dur:.2f},setpts=PTS-STARTPTS[v{k}]"
            )
        prev = "v0"
        t_end = shot_dur
        for k in range(1, len(top_indices)):
            d_xf = 0.25
            off = round(max(0.0, t_end - d_xf), 3)
            out_l = f"xf{k}"
            filters.append(f"[{prev}][v{k}]xfade=transition=fade:duration={d_xf:.2f}:offset={off:.3f}[{out_l}]")
            prev = out_l
            t_end = off + shot_dur
        if title_idx is not None:
            filters.append(
                f"[{title_idx}:v]format=rgba,fade=t=in:st=0.25:d=0.45:alpha=1,fade=t=out:st=2.8:d=0.5:alpha=1[tov];"
                f"[{prev}][tov]overlay=0:0:shortest=1:enable='between(t,0.2,3.4)'[vt]"
            )
            prev = "vt"
        fade_out = max(0.5, actual_dur - 1.0)
        filters.append(
            f"[{prev}]{UNIFIED_CINEMA_GRADE_VF},fade=t=in:st=0:d=0.4,fade=t=out:st={fade_out:.2f}:d=1.0,format=yuv420p[vout]"
        )
        filters.append(
            f"[{aud_idx}:a]afade=t=in:st=0:d=0.4,afade=t=out:st={fade_out:.2f}:d=1.0,alimiter=limit=0.96[aout]"
        )
        cmd += [
            "-filter_complex", ";".join(filters),
            "-map", "[vout]", "-map", "[aout]",
            "-t", f"{actual_dur:.2f}",
            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "19",
            "-pix_fmt", "yuv420p", "-threads", "0",
            "-c:a", "aac", "-b:a", "256k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart",
            str(out_mp4),
        ]
        out_mp4.parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(cmd, check=True, capture_output=True, timeout=600)
        return out_mp4 if out_mp4.exists() and out_mp4.stat().st_size > 10000 else None


def check_clip_motion_qa(clip_path: Path, openai_key: str, context: dict | None = None) -> dict:
    """Multi-frame (Start/Mid/End) Vision Motion QA gate (~$0.0007/clip) checking hallucinations, duplicate limbs, watches, distortion, root cause & fix."""
    if not openai_key or not clip_path.exists():
        return {"pass": True, "severity": "ok", "issues": [], "note": "skipped", "likely_cause": "", "how_to_fix": "", "retake_prompt_tweak": ""}
    import base64
    import json
    import tempfile
    import httpx

    ctx = context or {}
    shot_num = ctx.get("shot_number")
    chain_on = bool(ctx.get("chain_to_next"))
    model_name = str(ctx.get("fal_model") or "")
    ctx_line = ""
    if shot_num:
        ctx_line = (
            f"Clip metadata: Shot {shot_num}"
            + (f", model={model_name}" if model_name else "")
            + (
                f", First->Last chain=ON (Start frame is Image {shot_num}; End frame is Image {int(shot_num) + 1})"
                if chain_on
                else f", First->Last chain=OFF (Start frame is Image {shot_num})"
            )
            + ". "
        )

    try:
        try:
            pr = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(clip_path)],
                check=True, capture_output=True, text=True, timeout=15,
            )
            dur = max(1.5, float((pr.stdout or "5.0").strip()))
        except Exception:
            dur = 5.0
        sample_times = [round(min(0.6, dur * 0.15), 2), round(dur * 0.50, 2), round(max(dur - 0.5, dur * 0.85), 2)]
        with tempfile.TemporaryDirectory(prefix="mqa-") as td:
            img_contents: list[dict] = []
            for idx_t, ts in enumerate(sample_times):
                fp = Path(td) / f"f{idx_t}.jpg"
                subprocess.run(
                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", str(ts), "-i", str(clip_path), "-vframes", "1", "-q:v", "2", str(fp)],
                    check=True, capture_output=True, timeout=20,
                )
                if fp.exists() and fp.stat().st_size >= 1024:
                    b64 = base64.b64encode(fp.read_bytes()).decode()
                    img_contents.append({"type": "image_url", "image_url": {"url": f"data:image/jpeg;base64,{b64}", "detail": "high"}})
            if not img_contents:
                return {"pass": True, "severity": "ok", "issues": [], "note": "frames unavailable", "likely_cause": "", "how_to_fix": "", "retake_prompt_tweak": ""}
            resp = httpx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {openai_key}"},
                json={
                    "model": "gpt-4o-mini",
                    "max_tokens": 300,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {
                            "role": "user",
                            "content": [
                                {
                                    "type": "text",
                                    "text": (
                                        "You are a pragmatic Hollywood VFX & Continuity QA Supervisor inspecting 3 high-detail sequential frames "
                                        "(Frame 1=Start, Frame 2=Middle, Frame 3=End) of a generated cinema video clip. "
                                        + ctx_line
                                        + "Flag the clip (`pass: false`) ONLY if you see CLEAR, UNMISTAKABLE defects that a human viewer would immediately notice: "
                                        "(1) obvious hallucinated extra people/crowds/objects that don't belong, "
                                        "(2) obvious duplicate or extra limbs, arms, hands, legs, wings, extra heads, OR anatomically impossible 180-degree backwards head turns / twisted necks where a performer's head faces the opposite direction from their torso/shoulders, "
                                        "(3) ONLY in explicitly ancient, historical, or mythological scenes: obvious anachronistic modern items like wristwatches/phones/modern clothes (NEVER flag wristwatches, microphones, phones, speakers, or modern attire in contemporary, modern, or live-concert scenes!), "
                                        "(4) severely melted/grotesque faces or broken morphing/teleporting across frames, or "
                                        "(5) unwanted garbled text, watermarks, or accidental captions burned into the frame. "
                                        "DO NOT flag normal cinematic depth-of-field bokeh, atmospheric mist/god-rays/glow, natural motion blur during fast action, or small distant figures in wide establishing shots — pass (`pass: true`) whenever the clip looks clean and watchable to a human viewer! "
                                        "If flagged, ALSO diagnose `likely_cause` (which frame has the defect — e.g. Start image defect, End image defect from First->Last chain, or mid-clip video motion morphing) "
                                        "and `how_to_fix` (exact studio action: e.g. regenerate the defective source Image in Images tab first, turn off First->Last chain, switch to Veo 3.1, or simplify motion prompt) "
                                        "plus a short `retake_prompt_tweak` (<=20 words) to fix it. "
                                        'Reply ONLY with JSON: {"pass": true/false, "issues": ["short issue 1", ...], "note": "max 14 words summary", "likely_cause": "max 24 words root cause or empty if pass", "how_to_fix": "max 26 words concrete fix or empty if pass", "retake_prompt_tweak": "max 20 words prompt tweak or empty if pass"}'
                                    ),
                                },
                                *img_contents,
                            ],
                        }
                    ],
                },
                timeout=28.0,
            )
            if resp.is_success:
                parsed = json.loads(resp.json()["choices"][0]["message"]["content"])
                passed = bool(parsed.get("pass", True))
                issues = [str(x)[:80] for x in (parsed.get("issues") or []) if str(x).strip()][:4]
                note = str(parsed.get("note") or ("Clean" if passed else "; ".join(issues) or "Hallucination detected"))[:160]
                likely_cause = "" if passed else str(parsed.get("likely_cause") or "")[:220]
                how_to_fix = "" if passed else str(parsed.get("how_to_fix") or "")[:240]
                retake_tweak = "" if passed else str(parsed.get("retake_prompt_tweak") or "")[:180]
                return {
                    "pass": passed,
                    "severity": "ok" if passed else "flagged",
                    "issues": issues,
                    "note": note,
                    "likely_cause": likely_cause,
                    "how_to_fix": how_to_fix,
                    "retake_prompt_tweak": retake_tweak,
                }
    except Exception:
        pass
    return {"pass": True, "severity": "ok", "issues": [], "note": "OK", "likely_cause": "", "how_to_fix": "", "retake_prompt_tweak": ""}


def check_image_qa(image_path: Path, openai_key: str, context: dict | None = None) -> dict:
    """High-detail Vision Image QA gate (~$0.0005/image) checking anatomy, twin-cloning, digital-art slip, anachronisms & artifacts."""
    if not openai_key or not image_path.exists():
        return {"pass": True, "severity": "ok", "issues": [], "note": "skipped", "likely_cause": "", "how_to_fix": "", "retake_prompt_tweak": ""}
    import base64
    import json
    import httpx

    ctx = context or {}
    shot_num = ctx.get("shot_number")
    img_style = str(ctx.get("image_style") or "").strip()
    prompt_hint = str(ctx.get("prompt") or "").strip()[:260]
    ctx_line = (
        f"Image metadata: Image {shot_num}"
        + (f", requested_style={img_style}" if img_style else "")
        + (f", expected_scene={prompt_hint}" if prompt_hint else "")
        + ". "
    ) if shot_num else ""

    try:
        raw = image_path.read_bytes()
        if len(raw) < 1024:
            return {"pass": True, "severity": "ok", "issues": [], "note": "image unavailable", "likely_cause": "", "how_to_fix": "", "retake_prompt_tweak": ""}
        ext = image_path.suffix.lower().lstrip(".")
        mime = "image/jpeg" if ext in {"jpg", "jpeg"} else ("image/webp" if ext == "webp" else "image/png")
        b64 = base64.b64encode(raw).decode()
        resp = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {openai_key}"},
            json={
                "model": "gpt-4o-mini",
                "max_tokens": 280,
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "user",
                        "content": [
                            {
                                "type": "text",
                                "text": (
                                    "You are a pragmatic Hollywood Cinematography & VFX QA Supervisor auditing a generated 16:9 film-still image before video animation. "
                                    + ctx_line
                                    + "Flag the image (`pass: false`) ONLY if you see CLEAR, UNMISTAKABLE defects that a human viewer would immediately notice: "
                                    "(1) obvious duplicate/extra limbs, arms, hands, legs, or extra heads (e.g. multi-headed glitch or accidental twin-cloned hero), "
                                    "(2) severely melted, deformed, or grotesque faces/eyes, "
                                    "(3) accidental painted calendar art, cartoon, or plastic CGI illustration look when live-action 70mm film (`realistic`, `realistic_grandeur`, `mythological_vfx`) was requested, "
                                    "(4) ONLY in explicitly ancient, historical, or mythological scenes: obvious anachronistic modern items like phones/wristwatches/sneakers (NEVER flag wristwatches, microphones, phones, or modern attire in contemporary, modern, or live-concert scenes!), or "
                                    "(5) unwanted garbled text, watermarks, split-screen borders, or burned-in captions. "
                                    "DO NOT flag normal cinematic depth-of-field bokeh, atmospheric mist/god-rays, or small distant figures in wide shots — pass (`pass: true`) whenever the image looks clean and cinema-ready! "
                                    'Reply ONLY with JSON: {"pass": true/false, "issues": ["short issue 1", ...], "note": "max 14 words summary", "likely_cause": "max 22 words root cause or empty if pass", "how_to_fix": "max 24 words concrete fix or empty if pass", "retake_prompt_tweak": "max 22 words prompt tweak or empty if pass"}'
                                ),
                            },
                            {"type": "image_url", "image_url": {"url": f"data:{mime};base64,{b64}", "detail": "high"}},
                        ],
                    }
                ],
            },
            timeout=25.0,
        )
        if resp.is_success:
            parsed = json.loads(resp.json()["choices"][0]["message"]["content"])
            passed = bool(parsed.get("pass", True))
            issues = [str(x)[:80] for x in (parsed.get("issues") or []) if str(x).strip()][:4]
            note = str(parsed.get("note") or ("Clean" if passed else "; ".join(issues) or "Image defect detected"))[:160]
            likely_cause = "" if passed else str(parsed.get("likely_cause") or "")[:220]
            how_to_fix = "" if passed else str(parsed.get("how_to_fix") or "")[:240]
            retake_tweak = "" if passed else str(parsed.get("retake_prompt_tweak") or "")[:180]
            return {
                "pass": passed,
                "severity": "ok" if passed else "flagged",
                "issues": issues,
                "note": note,
                "likely_cause": likely_cause,
                "how_to_fix": how_to_fix,
                "retake_prompt_tweak": retake_tweak,
            }
    except Exception:
        pass
    return {"pass": True, "severity": "ok", "issues": [], "note": "OK", "likely_cause": "", "how_to_fix": "", "retake_prompt_tweak": ""}


def adapt_prompt_for_model(prompt: str, target_model: str, media_kind: str, openai_key: str) -> str:
    """Fast (~0.6s, ~$0.0002) on-demand prompt adapter tailoring a master shot prompt to a specific image/video model."""
    clean_p = (prompt or "").strip()
    tm = (target_model or "").strip().lower()
    if not clean_p or not openai_key or tm in {"", "auto", "local"}:
        return clean_p
    import httpx

    guides = {
        "imagen4": "Google Imagen 4 / Nano Banana Pro (Google Flow cinema look): bold, uncluttered hero-scale iconic framing (hero/deity prominent and crystal clear, never tiny in the distance), luminous golden-hour optical backlighting & subtle divine radiance, authentic Indian/cultural facial realism, crisp sacred ornaments & textures, strictly POSITIVE phrasing with zero negative tokens.",
        "gemini": "Google Nano Banana (Gemini Image): strictly POSITIVE vivid cinematic photography prose; zero negative phrases ('no extra...', 'without...'); crisp natural anatomy with one head & two arms/wings per character, rich lighting and depth.",
        "nano": "Google Nano Banana (Gemini Image): strictly POSITIVE vivid cinematic photography prose; zero negative phrases ('no extra...', 'without...'); crisp natural anatomy with one head & two arms/wings per character, rich lighting and depth.",
        "flux": "Black Forest Labs Flux 2 / Flux Pro Ultra: rich photographic lens, lighting, skin/fabric/environment micro-textures, clear spatial separation between subjects, strictly POSITIVE phrasing with zero negative tokens.",
        "z_image": "Z-Image Turbo: concise, concrete, razor-sharp photographic composition and lighting cues (<= 140 words); do not include negative constraints because negative_prompt is sent separately.",
        "local_vastai": "Self-hosted LTX-2.5 (1080p native video + audio, 1-12s): self-contained single-take cinema prompt with screen-position anchoring ('On the left... On the right...'), face-visible framing (front/3/4 view, smooth camera arcs <= 45 degrees, never 360 back-turning spins), one continuous pose/action, locked skin tone/markings/props, body language & facial expressions strictly matching context (intense/serene for mythology/epic, never unmotivated smiling), and explicit audio/speech cues (regional dialogue in clear Romanized phonetics). Strictly POSITIVE phrasing (<= 140 words).",
        "ltx25": "Self-hosted LTX-2.5 (1080p native video + audio, 1-12s): self-contained single-take cinema prompt with screen-position anchoring ('On the left... On the right...'), face-visible framing (front/3/4 view, smooth camera arcs <= 45 degrees, never 360 back-turning spins), one continuous pose/action, locked skin tone/markings/props, body language & facial expressions strictly matching context (intense/serene for mythology/epic, never unmotivated smiling), and explicit audio/speech cues (regional dialogue in clear Romanized phonetics). Strictly POSITIVE phrasing (<= 140 words).",
        "omni12": "Google Gemini Omni 1.2 Flash (Google Flow video): vivid, natural, continuous 16:9 live-action cinematography with subtle breathing/cloth/cloud/light physics, expressive serene facial motion, strictly POSITIVE phrasing (<= 130 words).",
        "veo31": "Google Veo 3.1 Fast video: concise physical camera movement, believable aerodynamic/cloth/water physics, continuous single-take motion, natural lighting shifts, strictly POSITIVE phrasing (<= 130 words).",
        "kling25": "Kling 2.5 Turbo Pro video: clear kinetic subject motion, smooth camera trajectory, stable consistent faces and wardrobe, crisp action beats (<= 140 words); negative constraints are sent separately.",
    }
    guide = guides.get(tm)
    if not guide:
        return clean_p
    try:
        resp = httpx.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {openai_key}"},
            json={
                "model": "gpt-4o-mini",
                "temperature": 0.25,
                "max_tokens": 320,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            f"You are an expert AI cinematography prompt adapter. Rewrite the given {media_kind} prompt "
                            f"to maximize quality on {guide} Preserve 100% of the exact story beat, characters, outfits, "
                            f"setting, and any user director override. Return ONLY the adapted prompt text with no quotes or preamble."
                        ),
                    },
                    {"role": "user", "content": clean_p[:1800]},
                ],
            },
            timeout=12.0,
        )
        if resp.is_success:
            out = (resp.json()["choices"][0]["message"]["content"] or "").strip().strip('"')
            if len(out) >= 24:
                return out[:1850]
    except Exception:
        pass
    return clean_p


def sample_clip_color_stats(clip_path: Path) -> dict | None:
    """Fast (<0.15s) mid-frame luminance & RGB mean sampler for shot-to-shot color/exposure matching."""
    if not clip_path.exists():
        return None
    import tempfile
    try:
        with tempfile.TemporaryDirectory(prefix="cm-") as td:
            fp = Path(td) / "f.jpg"
            subprocess.run(
                ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y", "-ss", "1.0", "-i", str(clip_path), "-vframes", "1", "-vf", "scale=160:90", str(fp)],
                check=True, capture_output=True, timeout=15,
            )
            if not fp.exists():
                return None
            arr = np.asarray(Image.open(fp).convert("RGB"), dtype=np.float32) / 255.0
            r_m, g_m, b_m = float(arr[:, :, 0].mean()), float(arr[:, :, 1].mean()), float(arr[:, :, 2].mean())
            lum = 0.2126 * r_m + 0.7152 * g_m + 0.0722 * b_m
            return {"r": r_m, "g": g_m, "b": b_m, "lum": lum}
    except Exception:
        return None


def build_color_match_vf(clip_stats: dict | None, anchor_stats: dict | None) -> str:
    """Return a gentle, artifact-free FFmpeg eq+colorbalance filter aligning a clip toward the scene anchor."""
    if not clip_stats or not anchor_stats:
        return ""
    # Blend 55% toward anchor, clamped tightly so lighting mood is preserved while exposure jumps disappear
    d_lum = max(-0.07, min(0.07, (anchor_stats["lum"] - clip_stats["lum"]) * 0.55))
    d_r = max(-0.06, min(0.06, (anchor_stats["r"] - clip_stats["r"]) * 0.45))
    d_g = max(-0.05, min(0.05, (anchor_stats["g"] - clip_stats["g"]) * 0.45))
    d_b = max(-0.06, min(0.06, (anchor_stats["b"] - clip_stats["b"]) * 0.45))
    if abs(d_lum) < 0.012 and max(abs(d_r), abs(d_g), abs(d_b)) < 0.012:
        return ""
    return f"eq=brightness={d_lum:.3f},colorbalance=rm={d_r:.3f}:gm={d_g:.3f}:bm={d_b:.3f}"


def synthesize_subbass_booms_wav(
    hit_timestamps: list[float],
    total_duration: float,
    out_wav: Path,
    sr: int = 48000,
) -> Path | None:
    """Synthesize deep 52Hz->28Hz theatrical subwoofer impact booms aligned to climax collision timestamps."""
    valid_hits = [float(t) for t in hit_timestamps if 0.1 <= float(t) < total_duration - 0.2]
    if not valid_hits or total_duration <= 1.0:
        return None
    import wave
    try:
        n_total = int(round(total_duration * sr))
        buf = np.zeros(n_total, dtype=np.float32)
        boom_dur = 0.85
        n_b = int(round(boom_dur * sr))
        t_b = np.linspace(0.0, boom_dur, n_b, endpoint=False, dtype=np.float32)
        # Pitch sweep 54Hz -> 28Hz with punchy 8ms attack and smooth exponential decay
        freq = 28.0 + 26.0 * np.exp(-t_b * 5.5)
        phase = 2.0 * np.pi * np.cumsum(freq) / float(sr)
        env = np.minimum(1.0, t_b / 0.008) * np.exp(-t_b * 4.2)
        # Add subtle low-mid transient thump (110Hz) for speakers without a dedicated subwoofer
        thump = 0.35 * np.sin(2.0 * np.pi * 110.0 * t_b) * np.exp(-t_b * 28.0)
        boom = (0.85 * np.sin(phase) * env + thump).astype(np.float32)

        for hit_t in valid_hits:
            s0 = int(round(hit_t * sr))
            s1 = min(n_total, s0 + n_b)
            if s1 > s0:
                buf[s0:s1] += boom[: s1 - s0]

        peak = float(np.max(np.abs(buf)))
        if peak > 0.92:
            buf = buf * (0.92 / peak)
        pcm = np.clip(buf * 32767.0, -32767, 32767).astype(np.int16)
        stereo = np.column_stack((pcm, pcm)).ravel()
        out_wav.parent.mkdir(parents=True, exist_ok=True)
        with wave.open(str(out_wav), "wb") as wf:
            wf.setnchannels(2)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(stereo.tobytes())
        return out_wav if out_wav.exists() and out_wav.stat().st_size > 1024 else None
    except Exception:
        return None


def _fmt_srt_time(sec: float) -> str:
    ms = max(0, int(round(sec * 1000.0)))
    hh = ms // 3_600_000
    ms %= 3_600_000
    mm = ms // 60_000
    ms %= 60_000
    ss = ms // 1000
    rem = ms % 1000
    return f"{hh:02d}:{mm:02d}:{ss:02d},{rem:03d}"


def build_cinema_subtitles_srt(
    cue_rows: list[tuple[float, float, str]],
    out_srt: Path,
) -> Path | None:
    """Write a clean, YouTube-ready & FFmpeg-burnable UTF-8 SRT subtitle file."""
    valid = [(st, en, txt.strip()) for (st, en, txt) in cue_rows if txt and txt.strip() and en > st + 0.2]
    if not valid:
        return None
    lines: list[str] = []
    for idx, (st, en, txt) in enumerate(valid, start=1):
        lines.append(f"{idx}\n{_fmt_srt_time(st)} --> {_fmt_srt_time(en)}\n{txt}\n")
    out_srt.parent.mkdir(parents=True, exist_ok=True)
    out_srt.write_text("\n".join(lines), encoding="utf-8")
    return out_srt


def _translate_lines_to_english(lines: list[str], source_language: str) -> list[str]:
    """Translate non-English narration/dialogue/lyric lines into crisp, natural English subtitles via OpenAI."""
    lang = (source_language or "en").split("-")[0].strip().lower()
    has_non_ascii = any(any(ord(ch) > 127 for ch in (ln or "")) for ln in (lines or []))
    if not lines or (lang == "en" and not has_non_ascii):
        return lines
    try:
        from musicstudio.providers import provider_config

        cfg = provider_config()
        plat = cfg.platforms.get("openai")
        api_key = plat.api_key.get_secret_value() if (plat and plat.api_key) else ""
        if not api_key:
            return lines
        model_name = "gpt-4o-mini"
        import json as _json_sub
        import httpx as _hx

        out: list[str] = []
        batch_size = 24
        for start in range(0, len(lines), batch_size):
            chunk = lines[start : start + batch_size]
            resp = _hx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": model_name,
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "You are a prestige Netflix/National Geographic subtitle translator. "
                                "Translate each item in `lines` into clear, natural, idiomatic English subtitles "
                                "(concise, faithful to meaning, zero brackets or translator notes; keep any 'Speaker:' prefix intact). "
                                "Return ONLY JSON: {\"lines\": [\"...\", ...]} with the EXACT same array length."
                            ),
                        },
                        {
                            "role": "user",
                            "content": _json_sub.dumps({"source_language": lang, "lines": chunk}, ensure_ascii=False),
                        },
                    ],
                    "temperature": 0.2,
                },
                timeout=45,
            )
            resp.raise_for_status()
            parsed = _json_sub.loads(resp.json()["choices"][0]["message"]["content"])
            tr = parsed.get("lines") if isinstance(parsed, dict) else None
            if isinstance(tr, list) and len(tr) == len(chunk):
                out.extend(str(x or "").strip() or orig for x, orig in zip(tr, chunk))
            else:
                out.extend(chunk)
        return out
    except Exception:
        return lines


def _pick_script_font(language: str, size: int, bold: bool = True) -> ImageFont.FreeTypeFont | ImageFont.ImageFont:
    """Pick a HarfBuzz/raqm-compatible Noto font matching the production's native script."""
    code = (language or "en").split("-")[0].strip().lower()
    script_map = {
        "te": "Telugu",
        "hi": "Devanagari",
        "mr": "Devanagari",
        "sa": "Devanagari",
        "ta": "Tamil",
        "kn": "Kannada",
        "ml": "Malayalam",
        "bn": "Bengali",
        "gu": "Gujarati",
        "pa": "Gurmukhi",
        "ur": "Arabic",
        "ar": "Arabic",
        "ja": "CJK",
        "ko": "CJK",
    }
    script = script_map.get(code, "")
    weight = "Bold" if bold else "Regular"
    candidates: list[str] = []
    if script:
        candidates += [
            f"/usr/share/fonts/truetype/noto/NotoSans{script}-{weight}.ttf",
            f"/usr/share/fonts/truetype/noto/NotoSerif{script}-{weight}.ttf",
            f"/usr/share/fonts/truetype/noto/NotoSans{script}-Regular.ttf",
        ]
    candidates += [
        f"/usr/share/fonts/truetype/noto/NotoSans-{weight}.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for p in candidates:
        if Path(p).exists():
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                pass
    return _pick_font(size, bold=bold)


def _translate_title_to_native(title: str, language: str) -> str:
    """Translate an English movie/short-film title into a poetic, natural native-script title."""
    code = (language or "en").split("-")[0].strip().lower()
    if not title or code == "en":
        return ""
    if any(ord(ch) > 127 for ch in title):
        return title
    lang_names = {
        "te": "Telugu (proper Telugu script)",
        "hi": "Hindi (Devanagari script)",
        "ta": "Tamil (Tamil script)",
        "kn": "Kannada (Kannada script)",
        "ml": "Malayalam (Malayalam script)",
        "mr": "Marathi (Devanagari script)",
        "bn": "Bengali (Bengali script)",
        "gu": "Gujarati (Gujarati script)",
        "es": "Spanish",
        "fr": "French",
        "ja": "Japanese",
        "ko": "Korean",
        "ar": "Arabic",
    }
    target_lang = lang_names.get(code, code)
    try:
        from musicstudio.providers import provider_config
        import httpx as _hx_t
        import json as _json_t

        plat = provider_config().platforms.get("openai")
        api_key = plat.api_key.get_secret_value() if (plat and plat.api_key) else ""
        if not api_key:
            return ""
        resp = _hx_t.post(
            "https://api.openai.com/v1/chat/completions",
            headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
            json={
                "model": "gpt-4o-mini",
                "response_format": {"type": "json_object"},
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            f"You are an acclaimed film title writer in {target_lang}. "
                            f"Translate/adapt the given movie title into a concise, poetic, grammatically flawless native cinema title in {target_lang} "
                            "(no English words, no transliteration, no quotes). Return ONLY JSON: {\"native_title\": \"...\"}."
                        ),
                    },
                    {"role": "user", "content": title},
                ],
                "temperature": 0.2,
            },
            timeout=25,
        )
        resp.raise_for_status()
        parsed = _json_t.loads(resp.json()["choices"][0]["message"]["content"])
        return str(parsed.get("native_title") or "").strip()[:120]
    except Exception:
        return ""


def render_standalone_title_frame_mp4(
    title: str,
    width: int,
    height: int,
    out_mp4: Path,
    subtitle: str = "",
    duration_s: float = 3.5,
    language: str = "en",
) -> Path | None:
    """Render a clean standalone theatrical cinema Title Frame MP4 (Native Language Title ABOVE + English Title BELOW)."""
    clean_en = str(title or "").strip().upper()
    if not clean_en:
        return None
    if out_mp4.exists() and out_mp4.stat().st_size > 20000:
        return out_mp4
    out_mp4.parent.mkdir(parents=True, exist_ok=True)
    scale = width / 1920.0
    asset_bg = Path(__file__).resolve().parent / "assets" / "wgm_studio_bg.jpg"
    if asset_bg.exists():
        img = Image.open(asset_bg).convert("RGB").resize((width, height), Image.Resampling.LANCZOS)
    else:
        img = Image.new("RGB", (width, height), (246, 248, 252))
    draw = ImageDraw.Draw(img)
    ink_primary = (20, 38, 62)     # Deep modern midnight-ink
    ink_secondary = (48, 72, 102)  # Clean modern slate
    accent_teal = (26, 152, 146)   # Fresh contemporary teal-mint

    native_title = _translate_title_to_native(str(title or "").strip(), language)
    if native_title and native_title.upper() != clean_en:
        # Bilingual Modern Cinema Title Layout: Native Language Title ABOVE (proper Noto script + raqm) + English Title BELOW!
        nat_size = max(46, int(104 * scale))
        font_nat = _pick_script_font(language, nat_size, bold=True)
        while nat_size > max(30, int(48 * scale)):
            nbb = draw.textbbox((0, 0), native_title, font=font_nat)
            if (nbb[2] - nbb[0]) <= int(width * 0.78):
                break
            nat_size -= max(2, int(4 * scale))
            font_nat = _pick_script_font(language, nat_size, bold=True)
        nbb = draw.textbbox((0, 0), native_title, font=font_nat)
        ntw, nth = nbb[2] - nbb[0], nbb[3] - nbb[1]

        en_size = max(28, int(50 * scale))
        font_en = _pick_font(en_size, bold=True)
        while en_size > max(20, int(30 * scale)):
            ebb = draw.textbbox((0, 0), clean_en, font=font_en)
            if (ebb[2] - ebb[0]) <= int(width * 0.76):
                break
            en_size -= max(2, int(3 * scale))
            font_en = _pick_font(en_size, bold=True)
        ebb = draw.textbbox((0, 0), clean_en, font=font_en)
        etw, eth = ebb[2] - ebb[0], ebb[3] - ebb[1]

        gap_mid = int(46 * scale)
        total_h = nth + gap_mid + eth
        top_y = (height - total_h) // 2 - int(8 * scale)
        nx = (width - ntw) // 2 - nbb[0]
        ny = top_y - nbb[1]
        ex = (width - etw) // 2 - ebb[0]
        ey = top_y + nth + gap_mid - ebb[1]

        rule_w = min(int(width * 0.36), max(int(220 * scale), int(max(ntw, etw) * 0.50)))
        rx0 = (width - rule_w) // 2
        rh = max(2, int(3 * scale))
        # Crisp modern teal divider rules + dark-ink native script ABOVE & slate English title BELOW
        draw.rectangle([rx0, top_y - int(30 * scale), rx0 + rule_w, top_y - int(30 * scale) + rh], fill=accent_teal)
        draw.text((nx, ny), native_title, font=font_nat, fill=ink_primary)
        mid_ry = top_y + nth + gap_mid // 2
        draw.rectangle([rx0 + int(rule_w * 0.22), mid_ry, rx0 + int(rule_w * 0.78), mid_ry + max(2, int(2 * scale))], fill=accent_teal)
        draw.text((ex, ey), clean_en, font=font_en, fill=ink_secondary)
        draw.rectangle([rx0, top_y + total_h + int(30 * scale), rx0 + rule_w, top_y + total_h + int(30 * scale) + rh], fill=accent_teal)
    else:
        font_size = max(40, int(90 * scale))
        font_title = _pick_font(font_size, bold=True)
        while font_size > max(26, int(44 * scale)):
            bb = draw.textbbox((0, 0), clean_en, font=font_title)
            if (bb[2] - bb[0]) <= int(width * 0.78):
                break
            font_size -= max(2, int(4 * scale))
            font_title = _pick_font(font_size, bold=True)

        bb = draw.textbbox((0, 0), clean_en, font=font_title)
        tw, th = bb[2] - bb[0], bb[3] - bb[1]
        tx = (width - tw) // 2
        ty = (height - th) // 2 - int(12 * scale)

        rule_w = min(int(width * 0.36), max(int(200 * scale), int(tw * 0.45)))
        rx0 = (width - rule_w) // 2
        draw.rectangle([rx0, ty - int(32 * scale), rx0 + rule_w, ty - int(32 * scale) + max(2, int(3 * scale))], fill=accent_teal)
        draw.text((tx, ty), clean_en, font=font_title, fill=ink_primary)
        draw.rectangle([rx0, ty + th + int(32 * scale), rx0 + rule_w, ty + th + int(32 * scale) + max(2, int(3 * scale))], fill=accent_teal)

        clean_sub = str(subtitle or "").strip()
        if clean_sub:
            font_sub = _pick_font(max(18, int(30 * scale)), bold=False)
            sbb = draw.textbbox((0, 0), clean_sub, font=font_sub)
            stw = sbb[2] - sbb[0]
            draw.text(((width - stw) // 2, ty + th + int(56 * scale)), clean_sub, font=font_sub, fill=ink_secondary)

    png_path = out_mp4.with_suffix(".png")
    img.save(png_path, "PNG")
    fade_out_st = round(max(0.5, duration_s - 0.65), 2)
    tmp_mp4 = out_mp4.with_suffix(".tmp.mp4")
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-loop", "1", "-framerate", "24", "-t", f"{duration_s:.2f}", "-i", str(png_path),
        "-f", "lavfi", "-t", f"{duration_s:.2f}", "-i", "anullsrc=r=48000:cl=stereo",
        "-vf", f"fade=t=in:st=0:d=0.65,fade=t=out:st={fade_out_st:.2f}:d=0.65,format=yuv420p",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
        "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
        "-g", "24", "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2",
        "-shortest", "-movflags", "+faststart", str(tmp_mp4),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=180)
    tmp_mp4.replace(out_mp4)
    return out_mp4


def _wrap_subtitle_chunks(text: str, max_chars: int = 76) -> list[str]:
    """Split a paragraph into clean 1-2 line cinema subtitle chunks (<= max_chars each)."""
    import re as _re

    sentences = [s.strip() for s in _re.split(r"(?<=[.!?])\s+", (text or "").strip()) if s.strip()]
    chunks: list[str] = []
    for sent in sentences:
        words = sent.split()
        cur: list[str] = []
        cur_len = 0
        for w in words:
            add = len(w) + (1 if cur else 0)
            if cur and cur_len + add > max_chars:
                chunks.append(" ".join(cur))
                cur = [w]
                cur_len = len(w)
            else:
                cur.append(w)
                cur_len += add
        if cur:
            chunks.append(" ".join(cur))
    return chunks


def build_english_subtitle_cues(
    script_text: str,
    language: str,
    total_duration: float,
    tts_chapter_timings: list[dict] | None = None,
) -> list[tuple[float, float, str]]:
    """Build timed English subtitle cues for both TTS documentaries (exact chapter sync) and songs (translated lyrics)."""
    import re as _re

    raw = (script_text or "").strip()
    if not raw or total_duration <= 2.0:
        return []

    cues: list[tuple[float, float, str]] = []
    if tts_chapter_timings:
        # Mirror story_narration._split_narration_chapters so chapters align 1:1 with tts_chapter_timings
        chapters: list[str] = []
        buf: list[str] = []
        for ln in raw.splitlines():
            s = ln.strip()
            if not s or _re.fullmatch(r"\[[^\]]+\]", s):
                if buf:
                    chapters.append(" ".join(buf).strip())
                    buf = []
                continue
            cleaned = _re.sub(r"\[[^\]]+\]", "", s).strip()
            if cleaned:
                buf.append(cleaned)
        if buf:
            chapters.append(" ".join(buf).strip())
        if not chapters:
            return []
        en_chapters = _translate_lines_to_english(chapters, language)
        for idx, ch_txt in enumerate(en_chapters):
            if idx >= len(tts_chapter_timings):
                break
            tm = tts_chapter_timings[idx] or {}
            st = float(tm.get("start_seconds") or 0.0)
            dur = float(tm.get("duration_seconds") or 0.0)
            if dur <= 0.3:
                continue
            chunks = _wrap_subtitle_chunks(ch_txt, max_chars=78)
            if not chunks:
                continue
            weights = [max(1, len(c.split())) for c in chunks]
            w_sum = sum(weights)
            cur_t = st
            for c_txt, w in zip(chunks, weights):
                seg_d = dur * (w / w_sum)
                end_t = min(total_duration - 0.15, cur_t + max(0.8, seg_d - 0.08))
                if end_t > cur_t + 0.25:
                    cues.append((cur_t, end_t, c_txt))
                cur_t += seg_d
        return cues

    # Songs / non-TTS: extract lyric lines (skip section headers) and distribute across track duration
    lyric_lines: list[str] = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s or _re.fullmatch(r"\[[^\]]+\]", s):
            continue
        cleaned = _re.sub(r"\[[^\]]+\]", "", s).strip()
        if cleaned:
            lyric_lines.append(cleaned)
    if not lyric_lines:
        return []
    en_lines = _translate_lines_to_english(lyric_lines, language)
    pad_in = min(4.0, total_duration * 0.05)
    pad_out = min(4.0, total_duration * 0.05)
    usable = max(4.0, total_duration - pad_in - pad_out)
    weights = [max(2, len(l.split())) for l in en_lines]
    w_sum = sum(weights)
    cur_t = pad_in
    for line_txt, w in zip(en_lines, weights):
        seg_d = usable * (w / w_sum)
        end_t = min(total_duration - 0.2, cur_t + max(1.2, seg_d - 0.12))
        if end_t > cur_t + 0.3:
            cues.append((cur_t, end_t, line_txt[:84]))
        cur_t += seg_d
    return cues


def analyze_concert_instrument_timeline(
    audio_path: Path,
    duration_seconds: float,
    scene_count: int,
    band_members: list[dict],
    gemini_api_key: str,
) -> list[dict]:
    """Listen to the actual generated concert audio with Gemini 2.5 Flash multimodal audio
    and partition [0.0, duration_seconds] into `scene_count` beat-aligned camera-cut windows,
    mapping each window to the exact dominant instrument(s) and matching band member(s) playing
    at that timestamp. Returns an empty list on error so callers can gracefully fall back.
    """
    import base64
    import json
    import tempfile
    import httpx

    dur = max(5.0, float(duration_seconds or 0.0))
    n = max(1, int(scene_count or 1))
    if not gemini_api_key or not audio_path or not Path(audio_path).exists():
        return []

    roster_lines: list[str] = []
    for m in band_members or []:
        if not isinstance(m, dict):
            continue
        nm = str(m.get("name") or "").strip()
        rl = str(m.get("role") or m.get("instrument") or "").strip()
        if nm:
            roster_lines.append(f"- {nm}: {rl or 'Band Member'}")
    roster_text = "\n".join(roster_lines) if roster_lines else "- Full Concert Band (vocals, percussion, melodic instruments)"

    # Downconvert to compact 64kbps mono MP3 (~0.48 MB/min) for fast Gemini inline audio upload
    tmp_mp3_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            tmp_mp3_path = Path(tf.name)
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(audio_path),
                "-t", f"{dur:.2f}",
                "-ac", "1", "-ar", "22050", "-b:a", "64k",
                str(tmp_mp3_path),
            ],
            check=True,
            timeout=60,
        )
        audio_bytes = tmp_mp3_path.read_bytes()
        if not audio_bytes or len(audio_bytes) > 19 * 1024 * 1024:
            return []
        b64_audio = base64.b64encode(audio_bytes).decode("ascii")
    except Exception:
        return []
    finally:
        if tmp_mp3_path and tmp_mp3_path.exists():
            try:
                tmp_mp3_path.unlink()
            except Exception:
                pass

    avg_s = dur / n
    prompt = (
        f"You are an elite live-concert film director and audio engineer. LISTEN carefully to the attached live concert audio track "
        f"(total duration: {dur:.2f} seconds).\n\n"
        f"BAND ROSTER (ONLY use these exact member names and their instruments):\n{roster_text}\n\n"
        f"TASK:\n"
        f"Partition the ENTIRE track from 0.00s to {dur:.2f}s into EXACTLY {n} contiguous, non-overlapping camera-cut windows "
        f"(average ~{avg_s:.1f}s per shot; each cut snapped to a real musical beat, vocal phrase entry, instrument solo, drum fill, or chorus drop; "
        f"vary shot lengths creatively between **3.0s and 12.0s** — crisp 3–4s cuts on rapid beat drops/fills, longer 7–12s holds on soaring vocal phrases & instrument solos!).\n\n"
        f"CRITICAL ONE-INSTRUMENT-PER-MEMBER SYNC RULE:\n"
        f"- Each band member plays ONLY their ONE single signature instrument listed in BAND ROSTER above — NEVER invent, mention, or assign ANY other instrument (no trumpets, accordions, violins, saxophones, etc. unless explicitly in BAND ROSTER!).\n"
        f"- Ignore extra backing/orchestral instruments in the audio that no band member owns. ONLY cut to an individual band member when THEIR specific instrument (or lead vocals) is clearly audible in that window!\n"
        f"- When a window features backing instruments not owned by any band member, or when the full band hits a big chorus/drop/finale, set dominant_instrument='full band & crowd' and featured_members=['Full Band'] (showing the band rocking on stage with their exact locked instruments + roaring crowd).\n"
        f"- Keep visual variety across consecutive cuts (alternate tight solo close-ups when that member's instrument leads, 2-shots, and wide stage/crowd energy).\n\n"
        f"Return STRICT JSON ONLY with this exact schema:\n"
        f'{{"windows": ['
        f'{{"index": 0, "start_sec": 0.0, "end_sec": 4.2, "dominant_instrument": "lead vocals", '
        f'"featured_members": ["MemberName"], "musical_moment": "energetic lead vocal hook over driving beat", '
        f'"sung_lyrics": "exact phrase or lyric line heard sung during this window (or empty string if purely instrumental)", '
        f'"camera_action_cue": "On-stage medium close-up of MemberName singing passionately into handheld mic under concert spotlights"}}'
        f"]}}"
    )

    body = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "audio/mpeg", "data": b64_audio}},
                ]
            }
        ],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.15},
    }
    parsed = None
    for _model_id in ("gemini-3.5-flash-lite", "gemini-2.5-flash"):
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{_model_id}:generateContent"
            with httpx.Client(timeout=90) as client:
                r = client.post(url, params={"key": gemini_api_key}, json=body)
                if not r.is_success:
                    continue
                data = r.json()
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = ""
                for pt in parts:
                    if isinstance(pt, dict) and pt.get("text"):
                        text = str(pt["text"])
                        break
                if text:
                    parsed = json.loads(text)
                    break
        except Exception:
            continue
    if parsed is None:
        return []

    raw_windows = parsed.get("windows") if isinstance(parsed, dict) else (parsed if isinstance(parsed, list) else None)
    if not isinstance(raw_windows, list) or not raw_windows:
        return []

    # Normalize to EXACTLY n contiguous windows covering [0.0, dur] cleanly
    cleaned: list[dict] = []
    for item in raw_windows[:n]:
        if not isinstance(item, dict):
            continue
        st = max(0.0, float(item.get("start_sec") or 0.0))
        en = max(st + 1.5, float(item.get("end_sec") or (st + avg_s)))
        fm = item.get("featured_members")
        if isinstance(fm, str):
            fm = [fm]
        elif not isinstance(fm, list):
            fm = []
        cleaned.append(
            {
                "start_sec": st,
                "end_sec": en,
                "dominant_instrument": str(item.get("dominant_instrument") or "full band").strip(),
                "featured_members": [str(x).strip() for x in fm if str(x).strip()],
                "musical_moment": str(item.get("musical_moment") or "").strip(),
                "sung_lyrics": str(item.get("sung_lyrics") or "").strip(),
                "camera_action_cue": str(item.get("camera_action_cue") or "").strip(),
            }
        )
    if not cleaned:
        return []

    # Pad if Gemini returned slightly fewer than n windows by splitting the longest window
    while len(cleaned) < n:
        longest_idx = max(range(len(cleaned)), key=lambda i: cleaned[i]["end_sec"] - cleaned[i]["start_sec"])
        w = cleaned[longest_idx]
        mid = (w["start_sec"] + w["end_sec"]) / 2.0
        w2 = dict(w)
        w["end_sec"] = mid
        w2["start_sec"] = mid
        cleaned.insert(longest_idx + 1, w2)

    # Rescale durations proportionally so they sum to EXACTLY `dur` with every window >= 1.8s
    raw_durs = [max(1.8, w["end_sec"] - w["start_sec"]) for w in cleaned[:n]]
    total_raw = sum(raw_durs) or dur
    scale = dur / total_raw
    norm_durs = [max(1.5, d * scale) for d in raw_durs]
    # Absorb tiny rounding remainder into the last window so end_sec == dur exactly
    rem = dur - sum(norm_durs)
    norm_durs[-1] = max(1.5, norm_durs[-1] + rem)

    cur = 0.0
    result: list[dict] = []
    for idx, (w, d) in enumerate(zip(cleaned[:n], norm_durs)):
        st = round(cur, 3)
        en = round(dur if idx == n - 1 else (cur + d), 3)
        result.append(
            {
                "index": idx,
                "start_sec": st,
                "end_sec": en,
                "duration_sec": round(max(1.5, en - st), 3),
                "dominant_instrument": w["dominant_instrument"],
                "featured_members": w["featured_members"],
                "musical_moment": w["musical_moment"],
                "sung_lyrics": w.get("sung_lyrics", ""),
                "camera_action_cue": w["camera_action_cue"],
            }
        )
        cur = en
    return result


def direct_music_video_from_audio(
    audio_path: Path,
    production_format: str,
    song_title: str,
    cast_roster: list[dict],
    gemini_api_key: str,
    lyrics_text: str = "",
    narrative_structure: str = "",
    visual_bible: str = "",
) -> dict:
    """Audio-First Layer 3 Cinematographer for Music Videos & Concerts ONLY.

    Measures the EXACT Suno audio duration via ffprobe, listens to the real audio with
    Gemini 3.5 Flash Lite Audio, and autonomously decides the exact shot count + creative
    3s-12s 1x real-time motion durations + beat-synced image/motion prompts + sung lyrics
    so the assembled 4K video matches 100% of the Suno track with ZERO slow-motion!
    """
    import base64
    import json
    import math
    import tempfile
    import httpx

    if not gemini_api_key or not audio_path or not Path(audio_path).exists():
        return {}

    # 1. Measure exact real Suno audio duration via ffprobe
    actual_dur = 0.0
    try:
        pr = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        actual_dur = float(pr.stdout.strip() or 0.0)
    except Exception:
        actual_dur = 0.0
    if actual_dur < 8.0:
        return {}

    is_concert = str(production_format or "").strip().lower() == "concert"
    # Sensible creative bounds for 3s-12s shots (approx 5 to 16 shots/min, capped at 75)
    min_shots = max(5, min(60, int(math.ceil(actual_dur / 11.0))))
    max_shots = max(min_shots + 2, min(75, int(math.floor(actual_dur / 3.8))))

    roster_lines: list[str] = []
    for m in cast_roster or []:
        if not isinstance(m, dict):
            continue
        nm = str(m.get("name") or "").strip()
        rl = str(m.get("role") or m.get("instrument") or "").strip()
        if nm:
            roster_lines.append(f"- {nm}: {rl or 'Performer'}")
    roster_text = "\n".join(roster_lines) if roster_lines else "- Lead Vocalist (handheld mic) + Live Band"

    tmp_mp3_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            tmp_mp3_path = Path(tf.name)
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(audio_path),
                "-ac", "1", "-ar", "22050", "-b:a", "48k",
                str(tmp_mp3_path),
            ],
            check=True,
            timeout=60,
        )
        audio_bytes = tmp_mp3_path.read_bytes()
        if not audio_bytes or len(audio_bytes) > 19 * 1024 * 1024:
            return {}
        b64_audio = base64.b64encode(audio_bytes).decode("ascii")
    except Exception:
        return {}
    finally:
        if tmp_mp3_path and tmp_mp3_path.exists():
            try:
                tmp_mp3_path.unlink()
            except Exception:
                pass

    concert_rules = (
        "CONCERT-SPECIFIC RULES:\n"
        "- STRICT ONE-INSTRUMENT-PER-MEMBER: Each band member plays ONLY their ONE single instrument/microphone listed in CAST ROSTER. NEVER invent uncast instruments (no saxophones, trumpets, accordions, violins unless in CAST ROSTER!).\n"
        "- ONLY cut to an individual musician when THEIR instrument or vocals are clearly audible; otherwise cut to 'Full Band' on stage + crowd.\n"
        "- ON-STAGE CAMERA & GROUNDED PERFORMANCE: All band members stay together ON the elevated stage floor (NEVER in the crowd), feet planted naturally (NO mid-air jumping!), pure abstract LED/stage backdrop with ZERO text/letters/brand logos!\n"
        "- LIVE MULTI-CAM STAGE POSITION CONTINUITY: Keep every musician and instrument anchored at their SAME stage spot throughout the show (only small natural performance steps). When spotlighting one musician or vocalist, move ONLY the camera to frame a tight 85mm close-up or medium close-up right at their stage spot with the other band members naturally visible softly out-of-focus in shallow bokeh behind/beside them — NEVER write them alone on an empty center stage!\n"
    ) if is_concert else (
        "MUSIC VIDEO RULES:\n"
        "- Couple every shot tightly to the song's real emotional arc, lyrics, rhythm, and musical climaxes.\n"
        "- Keep all characters' outfits, faces, and locations consistent with the visual bible.\n"
    )

    prompt = (
        f"You are an elite music video director & cinematographer. LISTEN carefully to the COMPLETE finished song audio attached "
        f"(EXACT duration: {actual_dur:.2f} seconds; Title: '{song_title}').\n\n"
        f"CAST / BAND ROSTER:\n{roster_text}\n\n"
        f"{'EPISODE STRUCTURE: ' + narrative_structure + chr(10) if narrative_structure else ''}"
        f"{'VISUAL BIBLE: ' + visual_bible[:900] + chr(10) if visual_bible else ''}"
        f"{'LYRICS REFERENCE: ' + lyrics_text[:1200] + chr(10) if lyrics_text else ''}\n"
        f"TASK:\n"
        f"Autonomously decide the ideal total number of shots (between {min_shots} and {max_shots} shots) to cover the ENTIRE song from 0.00s to {actual_dur:.2f}s "
        f"with contiguous, non-overlapping camera-cut windows.\n"
        f"- Vary shot durations creatively between **3.0s and 12.0s** at natural 1x real-time speed (NEVER slow-motion!): "
        f"use crisp 3.0s–4.5s rapid cuts on drum fills, beat drops, and climaxes; use breathing 6.5s–12.0s continuous takes on soaring vocal verses, solos, and sweeping camera moves.\n"
        f"{concert_rules}\n"
        f"Return STRICT JSON ONLY:\n"
        f'{{"shots": ['
        f'{{"start_sec": 0.0, "end_sec": 5.5, "dominant_instrument": "lead vocals", "featured_members": ["Name"], '
        f'"musical_moment": "opening vocal hook", "sung_lyrics": "exact phrase heard sung in this window strictly in the song\'s NATIVE SCRIPT matching LYRICS (e.g. Telugu script for Telugu, Hindi Devanagari for Hindi — NEVER translated or Romanized into English; empty string if instrumental)", '
        f'"image_prompt": "vivid 16:9 ARRI Alexa live-action photograph framing and action for this exact moment", '
        f'"motion_prompt": "natural 1x real-time speed camera move and performer action synced to the beat"}}'
        f"]}}"
    )

    body = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "audio/mpeg", "data": b64_audio}},
                ]
            }
        ],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }

    parsed = None
    for _model_id in ("gemini-3.5-flash-lite", "gemini-2.5-flash"):
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{_model_id}:generateContent"
            with httpx.Client(timeout=110) as client:
                r = client.post(url, params={"key": gemini_api_key}, json=body)
                if not r.is_success:
                    continue
                data = r.json()
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = ""
                for pt in parts:
                    if isinstance(pt, dict) and pt.get("text"):
                        text = str(pt["text"])
                        break
                if text:
                    parsed = json.loads(text)
                    break
        except Exception:
            continue

    raw_shots = parsed.get("shots") if isinstance(parsed, dict) else None
    if not isinstance(raw_shots, list) or len(raw_shots) < 3:
        return {}

    # Clamp to [min_shots..max_shots] and normalize contiguous durations to sum to EXACTLY actual_dur
    raw_shots = [s for s in raw_shots if isinstance(s, dict)][:max_shots]
    raw_durs = [
        max(3.0, min(12.0, float(s.get("end_sec") or 0.0) - float(s.get("start_sec") or 0.0) or 5.0))
        for s in raw_shots
    ]
    tot_raw = sum(raw_durs) or actual_dur
    scale = actual_dur / tot_raw
    norm_durs = [max(2.5, d * scale) for d in raw_durs]
    rem = actual_dur - sum(norm_durs)
    norm_durs[-1] = max(2.5, norm_durs[-1] + rem)

    cur = 0.0
    shots_out: list[dict] = []
    for idx, (s, d) in enumerate(zip(raw_shots, norm_durs)):
        st = round(cur, 3)
        en = round(actual_dur if idx == len(raw_shots) - 1 else (cur + d), 3)
        dur_s = round(max(2.5, en - st), 3)
        # +0.6s xfade overlap headroom so 1x real-time Omni clips cover 100% of the Suno audio with ZERO slow-mo!
        clip_dur = max(3, min(12, int(math.ceil(dur_s + 0.6))))
        fm = s.get("featured_members")
        if isinstance(fm, str):
            fm = [fm]
        elif not isinstance(fm, list):
            fm = []
        img_p = str(s.get("image_prompt") or "").strip()
        mot_p = str(s.get("motion_prompt") or img_p).strip()
        shots_out.append(
            {
                "index": idx,
                "start_sec": st,
                "end_sec": en,
                "duration_sec": dur_s,
                "clip_duration_seconds": clip_dur,
                "dominant_instrument": str(s.get("dominant_instrument") or "full band").strip(),
                "featured_members": [str(x).strip() for x in fm if str(x).strip()],
                "musical_moment": str(s.get("musical_moment") or "").strip(),
                "sung_lyrics": str(s.get("sung_lyrics") or "").strip(),
                "camera_action_cue": mot_p,
                "image_prompt": img_p,
                "motion_prompt": mot_p,
            }
        )
        cur = en

    return {"actual_duration_sec": round(actual_dur, 2), "shots": shots_out}


def direct_multicam_concert_from_audio(
    audio_path: Path,
    song_title: str,
    cast_roster: list[dict],
    gemini_api_key: str,
    lyrics_text: str = "",
    narrative_structure: str = "",
    visual_bible: str = "",
    venue_setting: str = "",
    start_scene: str = "auto",
    climax_scene: str = "auto",
    concert_style: str = "live_band",
) -> dict:
    """Multi-Cam Broadcast Mode for Concerts ONLY (completely separate from Standard mode!).

    Generates a compact Master Camera Pool (unique Lead Vocal close-ups + 2 distinct camera angles
    per instrumentalist + 2 wide-stage/crowd cameras, each 8s-10s long) AND an audio-synced
    2.0s-3.5s Broadcast Edit Decision List (EDL) covering 100% of the real Suno audio at 1.00x
    natural speed (~70% lower clip cost on 3-5 min concerts!).
    """
    import base64
    import json
    import math
    import tempfile
    import httpx

    if not gemini_api_key or not audio_path or not Path(audio_path).exists():
        return {}

    actual_dur = 0.0
    try:
        pr = subprocess.run(
            [
                "ffprobe", "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(audio_path),
            ],
            capture_output=True,
            text=True,
            timeout=15,
            check=True,
        )
        actual_dur = float(pr.stdout.strip() or 0.0)
    except Exception:
        actual_dur = 0.0
    if actual_dur < 8.0:
        return {}

    roster_lines: list[str] = []
    for m in cast_roster or []:
        if not isinstance(m, dict):
            continue
        nm = str(m.get("name") or "").strip()
        rl = str(m.get("role") or m.get("instrument") or "").strip()
        if nm:
            roster_lines.append(f"- {nm}: {rl or 'Band Member'}")
    roster_text = "\n".join(roster_lines) if roster_lines else "- Lead Vocalist (handheld mic) + Live Band"

    tmp_mp3_path: Path | None = None
    try:
        with tempfile.NamedTemporaryFile(suffix=".mp3", delete=False) as tf:
            tmp_mp3_path = Path(tf.name)
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                "-i", str(audio_path),
                "-ac", "1", "-ar", "22050", "-b:a", "48k",
                str(tmp_mp3_path),
            ],
            check=True,
            timeout=60,
        )
        audio_bytes = tmp_mp3_path.read_bytes()
        if not audio_bytes or len(audio_bytes) > 19 * 1024 * 1024:
            return {}
        b64_audio = base64.b64encode(audio_bytes).decode("ascii")
    except Exception:
        return {}
    finally:
        if tmp_mp3_path and tmp_mp3_path.exists():
            try:
                tmp_mp3_path.unlink()
            except Exception:
                pass

    # Randomize stage-chemistry interaction pattern per song so consecutive concerts never repeat the same
    # 2-person template (YPP non-repetitiveness): sometimes a 2-person duo, sometimes a 3-person jam huddle,
    # sometimes an all-band center-stage jam, and sometimes 0 forced chemistry shots (pure solo/instrument/crowd)!
    import hashlib as _hl_chem
    _chem_seed = int(_hl_chem.sha256(f"{song_title}|{actual_dur:.1f}|{len(roster_lines)}".encode("utf-8")).hexdigest()[:8], 16)
    _chem_modes = [
        "duo",       # 2 band members interacting mid-solo
        "trio",      # 3 band members jamming/hyping together
        "all_band",  # all band members converging in a high-energy stage huddle
        "none",      # pure individual/instrument/crowd/wide cuts — no forced interaction shot
    ]
    _chem_mode = _chem_modes[_chem_seed % len(_chem_modes)]
    if _chem_mode == "duo":
        _chem_rule_short = (
            "   - 1 `duo_chemistry` camera (5s): Organic 2-shot stage chemistry — pick ANY 2 band members (vary the pairing naturally, e.g. Vocalist + Guitarist, or Percussionist + Keyboardist) turning toward each other mid-solo with genuine smiles/energy!\n"
        )
        _chem_rule_long = "1 organic 2-shot stage chemistry camera between ANY 2 band members"
    elif _chem_mode == "trio":
        _chem_rule_short = (
            "   - 1 `duo_chemistry` camera (5s): Organic 3-member stage jam huddle — 3 band members leaning in together mid-riff, trading grooves and hyping each other up with authentic live energy!\n"
        )
        _chem_rule_long = "1 organic 3-member stage jam chemistry camera"
    elif _chem_mode == "all_band":
        _chem_rule_short = (
            "   - 1 `duo_chemistry` camera (5s): High-energy ALL-BAND stage huddle/jam — the whole band converging together mid-chorus with huge live smiles, synchronized grooves, and crowd-facing energy!\n"
        )
        _chem_rule_long = "1 high-energy all-band stage huddle/jam camera"
    else:
        _chem_rule_short = (
            "   - 1 extra distinct `instrument` OR `wide_band` camera (5s) (for this concert, skip forced group-huddle chemistry shots and keep every cut focused on pure solo virtuosity, crowd energy, and sweeping wide angles!).\n"
        )
        _chem_rule_long = "pure solo instrument virtuosity (skip forced group-huddle chemistry shots on this concert)"

    # Randomize 2 distinct high-voltage climax camera archetypes per >1-min concert (or honor explicit user dropdown!)
    import random as _rnd_clx
    _clx_rng = _rnd_clx.Random(_chem_seed ^ 0x5A3C9)
    _climax_pool = [
        ("spider_cam_tl", "climax_crane", "Dramatic spider-cam / jib swoop starting high in the back top-left arena rafters gliding diagonally down across the glowing crowd straight toward the center-stage lead singer & full band as strobes and spark fountains erupt!"),
        ("balcony_jib_tr", "climax_crane", "Sweeping stadium jib arc starting from the back top-right balcony gliding diagonally across the arena floor straight into a hero reveal of the full band & blazing stage lights!"),
        ("orbit_180_singer", "climax_orbit", "High-voltage 180° Steadicam orbit circling smoothly around the lead singer & center stage as volumetric laser shafts, rim-lights, and floating confetti sweep dynamically past the lens!"),
        ("pit_dolly_rush", "climax_crane", "High-energy low-angle pit dolly rush gliding rapidly along the front barricade past cheering raised hands straight up toward the lead singer and roaring stage rigs!"),
        ("crane_pull_out", "climax_crane", "Soaring crane pull-out starting tight on the center-stage band and rising dramatically up & back into the rafters to reveal the entire glowing stadium & sea of phone flashlights!"),
        ("rear_stage_rise", "climax_orbit", "Dramatic rear-stage crane rise lifting smoothly from behind the band over the singer's silhouette straight out into the cheering crowd & exploding confetti cannons!"),
        ("orbit_360_stadium", "climax_orbit", "Breathtaking medium-wide 360-degree stadium orbit circling completely around the entire band on center stage — sweeping past every musician, blazing stage rigs, volumetric laser beams, and the 360-degree sea of cheering fans with glowing phone flashlights!"),
        ("aerial_back_to_stage", "climax_crane", "Breathtaking elevated aerial drone glide starting high at the back of the packed arena gliding smoothly forward and slightly sideways high ABOVE thousands of cheering audience hands, glowing phone flashlights, and laser shafts looking toward the distant glowing concert stage (ANTI-DRIFT RULE: stay high and wide over the audience — NEVER fly close enough to the distant stage to invent close-up strangers!)"),
        ("aerial_stage_to_back", "climax_crane", "Epic sweeping aerial drone pull-back rising smoothly backward and upward from high above the cheering front crowd over the roaring sea of audience hands, erupting confetti cannons, and sweeping stadium spotlights toward the back of the arena!"),
    ]
    _clx_req = (climax_scene or "auto").strip().lower()
    _clx_match = [x for x in _climax_pool if x[0] == _clx_req]
    if _clx_match:
        _clx_others = [x for x in _climax_pool if x[0] != _clx_req]
        _picked_clx = [_clx_match[0], _clx_rng.choice(_clx_others)]
    else:
        _picked_clx = _clx_rng.sample(_climax_pool, 2)
    _climax_rules_txt = "".join(f"     * `{ck}`: {cd}\n" for _, ck, cd in _picked_clx)

    # Randomize Cut 1 opening framing per concert when 'auto', or honor the user's explicit Start Scene dropdown!
    _opening_styles = [
        ("lead_closeup", "Open Cut 1 on a tight 85mm front `vocal_closeup` of the Lead Singer singing straight into the lens with creamy stage bokeh!"),
        ("lead_side_closeup", "Open Cut 1 on a dynamic 3/4 side-profile `vocal_closeup` of the Lead Singer bathed in rim-light and concert haze!"),
        ("lead_pull_out", "Open Cut 1 on a tight `vocal_closeup` of the Lead Singer that dollies out (`pull_out`) to reveal the blazing stage!"),
        ("stage_full_band", "Open Cut 1 on a crisp medium-wide `wide_band` shot of the entire band performing together on the lit-up stage!"),
        ("arena_back_long", "Open Cut 1 on a dramatic long shot from the back of the arena (`wide_band` / `climax_crane`) dollying straight in to center stage!"),
        ("aerial_back_to_stage", "Open Cut 1 on a breathtaking sweeping aerial drone fly-in (`climax_crane`) gliding forward from the back of the arena right over thousands of cheering audience hands straight to the front of the blazing stage!"),
        ("reverse_crowd_reveal", "Open Cut 1 on the iconic behind-the-band `interior_stage` laser & glowing-crowd reveal before cutting to the band!"),
        ("crowd_ignition", "Open Cut 1 on lit-up cheering `crowd` fans & rising stage beams as the beat drops straight into the lead singer!"),
    ]
    _st_req = (start_scene or "auto").strip().lower()
    _st_match = [x for x in _opening_styles if x[0] == _st_req]
    _open_key, _open_instruction = _st_match[0] if _st_match else _clx_rng.choice(_opening_styles)

    if actual_dur <= 60.0:
        target_cams = min(8, max(7, len(roster_lines) + 3))
        _cam_dur_master = 5
        _cam_rules = (
            f"   - 2 `vocal_closeup` cameras (5s each, DIFFERENT angles — e.g. tight front 85mm f/1.4 close-up + dynamic 3/4 side profile): Hero Lead Singer close-ups for peak vocal hooks with exact `sung_lyrics` (handheld mic held slightly below chin so lips stay 100% visible, creamy bokeh stage lights behind). DUET ROUTING: if BOTH male and female vocals are heard in the audio and both genders exist in BAND ROSTER, assign 1 `vocal_closeup` to the Male Vocalist and 1 `vocal_closeup` to the Female Vocalist, placing each ONLY when that gender's voice is singing!\n"
            f"   - 1 DISTINCT `instrument` camera (5s each) for EVERY instrumentalist in BAND ROSTER (do NOT skip the keyboardist or any cast member! Tight 45° side-angle hands/instrument close-up with shallow bokeh, matching exact Stage Hero instrument color — NEVER a locked front-on wide shot!).\n"
            f"{_chem_rule_short}"
            f"   - 2 `crowd` / `interior_stage` / `wide_band` cameras (5s each) matching THIS exact venue & time of day: include at least ONE iconic behind-the-band over-the-shoulder reverse angle looking out past the singer's back into the cheering sea of fans & phone flashlights (`interior_stage`) OR pure audience-only lit-up front-row cheering fans (`crowd`, NO band on stage), plus ONE dynamic medium-wide diagonal pit/crane `wide_band` shot (STRICTLY ONLY the cast band members, ZERO extra uncast drummers!).\n"
        )
    else:
        # Cost-smart Multi-Angle Master Camera Pool for >1 min concerts:
        # 1-3 min: 12-14 Master Cams (8s); >3 min: 14-16 Master Cams (8s) — giving EVERY character
        # distinct physical angles (Front 85mm / Left 3/4 Profile / Right 3/4 Profile) so cutting feels
        # like a true multi-cam TV broadcast with minimal digital cropping and zero facial drift!
        if actual_dur <= 185.0:
            target_cams = min(14, max(12, len(roster_lines) * 2 + 5))
            _vocal_cam_cnt = 3
            _inst_cam_txt = "4–5"
            _crowd_wide_txt = "3"
            _macro_rule_txt = ""
        else:
            target_cams = min(16, max(14, len(roster_lines) * 2 + 7))
            _vocal_cam_cnt = 4
            _inst_cam_txt = "5–6"
            _crowd_wide_txt = "3–4"
            _macro_rule_txt = (
                "   - 1 MACRO STAGE-DETAIL CUTAWAY (`instrument`, 8s): Ultra-cinematic shallow-DOF close-up of fingers flying across guitar frets / keyboard keys / percussion drumhead catching stage sparks & rim-light — pure Coldplay / AR Rahman concert-film texture!\n"
            )
        _cam_dur_master = 8
        _cam_rules = (
            f"   - {_vocal_cam_cnt} MULTI-ANGLE `vocal_closeup` cameras (8s each — MANDATORY DISTINCT ANGLES: Camera A = Tight Front 85mm f/1.4 Hero, Camera B = Dynamic Left 3/4 Side Profile Bokeh, Camera C = Dynamic Right 3/4 Side Profile / Low-Angle Hero{' + Camera D = Duet Partner Side Profile' if _vocal_cam_cnt >= 4 else ''}): Hero Lead Singer close-ups with exact `sung_lyrics` (mic slightly below chin, lips unobstructed). NEVER put two vocal close-ups on the exact same front-on angle! DUET ROUTING: if BOTH male and female vocals are heard in the audio and both genders exist in BAND ROSTER, split these multi-angle `vocal_closeup` cameras across BOTH the Male Vocalist (Front + Side) and Female Vocalist (Front + Side) and place each STRICTLY at timestamps where that gender's voice is singing (zero wrong-gender lip-sync)!\n"
            f"   - {_inst_cam_txt} MULTI-ANGLE `instrument` & `duo_chemistry` cameras (8s each): cover EVERY instrumentalist in BAND ROSTER with varied angles (alternate Front-45° Left, Side-45° Right, and Low-Angle Hero so key musicians have 2 distinct camera angles instead of repeating one static shot!) + {_chem_rule_long}.\n"
            f"{_macro_rule_txt}"
            f"   - 2 HIGH-VOLTAGE CLIMAX CAMERAS (8s each) designed specifically for peak chorus drops & beat climaxes:\n"
            f"{_climax_rules_txt}"
            f"   - {_crowd_wide_txt} `crowd` / `interior_stage` / `wide_band` cameras (8s each) matching the exact concert venue & time of day (STRICTLY ONLY the cast band members — ZERO uncast drummers!):\n"
            f"     * `crowd`: camera positioned at the front stage edge LOOKING OUT INTO THE AUDIENCE (strictly NO stage or band behind the fans — behind them are only arena seating tiers & phone flashlights!) showing ecstatic front-row fans facing TOWARD the camera/stage smiling, singing & clapping bathed in colorful stage light!\n"
            f"     * `interior_stage`: iconic behind-the-band over-the-shoulder reverse angle looking past the singer's silhouette straight out into the sea of fans & volumetric laser shafts (mouth not visible!).\n"
            f"     * `wide_band` (MULTI-ANGLE STAGE-WING COVERAGE for >1 min!): NEVER use flat front-facing horizontal lineups! Use **Stage-Left Wing 45° diagonal** (camera on the left side of the stage shooting across the guitarist/keyboardist toward the lead singer with deep foreground-to-background stage depth) AND **Stage-Right Wing 45° diagonal** (camera on the right side of the stage shooting across the percussionist/vocalist toward the blazing arena rigs) — giving true 3D multi-camera on-stage perspective!\n"
            f"   - FULL-CONCERT BOOKENDS: Open Cut 1 with rising stage lights / crowd anticipation as the show ignites, and close the final cut with the peak finale — confetti drifting, band raising arms/instruments or bowing together as the crowd erupts!\n"
        )
    _is_rave_mode = (concert_style or "live_band").strip().lower() in {"psytrance_rave", "dj_festival"}
    _is_devotional_epic = (concert_style or "live_band").strip().lower() == "devotional_epic"
    if _is_devotional_epic:
        target_cams = 8 if actual_dur <= 60.0 else (10 if actual_dur <= 185.0 else 12)
        _cam_dur_master = 5 if actual_dur <= 60.0 else 8
        _cam_rules = (
            f"   - DEVOTIONAL EPIC MODE (T-SERIES / BAAHUBALI HYBRID: 40% Firelit Duet Singers + 60% Colossal Mythic VFX Spectacle!):\n"
            f"   - 2–3 DUET `vocal_closeup` cameras ({_cam_dur_master}s each, STRICT GENDER ROUTING!): Create at least ONE Male Lead Vocalist close-up (`featured_members` = male singer) AND ONE Female Lead Vocalist close-up (`featured_members` = female singer, if a female vocalist is in roster — otherwise a 2nd dramatic firelit vocal angle) in blazing temple/ghat firelight! LISTEN to the MP3 and place the MALE singer camera ONLY at timestamps where a MALE voice sings, and the FEMALE singer camera ONLY where a FEMALE voice sings!\n"
            f"   - 4–5 COLOSSAL `mythic_vfx` cameras ({_cam_dur_master}s each): 200-foot cosmic deity manifesting inside swirling slate-teal storm clouds & lightning, army of torch-bearing devotees in orange dhotis on a sacred river ghat, macro war-drums/damru exploding with fire embers, and crashing sacred river waves — ZERO microphones, pure blockbuster VFX!\n"
            f"   - 2 HIGH-VOLTAGE CLIMAX CAMERAS ({_cam_dur_master}s each) for peak devotional eruptions:\n"
            f"{_climax_rules_txt}"
            f"   - 1–2 `crowd` / `wide_band` sacred torch-bearing devotee spectacle cameras ({_cam_dur_master}s each)!\n"
        )
        target_cuts = max(10, min(120, int(round(actual_dur / 2.5))))
    elif _is_rave_mode:
        target_cams = 8 if actual_dur <= 60.0 else (10 if actual_dur <= 185.0 else 12)
        _cam_dur_master = 5 if actual_dur <= 60.0 else 8
        _cam_rules = (
            f"   - RAVE / FESTIVAL IMPACT MODE (ZERO handheld-mic pop singers! Focus 100% on visceral physical impact, monumental stage sculpture & festival drops!):\n"
            f"   - 3–4 VISCERAL PERCUSSION / DJ / ACTION cameras (`instrument`, {_cam_dur_master}s each): dramatic low-angle 45° close-ups of tribal/dhol/damru drummers slamming massive drums with **DUST, ASH & SPARKS EXPLODING OFF THE DRUMHEAD**, DJ hands on glowing decks, or intense fire/rave dancers in thick rim-lit fog & dark steel-blue/amber contrast!\n"
            f"   - 2 MONUMENTAL STAGE / SILHOUETTE cameras (`wide_band`, {_cam_dur_master}s each): towering backlit stage sculpture / cosmic deity silhouette framed by sweeping volumetric searchlights & swirling ash!\n"
            f"   - 2 HIGH-VOLTAGE CLIMAX CAMERAS ({_cam_dur_master}s each) for peak 145 BPM rave drops:\n"
            f"{_climax_rules_txt}"
            f"   - 2–3 `crowd` / `interior_stage` cameras ({_cam_dur_master}s each): ecstatic silhouetted & stage-lit rave crowd with hands in the air, volumetric laser tunnels, and rear-stage reverse beams!\n"
        )
        target_cuts = max(14, min(180, int(round(actual_dur / 1.85))))
    else:
        target_cuts = max(9, min(110, int(round(actual_dur / 2.7))))

    prompt = (
        f"You are an elite live-concert multi-camera broadcast director (Coldplay / AR Rahman / Coachella live broadcast style). "
        f"LISTEN carefully to the complete finished concert song attached (EXACT duration: {actual_dur:.2f}s; Title: '{song_title}').\n\n"
        f"BAND ROSTER (STRICT ONE-INSTRUMENT-PER-MEMBER — NEVER invent uncast instruments!):\n{roster_text}\n\n"
        f"{'MANDATORY CONCERT VENUE & TIME-OF-DAY (KEEP EVERY CAMERA FAITHFUL TO THIS EXACT ENVIRONMENT & LIGHTING): ' + venue_setting + chr(10) if venue_setting else ''}"
        f"{'CONCERT ARC: ' + narrative_structure + chr(10) if narrative_structure else ''}"
        f"{'VISUAL BIBLE: ' + visual_bible[:800] + chr(10) if visual_bible else ''}"
        f"{'LYRICS: ' + lyrics_text[:1000] + chr(10) if lyrics_text else ''}\n"
        f"TASK (TWO PARTS — 100% REAL LIVE CONCERT BROADCAST):\n"
        f"1. `cameras`: Design EXACTLY {target_cams} Master Stage Cameras (strictly NO MORE than {target_cams} cameras!):\n"
        f"{_cam_rules}"
        f"   - AUTHENTIC LIVE-STAGE HARDWARE & HUMAN REALISM: Include subtle grounded concert details — matte-black floor wedge monitors along stage front, subtle mic/guitar cables, in-ear monitors (IEMs), volumetric stage haze catching hot rim-light, and natural concert skin sheen under spotlights (NEVER sterile/airbrushed AI perfection; strictly NO brand logos or readable text on LED walls!).\n"
        f"   - DYNAMIC VERSE → CHORUS → CLIMAX LIGHT SHOW: Within THIS exact same venue, evolve the stage lighting cues across cameras — moody focused spotlight beams for intimate verse vocal shots, explosive strobe/beam bursts & spark fountains for chorus drops, and warm house-lights + floating confetti for climax/crowd cameras!\n"
        f"   - LIVE BROADCAST CAMERA FEEL: Describe natural handheld shoulder-rig / pit Steadicam / sweeping jib micro-movement & subtle focus breathing in `motion_prompt` (never robotic tripod stillness!).\n"
        f"   - BEAT-SYNCED LIVE CONCERT GROOVE & LIGHT DANCE STEPS: Whenever high-energy beats play (especially on `duo_chemistry`, `wide_band`, and upbeat chorus `vocal_closeup` shots with male/female singers), choreograph lively, grounded, beat-synced concert groove movements in `motion_prompt` — rhythmic shoulder bounces, light side-step sways, synchronized duet stage grooves, and expressive beat-timed hand gestures! Keep feet grounded on stage (no wild jumping/flips) and keep singers' faces clearly angled toward camera on `vocal_closeup` cuts so lip-sync stays razor-sharp.\n"
        f"   - ALL musicians stay ON the concert stage floor (NEVER in the crowd), feet grounded (NO jumping), every keyboard/DJ deck on a solid floor stand and every carried drum/guitar on a visible strap (never floating)!\n"
        f"2. `edl`: Design a rapid live-broadcast Edit Decision List of ~{target_cuts} contiguous 2.0s–3.8s cuts covering 0.00s to {actual_dur:.2f}s:\n"
        f"   - Cut right on every musical beat, drum fill, guitar/keyboard/flute solo, vocal hook, and chorus drop!\n"
        f"   - SOARING HIGH-NOTE CLIMAX RULE: Whenever the singer holds a sustained 8s–15s high note or emotional vocal climax in the audio, stay continuously on the Lead Singer across 2–3 consecutive DIFFERENT `4s` vocal/over-the-shoulder angles (e.g., Tight Front Close-Up -> Sweeping 3/4 Side Profile -> Low-Angle Hero / Over-the-Shoulder Crowd Reveal) so the full high note builds goosebumps with zero face drift!\n"
        f"   - OPENING HOOK (Cut 1): {_open_instruction}\n"
        f"   - STRICT NO-SILENT-SINGER RULE (CRITICAL!): Whenever vocals are being sung in the audio, NEVER show the Lead Singer's face silent/idle! Either cut to `instrument` (musicians/orchestra), `crowd` (audience), or `interior_stage` (behind-the-band silhouette where mouth is hidden), OR if the Lead Singer IS visible in frame (whether solo `vocal_closeup` OR `duo_chemistry` with another musician), the singer MUST be actively singing into their mic and the cut will be lip-synced! Place `duo_chemistry` cuts without singing ONLY during instrumental riffs/breaks.\n"
        f"   - Place each `vocal_closeup` camera ONLY at the exact timestamp where its `sung_lyrics` are actually sung in the audio!\n"
        f"   - UNIFIED 360° ARENA & LIGHTING LOCK: EVERY SINGLE `image_prompt` across all {target_cams} cameras MUST describe the EXACT SAME arena architecture, stage LED backdrop design, and cohesive lighting palette (NEVER switch one camera to a red stage, another to cold steel-blue, another to warm brown — Post-Processing handles smooth 5-Act color evolution!).\n"
        f"   - ANTI-DRIFT I2V MOTION PHYSICS: Write every `motion_prompt` for natural 1x real-time continuous motion that NEVER hallucinates off-screen people or morphs the arena — use steady smooth 25°–45° arcs, gentle crane rises, or high-altitude over-audience aerial glides (NEVER ask an aerial drone starting 150ft back to fly all the way into a close-up of the stage!).\n"
        f"   - NEVER place the same `camera_index` twice in a row — alternate angles dynamically like a real multi-cam concert broadcast!\n"
        f"   - DIRECTOR CAMERA-MOVEMENT CHOREOGRAPHY: For EVERY cut in `edl`, YOU (as the live-broadcast TV director listening to the exact song) dictate the exact `camera_move` combination that best matches the beat & energy! Choose from: "
        f"`original` (clean native 1080p — ALWAYS use on 1st appearance of each camera and on vocal lip-sync close-ups!), "
        f"`push_in`, `pull_out`, `pan_left`, `pan_right`, "
        f"`dolly_in_pan_right`, `dolly_in_pan_left`, `dolly_out_pan_right`, `dolly_out_pan_left`, "
        f"`handheld_sway`, `punch_in_left`, `punch_in_right`, `diagonal_swoop_tl`, `diagonal_swoop_tr`, `top_drop_zoom`, `whip_zoom_center`, `mirror_crowd` (ONLY on pure audience-only crowd shots — NEVER on band members!). "
        f"Mix compound moves (`dolly_in_pan_right`, `dolly_out_pan_left`, etc.) creatively with multi-angle shots so no two consecutive cuts feel repetitive!\n\n"
        f"Return STRICT JSON ONLY:\n"
        f'{{"cameras": ['
        f'{{"camera_index": 0, "camera_type": "vocal_closeup", "dominant_instrument": "lead vocals", "featured_members": ["Name"], "sung_lyrics": "exact chorus phrase strictly in the song\'s NATIVE SCRIPT matching LYRICS (e.g. Telugu script for Telugu, Hindi Devanagari for Hindi — NEVER translated or Romanized into English; or empty)", '
        f'"vocal_delivery": "exact vocal intensity heard in the audio (e.g. soaring high-note belt with head tilted back & wide-open sustain, fast rhythmic punchy chorus, or soft soulful intimate delivery)", '
        f'"image_prompt": "16:9 ARRI Alexa on-stage shot framing", "motion_prompt": "natural 1x real-time speed performance motion"}}'
        f'], "edl": ['
        f'{{"start_sec": 0.0, "end_sec": 2.6, "camera_index": 0, "camera_move": "original", "musical_moment": "opening beat"}}'
        f"]}}"
    )

    body = {
        "contents": [
            {
                "parts": [
                    {"text": prompt},
                    {"inline_data": {"mime_type": "audio/mpeg", "data": b64_audio}},
                ]
            }
        ],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }

    parsed = None
    for _model_id in ("gemini-3.5-flash-lite", "gemini-2.5-flash"):
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{_model_id}:generateContent"
            with httpx.Client(timeout=110) as client:
                r = client.post(url, params={"key": gemini_api_key}, json=body)
                if not r.is_success:
                    continue
                data = r.json()
                parts = data.get("candidates", [{}])[0].get("content", {}).get("parts", [])
                text = ""
                for pt in parts:
                    if isinstance(pt, dict) and pt.get("text"):
                        text = str(pt["text"])
                        break
                if text:
                    parsed = json.loads(text)
                    break
        except Exception:
            continue

    raw_cams = parsed.get("cameras") if isinstance(parsed, dict) else None
    raw_edl = parsed.get("edl") if isinstance(parsed, dict) else None
    if not isinstance(raw_cams, list) or len(raw_cams) < 4 or not isinstance(raw_edl, list) or len(raw_edl) < 6:
        return {}

    cameras_out: list[dict] = []
    for idx, c in enumerate(raw_cams[:target_cams]):
        if not isinstance(c, dict):
            continue
        fm = c.get("featured_members")
        if isinstance(fm, str):
            fm = [fm]
        elif not isinstance(fm, list):
            fm = []
        img_p = str(c.get("image_prompt") or "").strip()
        mot_p = str(c.get("motion_prompt") or img_p).strip()
        sung_l = str(c.get("sung_lyrics") or "").strip()
        dom_i = str(c.get("dominant_instrument") or "full band").strip()
        cam_t = str(c.get("camera_type") or "").strip().lower()
        if not cam_t:
            if sung_l or "vocal" in dom_i.lower() or "singer" in dom_i.lower():
                cam_t = "vocal_closeup"
            elif "crowd" in dom_i.lower() or "audience" in dom_i.lower():
                cam_t = "crowd"
            elif "interior" in dom_i.lower() or "stage" in dom_i.lower() or "wide" in dom_i.lower() or "band" in dom_i.lower():
                cam_t = "wide_band"
            else:
                cam_t = "instrument"
        cam_dur = _cam_dur_master
        cameras_out.append(
            {
                "index": idx,
                "shot_index": idx,
                "camera_id": f"{cam_t}_{idx + 1}",
                "camera_type": cam_t,
                "start_sec": 0.0,
                "end_sec": float(cam_dur),
                "duration_sec": float(cam_dur),
                "clip_duration_seconds": cam_dur,
                "dominant_instrument": dom_i,
                "featured_members": [str(x).strip() for x in fm if str(x).strip()],
                "musical_moment": f"Multi-Cam {cam_t.replace('_', ' ').title()} #{idx + 1}",
                "sung_lyrics": sung_l if cam_t == "vocal_closeup" else "",
                "vocal_delivery": str(c.get("vocal_delivery") or "").strip() if cam_t == "vocal_closeup" else "",
                "camera_action_cue": mot_p,
                "image_prompt": img_p,
                "motion_prompt": mot_p,
            }
        )
    if len(cameras_out) < 4:
        return {}

    # Normalize EDL cuts to sum to EXACTLY actual_dur (2.0s-4.0s per cut):
    # - `vocal_closeup` cameras ALWAYS start at sub_start_sec=0.0 so Omni's frame-1 singing matches the exact lyric!
    # - Reusable 9s cameras (`instrument`, `crowd`, `interior_stage`, `wide_band`) advance via non-overlapping sub-slices!
    n_cams = len(cameras_out)
    non_vocal_cams = [i for i, cm in enumerate(cameras_out) if cm.get("camera_type") != "vocal_closeup"]
    valid_edl = [e for e in raw_edl if isinstance(e, dict)]
    raw_durs = [
        max(2.0, min(4.2, float(e.get("end_sec") or 0.0) - float(e.get("start_sec") or 0.0) or 2.8))
        for e in valid_edl
    ]
    tot_edl = sum(raw_durs) or actual_dur
    scale = actual_dur / tot_edl
    norm_durs = [max(1.8, d * scale) for d in raw_durs]
    rem = actual_dur - sum(norm_durs)
    norm_durs[-1] = max(1.8, norm_durs[-1] + rem)

    # YPP-Safe Camera Choreography Scheduler (Anti-Repetition + Millisecond Drift Lock):
    # - Hard 3-cut cooldown before any Master Camera repeats
    # - Rotates non-overlapping sub_start_sec windows + distinct supersampled camera_move on every reuse
    # - Assigns progressive 5-Act live light-show grades (act1_cobalt -> act2_amber -> act3_magenta -> act4_gold -> act5_finale)
    # - Caps vocal_closeup lip-sync budget at 55s cumulative (~$2.75 max even on a 5-min concert!)
    import random as _rnd_edl
    _edl_rng = _rnd_edl.Random(_chem_seed)
    _moves_wide = [
        "push_in", "pull_out", "pan_left", "pan_right", "handheld_sway",
        "dolly_in_pan_right", "dolly_in_pan_left", "dolly_out_pan_right", "dolly_out_pan_left",
    ]
    _moves_solo = [
        "push_in", "pull_out", "pan_left", "pan_right", "handheld_sway",
        "dolly_in_pan_right", "dolly_in_pan_left", "dolly_out_pan_right", "dolly_out_pan_left",
    ]
    _moves_crowd = [
        "mirror_crowd", "push_in", "pull_out", "pan_right", "pan_left", "handheld_sway",
        "dolly_in_pan_right", "dolly_in_pan_left", "dolly_out_pan_right", "diagonal_swoop_tl",
    ]
    _moves_climax = [
        "dolly_in_pan_right", "dolly_in_pan_left", "dolly_out_pan_right", "dolly_out_pan_left",
        "push_in", "pull_out", "diagonal_swoop_tl", "top_drop_zoom", "diagonal_swoop_tr", "whip_zoom_center",
    ]
    _edl_rng.shuffle(_moves_wide)
    _edl_rng.shuffle(_moves_solo)
    _edl_rng.shuffle(_moves_crowd)
    _edl_rng.shuffle(_moves_climax)
    _speed_cycle = [1.0, 1.03, 0.97, 1.02, 0.98]

    cam_reuse_count: dict[int, int] = {i: 0 for i in range(n_cams)}
    recent_cams: list[int] = []
    lipsync_budget_used = 0.0
    _MAX_LIPSYNC_SEC = 55.0
    edl_out: list[dict] = []
    cur_t = 0.0
    for idx, (e, d) in enumerate(zip(valid_edl, norm_durs)):
        ci = int(e.get("camera_index") or 0) % n_cams
        # Enforce 3-cut cooldown AND avoid identical camera_type back-to-back on non-vocal cuts
        _cd_len = min(3, max(1, n_cams - 2))
        _prev_type = str(cameras_out[recent_cams[-1]].get("camera_type") or "") if recent_cams else ""
        _cur_type = str(cameras_out[ci].get("camera_type") or "")
        if ci in recent_cams[-_cd_len:] or (_prev_type and _cur_type == _prev_type and _cur_type != "vocal_closeup"):
            _cands = [nv for nv in non_vocal_cams if nv not in recent_cams[-_cd_len:] and str(cameras_out[nv].get("camera_type") or "") != _prev_type]
            if not _cands:
                _cands = [nv for nv in non_vocal_cams if nv not in recent_cams[-_cd_len:]]
            if not _cands:
                _cands = [k for k in range(n_cams) if k not in recent_cams[-_cd_len:]]
            if _cands:
                # Pick randomly among the least-used candidates so cut order never feels mechanically repetitive
                _min_u = min(cam_reuse_count[k] for k in _cands)
                _least_used = [k for k in _cands if cam_reuse_count[k] <= _min_u + 1]
                ci = _edl_rng.choice(_least_used)
        recent_cams.append(ci)
        st = round(cur_t, 3)
        en = round(actual_dur if idx == len(valid_edl) - 1 else (cur_t + d), 3)
        dur_s = round(max(1.8, en - st), 3)
        cam_meta = cameras_out[ci]
        cam_type = str(cam_meta.get("camera_type") or "wide_band").strip().lower()
        reuse_n = cam_reuse_count[ci]
        cam_reuse_count[ci] = reuse_n + 1

        # Determine non-overlapping sub_start_sec inside the Master Clip (5s or 8s)
        # 1st appearance (reuse_n == 0) keeps the Original Master Clip framing as-is ("original"),
        # except Cut 1 when a dynamic opening move (pull_out / top_drop_zoom) was chosen!
        # 2nd+ reuses apply distinct virtual camera moves so every reuse feels like a new B-cam angle!
        _max_clip_win = max(3.6, float(cam_meta.get("clip_duration_seconds") or 5.0) - 0.3)
        _fm_lower = " ".join(str(x).lower() for x in (cam_meta.get("featured_members") or []))
        _lead_name_l = (cast_roster[0].get("name") or "").strip().lower() if (cast_roster and isinstance(cast_roster[0], dict)) else ""
        _duo_has_singer = (
            cam_type == "duo_chemistry"
            and (
                (_lead_name_l and _lead_name_l in _fm_lower)
                or "vocal" in str(cam_meta.get("dominant_instrument") or "").lower()
                or "singer" in str(cam_meta.get("image_prompt") or "").lower()
            )
        )
        if (cam_type == "vocal_closeup" or _duo_has_singer) and not _is_rave_mode:
            sub_st = 0.0 if (reuse_n % 2 == 0 or _max_clip_win < dur_s + 1.5) else min(1.4, max(0.0, _max_clip_win - dur_s))
            _mom_low = str(e.get("musical_moment") or "").lower()
            _is_inst_only_mom = any(k in _mom_low for k in ("intro", "instrumental", "solo", "beat build", "break")) and not any(
                k in _mom_low for k in ("vocal", "sing", "verse", "chorus", "duet", "hook", "lyric", "harmony")
            )
            _spd = 1.0
            _need_ls = (not _is_inst_only_mom) and ((lipsync_budget_used + dur_s) <= _MAX_LIPSYNC_SEC)
            if _need_ls:
                lipsync_budget_used += dur_s
                # Stable native 1080p ('original') into Kling LipSync prevents facial morphing and locks mouth sync!
                _move = "original"
            elif idx == 0 and _open_key == "lead_pull_out":
                _move = "pull_out"
            else:
                _move = "original" if reuse_n == 0 else _moves_solo[(reuse_n - 1) % len(_moves_solo)]
        else:
            # Spread across 3 distinct non-overlapping sub-windows (0.0s, 2.2s, 4.4s on 8s clips)
            _avail_span = max(0.0, _max_clip_win - dur_s)
            sub_st = round((_avail_span * ((reuse_n % 3) / 2.0)) if _avail_span > 0.2 else 0.0, 3)
            _valid_llm_moves = {
                "original", "push_in", "pull_out", "pan_left", "pan_right",
                "dolly_in_pan_right", "dolly_in_pan_left", "dolly_out_pan_right", "dolly_out_pan_left",
                "handheld_sway", "punch_in_left", "punch_in_right",
                "diagonal_swoop_tl", "diagonal_swoop_tr", "top_drop_zoom", "whip_zoom_center", "mirror_crowd",
            }
            _llm_mv = str(e.get("camera_move") or "").strip().lower()
            if _llm_mv not in _valid_llm_moves:
                _llm_mv = ""
            # Enforce non-negotiable safety guardrails on LLM-chosen move:
            # 1) Never mirror_crowd on any shot showing band members
            if _llm_mv == "mirror_crowd" and (cam_type != "crowd" or bool(cam_meta.get("featured_members"))):
                _llm_mv = "dolly_in_pan_right"
            # 2) Never deep-crop tiny distant faces on wide full-band shots
            if cam_type in {"wide_band", "climax_orbit", "climax_crane"} and _llm_mv in {
                "whip_zoom_center", "diagonal_swoop_tl", "diagonal_swoop_tr", "top_drop_zoom", "punch_in_left", "punch_in_right",
            }:
                _llm_mv = _clx_rng.choice(["dolly_in_pan_right", "dolly_in_pan_left", "dolly_out_pan_right", "push_in", "pull_out"])
            if idx == 0 and _open_key == "arena_back_long":
                _move = _clx_rng.choice(["top_drop_zoom", "diagonal_swoop_tl", "push_in"])
            elif reuse_n == 0:
                _move = "original"
            elif _llm_mv and _llm_mv != "original":
                # Honor Gemini's audio-directed camera_move combination!
                _move = _llm_mv
            elif cam_type == "mythic_vfx":
                _move = _moves_climax[(reuse_n - 1) % len(_moves_climax)]
            elif cam_type in {"climax_crane", "climax_orbit"} or (actual_dur > 60.0 and (st / max(1.0, actual_dur)) >= 0.65):
                _move = _moves_climax[(reuse_n - 1) % len(_moves_climax)]
            elif cam_type == "crowd" and not (cam_meta.get("featured_members") or []):
                # mirror_crowd is ONLY safe on pure audience-only crowd shots (NEVER flip band members on stage!)
                _move = _moves_crowd[(reuse_n - 1) % len(_moves_crowd)]
            elif cam_type in {"instrument", "duo_chemistry", "interior_stage"}:
                _move = _moves_solo[(reuse_n - 1) % len(_moves_solo)]
            else:
                _move = _moves_wide[(reuse_n - 1) % len(_moves_wide)]
            # Devotional Epic gives lush 0.78x cinematic slow-motion ONLY to non-vocal mythic VFX spectacle shots!
            if _is_devotional_epic and cam_type in {"mythic_vfx", "climax_crane", "climax_orbit"}:
                _spd = 0.78
            else:
                _spd = 1.0 if reuse_n == 0 else _speed_cycle[(idx + reuse_n) % len(_speed_cycle)]
            _need_ls = False

        # Progressive 5-Act live light-show color grade (or Storm & Fire blockbuster grade for Devotional Epic!)
        if _is_devotional_epic:
            _act_grade = "storm_fire"
        else:
            _prog = st / max(1.0, actual_dur)
            if _prog < 0.18:
                _act_grade = "act1_cobalt"
            elif _prog < 0.42:
                _act_grade = "act2_amber"
            elif _prog < 0.68:
                _act_grade = "act3_magenta"
            elif _prog < 0.86:
                _act_grade = "act4_gold"
            else:
                _act_grade = "act5_finale"

        edl_out.append(
            {
                "cut_index": idx,
                "camera_index": ci,
                "camera_id": cam_meta.get("camera_id"),
                "camera_type": cam_type,
                "start_sec": st,
                "end_sec": en,
                "duration_sec": dur_s,
                "sub_start_sec": round(sub_st, 3),
                "camera_move": _move,
                "act_grade": _act_grade,
                "speed_nudge": _spd,
                "needs_lipsync": _need_ls,
                "musical_moment": str(e.get("musical_moment") or "").strip(),
            }
        )
        cur_t = en

    return {
        "mode": "multicam_broadcast",
        "actual_duration_sec": round(actual_dur, 2),
        "shots": cameras_out,
        "edl": edl_out,
    }
