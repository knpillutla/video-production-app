"""Separate motion quotes/approval after storyboard review; checkpointed fal clips."""

import json
import math
import subprocess
import uuid
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import Field
from sqlalchemy import select

from musicstudio.media_jobs import materialize, save_asset
from musicstudio.media_providers import MODELS, data_uri, download_media, poll_fal, submit_fal, upload_fal_file
from musicstudio.models import Job, SongVersion, SongVideo, SongVideoClip, SongVideoImage
from musicstudio.music import Input, budget
from musicstudio.music_generation_jobs import JobPending
from musicstudio.music_jobs import TerminalJobError
from musicstudio.production import audit, scoped
from musicstudio.providers import media_configuration, provider_config
from musicstudio.scene_options import cast_snapshot
from musicstudio.security import ADMIN_ROLES, DB, Tenant, authorized_job
from musicstudio.storage import get_file, storage

router = APIRouter(prefix="/api/v1")


class ReplacementTake(Input):
    position: int = Field(ge=0, le=179)
    prompt: str = Field(min_length=5, max_length=2200)
    reason: str = Field(min_length=5, max_length=1000)


@router.post("/song-videos/{identifier}/retake", status_code=201)
def prepare_replacement(identifier: uuid.UUID, data: ReplacementTake, db: DB, access: Tenant):
    from musicstudio.media import new_job
    from musicstudio.song_videos import details

    access.require(ADMIN_ROLES)
    source = scoped(db, SongVideo, identifier, access, True)
    images = list(db.scalars(select(SongVideoImage).where(SongVideoImage.song_video_id == source.id)))
    clips = list(db.scalars(select(SongVideoClip).where(SongVideoClip.song_video_id == source.id)))
    if (
        source.status not in {"ready", "failed", "reconciled"}
        or not source.motion.get("approved")
        or len(images) != source.payload["options"]["image_count"]
        or data.position >= len(images)
    ):
        raise HTTPException(409, "Select a completed motion shot to prepare a replacement take")
    prompts = list(source.motion["prompts"])
    prompts[data.position] = data.prompt
    row = SongVideo(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        song_id=source.song_id,
        song_version_id=source.song_version_id,
        title=source.title,
        male_identity_id=source.male_identity_id,
        female_identity_id=source.female_identity_id,
        status="storyboard_review",
        idempotency_key=uuid.uuid4().hex,
        provider=source.provider,
        fingerprint=source.fingerprint,
        estimate_microusd=0,
        payload={
            **source.payload,
            "unit_estimate_microusd": 0,
            "source_video_id": str(source.id),
            "replacement_position": data.position,
            "replacement_reason": data.reason,
            "cost_note": "Replacement rendition reuses all saved storyboard images and other motion clips. Quote and approve only the missing replacement clip.",
        },
        motion={"approved": False, "prompts": prompts},
        checkpoint={},
    )
    db.add(row)
    db.flush()
    for image in images:
        db.add(
            SongVideoImage(
                workspace_id=access.workspace_id,
                song_video_id=row.id,
                asset_id=image.asset_id,
                position=image.position,
            )
        )
    for clip in clips:
        if clip.position != data.position:
            db.add(
                SongVideoClip(
                    workspace_id=access.workspace_id,
                    song_video_id=row.id,
                    asset_id=clip.asset_id,
                    position=clip.position,
                )
            )
    job = new_job(db, access, "song_video", {"song_video_id": str(row.id)}, row.id)
    job.status = "succeeded"
    job.result = {"storyboard_ready": True}
    audit(db, access, "song_video.replacement_prepared", row.id)
    db.commit()
    return details(db, row)


class MotionPlanInput(Input):
    prompts: list[str] | None = Field(default=None, min_length=1, max_length=180)
    replacement_allowance_percent: int = Field(default=20, ge=0, le=50)


class MotionApproval(Input):
    acknowledge_paid_operation: Literal[True]
    acknowledge_external_transfer: Literal[True]
    storyboard_and_cast_reviewed: Literal[True]
    rights_reviewed: Literal[True]


def _is_free_reverse_shot(shot: dict) -> bool:
    rfs = shot.get("reverse_from_shot")
    return str(shot.get("playback_mode") or "").strip().lower() == "reverse" and isinstance(rfs, int) and rfs >= 1


def quote_motion(timeline, provider, allowance, force_fal: bool = False):
    base = sum(
        int(
            (
                (
                    Decimal(provider["usd_per_generation"])
                    + Decimal(provider["usd_per_second"]) * s["generation_seconds"]
                )
                * 1000000
            ).to_integral_value(rounding=ROUND_CEILING)
        )
        for s in timeline
        if not _is_free_reverse_shot(s) and (force_fal or s.get("fal_model") != "local-perspective-drone")
    )
    reserve = math.ceil(base * (100 + allowance) / 100)
    return base, reserve


@router.post("/song-videos/{identifier}/motion-plan")
def plan(identifier: uuid.UUID, data: MotionPlanInput, db: DB, access: Tenant):
    from musicstudio.song_videos import SongVideoInput, details

    access.require(ADMIN_ROLES)
    row = scoped(db, SongVideo, identifier, access, True)
    if row.status != "storyboard_review" or row.motion.get("approved"):
        raise HTTPException(409, "Review a completed storyboard before planning motion")
    options = SongVideoInput.model_validate(row.payload["options"])
    cast_snapshot(db, options, access)
    try:
        route, _, provider, fingerprint = media_configuration("cinematic_video")
    except (ValueError, RuntimeError) as e:
        raise HTTPException(503, str(e)) from None
    if route.platform != "fal" or route.model not in {
        "fal-ai/kling-video/o3/standard/reference-to-video",
        "fal-ai/kling-video/v2.5-turbo/pro/image-to-video",
        "fal-ai/kling-video/v2.1/standard/image-to-video",
        "fal-ai/veo3.1/fast/image-to-video",
        "fal-ai/veo3.1/fast/first-last-frame-to-video",
    }:
        raise HTTPException(422, "Choose a supported fal cinematic image/reference-to-video model")
    timeline = row.payload["timeline"]
    prompts = data.prompts or row.motion.get("prompts") or [s["motion_prompt"] for s in timeline]
    if len(prompts) != len(timeline) or any(not 5 <= len(p.strip()) <= 2200 for p in prompts):
        raise HTTPException(422, "Provide one motion prompt per shot, each 5–2200 characters")
    saved_positions = set(
        db.scalars(select(SongVideoClip.position).where(SongVideoClip.song_video_id == row.id))
    )
    positions = [i for i in range(len(timeline)) if i not in saved_positions]
    if not positions:
        raise HTTPException(
            409, "All clips are already saved; use local rendering or request a replacement take"
        )
    _plan_opts = row.payload.get("options") or {}
    _plan_local_vfx = (_plan_opts.get("spiritual_visual_mode") or "") == "single_image_local_vfx"
    _plan_spiritual = (
        not _plan_local_vfx
        and (
            _plan_opts.get("theme") in {"spiritual_devotional", "spiritual_mantra"}
            or _plan_opts.get("mood") == "devotional"
            or bool((_plan_opts.get("deity_name") or "").strip())
        )
    )
    base, reserve = quote_motion(
        [timeline[i] for i in positions],
        provider,
        data.replacement_allowance_percent,
        force_fal=False,
    )
    row.motion = {
        "provider": provider,
        "fingerprint": fingerprint,
        "prompts": prompts,
        "base_microusd": base,
        "reserve_microusd": reserve,
        "replacement_allowance_percent": data.replacement_allowance_percent,
        "generated_seconds": sum(timeline[i]["generation_seconds"] for i in positions),
        "shot_positions": positions,
        "approved": False,
        "note": "Unique clips cover the song in Cinematic mode. Visualizer mode repeats its chosen clips. Last clips are trimmed to the master. The allowance is reserved, not automatically spent on replacement takes; unused funds are released. Provider billing is reconciled separately.",
    }
    db.commit()
    return details(db, row)


@router.post("/song-videos/{identifier}/motion-approve")
def approve_motion(identifier: uuid.UUID, data: MotionApproval, db: DB, access: Tenant):
    from musicstudio.song_videos import SongVideoInput, details

    access.require(ADMIN_ROLES)
    row = scoped(db, SongVideo, identifier, access, True)
    if row.motion.get("approved"):
        return details(db, row)
    if row.status != "storyboard_review" or not row.motion.get("provider"):
        raise HTTPException(409, "Quote and review the storyboard motion plan first")
    version = scoped(db, SongVersion, row.song_version_id, access)
    if version.status != "approved":
        raise HTTPException(409, "The audio master must remain approved")
    cast_snapshot(db, SongVideoInput.model_validate(row.payload["options"]), access)
    try:
        _, _, _, fingerprint = media_configuration("cinematic_video")
    except (ValueError, RuntimeError) as e:
        raise HTTPException(503, str(e)) from None
    if fingerprint != row.motion["fingerprint"]:
        raise HTTPException(409, "Motion provider changed; prepare a fresh quote")
    count = db.scalars(select(SongVideoImage).where(SongVideoImage.song_video_id == row.id)).all()
    if len(count) < len(row.payload["timeline"]):
        raise HTTPException(409, "Every shot needs a saved approved storyboard image")
    funds = budget(db, access.workspace_id)
    reserve = row.motion["reserve_microusd"]
    if funds.spent_microusd + funds.reserved_microusd + reserve > funds.limit_microusd:
        raise HTTPException(409, "Insufficient workspace budget for motion")
    funds.reserved_microusd += reserve
    row.motion = {
        **row.motion,
        "approved": True,
        "approval": data.model_dump(),
        "approved_by": str(access.user_id),
        "approved_at": datetime.now(timezone.utc).isoformat(),
    }
    row.checkpoint = {**(row.checkpoint or {}), "remaining": reserve, "stage": "motion", "motion_spent": 0}
    row.status = "approved"
    job = scoped(db, Job, row.id, access, True)
    job.status = "queued"
    job.queue = "render"
    job.created_by_user_id = access.user_id
    job.attempts = 0
    job.result = {}
    job.error = None
    job.lease_until = None
    audit(db, access, "song_video.motion_approved", row.id)
    db.commit()
    return details(db, row)


def _shot_music_intensity(analysis_report: dict, shot_meta: dict, shot_index: int, total_shots: int) -> tuple[str, float]:
    """Compute per-shot musical intensity ('calm' | 'medium' | 'high') and normalized score [0..1] from AudioAnalysis waveform."""
    waveform = analysis_report.get("waveform") or []
    total_dur = float(analysis_report.get("duration_seconds") or 0.0)
    if not waveform or total_dur <= 0:
        # Graceful fallback arc across the song when waveform is absent
        frac = shot_index / max(1, total_shots - 1)
        if frac < 0.2 or frac > 0.88:
            return "calm", 0.28
        if 0.45 <= frac <= 0.78:
            return "high", 0.78
        return "medium", 0.52

    start_s = float(shot_meta.get("start_seconds") or shot_meta.get("start") or (shot_index * (total_dur / max(1, total_shots))))
    dur_s = float(shot_meta.get("duration_seconds") or (total_dur / max(1, total_shots)))
    end_s = min(total_dur, start_s + max(0.5, dur_s))
    n = len(waveform)
    i0 = max(0, min(n - 1, int((start_s / total_dur) * n)))
    i1 = max(i0 + 1, min(n, int((end_s / total_dur) * n)))
    seg = [float(v) for v in waveform[i0:i1]]
    vals = [float(v) for v in waveform if float(v) > 0.001]
    if not seg or not vals:
        return "medium", 0.50

    seg_mean = sum(seg) / len(seg)
    seg_peak = max(seg)
    seg_score = 0.7 * seg_mean + 0.3 * seg_peak
    vals_sorted = sorted(vals)
    lo = vals_sorted[int(0.15 * (len(vals_sorted) - 1))]
    hi = vals_sorted[int(0.90 * (len(vals_sorted) - 1))]
    span = max(0.02, hi - lo)
    rel = max(0.0, min(1.0, (seg_score - lo) / span))
    if rel < 0.35:
        return "calm", round(rel, 3)
    if rel >= 0.70:
        return "high", round(rel, 3)
    return "medium", round(rel, 3)


def _drone_plan_for_intensity(
    planned_moves: list[str],
    shot_dur: float,
    intensity: str,
    shot_index: int,
    is_spiritual: bool,
    prompt_text: str = "",
) -> dict:
    """Choose camera angle, choreography, easing curve, speed, and living atmosphere based on music intensity."""
    text_l = (prompt_text or "").lower()
    has_water = any(k in text_l for k in ("water", "river", "lotus", "pond", "stream", "waterfall", "ghat", "ocean"))
    has_sky = any(k in text_l for k in ("sky", "cloud", "aurora", "mountain", "sunrise", "sunset", "sun ray", "cosmic", "star"))

    if is_spiritual:
        if intensity == "calm":
            pool = ["slow-drone-forward", "steady-eye-level", "pan-right", "pan-left"]
            curve = "cosine"
            speed = 0.65
            start_tilt = "center"
        elif intensity == "high":
            pool = ["crane-up-reveal", "dollyin", "orbit-right", "crane-ascend", "orbit-left"]
            curve = "ramp-up"
            speed = 1.12
            start_tilt = "down" if shot_index % 2 == 0 else "center"
        else:
            pool = ["slow-drone-forward", "crane-ascend", "drift-up-right", "pan-right", "drift-up-left"]
            curve = "cubic"
            speed = 0.88
            start_tilt = "center"

        # Respect planned moves if provided, else use intensity-driven non-repeating pool
        if planned_moves:
            moves = planned_moves[:2]
        else:
            moves = [pool[shot_index % len(pool)]]
        per = round(shot_dur / len(moves), 3)
        choreo_arg = [(m, per) for m in moves]
        return {
            "choreography": choreo_arg,
            "curve": curve,
            "speed_factor": speed,
            "start_tilt": start_tilt,
            "smoke": True,
            "water": has_water,
            "clouds": has_sky,
        }

    # Non-spiritual (cinematic / pop / dance / rock)
    if intensity == "calm":
        pool = ["slow-drone-forward", "steady-eye-level", "pan-left", "pan-right"]
        curve = "cosine"
        speed = 0.75
        start_tilt = "center"
    elif intensity == "high":
        pool = ["dollyin", "orbit-right", "drone-sweep-left", "crane-up-reveal", "drone-sweep-right"]
        curve = "whip" if shot_index % 2 == 0 else "ramp-up"
        speed = 1.32
        start_tilt = "down" if shot_index % 2 == 0 else "center"
    else:
        pool = ["pan-right", "crane-ascend", "orbit-left", "slow-drone-forward", "drift-up-right"]
        curve = "cubic"
        speed = 1.0
        start_tilt = "center"

    moves = planned_moves if planned_moves else [pool[shot_index % len(pool)]]
    per = round(shot_dur / len(moves), 3)
    return {
        "choreography": [(m, per) for m in moves],
        "curve": curve,
        "speed_factor": speed,
        "start_tilt": start_tilt,
        "smoke": False,
        "water": has_water,
        "clouds": has_sky,
    }


HERO_3D_ORBIT_SWEEPS = [
    (
        "Preserve 100% of the exact subject, face, serene open eyes, attire, and locked environment from the hero image. "
        "Ultra-slow serene living stillness with gentle warm oil-lamp glow and drifting golden light rays; "
        "camera holds nearly steady with an imperceptible slow forward drift. Zero background changes, zero new objects."
    ),
    (
        "Preserve 100% of the exact subject, face, serene open eyes, attire, and locked environment from the hero image. "
        "The subject remains completely still and rigid while ONLY the camera glides smoothly along a continuous, eased 45-degree 3D orbit arc to the left, "
        "revealing authentic 3D spatial parallax depth across the exact same locked environment. Zero new props, zero water, zero scene changes."
    ),
    (
        "Preserve 100% of the exact subject, face, serene open eyes, attire, and locked environment from the hero image. "
        "The subject remains completely still and rigid while ONLY the camera glides smoothly along a continuous, eased 45-degree 3D orbit arc to the right, "
        "revealing balanced 3D spatial parallax depth across the exact same locked environment. Zero new props, zero water, zero scene changes."
    ),
    (
        "Preserve 100% of the exact subject, face, serene open eyes, attire, and locked environment from the hero image. "
        "The subject remains completely still and serene while ONLY the camera performs an ultra-slow, silky-smooth 3D dolly push-in "
        "toward the deity's compassionate open eyes and blessing hand, preserving identical warm lighting and background."
    ),
    (
        "Preserve 100% of the exact subject, face, serene open eyes, attire, and locked environment from the hero image. "
        "The subject remains completely still and serene while ONLY the camera rises smoothly along a gentle low-to-high 3D crane arc, "
        "showcasing majestic vertical depth and luminous divine aura across the exact same locked environment."
    ),
    (
        "Preserve 100% of the exact subject, face, serene open eyes, attire, and locked environment from the hero image. "
        "The subject remains completely still and serene while ONLY the camera floats along a graceful, slow elevated front-hemisphere 3D arc "
        "from slight left to slight right, maintaining true 3D parallax and 100% identical environment."
    ),
]


def motion_request(
    model,
    prompt,
    image,
    cast,
    refs,
    duration,
    is_spiritual: bool = False,
    intensity: str = "medium",
    is_bhajan: bool = False,
    is_storyboard: bool = False,
    is_realistic_grandeur: bool = False,
    is_3d_orbit: bool = False,
    is_narrative_cinema: bool = False,
    tail_image: bytes | None = None,
):
    # ZERO HARDCODING: The LLM Director already authored the exact scene-specific motion, pace,
    # atmosphere, and camera direction in `prompt`. Never inject hardcoded diyas, garlands, devotees,
    # incense, clapping, or slow-motion overrides in code!
    if is_3d_orbit:
        motion_lock = (
            " 3D CINEMATIC CAMERA ORBIT LOCK: Execute ONLY the single smooth 3D camera trajectory described above "
            "while keeping the subject and surrounding environment 100% locked identically to Frame 1 "
            "(strictly NO new objects, water, fire, people, or background changes)."
        )
    else:
        motion_lock = (
            " FAITHFUL DIRECTOR MOTION & ZERO-HALLUCINATION LOCK: Execute ONLY the exact physical action, "
            "natural pace, expressions, and camera movement described in the shot prompt above. "
            "Keep ONLY the exact subjects, creatures, vehicles, props, and environment already visible in Frame 1 — "
            "strictly NO new people, crowds, spectators, devotees, hanging garlands, or unprompted objects entering "
            "from off-screen or appearing as the camera moves. Keep camera motion smooth and grounded inside the "
            "established frame without wild pullbacks that invent new foreground people or props."
        )

    anatomy_lock = (
        " SINGLE CONTINUOUS UNBROKEN SHOT FROM FRAME 1 TO THE FINAL FRAME: Strictly preserve the EXACT "
        "original starting image composition, subject identity, facial features, clothing, background architecture, "
        "and lighting throughout the entire clip — NEVER change the original image, NEVER cut or transition to "
        "a different scene, and NEVER morph or hallucinate a different background, face, or object at the end of the clip. "
        "Strictly preserve exact clothing and anatomy from the starting frame: "
        "no extra limbs, no extra hands, fingers, legs, wings, or heads, no hallucinated clothing/fabric, no wardrobe morphing."
    )
    motion_suffix = motion_lock + anatomy_lock

    if "/o3/" in model:
        body = {
            "prompt": prompt,
            "start_image_url": data_uri(image, "image/png"),
            "duration": str(duration),
            "generate_audio": False,
            "aspect_ratio": "16:9",
            "enable_safety_checker": True,
        }
        if cast:
            if all(len(c["reference_asset_ids"]) > 1 for c in cast):
                body["elements"] = [
                    {
                        "frontal_image_url": data_uri(refs[c["reference_asset_ids"][0]], "image/png"),
                        "reference_image_urls": [
                            data_uri(refs[a], "image/png") for a in c["reference_asset_ids"][1:]
                        ],
                    }
                    for c in cast
                ]
                body["prompt"] = (
                    " ".join(
                        f"@Element{i + 1} is the {c['role'].replace('_', ' ')}; preserve their identity and wardrobe."
                        for i, c in enumerate(cast)
                    )
                    + " "
                    + prompt
                )
            else:
                body["image_urls"] = [data_uri(refs[c["reference_asset_ids"][0]], "image/png") for c in cast]
                body["prompt"] = (
                    " ".join(
                        f"@Image{i + 1} is the identity reference for the {c['role'].replace('_', ' ')}; preserve this face."
                        for i, c in enumerate(cast)
                    )
                    + " "
                    + prompt
                )
        body["prompt"] = body["prompt"].rstrip() + motion_suffix
        return body

    base_negative = (
        "multiple heads, extra heads, ten heads, duplicate heads, extra limbs, extra arms, extra hands, extra fingers, extra legs, extra feet, extra wings, duplicate wings, "
        "mutated body parts, deformed anatomy, fused limbs, floating hands, phantom limbs, hallucinated clothing, "
        "extra fabric, appearing garments, disappearing clothes, wardrobe morphing, duplicate garments, extra scarves, "
        "extra dupattas, clothing glitches, identity drift, face morphing, extra people, duplicate people, "
        "new people entering frame, sudden crowd appearing, unprompted spectators, devotees appearing, hanging garlands, "
        "appearing props, morphing vehicles, distorted faces, blur, flicker, text, watermark, logo, "
        "scene change, scene transition, cut, jump cut, morphing into different image, changing background, "
        "changing face, changing outfit, new scene at end, fade to different scene, hallucinated scene, "
        "sudden camera cut, teleporting, shape shifting"
    )
    if is_3d_orbit:
        base_negative += (
            ", changing environment, new background, adding water, adding river, adding pool, adding fire, "
            "morphing background, disappearing props, warped architecture, spinning behind back of head"
        )
    max_prompt_chars = 2400
    base_p = prompt.rstrip()
    if len(base_p) + len(motion_suffix) > max_prompt_chars:
        keep_base = max(200, max_prompt_chars - len(motion_suffix) - 1)
        base_p = base_p[:keep_base].rstrip()
    final_prompt = (base_p + motion_suffix)[:max_prompt_chars]
    if "veo3.1" in model:
        d_i = int(duration)
        veo_dur = "4s" if d_i <= 4 else ("6s" if d_i <= 6 else "8s")
        if tail_image and "first-last-frame" in model:
            return {
                "prompt": final_prompt[:2000],
                "first_frame_url": data_uri(image, "image/png"),
                "last_frame_url": data_uri(tail_image, "image/png"),
                "duration": veo_dur,
                "aspect_ratio": "16:9",
                "resolution": "720p",
                "generate_audio": False,
            }
        return {
            "prompt": final_prompt[:2000],
            "image_url": data_uri(image, "image/png"),
            "duration": veo_dur,
            "aspect_ratio": "16:9",
            "resolution": "720p",
            "generate_audio": False,
        }
    body = {
        "prompt": final_prompt,
        "image_url": data_uri(image, "image/png"),
        "duration": str(duration),
        "negative_prompt": base_negative[:1000],
        "enable_safety_checker": True,
    }
    if tail_image and "v2.5-turbo/pro" in model:
        body["tail_image_url"] = data_uri(tail_image, "image/png")
    if is_spiritual and "kling-video" in model:
        body["cfg_scale"] = 0.65
    return body


def import_motion_clip(db, row, job, path, logical, index, tasks):
    probe = json.loads(
        subprocess.check_output(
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
                str(path),
            ],
            timeout=60,
        )
    )
    videos = [s for s in probe["streams"] if s["codec_type"] == "video"]
    probed_dur = float(probe["format"]["duration"])
    if (
        not videos
        or len(videos) > 1
        or videos[0]["width"] * videos[0]["height"] > 3840 * 2160
        or probed_dur < 2.5
    ):
        raise TerminalJobError(
            "Provider clip failed duration/dimension review; inspect it before a replacement take"
        )
    if not authorized_job(db, job):
        raise TerminalJobError("Motion authorization revoked before import; reconcile provider usage")
    asset_id = uuid.uuid5(row.id, f"motion-{index}")
    save_asset(db, job, path, logical, asset_id, "video/mp4", "cinematic-motion")
    db.add(
        SongVideoClip(workspace_id=row.workspace_id, song_video_id=row.id, asset_id=asset_id, position=index)
    )
    # Fast 1-second Vision Motion QA on paid AI clips (saves pass/flag note into checkpoint.clip_qa)
    try:
        from musicstudio.cinema_polish import check_clip_motion_qa

        _oa_p = provider_config().platforms.get("openai")
        _oa_k = _oa_p.api_key.get_secret_value() if (_oa_p and _oa_p.api_key) else ""
        if _oa_k:
            _sh_qa = row.payload["timeline"][index] if index < len(row.payload.get("timeline") or []) else {}
            _qa_res = check_clip_motion_qa(
                path,
                _oa_k,
                context={
                    "shot_number": index + 1,
                    "chain_to_next": bool(_sh_qa.get("chain_to_next")),
                    "fal_model": str(_sh_qa.get("fal_model") or ""),
                },
            )
            _cp_qa = dict(row.checkpoint or {})
            _m_qa = dict(_cp_qa.get("clip_qa") or {})
            _m_qa[str(index)] = _qa_res
            _cp_qa["clip_qa"] = _m_qa
            row.checkpoint = _cp_qa
    except Exception:
        pass
    _tl_save = row.payload.get("timeline") or []
    shot = _tl_save[index] if index < len(_tl_save) else {
        "duration_seconds": 5.0,
        "clip_duration_seconds": 5,
        "generation_seconds": 5,
        "fal_model": "fal-ai/kling-video/v2.5-turbo/pro/image-to-video",
    }
    unit, _ = quote_motion([shot], row.motion["provider"], 0)
    funds = budget(db, row.workspace_id)
    funds.reserved_microusd -= unit
    funds.spent_microusd += unit
    tasks.pop(str(index), None)
    row.checkpoint = {
        **row.checkpoint,
        "remaining": row.checkpoint["remaining"] - unit,
        "motion_spent": row.checkpoint.get("motion_spent", 0) + unit,
        "sent": bool(tasks),
        "motion_tasks": tasks,
        "fal_task": None,
    }
    row.status = "generating"
    db.commit()



def _lipsync_config():
    try:
        route, key, _, _ = media_configuration("lip_sync")
        if route.platform == "fal" and route.model in MODELS["lip_sync"]:
            return route, key
    except Exception:
        pass
    return None, None


def _slice_shot_audio(master_audio_path, start_seconds, duration_seconds, out_path):
    subprocess.run(
        [
            "ffmpeg",
            "-hide_banner",
            "-loglevel",
            "error",
            "-nostdin",
            "-y",
            "-ss",
            f"{max(0.0, float(start_seconds)):.3f}",
            "-t",
            f"{max(0.5, float(duration_seconds)):.3f}",
            "-i",
            str(master_audio_path),
            "-vn",
            "-c:a",
            "libmp3lame",
            "-b:a",
            "192k",
            "-threads",
            "1",
            str(out_path),
        ],
        check=True,
        capture_output=True,
        timeout=60,
    )
    return out_path


def _lipsync_positions(row):
    opts_ls = row.payload.get("options", {}) or {}
    if opts_ls.get("enable_lip_sync") is False:
        return []
    # Concerts rely on 100% Omni 1.2 Flash native vocal performance (skipping sync-lipsync/v2 avoids mic/face blur)
    if str(opts_ls.get("production_format") or "").strip().lower() == "concert" and opts_ls.get("enable_lip_sync") is not True:
        return []
    timeline = row.payload.get("timeline") or []
    return sorted(
        {i for i, s in enumerate(timeline) if isinstance(s, dict) and s.get("lip_sync")}
        | {int(p) for p in ((row.motion or {}).get("lip_sync_positions") or [])}
    )


def motion_step(db, row, job, root, images):
    """Step 1 (Video Clips): generate and save ONLY Kling choreography clips; never mix lip-sync here."""
    from azure.core.exceptions import ResourceNotFoundError

    clips = list(
        db.scalars(
            select(SongVideoClip)
            .where(SongVideoClip.song_video_id == row.id)
            .order_by(SongVideoClip.position)
        )
    )
    if len(clips) == len(images):
        return clips
    if row.checkpoint.get("local_only"):
        raise TerminalJobError(
            "Saved motion clips are missing; local rendering cannot create paid replacements"
        )
    route, key, _, fingerprint = media_configuration("cinematic_video")
    if fingerprint != row.motion["fingerprint"]:
        raise TerminalJobError("Motion configuration changed; reconcile before a new paid request")
    tasks = {k: dict(v) for k, v in row.checkpoint.get("motion_tasks", {}).items()}
    saved = {c.position for c in clips}
    if not tasks and not row.checkpoint.get("lipsync_tasks") and row.checkpoint.get("sent"):
        index = next(i for i in range(len(images)) if i not in saved)
        tasks[str(index)] = {"request_id": row.checkpoint.get("fal_task")}
    blocked = list(row.checkpoint.get("motion_blocked", []))

    def checkpoint():
        cp = {
            **row.checkpoint,
            "motion_tasks": dict(tasks),
            "motion_blocked": blocked,
            "sent": bool(tasks or row.checkpoint.get("lipsync_tasks")),
            "fal_task": None,
        }
        cp.setdefault("clips_started_at", datetime.now(timezone.utc).isoformat())
        row.checkpoint = cp
        db.commit()

    from musicstudio.models import AudioAnalysis

    opts = row.payload.get("options") or {}
    is_spiritual = (
        opts.get("theme") in {"spiritual_devotional", "spiritual_mantra"}
        or opts.get("mood") == "devotional"
        or bool((opts.get("deity_name") or "").strip())
    )
    audio_analysis = db.scalar(
        select(AudioAnalysis)
        .where(AudioAnalysis.song_version_id == row.song_version_id)
        .order_by(AudioAnalysis.revision.desc())
    )
    analysis_report = (audio_analysis.report or {}) if audio_analysis else {}

    uncertain = any(not t.get("request_id") for t in tasks.values())
    capacity = row.payload["options"].get("motion_concurrency", 4)
    for index in range(len(images)):
        db.refresh(job)
        if job.status != "running":
            raise TerminalJobError("Stopped by user")
        if uncertain or blocked or len(tasks) >= capacity:
            break
        if index in saved or str(index) in tasks:
            continue
        logical = f"workspaces/{row.workspace_id}/song-videos/{row.id}/motion-{index}.mp4"
        path = root / f"motion-{index}.mp4"
        try:
            get_file(logical, path)
        except (FileNotFoundError, ResourceNotFoundError):
            path.unlink(missing_ok=True)
        if not path.exists():
            raw_logical = f"workspaces/{row.workspace_id}/song-videos/{row.id}/motion-{index}-raw.mp4"
            try:
                get_file(raw_logical, path)
            except (FileNotFoundError, ResourceNotFoundError):
                path.unlink(missing_ok=True)
            if path.exists():
                storage().put(logical, path.read_bytes())
        if path.exists():
            import_motion_clip(db, row, job, path, logical, index, tasks)
            saved.add(index)
            continue
        if not authorized_job(db, job):
            raise TerminalJobError("Motion permission revoked before submission")
        image = materialize(db, images[index].asset_id, row.workspace_id, root, f"first-frame-{index}")
        refs = {}
        for c in row.payload["context"].get("cast", []):
            for asset in c["reference_asset_ids"]:
                refs[asset] = materialize(db, uuid.UUID(asset), row.workspace_id, root, asset).read_bytes()
        shot_meta = (row.payload.get("timeline") or [])[index] if index < len(row.payload.get("timeline") or []) else {}
        # $0 Smart Reverse-Frame Reuse: if the LLM Director assigned playback_mode='reverse' referencing an earlier
        # saved clip (works for BOTH local-perspective-drone and Kling AI motion!), reuse its MP4 at $0 cost
        # (4K assembly plays it cleanly in reverse via reverse_from_shot — zero double-reversal!).
        rfs_idx = shot_meta.get("reverse_from_shot")
        if (
            _is_free_reverse_shot(shot_meta)
            and isinstance(rfs_idx, int)
            and 1 <= rfs_idx <= len(images)
            and (rfs_idx - 1) != index
        ):
            src_clip = db.scalar(
                select(SongVideoClip).where(
                    SongVideoClip.song_video_id == row.id,
                    SongVideoClip.position == (rfs_idx - 1),
                )
            )
            if src_clip:
                src_mp4 = materialize(db, src_clip.asset_id, row.workspace_id, root, f"rev-src-{index}")
                src_bytes = src_mp4.read_bytes()
                path.write_bytes(src_bytes)
                storage().put(logical, src_bytes)
                import_motion_clip(db, row, job, path, logical, index, tasks)
                saved.add(index)
                continue
        intensity_level, _rel_energy = _shot_music_intensity(analysis_report, shot_meta, index, len(images))
        is_local_vfx_mode = (opts.get("spiritual_visual_mode") or "") == "single_image_local_vfx"
        is_3d_orbit_mode = (opts.get("spiritual_visual_mode") or "") == "single_image_3d_orbit"
        is_realistic_grandeur = (opts.get("image_style") or "") in {"realistic_grandeur", "mythological_vfx"}
        # Per-clip Director Retake overrides (check early so explicit AI-model overrides bypass auto-drone)
        _clip_ov_map = (row.checkpoint or {}).get("clip_overrides") if isinstance((row.checkpoint or {}).get("clip_overrides"), dict) else {}
        _clip_ov = _clip_ov_map.get(str(index)) if isinstance(_clip_ov_map.get(str(index)), dict) else {}
        _ov_vm = str(_clip_ov.get("video_model") or "").strip().lower()
        requested_model = (shot_meta.get("fal_model") or "").strip()
        if is_local_vfx_mode:
            requested_model = "local-perspective-drone"
        elif is_3d_orbit_mode:
            requested_model = "fal-ai/kling-video/v2.5-turbo/pro/image-to-video"
        elif requested_model == "local-perspective-drone" and _ov_vm not in {"local_vastai", "ltx25", "omni12", "veo31", "kling25"}:
            # Honor Balanced Smart Director's $0 local 3D perspective drone choice!
            requested_model = "local-perspective-drone"
        elif is_spiritual and is_realistic_grandeur:
            requested_model = "fal-ai/kling-video/v2.5-turbo/pro/image-to-video"
        elif is_spiritual and not requested_model:
            requested_model = "fal-ai/kling-video/v2.1/standard/image-to-video"
        # Smart Auto-Drone Router: pure static architecture / monument / aerial landscape / artifact / map shots
        # with ZERO living human/animal/elemental action get guaranteed smooth 4K 3D drone motion at $0 cost
        # instead of burning Omni 1.2 Flash credits on a near-static frame!
        if (
            requested_model != "local-perspective-drone"
            and _ov_vm not in {"local_vastai", "ltx25", "omni12", "veo31", "kling25"}
            and not is_3d_orbit_mode
            and not bool(shot_meta.get("lip_sync"))
            and not str(shot_meta.get("dialogue_line") or "").strip()
        ):
            _scene_txt = " ".join(
                [
                    str(shot_meta.get("llm_image_prompt") or ""),
                    str(shot_meta.get("motion_prompt") or ""),
                    str(shot_meta.get("choreography") or ""),
                    str(shot_meta.get("shot_type") or ""),
                ]
            ).lower()
            _has_living_or_fx = any(
                tok in _scene_txt
                for tok in (
                    "person", "people", "man ", "woman ", "human", "artisan", "sculptor", "worker", "engineer",
                    "architect", "practitioner", "priest", "monk", "devotee", "pilgrim", "king", "queen", "warrior",
                    "soldier", "dancer", "singer", "child", "crowd", "villager", "face", "hands ", "hand ", "walk",
                    "stepping", "chisel", "carving", "hammer", "gesture", "talking", "speaking", "eyes", "portrait",
                    "bird", "eagle", "elephant", "horse", "animal", "wildlife", "lion", "tiger", "whale", "dolphin",
                    "fire", "flame", "torch", "lava", "waterfall", "waves", "ocean surf", "storm", "lightning",
                    "battle", "explosion", "tandava", "dance", "boat", "ship", "train", "car ",
                )
            )
            _is_static_vista_or_arch = any(
                tok in _scene_txt
                for tok in (
                    "aerial", "drone", "plateau", "geoglyph", "monolith", "temple", "carved stone", "facade",
                    "courtyard", "ruins", "cliff", "basalt", "pillar", "statue", "relief", "inscription",
                    "architecture", "monument", "mountain", "valley", "desert", "canyon", "cathedral", "pyramid",
                    "map", "blueprint", "diagram", "artifact", "sculpture", "landscape", "panorama", "establishing",
                )
            )
            if _is_static_vista_or_arch and not _has_living_or_fx:
                requested_model = "local-perspective-drone"
        if requested_model == "local-perspective-drone":
            from musicstudio.local_drone.local_perspective_drone import render_perspective_drone_clip_sync

            moves = [str(m).strip() for m in (shot_meta.get("camera_movements") or []) if str(m).strip()]
            shot_dur = float(shot_meta.get("clip_duration_seconds") or shot_meta.get("duration_seconds") or 5.0)
            shot_prompt_text = (
                (row.motion.get("prompts") or [""])[index]
                if index < len(row.motion.get("prompts") or [])
                else ""
            ) + " " + str(shot_meta.get("prompt") or "") + " " + str(opts.get("deity_name") or "")
            drone_cfg = _drone_plan_for_intensity(
                planned_moves=moves,
                shot_dur=shot_dur,
                intensity="calm" if is_local_vfx_mode else intensity_level,
                shot_index=index,
                is_spiritual=is_spiritual,
                prompt_text=shot_prompt_text,
            )
            if is_local_vfx_mode:
                deity_l = (opts.get("deity_name") or "").lower()
                cosmic_deity = any(k in deity_l for k in ("shiva", "vishnu", "venkateswara", "narayana", "muhammad", "mohammed", "islam"))
                drone_cfg["choreography"] = [("hold", round(shot_dur * 0.45, 2)), ("dolly-in", round(shot_dur * 0.55, 2))]
                drone_cfg["speed_factor"] = 0.28
                drone_cfg["clouds"] = True if cosmic_deity else drone_cfg.get("clouds", False)
                drone_cfg["smoke"] = True if not cosmic_deity else drone_cfg.get("smoke", True)
            render_perspective_drone_clip_sync(
                image_path=image,
                output_path=path,
                duration_seconds=shot_dur,
                fps=24,
                target_res=(3840, 2160),
                interpolation="lanczos",
                choreography=drone_cfg["choreography"],
                speed_factor=drone_cfg["speed_factor"],
                start_tilt=drone_cfg["start_tilt"],
                curve=drone_cfg["curve"],
                smoke=drone_cfg["smoke"],
                water=drone_cfg["water"],
                clouds=drone_cfg["clouds"],
                force_rerun=True,
            )
            storage().put(logical, path.read_bytes())
            cm_dr = dict((row.checkpoint or {}).get("clip_models") or {})
            cm_dr[str(index)] = "local-perspective-drone"
            row.checkpoint = {**(row.checkpoint or {}), "clip_models": cm_dr}
            import_motion_clip(db, row, job, path, logical, index, tasks)
            saved.add(index)
            continue
        if _ov_vm == "local":
            path = root / f"motion-{index}.mp4"
            render_perspective_drone_clip_sync(
                image_path=image,
                output_path=path,
                duration_seconds=float(shot_meta.get("duration_seconds") or 5.0),
                fps=24,
                target_res=(3840, 2160),
                interpolation="lanczos",
                choreography=[("slow-drone-forward", float(shot_meta.get("duration_seconds") or 5.0))],
                speed_factor=0.45,
                force_rerun=True,
            )
            storage().put(logical, path.read_bytes())
            import_motion_clip(db, row, job, path, logical, index, tasks)
            saved.add(index)
            continue
        shot_model = requested_model if requested_model in MODELS["video"] else route.model
        from musicstudio.media_providers import is_local_vastai_configured as _has_vastai
        _vast_ok = _has_vastai()
        _gem_plat = provider_config().platforms.get("gemini")
        _gem_key = _gem_plat.api_key.get_secret_value() if (_gem_plat and _gem_plat.api_key) else ""
        # Honor Motion Engine override from UI:
        # auto (Local Vast.ai LTX-2.5 default when configured, else Gemini Omni 1.2 Flash) | local_vastai | omni12 | veo31 | hybrid | kling25
        _me_ov = _ov_vm if _ov_vm in {"local_vastai", "ltx25", "omni12", "veo31", "kling25"} else str((row.checkpoint or {}).get("motion_engine_override") or "auto").strip().lower()
        if _me_ov in {"local_vastai", "ltx25"} or (_me_ov == "auto" and _vast_ok):
            shot_model = "local-vastai/ltx2.5"
        elif _me_ov == "omni12" or (_me_ov == "auto" and _gem_key):
            shot_model = "gemini-omni-1.2-flash"
        elif _me_ov == "veo31":
            shot_model = "fal-ai/veo3.1/fast/image-to-video"
        elif _me_ov == "kling25":
            shot_model = "fal-ai/kling-video/v2.5-turbo/pro/image-to-video"
        elif _me_ov == "hybrid":
            _low_mp = str(row.motion["prompts"][index] if index < len(row.motion.get("prompts") or []) else "").lower()
            _is_hero_action = (
                intensity_level == "high"
                or str(shot_meta.get("pacing_zone") or "") == "climax"
                or any(w in _low_mp for w in ("dive", "clash", "strike", "sword", "battle", "attack", "spiral", "swoop", "explosion", "impact", "chase", "aerial"))
            )
            shot_model = (
                "fal-ai/veo3.1/fast/image-to-video"
                if _is_hero_action
                else "fal-ai/kling-video/v2.5-turbo/pro/image-to-video"
            )
        # Opt-in First->Last Frame keyframe chaining (OFF by default so incompatible angles never morph;
        # enabled only when user checks 'First->Last chain' or explicitly enables per-clip Chain->Next in Director Retake)
        if "chain_to_next" in _clip_ov and _clip_ov["chain_to_next"] is not None:
            _kf_chain = bool(_clip_ov["chain_to_next"])
        else:
            _kf_chain = bool((row.checkpoint or {}).get("keyframe_chain_enabled"))
        _tail_bytes: bytes | None = None
        if _kf_chain and (index + 1) < len(images):
            try:
                _tail_p = materialize(db, images[index + 1].asset_id, row.workspace_id, root, f"tail-frame-{index}")
                _tail_bytes = _tail_p.read_bytes()
                if shot_model == "fal-ai/veo3.1/fast/image-to-video":
                    shot_model = "fal-ai/veo3.1/fast/first-last-frame-to-video"
            except Exception:
                _tail_bytes = None
        effective_motion_prompt = (
            HERO_3D_ORBIT_SWEEPS[index % len(HERO_3D_ORBIT_SWEEPS)]
            if is_3d_orbit_mode
            else (
                (row.motion.get("prompts") or [])[index]
                if index < len(row.motion.get("prompts") or [])
                else ""
            )
        )
        _img_tweak = str(((row.checkpoint or {}).get("prompt_tweaks") or {}).get(str(index)) or "").strip()
        if _img_tweak and not is_3d_orbit_mode:
            effective_motion_prompt = (
                f"Animate the exact scene shown in this reference frame with smooth cinematic 70mm camera movement "
                f"and natural physical motion (gentle wind, light rays, flowing garments, realistic crowd/wildlife movement, zero morphing or sudden cuts): "
                f"{_img_tweak[:420]}"
            )
        _ov_tweak = str(_clip_ov.get("tweak") or "").strip()
        if _ov_tweak:
            effective_motion_prompt = f"DIRECTOR RETAKE DIRECTION (HIGHEST PRIORITY): {_ov_tweak}. {effective_motion_prompt}"
        if _ov_vm in {"local_vastai", "ltx25", "omni12", "veo31", "kling25"}:
            try:
                from musicstudio.cinema_polish import adapt_prompt_for_model
                _oa_p_vm = provider_config().platforms.get("openai")
                _oa_k_vm = _oa_p_vm.api_key.get_secret_value() if (_oa_p_vm and _oa_p_vm.api_key) else ""
                if _oa_k_vm:
                    effective_motion_prompt = adapt_prompt_for_model(effective_motion_prompt, _ov_vm, "video", _oa_k_vm)
            except Exception:
                pass
        _dur_ov = ((row.checkpoint or {}).get("clip_duration_overrides") or {}).get(str(index))
        req_clip_dur = int(_dur_ov or shot_meta.get("clip_duration_seconds") or round(float(shot_meta.get("duration_seconds") or 5.0)))
        kling_dur = req_clip_dur if "veo3.1" in shot_model else (10 if req_clip_dur >= 8 else 5)
        _pf_mot = str(opts.get("production_format") or "")
        _fc_mot = str(opts.get("format_category") or "")
        _is_narrative_cinema = (
            _fc_mot == "storytelling"
            or _pf_mot.startswith(("story_", "movie_", "webseries_", "doc_", "tour_"))
            or _pf_mot in {"spiritual_storytelling", "spiritual_miracles"}
        )
        if shot_model == "local-vastai/ltx2.5":
            from musicstudio.media_providers import submit_local_vastai_video

            _dlg_mode_v = str(opts.get("dialogue_audio_mode") or "native_omni").strip().lower()
            _dlg_line_v = str(shot_meta.get("dialogue_line") or "").strip()
            _dlg_spk_v = str(shot_meta.get("dialogue_speaker") or "").strip()
            _is_film_v = str(opts.get("production_format") or "").strip().lower().startswith(("movie_", "webseries_"))
            _is_concert_v = _pf_mot.strip().lower() == "concert"
            _is_music_or_concert_v = (
                _is_concert_v
                or (not _is_film_v and not _pf_mot.startswith(("doc_", "tour_", "story_")) and not _dlg_line_v)
            )
            _lang_v_code = str(opts.get("language") or "en").split("-")[0].strip().lower()
            _VAST_LANG_MAP = {
                "te": "Telugu", "hi": "Hindi", "ta": "Tamil", "kn": "Kannada", "ml": "Malayalam",
                "sa": "Sanskrit", "bn": "Bengali", "mr": "Marathi", "gu": "Gujarati", "pa": "Punjabi",
                "en": "English", "es": "Spanish", "fr": "French", "ja": "Japanese", "ko": "Korean",
            }
            _lang_v_name = _VAST_LANG_MAP.get(_lang_v_code, _lang_v_code or "English")
            _ltx_dur = max(1, min(12, int(req_clip_dur or 6)))
            _ltx_prompt = str(effective_motion_prompt or "").strip()
            # Enforce create_story.py's LTX-2.5 body-language, expression, face-visible geometry (<=45 deg arc) & identity lock
            _ltx_guard = (
                "Keep faces visible (front or 3/4 angle, smooth camera arc <= 45 degrees, no back-turning 360 spins), "
                "maintain one continuous pose/action with locked skin tone, facial markings, wardrobe, and held props, "
                "and match body language, posture, and facial expressions strictly to the scene's mood and context. "
            )
            if "45 degrees" not in _ltx_prompt.lower() and "locked skin tone" not in _ltx_prompt.lower():
                _ltx_prompt = f"{_ltx_prompt} {_ltx_guard}".strip()
            # If dialogue is present for a narrative/skit clip and not already quoted in the prompt, include it clearly
            if _dlg_line_v and _dlg_mode_v != "locked_tts_lipsync" and _dlg_line_v[:24].lower() not in _ltx_prompt.lower():
                _ltx_prompt = (
                    f'{_ltx_prompt} {_dlg_spk_v or "The speaker"} speaks naturally in expressive {_lang_v_name}: '
                    f'"{_dlg_line_v}". Crisp natural lip-sync, expressive reactions, ~1-second natural reaction beat at the end.'
                ).strip()
            # For Music Videos & Live Concerts: pass the exact Suno MP3 audio slice to `POST /jobs/audio`
            # (`ltx-2.5-a2v`) so every dance move, instrument hit, and vocal lip-sync locks to the real Suno track ($0)!
            _a2v_audio_bytes: bytes | None = None
            _a2v_audio_name = f"shot-{index:02d}.mp3"
            if _is_music_or_concert_v and row.song_version_id:
                try:
                    _sv_a2v = db.get(SongVersion, row.song_version_id)
                    if _sv_a2v and _sv_a2v.asset_id:
                        _master_a2v_p = root / "vast-master-audio.bin"
                        if not _master_a2v_p.exists() or _master_a2v_p.stat().st_size < 2048:
                            _mat_a = materialize(db, _sv_a2v.asset_id, row.workspace_id, root, "vast-master-audio")
                            _master_a2v_p = _mat_a
                        # Compute exact start timestamp for this shot from timeline or concert_instrument_timeline
                        _ci_tl_v = (row.checkpoint or {}).get("concert_instrument_timeline")
                        _ci_item_v = (
                            _ci_tl_v[index]
                            if (isinstance(_ci_tl_v, list) and 0 <= index < len(_ci_tl_v) and isinstance(_ci_tl_v[index], dict))
                            else None
                        )
                        if _ci_item_v and _ci_item_v.get("start_sec") is not None:
                            _shot_start_v = float(_ci_item_v["start_sec"])
                        elif shot_meta.get("start_seconds") is not None:
                            _shot_start_v = float(shot_meta["start_seconds"])
                        else:
                            _tl_all = row.payload.get("timeline") or []
                            _shot_start_v = sum(
                                float((_tl_all[k] or {}).get("duration_seconds") or 5.0)
                                for k in range(min(index, len(_tl_all)))
                            )
                        _slice_p = root / f"vast-a2v-shot-{index:02d}.mp3"
                        _slice_shot_audio(_master_a2v_p, max(0.0, _shot_start_v), float(_ltx_dur), _slice_p)
                        if _slice_p.exists() and _slice_p.stat().st_size > 2048:
                            _a2v_audio_bytes = _slice_p.read_bytes()
                            if "beat" not in _ltx_prompt.lower() and "sync" not in _ltx_prompt.lower():
                                _ltx_prompt = (
                                    f"Perform with crisp beat-synced body movement, rhythmic energy, and accurate lip-sync "
                                    f"locked to the driving music and vocals. {_ltx_prompt}"
                                )
                except Exception:
                    _a2v_audio_bytes = None
            _ltx_disable_audio = bool(not _a2v_audio_bytes and (_is_concert_v or (not _is_film_v and not _dlg_line_v)))
            tasks[str(index)] = {"request_id": None, "model": shot_model, "provider": "local_vastai"}
            checkpoint()
            try:
                _v_seed = abs(hash(f"{row.id}-{index}")) % 999999 + 1
                task = submit_local_vastai_video(
                    _ltx_prompt[:1950],
                    image_bytes=image.read_bytes(),
                    duration_seconds=_ltx_dur,
                    style="none",
                    image_strength=1.0,
                    seed=_v_seed,
                    disable_audio=_ltx_disable_audio,
                    audio_bytes=_a2v_audio_bytes,
                    audio_start_time=0.0,
                    audio_filename=_a2v_audio_name,
                )
            except Exception as error:
                _v_code = None
                _v_body = ""
                if isinstance(error, httpx.HTTPStatusError) and error.response is not None:
                    _v_code = error.response.status_code
                    _v_body = (error.response.text or "")[:300]
                _v_err = f"Shot {index + 1} (local-vastai/ltx2.5) submit failed: {type(error).__name__} (HTTP {_v_code}): {_v_body or str(error)[:240]}"
                row.checkpoint = {**(row.checkpoint or {}), "last_motion_error": _v_err}
                tasks.pop(str(index), None)
                if _v_code in {500, 502, 503, 504}:
                    checkpoint()
                    pending = JobPending(f"Transient local-vastai HTTP {_v_code} on shot {index + 1}; retrying...")
                    pending.delay = 10
                    raise pending
                blocked.append(index)
                checkpoint()
                break
            tasks[str(index)] = {"request_id": task, "model": shot_model, "provider": "local_vastai"}
            cm = dict((row.checkpoint or {}).get("clip_models") or {})
            cm[str(index)] = shot_model
            row.checkpoint = {**(row.checkpoint or {}), "clip_models": cm}
            checkpoint()
            continue

        if shot_model == "gemini-omni-1.2-flash":
            from musicstudio.media_providers import submit_gemini_omni_video
            if not _gem_key:
                raise TerminalJobError("Gemini API key is required for Gemini Omni 1.2 Flash video generation")
            _dlg_mode = str(opts.get("dialogue_audio_mode") or "native_omni").strip().lower()
            _dlg_line_s = str(shot_meta.get("dialogue_line") or "").strip()
            _dlg_spk_s = str(shot_meta.get("dialogue_speaker") or "").strip()
            _OMNI_LANG_NAMES = {
                "te": "Telugu (తెలుగు)",
                "hi": "Hindi (हिन्दी)",
                "ta": "Tamil (தமிழ்)",
                "kn": "Kannada (ಕನ್ನಡ)",
                "ml": "Malayalam (മലയാളം)",
                "sa": "Sanskrit (संस्कृतम्)",
                "bn": "Bengali (বাংলা)",
                "mr": "Marathi (मराठी)",
                "gu": "Gujarati (ગુજરાતી)",
                "pa": "Punjabi (ਪੰਜਾਬੀ)",
                "ur": "Urdu (اردو)",
                "ja": "Japanese (日本語)",
                "ko": "Korean (한국어)",
                "zh": "Chinese (中文)",
                "ar": "Arabic (العربية)",
                "es": "Spanish (Español)",
                "fr": "French (Français)",
                "de": "German (Deutsch)",
                "pt": "Portuguese (Português)",
                "it": "Italian (Italiano)",
                "en": "English",
            }
            _dlg_lang_code = str(opts.get("language") or "en").split("-")[0].strip().lower()
            _dlg_lang_s = _OMNI_LANG_NAMES.get(_dlg_lang_code, str(opts.get("language") or "en").strip())
            _omni_prompt = effective_motion_prompt
            _is_film_omni = str(opts.get("production_format") or "").strip().lower().startswith(("movie_", "webseries_"))
            _is_comedy_omni = (
                str(opts.get("production_format") or "").strip().lower() == "movie_comedy_skit"
                or str(opts.get("story_genre") or "").strip().lower() == "comedy"
            )
            # Prevent Omni 1.2 Flash tail repetition/hallucination when clip duration far exceeds spoken dialogue
            if _is_film_omni and not _dur_ov:
                if not _dlg_line_s and req_clip_dur > 6:
                    req_clip_dur = 6
                elif len(_dlg_line_s) < 95 and req_clip_dur > 8:
                    req_clip_dur = 8
                elif len(_dlg_line_s) < 170 and req_clip_dur > 10:
                    req_clip_dur = 10
            _single_take_lock = (
                "ONE single continuous unbroken camera take in one location — strictly NO internal cuts, "
                "NO cutaways, NO scene jumps, NO fantasy/flashback inserts, and NO repeating or looping the start frame at the end. "
                "Keep EVERY character's exact face, hairstyle, facial hair, and wardrobe 100% locked from the opening frame to the final frame. "
            )
            _comedy_deadpan_lock = (
                "CONTEXT-DRIVEN COMEDY ACTING & BODY-LANGUAGE LOCK: Match every actor's facial expression, eye energy, "
                "and body language strictly to the scene's plot and comedic beat (witty sarcasm, exasperation, smug confidence, "
                "shock, panic, or laughter ONLY when motivated by the beat — strictly NO unmotivated casual buddy-smiling or "
                "friendly laughing that breaks the scene's tension). Maintain the exact physical posture and spatial blocking "
                "shown in the opening frame (e.g., stay sprawled/reclining or stay standing over them as framed unless the action "
                "explicitly moves them). "
                if _is_comedy_omni
                else ""
            )
            if _dlg_line_s and _dlg_mode != "locked_tts_lipsync":
                _omni_prompt = (
                    f'SPOKEN DIALOGUE (Native Audio & Lip-Sync in {_dlg_lang_s}): '
                    f'Begin speaking naturally within the first 0.5 seconds at comfortable real-life conversational pace — '
                    f'{_dlg_spk_s or "The speaking character"} speaks naturally with genuine emotion, crisp timing, natural lip-sync, and realistic voice: '
                    f'"{_dlg_line_s}". Finish the COMPLETE final word cleanly with a natural ~1-second breathing/reaction beat before the clip ends (NEVER cut off mid-word or mid-sentence!). '
                    f'Natural subtle ambient room/outdoor sound ONLY — strictly NO background music, NO soundtrack, NO musical score. '
                    f'{_comedy_deadpan_lock}'
                    f'{_single_take_lock if _is_film_omni else ""}'
                    f'{effective_motion_prompt}'
                )
            elif _dlg_line_s and _dlg_mode == "locked_tts_lipsync":
                _omni_prompt = (
                    f'ACTING & SPEAKING CADENCE FOR LOCKED TTS LIP-SYNC ({_dlg_lang_s}): '
                    f'{_dlg_spk_s or "The speaking character"} delivers this line with authentic facial emotion, eye expression, head movement, hand gestures, and natural speaking lip cadence: '
                    f'"{_dlg_line_s}". All other listeners stay silent with natural reaction expressions. '
                    f'{_single_take_lock if _is_film_omni else ""}'
                    f'{effective_motion_prompt}'
                )
            elif _is_film_omni:
                _omni_prompt = (
                    f'Natural subtle ambient room/outdoor sound ONLY — strictly NO background music, NO soundtrack, NO musical score. '
                    f'{_single_take_lock}'
                    f'{effective_motion_prompt}'
                )
            elif not _is_narrative_cinema and not _is_film_omni and (
                _pf_mot.strip().lower() == "concert"
                or bool((row.checkpoint or {}).get("concert_instrument_timeline"))
                or bool(shot_meta.get("sung_lyrics"))
            ):
                _ci_tl_m = (row.checkpoint or {}).get("concert_instrument_timeline")
                _ci_w = _ci_tl_m[index] if (isinstance(_ci_tl_m, list) and 0 <= index < len(_ci_tl_m) and isinstance(_ci_tl_m[index], dict)) else None
                if _ci_w and not _dur_ov:
                    _mc_cam_type = str(_ci_w.get("camera_type") or "").strip().lower()
                    _w_dur = float(_ci_w.get("duration_sec") or 0.0)
                    if _mc_cam_type and _ci_w.get("clip_duration_seconds"):
                        # Multi-Cam Broadcast Mode: ultra-sharp 4s multi-angle Omni clips (zero face drift!)
                        req_clip_dur = max(3, min(5, int(_ci_w["clip_duration_seconds"])))
                    elif _w_dur >= 2.5:
                        # Standard Mode: add +0.6s xfade overlap headroom so total assembled video covers 100% of the full Suno song!
                        import math as _math_ci
                        req_clip_dur = max(3, min(12, int(_math_ci.ceil(_w_dur + 0.6))))
                _sung_lyr = str((_ci_w or {}).get("sung_lyrics") or shot_meta.get("sung_lyrics") or "").strip()
                _voc_deliv = str((_ci_w or {}).get("vocal_delivery") or shot_meta.get("vocal_delivery") or "").strip()
                _dom_i = str((_ci_w or {}).get("dominant_instrument") or shot_meta.get("dominant_instrument") or "musical performance").strip()
                _mus_m = str((_ci_w or {}).get("musical_moment") or "").strip()
                _cam_c = str((_ci_w or {}).get("camera_action_cue") or "").strip()
                _cam_t_m = str((_ci_w or {}).get("camera_type") or "").strip().lower()
                _fm_s = ", ".join(str(x) for x in ((_ci_w or {}).get("featured_members") or ["The singer"]))
                _is_conc_only = _pf_mot.strip().lower() == "concert"
                if _sung_lyr:
                    _omni_prompt = (
                        f'MUSIC VIDEO VOCAL PERFORMANCE ({_dlg_lang_s} · {_dom_i}): '
                        f'BRISK 1.00x REAL-TIME LIVE CONCERT SPEED (snappy, energetic 24fps live documentary motion at upbeat concert tempo with subtle handheld shoulder-rig / Steadicam broadcast camera breath & pulsing concert spotlights — strictly NO slow-motion, NO dreamy floating movement!). '
                        f'{("VOCAL INTENSITY & EXPRESSION: " + _voc_deliv + ". ") if _voc_deliv else ""}'
                        f'Starting immediately from frame 1 at natural real-time musical speed, ONLY {_fm_s} opens their mouth and sings passionately with crisp, accurate lip movement, jaw timing, throat articulation, and authentic singing intensity matching the note (for soaring high notes: open throat, head tilted slightly back, eyes filled with raw emotion, chest breathing), singing these exact lyrics: "{_sung_lyr}". '
                        f'{"Hold the handheld microphone slightly below the chin so the lips and mouth stay clearly visible while singing. CRITICAL MOUTH LOCK: EVERY OTHER band member visible in frame (keyboardist, guitarist, percussionist, DJ) keeps their lips 100% CLOSED with ZERO singing or mouth movement — ONLY " + _fm_s + " moves their lips! All instrumentalists play briskly on the beat with feet grounded on stage (no jumping). " if _is_conc_only else ""}'
                        f'{_single_take_lock}'
                        f'{_cam_c or effective_motion_prompt}'
                    )
                elif _cam_t_m in {"crowd", "interior_stage"}:
                    _omni_prompt = (
                        f'LIVE CONCERT ARENA ATMOSPHERE ({_cam_t_m.replace("_", " ").upper()}{(" · " + _mus_m) if _mus_m else ""}): '
                        f'BRISK 1.00x REAL-TIME LIVE CONCERT SPEED (energetic upbeat 24fps live broadcast documentary speed with natural sweeping crane/handheld camera breath — strictly NO slow-motion!) — roaring stadium crowd with briskly waving hands and glowing phone flashlights, sweeping volumetric stage laser beams cutting through concert haze, floating confetti/sparks, and dynamic live-arena energy (no random talking). '
                        f'{_single_take_lock}'
                        f'{_cam_c or effective_motion_prompt}'
                    )
                else:
                    _omni_prompt = (
                        f'MUSIC VIDEO INSTRUMENTAL PERFORMANCE ({_dom_i}{(" · " + _mus_m) if _mus_m else ""}): '
                        f'BRISK 1.00x REAL-TIME LIVE CONCERT SPEED (snappy, energetic 24fps live documentary motion with subtle pit Steadicam / handheld camera breath — fast rhythmic playing hands, natural head-nods & band chemistry on the beat, pulsing stage spotlights, strictly NO slow-motion!) — {_fm_s} performs {_dom_i} with crisp, energetic rhythm locked to the beat{", grounded feet on stage (no jumping)" if _is_conc_only else ""}. '
                        f'CRITICAL MOUTH LOCK: ALL band members keep their lips 100% CLOSED (zero singing, zero talking, zero mouth movement — pure instrumental focus). '
                        f'{_single_take_lock}'
                        f'{_cam_c or effective_motion_prompt}'
                    )
            _omni_retry_n = int(((row.checkpoint or {}).get("omni_retries") or {}).get(str(index), 0))
            if _omni_retry_n >= 1:
                # Graceful INVALID_ARGUMENT recovery: condense verbose prompt, scrub political/safety trigger words,
                # and cap duration to 8s while preserving the exact dialogue & actor voice on Omni 1.2 Flash!
                import re as _re_om
                _safe_vp = _re_om.sub(
                    r"\b(vote|voting|votes|election|president|political|politician|weapon|gun|kill|blood|violent)\b",
                    "moment",
                    effective_motion_prompt,
                    flags=_re_om.I,
                )
                _safe_vp = _safe_vp[:240].rsplit(" ", 1)[0] if len(_safe_vp) > 240 else _safe_vp
                req_clip_dur = min(req_clip_dur, 8)
                if _dlg_line_s and _dlg_mode != "locked_tts_lipsync":
                    _omni_prompt = (
                        f'SPOKEN DIALOGUE (Native Audio & Lip-Sync in {_dlg_lang_s}): '
                        f'{_dlg_spk_s or "The speaker"} delivers naturally with expressive face and crisp lip-sync: "{_dlg_line_s}". '
                        f'Natural subtle room/outdoor ambience ONLY (no background music). '
                        f'One continuous unbroken take, locked faces and wardrobe. {_safe_vp}'
                    )
                else:
                    _omni_prompt = (
                        f'Natural 1.00x real-time cinematic continuous take with locked faces and wardrobe. '
                        f'Natural subtle ambient sound ONLY. {_safe_vp}'
                    )
            tasks[str(index)] = {"request_id": None, "model": shot_model, "provider": "gemini_omni"}
            checkpoint()
            try:
                task = submit_gemini_omni_video(
                    _gem_key,
                    _omni_prompt,
                    image.read_bytes(),
                    duration_seconds=req_clip_dur,
                    tail_image_bytes=_tail_bytes,
                )
            except Exception as error:
                _err_body = ""
                _err_code = None
                if isinstance(error, httpx.HTTPStatusError) and error.response is not None:
                    _err_code = error.response.status_code
                    _err_body = (error.response.text or "")[:300]
                _err_msg = f"Shot {index + 1} ({shot_model}) submit failed: {type(error).__name__} (HTTP {_err_code}): {_err_body or str(error)[:240]}"
                row.checkpoint = {**(row.checkpoint or {}), "last_motion_error": _err_msg}
                if _err_code in {400, 401, 402, 403, 404, 413, 422, 429}:
                    tasks.pop(str(index), None)
                    blocked.append(index)
                elif _err_code in {500, 502, 503, 504}:
                    # Transient 5xx from Gemini API before any interaction ID was created: clear null task and retry cleanly
                    tasks.pop(str(index), None)
                    checkpoint()
                    pending = JobPending(f"Transient Gemini Omni HTTP {_err_code} on shot {index + 1}; retrying...")
                    pending.delay = 10
                    raise pending
                else:
                    uncertain = True
                checkpoint()
                break
            tasks[str(index)] = {"request_id": task, "model": shot_model, "provider": "gemini_omni"}
            cm = dict((row.checkpoint or {}).get("clip_models") or {})
            cm[str(index)] = shot_model
            row.checkpoint = {**(row.checkpoint or {}), "clip_models": cm}
            checkpoint()
            continue

        body = motion_request(
            shot_model,
            effective_motion_prompt,
            image.read_bytes(),
            row.payload["context"].get("cast", []),
            refs,
            kling_dur,
            is_spiritual=is_spiritual,
            intensity=intensity_level,
            is_bhajan=_pf_mot == "spiritual_bhajan",
            is_storyboard=(
                _pf_mot in {
                    "spiritual_storyboard",
                    "spiritual_storytelling",
                    "spiritual_places_by_religion",
                    "spiritual_places_by_country",
                    "spiritual_miracles",
                }
                or _pf_mot.startswith(("doc_", "story_", "movie_", "webseries_", "tour_", "relax_", "retreat_"))
            ),
            is_realistic_grandeur=is_realistic_grandeur,
            is_3d_orbit=is_3d_orbit_mode,
            is_narrative_cinema=_is_narrative_cinema,
            tail_image=_tail_bytes,
        )
        tasks[str(index)] = {"request_id": None, "model": shot_model}
        checkpoint()
        try:
            task = submit_fal(key, shot_model, body)
        except Exception as error:
            if isinstance(error, httpx.HTTPStatusError) and error.response.status_code in {
                400,
                401,
                403,
                404,
                413,
                422,
                429,
            }:
                tasks.pop(str(index))
                blocked.append(index)
            else:
                uncertain = True
            checkpoint()
            break
        tasks[str(index)] = {"request_id": task, "model": shot_model}
        cm = dict((row.checkpoint or {}).get("clip_models") or {})
        cm[str(index)] = shot_model
        row.checkpoint = {**(row.checkpoint or {}), "clip_models": cm}
        checkpoint()

    for position, task in list(tasks.items()):
        if not task.get("request_id"):
            continue
        index = int(position)
        path = root / f"motion-{index}.mp4"
        logical = f"workspaces/{row.workspace_id}/song-videos/{row.id}/motion-{index}.mp4"
        if task.get("provider") == "local_vastai" or task.get("model") == "local-vastai/ltx2.5":
            from musicstudio.media_providers import poll_local_vastai_video

            try:
                done_vast = poll_local_vastai_video(task["request_id"], path)
            except httpx.TransportError:
                continue
            except ValueError as _ve_v:
                tasks.pop(position, None)
                row.checkpoint = {**(row.checkpoint or {}), "last_motion_error": str(_ve_v)[:400]}
                checkpoint()
                raise
            if not done_vast:
                continue
            storage().put(logical, path.read_bytes())
            import_motion_clip(db, row, job, path, logical, index, tasks)
            continue
        if task.get("provider") == "gemini_omni" or task.get("model") == "gemini-omni-1.2-flash":
            from musicstudio.media_providers import poll_gemini_omni_video
            _gp_poll = provider_config().platforms.get("gemini")
            _gk_poll = _gp_poll.api_key.get_secret_value() if (_gp_poll and _gp_poll.api_key) else ""
            try:
                done_omni = poll_gemini_omni_video(_gk_poll, task["request_id"], path)
            except httpx.TransportError:
                continue
            except ValueError:
                # Pop the dead interaction id so resume/retry never re-polls a permanently failed Gemini task
                tasks.pop(position, None)
                retries = dict((row.checkpoint or {}).get("omni_retries") or {})
                attempt = int(retries.get(position, 0)) + 1
                retries[position] = attempt
                row.checkpoint = {**(row.checkpoint or {}), "omni_retries": retries}
                checkpoint()
                if attempt <= 2:
                    continue
                raise
            if not done_omni:
                continue
            storage().put(logical, path.read_bytes())
            import_motion_clip(db, row, job, path, logical, index, tasks)
            continue
        try:
            response = poll_fal(key, task.get("model") or route.model, task["request_id"])
        except httpx.TransportError:
            continue
        except httpx.HTTPStatusError as http_err:
            if http_err.response is not None and http_err.response.status_code == 422:
                tasks.pop(position, None)
                checkpoint()
                continue
            raise
        if response is None:
            continue
        download_media(response["video"]["url"], provider_config().platforms["fal"].media_hosts, path)
        storage().put(logical, path.read_bytes())
        import_motion_clip(db, row, job, path, logical, index, tasks)

    if any(t.get("request_id") for t in tasks.values()):
        pending = JobPending("Polling cinematic choreography motion requests")
        pending.delay = 5
        raise pending
    _last_err_detail = str((row.checkpoint or {}).get("last_motion_error") or "").strip()
    if tasks:
        raise TerminalJobError(
            "Motion submission is uncertain; known requests have been retained and no paid request will be repeated. "
            "Reconcile billing before recovery."
            + (f" [{_last_err_detail}]" if _last_err_detail else "")
        )
    if blocked:
        raise TerminalJobError(
            "A motion request was rejected. Saved clips are retained; prepare a new quote for missing shots."
            + (f" [{_last_err_detail}]" if _last_err_detail else "")
        )
    clips = list(
        db.scalars(
            select(SongVideoClip)
            .where(SongVideoClip.song_video_id == row.id)
            .order_by(SongVideoClip.position)
        )
    )
    if len(clips) == len(images):
        if "clips_finished_at" not in (row.checkpoint or {}):
            row.checkpoint = {**(row.checkpoint or {}), "clips_finished_at": datetime.now(timezone.utc).isoformat()}
            db.commit()
        return clips
    pending = JobPending("Motion clips saved; continuing choreography shot list")
    pending.delay = 2
    raise pending


def lipsync_step(db, row, job, root, clips):
    """Step 2 (Lip-Sync): run fal-ai/sync-lipsync/v2 ONLY on tagged close-up shots after all Kling clips are complete."""
    ls_positions = _lipsync_positions(row)
    if not ls_positions:
        return clips
    ls_route, ls_key = _lipsync_config()
    if not ls_route or not ls_key:
        return clips
    lipsync_done = dict(row.checkpoint.get("lipsync_done") or {})
    lipsync_tasks = {k: dict(v) for k, v in (row.checkpoint.get("lipsync_tasks") or {}).items()}
    clip_by_pos = {c.position: c for c in clips}
    timeline = row.payload.get("timeline") or []

    def checkpoint():
        cp = {
            **row.checkpoint,
            "lipsync_done": dict(lipsync_done),
            "lipsync_tasks": dict(lipsync_tasks),
            "sent": bool(lipsync_tasks),
        }
        cp.setdefault("lipsync_started_at", datetime.now(timezone.utc).isoformat())
        row.checkpoint = cp
        db.commit()

    sv_audio = None
    master_audio = None
    for index in ls_positions:
        if str(index) in lipsync_done or str(index) in lipsync_tasks:
            continue
        clip_row = clip_by_pos.get(index)
        if not clip_row:
            continue
        if not authorized_job(db, job):
            raise TerminalJobError("Lip-sync permission revoked before submission")
        if master_audio is None:
            sv_audio = db.get(SongVersion, row.song_version_id)
            master_audio = materialize(db, sv_audio.asset_id, row.workspace_id, root, "lipsync-master-audio")
        clip_path = materialize(db, clip_row.asset_id, row.workspace_id, root, f"clip-for-ls-{index}")
        shot_meta = timeline[index] if index < len(timeline) else {}
        start_sec = sum(float(s.get("duration_seconds", 5.0)) for s in timeline[:index])
        shot_dur = float(shot_meta.get("duration_seconds", 5.0))
        audio_slice = _slice_shot_audio(master_audio, start_sec, shot_dur, root / f"audio-slice-{index}.mp3")
        video_https = upload_fal_file(ls_key, clip_path.read_bytes(), f"shot-{index}.mp4", "video/mp4")
        audio_https = upload_fal_file(ls_key, audio_slice.read_bytes(), f"shot-{index}.mp3", "audio/mpeg")
        _ls_payload = {"video_url": video_https, "audio_url": audio_https}
        if "kling-video/lipsync" not in (ls_route.model or "").lower():
            _ls_payload["sync_mode"] = "cut_off"
        ls_req_id = submit_fal(
            ls_key,
            ls_route.model,
            _ls_payload,
        )
        lipsync_tasks[str(index)] = {"request_id": ls_req_id, "model": ls_route.model}
        checkpoint()

    for position, ls_task in list(lipsync_tasks.items()):
        if not ls_task.get("request_id"):
            continue
        index = int(position)
        try:
            ls_response = poll_fal(ls_key, ls_task.get("model") or ls_route.model, ls_task["request_id"])
        except httpx.TransportError:
            continue
        if ls_response is None:
            continue
        ls_path = root / f"motion-{index}-lipsync.mp4"
        ls_logical = f"workspaces/{row.workspace_id}/song-videos/{row.id}/motion-{index}-lipsync.mp4"
        download_media(ls_response["video"]["url"], provider_config().platforms["fal"].media_hosts, ls_path)
        storage().put(ls_logical, ls_path.read_bytes())
        ls_asset_id = uuid.uuid5(row.id, f"lipsync-{index}")
        save_asset(db, job, ls_path, ls_logical, ls_asset_id, "video/mp4", "cinematic-lipsync")
        clip_row = clip_by_pos.get(index)
        if clip_row:
            clip_row.asset_id = ls_asset_id
        lipsync_done[str(index)] = str(ls_asset_id)
        lipsync_tasks.pop(str(index), None)
        checkpoint()

    if any(t.get("request_id") for t in lipsync_tasks.values()):
        pending = JobPending("Polling close-up lip-sync requests")
        pending.delay = 5
        raise pending

    if "lipsync_finished_at" not in (row.checkpoint or {}):
        row.checkpoint = {**(row.checkpoint or {}), "lipsync_finished_at": datetime.now(timezone.utc).isoformat()}
        db.commit()
    return list(
        db.scalars(
            select(SongVideoClip)
            .where(SongVideoClip.song_video_id == row.id)
            .order_by(SongVideoClip.position)
        )
    )
