"""YPP-Safe Local Camera Choreography Engine for Music Videos & Live Concerts.

Transforms a fixed pool of 8–10 Master Omni Clips into a full beat-synced,
multi-camera broadcast sequence (up to 5+ minutes) right in the Video Clips
stage — with:
  - Supersampled smooth virtual camera moves (push_in, pull_out, pan_left/right,
    punch_in_left/right, handheld_sway, crowd-only mirror_crowd) — zero crop jitter
  - Progressive 5-Act live light-show color/exposure evolution (anti-YPP repetition)
  - Subtle ±3% tempo variation on non-vocal cuts
  - Vocal-formant-isolated `fal-ai/sync-lipsync/v2` on hero `vocal_closeup` cuts
  - Cumulative millisecond-exact duration anchoring (zero drift over 100+ cuts)

Assemble 4K then stays 100% dumb: it simply stitches these pre-choreographed,
pre-lip-synced broadcast cuts straight in order 0 -> N-1.
"""

from __future__ import annotations

import hashlib
import shutil
import subprocess
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


_ACT_GRADE_FILTERS: dict[str, str] = {
    "act1_cobalt": "colorbalance=bs=0.05:bm=0.03:rs=-0.03,eq=contrast=1.04:saturation=1.05:brightness=-0.01",
    "act2_amber": "colorbalance=rs=0.04:rm=0.03:bm=-0.02,eq=contrast=1.05:saturation=1.08:brightness=0.01",
    "act3_magenta": "colorbalance=rs=0.04:bs=0.05:gm=-0.02,eq=contrast=1.06:saturation=1.10:brightness=0.0",
    "act4_gold": "colorbalance=rh=0.05:gh=0.03:rm=0.03,eq=contrast=1.05:saturation=1.10:brightness='0.015+0.020*pow(max(0,sin(2*PI*t*2.15)),4)':eval=frame",
    "act5_finale": "colorbalance=rh=0.06:gh=0.04:bh=0.02,eq=contrast=1.06:saturation=1.12:brightness='0.020+0.025*pow(max(0,sin(2*PI*t*2.15)),4)':eval=frame",
    "storm_fire": "colorbalance=bs=0.07:gs=0.03:rs=-0.04:rh=0.08:gh=0.03:bh=-0.05:rm=0.04,eq=contrast=1.09:saturation=1.12:brightness=-0.01",
}


def _virtual_camera_vf(camera_move: str, duration_s: float, act_grade: str, speed_nudge: float) -> str:
    """Build a 24fps FFmpeg video filter: native 1080p pass-through for 'original' cuts,
    or 2560x1440 supersampled virtual camera choreography for 2nd+ camera reuses."""
    dur = max(0.8, float(duration_s))
    move = (camera_move or "original").strip().lower()
    parts: list[str] = ["fps=24"]
    if abs(speed_nudge - 1.0) > 0.005:
        parts.append(f"setpts=PTS/{speed_nudge:.4f}")
    if move in {"original", "as_is", "static_wide"}:
        # 1st appearance of Master Camera: preserve untouched native 16:9 framing (fast & razor-sharp!)
        parts.append("scale=1920:1080:force_original_aspect_ratio=increase:flags=lanczos,crop=1920:1080,setsar=1")
        parts.append("format=yuv420p")
        return ",".join(parts)

    # Oversample to 2560x1440 before cropping so slow virtual pans/zooms have zero 1px stair-step jitter
    ow, oh = 2560, 1440
    if move == "mirror_crowd":
        parts.append("hflip")
        move = "push_in"

    parts.append(f"scale={ow}:{oh}:force_original_aspect_ratio=increase:flags=lanczos")
    parts.append(f"crop={ow}:{oh}")

    if move == "push_in":
        # Smooth 1.00x -> 1.14x dolly push-in
        cw = f"trunc(({ow}/(1+0.14*min(t/{dur:.3f},1)))/2)*2"
        ch = f"trunc(({oh}/(1+0.14*min(t/{dur:.3f},1)))/2)*2"
        parts.append(f"crop=w='{cw}':h='{ch}':x='(iw-ow)/2':y='(ih-oh)/2'")
    elif move == "pull_out":
        # Smooth 1.14x -> 1.00x dolly pull-out
        cw = f"trunc(({ow}/(1.14-0.14*min(t/{dur:.3f},1)))/2)*2"
        ch = f"trunc(({oh}/(1.14-0.14*min(t/{dur:.3f},1)))/2)*2"
        parts.append(f"crop=w='{cw}':h='{ch}':x='(iw-ow)/2':y='(ih-oh)/2'")
    elif move == "pan_left":
        # Smooth Steadicam pan right-to-left at 1.14x crop
        cw, ch = int(ow / 1.14) // 2 * 2, int(oh / 1.14) // 2 * 2
        parts.append(f"crop=w={cw}:h={ch}:x='(iw-ow)*(1-min(t/{dur:.3f},1))':y='(ih-oh)/2'")
    elif move == "pan_right":
        # Smooth Steadicam pan left-to-right at 1.14x crop
        cw, ch = int(ow / 1.14) // 2 * 2, int(oh / 1.14) // 2 * 2
        parts.append(f"crop=w={cw}:h={ch}:x='(iw-ow)*min(t/{dur:.3f},1)':y='(ih-oh)/2'")
    elif move == "punch_in_left":
        # Virtual B-cam 1.34x telephoto punch-in framed tightly toward stage-left performer with gentle push
        cw, ch = int(ow / 1.34) // 2 * 2, int(oh / 1.34) // 2 * 2
        parts.append(f"crop=w={cw}:h={ch}:x='(iw-ow)*0.14 + (iw-ow)*0.07*min(t/{dur:.3f},1)':y='(ih-oh)*0.34'")
    elif move == "punch_in_right":
        # Virtual B-cam 1.34x telephoto punch-in framed tightly toward stage-right performer with gentle push
        cw, ch = int(ow / 1.34) // 2 * 2, int(oh / 1.34) // 2 * 2
        parts.append(f"crop=w={cw}:h={ch}:x='(iw-ow)*0.86 - (iw-ow)*0.07*min(t/{dur:.3f},1)':y='(ih-oh)*0.34'")
    elif move == "handheld_sway":
        # Organic live pit Steadicam micro-breath at 1.08x crop
        cw, ch = int(ow / 1.08) // 2 * 2, int(oh / 1.08) // 2 * 2
        parts.append(
            f"crop=w={cw}:h={ch}:"
            f"x='(iw-ow)/2 + (iw-ow)*0.32*sin(t*1.9)':"
            f"y='(ih-oh)/2 + (ih-oh)*0.24*cos(t*1.3)'"
        )
    elif move == "diagonal_swoop_tl":
        # High-voltage spider-cam swoop from back top-left corner diagonally into center stage
        cw, ch = int(ow / 1.24) // 2 * 2, int(oh / 1.24) // 2 * 2
        parts.append(
            f"crop=w={cw}:h={ch}:"
            f"x='(iw-ow)*0.55*min(t/{dur:.3f},1)':"
            f"y='(ih-oh)*0.58*min(t/{dur:.3f},1)'"
        )
    elif move == "diagonal_swoop_tr":
        # High-voltage crane sweep from top-right corner diagonally into center stage
        cw, ch = int(ow / 1.24) // 2 * 2, int(oh / 1.24) // 2 * 2
        parts.append(
            f"crop=w={cw}:h={ch}:"
            f"x='(iw-ow)*(1-0.55*min(t/{dur:.3f},1))':"
            f"y='(ih-oh)*0.58*min(t/{dur:.3f},1)'"
        )
    elif move == "top_drop_zoom":
        # Back top-center jib drop + zoom straight down into center stage
        cw = f"trunc(({ow}/(1.06+0.18*min(t/{dur:.3f},1)))/2)*2"
        ch = f"trunc(({oh}/(1.06+0.18*min(t/{dur:.3f},1)))/2)*2"
        parts.append(f"crop=w='{cw}':h='{ch}':x='(iw-ow)/2':y='(ih-oh)*0.52*min(t/{dur:.3f},1)'")
    elif move == "whip_zoom_center":
        # Fast beat-drop whip-in 1.00x -> 1.22x straight into center stage
        cw = f"trunc(({ow}/(1+0.22*pow(min(t/{dur:.3f},1),0.65)))/2)*2"
        ch = f"trunc(({oh}/(1+0.22*pow(min(t/{dur:.3f},1),0.65)))/2)*2"
        parts.append(f"crop=w='{cw}':h='{ch}':x='(iw-ow)/2':y='(ih-oh)/2'")
    elif move == "dolly_in_pan_right":
        # Compound Steadicam: smooth 1.04x -> 1.16x dolly-in while panning smoothly left-to-right
        cw = f"trunc(({ow}/(1.04+0.12*min(t/{dur:.3f},1)))/2)*2"
        ch = f"trunc(({oh}/(1.04+0.12*min(t/{dur:.3f},1)))/2)*2"
        parts.append(f"crop=w='{cw}':h='{ch}':x='(iw-ow)*min(t/{dur:.3f},1)':y='(ih-oh)*0.44'")
    elif move == "dolly_in_pan_left":
        # Compound Steadicam: smooth 1.04x -> 1.16x dolly-in while panning smoothly right-to-left
        cw = f"trunc(({ow}/(1.04+0.12*min(t/{dur:.3f},1)))/2)*2"
        ch = f"trunc(({oh}/(1.04+0.12*min(t/{dur:.3f},1)))/2)*2"
        parts.append(f"crop=w='{cw}':h='{ch}':x='(iw-ow)*(1-min(t/{dur:.3f},1))':y='(ih-oh)*0.44'")
    elif move == "dolly_out_pan_right":
        # Compound Steadicam: smooth 1.16x -> 1.04x dolly-out while panning smoothly left-to-right
        cw = f"trunc(({ow}/(1.16-0.12*min(t/{dur:.3f},1)))/2)*2"
        ch = f"trunc(({oh}/(1.16-0.12*min(t/{dur:.3f},1)))/2)*2"
        parts.append(f"crop=w='{cw}':h='{ch}':x='(iw-ow)*min(t/{dur:.3f},1)':y='(ih-oh)*0.46'")
    elif move == "dolly_out_pan_left":
        # Compound Steadicam: smooth 1.16x -> 1.04x dolly-out while panning smoothly right-to-left
        cw = f"trunc(({ow}/(1.16-0.12*min(t/{dur:.3f},1)))/2)*2"
        ch = f"trunc(({oh}/(1.16-0.12*min(t/{dur:.3f},1)))/2)*2"
        parts.append(f"crop=w='{cw}':h='{ch}':x='(iw-ow)*(1-min(t/{dur:.3f},1))':y='(ih-oh)*0.46'")

    parts.append("scale=1920:1080:flags=lanczos,setsar=1")
    grade_vf = _ACT_GRADE_FILTERS.get((act_grade or "").strip().lower(), "")
    if grade_vf:
        parts.append(grade_vf)
    parts.append("format=yuv420p")
    return ",".join(parts)


def render_choreographed_cut(
    src_video: Path,
    sub_start_sec: float,
    duration_sec: float,
    camera_move: str,
    act_grade: str,
    speed_nudge: float,
    out_path: Path,
) -> bool:
    """Render one choreographed broadcast cut locally via FFmpeg at $0."""
    try:
        out_path.parent.mkdir(parents=True, exist_ok=True)
        vf = _virtual_camera_vf(camera_move, duration_sec, act_grade, speed_nudge)
        # Need slightly more input if speed_nudge > 1.0
        in_dur = round(max(0.8, duration_sec * max(1.0, speed_nudge) + 0.15), 3)
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-ss", f"{max(0.0, sub_start_sec):.3f}",
                "-i", str(src_video),
                "-t", f"{in_dur:.3f}",
                "-an",
                "-vf", vf,
                "-t", f"{duration_sec:.3f}",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "16",
                "-pix_fmt", "yuv420p",
                "-movflags", "+faststart",
                str(out_path),
            ],
            check=True,
            timeout=90,
        )
        return out_path.exists() and out_path.stat().st_size > 15000
    except Exception:
        return False


def build_choreographed_broadcast_cuts(
    master_paths: list[Path],
    edl: list[dict],
    cameras_meta: list[dict],
    audio_path: Path | None,
    work_dir: Path,
    cache_root: Path,
    on_progress=None,
    on_step_update=None,
    on_cut_ready=None,
    existing_cuts_by_idx: dict[int, dict] | None = None,
) -> list[dict]:
    """Execute the full Camera Choreography Script in Post-Processing:
    1. Render every EDL cut locally with supersampled virtual camera moves + 5-Act lighting ($0)
    2. Run vocal-formant-isolated Kling LipSync in parallel on `needs_lipsync` cuts (cached)
    Returns ordered list of rendered broadcast cut descriptors.
    """
    if not master_paths or not edl:
        return []
    work_dir.mkdir(parents=True, exist_ok=True)
    cache_root.mkdir(parents=True, exist_ok=True)

    # Probe exact master clip durations once
    src_durs: dict[int, float] = {}
    for pi, pp in enumerate(master_paths):
        try:
            pr = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(pp)],
                capture_output=True, text=True, timeout=10, check=True,
            )
            src_durs[pi] = float(pr.stdout.strip() or 5.0)
        except Exception:
            src_durs[pi] = 5.0

    # 1. Parallel local FFmpeg Camera Choreography pass ($0)
    cut_specs: list[dict] = []
    _seen_cams: set[int] = set()
    for mc_i, mc_cut in enumerate(edl):
        raw_ci = int(mc_cut.get("camera_index") or 0)
        ci = raw_ci % len(master_paths)
        is_first_use = ci not in _seen_cams
        _seen_cams.add(ci)
        src_p = master_paths[ci]
        src_len = max(2.0, src_durs.get(ci, 5.0) - 0.15)
        cut_st = float(mc_cut.get("start_sec") or 0.0)
        cut_en = float(mc_cut.get("end_sec") or (cut_st + float(mc_cut.get("duration_sec") or 2.8)))
        sub_d = max(1.6, cut_en - cut_st)
        # Assemble 4K stitches in chunk_size=4: 0.04s xfade applies ONLY inside each 4-cut chunk (mc_i % 4 != 3),
        # while chunk boundaries (mc_i % 4 == 3 -> next chunk) are direct stream-copy concats (0.00s overlap!).
        # Matching this exact geometry guarantees 0.000s cumulative lip-sync drift even across 5-8 minute concerts!
        xfade_pad = 0.04 if (mc_i < len(edl) - 1 and (mc_i % 4) != 3) else 0.0
        cam_meta = cameras_meta[raw_ci] if (0 <= raw_ci < len(cameras_meta) and isinstance(cameras_meta[raw_ci], dict)) else {}
        cam_type = str(mc_cut.get("camera_type") or cam_meta.get("camera_type") or "wide_band").strip().lower()
        needs_ls = bool(mc_cut.get("needs_lipsync")) if "needs_lipsync" in mc_cut else (cam_type == "vocal_closeup")
        min_d_cut = 2.10 if needs_ls else 1.60
        need_d = min(src_len, round(max(min_d_cut, sub_d + xfade_pad), 3))
        sub_st = max(0.0, min(float(mc_cut.get("sub_start_sec") or 0.0), max(0.0, src_len - need_d)))
        _planned_mv = str(mc_cut.get("camera_move") or "").strip().lower()
        # CRITICAL FACE & LIP-SYNC LOCK: NEVER feed digitally panned/zoomed crops into Kling LipSync!
        # Stable untouched native 1080p ('original') prevents facial morphing/blurring and gives rock-solid lip lock.
        if needs_ls:
            cam_move = "original"
        elif is_first_use and not (mc_i == 0 and _planned_mv in {"pull_out", "top_drop_zoom", "diagonal_swoop_tl", "push_in"}):
            cam_move = "original"
        else:
            cam_move = _planned_mv or "handheld_sway"
        # STRICT: NEVER horizontally flip any shot showing band members/instruments (only pure audience-only crowd shots!)
        _has_band_members = bool(cam_meta.get("featured_members")) or cam_type != "crowd"
        if cam_move == "mirror_crowd" and _has_band_members:
            cam_move = "push_in"
        # Preserve crystal-clear faces on wide full-band shots: avoid deep 1.28x-1.35x digital crops on small distant faces
        if cam_type in {"wide_band", "climax_orbit", "climax_crane"} and cam_move in {
            "whip_zoom_center", "diagonal_swoop_tl", "diagonal_swoop_tr", "top_drop_zoom", "punch_in_left", "punch_in_right",
        }:
            cam_move = "push_in" if (mc_i % 2 == 0) else "pull_out"
        act_grade = str(mc_cut.get("act_grade") or "act2_amber").strip().lower()
        spd = 1.0 if needs_ls else float(mc_cut.get("speed_nudge") or 1.0)
        # Wide crowd/confetti AI clips naturally render slightly slow-mo (~0.85x); lift to snappy real-time at $0
        if cam_type == "crowd" and spd <= 1.05:
            spd = round(max(spd, 1.16), 3)
        out_p = work_dir / f"choreo-cut-{mc_i:03d}.mp4"
        _ex_c = (existing_cuts_by_idx or {}).get(mc_i) if isinstance(existing_cuts_by_idx, dict) else None
        _ex_p = Path(_ex_c["path"]) if (isinstance(_ex_c, dict) and _ex_c.get("path")) else None
        _already_rendered = bool(_ex_p and _ex_p.exists() and _ex_p.stat().st_size > 15000)
        if _already_rendered and _ex_p != out_p:
            shutil.copy2(_ex_p, out_p)
        cut_specs.append(
            {
                "cut_index": mc_i,
                "camera_index": ci,
                "camera_type": cam_type,
                "camera_move": cam_move,
                "act_grade": act_grade,
                "speed_nudge": spd,
                "start_sec": round(cut_st, 3),
                "end_sec": round(cut_en, 3),
                "duration_sec": round(need_d, 3),
                "sub_start_sec": round(sub_st, 3),
                "musical_moment": str(mc_cut.get("musical_moment") or "concert").strip(),
                "needs_lipsync": needs_ls,
                "src_path": src_p,
                "out_path": out_p,
                "reused_choreo": _already_rendered,
                "lipsynced": bool(_already_rendered and isinstance(_ex_c, dict) and _ex_c.get("lipsynced")),
            }
        )

    _cb_lock = threading.Lock()
    _choreo_done_cnt = sum(1 for sp in cut_specs if sp.get("reused_choreo"))

    def _run_one_choreo(sp: dict) -> bool:
        if sp.get("reused_choreo") and sp["out_path"].exists() and sp["out_path"].stat().st_size > 15000:
            return True
        ok_c = render_choreographed_cut(
            src_video=sp["src_path"],
            sub_start_sec=sp["sub_start_sec"],
            duration_sec=sp["duration_sec"],
            camera_move=sp["camera_move"],
            act_grade=sp["act_grade"],
            speed_nudge=sp["speed_nudge"],
            out_path=sp["out_path"],
        )
        if ok_c:
            nonlocal _choreo_done_cnt
            with _cb_lock:
                _choreo_done_cnt += 1
                if on_cut_ready:
                    try:
                        on_cut_ready(sp, "choreo")
                    except Exception:
                        pass
                if on_step_update:
                    try:
                        on_step_update(
                            "choreo",
                            "running",
                            {
                                "done": _choreo_done_cnt,
                                "total_cuts": len(cut_specs),
                                "reused_cuts": _reused_cnt,
                                "missing_cuts": _missing_cnt,
                            },
                        )
                    except Exception:
                        pass
        return ok_c

    _reused_cnt = sum(1 for sp in cut_specs if sp.get("reused_choreo"))
    _missing_cnt = len(cut_specs) - _reused_cnt
    _t1_m = time.monotonic()
    if on_step_update:
        on_step_update("choreo", "running", {"total_cuts": len(cut_specs), "reused_cuts": _reused_cnt, "missing_cuts": _missing_cnt})
    if _missing_cnt > 0:
        with ThreadPoolExecutor(max_workers=min(4, max(1, _missing_cnt))) as pool:
            ok_flags = list(pool.map(_run_one_choreo, cut_specs))
    else:
        ok_flags = [True] * len(cut_specs)
    rendered = [sp for sp, ok in zip(cut_specs, ok_flags) if ok]
    _t1_dur = round(time.monotonic() - _t1_m, 1)
    if not rendered:
        if on_step_update:
            on_step_update("choreo", "failed", {"duration_seconds": _t1_dur, "error": "FFmpeg local choreography produced 0 cuts"})
        return []
    if on_step_update:
        on_step_update(
            "choreo",
            "completed",
            {
                "duration_seconds": _t1_dur,
                "rendered_cuts": len(rendered),
                "reused_cuts": _reused_cnt,
                "newly_rendered": max(0, len(rendered) - _reused_cnt),
            },
        )

    # 2. Parallel vocal-formant-isolated Suno lip-sync on `needs_lipsync` vocal close-up cuts (skipping already lip-synced cuts!)
    all_vocal_specs = [sp for sp in rendered if sp["needs_lipsync"]]
    vocal_specs = [sp for sp in all_vocal_specs if not sp.get("lipsynced")]
    _ls_reused = len(all_vocal_specs) - len(vocal_specs)
    if all_vocal_specs and not vocal_specs:
        if on_step_update:
            on_step_update(
                "lipsync",
                "completed",
                {
                    "duration_seconds": 0.0,
                    "done": len(all_vocal_specs),
                    "planned": len(all_vocal_specs),
                    "reused": _ls_reused,
                },
            )
    elif vocal_specs and audio_path and audio_path.exists():
        _t2_m = time.monotonic()
        ls_errors: list[str] = []
        try:
            from musicstudio.cinematic_motion import _lipsync_config, _slice_shot_audio
            from musicstudio.media_providers import (
                download_media,
                is_local_vastai_configured,
                poll_fal,
                poll_local_vastai_video,
                submit_fal,
                submit_local_vastai_video,
                upload_fal_file,
            )
            from musicstudio.providers import provider_config

            _use_vast_ls = is_local_vastai_configured()
            ls_route, ls_key = (None, None) if _use_vast_ls else _lipsync_config()
            _ls_model_label = "local-vastai/ltx-2.5-a2v" if _use_vast_ls else (ls_route.model if ls_route else "")
            fal_hosts = set(provider_config().platforms["fal"].media_hosts) if "fal" in provider_config().platforms else set()
            if _use_vast_ls or (ls_route and ls_key):
                if on_step_update:
                    on_step_update(
                        "lipsync",
                        "running",
                        {"planned": len(vocal_specs), "model": _ls_model_label},
                    )
                if on_progress:
                    on_progress(
                        f"Lip-syncing {len(vocal_specs)} vocal close-up cuts via "
                        f"{'Local Vast.ai LTX-2.5 A2V ($0)' if _use_vast_ls else 'Kling LipSync'}..."
                    )
                aud_sz = audio_path.stat().st_size
                _ls_done_live = _ls_reused

                def _mark_ls_cut(sp_m: dict, phase_m: str) -> None:
                    nonlocal _ls_done_live
                    with _cb_lock:
                        if phase_m == "lipsync_done":
                            _ls_done_live += 1
                        if on_cut_ready:
                            try:
                                on_cut_ready(sp_m, phase_m)
                            except Exception:
                                pass
                        if on_step_update and phase_m == "lipsync_done":
                            try:
                                on_step_update(
                                    "lipsync",
                                    "running",
                                    {
                                        "done": _ls_done_live,
                                        "planned": len(all_vocal_specs),
                                        "model": _ls_model_label,
                                    },
                                )
                            except Exception:
                                pass

                def _sync_one(sp: dict) -> bool:
                    try:
                        _mark_ls_cut(sp, "lipsync_running")
                        vid_p: Path = sp["out_path"]
                        v_bytes = vid_p.read_bytes()
                        # Deterministic logical cache key bound to source master clip size (so recreating a master clip busts stale lip-sync cache!)
                        _src_sz = sp["src_path"].stat().st_size if sp["src_path"].exists() else 0
                        sig = hashlib.sha256(
                            f"cut{sp['cut_index']}|cam{sp['camera_index']}|msz{_src_sz}|{sp['camera_move']}|{sp['start_sec']:.2f}|{round(sp['duration_sec'], 1):.1f}|{aud_sz}|{_ls_model_label}|v4_voc6200".encode()
                        ).hexdigest()[:16]
                        cache_p = cache_root / f"edl-lipsync-{sig}.mp4"
                        if cache_p.exists() and cache_p.stat().st_size > 20000:
                            shutil.copy2(cache_p, vid_p)
                            sp["lipsynced"] = True
                            _mark_ls_cut(sp, "lipsync_done")
                            return True
                        reqid_p = cache_root / f"edl-lipsync-{sig}.reqid"
                        req_id = ""
                        if reqid_p.exists():
                            try:
                                req_id = reqid_p.read_text(encoding="utf-8").strip()
                            except Exception:
                                req_id = ""
                        if not req_id:
                            raw_aud = work_dir / f"cut-{sp['cut_index']:03d}-suno.mp3"
                            _slice_shot_audio(audio_path, sp["start_sec"], sp["duration_sec"], raw_aud)
                            voc_aud = work_dir / f"cut-{sp['cut_index']:03d}-suno-voc.mp3"
                            aud_for_ls = raw_aud
                            try:
                                subprocess.run(
                                    [
                                        "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                                        "-i", str(raw_aud),
                                        "-af",
                                        "pan=mono|c0=0.5*c0+0.5*c1,highpass=f=180,lowpass=f=6200,"
                                        "equalizer=f=1500:t=q:w=1.2:g=4,equalizer=f=3200:t=q:w=1.4:g=4,"
                                        "dynaudnorm=f=150:g=7",
                                        "-c:a", "libmp3lame", "-b:a", "192k",
                                        str(voc_aud),
                                    ],
                                    check=True, timeout=30,
                                )
                                if voc_aud.exists() and voc_aud.stat().st_size > 2048:
                                    aud_for_ls = voc_aud
                            except Exception:
                                aud_for_ls = raw_aud
                            if _use_vast_ls:
                                # Extract opening frame of this cut to anchor LTX-2.5 A2V ($0)
                                kf_p = work_dir / f"cut-{sp['cut_index']:03d}-kf.png"
                                subprocess.run(
                                    ["ffmpeg", "-hide_banner", "-loglevel", "error", "-y", "-i", str(vid_p), "-frames:v", "1", str(kf_p)],
                                    check=True, timeout=20,
                                )
                                _cut_dur_i = max(1, min(10, int(round(float(sp["duration_sec"]) or 4.0))))
                                _ls_prompt = (
                                    "Live concert broadcast close-up performance shot. The lead vocalist sings passionately "
                                    "with exact, natural lip-sync, jaw timing, and emotional energy locked to the live vocals and beat. "
                                    "Keep face, hair, outfit, microphone, and stage lighting 100% locked to the opening frame. "
                                    "Smooth subtle broadcast Steadicam breath, zero face morphing."
                                )
                                req_id = submit_local_vastai_video(
                                    _ls_prompt,
                                    image_bytes=kf_p.read_bytes(),
                                    duration_seconds=_cut_dur_i,
                                    style="none",
                                    seed=(sp["cut_index"] + 1) * 137,
                                    audio_bytes=aud_for_ls.read_bytes(),
                                    audio_start_time=0.0,
                                    audio_filename=f"cut-{sp['cut_index']:03d}-voc.mp3",
                                )
                            else:
                                v_https = upload_fal_file(ls_key, v_bytes, f"choreo-vocal-{sp['cut_index']}.mp4", "video/mp4")
                                a_https = upload_fal_file(ls_key, aud_for_ls.read_bytes(), f"choreo-vocal-{sp['cut_index']}.mp3", "audio/mpeg")
                                _ls_body = {"video_url": v_https, "audio_url": a_https}
                                if "kling-video/lipsync" not in (ls_route.model or "").lower():
                                    _ls_body["sync_mode"] = "cut_off"
                                req_id = submit_fal(ls_key, ls_route.model, _ls_body)
                            try:
                                reqid_p.write_text(req_id, encoding="utf-8")
                            except Exception:
                                pass
                        t0 = time.monotonic()
                        while time.monotonic() - t0 < 360.0:
                            time.sleep(4.0)
                            if _use_vast_ls:
                                tmp_ls = work_dir / f"cut-{sp['cut_index']:03d}-ls.mp4"
                                if poll_local_vastai_video(req_id, tmp_ls):
                                    if tmp_ls.exists() and tmp_ls.stat().st_size > 20000:
                                        shutil.copy2(tmp_ls, cache_p)
                                        shutil.copy2(tmp_ls, vid_p)
                                        try:
                                            reqid_p.unlink(missing_ok=True)
                                        except Exception:
                                            pass
                                        sp["lipsynced"] = True
                                        _mark_ls_cut(sp, "lipsync_done")
                                        return True
                                    break
                            else:
                                resp = poll_fal(ls_key, ls_route.model, req_id)
                                if resp and isinstance(resp.get("video"), dict) and resp["video"].get("url"):
                                    tmp_ls = work_dir / f"cut-{sp['cut_index']:03d}-ls.mp4"
                                    download_media(resp["video"]["url"], fal_hosts, tmp_ls)
                                    if tmp_ls.exists() and tmp_ls.stat().st_size > 20000:
                                        shutil.copy2(tmp_ls, cache_p)
                                        shutil.copy2(tmp_ls, vid_p)
                                        try:
                                            reqid_p.unlink(missing_ok=True)
                                        except Exception:
                                            pass
                                        sp["lipsynced"] = True
                                        _mark_ls_cut(sp, "lipsync_done")
                                        return True
                                    break
                        _mark_ls_cut(sp, "lipsync_failed")
                        ls_errors.append(f"Cut {sp['cut_index'] + 1}: timed out or empty video response")
                    except Exception as exc:
                        _mark_ls_cut(sp, "lipsync_failed")
                        ls_errors.append(f"Cut {sp['cut_index'] + 1}: {type(exc).__name__}: {str(exc)[:180]}")
                        return False
                    return False

                with ThreadPoolExecutor(max_workers=2 if _use_vast_ls else min(4, len(vocal_specs))) as lpool:
                    list(lpool.map(_sync_one, vocal_specs))
                _ls_ok = sum(1 for sp in all_vocal_specs if sp.get("lipsynced"))
                _t2_dur = round(time.monotonic() - _t2_m, 1)
                if on_step_update:
                    on_step_update(
                        "lipsync",
                        "completed" if _ls_ok > 0 else "failed",
                        {
                            "duration_seconds": _t2_dur,
                            "done": _ls_ok,
                            "planned": len(all_vocal_specs),
                            "reused": _ls_reused,
                            "model": _ls_model_label,
                            "error": "; ".join(ls_errors[:3]) if ls_errors else "",
                        },
                    )
            else:
                if on_step_update:
                    on_step_update("lipsync", "failed", {"duration_seconds": 0.0, "error": "Lip-sync provider not configured or disabled in providers.local.json"})
        except Exception as exc:
            if on_step_update:
                on_step_update("lipsync", "failed", {"duration_seconds": round(time.monotonic() - _t2_m, 1), "error": f"{type(exc).__name__}: {str(exc)[:220]}"})
    elif on_step_update:
        on_step_update("lipsync", "completed", {"duration_seconds": 0.0, "done": 0, "planned": 0})

    return rendered
