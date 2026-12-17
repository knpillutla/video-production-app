"""Checkpointed artwork generation followed by full-duration still-image encoding."""

from datetime import datetime, timezone
import hashlib
import io
import math
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

import httpx
from azure.core.exceptions import ResourceNotFoundError
from PIL import Image, ImageDraw, ImageFilter, ImageFont
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.media_jobs import materialize, save_asset
from musicstudio.media_providers import (
    IMAGE_NEGATIVE_PROMPT,
    NON_PHOTO_NEGATIVE_PROMPT,
    download_media,
    poll_fal,
    submit_fal,
    submit_image_openai,
    zimage_request,
)
from musicstudio.creative_plans import compute_mantra_cycle
from musicstudio.models import Asset, CreativePlan, Job, Song, SongVersion, SongVideo, SongVideoImage
from musicstudio.music import budget
from musicstudio.music_generation_jobs import JobPending
from musicstudio.music_jobs import TerminalJobError
from musicstudio.providers import media_configuration, provider_config
from musicstudio.security import authorized_job
from musicstudio.song_video_vfx import effect_filters
from musicstudio.song_videos import stop
from musicstudio.storage import storage


def frame_allocation(duration, count, fps=24):
    total = math.ceil(duration * fps)
    return [round((i + 1) * total / count) - round(i * total / count) for i in range(count)]


def _pick_noto_font(language: str, bold: bool = True) -> str | None:
    import glob

    code = (language or "en").split("-")[0].lower()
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
    }
    weight = "Bold" if bold else "Regular"
    script = script_map.get(code, "")
    candidates = []
    if script:
        candidates += [
            f"/usr/share/fonts/truetype/noto/NotoSans{script}-{weight}.ttf",
            f"/usr/share/fonts/truetype/noto/NotoSerif{script}-{weight}.ttf",
            f"/usr/share/fonts/truetype/noto/NotoSans{script}-Regular.ttf",
        ]
    candidates += [
        f"/usr/share/fonts/truetype/noto/NotoSans-{weight}.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ]
    for path in candidates:
        if Path(path).exists():
            return path
    found = glob.glob("/usr/share/fonts/**/*.ttf", recursive=True)
    return found[0] if found else None


def render_title_overlay_png(
    width: int,
    height: int,
    title: str,
    subtitle: str,
    position: str,
    style: str,
    language: str,
    out_path: Path,
) -> Path:
    scale = width / 1920.0
    title_size = max(28, int(68 * scale))
    sub_size = max(18, int(34 * scale))
    title_font_path = _pick_noto_font(language, bold=True)
    sub_font_path = _pick_noto_font(language, bold=False) or title_font_path
    title_font = (
        ImageFont.truetype(title_font_path, title_size)
        if title_font_path
        else ImageFont.load_default()
    )
    sub_font = (
        ImageFont.truetype(sub_font_path, sub_size)
        if sub_font_path
        else ImageFont.load_default()
    )

    overlay = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(overlay)
    tb = draw.textbbox((0, 0), title, font=title_font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    sw, sh = 0, 0
    gap = int(14 * scale) if subtitle else 0
    if subtitle:
        sb = draw.textbbox((0, 0), subtitle, font=sub_font)
        sw, sh = sb[2] - sb[0], sb[3] - sb[1]

    block_w = max(tw, sw)
    block_h = th + gap + sh
    pad_x = int(72 * scale)
    pad_y = int(60 * scale)

    if position == "bottom_left":
        bx, by, align = pad_x, height - pad_y - block_h, "left"
    elif position == "bottom_center":
        bx, by, align = (width - block_w) // 2, height - pad_y - block_h, "center"
    elif position == "top_right":
        bx, by, align = width - pad_x - block_w, pad_y, "right"
    elif position == "top_left":
        bx, by, align = pad_x, pad_y, "left"
    else:  # bottom_right
        bx, by, align = width - pad_x - block_w, height - pad_y - block_h, "right"

    # Soft translucent backdrop pill/scrim for guaranteed readability
    scrim = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(scrim)
    mx, my = int(34 * scale), int(22 * scale)
    sdraw.rounded_rectangle(
        [bx - mx, by - my, bx + block_w + mx, by + block_h + my],
        radius=int(18 * scale),
        fill=(8, 10, 14, 130),
    )
    scrim = scrim.filter(ImageFilter.GaussianBlur(radius=max(4, int(12 * scale))))
    overlay = Image.alpha_composite(overlay, scrim)

    # Text colors by style
    if style == "cinematic_gold":
        title_color = (247, 217, 138, 255)
        sub_color = (245, 236, 212, 230)
        glow_color = (24, 16, 4, 210)
    elif style == "soft_glow":
        title_color = (255, 253, 246, 255)
        sub_color = (232, 238, 248, 235)
        glow_color = (255, 236, 179, 130)
    else:  # clean_modern
        title_color = (255, 255, 255, 255)
        sub_color = (228, 232, 238, 230)
        glow_color = (0, 0, 0, 195)

    def _x_for(w: int) -> int:
        if align == "right":
            return bx + block_w - w
        if align == "center":
            return bx + (block_w - w) // 2
        return bx

    tx = _x_for(tw)
    ty = by
    sx = _x_for(sw)
    sy = by + th + gap

    # Soft drop shadow / glow layer
    shadow = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    shdraw = ImageDraw.Draw(shadow)
    off = max(2, int(3 * scale))
    shdraw.text((tx + off, ty + off), title, font=title_font, fill=glow_color)
    if subtitle:
        shdraw.text((sx + off, sy + off), subtitle, font=sub_font, fill=glow_color)
    shadow = shadow.filter(ImageFilter.GaussianBlur(radius=max(2, int((8 if style == "soft_glow" else 4) * scale))))
    overlay = Image.alpha_composite(overlay, shadow)

    fdraw = ImageDraw.Draw(overlay)
    fdraw.text((tx, ty), title, font=title_font, fill=title_color)
    if subtitle:
        fdraw.text((sx, sy), subtitle, font=sub_font, fill=sub_color)

    overlay.save(out_path, "PNG")
    return out_path



STUDIO_INTRO_DURATION = 6.0


def ensure_studio_intro(resolution: str, work_dir: Path, spiritual: bool = False) -> Path:
    """Return a cached, animated cinema-grade 'WGM Studios' intro MP4, generated once per resolution."""
    res_key = "4k" if resolution == "4k" else "1080p"
    variant = "v6_modern_light_spiritual" if spiritual else "v6_modern_light"
    logical = f"shared/brand/wgm_studios_intro_{variant}_{res_key}.mp4"
    out_path = work_dir / f"wgm_studios_intro_{variant}_{res_key}.mp4"
    try:
        cached = storage().get(logical)
        if cached and len(cached) > 20_000:
            out_path.write_bytes(cached)
            return out_path
    except Exception:
        pass

    width, height = (3840, 2160) if res_key == "4k" else (1920, 1080)
    scale = width / 1920.0
    fps = 24
    total_frames = int(STUDIO_INTRO_DURATION * fps)
    cx, cy = width // 2, height // 2

    title_font_path = _pick_noto_font("en", bold=True)
    sub_font_path = _pick_noto_font("en", bold=False) or title_font_path
    title_font = (
        ImageFont.truetype(title_font_path, int(112 * scale))
        if title_font_path
        else ImageFont.load_default()
    )
    sub_font = (
        ImageFont.truetype(sub_font_path, int(32 * scale))
        if sub_font_path
        else ImageFont.load_default()
    )

    title = "W G M   S T U D I O S"
    subtitle = "P  R  E  S  E  N  T  S"
    ink_col = (20, 38, 62)       # Modern deep midnight-ink
    accent_col = (26, 152, 146)  # Fresh contemporary teal-mint

    # 1. Modern Light Frosted-Glass Waves Background Plate (bundled art-directed asset)
    #    Overscaled by 6% so we can animate a silky smooth slow 3D zoom-in (1.00 -> 1.045)
    asset_bg = Path(__file__).resolve().parent / "assets" / "wgm_studio_bg.jpg"
    if asset_bg.exists():
        bg_src = Image.open(asset_bg).convert("RGB")
        bg_overscaled = bg_src.resize((int(width * 1.06), int(height * 1.06)), Image.Resampling.LANCZOS)
    else:
        bg_overscaled = Image.new("RGB", (int(width * 1.06), int(height * 1.06)), (246, 248, 252))

    # Measure text on a scratch draw surface
    _tmp_img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    tmp_draw = ImageDraw.Draw(_tmp_img)
    tb = tmp_draw.textbbox((0, 0), title, font=title_font)
    tw, th = tb[2] - tb[0], tb[3] - tb[1]
    sb = tmp_draw.textbbox((0, 0), subtitle, font=sub_font)
    sw, sh = sb[2] - sb[0], sb[3] - sb[1]

    tx = (width - tw) // 2
    ty = int(height * 0.49) - th // 2
    sx = (width - sw) // 2
    sy_final = ty + th + int(54 * scale)

    # Pre-render minimalist teal-mint play-ring emblem above title
    emblem_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    edraw = ImageDraw.Draw(emblem_layer)
    em_y = int(height * 0.34)
    em_r = int(46 * scale)
    edraw.ellipse(
        (cx - em_r, em_y - em_r, cx + em_r, em_y + em_r),
        outline=(*accent_col, 235),
        width=max(2, int(4 * scale)),
    )
    tri = [
        (cx - int(12 * scale), em_y - int(18 * scale)),
        (cx - int(12 * scale), em_y + int(18 * scale)),
        (cx + int(20 * scale), em_y),
    ]
    edraw.polygon(tri, fill=(*accent_col, 240))

    # Pre-render crisp deep-ink title layer with subtle editorial lift shadow
    title_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    tdraw = ImageDraw.Draw(title_layer)
    tdraw.text((tx, ty + int(4 * scale)), title, font=title_font, fill=(15, 23, 42, 26))
    tdraw.text((tx, ty), title, font=title_font, fill=(*ink_col, 255))

    # Pre-render teal-mint hairline rules + PRESENTS subtitle layer
    sub_layer = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    sdraw = ImageDraw.Draw(sub_layer)
    ry_mid = sy_final + sh // 2 + int(2 * scale)
    gap_r = int(34 * scale)
    rw = int(120 * scale)
    rh = max(2, int(3 * scale))
    sdraw.rectangle((sx - gap_r - rw, ry_mid, sx - gap_r, ry_mid + rh), fill=(*accent_col, 210))
    sdraw.rectangle((sx + sw + gap_r, ry_mid, sx + sw + gap_r + rw, ry_mid + rh), fill=(*accent_col, 210))
    sdraw.text((sx, sy_final), subtitle, font=sub_font, fill=(*accent_col, 245))

    def _ease_out_cubic(x: float) -> float:
        x = max(0.0, min(1.0, x))
        return 1.0 - (1.0 - x) ** 3

    frames_dir = work_dir / f"wgm_frames_{res_key}"
    frames_dir.mkdir(parents=True, exist_ok=True)
    white_canvas = Image.new("RGB", (width, height), (252, 253, 255))

    for f in range(total_frames):
        t = f / fps
        # Silky smooth subtle slow zoom-in on the modern light frosted-glass waves backdrop
        z = 1.0 + 0.045 * (t / max(0.1, STUDIO_INTRO_DURATION))
        crop_w = int(round(bg_overscaled.width / z))
        crop_h = int(round(bg_overscaled.height / z))
        x0 = (bg_overscaled.width - crop_w) // 2
        y0 = (bg_overscaled.height - crop_h) // 2
        frame = (
            bg_overscaled.crop((x0, y0, x0 + crop_w, y0 + crop_h))
            .resize((width, height), Image.Resampling.BILINEAR)
            .convert("RGBA")
        )

        # 1. Play-ring emblem gentle rise & fade-in (0.15s -> 0.85s)
        em_prog = _ease_out_cubic((t - 0.15) / 0.70)
        if em_prog > 0.01:
            e_dy = int((1.0 - em_prog) * 18 * scale)
            e_mod = emblem_layer.copy()
            e_mod.putalpha(e_mod.getchannel("A").point(lambda a: int(a * em_prog)))
            frame.alpha_composite(e_mod, (0, e_dy))

        # 2. Bold modern 'W G M   S T U D I O S' smooth rise & reveal (0.45s -> 1.35s)
        title_prog = _ease_out_cubic((t - 0.45) / 0.90)
        if title_prog > 0.01:
            dy = int((1.0 - title_prog) * 24 * scale)
            t_mod = title_layer.copy()
            t_mod.putalpha(t_mod.getchannel("A").point(lambda a: int(a * title_prog)))
            frame.alpha_composite(t_mod, (0, dy))

        # 3. Teal hairline rules + 'P R E S E N T S' reveal (1.10s -> 1.90s)
        sub_prog = _ease_out_cubic((t - 1.10) / 0.80)
        if sub_prog > 0.01:
            s_dy = int((1.0 - sub_prog) * 14 * scale)
            s_mod = sub_layer.copy()
            s_mod.putalpha(s_mod.getchannel("A").point(lambda a: int(a * sub_prog)))
            frame.alpha_composite(s_mod, (0, s_dy))

        # 4. Crisp white fade-in (0.0 -> 0.45s) and smooth gentle fade-out (5.35s -> 6.0s)
        rgb = frame.convert("RGB")
        if t < 0.45:
            alpha_in = max(0.0, t / 0.45)
            rgb = Image.blend(white_canvas, rgb, alpha_in)
        elif t > STUDIO_INTRO_DURATION - 0.65:
            fade = max(0.0, (STUDIO_INTRO_DURATION - t) / 0.65)
            rgb = rgb.point(lambda c: int(c * fade))
        rgb.save(frames_dir / f"frame_{f:04d}.jpg", "JPEG", quality=94)

    if spiritual:
        # Serene meditative 136.1 Hz Om tanpura drone + 432 Hz Tibetan singing bowl chime with warm temple reverb
        drone_l = (
            "0.055*(sin(2*PI*136.10*t)+0.55*sin(2*PI*204.15*t)+0.35*sin(2*PI*272.20*t))"
            "*(0.88+0.12*sin(2*PI*0.6*t))"
        )
        drone_r = (
            "0.055*(sin(2*PI*136.60*t)+0.55*sin(2*PI*204.65*t)+0.35*sin(2*PI*272.70*t))"
            "*(0.88+0.12*cos(2*PI*0.6*t))"
        )
        bowl = (
            "gt(t,0.22)*0.095*exp(-1.15*(t-0.22))*min(1,(t-0.22)/0.06)"
            "*(sin(2*PI*432.0*(t-0.22))+0.35*sin(2*PI*864.0*(t-0.22))+0.14*sin(2*PI*1296.0*(t-0.22)))"
        )
        audio_src = f"aevalsrc='({drone_l})+({bowl})|({drone_r})+({bowl})':s=48000:d={STUDIO_INTRO_DURATION}"
        audio_af = [
            "-af",
            f"lowpass=f=1800,aecho=0.8:0.88:55|110:0.35|0.22,afade=t=in:st=0:d=0.65,afade=t=out:st={STUDIO_INTRO_DURATION - 1.0:.2f}:d=1.00",
        ]
    else:
        # Warm theatrical stereo harmonic swell (rich D-major cinema chord + gentle shimmer + lush reverb)
        audio_expr_l = (
            f"0.085*(sin(2*PI*146.83*t)+0.82*sin(2*PI*220.00*t)+0.65*sin(2*PI*293.66*t)+0.45*sin(2*PI*369.99*t)+0.22*sin(2*PI*587.33*t))"
            f"*min(1,t/1.1)*min(1,max(0,({STUDIO_INTRO_DURATION}-t)/1.15))"
        )
        audio_expr_r = (
            f"0.085*(sin(2*PI*147.20*t)+0.82*sin(2*PI*220.40*t)+0.65*sin(2*PI*294.10*t)+0.45*sin(2*PI*370.40*t)+0.22*sin(2*PI*587.90*t))"
            f"*min(1,t/1.1)*min(1,max(0,({STUDIO_INTRO_DURATION}-t)/1.15))"
        )
        audio_src = f"aevalsrc='{audio_expr_l}|{audio_expr_r}':s=48000:d={STUDIO_INTRO_DURATION}"
        audio_af = ["-af", "aecho=0.8:0.85:60|120:0.32|0.18"]
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-framerate",
            str(fps),
            "-i",
            str(frames_dir / "frame_%04d.jpg"),
            "-f",
            "lavfi",
            "-i",
            audio_src,
            *audio_af,
            "-t",
            str(STUDIO_INTRO_DURATION),
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "17",
            "-threads",
            "1",
            "-pix_fmt",
            "yuv420p",
            "-c:a",
            "aac",
            "-b:a",
            "320k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            str(out_path),
        ],
        check=True,
        capture_output=True,
        timeout=180,
    )
    try:
        storage().put(logical, out_path.read_bytes())
    except Exception:
        pass
    return out_path


def prepend_studio_intro(
    main_video: Path,
    output: Path,
    resolution: str,
    work_dir: Path,
    spiritual: bool = False,
    title_card_text: str = "",
    title_language: str = "en",
) -> float:
    """Prepend the cached WGM Studios intro (and optional standalone Bilingual Title Frame) before the main video.
    Returns the total prepended duration in seconds (so SRT subtitles can be shifted cleanly)."""
    from musicstudio.cinema_polish import render_standalone_title_frame_mp4

    intro = ensure_studio_intro(resolution, work_dir, spiritual=spiritual)
    width, height = (
        (3840, 2160) if resolution == "4k"
        else ((1280, 720) if resolution == "720p" else (1920, 1080))
    )
    parts: list[Path] = [intro]
    clean_title = str(title_card_text or "").strip()
    if clean_title:
        import hashlib as _hl_tc

        _tl = (title_language or "en").split("-")[0].strip().lower()
        tc_hash = _hl_tc.sha256(f"{clean_title}|{width}x{height}|{_tl}|v4_modern_light".encode()).hexdigest()[:10]
        tc_mp4 = work_dir / f"title-frame-{tc_hash}.mp4"
        tc_out = render_standalone_title_frame_mp4(
            clean_title, width, height, tc_mp4, duration_s=3.5, language=_tl
        )
        if tc_out is not None and tc_out.exists():
            parts.append(tc_out)
    prepended_dur = sum(_probe_media_duration(p, 3.2) for p in parts)
    parts.append(main_video)

    ts_parts: list[Path] = []
    all_ts_ok = True
    for k_p, mp_p in enumerate(parts):
        tp = work_dir / f"prepend-part-{k_p}.ts"
        rc = subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-i", str(mp_p), "-c", "copy", "-bsf:v", "h264_mp4toannexb", "-f", "mpegts", str(tp),
            ],
            capture_output=True,
            timeout=300,
        )
        if rc.returncode != 0 or not tp.exists():
            all_ts_ok = False
            break
        ts_parts.append(tp)
    if all_ts_ok and ts_parts:
        # Copy video losslessly (-c:v copy, ~1s) while cleanly concatenating & normalizing audio
        # via filter_complex so intro + title + main film stay 100% sample-exact with 0ms lip-sync drift!
        aud_cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
        aud_cmd += ["-i", "concat:" + "|".join(str(tp) for tp in ts_parts)]
        af_a_parts = []
        af_a_in = []
        for k_p, mp_p in enumerate(parts):
            aud_cmd += ["-i", str(mp_p)]
            in_i = k_p + 1
            af_a_parts.append(f"[{in_i}:a]aresample=48000,aformat=channel_layouts=stereo[pa{k_p}]")
            af_a_in.append(f"[pa{k_p}]")
        af_a = ";".join(af_a_parts) + f";{''.join(af_a_in)}concat=n={len(parts)}:v=0:a=1[aout]"
        fast_copy = subprocess.run(
            aud_cmd + [
                "-filter_complex", af_a,
                "-map", "0:v:0", "-map", "[aout]",
                "-c:v", "copy",
                "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2",
                "-movflags", "+faststart", str(output),
            ],
            capture_output=True,
            timeout=300,
        )
        if fast_copy.returncode == 0 and output.exists() and output.stat().st_size > 10000:
            return prepended_dur
    fc_parts = []
    concat_in = []
    cmd_fb = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    for k_p, mp_p in enumerate(parts):
        cmd_fb += ["-i", str(mp_p)]
        fc_parts.append(
            f"[{k_p}:v]scale={width}:{height}:force_original_aspect_ratio=decrease,"
            f"pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,format=yuv420p[v{k_p}];"
            f"[{k_p}:a]aresample=48000,aformat=channel_layouts=stereo[a{k_p}]"
        )
        concat_in.append(f"[v{k_p}][a{k_p}]")
    fc = ";".join(fc_parts) + f";{''.join(concat_in)}concat=n={len(parts)}:v=1:a=1[v][a]"
    subprocess.run(
        cmd_fb + [
            "-filter_complex", fc,
            "-map", "[v]", "-map", "[a]",
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-pix_fmt", "yuv420p",
            "-color_range", "tv", "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709",
            "-threads", "0",
            "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2",
            "-movflags", "+faststart", str(output),
        ],
        check=True,
        capture_output=True,
        timeout=21000,
    )
    return prepended_dur


def render_stills(
    images,
    audio,
    output,
    duration,
    resolution,
    vfx=None,
    motion=False,
    frame_counts=None,
    loop=False,
    overlay_png=None,
):
    vfx = vfx or {}
    width, height = (
        (3840, 2160) if resolution == "4k"
        else ((1280, 720) if resolution == "720p" else (1920, 1080))
    )
    counts = frame_counts or frame_allocation(duration, len(images))
    command = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    for image in images:
        command += (
            ((["-stream_loop", "-1"] if loop else []) + ["-i", str(image)])
            if motion
            else ["-loop", "1", "-framerate", "24", "-i", str(image)]
        )
    if audio is not None:
        command += ["-i", str(audio)]
    if overlay_png is not None:
        command += ["-i", str(overlay_png)]
    transition_frames = (
        min(12, min(counts) // 2) if vfx.get("image_transition") == "crossfade" and len(images) > 1 else 0
    )
    filters = []
    for i, frames in enumerate(counts):
        extra = transition_frames if i < len(images) - 1 else 0
        upscale_sharp = ",unsharp=5:5:0.45:5:5:0.0" if width >= 3840 else ""
        chain = f"[{i}:v]scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1{upscale_sharp}"
        if motion:
            chain += ",fps=24"
            if extra:
                chain += f",tpad=stop_mode=clone:stop_duration={extra / 24}"
        if vfx.get("camera_motion") == "slow_zoom":
            zoom = {"low": 0.035, "medium": 0.06, "high": 0.09}[vfx.get("vfx_intensity", "low")]
            chain += f",zoompan=z='1+{zoom}*min(on/{max(1, frames + extra - 1)},1)':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={width}x{height}:fps=24"
        chain += (
            f",format=yuv420p,trim=end_frame={frames + extra},setpts=PTS-STARTPTS,fps=24,settb=1/24[v{i}]"
        )
        filters.append(chain)
    if transition_frames:
        prior = "v0"
        for i in range(1, len(images)):
            target = f"fade{i}"
            filters.append(
                f"[{prior}][v{i}]xfade=transition=fade:duration={transition_frames / 24}:offset={sum(counts[:i]) / 24}[{target}]"
            )
            prior = target
        filters.append(f"[{prior}]null[base]")
    else:
        filters.append(
            "".join(f"[v{i}]" for i in range(len(images))) + f"concat=n={len(images)}:v=1:a=0[base]"
        )
    effects = effect_filters(vfx, width, height)
    filters.append("[base]" + (",".join(effects) if effects else "null") + "[graded]")
    if vfx.get("vfx_preset") == "visualizer" and audio is not None:
        opacity = {"low": 0.35, "medium": 0.6, "high": 0.85}[vfx.get("vfx_intensity", "low")]
        filters += [
            f"[{len(images)}:a]showwaves=s={width}x{height // 8}:mode=cline:colors=0xffdf9c:rate=24,format=rgba,colorkey=black:0.1:0.1,colorchannelmixer=aa={opacity}[wave]",
            "[graded][wave]overlay=0:H-h:shortest=1[preov]",
        ]
    else:
        filters.append("[graded]null[preov]")
    if overlay_png is not None:
        ov_idx = len(images) + (1 if audio is not None else 0)
        filters.append(f"[preov][{ov_idx}:v]overlay=0:0,format=yuv420p[v]")
    else:
        filters.append("[preov]format=yuv420p[v]")
    command += [
        "-filter_complex_threads",
        "1",
        "-filter_complex",
        ";".join(filters),
        "-map",
        "[v]",
        "-t",
        str(duration),
        "-c:v",
        "libx264",
        "-preset",
        "fast",
        "-tune",
        "stillimage",
        "-crf",
        "18",
        "-threads",
        "2",
        "-c:a",
        "aac",
        "-b:a",
        "320k",
        "-movflags",
        "+faststart",
        str(output),
    ]
    if audio is not None:
        command[-1:-1] = ["-map", f"{len(images)}:a:0"]
    subprocess.run(command, check=True, capture_output=True, timeout=21000)


def _probe_media_duration(path: Path, fallback: float) -> float:
    try:
        res = subprocess.run(
            [
                "ffprobe",
                "-v", "error",
                "-show_entries", "format=duration",
                "-of", "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            check=True,
            capture_output=True,
            text=True,
            timeout=30,
        )
        val = float((res.stdout or "").strip())
        if val > 0.5:
            return val
    except Exception:
        pass
    return float(fallback)


def _loop_audio_crossfade(audio_path: Path, loop_factor: int, out_path: Path, fade_s: float = 1.2) -> tuple[Path, float]:
    """Seamlessly crossfade-loop master audio `loop_factor` times (e.g. 27 x 4 = 108 mantra chants)."""
    src_dur = _probe_media_duration(audio_path, 0.0)
    if loop_factor <= 1:
        return audio_path, src_dur
    eff_fade = min(fade_s, max(0.3, src_dur * 0.1)) if src_dur > 0 else fade_s
    cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
    for _ in range(loop_factor):
        cmd += ["-i", str(audio_path)]
    filters = []
    prev = "0:a"
    for i in range(1, loop_factor):
        nxt = f"xf{i}"
        filters.append(f"[{prev}][{i}:a]acrossfade=d={eff_fade:.3f}:c1=qsin:c2=qsin[{nxt}]")
        prev = nxt
    cmd += [
        "-filter_complex", ";".join(filters),
        "-map", f"[{prev}]",
        "-c:a", "pcm_s16le",
        "-ar", "48000",
        "-ac", "2",
        str(out_path),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=600)
    total_dur = _probe_media_duration(out_path, max(1.0, src_dur * loop_factor - eff_fade * (loop_factor - 1)))
    return out_path, total_dur


def render_extended_broadcast(
    source_video: Path,
    output: Path,
    target_minutes: int,
    resolution: str,
    work_dir: Path,
    fade_s: float = 2.5,
) -> dict:
    """Build a seamless 10m-3h extended 4K broadcast with a 2.5s video+audio crossfade loop tile and zero body re-encoding."""
    intro = ensure_studio_intro(resolution, work_dir)
    intro_dur = _probe_media_duration(intro, 3.5)
    full_dur = _probe_media_duration(source_video, 0.0)
    if full_dur <= 6.0:
        raise ValueError("Finished 4K video is too short to build an extended broadcast")
    ss = intro_dur if full_dur > intro_dur + 8.0 else 0.0
    song_dur = max(4.0, full_dur - ss)
    eff_fade = min(fade_s, max(0.8, song_dur * 0.12))
    body_start = ss + eff_fade
    body_dur = max(1.0, song_dur - 2.0 * eff_fade)
    tail_start = full_dur - eff_fade
    width, height = (
        (3840, 2160) if resolution == "4k"
        else ((1280, 720) if resolution == "720p" else (1920, 1080))
    )
    enc = [
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
        "-r", "24", "-pix_fmt", "yuv420p", "-threads", "4",
        "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2",
        "-f", "mpegts",
    ]
    intro_ts = work_dir / "ext_intro.ts"
    head_ts = work_dir / "ext_head.ts"
    body_ts = work_dir / "ext_body.ts"
    seam_ts = work_dir / "ext_seam.ts"
    tail_ts = work_dir / "ext_tail.ts"
    # 1. Intro (played once at the very start)
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
         "-i", str(intro),
         "-vf", f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1,fps=24,format=yuv420p",
         *enc, str(intro_ts)],
        check=True, capture_output=True, timeout=600,
    )
    # 2. Head (first eff_fade seconds of the song)
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
         "-ss", f"{ss:.3f}", "-t", f"{eff_fade:.3f}", "-i", str(source_video),
         *enc, str(head_ts)],
        check=True, capture_output=True, timeout=600,
    )
    # 3. Body (middle of the song — encoded once, then stream-copied for every repeat)
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
         "-ss", f"{body_start:.3f}", "-t", f"{body_dur:.3f}", "-i", str(source_video),
         *enc, str(body_ts)],
        check=True, capture_output=True, timeout=3600,
    )
    # 4. Seamless transition tile (last eff_fade s dissolving smoothly into first eff_fade s)
    fc_seam = (
        f"[0:v]fps=24,format=yuv420p,settb=1/24,setpts=PTS-STARTPTS[v0];"
        f"[1:v]fps=24,format=yuv420p,settb=1/24,setpts=PTS-STARTPTS[v1];"
        f"[v0][v1]xfade=transition=fade:duration={eff_fade:.3f}:offset=0[vout];"
        f"[0:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[a0];"
        f"[1:a]aresample=48000,aformat=channel_layouts=stereo,asetpts=PTS-STARTPTS[a1];"
        f"[a0][a1]acrossfade=d={eff_fade:.3f}:c1=qsin:c2=qsin[aout]"
    )
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
         "-ss", f"{tail_start:.3f}", "-t", f"{eff_fade:.3f}", "-i", str(source_video),
         "-ss", f"{ss:.3f}", "-t", f"{eff_fade:.3f}", "-i", str(source_video),
         "-filter_complex", fc_seam, "-map", "[vout]", "-map", "[aout]",
         *enc, str(seam_ts)],
        check=True, capture_output=True, timeout=600,
    )
    # 5. Graceful fade-out tail (played once at the very end)
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
         "-ss", f"{tail_start:.3f}", "-t", f"{eff_fade:.3f}", "-i", str(source_video),
         "-vf", f"fade=t=out:st=0:d={eff_fade:.3f}",
         "-af", f"afade=t=out:st=0:d={eff_fade:.3f}",
         *enc, str(tail_ts)],
        check=True, capture_output=True, timeout=600,
    )
    cycle_dur = max(1.0, song_dur - eff_fade)
    target_secs = max(60.0, float(target_minutes) * 60.0)
    repeats = max(2, math.ceil((target_secs - intro_dur - eff_fade) / cycle_dur))
    concat_list = work_dir / "ext_concat.txt"
    lines = [f"file '{intro_ts.name}'", f"file '{head_ts.name}'", f"file '{body_ts.name}'"]
    for _ in range(repeats - 1):
        lines.append(f"file '{seam_ts.name}'")
        lines.append(f"file '{body_ts.name}'")
    lines.append(f"file '{tail_ts.name}'")
    concat_list.write_text("\n".join(lines) + "\n", encoding="utf-8")
    subprocess.run(
        ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
         "-f", "concat", "-safe", "0", "-i", str(concat_list),
         "-c", "copy", "-bsf:a", "aac_adtstoasc", "-movflags", "+faststart",
         str(output)],
        check=True, capture_output=True, timeout=3600,
    )
    actual_dur = _probe_media_duration(output, intro_dur + repeats * cycle_dur + eff_fade)
    return {
        "duration_seconds": round(actual_dur, 2),
        "target_minutes": int(target_minutes),
        "repeats": int(repeats),
        "transition_seconds": round(eff_fade, 2),
    }


def _loop_video_with_audio(cycle_video: Path, looped_audio: Path, output: Path, total_duration: float) -> None:
    """Stream-loop a single rendered 4K cycle video (-c:v copy) to match the full crossfade-looped mantra audio."""
    cmd = [
        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
        "-stream_loop", "-1", "-i", str(cycle_video),
        "-i", str(looped_audio),
        "-map", "0:v:0", "-map", "1:a:0",
        "-t", f"{total_duration:.3f}",
        "-c:v", "copy",
        "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2",
        "-movflags", "+faststart",
        str(output),
    ]
    subprocess.run(cmd, check=True, capture_output=True, timeout=1800)


def _clip_extension_mode(shot_meta: dict, is_spiritual: bool, smart_clip_extension: bool) -> str:
    """Choose physics-safe clip extension mode: 'pingpong', 'slowmo', 'reverse', or 'normal' (honoring LLM director choice first)."""
    if not smart_clip_extension:
        return "normal"
    if shot_meta.get("lip_sync"):
        return "normal"
    # Honor explicit LLM director playback_mode from script creation when provided
    llm_mode = str(shot_meta.get("playback_mode") or "").strip().lower()
    if llm_mode in {"normal", "pingpong", "slowmo", "reverse"}:
        return llm_mode
    if (shot_meta.get("fal_model") or "") == "local-perspective-drone":
        return "pingpong"
    if not is_spiritual:
        return "normal"
    text_l = " ".join(
        str(shot_meta.get(k) or "") for k in ("prompt", "motion_prompt", "choreography", "llm_image_prompt")
    ).lower()
    # Directional gravity/flow elements look best in 0.75x dreamy forward slow-motion rather than reverse
    directional_flow = (
        "waterfall", "rain", "snow", "pouring", "falling petal", "petals falling",
        "incense", "smoke", "dhuni", "embers", "rising flame", "firewood",
    )
    if any(tok in text_l for tok in directional_flow):
        return "slowmo"
    return "pingpong"


def render_motion(
    paths,
    audio,
    output,
    duration,
    resolution,
    vfx,
    timeline,
    loop,
    overlay_png=None,
    cache_dir: Path | None = None,
    on_clip_progress=None,
    check_cancelled=None,
    smart_clip_extension: bool = True,
    is_spiritual: bool = False,
    tts_chapter_timings: list[dict] | None = None,
    production_format: str = "",
    cinemascope_239: bool = False,
    enable_beat_sync: bool = True,
    enable_speed_ramp: bool = True,
    enable_ai_foley: bool = True,
    fal_key: str | None = None,
    fal_media_hosts: set[str] | None = None,
    opening_title_card: str = "",
    closing_epilogue_line: str = "",
    on_step_update=None,
    directors_cut: dict | None = None,
    dialogue_characters: list[dict] | None = None,
    dialogue_language: str = "en",
    dialogue_audio_mode: str = "native_omni",
    character_voices: dict[str, dict] | None = None,
    enable_color_match: bool = True,
    enable_impact_physics: bool = True,
    burn_subtitles: bool = False,
    subtitles_out_path: Path | None = None,
    script_text: str = "",
    no_repeat_shots: bool = False,
    show_chapter_labels: bool = False,
    story_order_forward: bool = False,
    channel_watermark: str = "",
    vertical_short: bool = False,
):
    """Per-clip checkpointed 4K upscale + cache + instant stream-copy stitch + 320k AAC master mux.

    Each unique clip is upscaled ONCE to 4K MPEG-TS and cached persistently by content hash so:
    - If assembly is stopped or fails mid-way, resuming skips already-upscaled clips and continues from the next clip.
    - Regenerating 1 clip only re-upscales that 1 clip (~20s) and stitches the full song in ~3 seconds.
    """
    import hashlib as _hashlib
    import os as _os
    import random as _random
    from concurrent.futures import ThreadPoolExecutor as _FoleyPool

    vfx = vfx or {}
    if vertical_short:
        # Native 1080x1920 (9:16) vertical Full HD master for YouTube Shorts
        width, height = (1080, 1920)
    else:
        width, height = (
            (3840, 2160) if resolution == "4k"
            else ((1280, 720) if resolution == "720p" else (1920, 1080))
        )
    # Crisp cinema xfade cross-dissolves (0.45s max so transitions stay buttery smooth with zero ghosted double-exposure)
    use_fade = len(paths) > 1
    xfade_dur = 0.45 if use_fade else 0.0
    # Fast Single-Pass 4K Upscale: when xfade is active, prep clips & dissolve at 1080p (4x fewer pixels)
    # and upscale ONCE to 4K 3840x2160 at the very end of Phase 2 (~5-6x faster, identical 4K sharpness!).
    fast_single_4k = bool(use_fade and width >= 3840 and not vertical_short)
    work_w, work_h = (1920, 1080) if fast_single_4k else (width, height)
    upscale_sharp = ""
    effects = effect_filters(vfx, work_w, work_h)
    effects_chain = ("," + ",".join(effects)) if effects else ""
    vfx_sig = _hashlib.sha256(
        f"{work_w}x{work_h}:{effects_chain}:{use_fade}:sp_slo={int(is_spiritual and smart_clip_extension)}:v6_fast4k_bt709".encode()
    ).hexdigest()[:10]

    # Silky cinematic slow-motion factor for spiritual clips so motion never feels fast or fatiguing to the eyes
    sp_pts_factor = 1.55 if (is_spiritual and smart_clip_extension) else 1.0

    from musicstudio.cinema_polish import (
        CINEMASCOPE_239_VF,
        UNIFIED_CINEMA_GRADE_VF,
        _translate_lines_to_english,
        build_cinema_subtitles_srt,
        build_english_subtitle_cues,
        build_color_match_vf,
        build_foley_audio_track,
        detect_musical_beat_onsets,
        find_musical_climax_seconds,
        generate_clip_foley_mmaudio,
        render_epic_title_card_png,
        render_epilogue_card_png,
        render_lower_third_png,
        render_webseries_endcard_png,
        sample_clip_color_stats,
        synthesize_dialogue_track,
        synthesize_subbass_booms_wav,
    )

    def _step(key: str, title: str, status: str, detail: str = "", extra: dict | None = None):
        if on_step_update:
            try:
                on_step_update(key, title, status, detail, extra or {})
            except Exception:
                pass

    _step("beat_sync", "Beat-Grid, Pacing & Speed-Ramp Analysis", "running", "Analyzing audio transients, climax crescendo, and shot timing...")
    _is_short_film_fmt = (production_format or "").strip().lower().startswith(("movie_", "webseries_"))
    _is_concert_fmt = (production_format or "").strip().lower() == "concert"
    _is_native_omni_film = bool(_is_short_film_fmt and str(dialogue_audio_mode or "native_omni").strip().lower() == "native_omni")
    if (_is_short_film_fmt or _is_concert_fmt) and use_fade:
        # Short Films, Web Series & Live Concerts: crisp 0.04s broadcast/editorial cuts right on the beat (no slow dreamy dissolves!)
        xfade_dur = 0.04
    base_items = []
    auto_ramp_count = 0
    for i in range(len(paths)):
        s_meta = timeline[i] if i < len(timeline) else {}
        pacing_zone = str(s_meta.get("pacing_zone") or "").strip().lower()
        raw_dur = float(s_meta.get("duration_seconds") or 5.0)
        if _is_native_omni_film and i < len(paths):
            # Native Omni 1.2 Flash Short Films & Web Series: ALWAYS use each clip's actual probed MP4
            # duration at 1.0x real-time speed so dialogue & final punchlines are NEVER chopped off!
            _probed_omni_d = _probe_media_duration(paths[i], raw_dur)
            if _probed_omni_d >= 0.8:
                raw_dur = round(_probed_omni_d, 2)
        has_spoken_dialogue = bool(str(s_meta.get("dialogue_line") or "").strip())
        # Preserve FULL natural clip duration for Short Films / Web Series / Dialogue / Documentaries
        # (NEVER chop 8-9s Omni acting clips to 3-4s or cut actors off mid-sentence!).
        is_chained_action = bool(s_meta.get("chain_to_next"))
        if _is_short_film_fmt or _is_concert_fmt or has_spoken_dialogue or tts_chapter_timings:
            clip_pts = 1.0
        elif pacing_zone == "climax":
            clip_pts = 1.0
            raw_dur = min(raw_dur, 3.0)
        elif pacing_zone == "building":
            clip_pts = 1.0 if is_chained_action else (1.15 if sp_pts_factor > 1.0 else 1.0)
            raw_dur = min(raw_dur, 4.0)
        else:
            clip_pts = 1.0 if is_chained_action else sp_pts_factor
        ext_mode = _clip_extension_mode(s_meta, is_spiritual=is_spiritual, smart_clip_extension=smart_clip_extension)
        if _is_short_film_fmt or _is_concert_fmt:
            ext_mode = "normal"
        # Impact Speed-Ramping ("Baahubali / 300" rush-in -> 0.55x slow-mo clash -> snap-out)
        speed_ramp = "none"
        if enable_speed_ramp and ext_mode == "normal" and not tts_chapter_timings:
            llm_sr = str(s_meta.get("speed_ramp") or "").strip().lower()
            if llm_sr == "impact_slowmo":
                speed_ramp = "impact_slowmo"
                raw_dur = max(raw_dur, 3.2)
            elif (
                not llm_sr
                and pacing_zone == "climax"
                and auto_ramp_count < 3
                and str(s_meta.get("sfx_cue") or "").strip().lower() in {"climax_impact", "sword_clash", "wing_whoosh"}
            ):
                speed_ramp = "impact_slowmo"
                raw_dur = max(raw_dur, 3.2)
                auto_ramp_count += 1
        # Exact TTS Chapter-Lock (1x Real-Time Natural Speed): NEVER slow-stretch human clips into underwater slow-mo!
        # Keep every clip at natural 1.0x speed (max +-6% micro-trim), and if a chapter is longer than one clip,
        # expand it cleanly with $0 multi-angle 1.0x B-Cam cuts (medium punch-in / directional drift) below.
        _tts_chapter_extra_sec = 0.0
        if tts_chapter_timings and not _is_native_omni_film and i < len(tts_chapter_timings):
            ch_dur = float((tts_chapter_timings[i] or {}).get("duration_seconds") or 0.0)
            if ch_dur >= 2.0:
                target_ch = ch_dur + (xfade_dur if (use_fade and i + 1 < len(paths)) else 0.0)
                if target_ch <= raw_dur * 1.06:
                    clip_pts = round(max(0.92, min(1.06, target_ch / max(1.0, raw_dur))), 3)
                    ext_mode = "normal"
                else:
                    clip_pts = 1.0
                    ext_mode = "normal"
                    _tts_chapter_extra_sec = round(target_ch - raw_dur, 2)
        # Honor LLM director's reverse_from_shot (1-based shot number) when reusing an earlier shot's motion clip
        src_path = paths[i]
        rfs = s_meta.get("reverse_from_shot")
        if smart_clip_extension and isinstance(rfs, int) and 1 <= rfs <= len(paths):
            src_path = paths[rfs - 1]
            if ext_mode == "normal":
                ext_mode = "reverse"
        if speed_ramp == "impact_slowmo":
            base_eff_dur = round(raw_dur * (0.30 * 0.80 + 0.42 * 1.82 + 0.28 * 0.91), 2)
        elif ext_mode == "pingpong":
            base_eff_dur = round(raw_dur * 1.92 * (1.40 if clip_pts > 1.0 else 1.0), 2)
        elif ext_mode == "slowmo":
            base_eff_dur = round(raw_dur * (1.65 if clip_pts > 1.0 else 1.333), 2)
        else:
            base_eff_dur = round(raw_dur * clip_pts, 2)
        # Last-frame freeze disabled: keep every motion clip in continuous fluid motion (no frozen frames).
        hold_sec = 0.0
        eff_dur = round(base_eff_dur, 2)
        base_items.append((i, src_path, raw_dur, ext_mode, base_eff_dur, hold_sec, eff_dur, clip_pts, pacing_zone, speed_ramp))
        # Multi-angle 1.0x real-time B-Cam fills for chapters longer than raw_dur (zero slow-motion!)
        if _tts_chapter_extra_sec >= 1.4:
            _rem_ch = _tts_chapter_extra_sec
            _b_toggle = 0
            while _rem_ch >= 1.2:
                _seg_d = round(min(raw_dur, _rem_ch + (xfade_dur if use_fade else 0.0)), 2)
                _b_mode = "bcam_rt" if (_b_toggle % 2 == 0) else "bcam_pan"
                base_items.append((i, src_path, _seg_d, _b_mode, _seg_d, 0.0, _seg_d, 1.0, pacing_zone, "none"))
                _rem_ch -= max(1.0, _seg_d - (xfade_dur if use_fade else 0.0))
                _b_toggle += 1

    # Musical Peak / Beat-Drop Alignment (for Songs): gently nudge pre-climax clip speeds (±12% max)
    # so the first 'climax' shot lands right on the song's biggest musical crescendo!
    if not tts_chapter_timings and not _is_native_omni_film and not _is_concert_fmt and len(base_items) >= 4:
        climax_idx = next((idx_b for idx_b, it in enumerate(base_items) if it[8] == "climax"), None)
        if climax_idx is not None and climax_idx >= 2:
            peak_t = find_musical_climax_seconds(Path(audio), float(duration))
            if peak_t is not None and peak_t > 8.0:
                cur_pre = sum(it[6] for it in base_items[:climax_idx]) - xfade_dur * max(0, climax_idx - 1)
                if cur_pre > 4.0:
                    nudge = max(0.88, min(1.12, peak_t / cur_pre))
                    if abs(nudge - 1.0) > 0.02:
                        for j in range(climax_idx):
                            ii, sp_j, rd_j, em_j, bed_j, hs_j, ed_j, cp_j, pz_j, sr_j = base_items[j]
                            new_cp = round(cp_j * nudge, 3)
                            new_bed = round(bed_j * nudge, 2)
                            base_items[j] = (ii, sp_j, rd_j, em_j, new_bed, hs_j, new_bed, new_cp, pz_j, sr_j)

    # Beat-Grid & Drum-Drop Synchronized Cutting: snap climax & building shot cuts within ±0.42s onto real drum transients!
    beat_snaps_applied = 0
    if enable_beat_sync and not tts_chapter_timings and len(base_items) >= 3:
        beat_onsets = detect_musical_beat_onsets(Path(audio), float(duration))
        if beat_onsets:
            cursor_b = 0.0
            for j in range(len(base_items) - 1):
                ii, sp_j, rd_j, em_j, bed_j, hs_j, ed_j, cp_j, pz_j, sr_j = base_items[j]
                next_pz_b = base_items[j + 1][8]
                step_xf_b = (
                    0.25 if (pz_j == "climax" or next_pz_b == "climax")
                    else (0.45 if (pz_j == "building" or next_pz_b == "building") else xfade_dur)
                ) if use_fade else 0.0
                if em_j == "normal" and sr_j == "none" and pz_j in {"climax", "building"}:
                    proj_cut = cursor_b + ed_j - min(step_xf_b, ed_j * 0.35)
                    nearest = min(beat_onsets, key=lambda b: abs(b - proj_cut))
                    delta = nearest - proj_cut
                    if 0.04 <= abs(delta) <= 0.42:
                        max_raw = float((timeline[ii] if ii < len(timeline) else {}).get("duration_seconds") or 5.0)
                        new_rd = round(max(2.3, min(max_raw, rd_j + delta / max(0.5, cp_j))), 2)
                        new_ed = round(new_rd * cp_j, 2)
                        base_items[j] = (ii, sp_j, new_rd, em_j, new_ed, hs_j, new_ed, cp_j, pz_j, sr_j)
                        ed_j = new_ed
                        beat_snaps_applied += 1
                cursor_b += max(0.3, ed_j - min(step_xf_b, ed_j * 0.35))

    ramp_shots_n = sum(1 for it in base_items if it[9] == "impact_slowmo")
    _step(
        "beat_sync",
        "Beat-Grid, Pacing & Speed-Ramp Analysis",
        "completed",
        f"{len(base_items)} shots planned · {beat_snaps_applied} beat-synced cuts · {ramp_shots_n} impact slow-mo ramps · target {float(duration):.1f}s",
        {"shots": len(base_items), "beat_snaps": beat_snaps_applied, "impact_ramps": ramp_shots_n},
    )

    # Honor non-destructive Director's Cut shot_order (reorder or omit shots cleanly)
    dc = directors_cut if isinstance(directors_cut, dict) else {}
    dc_order = dc.get("shot_order") if isinstance(dc.get("shot_order"), list) else None
    dc_transitions = dc.get("transitions") if isinstance(dc.get("transitions"), dict) else {}
    if dc_order:
        valid_ord = [int(x) for x in dc_order if isinstance(x, int) and 0 <= int(x) < len(base_items)]
        if valid_ord:
            base_items = [base_items[x] for x in valid_ord]

    ordered_items = list(base_items)
    _pf_low = (production_format or "").strip().lower()
    _is_story_no_repeat = bool(
        no_repeat_shots
        or tts_chapter_timings
        or _pf_low in {"spiritual_storytelling", "spiritual_storyboard", "spiritual_miracles", "spiritual_places_by_religion", "spiritual_places_by_country"}
        or _pf_low.startswith(("story_", "movie_", "webseries_", "doc_", "tour_"))
    )
    if _is_story_no_repeat and ordered_items:
        # Story / Narrative Cinema Rule: NEVER repeat or shuffle story shots to pad out a longer BGM track!
        # The chronological story timeline (Shot 1 -> Shot N played ONCE) is the master duration;
        # the background score fades out smoothly at the end of the final story shot.
        _story_total = ordered_items[0][6]
        for _k_s in range(1, len(ordered_items)):
            _prev_pz_s = ordered_items[_k_s - 1][8]
            _next_pz_s = ordered_items[_k_s][8]
            _xf_s = (
                xfade_dur
                if (_is_short_film_fmt or _is_concert_fmt)
                else (
                    0.25 if (_prev_pz_s == "climax" or _next_pz_s == "climax")
                    else (0.45 if (_prev_pz_s == "building" or _next_pz_s == "building") else xfade_dur)
                )
            ) if use_fade else 0.0
            _story_total += max(0.3, ordered_items[_k_s][6] - min(_xf_s, ordered_items[_k_s][6] * 0.35))
        duration = round(max(4.0, _story_total), 2)
    else:
        rng = _random.Random(len(paths) * 131 + int(round(duration)))
        covered = sum(item[6] for item in ordered_items) - xfade_dur * max(0, len(ordered_items) - 1)
        shortfall = float(duration) - covered
        if ordered_items and 0.25 < shortfall <= 2.75:
            # Small crossfade-overlap shortfall: gently extend the final clip's hold so the story
            # finishes on its true closing shot under the epilogue card instead of tacking on a random earlier shot!
            last_it = ordered_items[-1]
            extra_h = round(shortfall + 0.15, 2)
            ordered_items[-1] = (
                last_it[0],
                last_it[1],
                last_it[2],
                last_it[3],
                last_it[4],
                round(last_it[5] + extra_h, 2),
                round(last_it[6] + extra_h, 2),
                last_it[7],
                last_it[8],
                last_it[9],
            )
            covered += extra_h
        pass_num = 0
        if story_order_forward and len(base_items) >= 2 and covered + 0.25 < float(duration):
            # Story-Tied Song Mode (Chronological Forward Expansion):
            # Keep every Act strictly forward in time (NEVER jumping backward after climax/finale),
            # expand each contiguous pacing_zone phase IN PLACE with $0 B-Cam punch-ins / sub-cuts,
            # and reserve the true closing shot (base_items[-1]) strictly ONCE at the very end!
            final_it = base_items[-1]
            body_items = list(base_items[:-1])
            phases: list[list[tuple]] = []
            for it in body_items:
                pz_it = str(it[8] or "building")
                if not phases or str(phases[-1][0][8] or "building") != pz_it:
                    phases.append([it])
                else:
                    phases[-1].append(it)
            phase_weights = [max(1.0, sum(x[6] for x in ph)) for ph in phases]
            total_w = sum(phase_weights) or 1.0
            total_needed = max(0.0, float(duration) - covered)
            new_ordered: list[tuple] = []
            extra_added = 0.0
            for ph_i, ph in enumerate(phases):
                new_ordered.extend(ph)
                ph_quota = total_needed * (phase_weights[ph_i] / total_w)
                if ph_i == len(phases) - 1:
                    ph_quota = max(ph_quota, total_needed - extra_added)
                ph_added = 0.0
                ph_pass = 0
                while ph and ph_added + 0.25 < ph_quota and (covered + extra_added + 0.25) < float(duration):
                    ph_pass += 1
                    for item in ph:
                        i_idx, i_src, i_raw, i_ext, i_base_eff, i_hold, i_eff, i_pts, i_pz, i_sr = item
                        s_m_p = timeline[i_idx] if i_idx < len(timeline) else {}
                        is_drone_p = (s_m_p.get("fal_model") or "") == "local-perspective-drone"
                        if is_drone_p and ph_pass % 2 == 0:
                            v_ext = "reverse"
                            v_eff = round(i_raw * 1.15, 2)
                        elif ph_pass % 2 == 1:
                            v_ext = "bcam_punch"
                            v_eff = round(i_raw * 1.28, 2)
                        elif i_raw >= 6.0:
                            v_ext = "subcut_b"
                            v_eff = round(max(3.2, (i_raw * 0.60) * 1.25), 2)
                        else:
                            v_ext = "bcam_punch"
                            v_eff = round(i_raw * 1.28, 2)
                        v_item = (i_idx, i_src, i_raw, v_ext, v_eff, 0.0, v_eff, 1.0, i_pz, "none")
                        new_ordered.append(v_item)
                        gain = max(0.5, v_eff - xfade_dur)
                        ph_added += gain
                        extra_added += gain
                        if ph_added + 0.25 >= ph_quota or (covered + extra_added + 0.25) >= float(duration):
                            break
            new_ordered.append(final_it)
            ordered_items = new_ordered
            covered += extra_added
        else:
            while base_items and covered + 0.25 < float(duration):
                pass_num += 1
                # Hollywood Balanced Intercutting for long-form songs (e.g. 5-8 min Stotrams):
                # Pass 2 = 1.30x B-Cam punch-in + 0.78x hero slow-mo ($0)
                # Pass 3 = Second-half sub-clip + 1.18x medium framing + 0.80x slow-mo ($0)
                # Pass 4+ = Alternates B-Cam / Sub-cut / Reverse (for drone vistas)
                pool = list(base_items)
                rng.shuffle(pool)
                if len(pool) > 1 and ordered_items and pool[0][0] == ordered_items[-1][0]:
                    pool.append(pool.pop(0))
                for item in pool:
                    i_idx, i_src, i_raw, i_ext, i_base_eff, i_hold, i_eff, i_pts, i_pz, i_sr = item
                    s_m_p = timeline[i_idx] if i_idx < len(timeline) else {}
                    is_drone_p = (s_m_p.get("fal_model") or "") == "local-perspective-drone"
                    if is_drone_p and pass_num % 2 == 0:
                        v_ext = "reverse"
                        v_eff = round(i_raw * 1.15, 2)
                    elif pass_num % 2 == 1:
                        v_ext = "bcam_punch"
                        v_eff = round(i_raw * 1.28, 2)
                    elif i_raw >= 6.0:
                        v_ext = "subcut_b"
                        v_eff = round(max(3.2, (i_raw * 0.60) * 1.25), 2)
                    else:
                        v_ext = "bcam_punch"
                        v_eff = round(i_raw * 1.28, 2)
                    v_item = (i_idx, i_src, i_raw, v_ext, v_eff, 0.0, v_eff, 1.0, i_pz, "none")
                    ordered_items.append(v_item)
                    covered += max(0.5, v_eff - xfade_dur)
                    if covered + 0.25 >= float(duration):
                        break
            # Ensure long-form intercut videos still land cleanly on the true closing shot (base_items[-1]) under the epilogue
            if pass_num > 0 and len(base_items) > 1 and ordered_items and ordered_items[-1][0] != base_items[-1][0]:
                fin = base_items[-1]
                ordered_items[-1] = (fin[0], fin[1], fin[2], "bcam_punch", round(fin[2] * 1.28, 2), 0.0, round(fin[2] * 1.28, 2), 1.0, fin[8], "none")

    work_cache = cache_dir if cache_dir is not None else (output.parent / "4k-cache")
    work_cache.mkdir(parents=True, exist_ok=True)

    # Never burn opening_title_card onto Shot 1 by default — clean cinema frames only!
    # (Short Films & Web Series get a dedicated standalone WGM Studios -> Title Frame before Shot 1.)

    ov_sig = ""
    if overlay_png is not None and Path(overlay_png).exists():
        ov_sig = _hashlib.sha256(Path(overlay_png).read_bytes()).hexdigest()[:8]

    def _encode_single_clip(
        src_path: Path,
        raw_dur: float,
        ext_mode: str,
        base_eff_dur: float,
        hold_sec: float,
        eff_dur: float,
        clip_pts: float,
        dest_ts: Path,
        with_overlay: bool,
        lower_third_png: Path | None = None,
        speed_ramp: str = "none",
        color_match_vf: str = "",
        impact_physics: bool = False,
    ):
        if dest_ts.exists() and dest_ts.stat().st_size > 10000:
            return
        raw_frames = max(12, round(raw_dur * 24))
        hold_chain = f",tpad=stop_mode=clone:stop_duration={hold_sec:.2f}" if hold_sec > 0.05 else ""
        cm_chain = f",{color_match_vf}" if color_match_vf else ""
        impact_chain = ""
        if impact_physics and eff_dur >= 2.0:
            t_hit = round(eff_dur * 0.32, 2)
            t_shk_end = round(t_hit + 0.36, 2)
            t_fl_end = round(t_hit + 0.09, 2)
            impact_chain = (
                f",crop=w='iw*0.95':h='ih*0.95'"
                f":x='(iw-ow)/2+between(t,{t_hit},{t_shk_end})*sin((t-{t_hit})*95)*iw*0.018*(1-(t-{t_hit})/0.36)'"
                f":y='(ih-oh)/2+between(t,{t_hit},{t_shk_end})*cos((t-{t_hit})*115)*ih*0.018*(1-(t-{t_hit})/0.36)'"
                f",scale={work_w}:{work_h}:flags=bicubic,setsar=1"
                f",eq=brightness='0.24*between(t,{t_hit},{t_fl_end})':eval=frame"
            )
        # No per-clip dip-to-black fade: Phase 2 applies true overlapping xfade cross-dissolves!
        fade_chain = f"{cm_chain}{impact_chain}"
        scale_head = (
            f"[0:v]scale={work_w}:{work_h}:force_original_aspect_ratio=increase:flags=lanczos:out_color_matrix=bt709:out_range=tv,"
            f"crop={work_w}:{work_h},setsar=1{upscale_sharp},fps=24,"
            f"trim=end_frame={raw_frames},setpts=PTS-STARTPTS"
        )
        if speed_ramp == "impact_slowmo" and ext_mode == "normal" and raw_frames >= 48:
            f1 = max(10, int(raw_frames * 0.30))
            f2 = max(f1 + 12, int(raw_frames * 0.72))
            motion_vf = (
                f"{scale_head},split=3[sr0][sr1][sr2];"
                f"[sr0]trim=start_frame=0:end_frame={f1},setpts=0.80*(PTS-STARTPTS)[rp0];"
                f"[sr1]trim=start_frame={f1}:end_frame={f2},setpts=1.82*(PTS-STARTPTS)[rp1];"
                f"[sr2]trim=start_frame={f2}:end_frame={raw_frames},setpts=0.91*(PTS-STARTPTS)[rp2];"
                f"[rp0][rp1][rp2]concat=n=3:v=1:a=0,fps=24{hold_chain}{effects_chain}{fade_chain}"
            )
        elif ext_mode == "pingpong":
            rev_end = max(8, raw_frames - 4)
            pp_slo = ",setpts=1.40*PTS,fps=24" if clip_pts > 1.0 else ""
            motion_vf = (
                f"{scale_head},split[fwd][revsrc];"
                f"[revsrc]trim=start_frame=4:end_frame={rev_end},reverse,setpts=PTS-STARTPTS[rev];"
                f"[fwd][rev]concat=n=2:v=1:a=0{pp_slo}{hold_chain}{effects_chain}{fade_chain}"
            )
        elif ext_mode == "slowmo":
            eff_frames = max(12, round(base_eff_dur * 24))
            slo_mult = 1.65 if clip_pts > 1.0 else 1.333
            motion_vf = (
                f"{scale_head},setpts={slo_mult:.3f}*PTS,fps=24,trim=end_frame={eff_frames},setpts=PTS-STARTPTS"
                f"{hold_chain}{effects_chain}{fade_chain}"
            )
        elif ext_mode == "bcam_rt":
            # Pure 1.0x Real-Time Documentary B-Cam: natural 1.24x medium/close-up punch-in at 1.0x speed (zero slow-mo)
            motion_vf = (
                f"{scale_head},crop=w=iw/1.24:h=ih/1.24:x=(iw-ow)*0.48:y=(ih-oh)*0.36,"
                f"scale={work_w}:{work_h}:flags=lanczos,setsar=1,fps=24"
                f"{hold_chain}{effects_chain}{fade_chain}"
            )
        elif ext_mode == "bcam_pan":
            # Pure 1.0x Real-Time Documentary B-Cam Angle 2: subtle 1.18x right-weighted framing drift at 1.0x speed
            motion_vf = (
                f"{scale_head},crop=w=iw/1.18:h=ih/1.18:x='(iw-ow)*(0.30+0.40*min(1,t/{max(1.0, raw_dur):.2f}))':y=(ih-oh)*0.42,"
                f"scale={work_w}:{work_h}:flags=lanczos,setsar=1,fps=24"
                f"{hold_chain}{effects_chain}{fade_chain}"
            )
        elif ext_mode == "bcam_punch":
            # Hollywood $0 Virtual B-Cam: 1.30x center/upper-weighted punch-in + silky 0.78x hero slow-motion
            motion_vf = (
                f"{scale_head},crop=w=iw/1.30:h=ih/1.30:x=(iw-ow)/2:y=(ih-oh)*0.40,"
                f"scale={work_w}:{work_h}:flags=lanczos,setsar=1,setpts=1.28*PTS,fps=24"
                f"{hold_chain}{effects_chain}{fade_chain}"
            )
        elif ext_mode == "subcut_b":
            # Hollywood $0 Sub-Clip Intercut: start 40% into long clip + 1.18x medium framing + 0.80x slow-mo
            sub_start = max(0, int(raw_frames * 0.40))
            motion_vf = (
                f"{scale_head},trim=start_frame={sub_start}:end_frame={raw_frames},setpts=PTS-STARTPTS,"
                f"crop=w=iw/1.18:h=ih/1.18:x=(iw-ow)/2:y=(ih-oh)*0.42,"
                f"scale={work_w}:{work_h}:flags=lanczos,setsar=1,setpts=1.25*PTS,fps=24"
                f"{hold_chain}{effects_chain}{fade_chain}"
            )
        elif ext_mode == "reverse":
            rev_end = max(8, raw_frames - 2)
            rev_slo = f",setpts={clip_pts:.3f}*PTS,fps=24" if clip_pts > 1.0 else ""
            motion_vf = (
                f"{scale_head},trim=start_frame=2:end_frame={rev_end},reverse,setpts=PTS-STARTPTS{rev_slo}"
                f"{hold_chain}{effects_chain}{fade_chain}"
            )
        else:
            norm_slo = f",setpts={clip_pts:.3f}*PTS,fps=24" if clip_pts > 1.0 else ""
            motion_vf = f"{scale_head}{norm_slo}{hold_chain}{effects_chain}{fade_chain}"
        cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
        if loop:
            cmd += ["-stream_loop", "-1"]
        cmd += ["-i", str(src_path)]
        if with_overlay and overlay_png is not None:
            cmd += ["-loop", "1", "-i", str(overlay_png)]
            ov_end = min(eff_dur, 4.4)
            fc = (
                f"{motion_vf}[g];"
                f"[1:v]scale={work_w}:{work_h},format=rgba,"
                f"fade=t=in:st=0.4:d=0.6:alpha=1,fade=t=out:st={max(1.2, ov_end - 0.7):.2f}:d=0.7:alpha=1[ov];"
                f"[g][ov]overlay=0:0:shortest=1:enable='between(t,0.35,{ov_end:.2f})',format=yuv420p[v]"
            )
        elif lower_third_png is not None and lower_third_png.exists():
            cmd += ["-loop", "1", "-i", str(lower_third_png)]
            fc = (
                f"{motion_vf}[g];"
                f"[1:v]scale={work_w}:{work_h}[lt];"
                f"[g][lt]overlay=0:0:shortest=1:enable='between(t,0.5,{min(eff_dur - 0.3, 4.3):.2f})',format=yuv420p[v]"
            )
        else:
            fc = f"{motion_vf},format=yuv420p[v]"
        tmp_ts = dest_ts.with_suffix(".tmp.ts")
        cmd += [
            "-filter_complex",
            fc,
            "-map",
            "[v]",
            "-an",
            "-c:v",
            "libx264",
            "-preset",
            "veryfast",
            "-crf",
            "15",
            "-pix_fmt",
            "yuv420p",
            "-color_range",
            "tv",
            "-colorspace",
            "bt709",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-threads",
            "0",
            "-g",
            "24",
            "-bsf:v",
            "h264_mp4toannexb",
            "-f",
            "mpegts",
            str(tmp_ts),
        ]
        subprocess.run(cmd, check=True, capture_output=True, timeout=1800)
        _os.replace(tmp_ts, dest_ts)

    # Phase 1: Upscale & checkpoint each unique clip (and Hollywood B-Cam / sub-cut variant) once
    unique_ts: dict[tuple[int, int, str], Path] = {}
    unique_hashes: dict[int, str] = {}
    first_clip_overlay_ts: Path | None = None
    unique_specs = list(dict.fromkeys((it[0], int(round(it[5] * 10)), it[3]) for it in ordered_items))
    spec_map = {(it[0], int(round(it[5] * 10)), it[3]): it for it in ordered_items}
    total_unique = len(unique_specs)
    cached_hits = 0
    # Sample scene-anchor color stats from Shot 0 once for seamless shot-to-shot exposure/white-balance matching
    anchor_color_stats = sample_clip_color_stats(paths[0]) if (enable_color_match and paths) else None
    _step("clip_prep", f"Clip Prep, Speed-Ramping & Cache (0/{total_unique})", "running", f"Preparing {total_unique} unique clips in parallel (3 workers, reusing cached clips)...")
    # Pre-compute specs & lower-third PNGs sequentially (fast, <0.2s), then encode clips in parallel (3x faster!)
    prep_tasks: list[dict] = []
    for key_spec in unique_specs:
        idx, hold_tag, _ext_k = key_spec
        _, src_path, raw_dur, ext_mode, base_eff_dur, hold_sec, eff_dur, clip_pts, pacing_zone, speed_ramp = spec_map[key_spec]
        src_hash = _hashlib.sha256(src_path.read_bytes()).hexdigest()[:12]
        unique_hashes[idx] = src_hash
        dur_tag = int(round(raw_dur * 100))
        pts_tag = int(round(clip_pts * 100))
        sr_tag = f"-sr_{speed_ramp}" if speed_ramp != "none" else ""
        s_meta_lt = timeline[idx] if idx < len(timeline) else {}
        is_impact_clip = bool(
            enable_impact_physics
            and (
                speed_ramp == "impact_slowmo"
                or (pacing_zone == "climax" and str(s_meta_lt.get("sfx_cue") or "").strip().lower() in {"climax_impact", "sword_clash"})
            )
        )
        imp_tag = "-imp1" if is_impact_clip else ""
        cm_vf = ""
        if enable_color_match and anchor_color_stats and idx > 0:
            cm_vf = build_color_match_vf(sample_clip_color_stats(src_path), anchor_color_stats)
        cm_tag = ("-cm" + _hashlib.sha256(cm_vf.encode()).hexdigest()[:5]) if cm_vf else ""
        # Never burn lower-third chapter labels onto shots by default unless explicitly requested
        # OR the LLM screenplay explicitly marked this shot with burn_on_screen=True.
        _llm_burn_shot = bool(s_meta_lt.get("burn_on_screen"))
        _enable_lbls = bool(show_chapter_labels or _llm_burn_shot)
        ch_lbl = str(s_meta_lt.get("chapter_label") or "").strip() if _enable_lbls else ""
        fact_txt = str(s_meta_lt.get("fact_callout") or "").strip() if _enable_lbls else ""
        lt_png: Path | None = None
        lt_tag = ""
        if ch_lbl or fact_txt:
            rk_badge = ""
            disp_lbl = ch_lbl
            if ch_lbl.startswith("#") and ("·" in ch_lbl or "-" in ch_lbl):
                sep = "·" if "·" in ch_lbl else "-"
                parts_rk = ch_lbl.split(sep, 1)
                rk_badge = parts_rk[0].strip()
                disp_lbl = parts_rk[1].strip() or ch_lbl
            lt_tag = "-" + _hashlib.sha256((ch_lbl + "|" + fact_txt).encode()).hexdigest()[:6]
            lt_png = render_lower_third_png(
                work_w, work_h, disp_lbl, work_cache / f"lt-{idx}{lt_tag}.png", rank_badge=rk_badge, fact_callout=fact_txt
            )
        dest = work_cache / f"clip-{idx}-{src_hash}-{dur_tag}-{ext_mode}-p{pts_tag}-h{hold_tag}{sr_tag}{imp_tag}{cm_tag}{lt_tag}-{vfx_sig}.ts"
        was_cached = dest.exists() and dest.stat().st_size > 10000
        if was_cached:
            cached_hits += 1
        ov_dest = None
        if idx == 0 and ov_sig and first_clip_overlay_ts is None:
            ov_dest = work_cache / f"clip-0-ov-{src_hash}-{dur_tag}-{ext_mode}-p{pts_tag}-h{hold_tag}{sr_tag}{imp_tag}{cm_tag}-{vfx_sig}-{ov_sig}.ts"
            first_clip_overlay_ts = ov_dest
        unique_ts[key_spec] = dest
        prep_tasks.append(
            {
                "idx": idx,
                "src_path": src_path,
                "raw_dur": raw_dur,
                "ext_mode": ext_mode,
                "base_eff_dur": base_eff_dur,
                "hold_sec": hold_sec,
                "eff_dur": eff_dur,
                "clip_pts": clip_pts,
                "dest": dest,
                "ov_dest": ov_dest,
                "lt_png": lt_png,
                "speed_ramp": speed_ramp,
                "cm_vf": cm_vf,
                "is_impact_clip": is_impact_clip,
                "was_cached": was_cached,
            }
        )

    def _run_prep_task(t_cfg: dict) -> tuple[int, bool, bool, float]:
        _encode_single_clip(
            t_cfg["src_path"], t_cfg["raw_dur"], t_cfg["ext_mode"], t_cfg["base_eff_dur"],
            t_cfg["hold_sec"], t_cfg["eff_dur"], t_cfg["clip_pts"], t_cfg["dest"],
            with_overlay=False, lower_third_png=t_cfg["lt_png"], speed_ramp=t_cfg["speed_ramp"],
            color_match_vf=t_cfg["cm_vf"], impact_physics=t_cfg["is_impact_clip"],
        )
        if t_cfg["ov_dest"] is not None:
            _encode_single_clip(
                t_cfg["src_path"], t_cfg["raw_dur"], t_cfg["ext_mode"], t_cfg["base_eff_dur"],
                t_cfg["hold_sec"], t_cfg["eff_dur"], t_cfg["clip_pts"], t_cfg["ov_dest"],
                with_overlay=True, speed_ramp=t_cfg["speed_ramp"], color_match_vf=t_cfg["cm_vf"],
                impact_physics=t_cfg["is_impact_clip"],
            )
        return t_cfg["idx"], t_cfg["was_cached"], t_cfg["is_impact_clip"], t_cfg["eff_dur"]

    from concurrent.futures import as_completed as _as_prep_done

    completed_prep = 0
    with _FoleyPool(max_workers=min(3, max(1, total_unique))) as _prep_pool:
        prep_futs = [_prep_pool.submit(_run_prep_task, t_cfg) for t_cfg in prep_tasks]
        for fut in _as_prep_done(prep_futs):
            _p_idx, _p_cached, _p_imp, _p_eff = fut.result()
            completed_prep += 1
            _step(
                "clip_prep",
                f"Clip Prep, Speed-Ramping & Cache ({completed_prep}/{total_unique})",
                "running",
                f"Shot {_p_idx + 1}/{len(paths)} ready ({'cache hit' if _p_cached else ('impact-fx' if _p_imp else 'encoded')} · {_p_eff:.1f}s · parallel x3)",
                {"completed_clips": completed_prep, "total_clips": total_unique, "cache_hits": cached_hits},
            )
            if on_clip_progress:
                on_clip_progress(completed_prep, total_unique)
            if check_cancelled:
                check_cancelled()
    _step(
        "clip_prep",
        f"Clip Prep, Speed-Ramping & Cache ({total_unique}/{total_unique})",
        "completed",
        f"All {total_unique} clips ready ({cached_hits} reused from cache, {total_unique - cached_hits} newly prepped in parallel)",
        {"completed_clips": total_unique, "total_clips": total_unique, "cache_hits": cached_hits},
    )

    if check_cancelled:
        check_cancelled()

    # Phase 2: Dynamic pacing xfade cross-dissolves + AI MMAudio Foley / procedural SFX mix + 320 kbps AAC master mux
    ordered_ts: list[tuple[Path, float, int, str]] = []
    probed_durs: dict[Path, float] = {}
    for pos, (idx, _, _, ext_m_p, _, hold_sec, eff_dur, _, pacing_zone, _) in enumerate(ordered_items):
        key_spec = (idx, int(round(hold_sec * 10)), ext_m_p)
        ts_path = first_clip_overlay_ts if (pos == 0 and first_clip_overlay_ts is not None) else unique_ts[key_spec]
        if ts_path not in probed_durs:
            probed_durs[ts_path] = _probe_media_duration(ts_path, eff_dur)
        ordered_ts.append((ts_path, probed_durs[ts_path], idx, "slow_burn" if _is_short_film_fmt else pacing_zone))

    # Frame-Synced AI Foley (fal-ai/mmaudio-v2, cached per clip hash) with automatic fallback to procedural cinema SFX
    sfx_stem_path: Path | None = None
    sfx_mix_weight = 0.22
    _step("ai_foley", "AI Foley & Cinema SFX Audio Stem", "running", "Building frame-synced foley & impact SFX stem...")
    if enable_ai_foley and fal_key and fal_media_hosts:
        try:
            foley_jobs: dict[int, tuple[Path, str, float, Path]] = {}
            for idx_u in sorted(set(it[2] for it in ordered_ts)):
                s_m = timeline[idx_u] if idx_u < len(timeline) else {}
                if (s_m.get("fal_model") or "") == "local-perspective-drone":
                    continue
                fp_txt = str(s_m.get("foley_audio_prompt") or "").strip()
                if not fp_txt:
                    cue_fb = str(s_m.get("sfx_cue") or "").strip().lower()
                    vfx_fb = str(s_m.get("vfx_elements") or "").strip()[:120]
                    chor_fb = str(s_m.get("choreography") or s_m.get("video_prompt") or s_m.get("image_prompt") or "").strip()[:140]
                    if cue_fb and cue_fb != "none":
                        fp_txt = f"realistic cinema sound effects, {cue_fb.replace('_', ' ')}, {vfx_fb or chor_fb}"
                    elif vfx_fb or chor_fb:
                        fp_txt = f"realistic cinema foley and natural ambient sound effects matching scene: {vfx_fb or chor_fb}"
                    else:
                        fp_txt = "realistic cinema ambient foley and subtle natural environmental sound effects"
                if fp_txt and idx_u < len(paths):
                    sh_u = unique_hashes.get(idx_u, f"u{idx_u}")
                    foley_wav = work_cache / f"foley-{idx_u}-{sh_u}.wav"
                    clip_d_u = float(s_m.get("duration_seconds") or 5.0)
                    foley_jobs[idx_u] = (paths[idx_u], fp_txt, clip_d_u, foley_wav)
            if foley_jobs:
                _step("ai_foley", "AI Foley & Cinema SFX Audio Stem", "running", f"Synthesizing MMAudio frame-synced foley for {len(foley_jobs)} clips (cached per clip)...")
                foley_ready: dict[int, Path] = {}
                with _FoleyPool(max_workers=4) as _fp:
                    fut_map = {
                        _fp.submit(
                            generate_clip_foley_mmaudio,
                            fal_key,
                            c_p,
                            c_pr,
                            c_d,
                            c_out,
                            fal_media_hosts,
                        ): idx_u
                        for idx_u, (c_p, c_pr, c_d, c_out) in foley_jobs.items()
                    }
                    for fut, idx_u in fut_map.items():
                        res_w = fut.result()
                        if res_w is not None:
                            foley_ready[idx_u] = res_w
                if foley_ready:
                    foley_events: list[tuple[float, float, Path]] = []
                    cursor_f = 0.0
                    for pos, (_, c_dur, c_idx, c_pz) in enumerate(ordered_ts):
                        if c_idx in foley_ready:
                            foley_events.append((cursor_f, c_dur, foley_ready[c_idx]))
                        if pos + 1 < len(ordered_ts):
                            next_pz = ordered_ts[pos + 1][3]
                            step_xf = (
                                0.25 if (c_pz == "climax" or next_pz == "climax")
                                else (0.45 if (c_pz == "building" or next_pz == "building") else xfade_dur)
                            ) if use_fade else 0.0
                            cursor_f += max(0.3, c_dur - min(step_xf, c_dur * 0.35))
                    sfx_stem_path = build_foley_audio_track(
                        foley_events, float(duration), output.parent / "foley-stem.wav"
                    )
                    if sfx_stem_path is not None:
                        sfx_mix_weight = 0.38
                        _step("ai_foley", "AI Foley & Cinema SFX Audio Stem", "completed", f"MMAudio frame-synced foley ready for {len(foley_ready)}/{len(foley_jobs)} clips (mixed at -8 dB under score)")
        except Exception:
            sfx_stem_path = None

    # Fallback: Synthesize subtle procedural cinema SFX stem aligned to exact clip timestamps
    if sfx_stem_path is None:
        try:
            from musicstudio.cinematic_sfx import synthesize_cinematic_sfx_stem

            cue_events: list[tuple[float, float, str]] = []
            cursor_t = 0.0
            for pos, (_, c_dur, c_idx, c_pz) in enumerate(ordered_ts):
                s_meta = timeline[c_idx] if c_idx < len(timeline) else {}
                cue = str(s_meta.get("sfx_cue") or "none").strip().lower()
                if cue and cue != "none":
                    cue_events.append((cursor_t, c_dur, cue))
                if pos + 1 < len(ordered_ts):
                    next_pz = ordered_ts[pos + 1][3]
                    step_xf = (
                        0.25 if (c_pz == "climax" or next_pz == "climax")
                        else (0.45 if (c_pz == "building" or next_pz == "building") else xfade_dur)
                    ) if use_fade else 0.0
                    cursor_t += max(0.3, c_dur - min(step_xf, c_dur * 0.35))
            if cue_events:
                sfx_stem_path = synthesize_cinematic_sfx_stem(
                    cue_events, float(duration), output.parent / "sfx-stem.wav"
                )
            _step(
                "ai_foley",
                "AI Foley & Cinema SFX Audio Stem",
                "completed",
                f"Procedural cinema SFX stem ready ({len(cue_events)} cues)" if sfx_stem_path else "Pure music master (no extra SFX cues)",
            )
        except Exception:
            sfx_stem_path = None
            _step("ai_foley", "AI Foley & Cinema SFX Audio Stem", "completed", "Pure music master")

    # Multi-character spoken dialogue synthesis + 40Hz sub-bass impact booms + YouTube/Cinema SRT subtitles
    dialogue_stem_path: Path | None = None
    subbass_stem_path: Path | None = None
    generated_srt_path: Path | None = None
    try:
        dlg_events: list[tuple[float, float, str, str]] = []
        sub_cues: list[tuple[float, float, str]] = []
        impact_hits: list[float] = []
        cursor_d = 0.0
        for pos, (_, c_dur, c_idx, c_pz) in enumerate(ordered_ts):
            s_m_d = timeline[c_idx] if c_idx < len(timeline) else {}
            d_line = str(s_m_d.get("dialogue_line") or "").strip()
            d_spk = str(s_m_d.get("dialogue_speaker") or "").strip()
            ch_sub = str(s_m_d.get("chapter_label") or "").strip()
            if d_line:
                dlg_events.append((cursor_d, c_dur, d_spk or "Narrator", d_line))
                sub_cues.append((cursor_d + 0.2, cursor_d + max(1.4, c_dur - 0.35), f"{d_spk}: {d_line}" if d_spk else d_line))
            elif ch_sub:
                sub_cues.append((cursor_d + 0.3, cursor_d + max(1.4, min(3.8, c_dur - 0.4)), ch_sub))
            if enable_impact_physics and (
                str(s_m_d.get("speed_ramp") or "").strip().lower() == "impact_slowmo"
                or (c_pz == "climax" and str(s_m_d.get("sfx_cue") or "").strip().lower() in {"climax_impact", "sword_clash"})
            ):
                impact_hits.append(round(cursor_d + c_dur * 0.32, 2))
            if pos + 1 < len(ordered_ts):
                next_pz = ordered_ts[pos + 1][3]
                step_xf = (
                    0.25 if (c_pz == "climax" or next_pz == "climax")
                    else (0.45 if (c_pz == "building" or next_pz == "building") else xfade_dur)
                ) if use_fade else 0.0
                cursor_d += max(0.3, c_dur - min(step_xf, c_dur * 0.35))
        # For Short Films & Web Series in 'native_omni' mode, extract Omni 1.2 Flash's native actor dialogue & lip-sync audio
        # directly from the raw clips at each shot's exact timeline timestamp!
        _use_native_omni_audio = (
            str(dialogue_audio_mode or "native_omni").strip().lower() == "native_omni"
            and (production_format or "").startswith(("movie_", "webseries_"))
        )
        if _use_native_omni_audio:
            _omni_parts: list[tuple[float, float, Path]] = []
            _cur_oa = 0.0
            for pos_a, (_, c_dur_a, c_idx_a, c_pz_a) in enumerate(ordered_ts):
                if c_idx_a < len(paths):
                    raw_p_a = Path(paths[c_idx_a])
                    if raw_p_a.exists():
                        try:
                            _has_a = subprocess.check_output(
                                ["ffprobe", "-v", "error", "-select_streams", "a:0", "-show_entries", "stream=codec_type", "-of", "csv=p=0", str(raw_p_a)],
                                text=True,
                                timeout=10,
                            ).strip()
                            if _has_a:
                                _omni_parts.append((_cur_oa, c_dur_a, raw_p_a))
                        except Exception:
                            pass
                if pos_a + 1 < len(ordered_ts):
                    _next_pz_a = ordered_ts[pos_a + 1][3]
                    _sxf_a = (
                        xfade_dur
                        if (_is_short_film_fmt or _is_concert_fmt)
                        else (
                            0.25 if (c_pz_a == "climax" or _next_pz_a == "climax")
                            else (0.45 if (c_pz_a == "building" or _next_pz_a == "building") else xfade_dur)
                        )
                    ) if use_fade else 0.0
                    _cur_oa += max(0.3, c_dur_a - min(_sxf_a, c_dur_a * 0.35))
            if _omni_parts:
                try:
                    _oa_out = output.parent / "native-omni-dialogue.wav"
                    _oa_cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
                    _oa_cmd += ["-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo:d={max(2.0, float(duration)):.3f}"]
                    _oa_f = []
                    _oa_lbls = ["[0:a]"]
                    for k_oa, (st_oa, dur_oa, p_oa) in enumerate(_omni_parts, start=1):
                        _oa_cmd += ["-i", str(p_oa)]
                        # Smooth Cinema J-Cut / L-Cut Equal-Power Audio Overlap:
                        # Let each shot's audio crossfade smoothly (~0.35s qsin curve) across cuts so room tone
                        # and voices never drop to dead silence or cut off abruptly between shots!
                        _j_pre = 0.14 if k_oa > 1 else 0.0
                        _l_tail = 0.28 if k_oa < len(_omni_parts) else 0.0
                        _trim_d = dur_oa + _l_tail
                        _ms_oa = int(round(max(0.0, st_oa - _j_pre) * 1000))
                        _fi_d = 0.30 if k_oa > 1 else 0.18
                        _fo_d = 0.42 if k_oa < len(_omni_parts) else 0.85
                        _fo_oa = max(0.25, _trim_d - _fo_d)
                        _oa_f.append(
                            f"[{k_oa}:a]atrim=0:{_trim_d:.3f},asetpts=PTS-STARTPTS,"
                            f"aresample=48000,aformat=channel_layouts=stereo,"
                            f"afade=t=in:st=0:d={_fi_d:.2f}:curve=qsin,"
                            f"afade=t=out:st={_fo_oa:.3f}:d={_fo_d:.2f}:curve=qsin,"
                            f"adelay={_ms_oa}|{_ms_oa}[oa{k_oa}]"
                        )
                        _oa_lbls.append(f"[oa{k_oa}]")
                    # Add a subtle continuous warm cinema room-tone bed (-34 dB) underneath so cuts NEVER hit digital silence
                    _oa_f.append(
                        f"anoisesrc=color=pink:r=48000:d={max(2.0, float(duration)):.3f}:a=0.008,"
                        f"lowpass=f=420,highpass=f=60,aformat=channel_layouts=stereo,"
                        f"afade=t=in:st=0:d=0.6,afade=t=out:st={max(0.5, float(duration) - 1.4):.3f}:d=1.4[roombed]"
                    )
                    _oa_lbls.append("[roombed]")
                    _oa_f.append(
                        f"{''.join(_oa_lbls)}amix=inputs={len(_oa_lbls)}:duration=first:normalize=0,loudnorm=I=-15:TP=-1.5:LRA=11[aout]"
                    )
                    _oa_cmd += ["-filter_complex", ";".join(_oa_f), "-map", "[aout]", "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(_oa_out)]
                    subprocess.run(_oa_cmd, check=True, capture_output=True, timeout=180)
                    if _oa_out.exists() and _oa_out.stat().st_size > 4096:
                        dialogue_stem_path = _oa_out
                except Exception:
                    dialogue_stem_path = None
        if dialogue_stem_path is None and dlg_events:
            dialogue_stem_path = synthesize_dialogue_track(
                dlg_events, dialogue_characters, dialogue_language, float(duration), output.parent / "dialogue-stem.wav",
                character_voices=character_voices,
            )
        if impact_hits:
            subbass_stem_path = synthesize_subbass_booms_wav(
                impact_hits, float(duration), output.parent / "subbass-stem.wav"
            )
        # Build clean English subtitles.srt sidecar (toggleable CC in YouTube; NOT burned into video by default!).
        # For Short Films / Web Series with actor dialogue, translate the per-shot actor dialogue cues
        # synced to each shot's real timeline timestamp (NOT unused documentary narrator text!).
        if _is_short_film_fmt and sub_cues:
            _raw_dlg_txts = [c[2] for c in sub_cues]
            _en_dlg_txts = _translate_lines_to_english(_raw_dlg_txts, dialogue_language)
            final_sub_cues = [(c[0], c[1], en_t) for c, en_t in zip(sub_cues, _en_dlg_txts)]
        else:
            en_script_cues = build_english_subtitle_cues(
                script_text=script_text,
                language=dialogue_language,
                total_duration=float(duration),
                tts_chapter_timings=tts_chapter_timings,
            )
            final_sub_cues = en_script_cues if en_script_cues else sub_cues
        if final_sub_cues:
            srt_dest = subtitles_out_path if subtitles_out_path is not None else (output.parent / "subtitles.srt")
            generated_srt_path = build_cinema_subtitles_srt(final_sub_cues, srt_dest)
    except Exception:
        dialogue_stem_path = None

    if use_fade and len(ordered_ts) > 1:
        # Memory-safe Chunked xfade Assembly: process at most 6 clips per FFmpeg filtergraph (~500 MB peak RAM,
        # zero SIGKILL/OOM even on 40+ segment 4K timelines!) then stream-copy concat with mixed audio in ~2s!
        import time as _time_p2

        _p2_start = _time_p2.monotonic()
        scope_vf = f",{CINEMASCOPE_239_VF}" if cinemascope_239 else ""
        # Organic ARRI Alexa Film Finish for Short Films / Web Series & Live Concerts:
        # skip heavy double-unsharp/grain halos (Concerts already have 5-Act grading in Post-Processing!)
        # so skin tones, faces, natural highlights, and shallow bokeh stay crystal-clear in 4K!
        if _is_short_film_fmt or _is_concert_fmt:
            final_scale = (
                f"{scope_vf},scale={width}:{height}:flags=lanczos:in_color_matrix=bt709:out_color_matrix=bt709:out_range=tv"
                if fast_single_4k
                else f"{scope_vf},scale=in_color_matrix=bt709:out_color_matrix=bt709:out_range=tv"
            )
        else:
            final_scale = (
                f",{UNIFIED_CINEMA_GRADE_VF}{scope_vf},scale={width}:{height}:flags=lanczos:in_color_matrix=bt709:out_color_matrix=bt709:out_range=tv,unsharp=5:5:0.45:3:3:0.0"
                if fast_single_4k
                else f",{UNIFIED_CINEMA_GRADE_VF}{scope_vf},scale=in_color_matrix=bt709:out_color_matrix=bt709:out_range=tv"
            )
        # Never burn EPILOGUE or endcards onto the final shot by default (keep every cinema frame clean
        # unless the LLM screenplay explicitly sets burn_on_screen=True on the closing shot).
        endcard_png: Path | None = None
        _last_shot_meta = timeline[-1] if timeline else {}
        if bool(_last_shot_meta.get("burn_on_screen")) and closing_epilogue_line:
            endcard_png = render_epilogue_card_png(work_w, work_h, closing_epilogue_line, work_cache / "epic-epilogue.png")

        chunk_size = 4
        chunks: list[tuple[int, list[tuple[Path, float, int, str]]]] = []
        for c_start in range(0, len(ordered_ts), chunk_size):
            chunks.append((c_start, ordered_ts[c_start : c_start + chunk_size]))

        _step(
            "stitch_4k",
            f"Transitions, 70mm Film Grade & 4K Encode (0/{len(chunks)} chunks)",
            "running",
            f"Stitching {len(ordered_ts)} segments in {len(chunks)} parallel chunks (x2 workers · {width}x{height} 4K)...",
            {"segments": len(ordered_ts), "chunks": len(chunks), "resolution": f"{width}x{height}"},
        )

        import threading as _thr_p2
        from concurrent.futures import as_completed as _as_ch_done

        chunk_ts_paths: list[Path | None] = [None] * len(chunks)
        chunk_progress_sec: dict[int, float] = {}
        chunk_specs: list[dict] = []
        cached_chunks_hit = 0
        for ch_idx, (c_start, ch_items) in enumerate(chunks):
            is_first_chunk = ch_idx == 0
            is_last_chunk = ch_idx == len(chunks) - 1
            ch_cmd = ["ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y"]
            for ts_path, _, _, _ in ch_items:
                ch_cmd += ["-i", str(ts_path)]
            ch_ec_idx = None
            ec_sig = ""
            if is_last_chunk and endcard_png is not None and endcard_png.exists():
                ch_ec_idx = len(ch_items)
                ch_cmd += ["-loop", "1", "-i", str(endcard_png)]
                ec_sig = _hashlib.sha256(endcard_png.read_bytes()).hexdigest()[:8]

            ch_filters = [
                f"[{k}:v]setpts=PTS-STARTPTS,fps=24[v{k}]"
                for k in range(len(ch_items))
            ]
            prev_label = "v0"
            ch_end = ch_items[0][1]
            _use_pure_concat_chunk = bool(
                _is_short_film_fmt
                and len(ch_items) > 1
                and not any(
                    str(dc_transitions.get(str(c_start + kk - 1)) or "").strip().lower() in {"fade", "fadeblack", "flash_white"}
                    for kk in range(1, len(ch_items))
                )
            )
            if _use_pure_concat_chunk:
                _cat_in = "".join(f"[v{kk}]" for kk in range(len(ch_items)))
                ch_filters.append(f"{_cat_in}concat=n={len(ch_items)}:v=1:a=0[vcat]")
                prev_label = "vcat"
                ch_end = sum(it_c[1] for it_c in ch_items)
            else:
                for k in range(1, len(ch_items)):
                    next_dur = ch_items[k][1]
                    prev_pz = ch_items[k - 1][3]
                    next_pz = ch_items[k][3]
                    global_cut_idx = c_start + k - 1
                    cut_style = str(dc_transitions.get(str(global_cut_idx)) or ("hard_cut" if _is_short_film_fmt else "auto")).strip().lower()
                    if cut_style == "hard_cut":
                        target_xf = 0.04
                        xf_name = "fade"
                    elif cut_style == "fadeblack":
                        target_xf = 0.55
                        xf_name = "fadeblack"
                    elif cut_style == "flash_white":
                        target_xf = 0.22
                        xf_name = "fadewhite"
                    elif cut_style == "fade":
                        target_xf = 0.85
                        xf_name = "fade"
                    else:
                        if _is_concert_fmt:
                            _next_sec_low = str((timeline[ordered_ts[k][2]] if (0 <= ordered_ts[k][2] < len(timeline) and isinstance(timeline[ordered_ts[k][2]], dict)) else {}).get("section") or "").lower()
                            _is_blinder_drop = any(kw in _next_sec_low for kw in ("drop", "confetti", "climax", "explos", "burst", "finale"))
                            if _is_blinder_drop:
                                # Crisp 2-frame stage blinder optical flash right on major chorus drop / confetti cut!
                                target_xf = 0.09
                                xf_name = "fadewhite"
                            else:
                                target_xf = xfade_dur
                                xf_name = "fade"
                        elif _is_short_film_fmt:
                            target_xf = xfade_dur
                            xf_name = "fade"
                        else:
                            target_xf = (
                                0.25 if (prev_pz == "climax" or next_pz == "climax")
                                else (0.45 if (prev_pz == "building" or next_pz == "building") else xfade_dur)
                            )
                            xf_name = "fade"
                    d_xf = round(min(target_xf, max(0.04, ch_end * 0.35), max(0.04, next_dur * 0.35)), 3)
                    offset = round(max(0.0, ch_end - d_xf), 3)
                    out_label = f"xf{k}"
                    ch_filters.append(
                        f"[{prev_label}][v{k}]xfade=transition={xf_name}:duration={d_xf:.3f}:offset={offset:.3f}[{out_label}]"
                    )
                    prev_label = out_label
                    ch_end = offset + next_dur

            if ch_ec_idx is not None:
                ec_st = round(max(0.5, ch_end - 4.2), 3)
                ch_filters.append(
                    f"[{ch_ec_idx}:v]format=rgba,fade=t=in:st={ec_st:.3f}:d=0.7:alpha=1[ecfade];"
                    f"[{prev_label}][ecfade]overlay=0:0:shortest=1:enable='gte(t,{ec_st:.3f})'[vec]"
                )
                prev_label = "vec"

            fade_parts = []
            if is_first_chunk and not _is_short_film_fmt:
                fade_parts.append("fade=t=in:st=0:d=0.35" if _is_concert_fmt else "fade=t=in:st=0:d=0.8")
            # Live Concert Broadcast Lower-Third Overlay (2.8s–8.0s, $0): translucent dark pill + gold bar + Song Title · LIVE IN CONCERT
            if is_first_chunk and _is_concert_fmt and opening_title_card and ch_end >= 5.5:
                _lt_title = (
                    str(opening_title_card)
                    .replace("\\", "")
                    .replace("'", "")
                    .replace(":", " -")
                    .replace("%", "")
                    .strip()[:44]
                )
                if _lt_title:
                    _lt_end = round(min(8.0, max(5.2, ch_end - 0.3)), 2)
                    _lt_en = f"between(t,2.8,{_lt_end:.2f})"
                    _lt_font = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
                    _lt_font_reg = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
                    fade_parts.append(f"drawbox=x=56:y=ih-164:w=740:h=108:color=black@0.58:t=fill:enable='{_lt_en}'")
                    fade_parts.append(f"drawbox=x=56:y=ih-164:w=8:h=108:color=0xf59e0b@0.98:t=fill:enable='{_lt_en}'")
                    fade_parts.append(
                        f"drawtext=fontfile={_lt_font}:text='{_lt_title}':x=84:y=h-146:fontsize=36:fontcolor=white@0.98:enable='{_lt_en}'"
                    )
                    fade_parts.append(
                        f"drawtext=fontfile={_lt_font_reg}:text='LIVE IN CONCERT':x=84:y=h-96:fontsize=20:fontcolor=0xfbbf24@0.95:enable='{_lt_en}'"
                    )
            if is_last_chunk:
                fade_parts.append(f"fade=t=out:st={round(max(0.5, ch_end - 1.5), 3):.3f}:d=1.5")
            # Subtle top-right broadcast channel watermark ($0, when set in Create Concert)
            if _is_concert_fmt and channel_watermark:
                _wm_clean = (
                    str(channel_watermark)
                    .replace("\\", "")
                    .replace("'", "")
                    .replace(":", " ")
                    .replace("%", "")
                    .strip()[:28]
                    .upper()
                )
                if _wm_clean:
                    _wm_font = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
                    fade_parts.append(
                        f"drawtext=fontfile={_wm_font}:text='{_wm_clean}':x=w-tw-44:y=34:fontsize=24:fontcolor=white@0.68:shadowcolor=black@0.55:shadowx=2:shadowy=2"
                    )
            fade_chain_ch = ("," + ",".join(fade_parts)) if fade_parts else ""
            ch_filters.append(
                f"[{prev_label}]setpts=PTS-STARTPTS{fade_chain_ch}{final_scale},format=yuv420p[vout]"
            )
            ch_sig = _hashlib.sha256(
                ("|".join(p.name for p, _, _, _ in ch_items) + "|" + ";".join(ch_filters) + f"|{width}x{height}|{ec_sig}").encode()
            ).hexdigest()[:12]
            ch_out = work_cache / f"chunk-{ch_idx}-{ch_sig}.ts"
            chunk_ts_paths[ch_idx] = ch_out
            if ch_out.exists() and ch_out.stat().st_size > 50000:
                cached_chunks_hit += 1
                chunk_progress_sec[ch_idx] = ch_end
            else:
                ch_tmp = ch_out.with_suffix(f".{uuid.uuid4().hex[:6]}.tmp.ts")
                ch_cmd += [
                    "-filter_complex", ";".join(ch_filters),
                    "-map", "[vout]",
                    "-an",
                    "-c:v", "libx264",
                    "-preset", "superfast",
                    "-crf", "16",
                    "-maxrate", "38M",
                    "-bufsize", "76M",
                    "-pix_fmt", "yuv420p",
                    "-color_range", "tv",
                    "-colorspace", "bt709",
                    "-color_primaries", "bt709",
                    "-color_trc", "bt709",
                    "-g", "24",
                    "-threads", "2",
                    "-bsf:v", "h264_mp4toannexb",
                    "-f", "mpegts",
                    "-progress", "pipe:1",
                    "-nostats",
                    str(ch_tmp),
                ]
                chunk_progress_sec[ch_idx] = 0.0
                chunk_specs.append({"ch_idx": ch_idx, "ch_cmd": ch_cmd, "ch_out": ch_out, "ch_tmp": ch_tmp, "ch_end": ch_end})

        _p2_lock = _thr_p2.Lock()
        _last_emit_global = [0.0]
        _chunks_done = [cached_chunks_hit]
        if cached_chunks_hit > 0:
            _tot_c0 = min(float(duration), sum(chunk_progress_sec.values()))
            _pct_c0 = min(98, int(round((_tot_c0 / max(1.0, float(duration))) * 100)))
            _step(
                "stitch_4k",
                f"Transitions, 70mm Film Grade & 4K Encode ({_pct_c0}% · {cached_chunks_hit}/{len(chunks)} cached)",
                "running",
                f"Resumed cleanly: {cached_chunks_hit}/{len(chunks)} chunks reused from 4K cache (0s) · encoding {len(chunk_specs)} remaining in parallel...",
                {"percent": _pct_c0, "chunks_done": cached_chunks_hit, "total_chunks": len(chunks), "cached_chunks": cached_chunks_hit},
            )

        def _encode_one_chunk(spec: dict) -> int:
            c_i = spec["ch_idx"]
            c_cmd = spec["ch_cmd"]
            c_out = spec["ch_out"]
            c_tmp = spec["ch_tmp"]
            c_end = spec["ch_end"]
            _cur_speed = ""
            _proc = subprocess.Popen(
                c_cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, bufsize=1
            )
            assert _proc.stdout is not None
            for _line in _proc.stdout:
                _line = _line.strip()
                if _line.startswith("out_time_us=") or _line.startswith("out_time_ms="):
                    try:
                        _us = int(_line.split("=", 1)[1])
                        if _us > 0:
                            with _p2_lock:
                                chunk_progress_sec[c_i] = min(c_end, _us / 1_000_000.0)
                    except Exception:
                        pass
                elif _line.startswith("speed="):
                    _cur_speed = _line.split("=", 1)[1].strip()
                elif _line.startswith("progress="):
                    _now = _time_p2.monotonic()
                    with _p2_lock:
                        if _now - _last_emit_global[0] >= 3.0 or _line == "progress=end":
                            _last_emit_global[0] = _now
                            _tot_sec = min(float(duration), sum(chunk_progress_sec.values()))
                            _pct = min(98, int(round((_tot_sec / max(1.0, float(duration))) * 100)))
                            _elapsed = max(1.0, _now - _p2_start)
                            _new_sec = max(0.5, _tot_sec - sum(chunk_progress_sec[k] for k in chunk_progress_sec if k not in {s["ch_idx"] for s in chunk_specs}))
                            _rem_sec = max(0.0, float(duration) - _tot_sec)
                            _eta_s = int(round((_elapsed / max(0.5, _new_sec)) * _rem_sec)) if _new_sec >= 2.0 else 0
                            _eta_str = f" · ETA ~{_eta_s // 60}m {_eta_s % 60:02d}s" if _eta_s > 0 else ""
                            _sp_str = f" · {_cur_speed}" if _cur_speed and _cur_speed != "N/A" else ""
                            _step(
                                "stitch_4k",
                                f"Transitions, 70mm Film Grade & 4K Encode ({_pct}% · {_chunks_done[0]}/{len(chunks)} chunks · parallel x4)",
                                "running",
                                f"{_chunks_done[0]}/{len(chunks)} chunks done · {_tot_sec:.1f}s / {float(duration):.1f}s ({_pct}%){_sp_str}{_eta_str}",
                                {"percent": _pct, "chunks_done": _chunks_done[0], "total_chunks": len(chunks), "encoded_seconds": round(_tot_sec, 1)},
                            )
            _stderr_txt = _proc.stderr.read() if _proc.stderr else ""
            _rc = _proc.wait(timeout=1800)
            if _rc != 0:
                c_tmp.unlink(missing_ok=True)
                raise subprocess.CalledProcessError(_rc, c_cmd, stderr=_stderr_txt)
            if c_tmp.exists():
                c_tmp.replace(c_out)
            elif not c_out.exists():
                raise FileNotFoundError(f"Chunk output missing: {c_tmp}")
            with _p2_lock:
                chunk_progress_sec[c_i] = c_end
                _chunks_done[0] += 1
            return c_i

        if chunk_specs:
            with _FoleyPool(max_workers=min(4, len(chunk_specs))) as _ch_pool:
                ch_futs = [_ch_pool.submit(_encode_one_chunk, sp) for sp in chunk_specs]
                for fut in _as_ch_done(ch_futs):
                    fut.result()
        chunk_ts_paths = [p for p in chunk_ts_paths if p is not None]

        # Final 2-second stream-copy concat of 4K chunks + mixed music/foley/dialogue audio!
        _step(
            "stitch_4k",
            "Transitions, 70mm Film Grade & 4K Encode (99% · Audio Mux)",
            "running",
            f"Stream-copying {len(chunk_ts_paths)} 4K chunks + mixing 320 kbps master audio, AI foley & dialogue...",
            {"percent": 99},
        )
        concat_list = output.parent / "chunks-4k.txt"
        concat_list.write_text(
            "\n".join(f"file '{p.as_posix()}'" for p in chunk_ts_paths) + "\n",
            encoding="utf-8",
        )
        mux_cmd = [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_list),
            "-i", str(audio),
        ]
        next_in = 2
        sfx_in_idx = None
        if sfx_stem_path is not None and sfx_stem_path.exists():
            sfx_in_idx = next_in
            next_in += 1
            mux_cmd += ["-i", str(sfx_stem_path)]
        dlg_in_idx = None
        if dialogue_stem_path is not None and dialogue_stem_path.exists():
            dlg_in_idx = next_in
            next_in += 1
            mux_cmd += ["-i", str(dialogue_stem_path)]
        sub_in_idx = None
        if subbass_stem_path is not None and subbass_stem_path.exists():
            sub_in_idx = next_in
            next_in += 1
            mux_cmd += ["-i", str(subbass_stem_path)]
        crowd_in_idx = None
        if _is_concert_fmt and dlg_in_idx is None:
            try:
                from musicstudio.cinema_polish import ensure_concert_crowd_cheer_stem
                _crowd_cache_wav = Path("/media/_studio_cache/concert-live-crowd-cheer-v1.wav")
                _crowd_wav_p = ensure_concert_crowd_cheer_stem(
                    fal_key or "",
                    fal_media_hosts or set(),
                    _crowd_cache_wav,
                )
                if _crowd_wav_p is not None and _crowd_wav_p.exists():
                    crowd_in_idx = next_in
                    next_in += 1
                    mux_cmd += ["-stream_loop", "-1", "-i", str(_crowd_wav_p)]
            except Exception:
                crowd_in_idx = None

        # For Short Films & Web Series with actor dialogue (native Omni or locked TTS), never let a documentary
        # TTS narrator track speak over the actors — mute the base track if it came from TTS narration!
        _mute_narrator_bed = bool(
            dlg_in_idx is not None
            and (production_format or "").startswith(("movie_", "webseries_"))
            and tts_chapter_timings
        )
        # For Short Films, Comedy Skits & Web Series, clamp final mux duration to the actual stitched
        # video duration so we NEVER trail off into 4-5s of pure black screen when the Suno BGM bed is
        # longer than the spoken dialogue scenes!
        _eff_mux_dur = max(2.0, float(duration))
        _is_dialogue_skit_mux = (production_format or "").strip().lower().startswith(("movie_", "webseries_"))
        if _is_dialogue_skit_mux and chunk_ts_paths:
            _chunks_dur_sum = 0.0
            for _cp_ts in chunk_ts_paths:
                try:
                    _cd_out = subprocess.check_output(
                        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(_cp_ts)],
                        timeout=10,
                    ).decode().strip()
                    _chunks_dur_sum += float(_cd_out or 0.0)
                except Exception:
                    pass
            if _chunks_dur_sum >= 2.0 and _chunks_dur_sum < _eff_mux_dur - 0.35:
                _eff_mux_dur = round(_chunks_dur_sum, 3)

        # Always extend/loop the base BGM bed to match the FULL film duration so amix(duration=first)
        # NEVER cuts off actor dialogue or music early when clips are longer than the base MP3!
        _dur_f_aud = _eff_mux_dur
        # For Live Concerts, apply subtle 10% stadium early-reflection room glue onto the Suno mix so the band
        # acoustically inhabits the exact same arena space as the cheering crowd (crystal-clear vocals, zero mud!).
        _concert_room_af = ",aecho=0.88:0.86:24|48:0.11|0.06" if _is_concert_fmt else ""
        af_filters = [
            f"[1:a:0]volume=0.0,apad=whole_dur={_dur_f_aud:.3f},atrim=0:{_dur_f_aud:.3f},asetpts=PTS-STARTPTS[aclean]"
            if _mute_narrator_bed
            else f"[1:a:0]highpass=f=28,afftdn=nf=-28:nr=10:nt=w{_concert_room_af},aloop=loop=-1:size=2000000000,atrim=0:{_dur_f_aud:.3f},asetpts=PTS-STARTPTS[aclean]"
        ]
        bed_label = "aclean"
        if sfx_in_idx is not None:
            af_filters.append(
                f"[{bed_label}][{sfx_in_idx}:a:0]amix=inputs=2:duration=first:dropout_transition=0:weights=1 {sfx_mix_weight:.2f}[abed]"
            )
            bed_label = "abed"
        if sub_in_idx is not None:
            af_filters.append(
                f"[{bed_label}][{sub_in_idx}:a:0]amix=inputs=2:duration=first:dropout_transition=0:weights=1 0.42[asub]"
            )
            bed_label = "asub"
        _aud_fade_d = 1.2 if _is_dialogue_skit_mux else 2.4
        _aud_fade_st = round(max(0.5, _eff_mux_dur - _aud_fade_d), 2)
        if _is_concert_fmt and dlg_in_idx is None:
            # Real cached live arena crowd cheer/clapping stem (or procedural stadium murmur fallback)
            # mixed gently (-21 dB under vocals, swelling naturally on intro walk-on & final 3.2s applause)
            # so concerts feel authentically LIVE while keeping Suno's vocals & instruments 100% crystal-clear!
            _cr_end_st = round(max(1.0, _eff_mux_dur - 3.6), 2)
            if crowd_in_idx is not None:
                af_filters.append(
                    f"[{crowd_in_idx}:a:0]atrim=0:{_eff_mux_dur:.3f},asetpts=PTS-STARTPTS,"
                    f"highpass=f=180,lowpass=f=5500,"
                    f"volume='0.085 + 0.085*exp(-t/2.4) + 0.175*between(t,{_cr_end_st:.2f},{_eff_mux_dur:.2f})':eval=frame,"
                    f"afade=t=in:st=0:d=0.5,afade=t=out:st={_aud_fade_st:.2f}:d={_aud_fade_d:.2f}[acrowd]"
                )
            else:
                af_filters.append(
                    f"anoisesrc=color=pink:sample_rate=48000:duration={_eff_mux_dur:.3f},"
                    f"aformat=channel_layouts=stereo,"
                    f"highpass=f=260,lowpass=f=2300,"
                    f"aecho=0.8:0.75:65|140:0.35|0.22,"
                    f"volume='0.065 + 0.055*exp(-t/2.4) + 0.12*between(t,{_cr_end_st:.2f},{_eff_mux_dur:.2f})':eval=frame,"
                    f"afade=t=in:st=0:d=0.6,afade=t=out:st={_aud_fade_st:.2f}:d={_aud_fade_d:.2f}[acrowd]"
                )
            af_filters.append(
                f"[{bed_label}][acrowd]amix=inputs=2:duration=first:dropout_transition=0:weights=1 1,"
                f"afade=t=out:st={_aud_fade_st:.2f}:d={_aud_fade_d:.2f},loudnorm=I=-14:TP=-1.0:LRA=9[aout]"
            )
        elif dlg_in_idx is not None:
            if _is_native_omni_film:
                # Dialogue-forward sitcom/cinema mix: keep actor voices crystal-clear at -14 LUFS
                # and tuck the instrumental BGM softly underneath (weight 0.16 + strong sidechain ducking).
                af_filters.append(
                    f"[{dlg_in_idx}:a:0]asplit=2[dlg_sc][dlg_mix];"
                    f"[{bed_label}]volume=0.22[abgm_low];"
                    f"[abgm_low][dlg_sc]sidechaincompress=threshold=0.015:ratio=8:attack=25:release=350[aducked];"
                    f"[aducked][dlg_mix]amix=inputs=2:duration=first:dropout_transition=0:weights=0.75 1.35:normalize=0,"
                    f"afade=t=out:st={_aud_fade_st:.2f}:d={_aud_fade_d:.2f},loudnorm=I=-14:TP=-1.0:LRA=9[aout]"
                )
            else:
                af_filters.append(
                    f"[{dlg_in_idx}:a:0]asplit=2[dlg_sc][dlg_mix];"
                    f"[{bed_label}][dlg_sc]sidechaincompress=threshold=0.025:ratio=6:attack=40:release=320[aducked];"
                    f"[aducked][dlg_mix]amix=inputs=2:duration=first:dropout_transition=0:weights=1 1.15,afade=t=out:st={_aud_fade_st:.2f}:d={_aud_fade_d:.2f},alimiter=limit=0.96[aout]"
                )
        else:
            af_filters.append(f"[{bed_label}]afade=t=out:st={_aud_fade_st:.2f}:d={_aud_fade_d:.2f},alimiter=limit=0.96[aout]")

        _srt_sig = (
            _hashlib.sha256(generated_srt_path.read_bytes()).hexdigest()[:10]
            if (burn_subtitles and generated_srt_path is not None and generated_srt_path.exists())
            else "nosub"
        )
        _aud_sig = f"{audio.stat().st_size if audio.exists() else 0}-{sfx_stem_path.stat().st_size if (sfx_stem_path and sfx_stem_path.exists()) else 0}-{dialogue_stem_path.stat().st_size if (dialogue_stem_path and dialogue_stem_path.exists()) else 0}-{subbass_stem_path.stat().st_size if (subbass_stem_path and subbass_stem_path.exists()) else 0}"
        _mux_sig = _hashlib.sha256(
            (
                "|".join(p.name for p in chunk_ts_paths)
                + "|"
                + ";".join(af_filters)
                + f"|{_srt_sig}|{_aud_sig}|{float(duration):.2f}|{int(bool(burn_subtitles))}|v4_fullaud"
            ).encode()
        ).hexdigest()[:14]
        _cached_stitched = work_cache / f"stitched-{_mux_sig}.mp4"
        if _cached_stitched.exists() and _cached_stitched.stat().st_size > 50000:
            shutil.copy2(_cached_stitched, output)
            _fin_mb = round(output.stat().st_size / (1024 * 1024), 1) if output.exists() else 0.0
            _step(
                "stitch_4k",
                "Transitions, 70mm Film Grade, Audio Mix & 4K Encode (100% · Cached)",
                "completed",
                f"Reused cached {width}x{height} 4K stitched master in 0s ({float(duration):.1f}s · {_fin_mb:.1f} MB)",
                {"percent": 100, "size_mb": _fin_mb, "reused_from_cache": True},
            )
        else:
            _cached_tmp = _cached_stitched.with_suffix(".tmp.mp4")
            if burn_subtitles and generated_srt_path is not None and generated_srt_path.exists():
                esc_srt = str(generated_srt_path.as_posix()).replace(":", "\\:").replace("'", "\\'")
                af_filters.append(
                    f"[0:v:0]subtitles='{esc_srt}':force_style='FontName=DejaVu Sans,FontSize=20,PrimaryColour=&H00F8F4E8,OutlineColour=&H80000000,BorderStyle=1,Outline=1.5,Shadow=1,MarginV=36'[vsub]"
                )
                mux_cmd += [
                    "-filter_complex", ";".join(af_filters),
                    "-map", "[vsub]",
                    "-map", "[aout]",
                    "-t", str(_eff_mux_dur),
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                    "-pix_fmt", "yuv420p", "-threads", "4",
                    "-bsf:v", "h264_metadata=video_full_range_flag=0",
                    "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2",
                    "-movflags", "+faststart",
                    str(_cached_tmp),
                ]
            else:
                mux_cmd += [
                    "-filter_complex", ";".join(af_filters),
                    "-map", "0:v:0",
                    "-map", "[aout]",
                    "-t", str(_eff_mux_dur),
                    "-c:v", "copy",
                    "-bsf:v", "h264_metadata=video_full_range_flag=0",
                    "-c:a", "aac", "-b:a", "320k", "-ar", "48000", "-ac", "2",
                    "-movflags", "+faststart",
                    str(_cached_tmp),
                ]
            subprocess.run(mux_cmd, check=True, capture_output=True, timeout=600)
            _cached_tmp.replace(_cached_stitched)
            shutil.copy2(_cached_stitched, output)
            _fin_mb = round(output.stat().st_size / (1024 * 1024), 1) if output.exists() else 0.0
            _step(
                "stitch_4k",
                "Transitions, 70mm Film Grade, Audio Mix & 4K Encode (100%)",
                "completed",
                f"Completed {width}x{height} 4K master ({float(duration):.1f}s · {_fin_mb:.1f} MB · 320 kbps AAC)",
                {"percent": 100, "size_mb": _fin_mb},
            )
    else:
        concat_file = output.parent / "concat-4k.txt"
        concat_file.write_text(
            "\n".join(f"file '{ts_path.as_posix()}'" for ts_path, _, _, _ in ordered_ts) + "\n",
            encoding="utf-8",
        )
        mux_cmd = [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(concat_file),
            "-i",
            str(audio),
            "-map",
            "0:v:0",
            "-map",
            "1:a:0",
            "-t",
            str(duration),
            "-c:v",
            "copy",
            "-c:a",
            "aac",
            "-b:a",
            "320k",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-movflags",
            "+faststart",
            str(output),
        ]
        subprocess.run(mux_cmd, check=True, capture_output=True, timeout=600)



def _extract_stage_hero_vision_lock(stage_hero_bytes: bytes, member_names: list[str]) -> dict:
    """1-second Vision pass (~$0.0005, cached per Stage Hero SHA) that extracts exact venue lighting
    and each band member's exact Stage Hero outfit & instrument as crisp text — so solo close-ups,
    2-shots, crowds, and aerial drone shots keep 100% visual continuity WITHOUT passing the 4-person
    front-on Stage Hero canvas into nano-banana/edit (which causes background cloning & double people!)."""
    import base64 as _b64_shv

    try:
        cfg = provider_config()
        oa_plat = cfg.platforms.get("openai")
        oa_key = oa_plat.api_key.get_secret_value() if oa_plat and oa_plat.api_key else ""
        g_plat = cfg.platforms.get("gemini")
        g_key = g_plat.api_key.get_secret_value() if g_plat and g_plat.api_key else ""
        if not oa_key and not g_key:
            return {}
        b64_img = _b64_shv.b64encode(stage_hero_bytes).decode("ascii")
        names_str = ", ".join(member_names) if member_names else "each band member"
        prompt = (
            f"Inspect this live concert Stage Hero photograph showing band members ({names_str}). "
            "Extract strictly factual, vivid visual details so other camera angles match 100%: "
            "(1) `venue_lighting`: 1 concise sentence describing the exact stage backdrop pattern/colors, spotlights, haze, floor & arena vibe (ZERO text/words). "
            "(2) `members`: JSON object mapping each member name to their EXACT outfit (jacket/shirt/dress colors, embroidery, pants, glasses) AND exact instrument/mic they hold (e.g. 'handheld microphone ONLY — no guitar/drums'). "
            'Reply ONLY with JSON: {"venue_lighting": "...", "members": {"Name": "..."}}'
        )
        if oa_key:
            with httpx.Client(timeout=20) as client:
                r = client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {oa_key}", "Content-Type": "application/json"},
                    json={
                        "model": "gpt-4o-mini",
                        "temperature": 0.0,
                        "max_tokens": 350,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {
                                "role": "user",
                                "content": [
                                    {"type": "text", "text": prompt},
                                    {"type": "image_url", "image_url": {"url": "data:image/png;base64," + b64_img, "detail": "high"}},
                                ],
                            }
                        ],
                    },
                )
                if r.is_success:
                    parsed = json.loads(r.json()["choices"][0]["message"]["content"])
                    if isinstance(parsed, dict) and parsed.get("venue_lighting"):
                        return parsed
        if g_key:
            url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
            body = {
                "contents": [{"parts": [{"text": prompt}, {"inline_data": {"mime_type": "image/png", "data": b64_img}}]}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.0},
            }
            with httpx.Client(timeout=20) as client:
                r = client.post(url, params={"key": g_key}, json=body)
                if r.is_success:
                    txt = r.json().get("candidates", [{}])[0].get("content", {}).get("parts", [{}])[0].get("text", "")
                    parsed = json.loads(txt)
                    if isinstance(parsed, dict) and parsed.get("venue_lighting"):
                        return parsed
    except Exception:
        pass
    return {}


def _vision_anatomy_qa(
    image_bytes: bytes,
    expected_cast_count: int,
    anchor_bytes: bytes | None = None,
    scene_prompt: str = "",
) -> tuple[bool, str]:
    """Cinema Quality Gate: check generated frame for extra limbs/heads, distorted faces,
    pasted studio-cutout poses, architectural/wall-thickness mismatches, wardrobe color drift,
    or garbled text using OpenAI Vision (with Gemini 2.5 Flash fallback)."""
    import base64 as _b64

    try:
        cfg = provider_config()
        oa_plat = cfg.platforms.get("openai")
        oa_key = oa_plat.api_key.get_secret_value() if oa_plat and oa_plat.api_key else ""
        g_plat = cfg.platforms.get("gemini")
        g_key = g_plat.api_key.get_secret_value() if g_plat and g_plat.api_key else ""
        if not oa_key and not g_key:
            return True, ""
        b64_img = _b64.b64encode(image_bytes).decode("ascii")
        continuity_rule = (
            "(6) CONTINUITY WITH SCENE ANCHOR (Image 1 vs new shot Image 2): "
            "Check that recurring vehicles/structures match (e.g. if Image 1 shows an open-air sunlit pavilion/chariot with slender pillars, REJECT thick dark enclosed stone doorway/temple walls in Image 2!), "
            "and check that continuing characters keep consistent garment/sari/robe colors and accessories without sudden color switches. "
            if anchor_bytes
            else ""
        )
        scene_ctx = f"Intended scene brief: {scene_prompt[:450]}. " if scene_prompt else ""
        prompt = (
            "You are a strict Hollywood film visual-QA inspector. Inspect the generated cinema frame "
            + ("(Image 2, compared against Scene Anchor Image 1) " if anchor_bytes else "")
            + "for AI defects before it enters the final cut. "
            + scene_ctx
            + f"Expected main foreground cast count: {expected_cast_count if expected_cast_count > 0 else 'any'}. "
            + "Check carefully for: "
            "(1) ANATOMY: extra/duplicate arms, hands, legs, wings, fused/mutated limbs, extra/duplicate heads (unless explicitly requested), or disconnected/floating body parts; "
            "(2) CLONES, MULTI-POSE SHEET LEAK & DISTORTION: ALWAYS REJECT (`pass: false`) if the image shows a multi-pose reference sheet / casting turnaround strip / split-screen / white or gray studio background / the SAME person cloned side-by-side 2+ times (e.g. wearing a plain black casting t-shirt next to themselves), OR any duplicated/cloned band member or severely distorted/melted face; "
            "(3) PASTED STUDIO CUTOUT POSE: a creature/bird/character pasted stiffly front-facing and symmetrical in mid-air like a flat studio casting portrait instead of natural in-scene action & perspective; "
            "(4) ARCHITECTURE, ANACHRONISM & FRAMING MISMATCH: thick dark enclosed stone temple walls or boxy window/doorway framing when the scene/vehicle is an open-air sunlit pavilion or airborne chariot, OR any bizarre floating sci-fi/modern object/sphere/tower that does not belong in the era; "
            "(5) WARDROBE BLEED / HALLUCINATED ACCESSORIES: gender wardrobe bleed, hallucinated extra clothing, or garbled text/logos/watermarks; "
            + continuity_rule
            + 'Reply ONLY with compact JSON: {"pass": true, "issue": ""} if cinema-ready, or {"pass": false, "issue": "specific actionable fix under 120 chars"} if defective.'
        )

        if oa_key:
            content_parts: list[dict] = [{"type": "text", "text": prompt}]
            if anchor_bytes:
                content_parts.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/png;base64," + _b64.b64encode(anchor_bytes).decode("ascii"),
                            "detail": "low",
                        },
                    }
                )
            content_parts.append(
                {
                    "type": "image_url",
                    "image_url": {"url": "data:image/png;base64," + b64_img, "detail": "low"},
                }
            )
            with httpx.Client(timeout=25) as client:
                r = client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {oa_key}", "Content-Type": "application/json"},
                    json={
                        "model": "gpt-4o-mini",
                        "temperature": 0.0,
                        "max_tokens": 120,
                        "response_format": {"type": "json_object"},
                        "messages": [{"role": "user", "content": content_parts}],
                    },
                )
                if r.is_success:
                    text = r.json()["choices"][0]["message"]["content"]
                    parsed = json.loads(text)
                    return bool(parsed.get("pass", True)), str(parsed.get("issue") or "")

        if g_key:
            parts = [{"text": prompt}]
            if anchor_bytes:
                parts.append({"inline_data": {"mime_type": "image/png", "data": _b64.b64encode(anchor_bytes).decode("ascii")}})
            parts.append({"inline_data": {"mime_type": "image/png", "data": b64_img}})
            url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
            body = {
                "contents": [{"parts": parts}],
                "generationConfig": {"responseMimeType": "application/json", "temperature": 0.0},
            }
            with httpx.Client(timeout=25) as client:
                r = client.post(url, params={"key": g_key}, json=body)
                if not r.is_success:
                    return True, ""
                data = r.json()
                text = (
                    data.get("candidates", [{}])[0]
                    .get("content", {})
                    .get("parts", [{}])[0]
                    .get("text", "")
                )
                parsed = json.loads(text)
                return bool(parsed.get("pass", True)), str(parsed.get("issue") or "")
        return True, ""
    except Exception:
        return True, ""


BHAJAN_360_RIG_ANGLES: list[str] = [
    "HERO FRONT SATSANG DARSHAN: balanced immersive front view of the deity seated serenely on the asan with modestly dressed devotees seated cross-legged in a warm semi-circle in the foreground and midground",
    "OVER-THE-DEVOTEES'-SHOULDER IMMERSIVE POV (PRITHVI / EARTH): first-person seated devotee perspective looking gently past softly-blurred shoulders of seated devotees in the foreground toward the EXACT SAME deity on the asan so the viewer feels seated inside the Satsang circle",
    "LEFT 45-DEGREE SATSANG CIRCLE ORBIT (JALA / WATER & CALM): camera orbited 45 degrees left around the EXACT SAME deity and devotee circle, showcasing harmonium/tabla players and serene water/lamp reflections in the exact same setting",
    "RIGHT 45-DEGREE SATSANG CIRCLE ORBIT (VAYU / AIR & INCENSE): camera orbited 45 degrees right around the EXACT SAME deity and devotee circle, revealing devotees with brass manjira cymbals, curling incense ribbons, and drifting flower petals",
    "LOW-ANGLE DHUNI & DIYA FIRELIGHT VIEW (AGNI / FIRE): intimate low camera angle looking warmly across glowing sacred dhuni embers and flickering brass/clay diyas toward the EXACT SAME deity and seated devotees",
    "SWEEPING WIDE 360-DEGREE SATSANG PANORAMA: wide pulled-back panoramic view showcasing the entire outdoor gathering, surrounding trees/river/mountains/sky, warm lamp glow, and the EXACT SAME deity centered in the Satsang circle",
    "INTIMATE SERENE DEITY CLOSE-UP DARSHAN (AKASHA / SKY & PEACE): closer reverent portrait framing of the EXACT SAME deity's compassionate open-eyed face, halo, and raised blessing hand bathed in soft candlelight for deep meditative calm",
    "HIGH ELEVATED CELESTIAL GATHERING VIEW (ALL 5 ELEMENTS): sweeping elevated high-angle reveal looking down across the glowing semi-circle of devotees and the EXACT SAME deity uniting sacred firelight, drifting incense/petals, nature, and luminous sky",
]


SPIRITUAL_360_RIG_ANGLES: list[str] = [
    "HERO FRONT DARSHAN ESTABLISHING VIEW: balanced straight-on cinematic composition showcasing the deity centered in full majesty within the exact same surrounding world",
    "LEFT 45-DEGREE THREE-QUARTER ORBIT VIEW (PRITHVI / EARTH): camera orbited 45 degrees to the left around the EXACT SAME deity and environment, revealing rich foreground depth, sacred earth/stone/flora textures, and blooming flowers",
    "RIGHT 45-DEGREE THREE-QUARTER ORBIT VIEW (JALA / WATER): camera orbited 45 degrees to the right around the EXACT SAME deity and environment, introducing shimmering sacred water reflections, gentle ripples, and luminous mist in the surrounding scene",
    "DRAMATIC LOW-ANGLE HEROIC VIEW (AGNI / FIRE): low camera angle looking gracefully upward at the EXACT SAME deity in the exact same setting, foregrounded by warm flickering sacred flames, glowing diyas/dhuni embers, and radiant firelight",
    "SWEEPING WIDE 360-DEGREE PANORAMIC VIEW (VAYU / AIR & WIND): wide pulled-back panoramic view showcasing the vast 360-degree surrounding world around the EXACT SAME deity with swirling fragrant incense ribbons and drifting petals carried on a luminous breeze",
    "INTIMATE SERENE CLOSE-UP DARSHAN (AKASHA / SPACE & SKY): closer dignified portrait framing of the EXACT SAME deity's compassionate open-eyed face, halo, and raised blessing hand against the luminous cosmic/celestial sky or radiant backdrop of the exact same world",
    "HIGH CELESTIAL AERIAL CRANE VIEW (GRAND PANCHA BHOOTA — ALL 5 ELEMENTS): sweeping elevated high-angle reveal looking across the entire 360-degree environment around the EXACT SAME deity uniting Earth, shimmering Water, glowing Fire lamps, drifting Air/incense petals, and vast radiant Sky",
    "GROUNDED DEVOTEE-PERSPECTIVE SIDE-ANGLE VIEW: reverent atmospheric side-quarter perspective from slightly lower eye level gazing toward the EXACT SAME deity bathed in luminous divine rays within the exact same environment",
]


def _normalize_hero_16x9_png(raw_bytes: bytes) -> bytes:
    """Convert any uploaded hero image cleanly into a crisp 16:9 PNG (1920x1080) without distorting aspect ratio."""
    with Image.open(io.BytesIO(raw_bytes)) as im:
        rgb = im.convert("RGB")
        target_w, target_h = 1920, 1080
        # Fit cleanly inside 16:9 using blurred ambient background extension if aspect differs
        src_ratio = rgb.width / max(1, rgb.height)
        tgt_ratio = target_w / target_h
        if abs(src_ratio - tgt_ratio) < 0.08:
            out = rgb.resize((target_w, target_h), Image.Resampling.LANCZOS)
        else:
            bg = rgb.resize((target_w, target_h), Image.Resampling.LANCZOS).filter(ImageFilter.GaussianBlur(radius=36))
            scale = min(target_w / rgb.width, target_h / rgb.height)
            nw, nh = max(1, int(round(rgb.width * scale))), max(1, int(round(rgb.height * scale)))
            fg = rgb.resize((nw, nh), Image.Resampling.LANCZOS)
            bg.paste(fg, ((target_w - nw) // 2, (target_h - nh) // 2))
            out = bg
        buf = io.BytesIO()
        out.save(buf, format="PNG")
        return buf.getvalue()


def song_video_job(identifier, attempt):
    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-song-video-") as directory:
        root = Path(directory)
        job = db.get(Job, identifier)
        row = db.scalar(select(SongVideo).where(SongVideo.id == identifier).with_for_update())
        if row.status == "ready":
            return {"video_asset_id": str(row.video_asset_id)}
        if row.status not in {"approved", "generating", "rendering", "clips_review"}:
            raise TerminalJobError("Song video needs approval or billing reconciliation")
        try:
            if not authorized_job(db, job):
                raise TerminalJobError("Song-video authorization revoked")
            _ov_sv_id = str((row.checkpoint or {}).get("override_song_version_id") or "").strip()
            version = db.get(SongVersion, uuid.UUID(_ov_sv_id)) if _ov_sv_id else None
            if version is None:
                version = db.get(SongVersion, row.song_version_id)
            if not version or version.status != "approved":
                raise TerminalJobError("Audio master is no longer approved")
            images = list(
                db.scalars(
                    select(SongVideoImage)
                    .where(SongVideoImage.song_video_id == row.id)
                    .order_by(SongVideoImage.position)
                )
            )
            count = row.payload["options"]["image_count"]
            # For Audio-Directed Multi-Cam Concerts, sync `count` and `row.payload` to the full
            # `concert_instrument_timeline` camera count (e.g. 7 cameras including `crowd` / `interior_stage`)
            # so Camera 6+ is NEVER dropped and Assemble 4K executes all 11+ broadcast EDL cuts!
            _opts_sync_mc = row.payload.get("options") or {}
            if str(_opts_sync_mc.get("production_format") or "").strip().lower() == "concert":
                _plan_mc_sync = db.scalar(
                    select(CreativePlan)
                    .where(CreativePlan.song_id == row.song_id, CreativePlan.workspace_id == row.workspace_id)
                    .order_by(CreativePlan.created_at.desc())
                )
                _tl_mc_sync = (row.checkpoint or {}).get("concert_instrument_timeline") or (
                    (_plan_mc_sync.checkpoint or {}).get("concert_instrument_timeline") if _plan_mc_sync else None
                )
                if (
                    isinstance(_tl_mc_sync, list)
                    and len(_tl_mc_sync) >= 4
                    and any(isinstance(x, dict) and x.get("camera_type") for x in _tl_mc_sync)
                    and len(_tl_mc_sync) != count
                ):
                    # Note: song_videos.payload is immutable (PG trigger studio_song_video_lock),
                    # so ONLY update local `count` in memory (and `_p_prompts` expands from `_tl_mc_sync` below)!
                    count = len(_tl_mc_sync)
            if len(images) < count:
                if row.checkpoint.get("local_only"):
                    raise TerminalJobError(
                        "Saved artwork is missing; local VFX rendering cannot generate replacement images"
                    )
                route, key, _, fingerprint = media_configuration(row.payload.get("image_role", "image"))
                if fingerprint != row.fingerprint:
                    raise TerminalJobError("Image provider changed; reconcile and create a new plan")
                saved_positions = {img.position for img in images}
                # ── PARALLEL-OF-4 IMAGE GENERATION (4x faster on fal.ai multi-scene!) ────────
                _opts_p = row.payload.get("options") or {}
                _sv_mode_p = (_opts_p.get("spiritual_visual_mode") or "multi_scene").strip().lower()
                _all_cast_p = row.payload.get("context", {}).get("cast", [])
                _tl_p = row.payload.get("timeline") or []
                _eligible_parallel = [
                    i
                    for i in range(count)
                    if i not in saved_positions
                    and not (
                        i < len(_tl_p)
                        and str(_tl_p[i].get("playback_mode") or "").strip().lower() == "reverse"
                        and isinstance(_tl_p[i].get("reverse_from_shot"), int)
                    )
                ]
                _active_batch = dict((row.checkpoint or {}).get("fal_image_batch") or {})
                _can_parallel_4 = (
                    route.platform == "fal"
                    and _sv_mode_p == "multi_scene"
                    and not _all_cast_p
                    and not row.checkpoint.get("fal_task")
                    and (len(_eligible_parallel) >= 1 or bool(_active_batch))
                )
                if _can_parallel_4:
                    from concurrent.futures import ThreadPoolExecutor
                    from musicstudio.media_providers import data_uri as _p_data_uri

                    db.refresh(job)
                    if job.status != "running" or job.attempts != attempt:
                        raise TerminalJobError("Stopped by user")

                    # Load locked reference portrait(s) ONCE (primary + optional dual close-up/standing pair!)
                    _p_plan = db.scalar(
                        select(CreativePlan)
                        .where(CreativePlan.song_id == row.song_id, CreativePlan.workspace_id == row.workspace_id)
                        .order_by(CreativePlan.created_at.desc())
                    )
                    _p_plan_cp = (_p_plan.checkpoint or {}) if _p_plan and isinstance(_p_plan.checkpoint, dict) else {}
                    _p_ref_ids: list[str] = []
                    _primary_ref_id = str(
                        _opts_p.get("deity_reference_asset_id") or _p_plan_cp.get("approved_casting_asset_id") or ""
                    ).strip()
                    if _primary_ref_id:
                        _p_ref_ids.append(_primary_ref_id)
                    _secondary_ref_id = str(_p_plan_cp.get("approved_secondary_asset_id") or "").strip()
                    if _secondary_ref_id and _secondary_ref_id not in _p_ref_ids:
                        _p_ref_ids.append(_secondary_ref_id)
                    _ta_map = _p_plan_cp.get("turnaround_assets") if isinstance(_p_plan_cp.get("turnaround_assets"), dict) else {}
                    for _ta_views in _ta_map.values():
                        if isinstance(_ta_views, dict):
                            for _vk in ("standing", "closeup", "side_profile", "back_full"):
                                _vid = str(_ta_views.get(_vk) or "").strip()
                                if _vid and _vid not in _p_ref_ids and len(_p_ref_ids) < 6:
                                    _p_ref_ids.append(_vid)

                    _p_ref_bytes: list[bytes] = []
                    for _rid in _p_ref_ids:
                        try:
                            _p_ref_bytes.append(
                                materialize(db, uuid.UUID(_rid), row.workspace_id, root, f"pref-{_rid[:8]}").read_bytes()
                            )
                        except Exception:
                            pass
                    if not _p_ref_bytes:
                        _hkey_p = str((row.checkpoint or {}).get("hero_portrait_key") or _p_plan_cp.get("hero_portrait_key") or "").strip()
                        if _hkey_p:
                            try:
                                _p_ref_bytes.append(storage().get(_hkey_p))
                            except Exception:
                                pass

                    _p_style = str(_opts_p.get("image_style") or "mythological_vfx").strip()
                    _p_is_live = _p_style in {"realistic_grandeur", "mythological_vfx"}
                    _p_engine = str(
                        (row.checkpoint or {}).get("image_engine_override")
                        or _opts_p.get("spiritual_image_engine")
                        or "gemini"
                    ).strip().lower()
                    _p_deity_str = str(_opts_p.get("deity_name") or "").strip()
                    _p_is_spiritual = bool(_p_deity_str) or str(_opts_p.get("production_format") or "").startswith("spiritual_")

                    # ── AUTONOMOUS MULTI-CHARACTER & ICONIC VEHICLE/PROP AUTO-CASTING ─────────
                    # For EVERY unlocked character (from Call 0 characters[] or deity_name) AND
                    # EVERY recurring iconic vehicle/weapon/set (from Call 0 iconic_assets[]):
                    #   1) Skip if the user already manually locked a portrait.
                    #   2) Reuse a same-style Reference Library asset if one already exists ($0, 0s).
                    #   3) Otherwise (for mythological/fictional characters & iconic vehicles/assets),
                    #      generate 2 studio look-dev candidates in parallel, auto-pick the best one
                    #      via AI Vision Critic (gpt-4o-mini), tag cleanly ('character' vs 'vehicle-asset'),
                    #      save to Reference Library, and lock for all scenes!
                    _is_concert_early = str(_opts_p.get("production_format") or "").strip().lower() == "concert"
                    if _p_plan and not _is_concert_early and not _p_plan_cp.get("auto_cast_multi_done"):
                        _p_eff = (_p_plan.effective or {}) if isinstance(_p_plan.effective, dict) else {}
                        _p_bp = _p_plan_cp.get("production_blueprint") if isinstance(_p_plan_cp.get("production_blueprint"), dict) else {}
                        _ac_bible_full = str(_p_eff.get("protagonist_visual_bible") or "").strip()
                        _p_likeness = str(_p_eff.get("character_likeness_type") or "").strip()
                        _p_first_char = (_p_deity_str.split(",")[0].strip() if _p_deity_str else "") or str(_opts_p.get("custom_theme") or "").strip()[:60]
                        if _p_likeness not in {"real_historical_figure", "mythological_or_fictional"}:
                            _lc_low = _p_first_char.lower()
                            _p_likeness = (
                                "real_historical_figure"
                                if any(k in _lc_low for k in ("sai baba", "saibaba", "shirdi", "vivekananda", "ramana", "gandhi"))
                                else "mythological_or_fictional"
                            )

                        # Build ordered roster of (name, kind, description)
                        _auto_targets: list[tuple[str, str, str]] = []
                        _seen_t: set[str] = set()
                        _s_chars = _p_plan_cp.get("characters") or _p_bp.get("characters")
                        if isinstance(_s_chars, list) and _s_chars:
                            for _ch in _s_chars[:4]:
                                if not isinstance(_ch, dict):
                                    continue
                                _cn = str(_ch.get("name") or "").strip()
                                if not _cn or _cn.lower() in _seen_t:
                                    continue
                                _seen_t.add(_cn.lower())
                                _demo = ", ".join(
                                    b for b in (
                                        str(_ch.get("gender") or "").strip(),
                                        str(_ch.get("age") or "").strip(),
                                        str(_ch.get("race_ethnicity") or "").strip(),
                                        str(_ch.get("culture_and_era") or "").strip(),
                                    )
                                    if b and b != "unspecified"
                                )
                                _desc = ". ".join(
                                    p for p in (
                                        f"{_cn} ({_ch.get('role')})" if _ch.get("role") else _cn,
                                        f"Type: {_ch.get('species_or_type')}" if _ch.get("species_or_type") else "",
                                        f"Demographics: {_demo}" if _demo else "",
                                        f"Appearance: {_ch.get('physique_and_features')}" if _ch.get("physique_and_features") else "",
                                        f"Wardrobe & Ornaments: {_ch.get('wardrobe_and_ornaments')}" if _ch.get("wardrobe_and_ornaments") else "",
                                        f"Props: {_ch.get('signature_props')}" if _ch.get("signature_props") else "",
                                    )
                                    if p
                                )
                                _auto_targets.append((_cn, "character", _desc))
                        elif _p_deity_str:
                            for _cn in [x.strip() for x in _p_deity_str.split(",") if x.strip()][:4]:
                                if _cn.lower() not in _seen_t:
                                    _seen_t.add(_cn.lower())
                                    _auto_targets.append((_cn, "character", _ac_bible_full[:650] or _cn))
                        elif _p_first_char and not _p_ref_bytes:
                            _auto_targets.append((_p_first_char, "character", _ac_bible_full[:650] or _p_first_char))

                        _s_assets = _p_plan_cp.get("iconic_assets") or _p_bp.get("iconic_assets")
                        if isinstance(_s_assets, list):
                            _world_canon = str(_p_bp.get("world_and_era_canon") or _p_eff.get("master_cinematic_vision") or "").strip()
                            for _an_raw in _s_assets[:2]:
                                _an = str(_an_raw or "").strip()
                                if not _an or _an.lower() in _seen_t:
                                    continue
                                _seen_t.add(_an.lower())
                                _auto_targets.append((_an, "vehicle-asset", f"{_an}. {_world_canon[:420]}"))

                        if _auto_targets:
                            from musicstudio.reference_library import (
                                find_matching_references as _find_refs_p,
                                load_reference_index as _load_idx_p,
                                save_reference_index as _save_idx_p,
                            )
                            import base64 as _b64_ac
                            import json as _json_ac
                            import time as _time_ac

                            _by_char_upd = dict(_p_plan_cp.get("casting_by_character") or {})
                            _ac_style_hint = {
                                "mythological_vfx": (
                                    "Ultra-photorealistic Live-Action Epic Mythological Realism studio photograph shot on ARRI Alexa 65 70mm IMAX camera "
                                    "— indistinguishable from a real live-action film production still, real skin pores or real wildlife feather/hair/gold/wood textures, "
                                    "strictly NO cartoon, NO 3D video-game render, NO CGI toy look, NO painted halo"
                                ),
                                "realistic_grandeur": "70mm ARRI Alexa photorealistic live-action cinema photograph, natural textures & authentic craftsmanship",
                                "digital_art": "Museum-grade luminous celestial devotional digital painting, radiant divine grace",
                                "oil_painting": "Classical devotional oil painting, rich impasto brushwork",
                                "3d": "Sculpted 3D sacred render, refined materials",
                            }.get(_p_style, "70mm epic cinema look-dev photograph")
                            _ac_ep = "fal-ai/nano-banana" if (_p_is_spiritual or _p_engine != "z_image") else "fal-ai/z-image/turbo"
                            _oa_plat_ac = provider_config().platforms.get("openai")
                            _oa_key_ac = _oa_plat_ac.api_key.get_secret_value() if (_oa_plat_ac and _oa_plat_ac.api_key) else ""

                            def _pick_best_candidate(t_name: str, t_kind: str, cand_blobs: list[bytes]) -> int:
                                if len(cand_blobs) <= 1 or not _oa_key_ac:
                                    return 0
                                try:
                                    parts: list[dict] = [
                                        {
                                            "type": "text",
                                            "text": (
                                                f"You are a Hollywood Casting & Look-Dev Supervisor evaluating {len(cand_blobs)} studio reference candidates "
                                                f"for '{t_name}' ({t_kind}, style='{_p_style}'). Pick the SINGLE most authentic, photorealistic, "
                                                f"anatomically/structurally clean, defect-free candidate (no extra limbs, no extra heads unless requested, no cartoon/CGI look). "
                                                f'Reply ONLY with JSON: {{"best_index": 0 or 1}}'
                                            ),
                                        }
                                    ]
                                    for _ci, _cb in enumerate(cand_blobs):
                                        parts.append(
                                            {
                                                "type": "image_url",
                                                "image_url": {"url": "data:image/png;base64," + _b64_ac.b64encode(_cb).decode("ascii"), "detail": "low"},
                                            }
                                        )
                                    _vr = httpx.post(
                                        "https://api.openai.com/v1/chat/completions",
                                        headers={"Authorization": f"Bearer {_oa_key_ac}", "Content-Type": "application/json"},
                                        json={
                                            "model": "gpt-4o-mini",
                                            "messages": [{"role": "user", "content": parts}],
                                            "response_format": {"type": "json_object"},
                                            "max_tokens": 60,
                                        },
                                        timeout=20.0,
                                    )
                                    if _vr.is_success:
                                        _vp = _json_ac.loads(_vr.json()["choices"][0]["message"]["content"])
                                        _bi = int(_vp.get("best_index", 0))
                                        if 0 <= _bi < len(cand_blobs):
                                            return _bi
                                except Exception:
                                    pass
                                return 0

                            for _t_name, _t_kind, _t_desc in _auto_targets:
                                _t_ck = " ".join(_t_name.lower().split())
                                _existing_st = _by_char_upd.get(_t_ck) if isinstance(_by_char_upd.get(_t_ck), dict) else {}
                                if _existing_st.get("approved_asset_id"):
                                    continue  # Already manually locked by user!

                                # Step A: Check Reference Library first ($0, 0s)
                                _m_refs = _find_refs_p(row.workspace_id, [_t_name], limit=8)
                                _st_tag_l = f"style:{_p_style.lower()}"
                                _best_m = next(
                                    (
                                        it
                                        for it in _m_refs
                                        if str(it.get("image_style") or "").strip().lower() == _p_style.lower()
                                        or _st_tag_l in {str(t).strip().lower() for t in (it.get("tags") or [])}
                                    ),
                                    _m_refs[0] if (_m_refs and _t_kind == "character" and _p_likeness == "real_historical_figure") else None,
                                )
                                if _best_m and _best_m.get("id"):
                                    try:
                                        _bm_id = str(_best_m["id"])
                                        _bm_bytes = materialize(
                                            db, uuid.UUID(_bm_id), row.workspace_id, root, f"auto-lib-{_t_ck[:12]}"
                                        ).read_bytes()
                                        if not _p_ref_bytes:
                                            _p_ref_bytes.append(_bm_bytes)
                                        _by_char_upd[_t_ck] = {
                                            **_existing_st,
                                            "approved_asset_id": _bm_id,
                                            "logical_key": f"workspaces/{row.workspace_id}/reference_library/{_bm_id}.png",
                                        }
                                        continue
                                    except Exception:
                                        pass

                                # Only auto-reuse existing same-style Reference Library items; never auto-generate
                                # or auto-lock brand-new characters/vehicles without explicit user review!
                                continue

                                # Generate 2 candidates in parallel + AI Vision pick -> save & tag to Reference Library
                                try:
                                    if _t_kind == "vehicle-asset":
                                        _aspect_ac = "16:9"
                                        _w_ac, _h_ac = 1344, 768
                                        _base_ac_p = (
                                            f"{_ac_style_hint}. Clean studio/architectural hero look-development photograph of ONE iconic object/vehicle/set ({_t_name}) "
                                            f"against a plain neutral mid-gray studio cyclorama backdrop, ZERO people, ZERO characters, sharp 3/4 establishing angle showcasing full craftsmanship and ornate era details: "
                                            f"{_t_desc[:620]}"
                                        )
                                    else:
                                        _aspect_ac = "3:4"
                                        _w_ac, _h_ac = 896, 1152
                                        _base_ac_p = (
                                            f"{_ac_style_hint}. Clean FULL-BODY standing solo studio casting photograph (head-to-toe) of ONE subject ({_t_name}), "
                                            f"centered against a completely plain seamless uniform neutral mid-gray studio backdrop, ZERO scenery, ZERO other subjects, real studio lighting. "
                                            f"Faithfully photograph {_t_name} in their true physical form strictly as described: {_t_desc[:650]}"
                                        )
                                    _nuances_ac = [
                                        "crisp natural 70mm live-action film studio key lighting, razor-sharp macro detail",
                                        "sculpted cinema key light with subtle directional rim highlight, commanding epic presence",
                                    ]

                                    def _gen_ac_one(nua: str) -> bytes | None:
                                        try:
                                            _pr = f"{_base_ac_p}. Photography nuance: {nua}."[:1850]
                                            _bd = (
                                                {"prompt": _pr, "aspect_ratio": _aspect_ac, "num_images": 1, "output_format": "png"}
                                                if _ac_ep == "fal-ai/nano-banana"
                                                else {"prompt": _pr, "image_size": {"width": _w_ac, "height": _h_ac}, "num_inference_steps": 8, "num_images": 1, "output_format": "png", "enable_safety_checker": True}
                                            )
                                            _tk = submit_fal(key, _ac_ep, _bd)
                                            _rs = None
                                            for _ in range(45):
                                                _rs = poll_fal(key, _ac_ep, _tk)
                                                if _rs is not None:
                                                    break
                                                _time_ac.sleep(1.5)
                                            if not _rs or not (_rs.get("images") or []):
                                                return None
                                            _tmp_p = root / f"ac-{uuid.uuid4().hex[:8]}.png"
                                            download_media(
                                                _rs["images"][0]["url"],
                                                provider_config().platforms["fal"].media_hosts,
                                                _tmp_p,
                                                limit=16 * 1024 * 1024,
                                            )
                                            return _tmp_p.read_bytes()
                                        except Exception:
                                            return None

                                    with ThreadPoolExecutor(max_workers=2) as _ac_pool:
                                        _cand_blobs = [b for b in [f.result() for f in [_ac_pool.submit(_gen_ac_one, n) for n in _nuances_ac]] if b]
                                    if not _cand_blobs:
                                        continue
                                    _win_idx = _pick_best_candidate(_t_name, _t_kind, _cand_blobs)
                                    _ac_bytes = _cand_blobs[_win_idx]
                                    with Image.open(io.BytesIO(_ac_bytes)) as _ac_im:
                                        _ac_w, _ac_h = _ac_im.size
                                    _ac_aid = uuid.uuid4()
                                    _ac_key = f"workspaces/{row.workspace_id}/reference_library/{_ac_aid}.png"
                                    _ac_digest = storage().put(_ac_key, _ac_bytes)
                                    db.add(
                                        Asset(
                                            id=_ac_aid,
                                            workspace_id=row.workspace_id,
                                            created_by_user_id=job.created_by_user_id,
                                            logical_key=_ac_key,
                                            checksum=_ac_digest,
                                            size=len(_ac_bytes),
                                            media_type="image/png",
                                            source="reference-library",
                                        )
                                    )
                                    db.flush()
                                    _ac_rec = {
                                        "id": str(_ac_aid),
                                        "title": f"{_t_name} ({_t_kind} · {_p_style.replace('_', ' ')} · auto-cast)"[:160],
                                        "tags": list(dict.fromkeys([_t_name, _t_kind, f"style:{_p_style}", "auto-cast", "ai-picked"])),
                                        "image_style": _p_style,
                                        "search_query": _t_name,
                                        "source_url": "",
                                        "width": _ac_w,
                                        "height": _ac_h,
                                        "created_at": datetime.now(timezone.utc).isoformat(),
                                    }
                                    _ac_idx = _load_idx_p(row.workspace_id)
                                    _ac_idx.insert(0, _ac_rec)
                                    _save_idx_p(row.workspace_id, _ac_idx)
                                    _by_char_upd[_t_ck] = {
                                        **_existing_st,
                                        "approved_asset_id": str(_ac_aid),
                                        "logical_key": _ac_key,
                                        "kind": _t_kind,
                                    }
                                    if not _p_ref_bytes:
                                        _p_ref_bytes.append(_ac_bytes)
                                        row.checkpoint = {**(row.checkpoint or {}), "hero_portrait_key": _ac_key}
                                except Exception:
                                    pass

                            _p_plan.checkpoint = {
                                **(_p_plan.checkpoint or {}),
                                "casting_by_character": _by_char_upd,
                                "auto_cast_multi_done": True,
                            }
                            _p_plan_cp = dict(_p_plan.checkpoint or {})
                            db.commit()

                    _p_ref_uris = [_p_data_uri(rb, "image/png") for rb in _p_ref_bytes]

                    # Multi-character & iconic-asset per-shot reference map:
                    # each shot gets ONLY the character(s) and locked vehicle/prop/set appearing in that shot,
                    # with explicit indexed labels so Nano Banana locks character faces/bodies AND locks exact vehicle/prop architecture!
                    _p_by_char_uris: list[tuple[list[str], str, str, bool]] = []
                    _p_bp_mc = _p_plan_cp.get("production_blueprint") if isinstance(_p_plan_cp.get("production_blueprint"), dict) else {}
                    _p_iconic_set = {
                        str(x).strip().lower()
                        for x in (_p_plan_cp.get("iconic_assets") or _p_bp_mc.get("iconic_assets") or [])
                        if str(x or "").strip()
                    }
                    _p_casting_map = _p_plan_cp.get("casting_by_character") if isinstance(_p_plan_cp.get("casting_by_character"), dict) else {}
                    if len(_p_casting_map) >= 1:
                        import re as _re_mc
                        for _ck_name, _c_obj in _p_casting_map.items():
                            if not isinstance(_c_obj, dict):
                                continue
                            _c_aid = str(_c_obj.get("approved_asset_id") or "").strip()
                            if not _c_aid:
                                continue
                            try:
                                _c_bytes = materialize(db, uuid.UUID(_c_aid), row.workspace_id, root, f"mcref-{_c_aid[:8]}").read_bytes()
                                _ck_str = str(_ck_name).strip()
                                _ck_low = _ck_str.lower()
                                _c_is_asset = (
                                    _ck_low in _p_iconic_set
                                    or any(
                                        kw in _ck_low
                                        for kw in ("vimana", "chariot", "sword", "weapon", "bow", "palace", "temple", "fortress", "ship", "throne", "dwarkamai", "ashram", "chandrahasa")
                                    )
                                )
                                _c_toks = [
                                    t.lower()
                                    for t in _re_mc.findall(r"[A-Za-z]+", _ck_str)
                                    if len(t) >= 3 and t.lower() not in {"shri", "sri", "lord", "goddess", "saint", "baba", "devi", "mata", "king", "queen"}
                                ]
                                # Ensure vehicle/chariot/ship/palace references match even when a shot says "aerial chariot" or "deck"
                                if _c_is_asset:
                                    if any(w in _ck_low for w in ("vimana", "chariot")):
                                        _c_toks.extend(["chariot", "vimana", "aerial craft", "flying palace", "chariot deck", "balcony"])
                                    elif any(w in _ck_low for w in ("ship", "vessel", "boat")):
                                        _c_toks.extend(["ship", "vessel", "deck"])
                                    elif any(w in _ck_low for w in ("sword", "weapon", "bow")):
                                        _c_toks.extend(["sword", "blade", "weapon", "bow"])
                                    _c_toks = list(dict.fromkeys(_c_toks))
                                if _c_toks:
                                    _p_by_char_uris.append((_c_toks, _p_data_uri(_c_bytes, "image/png"), _ck_str, _c_is_asset))
                            except Exception:
                                pass

                    def _p_shot_has_deity(pos_i: int) -> bool:
                        if not _p_deity_str:
                            return True
                        stxt = str(_tl_p[pos_i].get("llm_image_prompt") or "").lower() if pos_i < len(_tl_p) else ""
                        if not stxt:
                            return True
                        import re as _re_p
                        dtoks = [
                            t.lower()
                            for t in _re_p.findall(r"[A-Za-z]+", _p_deity_str)
                            if len(t) >= 3 and t.lower() not in {"shri", "sri", "lord", "goddess", "saint", "baba"}
                        ]
                        return (not dtoks) or any(tok in stxt for tok in dtoks)

                    _p_prompts = [str(p) for p in (row.payload.get("prompts") or [])]
                    _p_prompt_tweaks = dict((row.checkpoint or {}).get("prompt_tweaks") or {})
                    _p_qa_fixes = dict((row.checkpoint or {}).get("qa_fixes") or {})

                    # Virtual Backlot ("Location / Set Plate Lock"):
                    # Map each distinct scene location to its first generated establishing plate so subsequent shots
                    # in the same location preserve identical environment, foliage, architecture, and sky palette!
                    def _p_loc_key(pos_idx: int) -> str:
                        if pos_idx < len(_tl_p) and isinstance(_tl_p[pos_idx], dict):
                            loc_v = _tl_p[pos_idx].get("location")
                            if isinstance(loc_v, dict) and loc_v:
                                return str(loc_v.get("name") or loc_v.get("place") or loc_v).strip().lower()[:60]
                            if isinstance(loc_v, str) and loc_v.strip():
                                return loc_v.strip().lower()[:60]
                            ch_v = str(_tl_p[pos_idx].get("chapter_label") or "").strip().lower()[:60]
                            if ch_v:
                                return ch_v
                        return "main-location"

                    _loc_plate_uris: dict[str, tuple[int, str]] = {}
                    for _ex_im in sorted(images, key=lambda x: x.position):
                        _lk = _p_loc_key(_ex_im.position)
                        if _lk not in _loc_plate_uris:
                            try:
                                _lb = materialize(db, _ex_im.asset_id, row.workspace_id, root, f"loc-plate-{_ex_im.position}").read_bytes()
                                _loc_plate_uris[_lk] = (_ex_im.position, _p_data_uri(_lb, "image/png"))
                            except Exception:
                                pass

                    _p_img_model_overrides = dict((row.checkpoint or {}).get("image_model_overrides") or {})

                    # Concert Master Band Collage Anchor (generated once per band & cached for reuse!)
                    _concert_collage_uri: str | None = None
                    _concert_collage_bytes: bytes | None = None
                    _is_concert_prod = str(_opts_p.get("production_format") or "").strip().lower() == "concert"
                    if _is_concert_prod and _p_plan is not None:
                        _cc_aid = str(_p_plan_cp.get("concert_collage_asset_id") or "").strip()
                        if not _cc_aid and _p_plan.performer_id:
                            # Reuse existing Master Band Collage from an earlier concert by the same saved Band!
                            _prior_band_plans = list(
                                db.scalars(
                                    select(CreativePlan)
                                    .where(
                                        CreativePlan.workspace_id == row.workspace_id,
                                        CreativePlan.performer_id == _p_plan.performer_id,
                                        CreativePlan.id != _p_plan.id,
                                    )
                                    .order_by(CreativePlan.created_at.desc())
                                    .limit(5)
                                )
                            )
                            for _pbp in _prior_band_plans:
                                _pb_cp = _pbp.checkpoint if isinstance(_pbp.checkpoint, dict) else {}
                                if _pb_cp.get("concert_collage_asset_id"):
                                    _cc_aid = str(_pb_cp["concert_collage_asset_id"]).strip()
                                    break
                        if _cc_aid:
                            try:
                                _cc_b = materialize(db, uuid.UUID(_cc_aid), row.workspace_id, root, "concert-collage").read_bytes()
                                _concert_collage_bytes = _cc_b
                                _concert_collage_uri = _p_data_uri(_cc_b, "image/png")
                            except Exception:
                                _concert_collage_bytes = None
                                _concert_collage_uri = None
                        if not _concert_collage_uri:
                            try:
                                _bp_cc = _p_plan_cp.get("production_blueprint") if isinstance(_p_plan_cp.get("production_blueprint"), dict) else {}
                                _b_name_cc = str(_bp_cc.get("band_name") or _bp_cc.get("opening_title_card") or "Live Concert Band").strip()
                                _chars_cc = [c for c in (_bp_cc.get("characters") or []) if isinstance(c, dict) and c.get("name")]
                                _mem_desc = "; ".join(
                                    f"{c.get('name')} ({c.get('role','')}, {c.get('age','')}, {c.get('physique_and_features','')}, wearing {c.get('wardrobe_and_ornaments','')}, holding {c.get('signature_props','')})"
                                    for c in _chars_cc[:6]
                                )
                                _collage_prompt = (
                                    f"High-energy 16:9 live concert band photo collage & Polaroid cast board for '{_b_name_cc}'. "
                                    f"Featuring the EXACT same band members across every photo panel in the collage: {_mem_desc}. "
                                    f"Layout: central wide live-stage action photo of the full band performing under vibrant concert stage lights & pure abstract geometric neon LED equalizer/starburst backdrop (strictly NO text, NO letters, NO words on LED screens!), "
                                    f"surrounded by taped Polaroid group portrait showing all members clearly face-forward in their exact concert outfits and candid action close-ups (DJ decks, vocalist singing, percussionist playing, guitarist shredding, band high-fiving, roaring crowd). "
                                    f"Ultra-photorealistic 35mm live concert photography, crisp clear faces, zero AI distortion."
                                )
                                _cc_bytes: bytes | None = None
                                if _p_engine != "openai":
                                    try:
                                        _cc_task = submit_fal(
                                            key,
                                            "fal-ai/nano-banana-pro",
                                            {"prompt": _collage_prompt[:1900], "aspect_ratio": "16:9", "num_images": 1, "output_format": "png"},
                                        )
                                        for _ in range(90):
                                            _cc_resp = poll_fal(key, "fal-ai/nano-banana-pro", _cc_task)
                                            if _cc_resp and (_cc_resp.get("images") or []):
                                                _cc_tmp = root / "concert-collage-gen.png"
                                                download_media(_cc_resp["images"][0]["url"], provider_config().platforms["fal"].media_hosts, _cc_tmp, limit=32 * 1024 * 1024)
                                                _cc_bytes = _cc_tmp.read_bytes()
                                                break
                                            time.sleep(1.5)
                                    except Exception:
                                        _cc_bytes = None
                                if not _cc_bytes:
                                    _cfg_cc = provider_config()
                                    _oa_cc = _cfg_cc.platforms.get("openai")
                                    _oa_cc_k = _oa_cc.api_key.get_secret_value() if (_oa_cc and _oa_cc.api_key) else ""
                                    if _oa_cc_k:
                                        _oa_cc_m = next(
                                            (r.model for r in _cfg_cc.roles.values() if r.platform == "openai" and r.model and ("image" in r.model or "dall-e" in r.model)),
                                            "gpt-image-2.6-sunburst",
                                        )
                                        _cc_bytes = submit_image_openai(_oa_cc_k, _oa_cc_m, _collage_prompt[:3500], [], quality="medium")
                                if _cc_bytes:
                                    _cc_lkey = f"workspaces/{row.workspace_id}/plans/{_p_plan.id}/concert-band-collage.png"
                                    storage().put(_cc_lkey, _cc_bytes)
                                    _cc_asset = db.scalar(select(Asset).where(Asset.logical_key == _cc_lkey))
                                    if not _cc_asset:
                                        _cc_asset = Asset(
                                            workspace_id=row.workspace_id,
                                            created_by_user_id=row.created_by_user_id,
                                            logical_key=_cc_lkey,
                                            checksum=hashlib.sha256(_cc_bytes).hexdigest(),
                                            size=len(_cc_bytes),
                                            media_type="image/png",
                                            source="concert-band-collage",
                                        )
                                        db.add(_cc_asset)
                                        db.flush()
                                    _p_plan.checkpoint = {
                                        **(_p_plan.checkpoint or {}),
                                        "concert_collage_asset_id": str(_cc_asset.id),
                                        "approved_casting_asset_id": str(_cc_asset.id),
                                    }
                                    db.commit()
                                    _concert_collage_bytes = _cc_bytes
                                    _concert_collage_uri = _p_data_uri(_cc_bytes, "image/png")
                            except Exception:
                                _concert_collage_bytes = None
                                _concert_collage_uri = None

                    # Extract concrete Stage Hero wardrobe + venue lighting text ONCE per Stage Hero SHA
                    # (cached on row.checkpoint — never commit _p_plan mid-transaction to avoid workspace_budgets deadlocks!)
                    _sh_vision_lock: dict = {}
                    if _is_concert_prod and _concert_collage_bytes:
                        _sh_sha = hashlib.sha256(_concert_collage_bytes).hexdigest()[:16]
                        _cached_vl = (row.checkpoint or {}).get("stage_hero_vision_lock")
                        if isinstance(_cached_vl, dict) and _cached_vl.get("sha") == _sh_sha and _cached_vl.get("venue_lighting"):
                            _sh_vision_lock = _cached_vl
                        else:
                            _bp_vl = ((_p_plan.checkpoint or {}).get("production_blueprint") or {}) if _p_plan is not None else {}
                            _m_names_vl = [str(c.get("name") or "").strip() for c in (_bp_vl.get("characters") or []) if isinstance(c, dict) and c.get("name")]
                            _ext_vl = _extract_stage_hero_vision_lock(_concert_collage_bytes, _m_names_vl)
                            if _ext_vl:
                                _sh_vision_lock = {**_ext_vl, "sha": _sh_sha}
                                row.checkpoint = {**(row.checkpoint or {}), "stage_hero_vision_lock": _sh_vision_lock}

                    # Build & cache the 360° Locked Concert Venue Pack (Plate 2: Reverse Arena, Plate 3: 45° Side-Wing Stage, Plate 4: Back-of-Arena Aerial)
                    # chained visually from Plate 1 (Front Stage Hero) so ALL 12-16 camera angles share ONE identical stadium, LED wall, and lighting palette!
                    _venue_plate_uris: dict[str, str] = {}
                    if _is_concert_prod and _concert_collage_uri and _concert_collage_bytes:
                        _vp_sha = hashlib.sha256(_concert_collage_bytes).hexdigest()[:16]
                        _cached_vp = (row.checkpoint or {}).get("concert_venue_plates")
                        _vp_aids: dict[str, str] = (
                            dict(_cached_vp.get("plates") or {})
                            if (isinstance(_cached_vp, dict) and _cached_vp.get("sha") == _vp_sha)
                            else {}
                        )
                        _aud_sel_vp = (_p_plan.selection if (_p_plan is not None and isinstance(_p_plan.selection, dict)) else {})
                        _aud_lm_vp = {
                            "te": "Telugu / South Indian", "ta": "Tamil / South Indian", "kn": "Kannada / South Indian",
                            "ml": "Malayalam / South Indian", "hi": "Hindi / Indian", "pa": "Punjabi / Indian",
                            "bn": "Bengali / Indian", "mr": "Marathi / Indian", "gu": "Gujarati / Indian",
                            "sa": "Indian", "es": "Latin / Hispanic", "ko": "Korean", "ja": "Japanese",
                        }
                        _aud_c_vp = _aud_lm_vp.get(str(_aud_sel_vp.get("language") or "").strip().lower()) or str(_aud_sel_vp.get("culture") or "").strip() or "local regional"
                        _vl_txt_vp = str(_sh_vision_lock.get("venue_lighting") or "").strip()
                        _fal_k_vp = provider_config().platforms["fal"].api_key.get_secret_value() if ("fal" in provider_config().platforms and provider_config().platforms["fal"].api_key) else ""
                        _fal_h_vp = set(provider_config().platforms["fal"].media_hosts) if "fal" in provider_config().platforms else set()

                        def _load_or_gen_plate(p_key: str, p_prompt: str, ref_uris_p: list[str]) -> str | None:
                            _ex_aid_s = _vp_aids.get(p_key)
                            if _ex_aid_s:
                                try:
                                    _pb = materialize(db, uuid.UUID(_ex_aid_s), row.workspace_id, root, f"venue-plate-{p_key}").read_bytes()
                                    if len(_pb) > 10000:
                                        return _p_data_uri(_pb, "image/png")
                                except Exception:
                                    pass
                            if not _fal_k_vp:
                                return None
                            try:
                                _req_vp = submit_fal(
                                    _fal_k_vp,
                                    "fal-ai/nano-banana/edit",
                                    {
                                        "prompt": p_prompt[:2200],
                                        "image_urls": ref_uris_p,
                                        "aspect_ratio": "16:9",
                                        "num_images": 1,
                                        "output_format": "png",
                                    },
                                )
                                _t_vp = time.monotonic()
                                while time.monotonic() - _t_vp < 65.0:
                                    time.sleep(2.5)
                                    _res_vp = poll_fal(_fal_k_vp, "fal-ai/nano-banana/edit", _req_vp)
                                    if _res_vp and (_res_vp.get("images") or []):
                                        _vp_f = root / f"venue-plate-{p_key}.png"
                                        download_media(_res_vp["images"][0]["url"], _fal_h_vp, _vp_f, limit=32 * 1024 * 1024)
                                        _vp_b = _vp_f.read_bytes()
                                        if len(_vp_b) > 10000:
                                            _vp_aid = uuid.uuid5(row.id, f"venue-plate-{p_key}-{_vp_sha}")
                                            _vp_lkey = f"workspaces/{row.workspace_id}/song-videos/{row.id}/venue-plate-{p_key}-{_vp_sha}.png"
                                            if not db.get(Asset, _vp_aid):
                                                storage().put(_vp_lkey, _vp_b)
                                                save_asset(db, job, _vp_f, _vp_lkey, _vp_aid, "image/png", "concert-venue-plate")
                                            _vp_aids[p_key] = str(_vp_aid)
                                            return _p_data_uri(_vp_b, "image/png")
                                        break
                            except Exception as _vp_exc:
                                print(f"[concert-360] plate {p_key} warn: {_vp_exc!r}", flush=True)
                            return None

                        _p2_uri = _load_or_gen_plate(
                            "reverse_arena",
                            f"REVERSE 180-DEGREE ARENA VIEW FROM THE STAGE EDGE LOOKING OUT INTO THE AUDIENCE of this EXACT SAME concert venue (match Ref 1's EXACT lighting colors, laser beam hues, truss lighting & atmosphere: {_vl_txt_vp}). STRICTLY ZERO stage, ZERO band members, ZERO instruments in frame — show ONLY the packed multi-tier arena balconies, rafters, glowing phone flashlights, sweeping colorful laser beams from behind the camera, and thousands of ecstatic authentic {_aud_c_vp} concertgoers facing TOWARD the camera cheering & clapping! ZERO readable text.",
                            [_concert_collage_uri],
                        )
                        if _p2_uri:
                            _venue_plate_uris["reverse_arena"] = _p2_uri
                        _p3_uri = _load_or_gen_plate(
                            "side_wing_stage",
                            f"45-DEGREE OFF-AXIS STAGE-WING ARCHITECTURAL VIEW OF THIS EXACT SAME CONCERT STAGE (match Ref 1's EXACT LED backdrop pattern, lighting colors, trusses, haze & stage floor: {_vl_txt_vp}), photographed from the FAR LEFT STAGE WING looking diagonally across the stage floor toward the opposite side & arena edge! Keep the stage empty/minimal silhouettes so band members can be placed cleanly on this exact 45-degree diagonal stage perspective. ZERO readable text.",
                            [_concert_collage_uri],
                        )
                        if _p3_uri:
                            _venue_plate_uris["side_wing_stage"] = _p3_uri
                        _p4_refs = [_concert_collage_uri, _p2_uri] if _p2_uri else [_concert_collage_uri]
                        _p4_uri = _load_or_gen_plate(
                            "aerial_back",
                            f"HIGH-ALTITUDE BACK-OF-ARENA AERIAL DRONE VIEW OF THIS EXACT SAME CONCERT ARENA (combine Ref 1's EXACT glowing stage & LED wall design in the far distance with Ref 2's EXACT packed arena balconies & {_aud_c_vp} crowd in the foreground! Venue palette: {_vl_txt_vp}). Camera positioned high in the back rafters looking over a massive sea of cheering {_aud_c_vp} fans & phone flashlights toward the distant glowing stage with sweeping laser shafts. ZERO readable text.",
                            _p4_refs,
                        )
                        if _p4_uri:
                            _venue_plate_uris["aerial_back"] = _p4_uri
                        if _vp_aids:
                            row.checkpoint = {
                                **(row.checkpoint or {}),
                                "concert_venue_plates": {"sha": _vp_sha, "plates": _vp_aids},
                            }

                    # ── AUDIO-DRIVEN CONCERT INSTRUMENT-SYNC TIMELINE ─────────
                    # Listen to the actual generated Suno audio with Gemini 2.5 Flash Audio so EVERY
                    # concert shot is bound to an exact [start_sec, end_sec] musical window and spotlights
                    # the EXACT band member whose instrument is playing at that timestamp!
                    _concert_inst_timeline: list[dict] = []
                    if _is_concert_prod and _p_prompts:
                        _cached_tl = (row.checkpoint or {}).get("concert_instrument_timeline") or (
                            (_p_plan.checkpoint or {}).get("concert_instrument_timeline") if _p_plan else None
                        )
                        _has_audio_l3_tl = isinstance(_cached_tl, list) and len(_cached_tl) >= 2 and any(
                            isinstance(x, dict) and (x.get("camera_type") or x.get("image_prompt"))
                            for x in _cached_tl
                        )
                        if _has_audio_l3_tl:
                            # ALWAYS honor Audio-Directed Layer 3's exact camera plan (including crowd, interior_stage,
                            # vocal_closeup with native-script sung_lyrics & vocal_delivery) — NEVER overwrite it with legacy fallback!
                            _concert_inst_timeline = _cached_tl
                            _l3_img_ps = [str(x.get("image_prompt") or "").strip() for x in _cached_tl if isinstance(x, dict)]
                            if any(_l3_img_ps) and len(_l3_img_ps) == len(_cached_tl):
                                _p_prompts = [p or (_p_prompts[min(i, len(_p_prompts) - 1)] if _p_prompts else "") for i, p in enumerate(_l3_img_ps)]
                        elif isinstance(_cached_tl, list) and len(_cached_tl) == len(_p_prompts):
                            _concert_inst_timeline = _cached_tl
                        else:
                            try:
                                from musicstudio.cinema_polish import analyze_concert_instrument_timeline

                                _g_plat_ci = provider_config().platforms.get("gemini")
                                _g_key_ci = _g_plat_ci.api_key.get_secret_value() if (_g_plat_ci and _g_plat_ci.api_key) else ""
                                if _g_key_ci and version and version.asset_id:
                                    _ci_audio_path = materialize(db, version.asset_id, row.workspace_id, root, "concert-sync-audio")
                                    # Build band roster from saved member portraits or blueprint characters
                                    _ci_roster: list[dict] = []
                                    _ci_cp_members = (_p_plan.checkpoint or {}).get("concert_band_members") if _p_plan else None
                                    if isinstance(_ci_cp_members, list) and _ci_cp_members:
                                        for _cm in _ci_cp_members:
                                            if isinstance(_cm, dict) and str(_cm.get("name") or "").strip():
                                                _ci_roster.append({
                                                    "name": str(_cm.get("name") or "").strip(),
                                                    "role": str(_cm.get("role") or "Band Member").strip(),
                                                })
                                    if not _ci_roster and _p_plan:
                                        _bp_ci = (_p_plan.checkpoint or {}).get("production_blueprint") or {}
                                        if not (isinstance(_bp_ci, dict) and _bp_ci.get("characters")):
                                            for _st_ci in ((_p_plan.checkpoint or {}).get("pipeline_steps") or []):
                                                if isinstance(_st_ci, dict) and isinstance(_st_ci.get("output"), dict) and _st_ci["output"].get("characters"):
                                                    _bp_ci = _st_ci["output"]
                                                    break
                                        for _ch_ci in (_bp_ci.get("characters") or []):
                                            if isinstance(_ch_ci, dict) and str(_ch_ci.get("name") or "").strip():
                                                _ci_roster.append({
                                                    "name": str(_ch_ci.get("name") or "").strip(),
                                                    "role": str(_ch_ci.get("role") or _ch_ci.get("instrument") or "Band Member").strip(),
                                                })
                                    _ci_dur = float(row.payload.get("duration_seconds") or 60.0)
                                    _concert_inst_timeline = analyze_concert_instrument_timeline(
                                        audio_path=_ci_audio_path,
                                        duration_seconds=_ci_dur,
                                        scene_count=len(_p_prompts),
                                        band_members=_ci_roster,
                                        gemini_api_key=_g_key_ci,
                                    )
                                    if _concert_inst_timeline:
                                        row.checkpoint = {
                                            **(row.checkpoint or {}),
                                            "concert_instrument_timeline": _concert_inst_timeline,
                                        }
                                        if _p_plan is not None:
                                            _p_plan.checkpoint = {
                                                **(_p_plan.checkpoint or {}),
                                                "concert_instrument_timeline": _concert_inst_timeline,
                                            }
                                        db.commit()
                            except Exception:
                                _concert_inst_timeline = []

                    # Load locked solid-background 3-angle turnarounds + studio portraits for each concert band member
                    # AND automatically stitch a $0 PIL Master Band + Stage Contact Sheet (Stage Hero on top + crisp member portraits below)
                    # so EVERY concert image sees BOTH the exact venue lighting AND every member's large, crisp face/outfit/instrument!
                    _concert_member_turnarounds: list[tuple[str, str, str, str]] = []  # (name_low, role_low, display_name, data_uri)
                    _concert_member_portrait_bytes: list[bytes] = []
                    if _is_concert_prod and _p_plan is not None:
                        for _cm_ref in ((_p_plan.checkpoint or {}).get("concert_band_members") or []):
                            if not isinstance(_cm_ref, dict):
                                continue
                            _cm_nm = str(_cm_ref.get("name") or "").strip()
                            _cm_rl = str(_cm_ref.get("role") or "").strip()
                            _cm_hero_aid = str(_cm_ref.get("asset_id") or "").strip()
                            _cm_ta_aid = str(_cm_ref.get("turnaround_asset_id") or _cm_hero_aid).strip()
                            if _cm_hero_aid:
                                try:
                                    _concert_member_portrait_bytes.append(
                                        materialize(db, uuid.UUID(_cm_hero_aid), row.workspace_id, root, f"cmh-{_cm_hero_aid[:8]}").read_bytes()
                                    )
                                except Exception:
                                    pass
                            if _cm_nm and _cm_ta_aid:
                                try:
                                    _cm_b = materialize(db, uuid.UUID(_cm_ta_aid), row.workspace_id, root, f"cm-{_cm_ta_aid[:8]}").read_bytes()
                                    _concert_member_turnarounds.append(
                                        (_cm_nm.lower(), _cm_rl.lower(), f"{_cm_nm} ({_cm_rl})" if _cm_rl else _cm_nm, _p_data_uri(_cm_b, "image/png"))
                                    )
                                except Exception:
                                    pass
                    # Keep _concert_collage_uri as the PURE 16:9 Stage Hero photograph (do NOT paste old-outfit studio
                    # portraits underneath it, because conflicting outfits in the same reference image cause Nano Banana
                    # to flip band members back into their old studio outfits on later shots!). Face likeness is already
                    # supplied cleanly by the per-member 3-angle turnaround references below.

                    def _match_concert_member_ref(hay: str, nm_low: str, rl_low: str) -> bool:
                        if nm_low and len(nm_low) >= 2 and nm_low in hay:
                            return True
                        # Role / instrument synonym matching so generic labels ('Lead Singer' vs 'Lead Vocalist') never miss!
                        _syn_groups = (
                            ("vocal", "singer", "mic", "frontman", "frontwoman"),
                            ("guitar", "guitarist"),
                            ("bass", "bassist"),
                            ("drum", "drummer", "thavil", "dappu", "dhol", "tabla", "mridangam", "percussion"),
                            ("keyboard", "synth", "synthesizer", "piano"),
                            ("dj", "turntable", "console", "electronic", "mixer"),
                            ("flute", "bansuri", "violin", "veena", "sitar"),
                        )
                        _member_blob = f"{nm_low} {rl_low}"
                        for _grp in _syn_groups:
                            if any(k in _member_blob for k in _grp) and any(k in hay for k in _grp):
                                return True
                        return False

                    def _p_build_req(pos_i: int) -> tuple[str, dict]:
                        base_p = _p_prompts[pos_i]
                        _ci_win = _concert_inst_timeline[pos_i] if (0 <= pos_i < len(_concert_inst_timeline)) else None
                        if _ci_win:
                            _fm_list = _ci_win.get("featured_members") or ["Full Band"]
                            _fm_str = ", ".join(str(x) for x in _fm_list)
                            _dom_inst = str(_ci_win.get("dominant_instrument") or "live concert performance").strip()
                            _mus_mom = str(_ci_win.get("musical_moment") or "").strip()
                            _img_cue = str(_ci_win.get("image_prompt") or _ci_win.get("camera_action_cue") or "").strip()
                            _venue_lock = str((_p_plan.checkpoint or {}).get("concert_venue_setting") or "").strip() if _p_plan else ""
                            base_p = (
                                f"ARRI Alexa 35mm live-action concert photograph — AUDIO-SYNCED MOMENT ({float(_ci_win.get('start_sec') or 0):.1f}s-{float(_ci_win.get('end_sec') or 0):.1f}s · {_dom_inst.upper()}): "
                                f"SPOTLIGHT {_fm_str} performing {_dom_inst} right on the beat ({_mus_mom}). "
                                f"CAMERA FRAMING: {_img_cue}. "
                                f"STRICT BAND ROSTER, ONE-INSTRUMENT & WARDROBE LOCK: Depict ONLY the exact band members visually shown in Ref 1 Contact Sheet & Ref 2 (EXACT face, hairstyle, outfit color/fabric, and ONE single signature instrument) — NEVER invent or add any extra uncast singer or musician on stage, NEVER change outfit colors, NEVER switch instruments, and NEVER introduce uncast instruments! "
                                f"GROUNDED NATURAL STAGE PERFORMANCE: musicians stand firmly with both feet planted on the stage floor or sit naturally at their drums/keyboard — strictly NO mid-air jumping, NO leaping off the ground, NO floating poses! "
                                f"ON-STAGE CAMERA & SPATIAL RULE: ALL band members MUST perform together ON the concert stage floor (NEVER place any band member down in the audience or separated from the rest of the band by the crowd!). For solo/medium close-ups, place the camera ON THE STAGE beside or in front of the musician looking across the stage or out past them toward the crowd below the stage edge. "
                                f"STRICT VENUE, TIME-OF-DAY & LIGHTING LOCK: Match the EXACT same concert venue, sky/ceiling, time of day, color temperature, stage architecture, backdrop, and crowd atmosphere visually shown in the TOP Stage Hero panel of Ref 1"
                                f"{(' (' + _venue_lock + ')') if _venue_lock else ''} — NEVER switch between outdoor daylight/sunset and dark indoor neon lighting across shots of the same concert (strictly NO readable text/signage, NO collage borders, NO split-screen)."
                            )
                        _tweak_i = str(_p_prompt_tweaks.get(str(pos_i)) or "").strip()
                        _qafix_i = str(_p_qa_fixes.get(str(pos_i)) or "").strip()
                        if _qafix_i:
                            base_p = f"FIX THIS QUALITY DEFECT FROM PREVIOUS TAKE ({_qafix_i}). {base_p}"
                        if _tweak_i:
                            base_p = (
                                f"DIRECTOR OVERRIDE FOR THIS SHOT (HIGHEST PRIORITY — OVERRIDE ANY CONFLICTING FRAMING/WALLS/POSE BELOW): "
                                f"{_tweak_i}. {base_p}"
                            )
                        # Pick per-shot character & iconic-asset reference(s) when multiple references are locked
                        shot_uris: list[str] = []
                        shot_ref_meta: list[tuple[str, str]] = []  # (label, kind: "character"|"asset"|"location"|"concert_collage")
                        _concert_solo_member = ""
                        _concert_cam_kind = ""
                        if _concert_collage_uri:
                            _fm_list = [str(x).strip() for x in ((_ci_win or {}).get("featured_members") or []) if str(x).strip()]
                            _dom_inst_s = str((_ci_win or {}).get("dominant_instrument") or "").strip().lower()
                            _concert_cam_kind = str((_ci_win or {}).get("camera_type") or "").strip().lower()
                            if (
                                len(_fm_list) == 1
                                and _fm_list[0].lower() not in {"full band", "band", "crowd", "audience", "all", "ensemble", "stage"}
                                and _concert_cam_kind not in {"wide_band", "crowd", "interior_stage"}
                            ):
                                _concert_solo_member = _fm_list[0]
                            elif _concert_cam_kind == "vocal_closeup" and _fm_list:
                                _concert_solo_member = _fm_list[0]

                            # For SOLO concert shots (especially vocal close-ups), put the solo member's 3-angle reference FIRST
                            # so Nano Banana frames tightly on ONLY that 1 person instead of cloning the 4-person wide Stage Hero!
                            _matched_ta_uris: list[tuple[str, str]] = []
                            if _concert_member_turnarounds:
                                _match_hay = (
                                    " ".join([
                                        " ".join(x.lower() for x in _fm_list),
                                        _dom_inst_s,
                                        str((_ci_win or {}).get("image_prompt") or "").lower(),
                                    ])
                                    if _ci_win
                                    else base_p.lower()
                                )
                                for _cm_low, _cm_rl_low, _cm_disp, _cm_uri in _concert_member_turnarounds:
                                    if _match_concert_member_ref(_match_hay, _cm_low, _cm_rl_low):
                                        _matched_ta_uris.append((_cm_disp, _cm_uri))
                                        if len(_matched_ta_uris) >= (1 if _concert_solo_member else 2):
                                            break

                            # True Camera-Type-Specific Composition & Reference Ordering (ZERO Stage Hero Canvas Cloning!):
                            # Passing the 4-person 16:9 Stage Hero image into nano-banana/edit causes it to paste foreground
                            # performers ON TOP of the 4-person background (double people!) or copy the flat front-on angle.
                            # Instead, use our Vision-extracted Stage Hero outfit & venue lighting text:
                            # - `crowd`, `interior_stage`, `climax_crane` (aerial back-of-arena / rear-stage): PURE text-to-image (shot_uris=[])!
                            # - `vocal_closeup` & `instrument`: ONLY that solo performer's 4-pose sheet (NO 4-person Stage Hero canvas!)
                            # - `duo_chemistry`: ONLY the 2 featured performers' 4-pose sheets (NO 4-person Stage Hero canvas!)
                            # - `wide_band` / `climax_orbit`: Stage Hero + member refs with strict instrument & angle lock!
                            _sh_venue_txt = str(_sh_vision_lock.get("venue_lighting") or "").strip()
                            _sh_members_map = _sh_vision_lock.get("members") if isinstance(_sh_vision_lock.get("members"), dict) else {}

                            def _lookup_sh_outfit(m_name: str) -> str:
                                ml = (m_name or "").strip().lower()
                                if not ml or not _sh_members_map:
                                    return ""
                                for k_m, v_m in _sh_members_map.items():
                                    kl = str(k_m).strip().lower()
                                    if kl == ml or ml in kl or kl in ml:
                                        return str(v_m or "").strip()
                                return ""

                            _is_pure_aerial_or_reverse = (
                                _concert_cam_kind in {"crowd", "interior_stage", "climax_crane"}
                                or (
                                    _concert_cam_kind == "climax_orbit"
                                    and any(k in base_p.lower() for k in ("rear-stage", "behind the band", "aerial", "drone", "back of the"))
                                )
                            )
                            if _is_pure_aerial_or_reverse:
                                # Route to the EXACT Locked 360° Venue Plate (Plate 2 Reverse Arena / Plate 4 Aerial Back)
                                # so EVERY reverse, crowd, and aerial shot shares the EXACT SAME stadium, balconies, and lighting palette!
                                _aud_sel_t2i = (_p_plan.selection if (_p_plan is not None and isinstance(_p_plan.selection, dict)) else {})
                                _aud_lm_t2i = {
                                    "te": "Telugu / South Indian", "ta": "Tamil / South Indian", "kn": "Kannada / South Indian",
                                    "ml": "Malayalam / South Indian", "hi": "Hindi / Indian", "pa": "Punjabi / Indian",
                                    "bn": "Bengali / Indian", "mr": "Marathi / Indian", "gu": "Gujarati / Indian",
                                    "sa": "Indian", "es": "Latin / Hispanic", "ko": "Korean", "ja": "Japanese",
                                }
                                _aud_c_t2i = _aud_lm_t2i.get(str(_aud_sel_t2i.get("language") or "").strip().lower()) or str(_aud_sel_t2i.get("culture") or "").strip() or "local regional"
                                _venue_t2i = f" EXACT VENUE & LIGHTING PALETTE (match this concert's stage): {_sh_venue_txt} ZERO readable text or letters on any screen!" if _sh_venue_txt else " ZERO readable text or letters on any screen!"
                                if _concert_cam_kind == "crowd":
                                    if _venue_plate_uris.get("reverse_arena"):
                                        shot_uris = [_venue_plate_uris["reverse_arena"]]
                                        shot_ref_meta = [("Locked 360° Reverse Arena & Cultural Crowd Plate", "location")]
                                    else:
                                        shot_uris = []
                                        shot_ref_meta = []
                                    base_p = (
                                        f"CAMERA POSITIONED AT THE FRONT BARRICADE LOOKING OUT INTO THIS EXACT LOCKED ARENA AUDIENCE — PURE CROWD REACTION SHOT ONLY (STRICTLY ZERO stage, ZERO band members, ZERO singers, ZERO microphones, ZERO musical instruments anywhere in frame! Match Ref 1's exact arena balconies, lighting colors, and laser beams!). "
                                        f"AUTHENTIC CULTURAL AUDIENCE MANDATE: Every cheering front-row and arena concertgoer MUST be authentic {_aud_c_t2i} young adults & families wearing natural stylish modern local/Indo-western concert attire matching {_aud_c_t2i} culture — ecstatic fans facing TOWARD the camera, smiling, singing along & clapping overhead with floating confetti!"
                                    )
                                elif _concert_cam_kind == "interior_stage":
                                    if _venue_plate_uris.get("reverse_arena"):
                                        shot_uris = [_venue_plate_uris["reverse_arena"]]
                                        shot_ref_meta = [("Locked 360° Reverse Arena Plate", "location")]
                                    else:
                                        shot_uris = []
                                        shot_ref_meta = []
                                    base_p = (
                                        f"UPSTAGE BEHIND-THE-BAND REVERSE ANGLE LOOKING OUT INTO THIS EXACT LOCKED ARENA CROWD (camera placed behind the band's backs looking past their dark backlit silhouettes OUT over Ref 1's exact massive cheering ocean of authentic {_aud_c_t2i} concertgoers, glowing phone flashlights, and soaring arena tiers — STRICTLY NO LED backdrop wall in front of the band, because the LED wall is behind the camera!): "
                                        + base_p + _venue_t2i
                                    )
                                else:
                                    _aer_plate = _venue_plate_uris.get("aerial_back") or _venue_plate_uris.get("reverse_arena")
                                    if _aer_plate:
                                        shot_uris = [_aer_plate]
                                        shot_ref_meta = [("Locked 360° Back-of-Arena Aerial Plate", "location")]
                                    else:
                                        shot_uris = []
                                        shot_ref_meta = []
                                    base_p = (
                                        f"BREATHTAKING ELEVATED AERIAL DRONE / BACK-OF-ARENA SWEEPING PERSPECTIVE INSIDE THIS EXACT LOCKED ARENA (match Ref 1's exact stadium architecture, lighting colors, and distant glowing stage! Camera positioned HIGH UP at the back of the packed stadium looking forward across thousands of cheering {_aud_c_t2i} audience hands & glowing phone flashlights toward the distant glowing concert stage in epic 3D depth — ONLY tiny silhouetted performers on the far stage, NEVER random close-up strangers or mismatched outfits!): "
                                        + base_p + _venue_t2i
                                    )
                            elif _concert_cam_kind == "duo_chemistry" and _matched_ta_uris:
                                for _cm_disp_d, _cm_uri_d in _matched_ta_uris[:2]:
                                    if _cm_uri_d not in shot_uris:
                                        shot_uris.append(_cm_uri_d)
                                        shot_ref_meta.append((f"{_cm_disp_d} (DUO 2-SHOT SUBJECT — Face Likeness ONLY)", "character"))
                            elif _concert_solo_member and _matched_ta_uris:
                                _cm_disp0, _cm_uri0 = _matched_ta_uris[0]
                                shot_uris.append(_cm_uri0)
                                shot_ref_meta.append((f"{_cm_disp0} (PRIMARY SOLO SUBJECT — Face Likeness ONLY)", "character"))
                            else:
                                # For wide_band (Stage-Left/Right Wing 45° diagonals) and climax_orbit:
                                # Anchor to Plate 3 (Locked 45° Side-Wing Stage Plate) + individual band member 4-pose sheets
                                # so the EXACT SAME stage, LED wall, and lighting palette stay 100% locked while rotating 45° off-axis!
                                if _venue_plate_uris.get("side_wing_stage"):
                                    shot_uris.append(_venue_plate_uris["side_wing_stage"])
                                    shot_ref_meta.append(("Locked 360° 45-Degree Side-Wing Stage Plate", "location"))
                                if _concert_member_turnarounds:
                                    _max_mem_wb = 3 if shot_uris else 4
                                    for _, _, _cm_disp, _cm_uri in _concert_member_turnarounds[:_max_mem_wb]:
                                        if _cm_uri not in shot_uris:
                                            shot_uris.append(_cm_uri)
                                            shot_ref_meta.append((f"{_cm_disp} (Face Likeness ONLY — wear Stage Hero outfit)", "character"))
                                elif not shot_uris:
                                    shot_uris.append(_concert_collage_uri)
                                    shot_ref_meta.append(("Concert Stage & Band Cast Contact Sheet", "concert_collage"))
                        elif len(_p_by_char_uris) >= 2:
                            _low_p = base_p.lower()
                            for _toks_c, _uri_c, _label_c, _is_asset_c in _p_by_char_uris:
                                if any(t in _low_p for t in _toks_c):
                                    shot_uris.append(_uri_c)
                                    shot_ref_meta.append((_label_c, "asset" if _is_asset_c else "character"))
                            shot_uris = shot_uris[:3]
                            shot_ref_meta = shot_ref_meta[:3]
                        elif _p_ref_uris and ((not _p_is_live) or _p_shot_has_deity(pos_i)):
                            shot_uris = list(_p_ref_uris[:4])
                        # Keep ONLY Character Turnaround Sheets & Iconic Asset/Vehicle references in shot_uris;
                        # do NOT inject an earlier shot's full 16:9 frame as a location plate into nano-banana/edit or flux-2/edit,
                        # because image-edit models clone the earlier shot's exact camera angle & blocking instead of creating fresh compositions!
                        if shot_uris:
                            # Put the ACTUAL SCENE ACTION FIRST so the model executes the exact sky setting,
                            # kinetic combat, and emotional expressions instead of pasting static studio portraits!
                            # Explicitly index every reference image and distinguish Character (face/body only)
                            # vs Iconic Asset/Vehicle (STRICT exact architecture) vs Location Set Plate (environment lock).
                            if shot_ref_meta:
                                _ref_labels: list[str] = []
                                _has_asset_ref = False
                                for _r_idx, (_r_name, _r_kind) in enumerate(shot_ref_meta, start=1):
                                    if _r_kind == "asset":
                                        _has_asset_ref = True
                                        _ref_labels.append(
                                            f"Ref {_r_idx}={_r_name} (EXACT locked vehicle/object architecture, silhouette, carved structure & materials — keep identical across every shot, illuminated naturally by scene light)"
                                        )
                                    elif _r_kind == "concert_venue_only":
                                        _ref_labels.append(
                                            f"Ref {_r_idx}={_r_name} (VENUE COLOR & LIGHTING PALETTE ONLY — shoot a BRAND-NEW reverse-angle cheering arena crowd / overhead concert laser / phone-flashlights shot inside THIS exact venue! DO NOT copy Ref {_r_idx}'s front-on wide band lineup; keep ZERO text on LED walls!)"
                                        )
                                    elif _r_kind == "concert_collage":
                                        if _concert_solo_member and _concert_cam_kind == "vocal_closeup":
                                            _ref_labels.append(
                                                f"Ref {_r_idx}={_r_name} (OUTFIT, EYEWEAR & STAGE BOKEH COLOR REFERENCE ONLY — dress {_concert_solo_member} in their EXACT outfit & eyewear from Ref {_r_idx}, but DO NOT copy Ref {_r_idx}'s wide front-on framing! Shoot a BRAND-NEW tight 85mm f/1.4 chest-up / head-and-shoulders 3/4-angle close-up on {_concert_solo_member} with creamy, HEAVILY OUT-OF-FOCUS bokeh concert lasers & soft defocused silhouettes behind them! Hold the handheld microphone SLIGHTLY BELOW THE CHIN so {_concert_solo_member}'s lips and mouth are 100% unobstructed and crystal-clear for lip-sync! ZERO cloned duplicate people, ZERO readable text!)"
                                            )
                                        elif _concert_cam_kind == "duo_chemistry":
                                            _ref_labels.append(
                                                f"Ref {_r_idx}={_r_name} (STRICT OUTFIT, INSTRUMENT COLOR & STAGE BOKEH LOCK — dress ONLY the featured band members from Ref 1..N in their EXACT Stage Hero concert outfits from Ref {_r_idx} (STRICTLY NEVER leak casual t-shirts or studio pose-sheet clothes!) and keep their EXACT Stage Hero instrument color/finish, but DO NOT copy Ref {_r_idx}'s wide 4-person lineup! Shoot a BRAND-NEW dynamic 50mm f/1.8 interactive shot of these performers jamming together on stage with heavily blurred bokeh stage lights behind them; STRICT ZERO-CLONING!)"
                                            )
                                        elif _concert_solo_member:
                                            _ref_labels.append(
                                                f"Ref {_r_idx}={_r_name} (STRICT OUTFIT, INSTRUMENT COLOR, EYEWEAR & STAGE BOKEH LOCK — dress {_concert_solo_member} in their EXACT Stage Hero outfit, eyewear, and EXACT SAME instrument color/finish/body-shape from Ref {_r_idx} (NEVER change guitar/instrument color!), but DO NOT copy Ref {_r_idx}'s wide front-on stage layout! Shoot a BRAND-NEW dynamic 85mm f/1.8 45-degree side-angle medium close-up focused tightly on {_concert_solo_member} and their hands playing their instrument, with heavily blurred shallow-DOF bokeh stage lights behind them! STRICT ZERO-CLONING RULE: ONLY ONE single instance of {_concert_solo_member} and ONE instrument in the frame — NEVER paste a foreground copy on top of the wide band shot!)"
                                            )
                                        else:
                                            _ref_labels.append(
                                                f"Ref {_r_idx}={_r_name} (STRICT BAND COUNT, OUTFIT, INSTRUMENT COLOR & VENUE LOCK — depict STRICTLY ONLY the EXACT {len(_concert_member_turnarounds) or '4'} cast band members from Ref {_r_idx} wearing their EXACT SAME Stage Hero outfits and playing their EXACT SAME colored instruments — STRICTLY ZERO extra uncast background drummers, bassists, or extra musicians! Frame at a crisp medium-wide low-angle diagonal 3/4 pit/crane angle so every band member's face stays sharp, well-lit, and undistorted (NEVER a tiny distant flat horizontal lineup where faces smear!); strictly NO collage borders, NO text on LED walls!)"
                                            )
                                    elif _r_kind == "location":
                                        _ref_labels.append(
                                            f"Ref {_r_idx}={_r_name} (VIRTUAL BACKLOT ENVIRONMENT LOCK — match this exact setting's terrain, foliage, architecture, lighting, and sky color while freely changing camera framing and character action)"
                                        )
                                    else:
                                        _ref_labels.append(
                                            f"Ref {_r_idx}={_r_name} (FACE & HAIRSTYLE LIKENESS ONLY — STRICTLY IGNORE the studio clothing in Ref {_r_idx} and dress ONLY in this concert's exact Stage Hero outfit from the Stage Hero reference!)"
                                            if _is_concert_prod
                                            else f"Ref {_r_idx}={_r_name} (facial likeness only; dress in the exact outfit described above)"
                                        )
                                _asset_rule = (
                                    " Keep the exact object/throne design from its reference."
                                    if _has_asset_ref
                                    else ""
                                )
                                _concert_physics_guard = (
                                    " PHYSICAL GRAVITY, LIVE-STAGE HARDWARE & ZERO-TEXT GUARD: Every keyboard, synthesizer, and DJ deck MUST rest solidly on a heavy matte-black metal X-stand or DJ table with visible legs planted firmly on the stage floor — NEVER floating or hanging in mid-air! "
                                    "Every carried dhol, thavil, or guitar MUST have a visible thick shoulder strap or sturdy floor stand — NEVER floating in air! "
                                    "Include authentic live-concert grounding details: matte-black stage floor wedge monitors along the front lip, subtle mic/guitar cables, discreet in-ear monitors (IEMs), atmospheric stage haze catching hot rim-light, and natural concert skin sheen under spotlights (never plastic/airbrushed!). "
                                    "OPTICAL ANAMORPHIC CINEMA GLASS: Shot on ARRI Alexa 35 with anamorphic lenses — subtle warm highlight halation around LED walls and delicate horizontal anamorphic lens streak flares from sweeping spotlights. "
                                    "STRICTLY ZERO readable text, ZERO letters/scripts on LED walls, and ZERO brand logos (no Pioneer, Yamaha, Roland, etc. — pure unbranded matte-black gear)."
                                    if _is_concert_prod
                                    else ""
                                )
                                _aud_sel = (_p_plan.selection if (_p_plan is not None and isinstance(_p_plan.selection, dict)) else {})
                                _aud_lang_map = {
                                    "te": "Telugu / South Indian",
                                    "ta": "Tamil / South Indian",
                                    "kn": "Kannada / South Indian",
                                    "ml": "Malayalam / South Indian",
                                    "hi": "Hindi / Indian",
                                    "pa": "Punjabi / Indian",
                                    "bn": "Bengali / Indian",
                                    "mr": "Marathi / Indian",
                                    "gu": "Gujarati / Indian",
                                    "sa": "Indian",
                                    "es": "Latin / Hispanic",
                                    "ko": "Korean",
                                    "ja": "Japanese",
                                }
                                _aud_cult_raw = str(_aud_sel.get("culture") or "").strip()
                                _aud_lang_code = str(_aud_sel.get("language") or "").strip().lower()
                                _aud_cult_lbl = (
                                    f"{_aud_lang_map.get(_aud_lang_code, '')} ({_aud_cult_raw})".strip(" ()")
                                    if (_aud_lang_map.get(_aud_lang_code) and _aud_cult_raw and _aud_cult_raw.lower() not in _aud_lang_map.get(_aud_lang_code, "").lower())
                                    else (_aud_lang_map.get(_aud_lang_code) or _aud_cult_raw or "local regional")
                                )
                                _solo_framing_prefix = (
                                    f"TIGHT 85mm f/1.4 SHALLOW-DOF VOCAL CLOSE-UP ON {_concert_solo_member} (head-and-shoulders / chest-up 3/4 angle, handheld mic held slightly below chin so mouth & lips are 100% visible, creamy heavily blurred bokeh concert lasers behind, NEVER a wide full-band stage shot! MANDATORY OUTFIT OVERRIDE: IGNORE the plain black/casual studio shirt in the 4-pose Ref 1 sheet — dress {_concert_solo_member} in their EXACT glamorous concert Stage Hero outfit from Ref 2!): "
                                    if (_concert_solo_member and _concert_cam_kind == "vocal_closeup")
                                    else (
                                        f"DYNAMIC 85mm f/1.8 SIDE-ANGLE INSTRUMENT CLOSE-UP ON {_concert_solo_member} (tight waist-up / hands-on-instrument angle with heavily out-of-focus bokeh stage lights behind, NEVER a wide full-band stage shot and NEVER cloning {_concert_solo_member} in the background! MANDATORY OUTFIT OVERRIDE: STRICTLY IGNORE the plain black/gray studio shirt/sweater in the 4-pose Ref 1 sheet — dress {_concert_solo_member} in their EXACT glamorous concert Stage Hero outfit & instrument color from Ref 2!): "
                                        if _concert_solo_member
                                        else (
                                            "LIVE 2-SHOT STAGE CHEMISTRY (dynamic 50mm f/1.8 two-shot of two band members interacting, jamming & smiling together on stage with creamy bokeh concert lasers behind — ONLY the 2 featured members in sharp focus, ZERO cloning! MANDATORY OUTFIT OVERRIDE: IGNORE the plain studio pose-sheet clothes in Ref 1..2 — dress them in their EXACT glamorous Stage Hero concert outfits from the Stage Hero ref!): "
                                            if _concert_cam_kind == "duo_chemistry"
                                            else (
                                                f"UPSTAGE BEHIND-THE-BAND REVERSE ANGLE LOOKING OUT INTO THE 20,000-SEAT ARENA CROWD (camera placed behind the band's backs looking past their backlit silhouettes OUT over the massive cheering ocean of authentic {_aud_cult_lbl} concertgoers, glowing phone flashlights, and soaring arena tiers — STRICTLY NO LED backdrop wall in front of the band, because the LED wall is behind the camera!): "
                                                if _concert_cam_kind == "interior_stage"
                                                else (
                                                    f"CAMERA POSITIONED AT THE STAGE EDGE LOOKING OUT INTO THE ARENA AUDIENCE (strictly NO stage or band behind the crowd — behind the fans are ONLY the glowing arena balconies, dark rafters, phone flashlights, and colorful stage laser beams shooting from BEHIND the camera onto the fans' faces! AUTHENTIC CULTURAL AUDIENCE MANDATE: Every cheering front-row and arena concertgoer MUST be authentic {_aud_cult_lbl} young adults & families wearing natural stylish modern local/Indo-western concert attire matching {_aud_cult_lbl} culture — ecstatic fans facing TOWARD the camera/stage, smiling, singing along & clapping overhead with floating confetti): "
                                                    if _concert_cam_kind == "crowd"
                                                    else (
                                                        f"BRAND-NEW ELEVATED AERIAL / BACK-OF-ARENA DRONE PERSPECTIVE (STRICTLY DO NOT copy Ref 1's flat front-on eye-level stage lineup! Position the camera HIGH UP in the arena rafters or at the back of the stadium looking across thousands of cheering {_aud_cult_lbl} audience hands, glowing phone flashlights & laser beams toward the glowing concert stage in dramatic depth! Keep every band member with ONLY their exact Stage Hero instrument — singers hold ONLY microphones!): "
                                                        if _concert_cam_kind == "climax_crane"
                                                        else (
                                                            f"BRAND-NEW OFF-AXIS DRAMATIC 3/4 ELEVATED OR REAR-STAGE ORBIT ANGLE (STRICTLY DO NOT copy Ref 1's flat front-on symmetrical stage lineup! Shoot from a bold sweeping side/rear/elevated orbit perspective with the cheering {_aud_cult_lbl} crowd & sweeping laser shafts in dramatic 3D depth! Keep every band member with ONLY their exact Stage Hero instrument — singers hold ONLY microphones!): "
                                                            if _concert_cam_kind == "climax_orbit"
                                                            else (
                                                                "BRAND-NEW OFF-AXIS 45-DEGREE STAGE-WING DIAGONAL CAMERA ANGLE (STRICTLY DO NOT copy Ref 1's flat front-on symmetrical lineup! Physically place the camera ON THE LEFT OR RIGHT SIDE WING OF THE STAGE looking diagonally across the band in deep foreground-to-background perspective! STRICT INSTRUMENT-TO-PERSON LOCK: Every band member MUST hold/play ONLY their EXACT locked instrument from Ref 1 — lead singers hold ONLY handheld microphones and NEVER play guitars, keyboards, or drums!): "
                                                                if _concert_cam_kind == "wide_band"
                                                                else ""
                                                            )
                                                        )
                                                    )
                                                )
                                            )
                                        )
                                    )
                                )
                                _has_char_sheet_ref = any(_rk == "character" for _, _rk in shot_ref_meta)
                                _anti_sheet_prefix = (
                                    "SINGLE CONTINUOUS FULL-BLEED 16:9 CINEMA FRAME ONLY (STRICTLY NEVER output a multi-pose turnaround sheet, split-screen, white/gray studio backdrop, or the same actor cloned side-by-side!): "
                                    if _has_char_sheet_ref
                                    else ""
                                )
                                _sh_lock_clause = ""
                                if _is_concert_prod and _sh_vision_lock:
                                    _sh_parts_c: list[str] = []
                                    if _concert_solo_member:
                                        _mo = _lookup_sh_outfit(_concert_solo_member)
                                        if _mo:
                                            _sh_parts_c.append(f"EXACT LOCKED CONCERT OUTFIT & INSTRUMENT FOR {_concert_solo_member} (IGNORE plain studio shirt in Ref 1!): {_mo}")
                                    elif _concert_cam_kind == "duo_chemistry" and _fm_list:
                                        for _dm in _fm_list[:2]:
                                            _mo = _lookup_sh_outfit(_dm)
                                            if _mo:
                                                _sh_parts_c.append(f"{_dm} MUST wear & hold: {_mo}")
                                    elif _sh_members_map:
                                        _sh_parts_c.append(
                                            "EXACT PER-MEMBER OUTFIT & INSTRUMENT LOCK: "
                                            + "; ".join(f"{k}: {v}" for k, v in _sh_members_map.items())
                                        )
                                    if _sh_venue_txt:
                                        _sh_parts_c.append(f"EXACT CONCERT VENUE LIGHTING & BOKEH PALETTE: {_sh_venue_txt}")
                                    if _sh_parts_c:
                                        _sh_lock_clause = " " + " | ".join(_sh_parts_c) + "."
                                ref_tail = (
                                    f" [Identity lock: {'; '.join(_ref_labels)}.{_sh_lock_clause} "
                                    f"Depict ONLY ONE single instance of each character in the scene — never duplicate a figure from a multi-angle reference sheet. "
                                    f"Render the exact live-action pose, costume, lighting, and environment described above.{_asset_rule}{_concert_physics_guard}]"
                                )
                            else:
                                _anti_sheet_prefix = ""
                                _solo_framing_prefix = ""
                                ref_tail = (
                                    " [Use reference for facial likeness of ONE single figure only — never duplicate a person from a reference sheet; "
                                    "render the exact live-action pose, costume, lighting, and environment described above.]"
                                )
                            p_txt = _anti_sheet_prefix + _solo_framing_prefix + base_p + ref_tail
                            _img_ov_m = str(_p_img_model_overrides.get(str(pos_i)) or "").strip().lower()
                            _eff_eng = _img_ov_m if _img_ov_m in {"imagen4", "gemini", "gemini_pro", "flux", "z_image"} else (_p_engine or "gemini")
                            if _img_ov_m in {"imagen4", "gemini", "gemini_pro", "flux", "z_image"}:
                                try:
                                    from musicstudio.cinema_polish import adapt_prompt_for_model
                                    _oa_p_im = provider_config().platforms.get("openai")
                                    _oa_k_im = _oa_p_im.api_key.get_secret_value() if (_oa_p_im and _oa_p_im.api_key) else ""
                                    if _oa_k_im:
                                        p_txt = adapt_prompt_for_model(base_p, _img_ov_m, "image", _oa_k_im) + ref_tail
                                except Exception:
                                    pass
                            if _eff_eng == "z_image":
                                extra_neg = (
                                    NON_PHOTO_NEGATIVE_PROMPT
                                    if _p_style in {"digital_art", "oil_painting", "watercolor", "anime", "animated"}
                                    else ""
                                )
                                return zimage_request(base_p[:1900], [], {"width": 1920, "height": 1024}, extra_negative=extra_neg)
                            if _eff_eng == "flux":
                                return "fal-ai/flux-2/edit", {
                                    "prompt": p_txt[:2400],
                                    "image_urls": shot_uris,
                                    "image_size": {"width": 1920, "height": 1024},
                                    "num_images": 1,
                                    "output_format": "png",
                                    "enable_safety_checker": True,
                                }
                            _nb_edit_ep = "fal-ai/nano-banana-pro/edit" if _eff_eng == "gemini_pro" else "fal-ai/nano-banana/edit"
                            return _nb_edit_ep, {
                                "prompt": p_txt[:2400],
                                "image_urls": shot_uris,
                                "aspect_ratio": "16:9",
                                "num_images": 1,
                                "output_format": "png",
                            }
                        _img_ov_m = str(_p_img_model_overrides.get(str(pos_i)) or "").strip().lower()
                        _eff_eng = _img_ov_m if _img_ov_m in {"imagen4", "gemini", "gemini_pro", "flux", "z_image"} else (_p_engine or "gemini")
                        if _img_ov_m in {"imagen4", "gemini", "gemini_pro", "flux", "z_image"}:
                            try:
                                from musicstudio.cinema_polish import adapt_prompt_for_model
                                _oa_p_im = provider_config().platforms.get("openai")
                                _oa_k_im = _oa_p_im.api_key.get_secret_value() if (_oa_p_im and _oa_p_im.api_key) else ""
                                if _oa_k_im:
                                    base_p = adapt_prompt_for_model(base_p, _img_ov_m, "image", _oa_k_im)
                            except Exception:
                                pass
                        if _eff_eng == "imagen4":
                            return "fal-ai/imagen4/preview", {
                                "prompt": base_p[:1900],
                                "aspect_ratio": "16:9",
                                "num_images": 1,
                            }
                        if _eff_eng == "flux" or (_p_is_spiritual and _eff_eng == "flux_ultra"):
                            return "fal-ai/flux-pro/v1.1-ultra", {
                                "prompt": base_p,
                                "aspect_ratio": "16:9",
                                "num_images": 1,
                                "output_format": "png",
                                "enable_safety_checker": True,
                            }
                        if _eff_eng in {"gemini", "gemini_pro"} or (_p_is_spiritual and _eff_eng not in {"z_image", "flux", "flux_ultra", "imagen4", "openai"}):
                            _nb_ep = "fal-ai/nano-banana-pro" if _eff_eng == "gemini_pro" else "fal-ai/nano-banana"
                            return _nb_ep, {
                                "prompt": base_p[:1900],
                                "aspect_ratio": "16:9",
                                "num_images": 1,
                                "output_format": "png",
                            }
                        extra_neg = (
                            NON_PHOTO_NEGATIVE_PROMPT
                            if _p_style in {"digital_art", "oil_painting", "watercolor", "anime", "animated"}
                            else ""
                        )
                        return zimage_request(base_p, [], {"width": 1920, "height": 1024}, extra_negative=extra_neg)

                    # Prune any batch entries already saved
                    for k_done in list(_active_batch.keys()):
                        if int(k_done) in saved_positions:
                            _active_batch.pop(k_done, None)

                    # Fill up to 8 concurrent slots on fal.ai (2x faster for 13–75 photo concerts at $0 extra cost)
                    slots_needed = max(0, 8 - len(_active_batch))
                    to_submit = [i for i in _eligible_parallel if str(i) not in _active_batch][:slots_needed]
                    if to_submit:
                        row.status = "generating"
                        cp_start = dict(row.checkpoint or {})
                        cp_start.setdefault("images_started_at", datetime.now(timezone.utc).isoformat())
                        _img_ovr_p = str(cp_start.get("image_engine_override") or "").strip().lower()
                        row.checkpoint = cp_start
                        db.commit()
                        # Build all request payloads on the main thread BEFORE ThreadPoolExecutor
                        # so worker threads NEVER touch expired SQLAlchemy ORM attributes concurrently!
                        _prepared_reqs = [(i, *_p_build_req(i)) for i in to_submit]

                        def _submit_one(pos_i: int, ep_i: str, body_i: dict) -> tuple[int, str, dict]:
                            def _run_openai_fb() -> tuple[int, str, dict]:
                                _cfg_fb = provider_config()
                                _oa_fb = _cfg_fb.platforms.get("openai")
                                _oa_fb_key = _oa_fb.api_key.get_secret_value() if (_oa_fb and _oa_fb.api_key) else ""
                                if not _oa_fb_key:
                                    raise RuntimeError("OpenAI API key not configured")
                                _oa_fb_model = next(
                                    (r.model for r in _cfg_fb.roles.values() if r.platform == "openai" and r.model and ("image" in r.model or "dall-e" in r.model)),
                                    "gpt-image-2.6-sunburst",
                                )
                                import base64 as _b64_fb
                                _ref_b_list: list[bytes] = []
                                for _u_fb in (body_i.get("image_urls") or [])[:4]:
                                    if isinstance(_u_fb, str) and "," in _u_fb and _u_fb.startswith("data:"):
                                        try:
                                            _ref_b_list.append(_b64_fb.b64decode(_u_fb.split(",", 1)[1]))
                                        except Exception:
                                            pass
                                _oa_bytes = submit_image_openai(
                                    _oa_fb_key,
                                    _oa_fb_model,
                                    str(body_i.get("prompt") or "")[:3500],
                                    _ref_b_list,
                                    quality="medium",
                                )
                                _oa_p = root / f"parallel-{pos_i}.png"
                                _oa_p.write_bytes(_oa_bytes)
                                return pos_i, "openai-fallback", {"_openai_local": str(_oa_p)}

                            if _img_ovr_p == "openai":
                                return _run_openai_fb()
                            try:
                                return pos_i, ep_i, submit_fal(key, ep_i, body_i)
                            except httpx.HTTPStatusError as _fe:
                                _fcode = _fe.response.status_code if _fe.response is not None else 500
                                # If user explicitly picked a fal.ai model (gemini/z_image/flux), NEVER silently switch to OpenAI!
                                # Retry once on transient 429/502/503, otherwise surface the real fal.ai error cleanly.
                                if _img_ovr_p in {"gemini", "gemini_pro", "z_image", "flux"}:
                                    if _fcode in {429, 502, 503}:
                                        time.sleep(2.5)
                                        return pos_i, ep_i, submit_fal(key, ep_i, body_i)
                                    raise
                                if _fcode not in {402, 403, 429, 502, 503}:
                                    raise
                                return _run_openai_fb()

                        with ThreadPoolExecutor(max_workers=8) as pool:
                            for pos_i, ep_i, task_i in [f.result() for f in [pool.submit(_submit_one, p, e, b) for p, e, b in _prepared_reqs]]:
                                _active_batch[str(pos_i)] = {"task": task_i, "endpoint": ep_i}
                        row.checkpoint = {**(row.checkpoint or {}), "fal_image_batch": _active_batch, "sent": False}
                        db.commit()

                    # Poll all active tasks in parallel!
                    def _poll_one(item: tuple[str, dict]) -> tuple[str, str, dict | None, int | None]:
                        k_str, info = item
                        if isinstance(info.get("task"), dict) and info["task"].get("_openai_local"):
                            return k_str, info["endpoint"], info["task"], None
                        try:
                            resp = poll_fal(key, info["endpoint"], info["task"])
                            return k_str, info["endpoint"], resp, None
                        except httpx.HTTPStatusError as he:
                            code = he.response.status_code if he.response is not None else 500
                            return k_str, info["endpoint"], None, code
                        except Exception:
                            return k_str, info["endpoint"], None, 500

                    with ThreadPoolExecutor(max_workers=8) as pool:
                        poll_results = [f.result() for f in [pool.submit(_poll_one, it) for it in list(_active_batch.items())]]

                    media_hosts = provider_config().platforms["fal"].media_hosts
                    unit = row.payload["unit_estimate_microusd"]
                    funds = budget(db, row.workspace_id)
                    qa_retried = set(int(x) for x in ((row.checkpoint or {}).get("qa_retried_positions") or []))
                    qa_report = dict((row.checkpoint or {}).get("qa_report") or {})
                    qa_fixes = dict((row.checkpoint or {}).get("qa_fixes") or {})
                    # Load Shot 0 as Scene Anchor (when available) so Vision QA checks architectural & wardrobe continuity!
                    _qa_anchor_bytes: bytes | None = None
                    if 0 in saved_positions:
                        try:
                            _qa_anchor_bytes = storage().get(
                                f"workspaces/{row.workspace_id}/song-videos/{row.id}/image-0.png"
                            )
                        except Exception:
                            _qa_anchor_bytes = None
                    saved_this_pass = 0
                    for k_str, _ep_i, resp, err_code in poll_results:
                        pos_i = int(k_str)
                        if err_code == 422:
                            _active_batch.pop(k_str, None)
                            continue
                        if err_code is not None:
                            _active_batch.pop(k_str, None)
                            continue
                        if resp is None or (not resp.get("_openai_local") and not (resp.get("images") or [])):
                            continue
                        if resp.get("_openai_local"):
                            img_bytes = Path(resp["_openai_local"]).read_bytes()
                        else:
                            out_p = root / f"parallel-{pos_i}.png"
                            download_media(resp["images"][0]["url"], media_hosts, out_p, limit=32 * 1024 * 1024)
                            img_bytes = out_p.read_bytes()
                        with Image.open(io.BytesIO(img_bytes)) as pic:
                            if pic.width * pic.height > 32_000_000:
                                raise TerminalJobError("Artwork is too large")
                            pic.verify()
                        # Cinema Quality Gate: anatomy, pasted studio poses, architectural/wall continuity, wardrobe color drift
                        if pos_i not in qa_retried:
                            try:
                                _qa_sp_hint = _p_prompts[pos_i] if pos_i < len(_p_prompts) else ""
                                _ci_qa_w = _concert_inst_timeline[pos_i] if (0 <= pos_i < len(_concert_inst_timeline) and isinstance(_concert_inst_timeline[pos_i], dict)) else None
                                if _ci_qa_w:
                                    _ci_ct = str(_ci_qa_w.get("camera_type") or "").strip().lower()
                                    _ci_fms = ", ".join(str(x) for x in (_ci_qa_w.get("featured_members") or []))
                                    _outfit_lock_qa = (
                                        "MANDATORY STAGE HERO OUTFIT LOCK (compare Image 2 against Stage Hero Image 1): "
                                        "REJECT (pass=false) if the featured performer in Image 2 is wearing a plain black/gray casual studio casting t-shirt or plain long-sleeve sweater instead of their exact glamorous Stage Hero concert outfit shown in Image 1! "
                                        if (_is_concert_prod and _concert_collage_bytes and _ci_ct not in {"crowd", "interior_stage"})
                                        else ""
                                    )
                                    if _ci_ct == "vocal_closeup":
                                        _qa_sp_hint = (
                                            f"MANDATORY CLOSE-UP FRAMING CHECK: This shot MUST be a tight 85mm chest-up / head-and-shoulders solo vocal close-up of {_ci_fms or 'the featured singer'} holding a mic! "
                                            f"REJECT (pass=false) if the image is a wide full-stage shot showing 3+ full-body band members in a lineup instead of a tight close-up! "
                                            f"{_outfit_lock_qa}"
                                            f"{_ci_qa_w.get('image_prompt') or _qa_sp_hint}"
                                        )
                                    elif _ci_ct == "instrument" and _ci_fms:
                                        _qa_sp_hint = (
                                            f"MANDATORY SOLO INSTRUMENT FRAMING CHECK: This shot MUST be a focused medium close-up on {_ci_fms} playing their instrument — "
                                            f"REJECT (pass=false) if it shows a distant flat 4-person wide band lineup! "
                                            f"{_outfit_lock_qa}"
                                            f"{_ci_qa_w.get('image_prompt') or _qa_sp_hint}"
                                        )
                                    elif _ci_ct == "duo_chemistry" and _ci_fms:
                                        _qa_sp_hint = (
                                            f"MANDATORY 2-SHOT DUO FRAMING CHECK: This shot MUST be an intimate 50mm 2-shot of ONLY {_ci_fms} interacting on stage — "
                                            f"REJECT (pass=false) if it shows a flat front-on wide 4-person band lineup copying Stage Hero Image 1! "
                                            f"{_outfit_lock_qa}"
                                            f"{_ci_qa_w.get('image_prompt') or _qa_sp_hint}"
                                        )
                                    elif _ci_ct in {"climax_crane", "climax_orbit"}:
                                        _qa_sp_hint = (
                                            f"MANDATORY NEW CAMERA ANGLE CHECK (compare Image 2 vs Stage Hero Image 1): This shot MUST be a dramatically different elevated aerial drone, back-of-arena, rear-stage, or 3/4 orbit angle — "
                                            f"REJECT (pass=false) if Image 2 is a near-identical flat eye-level front-on copy of Stage Hero Image 1! "
                                            f"{_outfit_lock_qa}"
                                            f"{_ci_qa_w.get('image_prompt') or _qa_sp_hint}"
                                        )
                                    elif _ci_ct == "wide_band":
                                        _qa_sp_hint = (
                                            f"MANDATORY STAGE-WING ANGLE & INSTRUMENT LOCK CHECK (compare Image 2 vs Stage Hero Image 1): "
                                            f"REJECT (pass=false) if any singer swapped instruments (e.g. lead singer holding a guitar/drum instead of a mic) OR if Image 2 is a flat symmetrical front-on copy when a 45-degree stage-left/right wing diagonal was requested! "
                                            f"{_outfit_lock_qa}"
                                            f"{_ci_qa_w.get('image_prompt') or _qa_sp_hint}"
                                        )
                                    elif _outfit_lock_qa:
                                        _qa_sp_hint = f"{_outfit_lock_qa}{_ci_qa_w.get('image_prompt') or _qa_sp_hint}"
                                _effective_qa_anchor = (
                                    _concert_collage_bytes
                                    if (_is_concert_prod and _concert_collage_bytes)
                                    else (_qa_anchor_bytes if pos_i > 0 else None)
                                )
                                _qa_ok, _qa_issue = _vision_anatomy_qa(
                                    img_bytes,
                                    0,
                                    _effective_qa_anchor,
                                    scene_prompt=_qa_sp_hint,
                                )
                                qa_report[str(pos_i)] = {"ok": bool(_qa_ok), "issue": str(_qa_issue or "")[:200], "retried": False}
                                if not _qa_ok:
                                    qa_retried.add(pos_i)
                                    qa_report[str(pos_i)]["retried"] = True
                                    if _qa_issue:
                                        qa_fixes[str(pos_i)] = str(_qa_issue)[:220]
                                    _active_batch.pop(k_str, None)
                                    # Re-submit this slot on the next tick with explicit Vision QA correction!
                                    continue
                            except Exception:
                                pass
                        else:
                            qa_report[str(pos_i)] = {"ok": True, "issue": "Passed after automatic QA retry", "retried": True}
                            qa_fixes.pop(str(pos_i), None)
                        logical_i = f"workspaces/{row.workspace_id}/song-videos/{row.id}/image-{pos_i}.png"
                        storage().put(logical_i, img_bytes)
                        asset_id_i = uuid.uuid5(row.id, f"image-{pos_i}")
                        save_asset(db, job, out_p, logical_i, asset_id_i, "image/png", "song-video-artwork")
                        db.add(
                            SongVideoImage(
                                workspace_id=row.workspace_id,
                                song_video_id=row.id,
                                asset_id=asset_id_i,
                                position=pos_i,
                            )
                        )
                        funds.reserved_microusd -= unit
                        funds.spent_microusd += unit
                        _active_batch.pop(k_str, None)
                        saved_positions.add(pos_i)
                        if pos_i == 0 and _qa_anchor_bytes is None:
                            _qa_anchor_bytes = img_bytes
                        saved_this_pass += 1

                    cp_upd = {
                        **(row.checkpoint or {}),
                        "fal_image_batch": _active_batch,
                        "qa_retried_positions": sorted(qa_retried),
                        "qa_report": qa_report,
                        "qa_fixes": qa_fixes,
                        "sent": False,
                        "remaining": max(0, int((row.checkpoint or {}).get("remaining", 0)) - unit * saved_this_pass),
                    }
                    row.checkpoint = cp_upd
                    row.status = "rendering" if len(saved_positions) >= count else "generating"
                    db.commit()
                    if len(saved_positions) < count:
                        raise JobPending(
                            f"Generating {len(_active_batch)} images in parallel ({len(saved_positions)}/{count} saved)"
                        )
                    raise JobPending("All artwork saved; advancing to storyboard review")

                index = next(i for i in range(count) if i not in saved_positions)
                logical = f"workspaces/{row.workspace_id}/song-videos/{row.id}/image-{index}.png"
                try:
                    result = storage().get(logical)
                except (FileNotFoundError, ResourceNotFoundError):
                    result = None
                if result is None:
                    if row.checkpoint.get("sent") and not row.checkpoint.get("fal_task"):
                        raise TerminalJobError(
                            "Image response is uncertain; no automatic repeat paid request"
                        )
                    row.status = "generating"
                    cp_now = dict(row.checkpoint or {})
                    cp_now["sent"] = True
                    cp_now.setdefault("images_started_at", datetime.now(timezone.utc).isoformat())
                    row.checkpoint = cp_now
                    db.commit()
                    reused_free_image = False
                    try:
                        shot_meta = (row.payload.get("timeline") or [])[index] if index < len(row.payload.get("timeline") or []) else {}
                        all_cast = row.payload.get("context", {}).get("cast", [])
                        active_cast = all_cast
                        if shot_meta.get("lip_sync") and shot_meta.get("singer") in {"male", "female"}:
                            singer_role = shot_meta["singer"]
                            matched_cast = [c for c in all_cast if singer_role in str(c.get("role", "")).lower()]
                            if matched_cast:
                                active_cast = matched_cast
                        references = []
                        for cast in active_cast:
                            for reference in cast["reference_asset_ids"]:
                                references.append(
                                    materialize(
                                        db, uuid.UUID(reference), row.workspace_id, root, reference
                                    ).read_bytes()
                                )
                        db.refresh(job)
                        if job.status != "running" or job.attempts != attempt:
                            raise TerminalJobError("Stopped by user")
                        opts_img = row.payload.get("options") or {}
                        deity_ref_id = opts_img.get("deity_reference_asset_id")
                        if not deity_ref_id:
                            _plan_ref = db.scalar(
                                select(CreativePlan)
                                .where(CreativePlan.song_id == row.song_id, CreativePlan.workspace_id == row.workspace_id)
                                .order_by(CreativePlan.created_at.desc())
                            )
                            if _plan_ref and isinstance(_plan_ref.checkpoint, dict):
                                deity_ref_id = str(_plan_ref.checkpoint.get("approved_casting_asset_id") or "").strip() or None
                        sv_mode = (opts_img.get("spiritual_visual_mode") or "multi_scene").strip().lower()
                        matched_library_ref = False
                        hero0_rec = next((im for im in images if im.position == 0), None)
                        shot_tl_img = (row.payload.get("timeline") or [])[index] if index < len(row.payload.get("timeline") or []) else {}
                        rev_from_img = shot_tl_img.get("reverse_from_shot")
                        rev_src_rec = (
                            next((im for im in images if im.position == (rev_from_img - 1)), None)
                            if (
                                str(shot_tl_img.get("playback_mode") or "").strip().lower() == "reverse"
                                and isinstance(rev_from_img, int)
                                and 1 <= rev_from_img <= index
                            )
                            else None
                        )
                        # Single-Image Spiritual Modes & $0 Reverse-Frame Image Reuse:
                        # 1) reverse_from_shot: reuse the referenced earlier shot's image ($0 extra image cost)
                        # 2) single_image_motion / single_image_3d_orbit / single_image_local_vfx: use 1 hero image across all shots ($0 extra image cost)
                        # 3) single_image_360: keep Shot 0 as Hero Anchor, expand Shots 1..N-1 into 360-degree angles of that exact deity & locked world
                        if rev_src_rec is not None:
                            result = materialize(
                                db, rev_src_rec.asset_id, row.workspace_id, root, f"rev-img-reuse-{index}"
                            ).read_bytes()
                            reused_free_image = True
                        elif sv_mode in {"single_image_motion", "single_image_3d_orbit", "single_image_local_vfx"} and index > 0 and hero0_rec is not None:
                            result = materialize(
                                db, hero0_rec.asset_id, row.workspace_id, root, f"hero-reuse-{index}"
                            ).read_bytes()
                            reused_free_image = True
                        elif sv_mode in {"single_image_motion", "single_image_360", "single_image_3d_orbit", "single_image_local_vfx"} and index == 0 and deity_ref_id and not references:
                            try:
                                raw_hero = materialize(
                                    db, uuid.UUID(str(deity_ref_id)), row.workspace_id, root, "hero-upload-0"
                                ).read_bytes()
                                result = _normalize_hero_16x9_png(raw_hero)
                                reused_free_image = True
                            except Exception:
                                pass
                        elif sv_mode == "single_image_360" and index > 0 and hero0_rec is not None and not references:
                            hero0_bytes = materialize(
                                db, hero0_rec.asset_id, row.workspace_id, root, f"hero-360-anchor-{index}"
                            ).read_bytes()
                            references.append(hero0_bytes)
                            matched_library_ref = True
                        def _shot_features_deity(pos_idx: int = index) -> bool:
                            import re as _re

                            _deity_str = (opts_img.get("deity_name") or "").strip()
                            if not _deity_str:
                                return True
                            # Check ONLY the LLM's scene description (NOT the global theme footer) so devotee/landscape shots never match!
                            _tl_list = row.payload.get("timeline") or []
                            if 0 <= pos_idx < len(_tl_list):
                                _scene_txt = str(_tl_list[pos_idx].get("llm_image_prompt") or "").lower()
                            else:
                                _scene_txt = ""
                            if not _scene_txt:
                                return True
                            _d_tokens = [
                                t.lower()
                                for t in _re.findall(r"[A-Za-z]+", _deity_str)
                                if len(t) >= 3 and t.lower() not in {"shri", "sri", "lord", "goddess", "saint", "baba"}
                            ]
                            return (not _d_tokens) or any(tok in _scene_txt for tok in _d_tokens)

                        _is_live_cinema_multi = (
                            sv_mode == "multi_scene"
                            and (opts_img.get("image_style") or "") in {"realistic_grandeur", "mythological_vfx"}
                        )
                        if not reused_free_image and deity_ref_id and not references:
                            # On multi-scene live-action cinema styles (realistic_grandeur / mythological_vfx),
                            # only attach the deity face reference on shots that actually feature the deity
                            # so pure pilgrimage/temple/devotee scenes aren't forced into a deity portrait.
                            if (not _is_live_cinema_multi) or _shot_features_deity():
                                try:
                                    ref_bytes = materialize(
                                        db, uuid.UUID(str(deity_ref_id)), row.workspace_id, root, "deity-ref"
                                    ).read_bytes()
                                    references.append(ref_bytes)
                                    matched_library_ref = True
                                except Exception:
                                    pass
                        # Auto-match tagged Reference Library images (on live-action cinema multi-scene, ONLY on shots featuring the deity
                        # so wide pilgrimage/temple shots stay pure while deity shots preserve exact facial likeness via live-action re-rendering).
                        if not reused_free_image and not references and ((not _is_live_cinema_multi) or _shot_features_deity()):
                            from musicstudio.reference_library import find_matching_references
                            deities_opt = [d.strip() for d in (opts_img.get("deity_name") or "").split(",") if d.strip()]
                            q_terms = []
                            if deities_opt:
                                q_terms.append(deities_opt[index % len(deities_opt)])
                            else:
                                for k_opt in ("custom_theme", "subject"):
                                    val_opt = (opts_img.get(k_opt) or "").strip()
                                    if val_opt:
                                        q_terms.append(val_opt)
                            if q_terms:
                                matched_list = find_matching_references(row.workspace_id, q_terms, limit=6)
                                if matched_list and (opts_img.get("image_style") or "") in {"realistic_grandeur", "mythological_vfx"}:
                                    # Skip digital paintings / illustrated studio artworks on live-action cinema styles
                                    # so Nano Banana generates 100% photorealistic cinema from its historical knowledge base
                                    # instead of copying a painted style (no manual upload required!).
                                    _painted_tokens = ("painting", "digital", "illustration", "cartoon", "anime", "drawing", "sketch", "oil", "watercolor", "3d render", "calendar")
                                    _photo_only = []
                                    for _mref in matched_list:
                                        _surl = str(_mref.get("source_url") or "").lower()
                                        _meta_txt = (str(_mref.get("title") or "") + " " + " ".join(str(t) for t in (_mref.get("tags") or []))).lower()
                                        if any(pt in _meta_txt for pt in _painted_tokens):
                                            continue
                                        if _surl.startswith("local://"):
                                            # Check if the local studio image came from a realistic/live-action style; skip paintings
                                            _loc_is_real = False
                                            try:
                                                _loc_aid = uuid.UUID(_surl.replace("local://", "").strip())
                                                _sv_img = db.scalar(select(SongVideoImage).where(SongVideoImage.asset_id == _loc_aid))
                                                if _sv_img:
                                                    _parent_sv = db.get(SongVideo, _sv_img.song_video_id)
                                                    _p_style = ((_parent_sv.payload or {}).get("options") or {}).get("image_style", "") if _parent_sv else ""
                                                    _loc_is_real = _p_style in {"realistic", "realistic_grandeur", "mythological_vfx"}
                                            except Exception:
                                                _loc_is_real = False
                                            if not _loc_is_real:
                                                continue
                                        _photo_only.append(_mref)
                                    matched_list = _photo_only
                                if matched_list:
                                    # Use ONE single clean reference image per shot (rotating cleanly) so mismatched crops never distort head-to-body proportions
                                    chosen_ref = matched_list[index % len(matched_list)]
                                    try:
                                        rb = materialize(
                                            db, uuid.UUID(str(chosen_ref["id"])), row.workspace_id, root, f"lib-ref-{index}"
                                        ).read_bytes()
                                        references.append(rb)
                                        matched_library_ref = True
                                    except Exception:
                                        pass
                        # Do NOT pass a full 16:9 scene from Shot 0 into nano-banana/edit on multi_scene:
                        # image-edit models copy the entire background/lighting/verandah in-place instead of generating new scenes!
                        # Pure text-to-image gives every storyboard shot a genuinely new location, camera angle, and composition.
                        auto_anchor_used = False
                        shot_prompt_text = row.payload["prompts"][index]
                        if not bool(shot_meta.get("burn_on_screen")):
                            import re as _re_zt
                            shot_prompt_text = _re_zt.sub(
                                r"\b(epilogue|opening title|title card|closing card|subtitle|captions?)\b",
                                "",
                                shot_prompt_text,
                                flags=_re_zt.IGNORECASE,
                            ).strip()
                            if "zero on-screen text" not in shot_prompt_text.lower():
                                shot_prompt_text += ", strictly zero on-screen text, zero titles, zero captions, zero watermarks"
                        if not reused_free_image and sv_mode == "single_image_360" and index > 0 and references:
                            rig_pool = (
                                BHAJAN_360_RIG_ANGLES
                                if (opts_img.get("production_format") or "") == "spiritual_bhajan"
                                else SPIRITUAL_360_RIG_ANGLES
                            )
                            rig_angle = rig_pool[index % len(rig_pool)]
                            clean_base = shot_prompt_text.replace("no watermarks", "clean unobstructed artwork").replace("watermarks", "overlays")
                            shot_prompt_text = (
                                f"360-DEGREE CINEMATIC CAMERA RIG FROM HERO IMAGE — {rig_angle}. "
                                "STRICT CONTINUITY & ENVIRONMENT LOCK: Keep 100% of the EXACT SAME deity face, serene open eyes, gentle expression, headcloth/crown, attire, posture, body proportions, AND the EXACT SAME surrounding environment, ground, lamps, trees/architecture, and lighting from the hero reference image — NEVER add water pools, rivers, lakes, bonfires, fire pits, extra props, or substitute the background; move ONLY the virtual camera to this new angle: "
                                + clean_base
                            )
                        elif not reused_free_image and matched_library_ref and references:
                            if auto_anchor_used:
                                ref_prefix = (
                                    "CHARACTER CONTINUITY ANCHOR (SAME STYLE): Preserve ONLY the exact face, serene open eyes, "
                                    "gentle expression, headcloth/crown, natural stature, and full-length modest attire of the main character/deity "
                                    "from the attached anchor frame — place them naturally into this COMPLETELY NEW camera angle, posture, lighting, and storyboard scene "
                                    "(do NOT copy the anchor's background or pose): "
                                )
                            elif (opts_img.get("image_style") or "") in {"realistic", "realistic_grandeur", "mythological_vfx"}:
                                ref_prefix = (
                                    "LIVE-ACTION 70mm CINEMA PHOTOGRAPH RE-RENDERING: Preserve ONLY the facial likeness, serene open eyes, "
                                    "gentle expression, headcloth/crown, natural body proportions, and full-length modest attire of the subject "
                                    "from the reference image — DO NOT copy any painting, digital-art, calendar-art, or statue texture from the reference! "
                                    "Render the entire frame as an authentic real-world live-action film photograph of a living person with natural human skin texture, "
                                    "pores, real handwoven fabric folds, and 70mm optical lens depth of field, using the scene's exact story-derived lighting and atmosphere: "
                                )
                            else:
                                ref_prefix = (
                                    "IDENTITY-ONLY REFERENCE: Faithfully preserve ONLY the exact facial identity, features, "
                                    "body composition, and natural likeness of the subject from the reference image — "
                                    "COMPLETELY DISCARD and IGNORE the reference image's background, studio backdrop, "
                                    "props, clothing/outfits, accessories, and original pose! Generate a 100% NEW cinematic "
                                    "environment, NEW camera angle, NEW lighting, NEW facial expression, NEW dynamic body pose, "
                                    "and context-matched clothing/outfits & accessories strictly following this shot's story: "
                                )
                            shot_prompt_text = (
                                ref_prefix
                                + shot_prompt_text.replace("no watermarks", "clean unobstructed artwork").replace("watermarks", "overlays")
                            )
                        is_spiritual_img = (
                            opts_img.get("theme") in {"spiritual_devotional", "spiritual_mantra"}
                            or opts_img.get("mood") == "devotional"
                            or bool((opts_img.get("deity_name") or "").strip())
                            or bool(deity_ref_id)
                            or matched_library_ref
                        )
                        openai_plat = provider_config().platforms.get("openai")
                        openai_img_key = openai_plat.api_key.get_secret_value() if openai_plat and openai_plat.api_key else ""
                        cast_for_model = row.payload.get("context", {}).get("cast", [])
                        # Tier 2 Hero Character Consistency: for invented recurring human protagonists (no LoRA, no custom reference),
                        # generate ONE clean plain-gray solo casting portrait once (or inherit from Series/Sequel parent episode!)
                        # and pass ONLY that solo portrait into nano-banana/edit on character shots so face/hair/outfit lock 100%
                        # while every background, location, and lighting stays brand-new with ZERO head-fusion!
                        hero_portrait_used = False
                        _ctx_hero = row.payload.get("context") or {}
                        _protag_bible = str(_ctx_hero.get("protagonist_visual_bible") or "").strip()
                        _shot_scale_cur = str(shot_meta.get("shot_scale") or "").strip().lower()
                        _shot_txt_l = str(shot_meta.get("llm_image_prompt") or "").lower()
                        _deity_raw_l = str(opts_img.get("deity_name") or "").strip().lower()
                        _is_invented_lead = (
                            len(_protag_bible) >= 25
                            and not _protag_bible.lower().startswith(("pure scenic", "iconic sacred figure", "none", "n/a", "no recurring"))
                        )
                        # Apply Tier-2 clean neutral-gray solo casting portrait to BOTH human protagonists AND deities
                        # (unless user already uploaded a custom deity reference photo or LoRA) so face, sacred adornments,
                        # and wardrobe stay 100% consistent across every single shot while every background stays brand-new!
                        if (
                            not reused_free_image
                            and not cast_for_model
                            and not references
                            and not matched_library_ref
                            and _is_invented_lead
                            and route.platform != "openai"
                        ):
                            try:
                                hero_bytes: bytes | None = None
                                hero_key = str((row.checkpoint or {}).get("hero_portrait_key") or "").strip()
                                if hero_key:
                                    try:
                                        hero_bytes = storage().get(hero_key)
                                    except Exception:
                                        hero_bytes = None
                                # Check Series / Sequel Mode parent episode for inherited hero portrait!
                                if hero_bytes is None:
                                    _parent_pid = str(_ctx_hero.get("series_parent_plan_id") or "").strip()
                                    if _parent_pid:
                                        try:
                                            _p_plan = db.scalar(
                                                select(CreativePlan).where(
                                                    CreativePlan.id == uuid.UUID(_parent_pid),
                                                    CreativePlan.workspace_id == row.workspace_id,
                                                )
                                            )
                                            _p_key = str(((_p_plan.checkpoint or {}) if _p_plan else {}).get("hero_portrait_key") or "").strip()
                                            if _p_key:
                                                hero_bytes = storage().get(_p_key)
                                                if hero_bytes:
                                                    row.checkpoint = {**(row.checkpoint or {}), "hero_portrait_key": _p_key}
                                                    db.commit()
                                        except Exception:
                                            hero_bytes = None
                                # Generate ONE clean neutral-gray solo casting portrait via fal-ai/nano-banana (~5s, ~$0.03)
                                if hero_bytes is None:
                                    import time as _time
                                    _cast_prompt = (
                                        "Clean solo studio casting portrait photograph, single person head-and-shoulders centered against a completely plain uniform neutral mid-gray studio backdrop, "
                                        "ZERO scenery, ZERO other people, soft even studio lighting, razor-sharp 85mm portrait lens, natural skin texture: "
                                        + _protag_bible[:650]
                                    )
                                    _htask = submit_fal(
                                        key,
                                        "fal-ai/nano-banana",
                                        {
                                            "prompt": _cast_prompt,
                                            "aspect_ratio": "1:1",
                                            "num_images": 1,
                                            "output_format": "png",
                                        },
                                    )
                                    _hres = None
                                    for _ in range(45):
                                        _hres = poll_fal(key, "fal-ai/nano-banana", _htask)
                                        if _hres is not None:
                                            break
                                        _time.sleep(2.0)
                                    if _hres and (_hres.get("images") or []):
                                        _hpath = root / "hero-portrait.png"
                                        download_media(
                                            _hres["images"][0]["url"],
                                            provider_config().platforms["fal"].media_hosts,
                                            _hpath,
                                            limit=16 * 1024 * 1024,
                                        )
                                        hero_bytes = _hpath.read_bytes()
                                        _hkey = f"workspaces/{row.workspace_id}/song-videos/{row.id}/hero-portrait.png"
                                        storage().put(_hkey, hero_bytes)
                                        row.checkpoint = {**(row.checkpoint or {}), "hero_portrait_key": _hkey}
                                        _cp_id = str(_ctx_hero.get("creative_plan_id") or "").strip()
                                        if _cp_id:
                                            _cur_plan = db.scalar(
                                                select(CreativePlan).where(
                                                    CreativePlan.id == uuid.UUID(_cp_id),
                                                    CreativePlan.workspace_id == row.workspace_id,
                                                )
                                            )
                                            if _cur_plan:
                                                _cur_plan.checkpoint = {**(_cur_plan.checkpoint or {}), "hero_portrait_key": _hkey}
                                        db.commit()
                                if hero_bytes:
                                    references = [hero_bytes]
                                    matched_library_ref = True
                                    hero_portrait_used = True
                                    shot_prompt_text = (
                                        "PROTAGONIST IDENTITY LOCK (CLEAN SOLO PORTRAIT): Use ONLY the exact face, hair, age, and likeness of the single person from the attached plain-gray studio portrait; "
                                        "place them naturally into a BRAND-NEW full cinematic scene with completely new location, lighting, camera angle, and framing (completely ignore the plain gray studio backdrop): "
                                        + shot_prompt_text.replace("no watermarks", "clean unobstructed artwork").replace("watermarks", "overlays")
                                    )
                            except Exception:
                                hero_portrait_used = False
                        if reused_free_image and result is not None:
                            pass
                        elif route.platform == "openai":
                            result = submit_image_openai(
                                key, route.model, shot_prompt_text, references, quality="high"
                            )
                        elif is_spiritual_img and not cast_for_model and (opts_img.get("spiritual_image_engine") or "gemini") == "openai" and openai_img_key:
                            result = submit_image_openai(
                                openai_img_key, "chatgpt-image-latest", shot_prompt_text, references, quality="high" if references else "medium"
                            )
                        else:
                            cast_list = row.payload.get("context", {}).get("cast", [])
                            single_lora_url = (
                                cast_list[0].get("lora_url", "").strip()
                                if len(cast_list) == 1 and cast_list[0].get("lora_url")
                                else ""
                            )
                            single_lora_base = (
                                (cast_list[0].get("lora_base_model") or "flux-dev").strip()
                                if single_lora_url
                                else ""
                            )
                            default_lora_ep = (
                                "fal-ai/z-image/turbo/lora"
                                if single_lora_base == "z-image-turbo"
                                else "fal-ai/flux-lora"
                            )
                            active_endpoint = (
                                row.checkpoint.get("fal_endpoint")
                                or (default_lora_ep if single_lora_url else route.model)
                            )
                            task = row.checkpoint.get("fal_task")
                            if not task:
                                if single_lora_url:
                                    endpoint = default_lora_ep
                                    if single_lora_base == "z-image-turbo":
                                        body = {
                                            "prompt": row.payload["prompts"][index],
                                            "negative_prompt": IMAGE_NEGATIVE_PROMPT,
                                            "loras": [{"path": single_lora_url, "scale": 1.0}],
                                            "image_size": {"width": 1920, "height": 1024},
                                            "num_inference_steps": 8,
                                            "num_images": 1,
                                            "output_format": "png",
                                            "enable_safety_checker": True,
                                        }
                                    else:
                                        body = {
                                            "prompt": row.payload["prompts"][index],
                                            "loras": [{"path": single_lora_url, "scale": 0.9}],
                                            "image_size": {"width": 1920, "height": 1024},
                                            "num_images": 1,
                                            "output_format": "png",
                                            "enable_safety_checker": True,
                                        }
                                elif route.model == "fal-ai/flux-2/edit" and references:
                                    from musicstudio.media_providers import data_uri

                                    edit_refs = list(references)
                                    edit_prompt = row.payload["prompts"][index]
                                    if index > 0 and images:
                                        cur_loc = (shot_meta.get("location") or {})
                                        first_shot = (row.payload.get("timeline") or [{}])[0]
                                        first_loc = (first_shot.get("location") or {})
                                        same_loc = (
                                            len(row.payload.get("options", {}).get("scene_locations") or []) <= 1
                                            or cur_loc == first_loc
                                        )
                                        if same_loc:
                                            anchor_img = next((im for im in images if im.position == 0), None)
                                            if anchor_img:
                                                anchor_bytes = materialize(
                                                    db, anchor_img.asset_id, row.workspace_id, root, "wardrobe-anchor-0"
                                                ).read_bytes()
                                                edit_refs.append(anchor_bytes)
                                                anchor_num = len(edit_refs)
                                                edit_prompt = (
                                                    f"STRICT WARDROBE & ACCESSORY CONTINUITY: Use ONLY the faces and hairstyles from the portrait reference image(s), NEVER their portrait clothing! "
                                                    f"Copy the EXACT SAME clothing, outfit colors, fabric, jewelry, hair/neck/hand/leg accessories, and scenic location from reference image {anchor_num}, "
                                                    f"while clearly varying the camera framing, angle, and body/dance pose to match this new shot: "
                                                    + edit_prompt
                                                )
                                    endpoint, body = (
                                        route.model,
                                        {
                                            "prompt": edit_prompt,
                                            "image_urls": [data_uri(r, "image/png") for r in edit_refs],
                                            "image_size": {"width": 1920, "height": 1024},
                                            "num_images": 1,
                                            "output_format": "png",
                                            "enable_safety_checker": True,
                                        },
                                    )
                                elif matched_library_ref and references and not cast_for_model:
                                    from musicstudio.media_providers import data_uri as _data_uri
                                    use_flux_fallback = (
                                        int((row.checkpoint or {}).get("fal_422_retries") or 0) >= 2
                                        or (opts_img.get("spiritual_image_engine") or "") == "z_image"
                                        or (hero_portrait_used and not is_spiritual_img)
                                    )
                                    if use_flux_fallback:
                                        endpoint = "fal-ai/flux-2/edit"
                                        body = {
                                            "prompt": shot_prompt_text,
                                            "image_urls": [_data_uri(r, "image/png") for r in references],
                                            "image_size": {"width": 1920, "height": 1024},
                                            "num_images": 1,
                                            "output_format": "png",
                                            "enable_safety_checker": True,
                                        }
                                    else:
                                        endpoint = "fal-ai/nano-banana/edit"
                                        body = {
                                            "prompt": shot_prompt_text[:1900],
                                            "image_urls": [_data_uri(r, "image/png") for r in references],
                                            "aspect_ratio": "16:9",
                                            "num_images": 1,
                                            "output_format": "png",
                                        }
                                elif is_spiritual_img and not cast_for_model and (opts_img.get("spiritual_image_engine") or "gemini") == "flux_ultra":
                                    endpoint = "fal-ai/flux-pro/v1.1-ultra"
                                    body = {
                                        "prompt": shot_prompt_text,
                                        "aspect_ratio": "16:9",
                                        "num_images": 1,
                                        "output_format": "png",
                                        "enable_safety_checker": True,
                                    }
                                elif is_spiritual_img and not cast_for_model and (opts_img.get("spiritual_image_engine") or "gemini") == "gemini":
                                    endpoint = "fal-ai/nano-banana-pro"
                                    body = {
                                        "prompt": shot_prompt_text[:1900],
                                        "aspect_ratio": "16:9",
                                        "num_images": 1,
                                        "output_format": "png",
                                    }
                                else:
                                    img_style = (row.payload.get("options") or {}).get("image_style", "realistic")
                                    extra_neg = (
                                        NON_PHOTO_NEGATIVE_PROMPT
                                        if img_style in {"digital_art", "oil_painting", "watercolor", "anime", "animated"}
                                        else ""
                                    )
                                    endpoint, body = zimage_request(
                                        row.payload["prompts"][index],
                                        references,
                                        {"width": 1920, "height": 1024},
                                        extra_negative=extra_neg,
                                    )
                                active_endpoint = endpoint
                                _img_ovr_seq = str((row.checkpoint or {}).get("image_engine_override") or "").strip().lower()
                                _seq_used_openai = False
                                if _img_ovr_seq == "openai":
                                    _cfg_sq = provider_config()
                                    _oa_sq_p = _cfg_sq.platforms.get("openai")
                                    _oa_sq_k = _oa_sq_p.api_key.get_secret_value() if (_oa_sq_p and _oa_sq_p.api_key) else ""
                                    _oa_sq_m = next(
                                        (r.model for r in _cfg_sq.roles.values() if r.platform == "openai" and r.model and ("image" in r.model or "dall-e" in r.model)),
                                        "gpt-image-2.6-sunburst",
                                    )
                                    result = submit_image_openai(_oa_sq_k, _oa_sq_m, str(body.get("prompt") or shot_prompt_text)[:3500], references[:4], quality="medium")
                                    _seq_used_openai = True
                                else:
                                    try:
                                        task = submit_fal(key, endpoint, body)
                                        row.checkpoint = {**row.checkpoint, "fal_task": task, "fal_endpoint": endpoint}
                                        db.commit()
                                    except httpx.HTTPStatusError as _seq_fe:
                                        if _seq_fe.response is None or _seq_fe.response.status_code not in {402, 403, 429, 502, 503}:
                                            raise
                                        _cfg_sq = provider_config()
                                        _oa_sq_p = _cfg_sq.platforms.get("openai")
                                        _oa_sq_k = _oa_sq_p.api_key.get_secret_value() if (_oa_sq_p and _oa_sq_p.api_key) else ""
                                        if not _oa_sq_k:
                                            raise
                                        _oa_sq_m = next(
                                            (r.model for r in _cfg_sq.roles.values() if r.platform == "openai" and r.model and ("image" in r.model or "dall-e" in r.model)),
                                            "gpt-image-2.6-sunburst",
                                        )
                                        result = submit_image_openai(_oa_sq_k, _oa_sq_m, str(body.get("prompt") or shot_prompt_text)[:3500], references[:4], quality="medium")
                                        _seq_used_openai = True
                            if not _seq_used_openai:
                                try:
                                    response = poll_fal(key, active_endpoint, task)
                                except ValueError:
                                    row.checkpoint = {**row.checkpoint, "sent": False, "fal_task": None, "fal_endpoint": None}
                                    db.commit()
                                    raise
                                except httpx.HTTPStatusError as http_err:
                                    if http_err.response is not None and http_err.response.status_code == 422:
                                        retries_422 = int((row.checkpoint or {}).get("fal_422_retries") or 0) + 1
                                        row.checkpoint = {
                                            **row.checkpoint,
                                            "sent": False,
                                            "fal_task": None,
                                            "fal_endpoint": None,
                                            "fal_422_retries": retries_422,
                                        }
                                        db.commit()
                                        if retries_422 <= 3:
                                            raise JobPending("fal image returned 422 no_media_generated; retrying shot")
                                    raise
                                if response is None:
                                    raise JobPending("Waiting for song artwork")
                                output = root / "provider.png"
                                download_media(
                                    response["images"][0]["url"],
                                    provider_config().platforms["fal"].media_hosts,
                                    output,
                                    limit=32 * 1024 * 1024,
                                )
                                result = output.read_bytes()
                    except httpx.HTTPStatusError as e:
                        if e.response.status_code in {
                            400,
                            401,
                            403,
                            404,
                            413,
                            422,
                            429,
                        } and not row.checkpoint.get("fal_task"):
                            row.checkpoint = {**row.checkpoint, "sent": False}
                            db.commit()
                        raise
                    qa_retries = dict((row.checkpoint or {}).get("qa_retries") or {})
                    if not reused_free_image and int(qa_retries.get(str(index), 0)) < 1:
                        expected_n = len(active_cast) if "active_cast" in locals() else len(row.payload.get("context", {}).get("cast", []))
                        qa_anchor = anchor_bytes if "anchor_bytes" in locals() else None
                        qa_ok, qa_issue = _vision_anatomy_qa(result, expected_n, anchor_bytes=qa_anchor)
                        if not qa_ok:
                            qa_retries[str(index)] = int(qa_retries.get(str(index), 0)) + 1
                            row.checkpoint = {
                                **(row.checkpoint or {}),
                                "sent": False,
                                "fal_task": None,
                                "qa_retries": qa_retries,
                                "last_qa_issue": qa_issue[:200],
                            }
                            db.commit()
                            raise JobPending(f"Auto-regenerating image {index + 1} due to QA defect: {qa_issue[:120]}")
                    storage().put(logical, result)
                with Image.open(io.BytesIO(result)) as picture:
                    if picture.width * picture.height > 32_000_000:
                        raise TerminalJobError("Artwork is too large")
                    picture.verify()
                path = root / "artwork.png"
                path.write_bytes(result)
                asset_id = uuid.uuid5(row.id, f"image-{index}")
                save_asset(db, job, path, logical, asset_id, "image/png", "song-video-artwork")
                db.add(
                    SongVideoImage(
                        workspace_id=row.workspace_id, song_video_id=row.id, asset_id=asset_id, position=index
                    )
                )
                unit = row.payload["unit_estimate_microusd"]
                funds = budget(db, row.workspace_id)
                funds.reserved_microusd -= unit
                if not locals().get("reused_free_image", False):
                    funds.spent_microusd += unit
                row.checkpoint = {
                    **row.checkpoint,
                    "sent": False,
                    "fal_task": None,
                    "remaining": row.checkpoint["remaining"] - unit,
                }
                row.status = "rendering" if index + 1 == count else "generating"
                db.commit()
                raise JobPending("Artwork saved; preparing the next approved step")
            is_motion = (row.payload["options"].get("video_type", "still") != "still") or bool((row.checkpoint or {}).get("upgraded_to_motion"))
            if is_motion and not row.motion.get("approved"):
                cp_done = dict(row.checkpoint or {})
                cp_done.setdefault("images_finished_at", datetime.now(timezone.utc).isoformat())
                row.checkpoint = cp_done
                row.status = "storyboard_review"
                db.commit()
                return {"storyboard_ready": True, "image_count": count}
            clips = None
            if is_motion:
                from musicstudio.cinematic_motion import _lipsync_positions, lipsync_step, motion_step

                clips = motion_step(db, row, job, root, images)
                ls_positions = _lipsync_positions(row)
                ls_done = (row.checkpoint or {}).get("lipsync_done") or {}
                ls_pending = (row.checkpoint or {}).get("lipsync_tasks") or {}
                if ls_positions and any(str(p) not in ls_done for p in ls_positions):
                    if not (row.checkpoint or {}).get("lipsync_approved") and not ls_pending:
                        row.status = "clips_review"
                        db.commit()
                        return {"clips_ready": True, "clip_count": len(clips)}
                    clips = lipsync_step(db, row, job, root, clips)
                # ── VIDEO-STAGE CAMERA CHOREOGRAPHY ENGINE (CONCERTS ONLY) ──
                # Build all YPP-safe choreographed broadcast cuts (supersampled virtual camera moves,
                # 5-Act lighting progression, and vocal-isolated Suno lip-sync) RIGHT HERE in Video Clips
                # so the user can preview every final cut BEFORE Assemble 4K — keeping Assemble 4K 100% dumb!
                _opts_vc = row.payload.get("options") or {}
                _plan_vc = db.scalar(
                    select(CreativePlan)
                    .where(CreativePlan.song_id == row.song_id, CreativePlan.workspace_id == row.workspace_id)
                    .order_by(CreativePlan.created_at.desc())
                )
                _sel_vc = (_plan_vc.selection if (_plan_vc and isinstance(_plan_vc.selection, dict)) else {})
                _is_concert_vc = str(_opts_vc.get("production_format") or _sel_vc.get("production_format") or "").strip().lower() == "concert"
                _mc_mode_vc = str(_opts_vc.get("concert_edit_mode") or _sel_vc.get("concert_edit_mode") or "standard").strip().lower()
                _mc_edl_vc = (
                    (_plan_vc.checkpoint or {}).get("multicam_broadcast_edl")
                    if (_plan_vc and isinstance(_plan_vc.checkpoint, dict))
                    else None
                )
                _ci_tl_vc = (
                    (_plan_vc.checkpoint or {}).get("concert_instrument_timeline")
                    if (_plan_vc and isinstance(_plan_vc.checkpoint, dict))
                    else None
                )
                if (
                    _is_concert_vc
                    and _mc_mode_vc == "multicam_broadcast"
                    and isinstance(_mc_edl_vc, list)
                    and len(_mc_edl_vc) >= 4
                    and isinstance(_ci_tl_vc, list)
                    and len(_ci_tl_vc) >= 4
                    and len(clips) >= 4
                ):
                    _clip_asset_by_pos = {int(c.position): db.get(Asset, c.asset_id) for c in clips}
                    _clip_sha_by_pos = {
                        int(c.position): (getattr(_clip_asset_by_pos.get(int(c.position)), "checksum", "") or str(c.asset_id))
                        for c in clips
                    }
                    _master_sig = hashlib.sha256(
                        ("|".join(f"{p}:{_clip_sha_by_pos[p]}" for p in sorted(_clip_sha_by_pos)) + f"|{len(_mc_edl_vc)}").encode()
                    ).hexdigest()[:16]
                    _existing_choreo = (row.checkpoint or {}).get("choreographed_cuts")
                    _pp_approved = bool((row.checkpoint or {}).get("post_processing_approved") or (row.checkpoint or {}).get("lipsync_approved") or (row.checkpoint or {}).get("assemble_approved"))
                    if (
                        _pp_approved
                        and (
                            (row.checkpoint or {}).get("choreographed_master_sig") != _master_sig
                            or not isinstance(_existing_choreo, list)
                            or len(_existing_choreo) < 4
                        )
                    ):
                        try:
                            from musicstudio.concert_choreography import build_choreographed_broadcast_cuts

                            _master_paths_vc = [
                                materialize(db, c.asset_id, row.workspace_id, root, f"master-cam-{c.position}")
                                for c in clips
                            ]
                            _sv_aud_vc = db.get(SongVersion, row.song_version_id) if row.song_version_id else None
                            _aud_path_vc = (
                                materialize(db, _sv_aud_vc.asset_id, row.workspace_id, root, "choreo-suno-audio")
                                if (_sv_aud_vc and _sv_aud_vc.asset_id)
                                else None
                            )
                            _cache_root_vc = Path("/media/_studio_cache") / str(row.id)
                            _choreo_dir = root / "choreo-stage3"
                            _choreo_t0_dt = datetime.now(timezone.utc)
                            _choreo_t0_m = time.monotonic()
                            _est_ls_cnt = sum(1 for _e in _mc_edl_vc if isinstance(_e, dict) and (_e.get("needs_lipsync") or _e.get("camera_type") == "vocal_closeup"))
                            _est_choreo_only_s = max(25, len(_mc_edl_vc) * 7)
                            _est_ls_only_s = max(20, _est_ls_cnt * 22)
                            _est_ls_usd = round(_est_ls_cnt * 0.014, 2)
                            _est_choreo_s = _est_choreo_only_s + _est_ls_only_s
                            _pp_steps_live: list[dict] = [
                                {
                                    "step": 1,
                                    "key": "camera_choreography",
                                    "label": f"Local Camera Choreography ({len(_mc_edl_vc)} Broadcast Cuts · $0.00)",
                                    "status": "running",
                                    "model": "FFmpeg 2560x1440 ($0.00)",
                                    "started_at": _choreo_t0_dt.isoformat(),
                                    "finished_at": None,
                                    "duration_seconds": None,
                                    "estimated_max_seconds": _est_choreo_only_s,
                                    "summary": f"Slicing {len(_mc_edl_vc)} virtual-camera cuts (push-in, pan, punch-in, 5-act lighting) from {len(clips)} master clips...",
                                    "error": "",
                                },
                                {
                                    "step": 2,
                                    "key": "kling_lipsync",
                                    "label": f"Kling LipSync ({_est_ls_cnt} Vocal Close-Ups · ~${_est_ls_usd:.2f})",
                                    "status": "pending",
                                    "model": "fal-ai/kling-video/lipsync/audio-to-video",
                                    "started_at": None,
                                    "finished_at": None,
                                    "duration_seconds": None,
                                    "estimated_max_seconds": _est_ls_only_s,
                                    "summary": f"Waiting for Step 1 to finish before lip-syncing {_est_ls_cnt} vocal close-up cuts to isolated Suno vocals.",
                                    "error": "",
                                },
                            ]

                            def _save_pp_steps() -> None:
                                row.checkpoint = {
                                    **(row.checkpoint or {}),
                                    "post_processing_steps": [dict(s) for s in _pp_steps_live],
                                }
                                db.commit()

                            def _on_pp_step(step_key: str, st: str, info_d: dict) -> None:
                                now_iso = datetime.now(timezone.utc).isoformat()
                                if step_key == "choreo":
                                    s1 = _pp_steps_live[0]
                                    s1["status"] = st
                                    if st == "running":
                                        if not s1.get("started_at"):
                                            s1["started_at"] = now_iso
                                        if info_d.get("done") is not None:
                                            _d_c = int(info_d.get("done") or 0)
                                            _t_c = int(info_d.get("total_cuts") or len(_mc_edl_vc))
                                            s1["summary"] = f"Rendering broadcast cuts ({_d_c}/{_t_c}) locally ($0.00)..."
                                    else:
                                        s1["finished_at"] = now_iso
                                        s1["duration_seconds"] = info_d.get("duration_seconds")
                                        if st == "completed":
                                            _rc_n = int(info_d.get("reused_cuts") or 0)
                                            _nr_n = int(info_d.get("newly_rendered") or 0)
                                            if _rc_n > 0 and _nr_n == 0:
                                                s1["summary"] = f"Skipped — reused all {_rc_n} existing broadcast cuts ($0.00)."
                                            elif _rc_n > 0:
                                                s1["summary"] = f"Rendered {_nr_n} missing cuts + reused {_rc_n} existing ($0.00)."
                                            else:
                                                s1["summary"] = f"Rendered {info_d.get('rendered_cuts', len(_mc_edl_vc))} supersampled broadcast cuts locally ($0.00)."
                                        elif info_d.get("error"):
                                            s1["error"] = str(info_d["error"])
                                elif step_key == "lipsync":
                                    s2 = _pp_steps_live[1]
                                    s2["status"] = st
                                    if info_d.get("model"):
                                        s2["model"] = str(info_d["model"])
                                    if st == "running":
                                        if not s2.get("started_at"):
                                            s2["started_at"] = now_iso
                                        if info_d.get("done") is not None:
                                            _d_l = int(info_d.get("done") or 0)
                                            _p_l = int(info_d.get("planned") or _est_ls_cnt)
                                            s2["summary"] = f"Lip-syncing vocal close-ups ({_d_l}/{_p_l} done)..."
                                        else:
                                            s2["summary"] = f"Lip-syncing {info_d.get('planned', _est_ls_cnt)} vocal close-ups to vocal-formant-isolated Suno audio..."
                                    else:
                                        s2["finished_at"] = now_iso
                                        s2["duration_seconds"] = info_d.get("duration_seconds")
                                        done_n = int(info_d.get("done") or 0)
                                        plan_n = int(info_d.get("planned") or _est_ls_cnt)
                                        reused_ls_n = int(info_d.get("reused") or 0)
                                        if st == "completed":
                                            if reused_ls_n >= plan_n and plan_n > 0:
                                                s2["summary"] = f"Skipped — reused all {reused_ls_n} already lip-synced vocal cuts ($0.00)."
                                            else:
                                                _new_ls_n = max(0, done_n - reused_ls_n)
                                                s2["summary"] = f"Lip-synced {done_n}/{plan_n} vocal close-ups ({_new_ls_n} new · ~${_new_ls_n * 0.014:.2f})."
                                        if info_d.get("error"):
                                            s2["error"] = str(info_d["error"])
                                _save_pp_steps()

                            # Idempotency: materialize any already-created choreographed cuts whose source master clip hasn't changed
                            _choreo_dir.mkdir(parents=True, exist_ok=True)
                            _existing_cuts_map: dict[int, dict] = {}
                            _clip_aid_by_pos = {int(c.position): str(c.asset_id) for c in clips}
                            if isinstance(_existing_choreo, list):
                                for _ec in _existing_choreo:
                                    if not isinstance(_ec, dict) or not _ec.get("asset_id"):
                                        continue
                                    try:
                                        _ec_idx = int(_ec.get("cut_index") or 0)
                                        _ec_aid = uuid.UUID(str(_ec["asset_id"]))
                                        _ec_ci = int(_ec.get("camera_index") or 0)
                                        # Only reuse if cut asset exists AND source master clip wasn't recreated (check content hash AND timestamp!)
                                        _ec_src_aid = str(_ec.get("source_master_asset_id") or "")
                                        if _ec_src_aid and _clip_aid_by_pos.get(_ec_ci) and _ec_src_aid != _clip_aid_by_pos.get(_ec_ci):
                                            continue
                                        _ec_src_sha = str(_ec.get("source_master_checksum") or "")
                                        _cur_src_sha = _clip_sha_by_pos.get(_ec_ci, "")
                                        if _ec_src_sha and _cur_src_sha and _ec_src_sha != _cur_src_sha:
                                            continue
                                        _cut_asset_obj = db.get(Asset, _ec_aid)
                                        if not _cut_asset_obj:
                                            continue
                                        _master_asset_obj = _clip_asset_by_pos.get(_ec_ci)
                                        if (
                                            not _ec_src_sha
                                            and _master_asset_obj is not None
                                            and getattr(_master_asset_obj, "created_at", None) is not None
                                            and getattr(_cut_asset_obj, "created_at", None) is not None
                                            and _master_asset_obj.created_at > _cut_asset_obj.created_at
                                        ):
                                            # Master clip was recreated after this cut was rendered -> force rebuild of this cut!
                                            continue
                                        _ec_path = materialize(db, _ec_aid, row.workspace_id, _choreo_dir, f"choreo-cut-{_ec_idx:03d}")
                                        if _ec_path.exists() and _ec_path.stat().st_size > 15000:
                                            _existing_cuts_map[_ec_idx] = {
                                                "path": _ec_path,
                                                "lipsynced": bool(_ec.get("lipsynced")),
                                            }
                                    except Exception:
                                        continue

                            # Live per-cut persistence map so every cut flips Pending -> Ready / Lip-Syncing... -> Lip-Sync ✓ in real time!
                            _live_cuts_by_idx: dict[int, dict] = {}
                            if isinstance(_existing_choreo, list):
                                for _ec_init in _existing_choreo:
                                    if isinstance(_ec_init, dict) and _ec_init.get("asset_id"):
                                        _ci_init = int(_ec_init.get("cut_index") or 0)
                                        if _ci_init in _existing_cuts_map:
                                            _live_cuts_by_idx[_ci_init] = dict(_ec_init)

                            def _persist_single_cut(sp_c: dict, phase_c: str) -> None:
                                try:
                                    _c_idx = int(sp_c["cut_index"])
                                    if phase_c == "lipsync_running":
                                        if _c_idx in _live_cuts_by_idx:
                                            _live_cuts_by_idx[_c_idx]["lipsync_status"] = "running"
                                            row.checkpoint = {
                                                **(row.checkpoint or {}),
                                                "choreographed_cuts": [v for _, v in sorted(_live_cuts_by_idx.items())],
                                            }
                                            db.commit()
                                        return
                                    if phase_c == "lipsync_failed":
                                        if _c_idx in _live_cuts_by_idx:
                                            _live_cuts_by_idx[_c_idx]["lipsync_status"] = "pending"
                                            row.checkpoint = {
                                                **(row.checkpoint or {}),
                                                "choreographed_cuts": [v for _, v in sorted(_live_cuts_by_idx.items())],
                                            }
                                            db.commit()
                                        return
                                    _cp_file: Path = sp_c["out_path"]
                                    if not _cp_file.exists() or _cp_file.stat().st_size <= 15000:
                                        return
                                    _cb = _cp_file.read_bytes()
                                    _c_sha = hashlib.sha256(_cb).hexdigest()[:12]
                                    _c_lkey = f"workspaces/{row.workspace_id}/song-videos/{row.id}/choreo-cut-{_c_idx:03d}-{_c_sha}.mp4"
                                    _c_aid = uuid.uuid5(row.id, f"choreo-cut-{_c_idx}-{_master_sig}-{_c_sha}")
                                    if not db.get(Asset, _c_aid):
                                        storage().put(_c_lkey, _cb)
                                        save_asset(db, job, _cp_file, _c_lkey, _c_aid, "video/mp4", "concert-choreo-cut")
                                    _live_cuts_by_idx[_c_idx] = {
                                        "cut_index": _c_idx,
                                        "asset_id": str(_c_aid),
                                        "source_master_asset_id": _clip_aid_by_pos.get(int(sp_c["camera_index"]), ""),
                                        "source_master_checksum": _clip_sha_by_pos.get(int(sp_c["camera_index"]), ""),
                                        "camera_index": int(sp_c["camera_index"]),
                                        "camera_type": str(sp_c["camera_type"]),
                                        "camera_move": str(sp_c["camera_move"]),
                                        "act_grade": str(sp_c["act_grade"]),
                                        "start_sec": float(sp_c["start_sec"]),
                                        "end_sec": float(sp_c["end_sec"]),
                                        "duration_sec": float(sp_c["duration_sec"]),
                                        "musical_moment": str(sp_c["musical_moment"]),
                                        "lipsynced": bool(sp_c.get("lipsynced")),
                                        "lipsync_status": "done" if sp_c.get("lipsynced") else ("pending" if sp_c.get("needs_lipsync") else ""),
                                    }
                                    row.checkpoint = {
                                        **(row.checkpoint or {}),
                                        "choreographed_cuts": [v for _, v in sorted(_live_cuts_by_idx.items())],
                                    }
                                    db.commit()
                                except Exception as _pc_exc:
                                    try:
                                        db.rollback()
                                    except Exception:
                                        pass
                                    print(f"[concert-choreo] live cut save warn: {_pc_exc!r}", flush=True)

                            row.checkpoint = {
                                **(row.checkpoint or {}),
                                # Immediately drop invalidated cuts (e.g. from a recreated master clip) so UI shows Pending -> Ready live!
                                "choreographed_cuts": [v for _, v in sorted(_live_cuts_by_idx.items())],
                                "post_processing_steps": [dict(s) for s in _pp_steps_live],
                                "choreo_pipeline_log": {
                                    "status": "running",
                                    "started_at": _choreo_t0_dt.isoformat(),
                                    "estimated_max_seconds": _est_choreo_s,
                                    "total_cuts": len(_mc_edl_vc),
                                    "lipsync_planned": _est_ls_cnt,
                                    "detail": f"Rendering {len(_mc_edl_vc)} choreographed broadcast cuts ($0 local) + {_est_ls_cnt} Kling LipSync vocal close-ups...",
                                },
                            }
                            db.commit()
                            _built_cuts = build_choreographed_broadcast_cuts(
                                master_paths=_master_paths_vc,
                                edl=_mc_edl_vc,
                                cameras_meta=_ci_tl_vc,
                                audio_path=_aud_path_vc,
                                work_dir=_choreo_dir,
                                cache_root=_cache_root_vc,
                                on_step_update=_on_pp_step,
                                on_cut_ready=_persist_single_cut,
                                existing_cuts_by_idx=_existing_cuts_map,
                            )
                            if len(_built_cuts) >= 4:
                                _saved_choreo_meta: list[dict] = []
                                for _bc in _built_cuts:
                                    _cut_p: Path = _bc["out_path"]
                                    _cut_idx = int(_bc["cut_index"])
                                    _cut_bytes = _cut_p.read_bytes()
                                    _cut_sha = hashlib.sha256(_cut_bytes).hexdigest()[:12]
                                    _cut_lkey = f"workspaces/{row.workspace_id}/song-videos/{row.id}/choreo-cut-{_cut_idx:03d}-{_cut_sha}.mp4"
                                    _cut_aid = uuid.uuid5(row.id, f"choreo-cut-{_cut_idx}-{_master_sig}-{_cut_sha}")
                                    if not db.get(Asset, _cut_aid):
                                        storage().put(_cut_lkey, _cut_bytes)
                                        save_asset(db, job, _cut_p, _cut_lkey, _cut_aid, "video/mp4", "concert-choreo-cut")
                                    _saved_choreo_meta.append(
                                        {
                                            "cut_index": _cut_idx,
                                            "asset_id": str(_cut_aid),
                                            "source_master_asset_id": _clip_aid_by_pos.get(int(_bc["camera_index"]), ""),
                                            "source_master_checksum": _clip_sha_by_pos.get(int(_bc["camera_index"]), ""),
                                            "camera_index": int(_bc["camera_index"]),
                                            "camera_type": str(_bc["camera_type"]),
                                            "camera_move": str(_bc["camera_move"]),
                                            "act_grade": str(_bc["act_grade"]),
                                            "start_sec": float(_bc["start_sec"]),
                                            "end_sec": float(_bc["end_sec"]),
                                            "duration_sec": float(_bc["duration_sec"]),
                                            "musical_moment": str(_bc["musical_moment"]),
                                            "lipsynced": bool(_bc["lipsynced"]),
                                        }
                                    )
                                _ls_done_cnt = sum(1 for _cm in _saved_choreo_meta if _cm.get("lipsynced"))
                                _choreo_elapsed = round(time.monotonic() - _choreo_t0_m, 1)
                                row.checkpoint = {
                                    **(row.checkpoint or {}),
                                    "choreographed_cuts": _saved_choreo_meta,
                                    "choreographed_master_sig": _master_sig,
                                    "choreo_pipeline_log": {
                                        "status": "completed",
                                        "started_at": _choreo_t0_dt.isoformat(),
                                        "finished_at": datetime.now(timezone.utc).isoformat(),
                                        "duration_seconds": _choreo_elapsed,
                                        "estimated_max_seconds": _est_choreo_s,
                                        "total_cuts": len(_saved_choreo_meta),
                                        "lipsync_done": _ls_done_cnt,
                                        "detail": f"Rendered {len(_saved_choreo_meta)} broadcast cuts ($0 local) + {_ls_done_cnt} Kling LipSync vocal close-ups",
                                    },
                                }
                                db.commit()
                        except Exception as _choreo_exc:
                            try:
                                db.rollback()
                            except Exception:
                                pass
                            print(f"[concert-choreo] post-processing save error: {_choreo_exc!r}", flush=True)
                # Always pause after the last video clip finishes so the user can review clips,
                # inspect QA badges, run a 15s Quick Cut, or retake individual clips before 4K Assembly!
                if not (row.checkpoint or {}).get("assemble_approved"):
                    cp_clips_done = dict(row.checkpoint or {})
                    cp_clips_done.setdefault("clips_finished_at", datetime.now(timezone.utc).isoformat())
                    row.checkpoint = cp_clips_done
                    row.status = "clips_review"
                    db.commit()
                    return {"clips_ready": True, "clip_count": len(clips)}
            db.refresh(job)
            if job.status != "running" or job.attempts != attempt:
                raise TerminalJobError("Stopped by user")
            # Serialize 4K FFmpeg assemblies (Max 1 active 4K render at a time so all 4 CPUs focus on 1 render at full speed!)
            _now_4k = datetime.now(timezone.utc)
            _other_4k = db.scalar(
                select(SongVideo.id)
                .join(Job, Job.id == SongVideo.id)
                .where(
                    SongVideo.id != row.id,
                    SongVideo.status == "rendering",
                    Job.status == "running",
                    Job.lease_until >= _now_4k,
                )
            )
            if _other_4k:
                cp_wait = dict(row.checkpoint or {})
                cp_wait["assemble_steps"] = [
                    {
                        "key": "beat_sync",
                        "label": "Queued for 4K Assembly",
                        "status": "pending",
                        "detail": "Waiting for another production's 4K assembly to finish so this render gets full CPU speed",
                    }
                ]
                row.checkpoint = cp_wait
                db.commit()
                raise JobPending("Queued — waiting for active 4K assembly to finish", delay=10)
            cp_asm = dict(row.checkpoint or {})
            cp_asm["assemble_started_at"] = datetime.now(timezone.utc).isoformat()
            row.checkpoint = cp_asm
            row.status = "rendering"
            db.commit()
            paths = [
                materialize(db, i.asset_id, row.workspace_id, root, f"image-{i.position}") for i in images
            ]
            if clips is not None:
                paths = [
                    materialize(db, c.asset_id, row.workspace_id, root, f"clip-{c.position}") for c in clips
                ]
            audio = materialize(db, version.asset_id, row.workspace_id, root, "audio")
            main_video = root / "song-main.mp4"
            output = root / "song-video.mp4"
            res = row.payload["options"]["resolution"]
            opts = row.payload["options"]
            ctx = row.payload.get("context") or {}
            song_row = db.get(Song, row.song_id)
            cp_ov = (row.checkpoint or {}).get("title_overlay_text_override")
            if cp_ov is not None:
                ov_text = str(cp_ov).strip()
            else:
                ov_text = (opts.get("title_overlay_text") or "").strip()
            ov_sub = (opts.get("title_overlay_subtitle") or "").strip()
            ov_lang = "en" if (ov_text and ov_text.isascii()) else ((song_row.language if song_row and song_row.language else "") or ctx.get("language") or "en")
            ov_png = None
            if ov_text:
                ow, oh = (3840, 2160) if res == "4k" else (1920, 1080)
                ov_png = render_title_overlay_png(
                    ow,
                    oh,
                    ov_text,
                    ov_sub,
                    opts.get("title_overlay_position") or "bottom_right",
                    opts.get("title_overlay_style") or "cinematic_gold",
                    ov_lang,
                    root / "title-overlay.png",
                )
            plan_row = db.scalar(
                select(CreativePlan)
                .where(
                    CreativePlan.song_id == row.song_id,
                    CreativePlan.workspace_id == row.workspace_id,
                )
                .order_by(CreativePlan.created_at.desc())
            )
            plan_sel = (plan_row.selection or {}) if plan_row else {}
            is_mantra_plan = bool(
                (plan_sel.get("mantra_text") or "").strip()
                or plan_sel.get("theme") == "spiritual_mantra"
                or plan_sel.get("production_format") in {"spiritual_mantra", "spiritual_energetic_mantra"}
            )
            _, mantra_loop_factor = (
                compute_mantra_cycle(int(plan_sel.get("mantra_repetitions") or 1))
                if is_mantra_plan
                else (1, 1)
            )
            cycle_target = root / "song-cycle.mp4" if mantra_loop_factor > 1 else main_video
            if is_motion:
                from musicstudio.storage import storage as _storage

                cache_root = _storage().path(f"workspaces/{row.workspace_id}/song-videos/{row.id}/4k-cache")

                def _check_asm_cancelled():
                    db.refresh(job)
                    if job.status != "running" or job.attempts != attempt or not authorized_job(db, job):
                        raise TerminalJobError("Stopped by user")

                def _on_clip_done(done_n: int, total_n: int):
                    cp_p = dict(row.checkpoint or {})
                    cp_p["assemble_progress"] = {"completed_clips": done_n, "total_clips": total_n}
                    row.checkpoint = cp_p
                    db.commit()

                _assemble_steps_state: list[dict] = [
                    {"key": "beat_sync", "title": "Beat-Grid, Pacing & Speed-Ramp Analysis", "status": "pending", "detail": "Waiting to start"},
                    {"key": "clip_prep", "title": "Clip Prep, Speed-Ramping & 4K Cache", "status": "pending", "detail": "Waiting to start"},
                    {"key": "ai_foley", "title": "AI Foley & Cinema SFX Audio Stem", "status": "pending", "detail": "Waiting to start"},
                    {"key": "stitch_4k", "title": "Transitions, 70mm Film Grade, Audio Mix & 4K Encode", "status": "pending", "detail": "Waiting to start"},
                    {"key": "wgm_intro", "title": "WGM Studios 4K Intro Prepend", "status": "pending", "detail": "Waiting to start"},
                    {"key": "save_master", "title": "Finalize & Save 4K Master MP4", "status": "pending", "detail": "Waiting to start"},
                ]

                def _on_asm_step(key: str, title: str, status: str, detail: str = "", extra: dict | None = None):
                    now_iso = datetime.now(timezone.utc).isoformat()
                    found = False
                    for st in _assemble_steps_state:
                        if st["key"] == key:
                            st["title"] = title
                            st["status"] = status
                            st["detail"] = detail
                            st["updated_at"] = now_iso
                            if status == "running" and not st.get("started_at"):
                                st["started_at"] = now_iso
                            if status == "completed":
                                st["finished_at"] = now_iso
                            if extra:
                                st["extra"] = extra
                            found = True
                            break
                    if not found:
                        _assemble_steps_state.append(
                            {"key": key, "title": title, "status": status, "detail": detail, "updated_at": now_iso, "extra": extra or {}}
                        )
                    cp_s = dict(row.checkpoint or {})
                    cp_s["assemble_steps"] = [dict(x) for x in _assemble_steps_state]
                    row.checkpoint = cp_s
                    db.commit()

                cp_s0 = dict(row.checkpoint or {})
                cp_s0["assemble_steps"] = [dict(x) for x in _assemble_steps_state]
                row.checkpoint = cp_s0
                db.commit()

                cp_ext_flag = (row.checkpoint or {}).get("smart_clip_extension_override")
                smart_extend = bool(cp_ext_flag) if cp_ext_flag is not None else bool(opts.get("smart_clip_extension", False))
                is_spiritual_asm = (
                    opts.get("theme") in {"spiritual_devotional", "spiritual_mantra"}
                    or opts.get("mood") == "devotional"
                    or bool((opts.get("deity_name") or "").strip())
                )
                _tts_timings = (
                    (plan_row.checkpoint or {}).get("tts_chapter_timings")
                    if plan_row and isinstance(plan_row.checkpoint, dict)
                    else None
                )
                _fin = (row.checkpoint or {}).get("cinema_finishing") if isinstance((row.checkpoint or {}).get("cinema_finishing"), dict) else {}
                _bp_asm = (
                    (plan_row.checkpoint or {}).get("production_blueprint")
                    if plan_row and isinstance(plan_row.checkpoint, dict)
                    and isinstance((plan_row.checkpoint or {}).get("production_blueprint"), dict)
                    else {}
                )
                _title_cards_on = bool(_fin.get("title_cards", False))
                _open_title = ""
                _close_epilogue = ""
                _film_title_for_card = str((song_row.title if song_row else "") or _fin.get("opening_title_card") or _bp_asm.get("opening_title_card") or "").strip()
                _fal_plat_asm = provider_config().platforms.get("fal")
                _fal_key_asm = _fal_plat_asm.api_key.get_secret_value() if (_fal_plat_asm and _fal_plat_asm.api_key) else ""
                _fal_hosts_asm = set(_fal_plat_asm.media_hosts) if (_fal_plat_asm and _fal_plat_asm.media_hosts) else set()
                _srt_out = root / "subtitles.srt"
                _script_text_asm = ""
                if plan_row and plan_row.lyrics_document_id:
                    from musicstudio.models import LyricsVersion as _LyricsVerSub

                    _lv_sub = db.scalar(
                        select(_LyricsVerSub)
                        .where(_LyricsVerSub.document_id == plan_row.lyrics_document_id, _LyricsVerSub.workspace_id == row.workspace_id)
                        .order_by(_LyricsVerSub.version.desc())
                    )
                    if _lv_sub and isinstance(_lv_sub.content, dict):
                        _secs_sub = _lv_sub.content.get("sections") or []
                        if isinstance(_secs_sub, list) and _secs_sub:
                            _script_text_asm = "\n\n".join(str(s.get("text") or "").strip() for s in _secs_sub if isinstance(s, dict) and str(s.get("text") or "").strip())
                        else:
                            _script_text_asm = str(_lv_sub.content.get("text") or _lv_sub.content.get("lyrics") or "")
                if not _script_text_asm and plan_row and isinstance(plan_row.effective, dict):
                    _script_text_asm = str(plan_row.effective.get("song_lyrics") or "")
                _is_concert_asm = str(opts.get("production_format") or plan_sel.get("production_format") or "").strip().lower() == "concert"
                _asm_paths = paths
                _asm_timeline = row.payload["timeline"]
                # Separate Multi-Cam Broadcast Mode: slice fresh 2-3.5s sub-segments from the 9s master camera clips
                # right on every beat & instrument cue at 1.00x real-time speed (Standard mode is 100% untouched!)
                _mc_mode_asm = str(opts.get("concert_edit_mode") or plan_sel.get("concert_edit_mode") or "standard").strip().lower()
                _mc_edl_asm = (
                    (plan_row.checkpoint or {}).get("multicam_broadcast_edl")
                    if (plan_row and isinstance(plan_row.checkpoint, dict))
                    else None
                )
                _target_asm_dur = float(row.payload["duration_seconds"])
                if _is_concert_asm and audio and Path(audio).exists():
                    try:
                        _aud_pr = subprocess.run(
                            ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(audio)],
                            capture_output=True, text=True, timeout=15, check=True,
                        )
                        _real_aud_d = float(_aud_pr.stdout.strip() or 0.0)
                        if _real_aud_d >= 8.0:
                            _target_asm_dur = _real_aud_d
                    except Exception:
                        pass
                _ci_tl_chk = (
                    (plan_row.checkpoint or {}).get("concert_instrument_timeline")
                    if (plan_row and isinstance(plan_row.checkpoint, dict))
                    else None
                )
                _edl_matches_tl = (
                    isinstance(_ci_tl_chk, list)
                    and len(_ci_tl_chk) >= 4
                    and len(paths) >= 4
                    and any(isinstance(x, dict) and bool(x.get("camera_type")) for x in _ci_tl_chk)
                )
                if _is_concert_asm and _mc_mode_asm == "multicam_broadcast" and _edl_matches_tl and isinstance(_mc_edl_asm, list) and _mc_edl_asm and paths:
                    # ── DUMB ASSEMBLE 4K: USE PRE-CHOREOGRAPHED, PRE-LIP-SYNCED BROADCAST CUTS FROM VIDEO CLIPS ──
                    _pre_choreo = (row.checkpoint or {}).get("choreographed_cuts")
                    _cur_m_sig = hashlib.sha256(
                        ("|".join(str(c.asset_id) for c in clips) + f"|{len(_mc_edl_asm)}").encode()
                    ).hexdigest()[:16]
                    _sliced_paths: list[Path] = []
                    _sliced_tl: list[dict] = []
                    if (
                        isinstance(_pre_choreo, list)
                        and len(_pre_choreo) >= 4
                        and (row.checkpoint or {}).get("choreographed_master_sig") == _cur_m_sig
                    ):
                        _on_asm_step(
                            "beat_sync",
                            f"Loaded {len(_pre_choreo)} Pre-Choreographed Broadcast Cuts (0s)",
                            "completed",
                            f"Using {len(_pre_choreo)} pre-rendered & lip-synced broadcast cuts from Video Clips (Dumb Assembly)",
                        )
                        for _pc in _pre_choreo:
                            try:
                                _pc_aid = uuid.UUID(str(_pc["asset_id"]))
                                _pc_path = materialize(db, _pc_aid, row.workspace_id, root, f"dumb-cut-{int(_pc['cut_index']):03d}")
                                _sliced_paths.append(_pc_path)
                                _sliced_tl.append(
                                    {
                                        "scene_index": int(_pc["cut_index"]),
                                        "start_seconds": float(_pc.get("start_sec") or 0.0),
                                        "end_seconds": float(_pc.get("end_sec") or 0.0),
                                        "duration_seconds": float(_pc.get("duration_sec") or 2.8),
                                        "clip_duration_seconds": float(_pc.get("duration_sec") or 2.8),
                                        "section": str(_pc.get("musical_moment") or "concert"),
                                    }
                                )
                            except Exception:
                                continue
                    else:
                        # Seamless fallback for older concerts assembled before Video-Stage Choreography existed
                        from musicstudio.concert_choreography import build_choreographed_broadcast_cuts

                        _mc_dir = root / "multicam-cuts"
                        _built_fb = build_choreographed_broadcast_cuts(
                            master_paths=paths,
                            edl=_mc_edl_asm,
                            cameras_meta=_ci_tl_chk or [],
                            audio_path=Path(audio) if (audio and Path(audio).exists()) else None,
                            work_dir=_mc_dir,
                            cache_root=cache_root,
                        )
                        for _bf in _built_fb:
                            _sliced_paths.append(_bf["out_path"])
                            _sliced_tl.append(
                                {
                                    "scene_index": int(_bf["cut_index"]),
                                    "start_seconds": float(_bf.get("start_sec") or 0.0),
                                    "end_seconds": float(_bf.get("end_sec") or 0.0),
                                    "duration_seconds": float(_bf.get("duration_sec") or 2.8),
                                    "clip_duration_seconds": float(_bf.get("duration_sec") or 2.8),
                                    "section": str(_bf.get("musical_moment") or "concert"),
                                }
                            )
                    if len(_sliced_paths) >= 4:
                        _asm_paths = _sliced_paths
                        _asm_timeline = _sliced_tl
                _pf_asm_low = str(opts.get("production_format") or plan_sel.get("production_format") or "").strip().lower()
                _sg_asm_low = str(opts.get("story_genre") or plan_sel.get("story_genre") or "").strip().lower()
                _is_comedy_asm = _pf_asm_low == "movie_comedy_skit" or _sg_asm_low == "comedy"
                _is_comedy_or_dialogue_asm = _pf_asm_low in {"movie_comedy_skit", "movie_short_film", "movie_short"} or _pf_asm_low.startswith("webseries_")
                _is_vertical_short_asm = (
                    str(plan_sel.get("delivery_format") or opts.get("delivery_format") or "long").strip().lower() == "short"
                    or str(plan_sel.get("aspect_ratio") or opts.get("aspect_ratio") or "16:9").strip() == "9:16"
                )
                render_motion(
                    _asm_paths,
                    audio,
                    cycle_target,
                    _target_asm_dur,
                    res,
                    row.payload.get("vfx") or {},
                    _asm_timeline,
                    row.payload["options"]["video_type"] == "motion_visualizer",
                    overlay_png=ov_png,
                    cache_dir=cache_root,
                    on_clip_progress=_on_clip_done,
                    check_cancelled=_check_asm_cancelled,
                    smart_clip_extension=(False if _is_concert_asm else smart_extend),
                    is_spiritual=is_spiritual_asm,
                    tts_chapter_timings=_tts_timings if isinstance(_tts_timings, list) else None,
                    production_format=str(opts.get("production_format") or plan_sel.get("production_format") or ""),
                    cinemascope_239=(False if _is_vertical_short_asm else (True if str(plan_sel.get("concert_style") or "").strip().lower() == "devotional_epic" else bool(_fin.get("cinemascope_239", False)))),
                    vertical_short=_is_vertical_short_asm,
                    enable_beat_sync=(False if (_is_comedy_or_dialogue_asm or _is_concert_asm) else bool(_fin.get("beat_sync", True))),
                    enable_speed_ramp=(False if (_is_concert_asm or _is_comedy_or_dialogue_asm) else bool(_fin.get("speed_ramp", True))),
                    enable_ai_foley=(False if (_is_concert_asm or _is_comedy_asm) else bool(_fin.get("ai_foley", True))),
                    fal_key=_fal_key_asm,
                    fal_media_hosts=_fal_hosts_asm,
                    opening_title_card=_open_title or (str(song_row.title or "").strip() if (_is_concert_asm and song_row) else ""),
                    closing_epilogue_line=_close_epilogue,
                    on_step_update=_on_asm_step,
                    directors_cut=(row.checkpoint or {}).get("directors_cut") if isinstance((row.checkpoint or {}).get("directors_cut"), dict) else None,
                    dialogue_characters=_bp_asm.get("characters") if isinstance(_bp_asm.get("characters"), list) else None,
                    dialogue_language=str((song_row.language if song_row and song_row.language else "") or ctx.get("language") or "en"),
                    dialogue_audio_mode=str(plan_sel.get("dialogue_audio_mode") or opts.get("dialogue_audio_mode") or "native_omni"),
                    character_voices=(plan_row.checkpoint or {}).get("character_voices") if (plan_row and isinstance(plan_row.checkpoint, dict)) else None,
                    enable_color_match=(False if _is_concert_asm else bool(_fin.get("color_match", True))),
                    story_order_forward=bool(_fin.get("story_order_forward", False)),
                    enable_impact_physics=(False if (_is_comedy_or_dialogue_asm or _is_concert_asm) else bool(_fin.get("impact_physics", True))),
                    burn_subtitles=bool(_fin.get("burn_subtitles", False)),
                    subtitles_out_path=_srt_out,
                    script_text=_script_text_asm,
                    show_chapter_labels=bool(_fin.get("show_chapter_labels", False)),
                    channel_watermark=str(plan_sel.get("channel_watermark") or opts.get("channel_watermark") or "").strip(),
                    no_repeat_shots=bool(
                        str(plan_sel.get("format_category") or opts.get("format_category") or "") == "storytelling"
                        or str(plan_sel.get("storytelling_audio_mode") or opts.get("storytelling_audio_mode") or "") in {"suno_pure_bgm", "suno_bgm_tts", "tts_builtin_bgm"}
                    ),
                )
            else:
                _concert_frame_counts = None
                _ci_tl_asm = (row.checkpoint or {}).get("concert_instrument_timeline") or (
                    (plan_row.checkpoint or {}).get("concert_instrument_timeline") if plan_row else None
                )
                if isinstance(_ci_tl_asm, list) and len(_ci_tl_asm) == len(paths) and len(paths) > 0:
                    _tot_f = max(len(paths) * 24, int(round(float(row.payload["duration_seconds"]) * 24)))
                    _fc = [max(24, int(round(float(w.get("duration_sec") or 4.0) * 24))) for w in _ci_tl_asm]
                    _diff_f = _tot_f - sum(_fc)
                    if _fc:
                        _fc[-1] = max(24, _fc[-1] + _diff_f)
                    _concert_frame_counts = _fc
                render_stills(
                    paths,
                    audio,
                    cycle_target,
                    row.payload["duration_seconds"],
                    res,
                    row.payload.get("vfx"),
                    frame_counts=_concert_frame_counts,
                    overlay_png=ov_png,
                )
            final_duration = float(row.payload["duration_seconds"])
            if mantra_loop_factor > 1:
                looped_audio, final_duration = _loop_audio_crossfade(
                    audio, mantra_loop_factor, root / "audio-looped.wav", fade_s=1.2
                )
                _loop_video_with_audio(cycle_target, looped_audio, main_video, final_duration)
            _pf_run = str(opts.get("production_format") or plan_sel.get("production_format") or "").strip().lower()
            _sg_run = str(opts.get("story_genre") or plan_sel.get("story_genre") or "").strip().lower()
            _is_vertical_short_run = (
                str(plan_sel.get("delivery_format") or opts.get("delivery_format") or "long").strip().lower() == "short"
                or str(plan_sel.get("aspect_ratio") or opts.get("aspect_ratio") or "16:9").strip() == "9:16"
            )
            # Comedy skits, Comedy Web Series & Vertical YouTube Shorts open directly on Frame 1 (no 12.5s landscape WGM logo intro!)
            _is_short_film_run = (
                _pf_run.startswith(("movie_", "webseries_"))
                and _pf_run != "movie_comedy_skit"
                and _sg_run != "comedy"
                and not _is_vertical_short_run
            )
            _prepended_sec = 0.0
            if is_motion and _is_short_film_run:
                _on_asm_step("wgm_intro", "WGM Studios 4K Intro & Title Frame", "running", f"Prepending WGM Studios 4K Intro + Title Frame ('{_film_title_for_card}')...")
                _prepended_sec = prepend_studio_intro(
                    main_video,
                    output,
                    res,
                    cache_root,
                    spiritual=False,
                    title_card_text=_film_title_for_card,
                    title_language=str((song_row.language if song_row and song_row.language else "") or ctx.get("language") or "en"),
                )
                _on_asm_step(
                    "wgm_intro",
                    "WGM Studios 4K Intro & Title Frame",
                    "completed",
                    f"Prepended WGM Studios 4K Intro + Title Frame ({_prepended_sec:.1f}s) before Shot 1",
                )
                # Shift subtitles.srt timestamps by exact prepended intro + title duration so YouTube CC stays synced!
                if _prepended_sec > 0.1 and _srt_out.exists() and _srt_out.stat().st_size > 10:
                    try:
                        import re as _re_srt

                        def _shift_ts(m: _re_srt.Match) -> str:
                            h, mi, se, ms = int(m.group(1)), int(m.group(2)), int(m.group(3)), int(m.group(4))
                            tot_ms = int(round((h * 3600 + mi * 60 + se + _prepended_sec) * 1000)) + ms
                            nh, rem = divmod(tot_ms, 3600_000)
                            nmi, rem = divmod(rem, 60_000)
                            nse, nms = divmod(rem, 1000)
                            return f"{nh:02d}:{nmi:02d}:{nse:02d},{nms:03d}"

                        _orig_srt = _srt_out.read_text(encoding="utf-8")
                        _shifted_srt = _re_srt.sub(r"(\d{2}):(\d{2}):(\d{2}),(\d{3})", _shift_ts, _orig_srt)
                        _srt_out.write_text(_shifted_srt, encoding="utf-8")
                    except Exception:
                        pass
            else:
                # Skip WGM Studios intro prepend for Songs/Documentaries by default (direct Frame 1 retention)
                if is_motion:
                    _on_asm_step("wgm_intro", "Studio Intro Prepend", "completed", "Skipped (direct opening on Frame 1)")
                shutil.copy2(main_video, output)
            if is_motion and _srt_out.exists() and _srt_out.stat().st_size > 10:
                if (row.checkpoint or {}).get("subtitles_asset_id"):
                    _srt_aid = uuid.uuid4()
                    _srt_key = f"workspaces/{row.workspace_id}/song-videos/{row.id}/subtitles-{_srt_aid.hex[:8]}.srt"
                else:
                    _srt_aid = uuid.uuid5(row.id, "subtitles-srt")
                    _srt_key = f"workspaces/{row.workspace_id}/song-videos/{row.id}/subtitles.srt"
                save_asset(db, job, _srt_out, _srt_key, _srt_aid, "text/plain", "song-video-subtitles")
                row.checkpoint = {**(row.checkpoint or {}), "subtitles_asset_id": str(_srt_aid)}
                db.commit()
            final_duration = _probe_media_duration(output, final_duration + _prepended_sec)
            if is_motion:
                _on_asm_step("save_master", "Finalize & Save 4K Master MP4", "running", "Importing 4K master MP4 into Studio Library...")
            db.refresh(job)
            if job.status != "running" or job.attempts != attempt or not authorized_job(db, job):
                raise TerminalJobError("Authorization changed before video import")
            if row.video_asset_id:
                asset_id = uuid.uuid4()
                logical = f"workspaces/{row.workspace_id}/song-videos/{row.id}/video-{asset_id.hex[:8]}.mp4"
            else:
                asset_id = uuid.uuid5(row.id, "video")
                logical = f"workspaces/{row.workspace_id}/song-videos/{row.id}/video.mp4"
            save_asset(db, job, output, logical, asset_id, "video/mp4", "song-video-render")
            # Auto-generate a 1280x720 High-CTR Viral Concert Thumbnail ($0) with stacked bold title + channel watermark
            if _is_concert_asm and output.exists():
                try:
                    _th_p = root / "viral-concert-thumb.jpg"
                    _th_seek = round(max(1.5, min(float(final_duration) * 0.35, max(1.5, float(final_duration) - 2.0))), 2)
                    _th_title = (
                        str((song_row.title if song_row else "") or row.title or "LIVE CONCERT")
                        .replace("\\", "").replace("'", "").replace(":", " ").replace("%", "")
                        .strip()[:32].upper()
                    )
                    _th_cstyle = str(plan_sel.get("concert_style") or "live_band").strip().lower()
                    _th_native = (
                        str(plan_sel.get("native_title") or "")
                        .replace("\\", "").replace("'", "").replace(":", " ").replace("%", "")
                        .strip()[:32]
                    )
                    _th_sub = (
                        _th_native
                        if _th_native
                        else (
                            "145 BPM · FULL-ON RAVE"
                            if _th_cstyle == "psytrance_rave"
                            else (
                                "MAINSTAGE FESTIVAL LIVE"
                                if _th_cstyle == "dj_festival"
                                else ("DEVOTIONAL EPIC · 4K" if _th_cstyle == "devotional_epic" else "LIVE IN CONCERT · 4K")
                            )
                        )
                    )
                    _th_wm = (
                        str(plan_sel.get("channel_watermark") or "")
                        .replace("\\", "").replace("'", "").replace(":", " ").replace("%", "")
                        .strip()[:24].upper()
                    )
                    _th_font_b = "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"
                    _th_font_r = "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"
                    _th_vf_parts = [
                        "scale=1280:720:force_original_aspect_ratio=increase:flags=lanczos",
                        "crop=1280:720",
                        "eq=contrast=1.10:saturation=1.14:brightness=-0.02",
                        "drawbox=x=0:y=500:w=1280:h=40:color=black@0.18:t=fill",
                        "drawbox=x=0:y=540:w=1280:h=45:color=black@0.38:t=fill",
                        "drawbox=x=0:y=585:w=1280:h=135:color=black@0.66:t=fill",
                        "drawbox=x=54:y=554:w=10:h=124:color=0xf59e0b@0.98:t=fill",
                        f"drawtext=fontfile={_th_font_b}:text='{_th_title}':x=84:y=556:fontsize=58:fontcolor=white@0.98:shadowcolor=black@0.88:shadowx=3:shadowy=3",
                        f"drawtext=fontfile={_th_font_r}:text='{_th_sub}':x=86:y=632:fontsize=26:fontcolor=0xfbbf24@0.96:shadowcolor=black@0.85:shadowx=2:shadowy=2",
                    ]
                    if _th_wm:
                        _th_vf_parts.append(
                            f"drawtext=fontfile={_th_font_b}:text='{_th_wm}':x=w-tw-36:y=28:fontsize=24:fontcolor=white@0.82:shadowcolor=black@0.7:shadowx=2:shadowy=2"
                        )
                    subprocess.run(
                        [
                            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                            "-ss", f"{_th_seek:.2f}", "-i", str(output),
                            "-frames:v", "1", "-vf", ",".join(_th_vf_parts),
                            "-q:v", "2", str(_th_p),
                        ],
                        check=True, timeout=30,
                    )
                    if _th_p.exists() and _th_p.stat().st_size > 8000:
                        _th_bytes = _th_p.read_bytes()
                        _th_sha = hashlib.sha256(_th_bytes).hexdigest()[:10]
                        _th_aid = uuid.uuid5(row.id, f"viral-thumb-{_th_sha}")
                        _th_lkey = f"workspaces/{row.workspace_id}/song-videos/{row.id}/viral-thumb-{_th_sha}.jpg"
                        if not db.get(Asset, _th_aid):
                            storage().put(_th_lkey, _th_bytes)
                            save_asset(db, job, _th_p, _th_lkey, _th_aid, "image/jpeg", "concert-viral-thumbnail")
                        row.checkpoint = {**(row.checkpoint or {}), "viral_thumbnail_asset_id": str(_th_aid)}
                        db.commit()
                except Exception:
                    pass
            if is_motion:
                _final_mb = round(output.stat().st_size / (1024 * 1024), 1) if output.exists() else 0.0
                _on_asm_step("save_master", "Finalize & Save 4K Master MP4", "completed", f"4K Master saved ({_final_mb:.1f} MB · {round(final_duration, 1)}s) · Ready to play & upload")
            row.video_asset_id = asset_id
            row.status = "ready"
            row.error = None
            cp_fin = dict(row.checkpoint or {})
            cp_fin["assemble_finished_at"] = datetime.now(timezone.utc).isoformat()
            if _is_vertical_short_run:
                # Native 9:16 Short production: register directly as youtube_short so YouTube publishes it as a Short!
                cp_fin["delivery_format"] = "short"
                cp_fin["youtube_short"] = {
                    "status": "ready",
                    "asset_id": str(asset_id),
                    "duration_seconds": int(round(final_duration)),
                    "is_native_short": True,
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                }
            row.checkpoint = cp_fin
            if is_motion:
                funds = budget(db, row.workspace_id)
                funds.reserved_microusd -= row.checkpoint.get("remaining", 0)
                row.checkpoint = {**row.checkpoint, "remaining": 0}
            if plan_sel.get("extended_broadcast_enabled"):
                ext_mins = max(5, min(180, int(plan_sel.get("extended_broadcast_minutes") or 15)))
                ext_job_id = uuid.uuid4()
                db.add(
                    Job(
                        id=ext_job_id,
                        workspace_id=row.workspace_id,
                        created_by_user_id=job.created_by_user_id,
                        idempotency_key=f"extended-broadcast-{ext_job_id.hex}",
                        kind="extended_broadcast",
                        queue="render",
                        status="queued",
                        payload={"song_video_id": str(row.id), "target_minutes": ext_mins},
                    )
                )
                row.checkpoint = {
                    **(row.checkpoint or {}),
                    "extended_broadcast": {
                        "status": "queued",
                        "job_id": str(ext_job_id),
                        "target_minutes": ext_mins,
                        "started_at": datetime.now(timezone.utc).isoformat(),
                    },
                }
            db.commit()
            return {
                "video_asset_id": str(asset_id),
                "image_count": count,
                "duration_seconds": round(final_duration, 2),
                "mantra_loop_factor": mantra_loop_factor,
            }
        except JobPending:
            raise
        except Exception as e:
            db.rollback()
            row = db.scalar(select(SongVideo).where(SongVideo.id == identifier).with_for_update())
            message = (
                str(e)
                if isinstance(e, TerminalJobError)
                else f"Song-video processing stopped ({type(e).__name__}: {e}); inspect saved artwork/provider billing before resuming"
            )
            stop(db, row, message)
            db.commit()
            raise TerminalJobError(message) from None
def extended_broadcast_job(job_id: uuid.UUID, attempt: int):
    with Session(engine()) as db:
        job = db.get(Job, job_id)
        if not job:
            return {"skipped": True}
        sv_id = uuid.UUID(str((job.payload or {}).get("song_video_id")))
        target_minutes = max(5, min(180, int((job.payload or {}).get("target_minutes") or 15)))
        row = db.get(SongVideo, sv_id)
        if not row or row.workspace_id != job.workspace_id or not row.video_asset_id:
            raise TerminalJobError("Finished 4K video is required before building an extended broadcast")
        cp = dict(row.checkpoint or {})
        ext = dict(cp.get("extended_broadcast") or {})
        ext.update(
            {
                "status": "rendering",
                "job_id": str(job.id),
                "target_minutes": target_minutes,
                "started_at": ext.get("started_at") or datetime.now(timezone.utc).isoformat(),
                "error": None,
            }
        )
        cp["extended_broadcast"] = ext
        row.checkpoint = cp
        db.commit()
        try:
            with tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                src = materialize(db, row.video_asset_id, row.workspace_id, root, "master-4k")
                out = root / f"extended-{target_minutes}m.mp4"
                res = (row.payload.get("options") or {}).get("resolution") or "4k"
                meta = render_extended_broadcast(src, out, target_minutes, res, root, fade_s=2.5)
                db.refresh(job)
                if job.status != "running" or job.attempts != attempt or not authorized_job(db, job):
                    raise TerminalJobError("Authorization changed before extended broadcast import")
                asset_id = uuid.uuid5(row.id, f"extended-broadcast-{target_minutes}m")
                logical = f"workspaces/{row.workspace_id}/song-videos/{row.id}/extended-{target_minutes}m.mp4"
                save_asset(db, job, out, logical, asset_id, "video/mp4", "extended-broadcast-render")
                cp_fin = dict(row.checkpoint or {})
                ext_fin = dict(cp_fin.get("extended_broadcast") or {})
                ext_fin.update(
                    {
                        "status": "ready",
                        "asset_id": str(asset_id),
                        "target_minutes": target_minutes,
                        "duration_seconds": meta["duration_seconds"],
                        "repeats": meta["repeats"],
                        "transition_seconds": meta["transition_seconds"],
                        "finished_at": datetime.now(timezone.utc).isoformat(),
                        "error": None,
                    }
                )
                cp_fin["extended_broadcast"] = ext_fin
                row.checkpoint = cp_fin
                db.commit()
                return {"asset_id": str(asset_id), **meta}
        except Exception as e:
            cp_err = dict(row.checkpoint or {})
            ext_err = dict(cp_err.get("extended_broadcast") or {})
            ext_err.update({"status": "failed", "error": str(e)[:500]})
            cp_err["extended_broadcast"] = ext_err
            row.checkpoint = cp_err
            db.commit()
            raise
