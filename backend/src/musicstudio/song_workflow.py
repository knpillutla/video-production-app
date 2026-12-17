"""Read-only, song-scoped progress and artifact browsing."""

from datetime import datetime, timezone
from pathlib import Path
from typing import Any
import uuid
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field
from sqlalchemy import or_, select

from musicstudio.media import file_response, playback_access
from musicstudio.models import (
    Asset,
    CreativePlan,
    FinalExport,
    LyricsVersion,
    MediaClip,
    MusicGeneration,
    Performer,
    PerformerLora,
    Production,
    Song,
    SongVersion,
    SongVideo,
    SongVideoClip,
    SongVideoImage,
    YouTubePackage,
    YouTubeRelease,
)
from musicstudio.production import scoped
from musicstudio.security import DB, Current, Tenant
from musicstudio.storage import storage

router = APIRouter(prefix="/api/v1")


def workflow_data(song_id, db, access):
    song = scoped(db, Song, song_id, access)
    stages = {
        key: {
            "key": key,
            "label": label,
            "complete": False,
            "skipped": False,
            "duration_minutes": None,
            "artifacts": [],
        }
        for key, label in [
            ("song", "Song"),
            ("audio", "Music / MP3"),
            ("tts", "TTS Narration"),
            ("images", "Images"),
            ("video", "Video Clips"),
            ("lipsync", "Lip-Sync"),
            ("assemble", "Assemble 4K"),
            ("extended", "Extended Broadcast"),
            ("youtube", "YouTube"),
        ]
    }

    def info(stage, identifier, label, status, data, href=None, kind="details"):
        record = {"id": str(identifier), "label": label, "kind": kind, "status": status, "data": data}
        if href:
            record["href"] = href
        stages[stage]["artifacts"].append(record)
        return record

    def asset(stage, identifier, label, status, metadata=None, delete_url=None):
        row = db.get(Asset, identifier) if identifier else None
        if not row or row.workspace_id != access.workspace_id:
            return False
        kind = (
            "image"
            if row.media_type.startswith("image/")
            else "audio"
            if row.media_type.startswith("audio/")
            else "video"
            if row.media_type.startswith("video/")
            else "file"
        )
        stages[stage]["artifacts"].append(
            {
                "id": str(row.id),
                "asset_id": str(row.id),
                "label": label,
                "kind": kind,
                "status": status,
                "media_type": row.media_type,
                "filename": row.logical_key.rsplit("/", 1)[-1],
                "size": row.size,
                "source": row.source,
                "data": metadata or {},
                "media_url": f"/songs/{song.id}/workflow/assets/{row.id}?v={(row.checksum or '')[:12]}",
                **({"delete_url": delete_url} if delete_url else {}),
            }
        )
        return True

    versions = list(
        db.scalars(
            select(SongVersion)
            .where(SongVersion.song_id == song.id, SongVersion.workspace_id == access.workspace_id)
            .order_by(SongVersion.version.desc())
        )
    )
    requests = list(
        db.scalars(
            select(MusicGeneration)
            .where(MusicGeneration.song_id == song.id, MusicGeneration.workspace_id == access.workspace_id)
            .order_by(MusicGeneration.created_at.desc())
        )
    )
    plans = list(
        db.scalars(
            select(CreativePlan)
            .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
            .order_by(CreativePlan.created_at.desc())
        )
    )
    latest_plan = plans[0] if plans else None

    # 1. User inputs (immutable snapshot)
    info(
        "song",
        song.id,
        "User inputs",
        "saved",
        {
            "title": song.title,
            "language": song.language,
            "created_at": song.created_at.isoformat(),
            "selections": latest_plan.selection if latest_plan else {},
        },
        f"/songs/{song.id}",
    )

    # 2. Master script / brief (ChatGPT output, choreography models, LoRAs, prompts & Suno lyrics)
    try:
        ms = build_master_script(song.id, db, access)
    except Exception:
        ms = {
            "song_id": str(song.id),
            "title": song.title,
            "chatgpt_raw_output": latest_plan.generated if latest_plan else {},
            "reviewed_briefs": latest_plan.effective if latest_plan else {},
        }
    if latest_plan and latest_plan.error:
        ms["error"] = latest_plan.error
    brief_status = latest_plan.status if latest_plan else "ready"
    rec = info(
        "song",
        latest_plan.id if latest_plan else uuid.uuid5(song.id, "master-script"),
        "Master script / brief",
        brief_status,
        ms,
        f"/songs/{song.id}",
    )
    if latest_plan and latest_plan.status in {"failed", "needs_reconciliation", "reconciled"}:
        rec["retry_url"] = f"/creative-plans/{latest_plan.id}/retry"
        rec["retry_body"] = {}
    elif latest_plan and latest_plan.status == "proposed":
        rec["retry_url"] = f"/creative-plans/{latest_plan.id}/approve"
        rec["retry_body"] = {
            "acknowledge_paid_operation": True,
            "acknowledge_external_transfer": True,
        }
    stages["song"]["complete"] = (latest_plan is None) or (latest_plan.status in {"ready", "started"})
    # Expose extracted structured characters (characters.json) as an inspectable Song artifact when present
    _plan_cp = (latest_plan.checkpoint or {}) if latest_plan and isinstance(latest_plan.checkpoint, dict) else {}
    _plan_chars = _plan_cp.get("characters") or (
        (_plan_cp.get("production_blueprint") or {}).get("characters")
        if isinstance(_plan_cp.get("production_blueprint"), dict)
        else None
    )
    if isinstance(_plan_chars, list) and _plan_chars:
        info(
            "song",
            uuid.uuid5(song.id, "characters-json"),
            f"Characters ({len(_plan_chars)} · characters.json)",
            "ready",
            {"characters": _plan_chars},
            f"/songs/{song.id}",
        )
    # Expose live 3-pass OpenAI pipeline step logs for Song Workflow -> Pipeline Logs tab
    _p_steps = _plan_cp.get("pipeline_steps")
    if isinstance(_p_steps, list) and _p_steps:
        _song_est_map = {
            "pass_discovery": 10,
            "pass0_blueprint": 12,
            "pass1_story": 90,
            "pass2_brief": 90,
        }
        _enriched_ps = []
        for _ps_i in _p_steps:
            _c_ps = dict(_ps_i) if isinstance(_ps_i, dict) else _ps_i
            if isinstance(_c_ps, dict):
                _sk = str(_c_ps.get("key") or "")
                if _sk in _song_est_map:
                    _c_ps["estimated_max_seconds"] = _song_est_map[_sk]
                if latest_plan and latest_plan.status == "failed" and _c_ps.get("status") == "running":
                    _c_ps["status"] = "failed"
                    if latest_plan.error and not _c_ps.get("error"):
                        _c_ps["error"] = str(latest_plan.error)[:400]
            _enriched_ps.append(_c_ps)
        stages["song"]["pipeline_steps"] = _enriched_ps
    elif latest_plan:
        _fallback_steps = []
        if isinstance(_plan_cp.get("production_blueprint"), dict):
            _fallback_steps.append(
                {
                    "step": 1,
                    "key": "pass0_blueprint",
                    "label": "Step 1 / 3 · Art Director & Prompt Enrichment (Call 0)",
                    "status": "completed",
                    "summary": str(_plan_cp["production_blueprint"].get("enriched_story_prompt") or _plan_cp["production_blueprint"].get("visual_style_identity") or "")[:240],
                    "output": _plan_cp["production_blueprint"],
                }
            )
        if isinstance(latest_plan.generated, dict) and latest_plan.generated:
            _fallback_steps.append(
                {
                    "step": len(_fallback_steps) + 1,
                    "key": "pass2_brief",
                    "label": "Master Script & Shot-by-Shot Brief",
                    "status": "completed" if latest_plan.status in {"ready", "started"} else latest_plan.status,
                    "summary": f"{latest_plan.generated.get('suggested_title', '')} · {len(latest_plan.generated.get('choreography_plan') or [])} shots",
                    "output": latest_plan.generated,
                    "error": latest_plan.error or "",
                }
            )
        elif latest_plan.status in {"failed", "running", "queued"}:
            _fallback_steps.append(
                {
                    "step": 1,
                    "key": "brief_generate",
                    "label": "Master Script & Shot-by-Shot Brief",
                    "status": latest_plan.status,
                    "summary": latest_plan.error or "Generating…",
                    "output": None,
                    "error": latest_plan.error or "",
                }
            )
        if _fallback_steps:
            stages["song"]["pipeline_steps"] = _fallback_steps
    linked_docs = [p.lyrics_document_id for p in plans if p.lyrics_document_id]
    lyrics_ids = {v.lyrics_version_id for v in versions if v.lyrics_version_id}
    lyrics_ids.update(
        db.scalars(
            select(LyricsVersion.id).where(
                LyricsVersion.document_id.in_(linked_docs), LyricsVersion.workspace_id == access.workspace_id
            )
        )
    )
    for row in requests:
        lyric = row.payload.get("lyrics_version_id")
        if lyric:
            try:
                lyrics_ids.add(uuid.UUID(lyric))
            except ValueError:
                pass
        _mg_done_states = {"completed", "ready", "failed", "needs_reconciliation", "error"}
        _mg_dur = None
        _mg_fin = None
        if row.status in _mg_done_states and row.created_at and getattr(row, "updated_at", None):
            _mg_fin = row.updated_at.isoformat()
            _mg_dur = round(max(0.0, (row.updated_at - row.created_at).total_seconds()), 1)
        mg_rec = info(
            "audio",
            row.id,
            f"{row.provider['platform']} generation request",
            row.status,
            {
                "provider": row.provider,
                "provider_job_id": row.provider_job_id,
                "brief": row.payload.get("prompt", ""),
                "style": row.payload.get("style", ""),
                "cinematic_direction": row.payload.get("cinematic_direction"),
                "error": row.error,
                "step_started_at": row.created_at.isoformat() if row.created_at else None,
                "step_finished_at": _mg_fin,
                "step_duration_seconds": _mg_dur,
                "estimated_max_seconds": 120,
                "step_model": f"{row.provider.get('platform', 'musicapi')}/{row.provider.get('model', 'suno')}",
            },
            f"/songs/{song.id}",
        )
        if (
            row.status == "needs_reconciliation"
            and row.provider_job_id
            and row.provider.get("platform") == "musicapi"
        ):
            mg_rec["retry_url"] = f"/music-generation/{row.id}/resume"
            mg_rec["retry_body"] = {}
    # For Suno Music Videos & Concerts ONLY (never Documentaries/Short Films/Webseries):
    # Surface Audio-Directed Shot Plan (Layer 3) right inside the Music / MP3 stage so the user
    # sees exact shot/camera count, real MP3 duration, and EDL cuts BEFORE moving to Images!
    _lp_aud = plans[0] if plans else None
    if _lp_aud is not None:
        _sel_aud = _lp_aud.selection or {}
        _pf_aud = str(_sel_aud.get("production_format") or "").strip().lower()
        _fc_aud = str(_sel_aud.get("format_category") or "").strip().lower()
        _is_suno_mv_wf = (
            not _pf_aud.startswith(("doc_", "tour_", "movie_", "webseries_", "story_"))
            and _fc_aud not in {"documentary", "movies", "webseries", "storytelling"}
        )
        _has_any_mp3 = any(v.asset_id for v in versions)
        if _is_suno_mv_wf and _has_any_mp3:
            _cp_aud = _lp_aud.checkpoint or {}
            _l3_aud = _cp_aud.get("audio_directed_layer3") if isinstance(_cp_aud, dict) else None
            _active_v_aud = next((v for v in versions if v.status == "approved" and v.asset_id), None) or next(
                (v for v in versions if v.asset_id), None
            )
            _l3_shots_aud = (_l3_aud.get("shots") if isinstance(_l3_aud, dict) else None) or []
            _l3_edl_aud = (_l3_aud.get("edl") if isinstance(_l3_aud, dict) else None) or []
            _l3_mode_aud = str(
                (_l3_aud.get("mode") if isinstance(_l3_aud, dict) else None)
                or (_sel_aud.get("concert_edit_mode") if _pf_aud == "concert" else "standard_audio_synced")
                or "standard_audio_synced"
            )
            _l3_asset_id = str(_l3_aud.get("audio_asset_id") or "") if isinstance(_l3_aud, dict) else ""
            _is_stale_l3 = bool(
                _l3_shots_aud and _active_v_aud and _l3_asset_id and _l3_asset_id != str(_active_v_aud.asset_id)
            )
            _cam_counts: dict[str, int] = {}
            for _sh_a in _l3_shots_aud:
                if isinstance(_sh_a, dict):
                    _ct_a = str(_sh_a.get("camera_type") or "shot")
                    _cam_counts[_ct_a] = _cam_counts.get(_ct_a, 0) + 1
            _l3_status = "completed" if (_l3_shots_aud and not _is_stale_l3) else "pending"
            _l3_dur_s = _l3_aud.get("duration_seconds") if isinstance(_l3_aud, dict) else None
            _l3_est_s = (_l3_aud.get("estimated_max_seconds") if isinstance(_l3_aud, dict) else None) or 25
            _l3_mod = (_l3_aud.get("model") if isinstance(_l3_aud, dict) else None) or "gemini-3.5-flash-lite"
            info(
                "audio",
                uuid.uuid5(song.id, "audio-directed-layer3"),
                (
                    f"Audio-Directed Shot Plan (Layer 3 · {'Multi-Cam Broadcast' if _l3_mode_aud == 'multicam_broadcast' else 'Audio-Synced'})"
                ),
                _l3_status,
                {
                    "kind": "audio_director_plan",
                    "mode": _l3_mode_aud,
                    "actual_duration_sec": (_l3_aud.get("actual_duration_sec") if isinstance(_l3_aud, dict) else None),
                    "shot_count": len(_l3_shots_aud),
                    "edl_cut_count": len(_l3_edl_aud),
                    "camera_breakdown": _cam_counts,
                    "cost_estimate": {
                        "master_images_count": len(_l3_shots_aud),
                        "master_images_est_usd": round(len(_l3_shots_aud) * 0.04, 2),
                        "master_omni_clips_count": len(_l3_shots_aud),
                        "master_omni_clips_est_usd": round(
                            sum(float((_sh_c.get("clip_duration_seconds") or _sh_c.get("duration_sec") or 5.0)) for _sh_c in _l3_shots_aud if isinstance(_sh_c, dict)) * 0.07,
                            2,
                        ),
                        "local_choreography_cuts_count": len(_l3_edl_aud),
                        "local_choreography_est_usd": 0.0,
                        "kling_lipsync_cuts_count": sum(
                            1 for _ec in _l3_edl_aud if isinstance(_ec, dict) and (_ec.get("needs_lipsync") or _ec.get("camera_type") == "vocal_closeup")
                        ),
                        "kling_lipsync_est_usd": round(
                            sum(
                                1 for _ec in _l3_edl_aud if isinstance(_ec, dict) and (_ec.get("needs_lipsync") or _ec.get("camera_type") == "vocal_closeup")
                            ) * 0.014,
                            3,
                        ),
                    },
                    "is_stale": _is_stale_l3,
                    "step_duration_seconds": _l3_dur_s,
                    "estimated_max_seconds": _l3_est_s,
                    "step_model": _l3_mod,
                    "shots": [
                        {
                            "index": int(_sh_a.get("index", _i_a)),
                            "camera_id": _sh_a.get("camera_id"),
                            "camera_type": _sh_a.get("camera_type") or "shot",
                            "duration_sec": _sh_a.get("duration_sec") or _sh_a.get("clip_duration_seconds"),
                            "clip_duration_seconds": _sh_a.get("clip_duration_seconds"),
                            "dominant_instrument": _sh_a.get("dominant_instrument") or "",
                            "sung_lyrics": _sh_a.get("sung_lyrics") or "",
                            "image_prompt": _sh_a.get("image_prompt") or "",
                        }
                        for _i_a, _sh_a in enumerate(_l3_shots_aud)
                        if isinstance(_sh_a, dict)
                    ],
                    "edl": _l3_edl_aud[:40],
                },
                f"/songs/{song.id}",
            )
    for lyrics in db.scalars(
        select(LyricsVersion).where(
            LyricsVersion.id.in_(lyrics_ids), LyricsVersion.workspace_id == access.workspace_id
        )
    ):
        info(
            "song",
            lyrics.id,
            f"Lyrics · version {lyrics.version}",
            lyrics.status,
            lyrics.content,
            f"/lyrics/{lyrics.document_id}",
        )
    from musicstudio.models import Job as _WfJob

    tts_jobs = list(
        db.scalars(
            select(_WfJob)
            .where(
                _WfJob.workspace_id == access.workspace_id,
                _WfJob.kind == "story_narration",
            )
            .order_by(_WfJob.created_at.desc())
            .limit(20)
        )
    )
    for tj in tts_jobs:
        if str((tj.payload or {}).get("song_id")) == str(song.id):
            _tj_ok = tj.status == "succeeded"
            _tj_err = tj.status in {"failed", "error", "cancelled"}
            _tj_done = _tj_ok or _tj_err
            _tj_dur = (
                round(max(0.0, (tj.updated_at - tj.created_at).total_seconds()), 1)
                if _tj_done and tj.created_at and tj.updated_at
                else None
            )
            if not _tj_ok:
                info(
                    "tts",
                    tj.id,
                    "Azure Neural TTS Narration + BGM",
                    tj.status,
                    {
                        "voice_gender": (tj.payload or {}).get("voice_gender"),
                        "error": tj.error,
                        "step_started_at": tj.created_at.isoformat() if tj.created_at else None,
                        "step_finished_at": tj.updated_at.isoformat() if _tj_done and tj.updated_at else None,
                        "step_duration_seconds": _tj_dur,
                        "estimated_max_seconds": 120,
                        "step_model": "edge-tts",
                    },
                )
            _tts_steps = stages["tts"].setdefault("pipeline_steps", [])
            _tts_steps.append(
                {
                    "step": len(_tts_steps) + 1,
                    "key": f"tts_narration_{tj.id}",
                    "artifact_id": str(tj.id),
                    "label": f"Azure Neural TTS Narration + BGM (Run #{len(_tts_steps) + 1})",
                    "status": "completed" if _tj_ok else ("failed" if _tj_err else ("running" if tj.status == "running" else "pending")),
                    "started_at": tj.created_at.isoformat() if tj.created_at else None,
                    "finished_at": tj.updated_at.isoformat() if _tj_done and tj.updated_at else None,
                    "duration_seconds": _tj_dur,
                    "estimated_max_seconds": 120,
                    "model": "edge-tts",
                    "summary": (
                        f"Synthesized chapter-by-chapter Neural voiceover ({(tj.payload or {}).get('voice_gender') or 'male'}) + auto-ducked BGM."
                        if _tj_ok
                        else f"Synthesizing chapter-by-chapter Neural voiceover ({(tj.payload or {}).get('voice_gender') or 'male'}) + auto-ducked BGM..."
                    ),
                    "error": tj.error,
                }
            )
    for version in versions:
        is_tts_ver = (version.source == "story_narration_tts") or (version.filename == "story-narration-tts.mp3")
        target_stage = "tts" if is_tts_ver else "audio"
        if version.status in {"draft", "approved"} and version.asset_id:
            provider = (
                "Azure Neural TTS + BGM ($0)"
                if is_tts_ver
                else ("MusicAPI / Suno" if version.source == "musicapi" else version.source)
            )
            if asset(
                target_stage,
                version.asset_id,
                f"{version.role.title()} v{version.version} · {provider}",
                version.status,
                {"filename": version.filename, "version": version.version, "version_id": str(version.id), "provider": provider},
            ):
                stages[target_stage]["complete"] = True
        elif version.status not in {"rejected"}:
            info(
                target_stage,
                version.id,
                f"{'TTS Narration' if is_tts_ver else 'Audio'} v{version.version}",
                version.status,
                {"filename": version.filename},
                f"/songs/{song.id}",
            )
    for row in db.scalars(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    ):
        pictures = list(
            db.scalars(
                select(SongVideoImage)
                .where(
                    SongVideoImage.song_video_id == row.id, SongVideoImage.workspace_id == access.workspace_id
                )
                .order_by(SongVideoImage.position)
            )
        )
        ready_images = 0
        _cp_row = row.checkpoint if isinstance(row.checkpoint, dict) else {}
        _prev_img_dt = None
        if _cp_row.get("images_started_at"):
            try:
                _prev_img_dt = datetime.fromisoformat(str(_cp_row["images_started_at"]).replace("Z", "+00:00"))
            except Exception:
                _prev_img_dt = None
        if _prev_img_dt is None:
            _prev_img_dt = row.created_at
        for picture in pictures:
            _pic_asset = db.get(Asset, picture.asset_id) if picture.asset_id else None
            _pic_dur = None
            if _pic_asset and _pic_asset.created_at and _prev_img_dt:
                _pic_dur = round(max(0.0, (_pic_asset.created_at - _prev_img_dt).total_seconds()), 1)
                _prev_img_dt = _pic_asset.created_at
            _tl_pic = (row.payload.get("timeline") or [])[picture.position] if picture.position < len(row.payload.get("timeline") or []) else {}
            _scene_lbl = str(
                (_tl_pic.get("chapter_label") or "").strip()
                or (_tl_pic.get("shot_type") or "").strip()
                or (_tl_pic.get("pacing_zone") or "").replace("_", " ").title()
                or f"Scene {picture.position + 1}"
            )
            _prompts_list_wf = row.payload.get("prompts") or []
            _l3_ci_wf = (_plan_cp.get("concert_instrument_timeline") if isinstance(_plan_cp, dict) else None) or []
            _pic_prompt = (
                _prompts_list_wf[picture.position]
                if picture.position < len(_prompts_list_wf)
                else (
                    str(_l3_ci_wf[picture.position].get("image_prompt") or "")
                    if (picture.position < len(_l3_ci_wf) and isinstance(_l3_ci_wf[picture.position], dict))
                    else ""
                )
            )
            _eff_img_cnt_wf = max(int(row.payload["options"]["image_count"]), len(pictures), len(_l3_ci_wf) if _l3_ci_wf else 0)
            ready_images += bool(
                asset(
                    "images",
                    picture.asset_id,
                    f"Image {picture.position + 1} · {row.payload['options'].get('image_style', 'realistic')}",
                    "generated",
                    {
                        "song_video_id": str(row.id),
                        "image_number": picture.position + 1,
                        "image_count": _eff_img_cnt_wf,
                        "scene_label": _scene_lbl,
                        "pacing_zone": str(_tl_pic.get("pacing_zone") or ""),
                        "mood": row.payload["options"]["mood"],
                        "prompt": _pic_prompt,
                        "seconds_on_screen": row.payload["seconds_per_image"],
                        "step_duration_seconds": _pic_dur,
                        "estimated_max_seconds": 25,
                        "step_model": str(
                            ((_cp_row.get("image_model_overrides") or {}).get(str(picture.position)))
                            or row.payload["options"].get("spiritual_image_engine")
                            or row.payload["options"].get("image_model")
                            or "gemini"
                        ),
                        "actual_model": str(
                            ((_cp_row.get("image_model_overrides") or {}).get(str(picture.position)))
                            or row.payload["options"].get("spiritual_image_engine")
                            or row.payload["options"].get("image_model")
                            or "gemini"
                        ),
                        "qa": (
                            (_cp_row.get("image_qa") or {}).get(str(picture.position))
                            if isinstance((_cp_row.get("image_qa") or {}).get(str(picture.position)), dict)
                            else None
                        ),
                    },
                    delete_url=f"/song-videos/{row.id}/images/{picture.position}",
                )
            )
        if ready_images >= row.payload["options"]["image_count"]:
            stages["images"]["complete"] = True
        clips = list(
            db.scalars(
                select(SongVideoClip)
                .where(SongVideoClip.song_video_id == row.id, SongVideoClip.workspace_id == access.workspace_id)
                .order_by(SongVideoClip.position)
            )
        )
        timeline_list = row.payload.get("timeline", [])
        ls_positions = sorted(
            {i for i, s in enumerate(timeline_list) if isinstance(s, dict) and s.get("lip_sync")}
            | {int(p) for p in ((row.motion or {}).get("lip_sync_positions") or [])}
        )
        ls_set = set(ls_positions)
        ls_done_map = (row.checkpoint or {}).get("lipsync_done") or {}
        ls_in_flight = set((row.checkpoint or {}).get("lipsync_tasks", {}).keys())
        ready_clips = 0
        ready_ls_clips = 0
        clip_by_pos = {c.position: c for c in clips}
        clip_qa_map = (row.checkpoint or {}).get("clip_qa") if isinstance((row.checkpoint or {}).get("clip_qa"), dict) else {}
        _prev_clip_dt = None
        if _cp_row.get("clips_started_at"):
            try:
                _prev_clip_dt = datetime.fromisoformat(str(_cp_row["clips_started_at"]).replace("Z", "+00:00"))
            except Exception:
                _prev_clip_dt = None
        if _prev_clip_dt is None:
            _prev_clip_dt = _prev_img_dt or row.created_at
        for clip in clips:
            shot_data = timeline_list[clip.position] if clip.position < len(timeline_list) else {}
            is_ls = clip.position in ls_set
            is_ls_done = str(clip.position) in ls_done_map
            actual_clip_model = ((row.checkpoint or {}).get("clip_models") or {}).get(str(clip.position)) or shot_data.get("fal_model")
            drone_tag = " · Local Drone ($0)" if actual_clip_model == "local-perspective-drone" else ""
            ls_tag = (" · Lip-synced" if is_ls_done else (" · Lip-sync planned" if is_ls else "")) + drone_tag
            qa_info = clip_qa_map.get(str(clip.position)) if isinstance(clip_qa_map.get(str(clip.position)), dict) else None
            _clip_asset = db.get(Asset, clip.asset_id) if clip.asset_id else None
            _clip_dur = None
            if _clip_asset and _clip_asset.created_at and _prev_clip_dt:
                _clip_dur = round(max(0.0, (_clip_asset.created_at - _prev_clip_dt).total_seconds()), 1)
                _prev_clip_dt = _clip_asset.created_at
            _clip_est_max = 10 if actual_clip_model in {"local-perspective-drone", "reverse"} else 180
            added = bool(
                asset(
                    "video",
                    clip.asset_id,
                    f"Motion shot {clip.position + 1}{ls_tag}",
                    "generated",
                    {
                        "song_video_id": str(row.id),
                        "shot": shot_data,
                        "lip_sync": is_ls,
                        "actual_model": actual_clip_model or "",
                        "qa": qa_info,
                        "step_duration_seconds": _clip_dur,
                        "estimated_max_seconds": _clip_est_max,
                        "step_model": actual_clip_model or "",
                    },
                    delete_url=f"/song-videos/{row.id}/clips/{clip.position}",
                )
            )
            ready_clips += added
            if is_ls and is_ls_done:
                ready_ls_clips += bool(
                    asset(
                        "lipsync",
                        uuid.UUID(ls_done_map[str(clip.position)]),
                        f"Lip-synced shot {clip.position + 1}",
                        "generated",
                        {
                            "song_video_id": str(row.id),
                            "model": "fal-ai/sync-lipsync/v2",
                            "shot": shot_data,
                            "estimated_max_seconds": 120,
                            "step_model": "fal-ai/sync-lipsync/v2",
                        },
                        delete_url=f"/song-videos/{row.id}/clips/{clip.position}",
                    )
                )
        # Expose live 2-step Post-Processing Pipeline Logs: Step 1 (Local Camera Choreography $0) + Step 2 (Kling LipSync)
        _pp_steps_wf = (row.checkpoint or {}).get("post_processing_steps")
        if isinstance(_pp_steps_wf, list) and _pp_steps_wf:
            stages["lipsync"]["pipeline_steps"] = _pp_steps_wf
        else:
            _choreo_log_wf = (row.checkpoint or {}).get("choreo_pipeline_log")
            if isinstance(_choreo_log_wf, dict):
                _cl_st = str(_choreo_log_wf.get("status") or "completed")
                _cl_tot = int(_choreo_log_wf.get("total_cuts") or 0)
                _cl_ls = int(_choreo_log_wf.get("lipsync_done") if _cl_st == "completed" else (_choreo_log_wf.get("lipsync_planned") or 0))
                _cl_ls_usd = round(_cl_ls * 0.014, 2)
                stages["lipsync"]["pipeline_steps"] = [
                    {
                        "step": 1,
                        "key": "camera_choreography",
                        "label": f"Local Camera Choreography ({_cl_tot} Broadcast Cuts · $0.00)",
                        "status": "completed" if _cl_st == "completed" else _cl_st,
                        "model": "FFmpeg 2560x1440 ($0.00)",
                        "started_at": _choreo_log_wf.get("started_at"),
                        "finished_at": _choreo_log_wf.get("finished_at"),
                        "duration_seconds": _choreo_log_wf.get("duration_seconds"),
                        "estimated_max_seconds": max(25, _cl_tot * 7),
                        "summary": str(_choreo_log_wf.get("detail") or f"Rendered {_cl_tot} local broadcast cuts ($0.00)."),
                        "error": "",
                    },
                    {
                        "step": 2,
                        "key": "kling_lipsync",
                        "label": f"Kling LipSync ({_cl_ls} Vocal Close-Ups · ~${_cl_ls_usd:.2f})",
                        "status": "completed" if (_cl_st == "completed" and _cl_ls > 0) else ("failed" if _cl_st == "completed" else "pending"),
                        "model": "fal-ai/kling-video/lipsync/audio-to-video",
                        "started_at": None,
                        "finished_at": _choreo_log_wf.get("finished_at"),
                        "duration_seconds": 0.0 if _cl_st == "completed" else None,
                        "estimated_max_seconds": max(20, max(1, _cl_ls) * 22),
                        "summary": f"Lip-synced {_cl_ls} vocal close-ups (~${_cl_ls_usd:.2f})." if _cl_ls > 0 else "Re-run Post-Processing to execute Kling LipSync.",
                        "error": "" if _cl_ls > 0 else ("0 vocal cuts lip-synced in prior run — click Re-run Post-Processing." if _cl_st == "completed" else ""),
                    },
                ]
        # Expose Post-Processing Choreographed Broadcast Cuts (Concerts) in the dedicated Post-Processing stage
        _choreo_cuts_wf = (row.checkpoint or {}).get("choreographed_cuts")
        if isinstance(_choreo_cuts_wf, list) and _choreo_cuts_wf:
            for _cc_wf in _choreo_cuts_wf:
                if not isinstance(_cc_wf, dict) or not _cc_wf.get("asset_id"):
                    continue
                try:
                    _cc_aid_wf = uuid.UUID(str(_cc_wf["asset_id"]))
                except Exception:
                    continue
                _cc_idx = int(_cc_wf.get("cut_index") or 0) + 1
                _cc_ls = " · Lip-Synced" if _cc_wf.get("lipsynced") else ""
                _cc_mv = str(_cc_wf.get("camera_move") or "cut").replace("_", " ")
                _cc_st = float(_cc_wf.get("start_sec") or 0.0)
                _cc_en = float(_cc_wf.get("end_sec") or 0.0)
                asset(
                    "lipsync",
                    _cc_aid_wf,
                    f"Broadcast Cut {_cc_idx} ({_cc_st:.1f}s–{_cc_en:.1f}s · {_cc_mv}{_cc_ls})",
                    "generated",
                    {
                        "song_video_id": str(row.id),
                        "is_choreographed_cut": True,
                        "cut_index": int(_cc_wf.get("cut_index") or 0),
                        "source_camera_index": int(_cc_wf.get("camera_index") or 0),
                        "camera_type": str(_cc_wf.get("camera_type") or ""),
                        "camera_move": str(_cc_wf.get("camera_move") or ""),
                        "act_grade": str(_cc_wf.get("act_grade") or ""),
                        "lip_sync": bool(_cc_wf.get("lipsynced")),
                        "lipsync_status": str(_cc_wf.get("lipsync_status") or ("done" if _cc_wf.get("lipsynced") else "")),
                        "musical_moment": str(_cc_wf.get("musical_moment") or ""),
                        "step_model": "Camera Choreography ($0)" + (" + Kling LipSync" if _cc_wf.get("lipsynced") else ""),
                    },
                    delete_url=f"/song-videos/{row.id}/choreo-cuts/{int(_cc_wf.get('cut_index') or 0)}",
                )
        clip_models_map = (row.checkpoint or {}).get("clip_models") or {}
        planned_shots_meta: list[dict] = []
        _l3_ci_vid_wf = (_plan_cp.get("concert_instrument_timeline") if isinstance(_plan_cp, dict) else None) or []
        _total_planned_shots = max(len(timeline_list), len(pictures))
        for pos_p in range(_total_planned_shots):
            sh_p = (
                timeline_list[pos_p]
                if (pos_p < len(timeline_list) and isinstance(timeline_list[pos_p], dict))
                else (
                    _l3_ci_vid_wf[pos_p]
                    if (pos_p < len(_l3_ci_vid_wf) and isinstance(_l3_ci_vid_wf[pos_p], dict))
                    else {}
                )
            )
            pm_model = str(clip_models_map.get(str(pos_p)) or sh_p.get("fal_model") or "fal-ai/kling-video/v2.5-turbo/pro/image-to-video")
            pm_dur = int(sh_p.get("clip_duration_seconds") or round(float(sh_p.get("duration_seconds") or sh_p.get("duration_sec") or 5.0)))
            planned_shots_meta.append(
                {
                    "position": pos_p,
                    "label": f"Motion shot {pos_p + 1}",
                    "fal_model": pm_model,
                    "duration_seconds": pm_dur,
                    "pacing_zone": str(sh_p.get("pacing_zone") or ""),
                    "motion_prompt": str(sh_p.get("motion_prompt") or sh_p.get("video_prompt") or "")[:240],
                    "chain_to_next": bool(
                        ((row.checkpoint or {}).get("clip_overrides") or {}).get(str(pos_p), {}).get("chain_to_next")
                        if isinstance(((row.checkpoint or {}).get("clip_overrides") or {}).get(str(pos_p)), dict)
                        and "chain_to_next" in ((row.checkpoint or {}).get("clip_overrides") or {}).get(str(pos_p), {})
                        else (row.checkpoint or {}).get("keyframe_chain_enabled")
                    ),
                    "generated": pos_p in clip_by_pos,
                }
            )
        if planned_shots_meta:
            stages["video"]["planned_shots"] = planned_shots_meta
        _mc_edl_plan_wf = (_plan_cp.get("multicam_broadcast_edl") if isinstance(_plan_cp, dict) else None) or []
        if isinstance(_mc_edl_plan_wf, list) and _mc_edl_plan_wf:
            stages["lipsync"]["label"] = "Post-Processing (Camera Cuts & Lip-Sync)"
            stages["lipsync"]["skipped"] = False
            stages["lipsync"]["planned_choreo_cuts"] = _mc_edl_plan_wf
        img_target = max(int(row.payload["options"]["image_count"]), len(pictures))
        is_motion = (row.payload["options"].get("video_type", "still") != "still") or bool(_cp_row.get("upgraded_to_motion"))
        if ready_images < img_target:
            img_rec = info(
                "images",
                row.id,
                f"Artwork plan · {ready_images}/{img_target} images",
                row.status,
                {
                    "options": row.payload["options"],
                    "error": row.error,
                    "step_started_at": _cp_row.get("images_started_at") or (row.created_at.isoformat() if row.created_at else None),
                    "estimated_max_seconds": max(25, (img_target - ready_images) * 20),
                    "step_model": str(row.payload["options"].get("image_model") or "fal-ai/flux-2"),
                },
                f"/songs/{song.id}",
            )
            if row.status in {"failed", "needs_reconciliation", "reconciled"}:
                img_rec["retry_url"] = f"/song-videos/{row.id}/resume"
                img_rec["retry_body"] = {}
            elif row.status == "proposed":
                img_rec["retry_url"] = f"/song-videos/{row.id}/approve"
                img_rec["retry_body"] = {
                    "acknowledge_paid_operation": True,
                    "acknowledge_external_transfer": True,
                    "rights_reviewed": True,
                }
        else:
            if is_motion and (ready_clips >= img_target):
                stages["video"]["complete"] = True
            elif is_motion:
                vid_rec = info(
                    "video",
                    row.id,
                    f"Motion clips · {ready_clips}/{img_target} clips",
                    row.status,
                    {
                        "error": row.error,
                        "clips_ready": f"{ready_clips}/{img_target}",
                        "lip_sync_shots": [p + 1 for p in ls_positions],
                        "duration_seconds": row.payload["duration_seconds"],
                        "step_started_at": _cp_row.get("clips_started_at") or (_prev_clip_dt.isoformat() if _prev_clip_dt else None),
                        "estimated_max_seconds": max(30, (img_target - ready_clips) * 90),
                    },
                    f"/songs/{song.id}",
                )
                if row.status in {"failed", "needs_reconciliation", "reconciled"}:
                    vid_rec["retry_url"] = f"/song-videos/{row.id}/resume"
                    vid_rec["retry_body"] = {}

            _has_concert_pp = bool(stages["lipsync"].get("planned_choreo_cuts"))
            _pp_running_now = isinstance(_pp_steps_wf, list) and any(
                isinstance(_ps, dict) and str(_ps.get("status") or "").lower() == "running"
                for _ps in _pp_steps_wf
            )
            _pp_cuts_saved = (row.checkpoint or {}).get("choreographed_cuts")
            _pp_cuts_n = len(_pp_cuts_saved) if isinstance(_pp_cuts_saved, list) else 0
            _pp_planned_n = len(stages["lipsync"].get("planned_choreo_cuts") or [])
            _pp_cuts_done = (not _pp_running_now) and _pp_cuts_n >= max(4, _pp_planned_n)
            if _has_concert_pp:
                if _pp_running_now:
                    stages["lipsync"]["status"] = "running"
                    stages["lipsync"]["complete"] = False
                elif _pp_cuts_done:
                    stages["lipsync"]["complete"] = True
            elif not ls_positions:
                if stages["video"]["complete"]:
                    stages["lipsync"]["complete"] = True
            elif ready_ls_clips >= len(ls_positions) and not ls_in_flight:
                stages["lipsync"]["complete"] = True
            else:
                ls_status = (
                    "running"
                    if ls_in_flight
                    else row.status
                    if row.status in {"failed", "needs_reconciliation", "reconciled"}
                    else "pending"
                    if row.status in {"approved", "generating"}
                    else "not_started"
                )
                ls_rec = info(
                    "lipsync",
                    uuid.uuid5(row.id, "lipsync-plan"),
                    f"Close-up lip-sync · {ready_ls_clips}/{len(ls_positions)} shots",
                    ls_status,
                    {
                        "model": "fal-ai/sync-lipsync/v2",
                        "lip_sync_shots": [p + 1 for p in ls_positions],
                        "ready_shots": ready_ls_clips,
                        "in_progress_shots": [int(p) + 1 for p in ls_in_flight],
                        "error": row.error if row.status in {"failed", "needs_reconciliation"} else None,
                        "step_started_at": _cp_row.get("lipsync_started_at"),
                        "estimated_max_seconds": max(60, max(1, len(ls_positions) - ready_ls_clips) * 90),
                        "step_model": "fal-ai/sync-lipsync/v2",
                    },
                    f"/songs/{song.id}",
                )
                if row.status in {"failed", "needs_reconciliation", "reconciled"}:
                    ls_rec["retry_url"] = f"/song-videos/{row.id}/resume"
                    ls_rec["retry_body"] = {}

            # Always list ALL previously rendered 4K Master versions for this production (newest first),
            # even while a clip is being regenerated or a new 4K render is in progress.
            rendered_4k_assets = list(
                db.scalars(
                    select(Asset)
                    .where(
                        Asset.workspace_id == access.workspace_id,
                        Asset.source == "song-video-render",
                        Asset.logical_key.like(f"workspaces/{row.workspace_id}/song-videos/{row.id}/video%"),
                    )
                    .order_by(Asset.created_at.desc())
                )
            )
            if row.video_asset_id and all(a.id != row.video_asset_id for a in rendered_4k_assets):
                cur_4k = db.get(Asset, row.video_asset_id)
                if cur_4k:
                    rendered_4k_assets.insert(0, cur_4k)

            asm_steps = (row.checkpoint or {}).get("assemble_steps") if isinstance((row.checkpoint or {}).get("assemble_steps"), list) else []
            if asm_steps and stages["video"]["complete"]:
                _asm_est_map = {
                    "beat_sync": 8,
                    "clip_prep": 45,
                    "ai_foley": 25,
                    "stitch_4k": 240,
                    "wgm_intro": 25,
                    "save_master": 8,
                }
                _asm_pipeline_steps: list[dict[str, Any]] = []
                _now_utc = datetime.now(timezone.utc)
                for st_idx, st_item in enumerate(asm_steps):
                    if not isinstance(st_item, dict):
                        continue
                    st_key = str(st_item.get("key") or f"step-{st_idx}")
                    st_status_raw = str(st_item.get("status") or "pending").lower()
                    st_status = (
                        "completed" if st_status_raw == "completed"
                        else ("failed" if row.status in {"failed", "needs_reconciliation"} and st_status_raw == "running" else st_status_raw)
                    )
                    # Compute exact total/elapsed seconds for each step
                    dur_s: float | None = None
                    try:
                        s_at = st_item.get("started_at")
                        f_at = st_item.get("finished_at")
                        if s_at:
                            t0 = datetime.fromisoformat(str(s_at).replace("Z", "+00:00"))
                            t1 = datetime.fromisoformat(str(f_at).replace("Z", "+00:00")) if f_at else (_now_utc if st_status == "running" else t0)
                            dur_s = round(max(0.0, (t1 - t0).total_seconds()), 1)
                    except Exception:
                        dur_s = None
                    extra_d = st_item.get("extra") if isinstance(st_item.get("extra"), dict) else {}
                    detail_txt = str(st_item.get("detail") or "")
                    # Derive clear Cache vs Rebuilding tag
                    if st_key == "clip_prep":
                        ch = int(extra_d.get("cache_hits") or 0)
                        tc = int(extra_d.get("total_clips") or 0)
                        if tc > 0 and ch >= tc:
                            cache_tag = f"Cached ({ch}/{tc})"
                        elif ch > 0:
                            cache_tag = f"Partial cache ({ch}/{tc} cached · {tc - ch} rebuilt)"
                        elif st_status == "pending":
                            cache_tag = "Pending"
                        else:
                            cache_tag = "Building fresh"
                    elif st_key == "ai_foley":
                        cache_tag = "Cached/MMAudio" if st_status != "pending" else "Pending"
                    elif st_key in {"stitch_4k", "wgm_intro"}:
                        cache_tag = "Rebuilding" if st_status != "pending" else "Pending"
                    else:
                        cache_tag = "Computed" if st_status != "pending" else "Pending"
                    est_max_s = _asm_est_map.get(st_key)
                    model_badge = cache_tag
                    _asm_pipeline_steps.append(
                        {
                            "step": st_idx + 1,
                            "key": st_key,
                            "label": str(st_item.get("title") or st_key),
                            "status": st_status,
                            "model": model_badge,
                            "started_at": st_item.get("started_at"),
                            "finished_at": st_item.get("finished_at"),
                            "duration_seconds": dur_s,
                            "estimated_max_seconds": est_max_s,
                            "summary": detail_txt,
                            "error": row.error if st_status == "failed" else None,
                            "output": {
                                "step": st_key,
                                "cache_status": cache_tag,
                                "estimated_max_seconds": est_max_s,
                                "elapsed_seconds": dur_s,
                                "detail": detail_txt,
                                **extra_d,
                            },
                        }
                    )
                    st_art_status = (
                        "ready" if st_status == "completed"
                        else ("not_started" if (st_status == "pending" and row.status in {"failed", "needs_reconciliation", "reconciled", "ready"}) else st_status)
                    )
                    step_rec = info(
                        "assemble",
                        f"{row.id}-asm-{st_key}",
                        str(st_item.get("title") or st_key),
                        st_art_status,
                        {
                            "step": st_key,
                            "cache_status": cache_tag,
                            "estimated_max_seconds": est_max_s,
                            "elapsed_seconds": dur_s,
                            "status_detail": detail_txt,
                            **extra_d,
                        },
                        f"/songs/{song.id}",
                    )
                    if st_status == "failed":
                        step_rec["retry_url"] = f"/song-videos/{row.id}/resume"
                        step_rec["retry_body"] = {}
                stages["assemble"]["pipeline_steps"] = _asm_pipeline_steps
            elif row.status != "ready" and stages["video"]["complete"]:
                asm_rec = info(
                    "assemble",
                    row.id,
                    "4K Master Assembly (upscale, transitions, stitching, WGM intro)",
                    row.status,
                    {
                        "resolution": "4K (3840x2160)",
                        "upscaling": "FFmpeg Lanczos + unsharp sharpening",
                        "transitions": "Cinematic crossfade (xfade) + clip stitching",
                        "intro": "WGM Studios 3.5s animated 4K intro",
                        "audio_sync": "320 kbps AAC master audio",
                        "clips_ready": f"{ready_clips}/{img_target}",
                        "duration_seconds": row.payload["duration_seconds"],
                        "error": row.error,
                    },
                    f"/songs/{song.id}",
                )
                if row.status in {"failed", "needs_reconciliation", "reconciled"}:
                    asm_rec["retry_url"] = f"/song-videos/{row.id}/resume"
                    asm_rec["retry_body"] = {}

            total_4k_versions = len(rendered_4k_assets)
            for idx_4k, a4k in enumerate(rendered_4k_assets):
                ver_num = total_4k_versions - idx_4k
                ver_tag = f"v{ver_num} (Latest)" if idx_4k == 0 else f"v{ver_num}"
                ts_label = a4k.created_at.strftime("%b %d %H:%M") if a4k.created_at else ""
                added_4k = asset(
                    "assemble",
                    a4k.id,
                    f"4K Master {ver_tag}" + (f" · {ts_label}" if ts_label else ""),
                    "ready",
                    {
                        "version": ver_num,
                        "is_latest": idx_4k == 0,
                        "created_at": a4k.created_at.isoformat() if a4k.created_at else None,
                        "resolution": "4K (3840x2160)",
                        "upscaling": "FFmpeg Lanczos + unsharp sharpening",
                        "transitions": "Cinematic crossfade (xfade) + clip stitching",
                        "intro": "WGM Studios 3.5s animated 4K intro",
                        "audio_sync": "320 kbps AAC master audio",
                        "duration_seconds": row.payload["duration_seconds"],
                        "image_count": len(pictures),
                        "clip_count": len(clips),
                        "song_video_id": str(row.id),
                        "vfx": row.payload.get("vfx"),
                    },
                    delete_url=f"/song-videos/{row.id}/renders/{a4k.id}",
                )
                if added_4k and row.status == "ready" and idx_4k == 0:
                    stages["assemble"]["complete"] = True
            # Surface Director's Rough Cut (720p Preview) & 9:16 Vertical Trailer (Shorts/Reels) if generated
            _rc_aid = (row.checkpoint or {}).get("rough_cut_asset_id")
            if _rc_aid:
                try:
                    asset(
                        "assemble",
                        uuid.UUID(str(_rc_aid)),
                        "Director's Rough Cut Preview (720p · Fast Proxy)",
                        "ready",
                        {"resolution": "720p (1280x720)", "kind": "rough_cut_preview", "song_video_id": str(row.id)},
                        delete_url=f"/song-videos/{row.id}/renders/{_rc_aid}",
                    )
                except Exception:
                    pass
            _vt_aid = (row.checkpoint or {}).get("vertical_trailer_asset_id")
            if _vt_aid:
                try:
                    asset(
                        "assemble",
                        uuid.UUID(str(_vt_aid)),
                        "9:16 Vertical Trailer (Shorts / Reels · 1080x1920)",
                        "ready",
                        {"resolution": "1080x1920 (9:16 Vertical)", "kind": "vertical_trailer", "song_video_id": str(row.id)},
                        delete_url=f"/song-videos/{row.id}/renders/{_vt_aid}",
                    )
                except Exception:
                    pass
            _srt_aid = (row.checkpoint or {}).get("subtitles_asset_id")
            if _srt_aid:
                try:
                    asset(
                        "assemble",
                        uuid.UUID(str(_srt_aid)),
                        "Cinema Subtitles (.srt · YouTube CC Ready)",
                        "ready",
                        {"kind": "subtitles_srt", "song_video_id": str(row.id)},
                    )
                except Exception:
                    pass
            _lang_eds_asm = (row.checkpoint or {}).get("language_editions") or {}
            if isinstance(_lang_eds_asm, dict):
                for _lc_a, _ed_a in _lang_eds_asm.items():
                    if isinstance(_ed_a, dict) and _ed_a.get("asset_id"):
                        try:
                            _ed_lbl = str(_ed_a.get("label") or _lc_a.upper())
                            _ov_tag = " · Localized Cards" if _ed_a.get("localize_overlays") else " · Fast 4K Audio-Swap"
                            asset(
                                "assemble",
                                uuid.UUID(str(_ed_a["asset_id"])),
                                f"4K Master · {_ed_lbl} Edition{_ov_tag}",
                                "ready",
                                {
                                    "kind": f"lang_{_lc_a}",
                                    "language": _lc_a,
                                    "youtube_title": _ed_a.get("youtube_title") or "",
                                    "song_video_id": str(row.id),
                                },
                                delete_url=f"/song-videos/{row.id}/renders/{_ed_a['asset_id']}",
                            )
                        except Exception:
                            pass
            ext_meta = (row.checkpoint or {}).get("extended_broadcast") or {}
            if ext_meta:
                ext_aid = ext_meta.get("asset_id")
                ext_mins = ext_meta.get("target_minutes") or 15
                ext_label = f"{ext_mins // 60}h" if ext_mins >= 60 and ext_mins % 60 == 0 else f"{ext_mins} min"
                if ext_aid and asset(
                    "extended",
                    uuid.UUID(str(ext_aid)),
                    f"{row.title} · Extended Broadcast ({ext_label} · 4K Seamless Loop)",
                    "ready",
                    {
                        "resolution": "4K (3840x2160)",
                        "target_minutes": ext_mins,
                        "duration_seconds": ext_meta.get("duration_seconds"),
                        "repeats": ext_meta.get("repeats"),
                        "transition": f"{ext_meta.get('transition_seconds', 2.5)}s seamless video+audio crossfade",
                        "intro": "WGM Studios intro played once at opening",
                        "song_video_id": str(row.id),
                        "step_started_at": ext_meta.get("started_at"),
                        "step_finished_at": ext_meta.get("finished_at"),
                        "estimated_max_seconds": max(60, int(ext_mins) * 4),
                        "step_model": "ffmpeg-4k-loop",
                    },
                    delete_url=f"/song-videos/{row.id}/renders/{ext_aid}",
                ):
                    stages["extended"]["complete"] = True
                else:
                    info(
                        "extended",
                        ext_meta.get("job_id") or row.id,
                        f"Extended Broadcast ({ext_label} · 2.5s seamless transition)",
                        ext_meta.get("status") or "queued",
                        {
                            "target_minutes": ext_mins,
                            "error": ext_meta.get("error"),
                            "song_video_id": str(row.id),
                            "step_started_at": ext_meta.get("started_at"),
                            "step_finished_at": ext_meta.get("finished_at"),
                            "estimated_max_seconds": max(60, int(ext_mins) * 4),
                            "step_model": "ffmpeg-4k-loop",
                        },
                        f"/songs/{song.id}",
                    )
            _vt_aid_str = (row.checkpoint or {}).get("viral_thumbnail_asset_id")
            if _vt_aid_str:
                try:
                    asset(
                        "youtube",
                        uuid.UUID(str(_vt_aid_str)),
                        "Viral Concert YouTube Thumbnail (1280×720 · $0)",
                        "ready",
                        {"aspect_ratio": "16:9", "song_video_id": str(row.id)},
                    )
                except Exception:
                    pass
            yt_pkg = (row.checkpoint or {}).get("youtube_package") or {}
            if yt_pkg.get("primary_title"):
                # Build direct download/upload choices (4K Master + optional Extended Broadcast + optional Short)
                upload_videos = []
                if row.video_asset_id:
                    upload_videos.append({
                        "label": "4K Master MP4 (Main Video)",
                        "kind": "4k_master",
                        "asset_id": str(row.video_asset_id),
                        "download_url": f"/songs/{song.id}/workflow/assets/{row.video_asset_id}",
                        "stream_url": f"/songs/{song.id}/workflow/assets/{row.video_asset_id}",
                    })
                if ext_meta.get("asset_id"):
                    em = int(ext_meta.get("target_minutes") or 15)
                    el = f"{em // 60}h" if em >= 60 and em % 60 == 0 else f"{em}m"
                    upload_videos.append({
                        "label": f"Extended Broadcast MP4 ({el} Seamless Loop)",
                        "kind": "extended_broadcast",
                        "asset_id": str(ext_meta["asset_id"]),
                        "download_url": f"/songs/{song.id}/workflow/assets/{ext_meta['asset_id']}",
                        "stream_url": f"/songs/{song.id}/workflow/assets/{ext_meta['asset_id']}",
                    })
                yt_short_meta = (row.checkpoint or {}).get("youtube_short") or {}
                if yt_short_meta.get("asset_id"):
                    sd = int(yt_short_meta.get("duration_seconds") or 28)
                    upload_videos.append({
                        "label": f"YouTube Short 9:16 ({sd}s Peak Hook)",
                        "kind": "youtube_short",
                        "asset_id": str(yt_short_meta["asset_id"]),
                        "download_url": f"/songs/{song.id}/workflow/assets/{yt_short_meta['asset_id']}",
                        "stream_url": f"/songs/{song.id}/workflow/assets/{yt_short_meta['asset_id']}",
                    })
                _lang_eds_yt = (row.checkpoint or {}).get("language_editions") or {}
                if isinstance(_lang_eds_yt, dict):
                    for _lc_y, _ed_y in _lang_eds_yt.items():
                        if isinstance(_ed_y, dict) and _ed_y.get("asset_id"):
                            upload_videos.append({
                                "label": f"4K Master · {_ed_y.get('label') or _lc_y.upper()} Edition",
                                "kind": f"lang_{_lc_y}",
                                "language": _lc_y,
                                "asset_id": str(_ed_y["asset_id"]),
                                "download_url": f"/songs/{song.id}/workflow/assets/{_ed_y['asset_id']}",
                                "stream_url": f"/songs/{song.id}/workflow/assets/{_ed_y['asset_id']}",
                            })
                info(
                    "youtube",
                    f"yt-pkg-{row.id}",
                    "YouTube Packaging (Title, Description, Tags & Hooks)",
                    "ready",
                    {**yt_pkg, "artifact_type": "youtube_package", "upload_videos": upload_videos},
                    "/youtube",
                )
                stages["youtube"]["complete"] = True
            yt_short_meta = (row.checkpoint or {}).get("youtube_short") or {}
            _vt_aid_str = (row.checkpoint or {}).get("viral_thumbnail_asset_id")
            if _vt_aid_str:
                try:
                    asset(
                        "youtube",
                        uuid.UUID(str(_vt_aid_str)),
                        "Viral Concert YouTube Thumbnail (1280×720 · $0)",
                        "ready",
                        {"aspect_ratio": "16:9", "song_video_id": str(row.id)},
                    )
                except Exception:
                    pass
            if yt_short_meta:
                sd = int(yt_short_meta.get("duration_seconds") or 28)
                if yt_short_meta.get("asset_id"):
                    asset(
                        "youtube",
                        uuid.UUID(str(yt_short_meta["asset_id"])),
                        f"9:16 Short MP4 ({sd}s)",
                        "ready",
                        {
                            "duration_seconds": sd,
                            "start_seconds": yt_short_meta.get("start_seconds"),
                            "aspect_ratio": "9:16",
                            "is_native_short": bool(yt_short_meta.get("is_native_short")),
                            "song_video_id": str(row.id),
                        },
                        delete_url=f"/song-videos/{row.id}/renders/{yt_short_meta['asset_id']}",
                    )
                    stages["youtube"]["complete"] = True
                else:
                    info(
                        "youtube",
                        yt_short_meta.get("job_id") or f"yt-short-{row.id}",
                        f"YouTube Short 9:16 ({sd}s Peak Hook)",
                        yt_short_meta.get("status") or "queued",
                        {
                            "duration_seconds": sd,
                            "error": yt_short_meta.get("error"),
                            "song_video_id": str(row.id),
                            "step_started_at": yt_short_meta.get("started_at"),
                            "step_finished_at": yt_short_meta.get("finished_at"),
                            "estimated_max_seconds": 60,
                            "step_model": "ffmpeg-9x16",
                        },
                        f"/songs/{song.id}",
                    )
            yt_uploads = (row.checkpoint or {}).get("youtube_uploads") or {}
            for up_key, up_meta in yt_uploads.items():
                if not isinstance(up_meta, dict):
                    continue
                kind_lbl = {
                    "short": "Short",
                    "broadcast": "Broadcast (4K)",
                    "long": "Long Video (4K)",
                }.get(str(up_meta.get("video_kind") or "long"), "Video")
                ch_lbl = str(up_meta.get("channel_title") or "YouTube")
                pct_lbl = f" ({up_meta.get('progress_pct', 0)}%)" if up_meta.get("status") == "uploading" else ""
                rec_up = info(
                    "youtube",
                    up_meta.get("job_id") or f"yt-up-{up_key}",
                    f"{kind_lbl} → {ch_lbl}{pct_lbl}",
                    str(up_meta.get("status") or "queued"),
                    {
                        **up_meta,
                        "step_started_at": up_meta.get("started_at"),
                        "step_finished_at": up_meta.get("finished_at"),
                        "estimated_max_seconds": 120,
                        "step_model": "youtube-data-api",
                    },
                    "/youtube",
                )
                if up_meta.get("youtube_id"):
                    rec_up["youtube_id"] = up_meta["youtube_id"]
                    rec_up["youtube_url"] = up_meta.get("youtube_url") or f"https://www.youtube.com/watch?v={up_meta['youtube_id']}"
                    stages["youtube"]["complete"] = True
    version_ids = [v.id for v in versions]
    productions = list(
        db.scalars(
            select(Production).where(
                or_(Production.song_id == song.id, Production.song_version_id.in_(version_ids)),
                Production.workspace_id == access.workspace_id,
            )
        )
    )
    production_ids = [p.id for p in productions]
    for clip in db.scalars(
        select(MediaClip).where(
            MediaClip.production_id.in_(production_ids), MediaClip.workspace_id == access.workspace_id
        )
    ):
        if (
            clip.kind == "image"
            and clip.status in {"draft", "approved"}
            and asset("images", clip.asset_id, f"Production artwork · {clip.id.hex[:8]}", clip.status)
        ):
            stages["images"]["complete"] = True
    for export in db.scalars(
        select(FinalExport).where(
            FinalExport.production_id.in_(production_ids), FinalExport.workspace_id == access.workspace_id
        )
    ):
        if export.status in {"needs_review", "approved"} and asset(
            "assemble",
            export.video_asset_id,
            f"Production final export · version {export.version}",
            export.status,
            {"production_id": str(export.production_id), "report": export.report},
        ):
            stages["assemble"]["complete"] = True
        else:
            info(
                "assemble",
                export.id,
                f"Final export · version {export.version}",
                export.status,
                {"error": export.error},
                f"/productions/{export.production_id}/finishing",
            )
    for package in db.scalars(
        select(YouTubePackage).where(
            YouTubePackage.production_id.in_(production_ids),
            YouTubePackage.workspace_id == access.workspace_id,
        )
    ):
        info(
            "youtube",
            package.id,
            f"YouTube title, description & tags · v{package.version}",
            package.status,
            package.content,
            f"/productions/{package.production_id}/publishing",
        )
    for release in db.scalars(
        select(YouTubeRelease).where(
            YouTubeRelease.production_id.in_(production_ids),
            YouTubeRelease.workspace_id == access.workspace_id,
        )
    ):
        record = info(
            "youtube",
            release.id,
            "YouTube release",
            release.status,
            {
                "video_id": release.remote_video_id,
                "publication": release.remote_status,
                "plan": release.plan,
                "error": release.error,
            },
            f"/productions/{release.production_id}/publishing",
            kind="youtube",
        )
        if release.remote_video_id:
            record["youtube_url"] = "https://www.youtube.com/watch?v=" + quote(
                release.remote_video_id, safe=""
            )
            record["youtube_id"] = release.remote_video_id
        if release.remote_video_id and release.status in {"published", "private", "unlisted"}:
            stages["youtube"]["complete"] = True
    from datetime import datetime as _dt
    from musicstudio.models import Job as _Job

    def _iso(val):
        if not val:
            return None
        try:
            return _dt.fromisoformat(str(val).replace("Z", "+00:00"))
        except Exception:
            return None

    def _mins(t0, t1):
        if not t0 or not t1:
            return None
        sec = max(0.0, (t1 - t0).total_seconds())
        return round(sec / 60.0, 1)

    if stages["song"]["complete"] and latest_plan:
        p_job = db.get(_Job, latest_plan.id)
        if p_job:
            stages["song"]["duration_minutes"] = _mins(p_job.created_at, p_job.updated_at)

    if stages["audio"]["complete"] and requests:
        mg_latest = requests[0]
        m_job = db.get(_Job, mg_latest.id)
        t_end = (m_job.updated_at if m_job else None) or (versions[0].created_at if versions else None)
        stages["audio"]["duration_minutes"] = _mins(mg_latest.created_at, t_end)

    latest_sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if latest_sv:
        cp_t = latest_sv.checkpoint or {}
        sv_pics = list(
            db.scalars(
                select(SongVideoImage)
                .where(SongVideoImage.song_video_id == latest_sv.id)
                .order_by(SongVideoImage.position)
            )
        )
        sv_clips = list(
            db.scalars(
                select(SongVideoClip)
                .where(SongVideoClip.song_video_id == latest_sv.id)
                .order_by(SongVideoClip.position)
            )
        )
        pic_assets = [db.get(Asset, p.asset_id) for p in sv_pics if p.asset_id]
        clip_assets = [db.get(Asset, c.asset_id) for c in sv_clips if c.asset_id]
        last_img_ts = max((a.created_at for a in pic_assets if a and a.created_at), default=None)
        last_clip_ts = max((a.created_at for a in clip_assets if a and a.created_at), default=None)
        if stages["images"]["complete"]:
            t0 = _iso(cp_t.get("images_started_at")) or latest_sv.created_at
            t1 = _iso(cp_t.get("images_finished_at")) or last_img_ts
            stages["images"]["duration_minutes"] = _mins(t0, t1)
        if stages["video"]["complete"] and sv_clips:
            t0 = _iso(cp_t.get("clips_started_at")) or last_img_ts or latest_sv.created_at
            t1 = _iso(cp_t.get("clips_finished_at")) or last_clip_ts
            stages["video"]["duration_minutes"] = _mins(t0, t1)
        if stages["lipsync"]["complete"]:
            ls_t0 = _iso(cp_t.get("lipsync_started_at"))
            ls_t1 = _iso(cp_t.get("lipsync_finished_at"))
            if ls_t0 and ls_t1:
                stages["lipsync"]["duration_minutes"] = _mins(ls_t0, ls_t1)
            elif cp_t.get("lipsync_done"):
                ls_assets = [db.get(Asset, uuid.UUID(aid)) for aid in cp_t["lipsync_done"].values()]
                ls_times = [a.created_at for a in ls_assets if a and a.created_at]
                if ls_times:
                    stages["lipsync"]["duration_minutes"] = _mins(last_clip_ts or min(ls_times), max(ls_times))
        if stages["assemble"]["complete"] and latest_sv.video_asset_id:
            v_asset = db.get(Asset, latest_sv.video_asset_id)
            t0 = _iso(cp_t.get("assemble_started_at")) or _iso(cp_t.get("lipsync_finished_at")) or _iso(cp_t.get("clips_finished_at")) or last_clip_ts or last_img_ts
            t1 = _iso(cp_t.get("assemble_finished_at")) or (v_asset.created_at if v_asset else None)
            stages["assemble"]["duration_minutes"] = _mins(t0, t1)
        ext_t = cp_t.get("extended_broadcast") or {}
        if stages["extended"]["complete"] and ext_t.get("started_at") and ext_t.get("finished_at"):
            stages["extended"]["duration_minutes"] = _mins(_iso(ext_t.get("started_at")), _iso(ext_t.get("finished_at")))

    # Mark unused / skipped stages so the workflow tracker clearly shows which stages apply to this production
    sel_meta = (latest_plan.selection or {}) if latest_plan and isinstance(latest_plan.selection, dict) else {}
    _pf_meta = str(sel_meta.get("production_format") or "")
    _always_tts = _pf_meta in {"spiritual_places_by_religion", "spiritual_places_by_country", "spiritual_miracles"} or _pf_meta.startswith("doc_")
    _opt_tts = _pf_meta == "spiritual_storytelling" or _pf_meta.startswith(("story_", "movie_", "webseries_", "tour_"))
    _st_mode = str(sel_meta.get("storytelling_audio_mode") or "tts_builtin_bgm")
    uses_tts_narration = _always_tts or (_opt_tts and _st_mode in {"tts_builtin_bgm", "suno_bgm_tts"})
    uses_suno_audio = (not uses_tts_narration) or (_st_mode == "suno_bgm_tts")
    if not uses_suno_audio and not stages["audio"]["complete"] and not stages["audio"]["artifacts"]:
        stages["audio"]["skipped"] = True
    if not uses_tts_narration and not stages["tts"]["complete"] and not stages["tts"]["artifacts"]:
        stages["tts"]["skipped"] = True
    if sel_meta.get("enable_lip_sync") is False and not stages["lipsync"]["complete"] and not stages["lipsync"].get("planned_choreo_cuts"):
        stages["lipsync"]["skipped"] = True
    if sel_meta.get("video_type") == "still" and str(sel_meta.get("production_format") or "").strip().lower() != "concert" and not stages["video"]["complete"]:
        stages["video"]["skipped"] = True
        if not stages["lipsync"]["complete"]:
            stages["lipsync"]["skipped"] = True

    stage_mins = [s["duration_minutes"] for s in stages.values() if s["complete"] and s["duration_minutes"] is not None]
    total_minutes = round(sum(stage_mins), 1) if stage_mins else None

    _stage_default_max_s = {
        "audio": 120,
        "tts": 45,
        "images": 25,
        "video": 180,
        "lipsync": 120,
        "assemble": 180,
        "extended": 180,
        "youtube": 90,
    }
    _now_synth = datetime.now(timezone.utc)
    for stage in stages.values():
        stage["artifacts"].sort(key=lambda a: 0 if a.get("media_url") or a.get("youtube_url") else 1)
        if not stage.get("pipeline_steps") and stage["artifacts"]:
            _synth_steps = []
            for _idx, _art in enumerate(stage["artifacts"], start=1):
                _st = str(_art.get("status") or "pending")
                _norm_st = (
                    "completed"
                    if _st in {"ready", "completed", "approved", "published", "saved", "generated"}
                    else "failed"
                    if _st in {"failed", "needs_reconciliation", "error"}
                    else "running"
                    if _st in {"running", "queued", "generating", "rendering", "sent", "submitted", "pending", "polling", "processing", "uploading"}
                    else "pending"
                )
                _det = (
                    _art.get("data")
                    if isinstance(_art.get("data"), dict)
                    else (_art.get("details") if isinstance(_art.get("details"), dict) else {})
                )
                _err = str(_det.get("error") or "")
                _sum = str(
                    _det.get("detail")
                    or _det.get("brief")
                    or _det.get("prompt")
                    or _det.get("note")
                    or _art.get("kind")
                    or ""
                )[:220]
                _st_started = _det.get("step_started_at") or _det.get("started_at")
                _st_finished = _det.get("step_finished_at") or _det.get("finished_at")
                _st_dur = _det.get("step_duration_seconds")
                if _st_dur is None and _st_started:
                    _dt0 = _iso(_st_started)
                    _dt1 = _iso(_st_finished) if _st_finished else (_now_synth if _norm_st == "running" else None)
                    if _dt0 and _dt1:
                        _st_dur = round(max(0.0, (_dt1 - _dt0).total_seconds()), 1)
                _est_max = _det.get("estimated_max_seconds")
                if _est_max is None and (_norm_st in {"running", "pending"} or _st_dur is not None):
                    _est_max = _stage_default_max_s.get(stage["key"])
                _st_model = str(_det.get("step_model") or _det.get("model") or _det.get("actual_model") or "")
                _synth_steps.append(
                    {
                        "step": _idx,
                        "key": f"{stage['key']}_{_idx}",
                        "label": str(_art.get("label") or f"Step {_idx}"),
                        "status": _norm_st,
                        "model": _st_model,
                        "started_at": _st_started,
                        "finished_at": _st_finished,
                        "duration_seconds": _st_dur,
                        "estimated_max_seconds": _est_max,
                        "summary": _sum,
                        "output": _det if _det else None,
                        "error": _err,
                    }
                )
            stage["pipeline_steps"] = _synth_steps
    return {
        "song": {"id": str(song.id), "title": song.title, "language": song.language},
        "total_minutes": total_minutes,
        "stages": list(stages.values()),
    }


@router.get("/songs/{song_id}/workflow")
def workflow(song_id: uuid.UUID, db: DB, access: Tenant):
    return workflow_data(song_id, db, access)


@router.get("/songs/{song_id}/workflow/assets/{asset_id}")
def media(
    song_id: uuid.UUID,
    asset_id: uuid.UUID,
    request: Request,
    db: DB,
    current: Current,
    workspace_id: uuid.UUID | None = Query(default=None),
    download: bool = False,
):
    wid = workspace_id
    if wid is None:
        hdr = (request.headers.get("X-Workspace-ID") or "").strip()
        if not hdr:
            raise HTTPException(400, "Workspace header or workspace_id query parameter required")
        wid = uuid.UUID(hdr)
    access = playback_access(db, current, wid)
    graph = workflow_data(song_id, db, access)
    allowed = {a["asset_id"] for stage in graph["stages"] for a in stage["artifacts"] if a.get("asset_id")}
    if str(asset_id) not in allowed:
        raise HTTPException(404, "Artifact does not belong to this song workflow")
    return file_response(scoped(db, Asset, asset_id, access), download=download)


@router.get("/songs/{song_id}/user-inputs")
def get_user_inputs(song_id: uuid.UUID, db: DB, access: Tenant):
    song = scoped(db, Song, song_id, access)
    key = f"workspaces/{access.workspace_id}/songs/{song.id}/user_inputs.json"
    try:
        raw = storage().get(key)
        import json as _json

        return _json.loads(raw.decode("utf-8"))
    except Exception:
        plan = db.scalar(
            select(CreativePlan)
            .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
            .order_by(CreativePlan.created_at.desc())
        )
        return {
            "song_id": str(song.id),
            "title": song.title,
            "language": song.language,
            "music_brief": song.music_brief,
            "selections": plan.selection if plan else {},
            "briefs": plan.effective if plan else {},
        }


def build_master_script(song_id: uuid.UUID, db: DB, access: Tenant) -> dict:
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    latest_video = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    lyrics_text = ""
    lyrics_hook = ""
    if plan and plan.lyrics_document_id:
        lv = db.scalar(
            select(LyricsVersion)
            .where(
                LyricsVersion.document_id == plan.lyrics_document_id,
                LyricsVersion.workspace_id == access.workspace_id,
            )
            .order_by((LyricsVersion.status == "approved").desc(), LyricsVersion.version.desc())
        )
        if lv and isinstance(lv.content, dict):
            lyrics_hook = str(lv.content.get("hook") or "")
            sections = lv.content.get("sections") or []
            lines = []
            for sec in sections:
                if isinstance(sec, dict):
                    lbl = sec.get("label") or sec.get("kind") or "Section"
                    txt = (sec.get("text") or "").strip()
                    if txt:
                        lines.append(f"[{lbl}]\n{txt}")
            lyrics_text = "\n\n".join(lines)

    if not lyrics_text and plan and isinstance(plan.effective, dict):
        lyrics_text = str(plan.effective.get("song_lyrics") or "").strip()
        lyrics_hook = lyrics_hook or str(plan.effective.get("lyrics_hook") or "").strip()

    # Collect active LoRAs for cast / song performer
    performer_ids: list[uuid.UUID] = []
    if song.performer_id:
        performer_ids.append(song.performer_id)
    if latest_video:
        for c in (latest_video.payload.get("context") or {}).get("cast") or []:
            pid = c.get("performer_id")
            if pid:
                try:
                    u = uuid.UUID(str(pid))
                    if u not in performer_ids:
                        performer_ids.append(u)
                except ValueError:
                    pass
    elif plan and isinstance(plan.selection, dict):
        for role_key in ("male_artist", "female_artist"):
            role_val = plan.selection.get(role_key)
            if isinstance(role_val, dict) and role_val.get("performer_id"):
                try:
                    u = uuid.UUID(str(role_val["performer_id"]))
                    if u not in performer_ids:
                        performer_ids.append(u)
                except ValueError:
                    pass

    loras = []
    for pid in performer_ids:
        artist = db.get(Performer, pid)
        lora = db.scalar(
            select(PerformerLora)
            .where(
                PerformerLora.performer_id == pid,
                PerformerLora.workspace_id == access.workspace_id,
                PerformerLora.status == "ready",
            )
            .order_by(PerformerLora.created_at.desc())
            .limit(1)
        )
        if lora:
            loras.append(
                {
                    "artist_name": artist.name if artist else str(pid),
                    "performer_id": str(pid),
                    "trigger_word": lora.trigger_word,
                    "lora_url": lora.lora_url,
                }
            )

    shots = []
    lora_triggers = [l["trigger_word"] for l in loras]
    if latest_video:
        saved_imgs = {
            img.position: str(img.asset_id)
            for img in db.scalars(
                select(SongVideoImage).where(SongVideoImage.song_video_id == latest_video.id)
            ).all()
        }
        saved_clips = {
            clip.position: str(clip.asset_id)
            for clip in db.scalars(
                select(SongVideoClip).where(SongVideoClip.song_video_id == latest_video.id)
            ).all()
        }
        prompts = latest_video.payload.get("prompts") or []
        timeline = latest_video.payload.get("timeline") or []
        motion_prompts = (latest_video.motion or {}).get("prompts") or []
        default_img_model = (latest_video.provider or {}).get("model") or ""
        cast_list = (latest_video.payload.get("context") or {}).get("cast") or []
        if len(cast_list) == 1 and cast_list[0].get("lora_url"):
            default_img_model = "fal-ai/flux-lora"
        for i, shot in enumerate(timeline):
            shots.append(
                {
                    "shot_number": i + 1,
                    "shot_type": shot.get("shot_type") or "",
                    "start_seconds": shot.get("start_seconds"),
                    "duration_seconds": shot.get("duration_seconds"),
                    "location": shot.get("location"),
                    "image_model": default_img_model,
                    "image_prompt": prompts[i] if i < len(prompts) else "",
                    "video_model": shot.get("fal_model") or ((latest_video.motion or {}).get("provider") or {}).get("model") or "",
                    "video_prompt": motion_prompts[i] if i < len(motion_prompts) else shot.get("motion_prompt") or "",
                    "lora_names": lora_triggers,
                    "saved_image_asset_id": saved_imgs.get(i),
                    "saved_clip_asset_id": saved_clips.get(i),
                }
            )

    elif plan and isinstance(plan.effective, dict):
        choreo_items = plan.effective.get("choreography_plan") or []
        for idx_c, item in enumerate(choreo_items):
            if isinstance(item, dict):
                shots.append(
                    {
                        "shot_number": idx_c + 1,
                        "shot_type": item.get("shot_type") or "",
                        "image_model": item.get("image_model") or "",
                        "image_prompt": item.get("image_prompt") or "",
                        "video_model": item.get("video_model") or item.get("fal_model") or "",
                        "video_prompt": item.get("video_prompt") or item.get("choreography") or "",
                        "choreography": item.get("choreography") or "",
                        "reason": item.get("reason") or "",
                        "lora_names": lora_triggers,
                    }
                )

    script = {
        "song_id": str(song.id),
        "title": song.title,
        "language": song.language,
        "chosen_story_theme": str((plan.effective or {}).get("chosen_story_theme") or "").strip() if plan and isinstance(plan.effective, dict) else "",
        "story_summary": str((plan.effective or {}).get("story_summary") or "").strip() if plan and isinstance(plan.effective, dict) else "",
        "suno_music_brief": song.music_brief,
        "suno_lyrics_hook": lyrics_hook,
        "suno_lyrics_text": lyrics_text,
        "loras": loras,
        "user_selections": plan.selection if plan else {},
        "chatgpt_raw_output": plan.generated if plan else {},
        "reviewed_briefs": plan.effective if plan else {},
        "shots": shots,
    }
    try:
        storage().put(
            f"workspaces/{access.workspace_id}/songs/{song.id}/master_script.json",
            json.dumps(script, indent=2, ensure_ascii=False).encode("utf-8"),
        )
    except Exception:
        pass
    return script


@router.get("/songs/{song_id}/master-script")
def get_master_script(song_id: uuid.UUID, db: DB, access: Tenant):
    return build_master_script(song_id, db, access)


@router.delete("/songs/{song_id}/workflow/stage/{stage_key}")
def delete_workflow_stage_artifacts(
    song_id: uuid.UUID,
    stage_key: str,
    db: DB,
    access: Tenant,
):
    """Delete generated artifacts for the Song (brief & lyrics) or Music / MP3 stage so the user can edit settings or recreate."""
    from musicstudio.models import LyricsGeneration

    song = scoped(db, Song, song_id, access, True)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )

    if stage_key == "song":
        from sqlalchemy import text as _sql_text

        if not plan:
            raise HTTPException(404, "No creative plan found for this song")
        db.execute(_sql_text("SET LOCAL musicstudio.authorized_purge='on'"))
        if plan.lyrics_document_id:
            for lgen in db.scalars(
                select(LyricsGeneration).where(
                    LyricsGeneration.document_id == plan.lyrics_document_id,
                    LyricsGeneration.workspace_id == access.workspace_id,
                )
            ).all():
                db.delete(lgen)
            for lv in db.scalars(
                select(LyricsVersion).where(
                    LyricsVersion.document_id == plan.lyrics_document_id,
                    LyricsVersion.workspace_id == access.workspace_id,
                )
            ).all():
                db.delete(lv)
        plan.generated = {}
        plan.effective = {}
        plan.checkpoint = {}
        plan.error = None
        plan.status = "proposed"
        db.commit()
        return {"deleted": True, "stage": "song", "status": "proposed"}

    if stage_key in {"audio", "tts"}:
        from sqlalchemy import text as _sql_text
        from musicstudio.models import AudioAnalysis, Production

        linked_sv = db.scalar(
            select(SongVideo).where(
                SongVideo.song_id == song.id,
                SongVideo.workspace_id == access.workspace_id,
            )
        )
        if linked_sv:
            raise HTTPException(
                409,
                "Delete existing Images / Video first (on the Images tab) before deleting Music / MP3.",
            )
        db.execute(_sql_text("SET LOCAL musicstudio.authorized_purge='on'"))
        sv_rows = db.scalars(
            select(SongVersion).where(
                SongVersion.song_id == song.id,
                SongVersion.workspace_id == access.workspace_id,
            )
        ).all()
        sv_ids = [sv.id for sv in sv_rows]
        if sv_ids:
            for aa in db.scalars(
                select(AudioAnalysis).where(
                    AudioAnalysis.song_version_id.in_(sv_ids),
                    AudioAnalysis.workspace_id == access.workspace_id,
                )
            ).all():
                db.delete(aa)
            for prod in db.scalars(
                select(Production).where(
                    Production.song_version_id.in_(sv_ids),
                    Production.workspace_id == access.workspace_id,
                )
            ).all():
                prod.song_version_id = None
            db.flush()
        for mg in db.scalars(
            select(MusicGeneration).where(
                MusicGeneration.song_id == song.id,
                MusicGeneration.workspace_id == access.workspace_id,
            )
        ).all():
            db.delete(mg)
        for sv in sv_rows:
            db.delete(sv)
        db.commit()
        return {"deleted": True, "stage": stage_key}

    raise HTTPException(400, f"Stage deletion not supported for '{stage_key}'")


def _run_audio_directed_layer3_for_song(
    db: DB,
    song: Song,
    plan: CreativePlan | None,
    master_version: SongVersion | None,
    *,
    force: bool = False,
) -> dict | None:
    """Audio-First Layer 3 for Suno Music Videos & Concerts ONLY (never Documentaries/Short Films/Webseries).

    Measures the exact real Suno MP3 duration via ffprobe and directs the shot/camera pool + Multi-Cam EDL
    directly from the audio, persisting it on `plan.checkpoint["audio_directed_layer3"]` and `plan.effective`
    so the user has full visibility right inside the Music / MP3 tab BEFORE moving to Images!
    """
    if plan is None or master_version is None or not master_version.asset_id:
        return None
    sel = dict(plan.selection or {})
    _pf_mv = str(sel.get("production_format") or "").strip().lower()
    _fc_mv = str(sel.get("format_category") or "").strip().lower()
    _is_suno_mv = (
        not _pf_mv.startswith(("doc_", "tour_", "movie_", "webseries_", "story_"))
        and _fc_mv not in {"documentary", "movies", "webseries", "storytelling"}
    )
    if not _is_suno_mv:
        return None
    _cp_mv = dict(plan.checkpoint or {})
    _cached_l3 = _cp_mv.get("audio_directed_layer3")
    if (
        not force
        and isinstance(_cached_l3, dict)
        and isinstance(_cached_l3.get("shots"), list)
        and _cached_l3["shots"]
        and (not _cached_l3.get("audio_asset_id") or str(_cached_l3.get("audio_asset_id")) == str(master_version.asset_id))
    ):
        return _cached_l3
    try:
        import tempfile as _tf_l3
        import time as _t_l3
        from pathlib import Path as _P_l3
        from musicstudio.cinema_polish import direct_multicam_concert_from_audio, direct_music_video_from_audio
        from musicstudio.providers import provider_config as _pc_l3

        _l3_t0 = _t_l3.monotonic()
        _l3_started_iso = datetime.now(timezone.utc).isoformat()

        _g_pl_l3 = _pc_l3().platforms.get("gemini")
        _g_k_l3 = _g_pl_l3.api_key.get_secret_value() if (_g_pl_l3 and _g_pl_l3.api_key) else ""
        _m_asset = db.get(Asset, master_version.asset_id)
        if not (_g_k_l3 and _m_asset and _m_asset.logical_key):
            return _cached_l3 if isinstance(_cached_l3, dict) else None
        _aud_bytes_l3 = storage().get(_m_asset.logical_key)
        with _tf_l3.TemporaryDirectory(prefix="mv-l3-") as _td_l3:
            _aud_p_l3 = _P_l3(_td_l3) / "master_audio"
            _aud_p_l3.write_bytes(_aud_bytes_l3)
            _cast_l3: list[dict] = []
            if isinstance(_cp_mv.get("concert_band_members"), list) and _cp_mv["concert_band_members"]:
                _cast_l3 = [
                    {"name": str(m.get("name") or ""), "role": str(m.get("role") or "")}
                    for m in _cp_mv["concert_band_members"]
                    if isinstance(m, dict) and m.get("name")
                ]
            if not _cast_l3:
                _, _bp_ch_l3, _, _, _ = _extract_concert_blueprint_and_chars(plan)
                _cast_l3 = [
                    {"name": str(c.get("name") or ""), "role": str(c.get("role") or "")}
                    for c in _bp_ch_l3
                    if isinstance(c, dict) and c.get("name")
                ]
            _eff_l3 = dict(plan.effective or {})
            _lyr_l3 = str(_eff_l3.get("song_lyrics") or "")
            _vb_l3 = str(_eff_l3.get("protagonist_visual_bible") or "")
            _ns_l3 = str(_cp_mv.get("narrative_structure_name") or "")
            _vs_l3 = str(_cp_mv.get("concert_venue_setting") or "")
            _is_multicam_l3 = (
                _pf_mv == "concert"
                and str(sel.get("concert_edit_mode") or "standard").strip().lower() == "multicam_broadcast"
            )
            if _is_multicam_l3:
                _l3_res = direct_multicam_concert_from_audio(
                    audio_path=_aud_p_l3,
                    song_title=str(song.title or ""),
                    cast_roster=_cast_l3,
                    gemini_api_key=_g_k_l3,
                    lyrics_text=_lyr_l3,
                    narrative_structure=_ns_l3,
                    visual_bible=_vb_l3,
                    venue_setting=_vs_l3,
                    start_scene=str(sel.get("concert_start_scene") or "auto"),
                    climax_scene=str(sel.get("concert_climax_scene") or "auto"),
                    concert_style=str(sel.get("concert_style") or "live_band"),
                )
            else:
                _l3_res = direct_music_video_from_audio(
                    audio_path=_aud_p_l3,
                    production_format=_pf_mv or "music_video",
                    song_title=str(song.title or ""),
                    cast_roster=_cast_l3,
                    gemini_api_key=_g_k_l3,
                    lyrics_text=_lyr_l3,
                    narrative_structure=_ns_l3,
                    visual_bible=_vb_l3,
                )
            if _l3_res and isinstance(_l3_res.get("shots"), list) and _l3_res["shots"]:
                _l3_elapsed = round(max(0.1, _t_l3.monotonic() - _l3_t0), 1)
                _l3_res = {
                    **_l3_res,
                    "audio_asset_id": str(master_version.asset_id),
                    "started_at": _l3_started_iso,
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                    "duration_seconds": _l3_elapsed,
                    "estimated_max_seconds": 25,
                    "model": "gemini-3.5-flash-lite",
                }
                _shots_l3 = _l3_res["shots"]
                _cp_mv["audio_directed_layer3"] = _l3_res
                _cp_mv["concert_instrument_timeline"] = _shots_l3
                if _is_multicam_l3 and isinstance(_l3_res.get("edl"), list):
                    _cp_mv["multicam_broadcast_edl"] = _l3_res["edl"]
                    _cp_mv["multicam_script_logged_at"] = datetime.now(timezone.utc).isoformat()
                else:
                    _cp_mv.pop("multicam_broadcast_edl", None)
                # NOTE: creative_plans.effective is frozen by PG trigger `freeze_creative_plan` once started!
                # Always persist Audio-Directed Layer 3 prompts & choreography inside mutable `plan.checkpoint`!
                _cp_mv["audio_directed_storyboard_prompts"] = [
                    str(sh.get("image_prompt") or "") for sh in _shots_l3
                ]
                _cp_mv["audio_directed_choreography_plan"] = [
                    {
                        "scene_index": sh.get("index", _i_sh),
                        "image_prompt": sh.get("image_prompt", ""),
                        "video_prompt": sh.get("motion_prompt", ""),
                        "clip_duration_seconds": sh.get("clip_duration_seconds", 5),
                        "duration_seconds": sh.get("duration_sec", 5.0),
                        "start_seconds": sh.get("start_sec", 0.0),
                        "end_seconds": sh.get("end_sec", 5.0),
                        "sung_lyrics": sh.get("sung_lyrics", ""),
                        "dominant_instrument": sh.get("dominant_instrument", ""),
                        "camera_type": sh.get("camera_type", ""),
                    }
                    for _i_sh, sh in enumerate(_shots_l3)
                ]
                plan.checkpoint = _cp_mv
                db.commit()
                return _l3_res
    except Exception as _l3_err:
        import logging as _log_l3
        _log_l3.getLogger("musicstudio.song_workflow").warning("Audio-directed Layer 3 failed: %s", _l3_err)
        try:
            db.rollback()
        except Exception:
            pass
    return _cached_l3 if isinstance(_cached_l3, dict) else None


@router.post("/songs/{song_id}/workflow/run/{stage_key}")
def run_workflow_stage(
    song_id: uuid.UUID,
    stage_key: str,
    db: DB,
    access: Tenant,
    image_style: str | None = Query(default=None),
    spiritual_image_engine: str | None = Query(default=None),
    spiritual_visual_mode: str | None = Query(default=None),
    deity_reference_asset_id: uuid.UUID | None = Query(default=None),
    duration_override_seconds: int | None = Query(default=None, ge=15, le=600),
    vocal_gender: str | None = Query(default=None),
    recreate: bool = Query(default=False),
    target_minutes: int | None = Query(default=None, ge=5, le=180),
    short_seconds: int | None = Query(default=None, ge=10, le=60),
    title_overlay_text: str | None = Query(default=None, max_length=120),
    smart_clip_extension: bool | None = Query(default=None),
    package_language: str = Query(default="en"),
    channel_name: str = Query(default=""),
    channel_id: uuid.UUID | None = Query(default=None),
    video_kind: str = Query(default="long"),
    privacy: str = Query(default="private"),
    replace_existing: bool = Query(default=False),
    image_engine: str | None = Query(default=None),
    motion_engine: str | None = Query(default=None),
    keyframe_chain: bool | None = Query(default=None),
    ai_foley: bool | None = Query(default=None),
    beat_sync: bool | None = Query(default=None),
    speed_ramp: bool | None = Query(default=None),
    cinemascope_239: bool | None = Query(default=None),
    title_cards: bool | None = Query(default=None),
    color_match: bool | None = Query(default=None),
    story_order_forward: bool | None = Query(default=None),
    impact_physics: bool | None = Query(default=None),
    burn_subtitles: bool | None = Query(default=None),
    show_chapter_labels: bool | None = Query(default=None),
):
    """Execute or resume a single workflow stage inline from Song Workflow using saved user inputs."""
    try:
        from musicstudio.cinematic_motion import MotionApproval, MotionPlanInput, approve_motion, plan as plan_motion
        from musicstudio.creative_plans import (
            BriefApproval,
            StartCreativeFlow as StartInput,
            approve as approve_plan,
            retry_plan,
            start as start_plan,
        )
        from musicstudio.models import LyricsGeneration
        from musicstudio.music import (
            PaidApproval,
            approve_audio as approve_song_version,
            approve_generation as approve_lyrics_gen,
            approve_lyrics as approve_lyrics_version,
        )
        from musicstudio.music_generation import (
            MusicInput,
            approve as approve_music_gen,
            propose as propose_music_gen,
            resume as resume_music_gen,
        )
        from musicstudio.song_videos import (
            SongVideoApproval,
            SongVideoInput,
            approve as approve_song_video,
            propose as propose_song_video,
            resume_song_video,
        )

        song = scoped(db, Song, song_id, access, True)
        plan = db.scalar(
            select(CreativePlan)
            .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
            .order_by(CreativePlan.created_at.desc())
        )

        if stage_key == "song":
            if not plan:
                raise HTTPException(409, "No creative plan found for this song")
            # Approved creative inputs are immutable (DB trigger) — only apply duration overrides to proposed plans
            if duration_override_seconds is not None and plan.status == "proposed":
                import json as _json

                sel_upd = dict(plan.selection or {})
                sel_upd["target_duration_seconds"] = int(duration_override_seconds)
                sel_upd["duration_mode"] = "manual"
                plan.selection = sel_upd
                try:
                    p_obj = _json.loads(plan.prompt or "{}")
                    if isinstance(p_obj, dict):
                        p_obj["target_duration_seconds"] = int(duration_override_seconds)
                        sv_m = str(sel_upd.get("spiritual_visual_mode") or "multi_scene")
                        pf = str(sel_upd.get("production_format") or "")
                        vt = str(sel_upd.get("video_type") or "motion_cinematic")
                        if sv_m == "single_image_local_vfx":
                            p_obj["required_shot_count"] = 1
                        elif sv_m == "single_image_3d_orbit" and vt == "motion_cinematic":
                            p_obj["required_shot_count"] = 6
                        elif pf == "doc_top_10" and vt == "motion_cinematic":
                            p_obj["required_shot_count"] = 10
                        elif pf == "concert":
                            _c_shots = max(3, min(75, int(round(int(duration_override_seconds) / 6.0))))
                            p_obj["required_shot_count"] = _c_shots
                            sel_upd["image_count"] = _c_shots
                            plan.selection = sel_upd
                        elif vt == "motion_cinematic" and int(duration_override_seconds) <= 60 and sv_m not in {"single_image_motion"}:
                            p_obj["required_shot_count"] = max(3, (int(duration_override_seconds) + 4) // 5)
                        elif (pf in {"spiritual_storytelling", "spiritual_places_by_religion", "spiritual_places_by_country", "spiritual_miracles"} or pf.startswith(("doc_", "story_", "movie_", "webseries_", "tour_"))) and vt == "motion_cinematic":
                            p_obj["required_shot_count"] = min(14, max(8, round(duration_override_seconds / 14)))
                        elif pf == "spiritual_storyboard" and vt == "motion_cinematic":
                            p_obj["required_shot_count"] = min(12, max(6, round(duration_override_seconds / 15)))
                        elif sv_m == "single_image_motion" and vt == "motion_cinematic":
                            p_obj["required_shot_count"] = min(10, max(6, (duration_override_seconds + 14) // 15))
                        elif sv_m == "single_image_360" and vt == "motion_cinematic":
                            p_obj["required_shot_count"] = min(int(sel_upd.get("image_count") or 8), max(1, (duration_override_seconds + 4) // 5))
                        elif vt == "motion_cinematic" and (
                            sel_upd.get("theme") in {"spiritual_devotional", "spiritual_mantra"}
                            or bool(str(sel_upd.get("deity_name") or "").strip())
                            or pf.startswith("spiritual_")
                        ):
                            p_obj["required_shot_count"] = min(20, max(6, round(duration_override_seconds / 12)))
                        elif vt == "motion_cinematic":
                            p_obj["required_shot_count"] = max(1, (duration_override_seconds + 4) // 5)
                        plan.prompt = _json.dumps(p_obj, ensure_ascii=False)
                except Exception:
                    pass
                db.commit()
            if recreate:
                if plan.lyrics_document_id:
                    for lgen in db.scalars(
                        select(LyricsGeneration).where(
                            LyricsGeneration.document_id == plan.lyrics_document_id,
                            LyricsGeneration.workspace_id == access.workspace_id,
                        )
                    ).all():
                        db.delete(lgen)
                    for lv in db.scalars(
                        select(LyricsVersion).where(
                            LyricsVersion.document_id == plan.lyrics_document_id,
                            LyricsVersion.workspace_id == access.workspace_id,
                        )
                    ).all():
                        db.delete(lv)
                plan.generated = {}
                plan.effective = {}
                plan.checkpoint = {}
                plan.error = None
                plan.status = "proposed"
                db.commit()
            if plan.status == "proposed":
                return approve_plan(
                    plan.id,
                    BriefApproval(acknowledge_paid_operation=True, acknowledge_external_transfer=True),
                    db,
                    access,
                )
            if plan.status in {"failed", "needs_reconciliation", "reconciled"}:
                return retry_plan(plan.id, db, access)
            if plan.status == "ready":
                eff = plan.effective or {}
                title = str(plan.selection.get("title") or eff.get("suggested_title") or song.title).strip()
                return start_plan(plan.id, StartInput(title=title, briefs=eff), db, access)
            if plan.status == "started" and plan.lyrics_document_id:
                # Approve pending lyrics generation or draft lyrics version
                lgen = db.scalar(
                    select(LyricsGeneration)
                    .where(
                        LyricsGeneration.document_id == plan.lyrics_document_id,
                        LyricsGeneration.workspace_id == access.workspace_id,
                    )
                    .order_by(LyricsGeneration.created_at.desc())
                )
                if lgen and lgen.status == "proposed":
                    return approve_lyrics_gen(
                        lgen.id,
                        PaidApproval(acknowledge_paid_operation=True),
                        db,
                        access,
                    )
                draft_lv = db.scalar(
                    select(LyricsVersion)
                    .where(
                        LyricsVersion.document_id == plan.lyrics_document_id,
                        LyricsVersion.workspace_id == access.workspace_id,
                        LyricsVersion.status == "draft",
                    )
                    .order_by(LyricsVersion.version.desc())
                )
                if draft_lv:
                    return approve_lyrics_version(draft_lv.id, db, access)
            return {"status": plan.status, "message": "Song brief & lyrics step is already up to date"}

        if stage_key in {"audio", "tts"}:
            if recreate:
                from sqlalchemy import text as _sql_text
                from musicstudio.models import AudioAnalysis, Production

                db.execute(_sql_text("SET LOCAL musicstudio.authorized_purge='on'"))

                referenced_sv_ids = set(
                    db.scalars(
                        select(SongVideo.song_version_id).where(
                            SongVideo.song_id == song.id,
                            SongVideo.workspace_id == access.workspace_id,
                        )
                    ).all()
                )
                deletable_svs = [
                    sv
                    for sv in db.scalars(
                        select(SongVersion).where(
                            SongVersion.song_id == song.id,
                            SongVersion.workspace_id == access.workspace_id,
                        )
                    ).all()
                    if sv.id not in referenced_sv_ids
                ]
                del_ids = [sv.id for sv in deletable_svs]
                if del_ids:
                    for aa in db.scalars(
                        select(AudioAnalysis).where(
                            AudioAnalysis.song_version_id.in_(del_ids),
                            AudioAnalysis.workspace_id == access.workspace_id,
                        )
                    ).all():
                        db.delete(aa)
                    for prod in db.scalars(
                        select(Production).where(
                            Production.song_version_id.in_(del_ids),
                            Production.workspace_id == access.workspace_id,
                        )
                    ).all():
                        prod.song_version_id = None
                    db.flush()
                for mg in db.scalars(
                    select(MusicGeneration).where(
                        MusicGeneration.song_id == song.id,
                        MusicGeneration.workspace_id == access.workspace_id,
                    )
                ).all():
                    db.delete(mg)
                for sv in deletable_svs:
                    db.delete(sv)
                db.commit()
            if plan and plan.status not in {"ready", "started"}:
                raise HTTPException(409, "Complete the Song stage (Master script / brief) before generating Music / MP3")
            if plan and plan.status == "ready":
                eff = plan.effective or {}
                title = str(plan.selection.get("title") or eff.get("suggested_title") or song.title).strip()
                start_plan(plan.id, StartInput(title=title, briefs=eff), db, access)
                db.refresh(plan)
            if plan and plan.lyrics_document_id:
                approved_lv = db.scalar(
                    select(LyricsVersion)
                    .where(
                        LyricsVersion.document_id == plan.lyrics_document_id,
                        LyricsVersion.workspace_id == access.workspace_id,
                        LyricsVersion.status == "approved",
                    )
                    .order_by(LyricsVersion.version.desc())
                )
                if not approved_lv and isinstance(plan.effective, dict) and str(plan.effective.get("song_lyrics") or "").strip():
                    raw_lyrics = str(plan.effective["song_lyrics"]).strip()
                    lv = LyricsVersion(
                        workspace_id=access.workspace_id,
                        created_by_user_id=access.user_id,
                        document_id=plan.lyrics_document_id,
                        version=1,
                        status="approved",
                        provenance={"source": "master_script", "note": "Generated inside Master script / brief"},
                        content={
                            "sections": [{"label": "Song", "kind": "lyrics", "text": raw_lyrics, "singer_member_id": None}],
                            "hook": str(plan.effective.get("lyrics_hook") or ""),
                            "production_brief": str(plan.effective.get("music_brief") or ""),
                            "transliteration": "",
                            "translation": "",
                        },
                    )
                    db.add(lv)
                    db.commit()
            if plan and plan.lyrics_document_id:
                approved_lv = db.scalar(
                    select(LyricsVersion)
                    .where(
                        LyricsVersion.document_id == plan.lyrics_document_id,
                        LyricsVersion.workspace_id == access.workspace_id,
                        LyricsVersion.status == "approved",
                    )
                    .order_by(LyricsVersion.version.desc())
                )
                if not approved_lv:
                    draft_lv = db.scalar(
                        select(LyricsVersion)
                        .where(
                            LyricsVersion.document_id == plan.lyrics_document_id,
                            LyricsVersion.workspace_id == access.workspace_id,
                            LyricsVersion.status == "draft",
                        )
                        .order_by(LyricsVersion.version.desc())
                    )
                    if draft_lv:
                        approve_lyrics_version(draft_lv.id, db, access)
                    else:
                        # Try approving proposed lyrics generation if present
                        lgen = db.scalar(
                            select(LyricsGeneration)
                            .where(
                                LyricsGeneration.document_id == plan.lyrics_document_id,
                                LyricsGeneration.workspace_id == access.workspace_id,
                            )
                            .order_by(LyricsGeneration.created_at.desc())
                        )
                        if lgen and lgen.status == "proposed":
                            return approve_lyrics_gen(
                                lgen.id,
                                PaidApproval(acknowledge_paid_operation=True),
                                db,
                                access,
                            )
                        raise HTTPException(409, "Approve lyrics in the Song stage first before generating Music / MP3")

            # If a draft master SongVersion exists, approve it (unless recreating fresh music)
            if not recreate:
                draft_sv = db.scalar(
                    select(SongVersion)
                    .where(
                        SongVersion.song_id == song.id,
                        SongVersion.workspace_id == access.workspace_id,
                        SongVersion.status == "draft",
                    )
                    .order_by(SongVersion.version.desc())
                )
                if draft_sv:
                    return approve_song_version(draft_sv.id, db, access)

            latest_mg = db.scalar(
                select(MusicGeneration)
                .where(MusicGeneration.song_id == song.id, MusicGeneration.workspace_id == access.workspace_id)
                .order_by(MusicGeneration.created_at.desc())
            )
            if not recreate and latest_mg and latest_mg.status == "proposed":
                return approve_music_gen(
                    latest_mg.id,
                    PaidApproval(acknowledge_paid_operation=True),
                    db,
                    access,
                )
            if (
                not recreate
                and latest_mg
                and latest_mg.status == "needs_reconciliation"
                and latest_mg.provider_job_id
                and latest_mg.provider.get("platform") == "musicapi"
                and "credits refunded" not in str(latest_mg.error or "").lower()
                and "copyright" not in str(latest_mg.error or "").lower()
            ):
                return resume_music_gen(latest_mg.id, db, access)
            if not recreate and latest_mg and latest_mg.status in {"approved", "sent", "submitted", "running", "queued"}:
                return {"status": latest_mg.status, "message": "Music generation is already in progress"}

            # Spiritual Storytelling, Documentaries, Movies, Webseries, Tours with Free Azure Neural TTS + BGM ($0)
            plan_sel_audio = (plan.selection or {}) if plan and isinstance(plan.selection, dict) else {}
            _pf_aud = str(plan_sel_audio.get("production_format") or "")
            _always_tts_aud = _pf_aud in {"spiritual_places_by_religion", "spiritual_places_by_country", "spiritual_miracles"} or _pf_aud.startswith("doc_")
            _opt_tts_aud = _pf_aud == "spiritual_storytelling" or _pf_aud.startswith(("story_", "movie_", "webseries_", "tour_"))
            if stage_key == "tts" or _always_tts_aud or (_opt_tts_aud and (plan_sel_audio.get("storytelling_audio_mode") or "tts_builtin_bgm") == "tts_builtin_bgm"):
                from musicstudio.models import Job as _TTSJob

                active_tts = db.scalar(
                    select(_TTSJob).where(
                        _TTSJob.workspace_id == access.workspace_id,
                        _TTSJob.kind == "story_narration",
                        _TTSJob.status.in_(["queued", "running"]),
                    )
                )
                if active_tts and str((active_tts.payload or {}).get("song_id")) == str(song.id):
                    return {"status": active_tts.status, "message": "Story TTS narration is already in progress"}
                tts_job_id = uuid.uuid4()
                db.add(
                    _TTSJob(
                        id=tts_job_id,
                        workspace_id=access.workspace_id,
                        created_by_user_id=access.user_id,
                        idempotency_key=f"story-tts-{tts_job_id.hex}",
                        kind="story_narration",
                        queue="generation",
                        status="queued",
                        payload={
                            "song_id": str(song.id),
                            "voice_gender": str(plan_sel_audio.get("storytelling_voice_gender") or "male"),
                        },
                    )
                )
                db.commit()
                return {"status": "queued", "job_id": str(tts_job_id), "message": "Generating free Azure Neural TTS narration + meditative BGM ($0)"}

            _st_aud_mode = str((plan.selection or {}).get("storytelling_audio_mode") or "") if plan else ""
            _is_ambient_instrumental = _pf_aud.startswith(("relax_", "retreat_")) or _st_aud_mode in {"suno_pure_bgm", "suno_bgm_tts"}

            # Apply explicit vocal gender selection ONLY for vocal songs (NEVER for instrumental BGM!)
            vg = (vocal_gender or "").strip().lower()
            if (not _is_ambient_instrumental) and vg in {"female", "male", "duet"}:
                import re as _re_vg

                cur_brief = str(song.music_brief or "").strip()
                if vg == "female":
                    cleaned = _re_vg.sub(
                        r"\b(deep\s+resonant\s+|expressive\s+pitch-perfect\s+deep\s+|deep\s+)?male(\s+baritone|\s+lead|\s+vocalist|\s+voice|\s+vedic\s+baritone)?\b",
                        "crystal-clear expressive classical Indian female lead vocalist",
                        cur_brief,
                        flags=_re_vg.IGNORECASE,
                    )
                    cleaned = _re_vg.sub(r"\bbaritone\b", "clear high-pitch soprano", cleaned, flags=_re_vg.IGNORECASE)
                    if "female" not in cleaned.lower():
                        cleaned = f"Crystal-clear expressive classical Indian female lead vocalist with soaring studio condenser clarity, pristine hi-fi modern digital studio master. {cleaned}"
                elif vg == "male":
                    cleaned = _re_vg.sub(
                        r"\b(crystal-clear\s+expressive\s+classical\s+indian\s+|expressive\s+)?female(\s+lead|\s+vocalist|\s+voice|\s+soprano)?\b",
                        "deep resonant classical Indian male baritone lead vocalist",
                        cur_brief,
                        flags=_re_vg.IGNORECASE,
                    )
                    if "male" not in cleaned.lower():
                        cleaned = f"Deep resonant classical Indian male baritone lead vocalist with clear classical diction. {cleaned}"
                else:
                    cleaned = _re_vg.sub(
                        r"\b(female|male)(\s+baritone|\s+soprano)?(\s+lead|\s+vocalist|\s+voice)?\b",
                        "harmonized classical Indian female and male duet lead vocalists",
                        cur_brief,
                        flags=_re_vg.IGNORECASE,
                    )
                    if "duet" not in cleaned.lower():
                        cleaned = f"Harmonized classical Indian female and male duet lead vocalists with temple chorus. {cleaned}"
                song.music_brief = cleaned.strip()[:600]
                db.flush()

            # Propose and approve a new Suno music generation from saved inputs (provider hint caps at 360s while full lyrics drive up to 8m)
            sel_d = int((plan.selection or {}).get("target_duration_seconds", 180)) if plan else 180
            if duration_override_seconds is not None:
                dur = int(duration_override_seconds)
            else:
                dur = sel_d
                # When duration_mode='auto' (where selection may still hold a 60s placeholder) or a storyboard/video
                # already exists, match Suno's target duration to the LLM's actual choreography_plan / video length!
                _is_auto_dur = bool(plan and isinstance(plan.selection, dict) and str(plan.selection.get("duration_mode") or "") == "auto")
                _eff_cp = (plan.effective or {}).get("choreography_plan") if (plan and isinstance(plan.effective, dict)) else None
                if _is_auto_dur and isinstance(_eff_cp, list) and _eff_cp:
                    _plan_dur = max(
                        sum(int(b.get("clip_duration_seconds") or 8) for b in _eff_cp if isinstance(b, dict)),
                        len(_eff_cp) * 10,
                    )
                    dur = max(dur, min(360, _plan_dur))
                if _is_auto_dur:
                    _existing_sv_dur = db.scalar(
                        select(SongVideo)
                        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
                        .order_by(SongVideo.created_at.desc())
                    )
                    if _existing_sv_dur and isinstance(_existing_sv_dur.payload, dict):
                        _sv_d = int(_existing_sv_dur.payload.get("duration_seconds") or 0)
                        if _sv_d >= 90:
                            dur = max(dur, min(360, _sv_d))
            if _is_ambient_instrumental:
                import re as _re_inst
                eff_mb = str(((plan.effective or {}) if plan and isinstance(plan.effective, dict) else {}).get("music_brief") or "").strip()
                base_inst = eff_mb or str(song.music_brief or "").strip()
                # Strip any legacy vocalist prefix that wastes the 395-char instrumental budget
                base_inst = _re_inst.sub(
                    r"^Crystal-clear expressive classical Indian female lead vocalist[^.]*\.\s*",
                    "",
                    base_inst,
                    flags=_re_inst.IGNORECASE,
                ).strip()
                if _st_aud_mode in {"suno_pure_bgm", "suno_bgm_tts"}:
                    if not base_inst:
                        base_inst = "Epic cinematic orchestral film score BGM matching the story arc, sweeping strings, brass swells, dramatic percussion, 100% instrumental, no vocals."
                elif not base_inst:
                    base_inst = "Lush soothing 100% instrumental ambient relaxation music, warm pads, gentle acoustic textures, no vocals."
                if "instrumental" not in base_inst.lower():
                    base_inst = f"100% instrumental film score, no vocals: {base_inst}"
                song.music_brief = base_inst[:390].rstrip()
                db.flush()
            proposed = propose_music_gen(
                song.id,
                MusicInput(
                    duration_seconds=min(360, max(15, dur)),
                    instrumental=_is_ambient_instrumental,
                    license_evidence="Original workspace song lyrics and studio production rights",
                ),
                db,
                access,
                f"wf-audio-{uuid.uuid4().hex[:16]}",
            )
            return approve_music_gen(
                uuid.UUID(str(proposed["id"])),
                PaidApproval(acknowledge_paid_operation=True),
                db,
                access,
            )

        if stage_key == "images":
            _img_eng_clean = (image_engine or "").strip().lower()
            latest_sv_vid = db.scalar(
                select(SongVideo)
                .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
                .order_by(SongVideo.created_at.desc())
            )
            if latest_sv_vid:
                if _img_eng_clean:
                    latest_sv_vid.checkpoint = {**(latest_sv_vid.checkpoint or {}), "image_engine_override": _img_eng_clean}
                    db.commit()
                if latest_sv_vid.status in {"failed", "needs_reconciliation", "reconciled"}:
                    return resume_song_video(latest_sv_vid.id, db, access)
                if latest_sv_vid.status == "proposed":
                    return approve_song_video(
                        latest_sv_vid.id,
                        SongVideoApproval(
                            acknowledge_paid_operation=True,
                            acknowledge_external_transfer=True,
                            rights_reviewed=True,
                        ),
                        db,
                        access,
                    )
                if latest_sv_vid.status in {"approved", "generating", "rendering"}:
                    return {"status": latest_sv_vid.status, "message": "Image generation is already in progress"}

            # Ensure an approved master audio version exists (auto-approve draft master if ready)
            master = db.scalar(
                select(SongVersion)
                .where(
                    SongVersion.song_id == song.id,
                    SongVersion.workspace_id == access.workspace_id,
                    SongVersion.role == "master",
                )
                .order_by((SongVersion.status == "approved").desc(), SongVersion.version.desc())
            )
            if not master:
                raise HTTPException(
                    409,
                    "Generate Music / MP3 first (click the Music / MP3 stage) so images match the song's actual duration.",
                )
            if master.status != "approved":
                approve_song_version(master.id, db, access)

            sel = dict(plan.selection) if plan and isinstance(plan.selection, dict) else {}
            _pf_mv = str(sel.get("production_format") or "").strip().lower()
            _fc_mv = str(sel.get("format_category") or "").strip().lower()
            _is_suno_mv = (
                not _pf_mv.startswith(("doc_", "tour_", "movie_", "webseries_", "story_"))
                and _fc_mv not in {"documentary", "movies", "webseries", "storytelling"}
            )
            # Audio-First Layer 3 (Music Videos & Concerts ONLY — never touches Documentaries, Short Films, or Webseries!):
            # Reuses the Audio-Directed Layer 3 plan already run in the Music / MP3 tab (or generates it if not run yet).
            if _is_suno_mv and plan is not None and master and master.asset_id:
                _cached_l3 = _run_audio_directed_layer3_for_song(db, song, plan, master, force=False)
                if isinstance(_cached_l3, dict) and isinstance(_cached_l3.get("shots"), list) and _cached_l3["shots"]:
                    sel["image_count"] = len(_cached_l3["shots"])
                    if _cached_l3.get("actual_duration_sec"):
                        sel["target_duration_seconds"] = max(15, int(round(float(_cached_l3["actual_duration_sec"]))))

            allowed_fields = set(SongVideoInput.model_fields.keys())
            video_kwargs = {k: v for k, v in sel.items() if k in allowed_fields}
            if image_style:
                video_kwargs["image_style"] = image_style
            if spiritual_image_engine:
                video_kwargs["spiritual_image_engine"] = spiritual_image_engine
            if spiritual_visual_mode:
                video_kwargs["spiritual_visual_mode"] = spiritual_visual_mode
            if deity_reference_asset_id:
                video_kwargs["deity_reference_asset_id"] = deity_reference_asset_id
            if _img_eng_clean in {"gemini", "z_image", "flux_ultra"}:
                video_kwargs["spiritual_image_engine"] = _img_eng_clean
            video_kwargs["song_version_id"] = master.id
            proposed = propose_song_video(
                song.id,
                SongVideoInput(**video_kwargs),
                db,
                access,
                f"wf-video-{uuid.uuid4().hex[:16]}",
            )
            if _img_eng_clean:
                _new_sv_row = db.get(SongVideo, uuid.UUID(str(proposed["id"])))
                if _new_sv_row:
                    _new_sv_row.checkpoint = {**(_new_sv_row.checkpoint or {}), "image_engine_override": _img_eng_clean}
                    db.commit()
            return approve_song_video(
                uuid.UUID(str(proposed["id"])),
                SongVideoApproval(
                    acknowledge_paid_operation=True,
                    acknowledge_external_transfer=True,
                    rights_reviewed=True,
                ),
                db,
                access,
            )

        if stage_key == "video":
            latest_sv_vid = db.scalar(
                select(SongVideo)
                .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
                .order_by(SongVideo.created_at.desc())
            )
            if not latest_sv_vid:
                raise HTTPException(409, "Run the Images stage first to generate storyboard images.")
            # If this was a still-photo concert video and user clicks 'Start / run Video Clips step',
            # mark checkpoint['upgraded_to_motion']=True (payload is immutable once approved in PG trigger!)
            # and switch status to storyboard_review so plan_motion + approve_motion run cleanly!
            _opts_v_cur = dict((latest_sv_vid.payload or {}).get("options") or {})
            if _opts_v_cur.get("video_type") == "still" and not (latest_sv_vid.checkpoint or {}).get("upgraded_to_motion"):
                latest_sv_vid.checkpoint = {**(latest_sv_vid.checkpoint or {}), "upgraded_to_motion": True}
                if latest_sv_vid.status in {"ready", "rendering", "approved", "generating"}:
                    latest_sv_vid.status = "storyboard_review"
                db.commit()
            if motion_engine is not None or keyframe_chain is not None:
                cp_v = dict(latest_sv_vid.checkpoint or {})
                if motion_engine is not None and motion_engine in {"auto", "local_vastai", "ltx25", "omni12", "hybrid", "veo31", "kling25"}:
                    cp_v["motion_engine_override"] = motion_engine
                    # Prune stale pending tasks from a different provider when switching motion engines
                    existing_mt = dict(cp_v.get("motion_tasks") or {})
                    if existing_mt:
                        if motion_engine in {"local_vastai", "ltx25"}:
                            existing_mt = {
                                k: v for k, v in existing_mt.items()
                                if isinstance(v, dict) and (v.get("provider") == "local_vastai" or v.get("model") == "local-vastai/ltx2.5")
                            }
                        elif motion_engine in {"kling25", "veo31", "hybrid"}:
                            existing_mt = {
                                k: v for k, v in existing_mt.items()
                                if not (isinstance(v, dict) and (v.get("provider") in {"gemini_omni", "local_vastai"} or v.get("model") in {"gemini-omni-1.2-flash", "local-vastai/ltx2.5"}))
                            }
                            cp_v.pop("omni_retries", None)
                        elif motion_engine == "omni12":
                            existing_mt = {
                                k: v for k, v in existing_mt.items()
                                if isinstance(v, dict) and (v.get("provider") == "gemini_omni" or v.get("model") == "gemini-omni-1.2-flash")
                            }
                        cp_v["motion_tasks"] = existing_mt
                if keyframe_chain is not None:
                    cp_v["keyframe_chain_enabled"] = bool(keyframe_chain)
                latest_sv_vid.checkpoint = cp_v
                db.commit()
            if latest_sv_vid.status in {"failed", "needs_reconciliation", "reconciled", "stopped"}:
                return resume_song_video(latest_sv_vid.id, db, access)
            if latest_sv_vid.status == "storyboard_review":
                if not (latest_sv_vid.motion or {}).get("provider"):
                    plan_motion(latest_sv_vid.id, MotionPlanInput(), db, access)
                if (latest_sv_vid.motion or {}).get("approved"):
                    # Already approved earlier (e.g. after worker restart) — re-queue cleanly on render-worker!
                    from datetime import datetime, timezone
                    latest_sv_vid.checkpoint = {**(latest_sv_vid.checkpoint or {}), "stage": "motion", "upgraded_to_motion": True}
                    latest_sv_vid.status = "approved"
                    from musicstudio.models import Job as _VidJob
                    _j_vid = db.get(_VidJob, latest_sv_vid.id)
                    if _j_vid:
                        _j_vid.status = "queued"
                        _j_vid.queue = "render"
                        _j_vid.attempts = 0
                        _j_vid.error = None
                        _j_vid.lease_until = None
                        _j_vid.next_dispatch_at = datetime.now(timezone.utc)
                    db.commit()
                    return {"id": str(latest_sv_vid.id), "status": "approved"}
                return approve_motion(
                    latest_sv_vid.id,
                    MotionApproval(
                        acknowledge_paid_operation=True,
                        acknowledge_external_transfer=True,
                        storyboard_and_cast_reviewed=True,
                        rights_reviewed=True,
                    ),
                    db,
                    access,
                )
            if latest_sv_vid.status in {"approved", "generating", "rendering"}:
                return {"status": latest_sv_vid.status, "message": "Video generation is already in progress"}
            return {"status": latest_sv_vid.status, "message": "Video is already ready"}

        if stage_key == "lipsync":
            latest_sv_vid = db.scalar(
                select(SongVideo)
                .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
                .order_by(SongVideo.created_at.desc())
            )
            if not latest_sv_vid:
                raise HTTPException(409, "Run Images and Video Clips first before Lip-Sync.")
            if latest_sv_vid.status in {"clips_review", "ready", "failed", "needs_reconciliation", "reconciled"}:
                from datetime import datetime, timezone
                from musicstudio.models import Job

                _cp_pp = dict(latest_sv_vid.checkpoint or {})
                _cp_pp["lipsync_approved"] = True
                _cp_pp["post_processing_approved"] = True
                _cp_pp["assemble_approved"] = False
                _cp_pp.pop("choreographed_master_sig", None)
                latest_sv_vid.checkpoint = _cp_pp
                latest_sv_vid.status = "generating"
                latest_sv_vid.error = None
                job = db.get(Job, latest_sv_vid.id)
                if job:
                    job.status = "queued"
                    job.attempts = 0
                    job.error = None
                    job.lease_until = None
                    job.next_dispatch_at = datetime.now(timezone.utc)
                db.commit()
                return {"status": "generating", "message": "Started Post-Processing (Camera Cuts & Kling LipSync)"}
            if latest_sv_vid.status in {"approved", "generating", "rendering"}:
                return {"status": latest_sv_vid.status, "message": "Lip-sync step is already in progress"}
            if latest_sv_vid.status == "storyboard_review":
                raise HTTPException(409, "Complete the Video Clips stage first before starting Lip-Sync.")
            return {"status": latest_sv_vid.status, "message": "Lip-sync shots are already complete"}

        if stage_key == "extended":
            from datetime import datetime, timezone
            from musicstudio.models import Job

            latest_sv_ext = db.scalar(
                select(SongVideo)
                .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
                .order_by(SongVideo.created_at.desc())
            )
            if not latest_sv_ext or not latest_sv_ext.video_asset_id:
                raise HTTPException(409, "Finish the Assemble 4K stage first before creating an Extended Broadcast.")
            plan_sel_ext = (plan.selection or {}) if plan and isinstance(plan.selection, dict) else {}
            mins = target_minutes or int(plan_sel_ext.get("extended_broadcast_minutes") or 15)
            mins = max(5, min(180, mins))
            ext_job_id = uuid.uuid4()
            db.add(
                Job(
                    id=ext_job_id,
                    workspace_id=access.workspace_id,
                    created_by_user_id=access.user_id,
                    idempotency_key=f"extended-broadcast-{ext_job_id.hex}",
                    kind="extended_broadcast",
                    queue="render",
                    status="queued",
                    payload={"song_video_id": str(latest_sv_ext.id), "target_minutes": mins},
                )
            )
            latest_sv_ext.checkpoint = {
                **(latest_sv_ext.checkpoint or {}),
                "extended_broadcast": {
                    "status": "queued",
                    "job_id": str(ext_job_id),
                    "target_minutes": mins,
                    "started_at": datetime.now(timezone.utc).isoformat(),
                    "error": None,
                },
            }
            db.commit()
            return {"status": "queued", "job_id": str(ext_job_id), "target_minutes": mins}

        if stage_key == "assemble":
            latest_sv_vid = db.scalar(
                select(SongVideo)
                .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
                .order_by(SongVideo.created_at.desc())
            )
            if not latest_sv_vid:
                raise HTTPException(409, "Complete Images and Video Clips before running 4K Assembly.")
            if (
                title_overlay_text is not None
                or smart_clip_extension is not None
                or any(v is not None for v in (ai_foley, beat_sync, speed_ramp, cinemascope_239, title_cards, color_match, impact_physics, burn_subtitles, show_chapter_labels, story_order_forward))
            ):
                cp_ov_upd = dict(latest_sv_vid.checkpoint or {})
                if title_overlay_text is not None:
                    cp_ov_upd["title_overlay_text_override"] = title_overlay_text.strip()
                if smart_clip_extension is not None:
                    cp_ov_upd["smart_clip_extension_override"] = bool(smart_clip_extension)
                fin_upd = dict(cp_ov_upd.get("cinema_finishing") or {})
                if ai_foley is not None:
                    fin_upd["ai_foley"] = bool(ai_foley)
                if beat_sync is not None:
                    fin_upd["beat_sync"] = bool(beat_sync)
                if speed_ramp is not None:
                    fin_upd["speed_ramp"] = bool(speed_ramp)
                if cinemascope_239 is not None:
                    fin_upd["cinemascope_239"] = bool(cinemascope_239)
                if title_cards is not None:
                    fin_upd["title_cards"] = bool(title_cards)
                if color_match is not None:
                    fin_upd["color_match"] = bool(color_match)
                if impact_physics is not None:
                    fin_upd["impact_physics"] = bool(impact_physics)
                if burn_subtitles is not None:
                    fin_upd["burn_subtitles"] = bool(burn_subtitles)
                if show_chapter_labels is not None:
                    fin_upd["show_chapter_labels"] = bool(show_chapter_labels)
                if story_order_forward is not None:
                    fin_upd["story_order_forward"] = bool(story_order_forward)
                cp_ov_upd["cinema_finishing"] = fin_upd
                latest_sv_vid.checkpoint = cp_ov_upd
                db.commit()
            if latest_sv_vid.status in {"approved", "generating", "rendering"}:
                return {"status": latest_sv_vid.status, "message": "4K assembly is already in progress"}
            if latest_sv_vid.status in {"failed", "needs_reconciliation", "reconciled"}:
                latest_sv_vid.checkpoint = {**(latest_sv_vid.checkpoint or {}), "assemble_approved": True}
                db.commit()
                return resume_song_video(latest_sv_vid.id, db, access)
            if latest_sv_vid.status in {"ready", "clips_review"}:
                # Local-only FFmpeg 4K assembly / re-assembly ($0 provider cost)
                from datetime import datetime, timezone
                from musicstudio.models import Job

                latest_sv_vid.checkpoint = {**(latest_sv_vid.checkpoint or {}), "assemble_approved": True}
                latest_sv_vid.status = "rendering"
                latest_sv_vid.error = None
                job = db.get(Job, latest_sv_vid.id)
                if job:
                    job.status = "queued"
                    job.attempts = 0
                    job.error = None
                    job.lease_until = None
                    job.next_dispatch_at = datetime.now(timezone.utc)
                db.commit()
                return {"status": "rendering", "message": "Assembling 4K master locally"}
            raise HTTPException(409, "Finish generating Video Clips first before running 4K Assembly.")

        if stage_key == "youtube":
            from musicstudio.youtube_packaging import generate_youtube_package

            latest_sv_yt = db.scalar(
                select(SongVideo)
                .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
                .order_by(SongVideo.created_at.desc())
            )
            if not latest_sv_yt:
                raise HTTPException(409, "Finish the Assemble 4K stage first before generating YouTube packaging.")
            plan_sel_yt = (plan.selection or {}) if plan and isinstance(plan.selection, dict) else {}
            pkg = generate_youtube_package(db, song, latest_sv_yt, plan_sel_yt, package_language=package_language, channel_name=channel_name)
            return {"status": "ready", "youtube_package": pkg}

        if stage_key == "youtube_short":
            from datetime import datetime, timezone
            from musicstudio.models import Job

            latest_sv_sh = db.scalar(
                select(SongVideo)
                .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
                .order_by(SongVideo.created_at.desc())
            )
            if not latest_sv_sh or not latest_sv_sh.video_asset_id:
                raise HTTPException(409, "Finish Assemble 4K first before creating a 9:16 YouTube Short.")
            dur_s = max(10, min(60, int(short_seconds or 28)))
            sh_job_id = uuid.uuid4()
            db.add(
                Job(
                    id=sh_job_id,
                    workspace_id=access.workspace_id,
                    created_by_user_id=access.user_id,
                    idempotency_key=f"youtube-short-{sh_job_id.hex}",
                    kind="youtube_short",
                    queue="render",
                    status="queued",
                    payload={"song_video_id": str(latest_sv_sh.id), "duration_seconds": dur_s},
                )
            )
            latest_sv_sh.checkpoint = {
                **(latest_sv_sh.checkpoint or {}),
                "youtube_short": {
                    "status": "queued",
                    "job_id": str(sh_job_id),
                    "duration_seconds": dur_s,
                    "started_at": datetime.now(timezone.utc).isoformat(),
                    "error": None,
                },
            }
            db.commit()
            return {"status": "queued", "job_id": str(sh_job_id), "duration_seconds": dur_s}

        if stage_key == "youtube_upload":
            from datetime import datetime, timezone
            from musicstudio.models import Job, YouTubeChannel
            from musicstudio.youtube_packaging import generate_youtube_package

            latest_sv_up = db.scalar(
                select(SongVideo)
                .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
                .order_by(SongVideo.created_at.desc())
            )
            if not latest_sv_up:
                raise HTTPException(409, "Assemble 4K first before uploading to YouTube.")
            if not channel_id:
                raise HTTPException(422, "Select a connected YouTube channel first.")
            channel = db.scalar(
                select(YouTubeChannel).where(
                    YouTubeChannel.id == channel_id,
                    YouTubeChannel.workspace_id == access.workspace_id,
                    YouTubeChannel.status != "disconnected",
                )
            )
            if not channel:
                raise HTTPException(404, "Selected YouTube channel is not connected.")
            cp_cur = dict(latest_sv_up.checkpoint or {})
            plan_sel_up_chk = (plan.selection or {}) if plan and isinstance(plan.selection, dict) else {}
            _is_short_delivery = (
                str(plan_sel_up_chk.get("delivery_format") or cp_cur.get("delivery_format") or "long").strip().lower() == "short"
                or bool((cp_cur.get("youtube_short") or {}).get("is_native_short"))
            )
            vk = (video_kind or ("short" if _is_short_delivery else "long")).strip().lower()
            if _is_short_delivery and vk == "long":
                vk = "short"
            if vk not in {"long", "broadcast", "short"} and not vk.startswith("lang_"):
                raise HTTPException(422, "video_kind must be long, broadcast, short, or lang_<code >")
            priv = (privacy or "private").strip().lower()
            if priv not in {"private", "unlisted", "public"}:
                priv = "private"
            if vk == "short" and not (cp_cur.get("youtube_short") or {}).get("asset_id") and not (_is_short_delivery and latest_sv_up.video_asset_id):
                raise HTTPException(409, "Create the 9:16 YouTube Short first before uploading it.")
            if vk == "broadcast" and not (cp_cur.get("extended_broadcast") or {}).get("asset_id"):
                raise HTTPException(409, "Build an Extended Broadcast first before uploading it.")
            if vk.startswith("lang_"):
                _lc_up = vk[5:].strip().lower()
                if not ((cp_cur.get("language_editions") or {}).get(_lc_up) or {}).get("asset_id"):
                    raise HTTPException(409, f"Generate the '{_lc_up}' Language Edition first before uploading it.")
            if vk == "long" and not latest_sv_up.video_asset_id:
                raise HTTPException(409, "Finish Assemble 4K first before uploading the long video.")
            if not (cp_cur.get("youtube_package") or {}).get("primary_title"):
                plan_sel_up = (plan.selection or {}) if plan and isinstance(plan.selection, dict) else {}
                generate_youtube_package(db, song, latest_sv_up, plan_sel_up, package_language=package_language, channel_name=channel.title)
                db.refresh(latest_sv_up)
            upload_key = f"{vk}:{channel.id}"
            existing_ups = dict((latest_sv_up.checkpoint or {}).get("youtube_uploads") or {})
            existing_up = existing_ups.get(upload_key)
            if isinstance(existing_up, dict):
                st_ex = str(existing_up.get("status") or "")
                if st_ex in {"queued", "uploading"}:
                    raise HTTPException(409, f"Already uploading to {channel.title}. Please wait for it to finish.")
                if st_ex == "published":
                    if not replace_existing:
                        raise HTTPException(
                            409,
                            f"Already uploaded to {channel.title} ({existing_up.get('youtube_url') or existing_up.get('youtube_id')}). Choose Delete & Re-upload to replace it.",
                        )
                    old_yt_id = existing_up.get("youtube_id")
                    if old_yt_id:
                        try:
                            from musicstudio import youtube_client as yt

                            tok = yt.access_token(db, channel)
                            yt.request(tok, "DELETE", "/youtube/v3/videos", params={"id": str(old_yt_id)})
                        except Exception:
                            pass
            up_job_id = uuid.uuid4()
            db.add(
                Job(
                    id=up_job_id,
                    workspace_id=access.workspace_id,
                    created_by_user_id=access.user_id,
                    idempotency_key=f"youtube-upload-{up_job_id.hex}",
                    kind="youtube_workflow_upload",
                    queue="render",
                    status="queued",
                    payload={
                        "song_video_id": str(latest_sv_up.id),
                        "channel_id": str(channel.id),
                        "video_kind": vk,
                        "privacy": priv,
                        "upload_key": upload_key,
                    },
                )
            )
            ups = dict((latest_sv_up.checkpoint or {}).get("youtube_uploads") or {})
            ups[upload_key] = {
                "status": "queued",
                "job_id": str(up_job_id),
                "video_kind": vk,
                "privacy": priv,
                "channel_id": str(channel.id),
                "channel_title": channel.title,
                "progress_pct": 0,
                "started_at": datetime.now(timezone.utc).isoformat(),
                "error": None,
            }
            latest_sv_up.checkpoint = {**(latest_sv_up.checkpoint or {}), "youtube_uploads": ups}
            db.commit()
            return {"status": "queued", "job_id": str(up_job_id), "video_kind": vk, "channel": channel.title}

        raise HTTPException(422, f"Stage '{stage_key}' cannot be auto-run inline")
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(500, f"{type(exc).__name__}: {exc}") from None


@router.post("/songs/{song_id}/workflow/audio/{version_id}/select")
def select_workflow_audio_version(
    song_id: uuid.UUID, version_id: uuid.UUID, db: DB, access: Tenant
):
    """Select which Suno / audio variation is the active approved master for this song."""
    access.require()
    song = scoped(db, Song, song_id, access)
    chosen = scoped(db, SongVersion, version_id, access, True)
    if chosen.song_id != song.id:
        raise HTTPException(404, "Audio version does not belong to this song")
    if chosen.status not in {"draft", "approved"} or not chosen.asset_id:
        raise HTTPException(409, "Selected audio version is not ready to use")
    from sqlalchemy import text as _sql_text
    from musicstudio.models import Production

    others = list(
        db.scalars(
            select(SongVersion).where(
                SongVersion.song_id == song.id,
                SongVersion.workspace_id == access.workspace_id,
                SongVersion.id != chosen.id,
                SongVersion.status == "approved",
            )
        )
    )
    if others:
        db.execute(_sql_text("SET LOCAL musicstudio.authorized_purge = 'on'"))
        for other in others:
            other.status = "draft"
    chosen.status = "approved"
    # Update any linked Production or in-progress/un-assembled SongVideo for this song to point at the newly selected master
    for prod in db.scalars(
        select(Production).where(
            Production.song_id == song.id,
            Production.workspace_id == access.workspace_id,
        )
    ):
        prod.song_version_id = chosen.id
    for sv in db.scalars(
        select(SongVideo).where(
            SongVideo.song_id == song.id,
            SongVideo.workspace_id == access.workspace_id,
            SongVideo.status != "ready",
        )
    ):
        if sv.status == "proposed":
            sv.song_version_id = chosen.id
        else:
            # Approved SongVideo rows enforce immutability on song_version_id via DB trigger;
            # store the newly selected master in checkpoint so Assemble 4K muxes it cleanly!
            sv.checkpoint = {**(sv.checkpoint or {}), "override_song_version_id": str(chosen.id)}
    db.commit()
    # Automatically run/refresh Audio-Directed Layer 3 for Suno Music Videos & Concerts right inside Music / MP3!
    plan_sel = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
        .limit(1)
    )
    l3_out = _run_audio_directed_layer3_for_song(db, song, plan_sel, chosen, force=True)
    return {
        "selected_version_id": str(chosen.id),
        "version": chosen.version,
        "status": chosen.status,
        "audio_director_shots": len((l3_out or {}).get("shots") or []),
        "actual_duration_sec": (l3_out or {}).get("actual_duration_sec"),
    }


@router.post("/songs/{song_id}/workflow/audio/analyze-shots")
def analyze_workflow_audio_shots(song_id: uuid.UUID, db: DB, access: Tenant):
    """Run or refresh Audio-Directed Shot Plan (Layer 3) directly from the active Suno MP3 inside the Music / MP3 tab."""
    access.require()
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
        .limit(1)
    )
    if not plan:
        raise HTTPException(404, "No creative plan found for this song")
    master = db.scalar(
        select(SongVersion)
        .where(
            SongVersion.song_id == song.id,
            SongVersion.workspace_id == access.workspace_id,
            SongVersion.asset_id.is_not(None),
        )
        .order_by((SongVersion.status == "approved").desc(), SongVersion.version.desc())
        .limit(1)
    )
    if not master or not master.asset_id:
        raise HTTPException(409, "No ready Suno MP3 found for this song yet")
    l3_out = _run_audio_directed_layer3_for_song(db, song, plan, master, force=True)
    if not l3_out or not l3_out.get("shots"):
        raise HTTPException(502, "Audio-Directed Shot Plan could not be generated from the MP3 — check Gemini API key")
    return {
        "mode": l3_out.get("mode"),
        "actual_duration_sec": l3_out.get("actual_duration_sec"),
        "shot_count": len(l3_out.get("shots") or []),
        "edl_cut_count": len(l3_out.get("edl") or []),
    }


@router.get("/songs/{song_id}/workflow/ypp-authorship-proof")
def download_ypp_authorship_proof(song_id: uuid.UUID, db: DB, access: Tenant):
    """Export a timestamped Markdown YPP Authorship & Creative Process Dossier proving human direction,
    plot outlines, structural variation, archival research, casting decisions, and script iterations."""
    from fastapi.responses import PlainTextResponse

    access.require()
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
        .limit(1)
    )
    sel = (plan.selection or {}) if plan else {}
    cp = (plan.checkpoint or {}) if plan else {}
    eff = (plan.effective or {}) if plan else {}
    lines = [
        f"# YPP Creative Authorship & Production Trail — {song.title}",
        "",
        f"- **Song / Production ID:** `{song.id}`",
        f"- **Created At (UTC):** `{song.created_at.isoformat() if song.created_at else ''}`",
        f"- **Format Category:** `{sel.get('format_category') or ''}` / `{sel.get('production_format') or ''}`",
        f"- **Language & Culture:** `{sel.get('language') or ''}` · `{sel.get('culture') or sel.get('country') or ''}`",
        f"- **Rotated Narrative Structure:** `{cp.get('narrative_structure_name') or 'Original Custom Structure'}` (`{cp.get('narrative_structure_id') or ''}`)",
    ]
    if cp.get("concert_venue_name"):
        lines.append(f"- **Concert Venue & Setting:** `{cp.get('concert_venue_name')}`")
    lines.append("")
    lines.append("## 1. Original Producer Inputs & Plot Direction")
    if sel.get("custom_theme"):
        lines.extend(["### Concept / Theme Notes", str(sel.get("custom_theme")), ""])
    if sel.get("scene_beats_outline"):
        lines.extend(["### Producer Scene-by-Scene Beats & Twists", str(sel.get("scene_beats_outline")), ""])
    if sel.get("reference_sources"):
        lines.extend(["### Producer Primary Reference Notes", str(sel.get("reference_sources")), ""])
    rag = cp.get("primary_source_rag")
    if isinstance(rag, dict) and rag.get("sources"):
        lines.append("## 2. Grounded Primary Archival Sources (Non-Wikipedia)")
        for src in rag["sources"]:
            lines.append(f"- {src}")
        lines.append("")
    p_steps = cp.get("pipeline_steps") or []
    if p_steps:
        lines.append("## 3. Timestamped Script & Direction Iterations")
        for st in p_steps:
            if isinstance(st, dict):
                lines.append(
                    f"- **{st.get('label') or st.get('key')}** (`{st.get('status')}` · "
                    f"{st.get('started_at') or ''} -> {st.get('finished_at') or ''}): {st.get('summary') or ''}"
                )
        lines.append("")
    if eff.get("song_lyrics"):
        lines.extend(["## 4. Final Approved Lyrics / Narration Script", "```", str(eff.get("song_lyrics")), "```", ""])
    shots = (cp.get("audio_directed_choreography_plan") or eff.get("choreography_plan") or [])
    if shots:
        lines.append(f"## 5. Final Directed Shot-by-Shot Plan ({len(shots)} shots)")
        for i_s, sh in enumerate(shots, start=1):
            if isinstance(sh, dict):
                dur = sh.get("clip_duration_seconds") or sh.get("duration_seconds") or ""
                dlg = sh.get("dialogue_line") or sh.get("sung_lyrics") or ""
                lines.append(
                    f"{i_s}. **({dur}s)** {str(sh.get('image_prompt') or '')[:260]}"
                    + (f" — *Line: \"{dlg}\"*" if dlg else "")
                )
        lines.append("")
    safe_name = "".join(c if c.isalnum() or c in "-_" else "_" for c in (song.title or "production"))[:60]
    return PlainTextResponse(
        content="\n".join(lines),
        media_type="text/markdown; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="ypp-authorship-proof-{safe_name}.md"'},
    )


@router.delete("/songs/{song_id}/workflow/audio/{version_id}")
def delete_audio_version(song_id: uuid.UUID, version_id: uuid.UUID, db: DB, access: Tenant):
    """Delete a single non-selected MP3 variation for a song."""
    from sqlalchemy import text as _sql_text
    from musicstudio.models import AudioAnalysis, Production

    access.require()
    song = scoped(db, Song, song_id, access)
    target = scoped(db, SongVersion, version_id, access, True)
    if target.song_id != song.id:
        raise HTTPException(404, "Audio version does not belong to this song")
    if target.status == "approved":
        raise HTTPException(409, "Switch 'Use this version' to another track before deleting the active track.")
    linked_sv = db.scalar(
        select(SongVideo).where(
            SongVideo.song_version_id == target.id,
            SongVideo.workspace_id == access.workspace_id,
        )
    )
    if linked_sv:
        raise HTTPException(
            409,
            "This original MP3 is referenced by an existing Video/Images record (keep it until Images/Video are cleared).",
        )
    db.execute(_sql_text("SET LOCAL musicstudio.authorized_purge = 'on'"))
    for aa in db.scalars(
        select(AudioAnalysis).where(
            AudioAnalysis.song_version_id == target.id,
            AudioAnalysis.workspace_id == access.workspace_id,
        )
    ).all():
        db.delete(aa)
    for prod in db.scalars(
        select(Production).where(
            Production.song_version_id == target.id,
            Production.workspace_id == access.workspace_id,
        )
    ).all():
        prod.song_version_id = None
    db.flush()
    db.delete(target)
    db.commit()
    return {"deleted_version_id": str(version_id)}


@router.post("/songs/{song_id}/workflow/stop/{stage_key}")
def stop_workflow_stage(song_id: uuid.UUID, stage_key: str, db: DB, access: Tenant):
    """Stop / cancel any active workflow stage (Song, Audio, Images, Video Clips, Lip-Sync, Assemble 4K, Extended Broadcast) so it can be cleanly restarted or resumed."""
    from musicstudio.models import Job
    from musicstudio.music import budget

    access.require()
    song = scoped(db, Song, song_id, access, True)

    def _cancel_job(job_id: uuid.UUID | None) -> None:
        if not job_id:
            return
        j = db.get(Job, job_id)
        if j and j.workspace_id == access.workspace_id and j.status in {"queued", "running"}:
            j.status = "cancelled"
            j.error = "Stopped by user"
            j.lease_until = None

    if stage_key == "song":
        plan = db.scalar(
            select(CreativePlan)
            .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
            .order_by(CreativePlan.created_at.desc())
        )
        if not plan:
            raise HTTPException(404, "No creative plan found for this song")
        _cancel_job(plan.id)
        rem = int((plan.checkpoint or {}).get("remaining") or 0)
        if rem > 0:
            funds = budget(db, access.workspace_id)
            funds.reserved_microusd = max(0, funds.reserved_microusd - rem)
            plan.checkpoint = {**(plan.checkpoint or {}), "remaining": 0}
        plan.status = "failed"
        plan.error = "Stopped by user. Click Restart / Resume to run again."
        db.commit()
        return {"stopped": True, "stage": stage_key}

    if stage_key == "audio":
        mg = db.scalar(
            select(MusicGeneration)
            .where(MusicGeneration.song_id == song.id, MusicGeneration.workspace_id == access.workspace_id)
            .order_by(MusicGeneration.created_at.desc())
        )
        if not mg:
            raise HTTPException(404, "No music generation request found for this song")
        _cancel_job(mg.id)
        cp_mg = getattr(mg, "checkpoint", None)
        rem = int((cp_mg or {}).get("remaining") or 0) if isinstance(cp_mg, dict) else 0
        if rem > 0:
            funds = budget(db, access.workspace_id)
            funds.reserved_microusd = max(0, funds.reserved_microusd - rem)
            mg.checkpoint = {**cp_mg, "remaining": 0}
        mg.status = "failed"
        mg.error = "Stopped by user. Click Restart / Resume to generate again."
        db.commit()
        return {"stopped": True, "stage": stage_key}

    sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if not sv:
        raise HTTPException(404, "No video workflow found for this song")

    if stage_key == "extended":
        cp = dict(sv.checkpoint or {})
        ext = dict(cp.get("extended_broadcast") or {})
        jid = ext.get("job_id")
        if jid:
            try:
                _cancel_job(uuid.UUID(str(jid)))
            except Exception:
                pass
        ext["status"] = "failed"
        ext["error"] = "Stopped by user. Pick a duration and click Build extended broadcast to restart."
        cp["extended_broadcast"] = ext
        sv.checkpoint = cp
        db.commit()
        return {"stopped": True, "stage": stage_key}

    if stage_key == "youtube":
        cp = dict(sv.checkpoint or {})
        sh = dict(cp.get("youtube_short") or {})
        jid = sh.get("job_id")
        if jid:
            try:
                _cancel_job(uuid.UUID(str(jid)))
            except Exception:
                pass
        sh["status"] = "failed"
        sh["error"] = "Stopped by user. Click Create 9:16 YouTube Short to restart."
        cp["youtube_short"] = sh
        sv.checkpoint = cp
        db.commit()
        return {"stopped": True, "stage": stage_key}

    if stage_key in {"images", "video", "lipsync", "assemble"}:
        _cancel_job(sv.id)
        cp = dict(sv.checkpoint or {})
        cp["fal_task"] = None
        cp["sent"] = False
        sv.checkpoint = cp
        sv.status = "failed"
        sv.error = f"Stopped by user during {stage_key}. Completed images/clips are preserved — click Restart / Resume to continue."
        db.commit()
        return {"stopped": True, "stage": stage_key}

    raise HTTPException(422, f"Unsupported stage: {stage_key}")
@router.post("/songs/{song_id}/workflow/audio/upload", status_code=201)
async def upload_workflow_audio(
    song_id: uuid.UUID,
    request: Request,
    db: DB,
    access: Tenant,
    filename: str = Query(default="uploaded.mp3", max_length=200),
):
    """Upload a local MP3/WAV/FLAC/OGG/M4A directly onto the Song Workflow Music / MP3 stage (bypassing Suno)."""
    from pathlib import Path as _Path
    from sqlalchemy import func
    from musicstudio.models import Job
    from musicstudio.music import AUDIO_TYPES, MAX_UPLOAD, audit
    from musicstudio.services import checksum

    access.require()
    song = scoped(db, Song, song_id, access, True)
    raw_name = (filename or "uploaded.mp3").strip()
    ext = _Path(raw_name).suffix.lower()
    if ext not in AUDIO_TYPES:
        raise HTTPException(422, "Upload an MP3, WAV, FLAC, OGG, or M4A audio file")
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, "Audio upload limit is 64 MiB")
        buf.extend(chunk)
    data = bytes(buf)
    if not data:
        raise HTTPException(422, "Uploaded audio file is empty")

    next_ver = (
        db.scalar(select(func.max(SongVersion.version)).where(SongVersion.song_id == song.id)) or 0
    ) + 1
    sv = SongVersion(
        song_id=song.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        version=next_ver,
        role="master",
        filename=raw_name[:200],
        license_evidence="Uploaded audio master by workspace producer",
        status="processing",
    )
    db.add(sv)
    db.flush()

    asset_id = uuid.uuid4()
    key = f"workspaces/{access.workspace_id}/audio/{sv.id}{ext}"
    digest = storage().put(key, data)
    asset = Asset(
        id=asset_id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        logical_key=key,
        checksum=digest,
        size=len(data),
        media_type=AUDIO_TYPES[ext],
        source="manual-audio-upload",
    )
    db.add(asset)
    db.flush()
    sv.asset_id = asset.id

    job = Job(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        idempotency_key=checksum(("audio-upload:" + str(sv.id)).encode()),
        kind="audio_analyze",
        queue="generation",
        payload={"version_id": str(sv.id), "auto_approve": True},
    )
    db.add(job)
    db.flush()
    audit(db, access, "song.workflow_audio_uploaded", sv.id)
    db.commit()
    try:
        _up_plan = db.scalar(
            select(CreativePlan)
            .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
            .order_by(CreativePlan.created_at.desc())
            .limit(1)
        )
        if _up_plan is not None:
            _run_audio_directed_layer3_for_song(db, song, _up_plan, sv, force=True)
    except Exception:
        pass
    return {"version_id": str(sv.id), "asset_id": str(asset.id), "job_id": str(job.id), "status": "processing"}
@router.get("/workflow/deity-references")
def list_deity_references(db: DB, access: Tenant):
    """List saved deity/murti reference images (uploaded + Reference Library) in this workspace for exact sacred likeness."""
    rows = list(
        db.scalars(
            select(Asset)
            .where(Asset.workspace_id == access.workspace_id, Asset.source == "deity-reference")
            .order_by(Asset.created_at.desc())
            .limit(24)
        )
    )
    items = [
        {
            "id": str(a.id),
            "filename": a.logical_key.rsplit("/", 1)[-1],
            "media_type": a.media_type,
            "preview_url": f"/api/v1/workflow/deity-references/{a.id}",
            "created_at": a.created_at.isoformat() if a.created_at else None,
        }
        for a in rows
    ]
    seen_ids = {it["id"] for it in items}
    try:
        from musicstudio.reference_library import load_reference_index

        for ref in load_reference_index(access.workspace_id):
            rid = str(ref.get("id") or "")
            if not rid or rid in seen_ids:
                continue
            tags = [str(t) for t in (ref.get("tags") or []) if str(t).strip()]
            label = str(ref.get("title") or ref.get("filename") or rid[:8]).strip()
            tag_suffix = f" ({', '.join(tags[:2])})" if tags else ""
            items.append(
                {
                    "id": rid,
                    "filename": f"[Library] {label}{tag_suffix}",
                    "media_type": "image/png",
                    "preview_url": f"/api/v1/reference-library/image/{rid}",
                    "created_at": ref.get("created_at"),
                }
            )
            seen_ids.add(rid)
    except Exception:
        pass
    return items


@router.get("/workflow/deity-references/{asset_id}")
def get_deity_reference(asset_id: uuid.UUID, db: DB, access: Tenant):
    row = db.get(Asset, asset_id)
    if not row or row.workspace_id != access.workspace_id or row.source != "deity-reference":
        raise HTTPException(404, "Deity reference image not found")
    return file_response(row)


@router.post("/workflow/deity-references", status_code=201)
async def upload_deity_reference(
    request: Request,
    db: DB,
    access: Tenant,
    filename: str = Query(default="deity-reference.png", max_length=200),
):
    """Upload a deity/murti reference image (PNG/JPG/WEBP) for exact sacred face & likeness preservation."""
    from pathlib import Path as _Path

    access.require()
    ext = _Path((filename or "deity-reference.png").strip()).suffix.lower()
    allowed = {".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".webp": "image/webp"}
    if ext not in allowed:
        raise HTTPException(422, "Upload a PNG, JPG, or WEBP image")
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > 20 * 1024 * 1024:
            raise HTTPException(413, "Reference image limit is 20 MiB")
        buf.extend(chunk)
    data = bytes(buf)
    if not data:
        raise HTTPException(422, "Uploaded image is empty")
    asset_id = uuid.uuid4()
    safe_name = "".join(ch for ch in _Path(filename).stem[:60] if ch.isalnum() or ch in "-_ ") or "deity"
    key = f"workspaces/{access.workspace_id}/deity-references/{asset_id}-{safe_name}{ext}"
    digest = storage().put(key, data)
    row = Asset(
        id=asset_id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        logical_key=key,
        checksum=digest,
        size=len(data),
        media_type=allowed[ext],
        source="deity-reference",
    )
    db.add(row)
    db.commit()
    return {
        "id": str(row.id),
        "filename": row.logical_key.rsplit("/", 1)[-1],
        "media_type": row.media_type,
        "preview_url": f"/api/v1/workflow/deity-references/{row.id}",
    }


def _find_library_portraits(
    workspace_id: uuid.UUID, character_name: str, image_style: str, limit: int = 6
) -> tuple[dict | None, list[dict]]:
    """Return (best_style_match, all_matching_library_portraits) for this character."""
    from musicstudio.reference_library import find_matching_references

    char_clean = str(character_name or "").strip()
    if not char_clean:
        return None, []
    style_clean = str(image_style or "").strip().lower()
    style_tag = f"style:{style_clean}" if style_clean else ""
    candidates = find_matching_references(workspace_id, [char_clean], limit=16)
    style_matched: list[dict] = []
    other_matched: list[dict] = []
    for item in candidates:
        item_style = str(item.get("image_style") or "").strip().lower()
        item_tags_l = {str(t).strip().lower() for t in (item.get("tags") or [])}
        is_style_match = bool(style_clean and (item_style == style_clean or (style_tag and style_tag in item_tags_l)))
        rec = {
            "id": str(item.get("id") or ""),
            "title": str(item.get("title") or "Reference Portrait"),
            "tags": list(item.get("tags") or []),
            "image_style": item_style or (style_clean if is_style_match else ""),
            "style_matched": is_style_match,
            "preview_url": f"/api/v1/reference-library/{item.get('id')}/image",
        }
        if is_style_match:
            style_matched.append(rec)
        else:
            other_matched.append(rec)
    combined = (style_matched + other_matched)[:limit]
    return (style_matched[0] if style_matched else None), combined


_NON_CHAR_LABELS = {
    "vehicles",
    "vehicle",
    "props",
    "prop",
    "weapons",
    "weapon",
    "setting",
    "settings",
    "environment",
    "world",
    "lighting",
    "palette",
    "locked elaboration",
    "elaboration",
    "costume",
    "wardrobe",
    "atmosphere",
    "notes",
    "note",
    "chariot",
    "mounts",
    "mount",
}


def _parse_casting_characters(
    sel: dict,
    song_title: str,
    eff: dict | None = None,
    cp: dict | None = None,
) -> list[str]:
    import re as _re_pc

    raw = str(sel.get("deity_name") or "").strip()
    if raw:
        parts = [c.strip() for c in raw.split(",") if c.strip()]
        if parts:
            return parts[:8]
    # 1. Prefer structured characters[] extracted by Call 0 (ProductionBlueprint) when deity_name is blank
    bp = (cp or {}).get("production_blueprint") if isinstance(cp, dict) else None
    struct_chars = (cp or {}).get("characters") if isinstance(cp, dict) else None
    if not struct_chars and isinstance(bp, dict):
        struct_chars = bp.get("characters")
    iconic_assets = (cp or {}).get("iconic_assets") if isinstance(cp, dict) else None
    if not iconic_assets and isinstance(bp, dict):
        iconic_assets = bp.get("iconic_assets")
    extra_assets = [
        str(a).strip()
        for a in (iconic_assets or [])
        if str(a or "").strip()
    ][:3]
    if isinstance(struct_chars, list) and struct_chars:
        names = [
            str(c.get("name") or "").strip()
            for c in struct_chars
            if isinstance(c, dict) and str(c.get("name") or "").strip()
        ]
        for ea in extra_assets:
            if ea.lower() not in {n.lower() for n in names}:
                names.append(ea)
        if names:
            return names[:10]
    # 2. Fallback: auto-extract from Call 0 ProductionBlueprint or Call 1 protagonist_visual_bible text
    sources = [
        str((bp or {}).get("cast_wardrobe_and_props_bible") or "").strip() if isinstance(bp, dict) else "",
        str((eff or {}).get("protagonist_visual_bible") or "").strip() if isinstance(eff, dict) else "",
    ]
    extracted: list[str] = []
    seen_low: set[str] = set()
    for src in sources:
        if not src:
            continue
        # Match "CharacterName:" at start or after semicolon / newline / period
        for m in _re_pc.finditer(r"(?:^|[;\n\.]\s*)([A-Z][A-Za-z0-9'\- ]{1,32}):", src):
            name = m.group(1).strip()
            low = name.lower()
            if not name or low in _NON_CHAR_LABELS or low in seen_low:
                continue
            if len(name.split()) > 4:
                continue
            seen_low.add(low)
            extracted.append(name)
        if extracted:
            return extracted[:8]
    return [str(song_title or "").strip() or "Main Character"]


def _resolve_plan_image_style(sel: dict, eff: dict, cp: dict, override: str = "") -> str:
    for candidate in (
        override,
        cp.get("resolved_image_style"),
        eff.get("image_style"),
        sel.get("image_style"),
        eff.get("recommended_image_style"),
    ):
        val = str(candidate or "").strip()
        if val and val != "auto":
            return val
    return "mythological_vfx"


def _extract_character_bible_slice(
    protag_bible: str,
    char_name: str,
    all_chars: list[str],
    cp: dict | None = None,
) -> str:
    """Extract ONLY the target character's visual & demographic description from structured characters[] or protagonist_visual_bible."""
    import re as _re_cb

    target = str(char_name or "").strip()
    # 1. Prefer exact structured CharacterProfile from Call 0 (zero cross-character bleed!)
    bp = (cp or {}).get("production_blueprint") if isinstance(cp, dict) else None
    struct_chars = (cp or {}).get("characters") if isinstance(cp, dict) else None
    if not struct_chars and isinstance(bp, dict):
        struct_chars = bp.get("characters")
    if target and isinstance(struct_chars, list):
        t_low = target.lower()
        for ch in struct_chars:
            if not isinstance(ch, dict):
                continue
            cname = str(ch.get("name") or "").strip()
            if cname and (cname.lower() == t_low or t_low in cname.lower() or cname.lower() in t_low):
                demo_bits = [
                    str(ch.get("gender") or "").strip(),
                    str(ch.get("age") or "").strip(),
                    str(ch.get("race_ethnicity") or "").strip(),
                    str(ch.get("culture_and_era") or "").strip(),
                ]
                demo_str = ", ".join(b for b in demo_bits if b and b != "unspecified")
                parts = [
                    f"{cname} ({ch.get('billing', '')} · {ch.get('role', '')})".strip(" (·)") if (ch.get("billing") or ch.get("role")) else cname,
                    f"Type: {ch.get('species_or_type')}" if ch.get("species_or_type") else "",
                    f"Demographics: {demo_str}" if demo_str else "",
                    f"Appearance: {ch.get('physique_and_features')}" if ch.get("physique_and_features") else "",
                    f"Wardrobe & Ornaments: {ch.get('wardrobe_and_ornaments')}" if ch.get("wardrobe_and_ornaments") else "",
                    f"Props: {ch.get('signature_props')}" if ch.get("signature_props") else "",
                ]
                return ". ".join(p for p in parts if p)[:800]

    txt = str(protag_bible or "").strip()
    if not txt:
        return ""
    if len(all_chars) <= 1:
        return txt
    # Find key tokens for target char vs other chars (strip honorifics like Goddess/Lord/Shri)
    ignore = {"shri", "sri", "lord", "goddess", "saint", "baba", "devi", "mata", "king", "queen", "prince", "princess"}
    target_toks = [t for t in _re_cb.findall(r"[A-Za-z]+", char_name) if len(t) >= 3 and t.lower() not in ignore]
    if not target_toks:
        target_toks = [char_name.strip()]
    # Look for uppercase/colon section headers like 'RAVANA:' or 'SITA:' or 'JATAYU:'
    other_toks = [
        t
        for oc in all_chars
        if _char_key(oc) != _char_key(char_name)
        for t in _re_cb.findall(r"[A-Za-z]+", oc)
        if len(t) >= 3 and t.lower() not in ignore
    ]
    start_pat = _re_cb.compile(r"\b(?:" + "|".join(_re_cb.escape(t) for t in target_toks) + r")\s*:", _re_cb.IGNORECASE)
    m_start = start_pat.search(txt)
    if m_start:
        tail = txt[m_start.start() :]
        if other_toks:
            stop_pat = _re_cb.compile(r"\b(?:" + "|".join(_re_cb.escape(t) for t in other_toks) + r")\s*:", _re_cb.IGNORECASE)
            m_stop = stop_pat.search(tail, pos=len(m_start.group(0)))
            if m_stop:
                tail = tail[: m_stop.start()]
        return tail.strip()
    return ""


def _char_key(name: str) -> str:
    return " ".join(str(name or "").strip().lower().split())


@router.get("/songs/{song_id}/workflow/character-casting")
def get_character_casting(
    song_id: uuid.UUID,
    db: DB,
    access: Tenant,
    image_style: str = Query(default=""),
    character: str = Query(default=""),
):
    """Return multi-character casting state, auto-advancing to the next unapproved character until all are locked."""
    from musicstudio.reference_library import find_matching_references, load_reference_index

    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    sel = (plan.selection or {}) if plan and isinstance(plan.selection, dict) else {}
    eff = (plan.effective or {}) if plan and isinstance(plan.effective, dict) else {}
    cp = (plan.checkpoint or {}) if plan and isinstance(plan.checkpoint, dict) else {}

    eff_style = _resolve_plan_image_style(sel, eff, cp, image_style)

    characters = _parse_casting_characters(sel, song.title or "", eff, cp)
    by_char = dict(cp.get("casting_by_character") or {}) if isinstance(cp.get("casting_by_character"), dict) else {}
    idx_items = load_reference_index(access.workspace_id)
    idx_by_id = {str(it.get("id") or ""): it for it in idx_items}
    auto_attached = False
    style_tag_l = f"style:{eff_style.lower()}"

    # Build status roster for every character in the story; immediately auto-reuse existing same-style Reference Library matches
    char_roster: list[dict] = []
    first_unapproved: str | None = None
    for i_c, cname in enumerate(characters):
        ck = _char_key(cname)
        cstate = by_char.get(ck) if isinstance(by_char.get(ck), dict) else {}
        aid = str(cstate.get("approved_asset_id") or "").strip()
        # Backward compat: if only legacy top-level approved_casting_asset_id exists, attach to first character
        if not aid and i_c == 0 and not by_char:
            aid = str(cp.get("approved_casting_asset_id") or "").strip()
        found_it = idx_by_id.get(aid) if aid else None
        if not found_it:
            m_refs = find_matching_references(access.workspace_id, [cname], limit=12)
            _eff_l = eff_style.lower()
            _photoreal_styles = {"realistic", "realistic_grandeur", "mythological_vfx"}

            def _ref_rank(it: dict) -> tuple[int, int] | None:
                tags_l = {str(t).strip().lower() for t in (it.get("tags") or [])}
                istyle_l = str(it.get("image_style") or "").strip().lower()
                is_exact_style = (istyle_l == _eff_l) or (style_tag_l in tags_l)
                is_clean_studio = (
                    "studio-portrait" in tags_l
                    or "turnaround" in tags_l
                    or "character-sheet" in tags_l
                    or "clean studio" in str(it.get("title") or "").lower()
                )
                # Prefer clean studio turnaround/standing/closeup portraits over busy scene stills
                clarity_tier = (
                    0
                    if ("turnaround" in tags_l or "pose:standing" in tags_l)
                    else 1
                    if ("pose:closeup" in tags_l or is_clean_studio)
                    else 2
                )
                if is_exact_style:
                    return (0, clarity_tier)
                # Clean studio portraits are style-neutral live-action likeness anchors for grounded realistic styles;
                # for mythological_vfx in mythological world, require an explicit style:mythological_vfx divine-avatar reference
                # so grounded plain-robe portraits don't silently override grand divine mythological casting!
                _is_myth_w = str(sel.get("world") or "").strip().lower() == "mythological"
                if (
                    is_clean_studio
                    and _eff_l in _photoreal_styles
                    and not (_is_myth_w and _eff_l == "mythological_vfx")
                    and (not istyle_l or istyle_l in _photoreal_styles)
                ):
                    return (1, clarity_tier)
                return None

            ranked_refs = [(_ref_rank(it), it) for it in m_refs]
            ranked_refs = [(rk, it) for rk, it in ranked_refs if rk is not None]
            ranked_refs.sort(key=lambda pair: pair[0])
            best_m = ranked_refs[0][1] if ranked_refs else None
            if best_m and best_m.get("id"):
                aid = str(best_m["id"])
                found_it = idx_by_id.get(aid) or best_m
                by_char[ck] = {
                    **cstate,
                    "approved_asset_id": aid,
                    "logical_key": f"workspaces/{access.workspace_id}/reference_library/{aid}.png",
                }
                auto_attached = True
        if not found_it and first_unapproved is None:
            first_unapproved = cname
        char_roster.append(
            {
                "name": cname,
                "approved": bool(found_it),
                "approved_asset_id": aid if found_it else "",
                "preview_url": f"/api/v1/reference-library/{aid}/image" if found_it else "",
            }
        )
    if auto_attached and plan is not None:
        plan.checkpoint = {**(plan.checkpoint or {}), "casting_by_character": by_char}
        cp = dict(plan.checkpoint)
        db.commit()

    req_char = character.strip()
    if req_char and any(_char_key(c) == _char_key(req_char) for c in characters):
        char_name = next(c for c in characters if _char_key(c) == _char_key(req_char))
    else:
        char_name = first_unapproved or characters[0]

    active_ck = _char_key(char_name)
    active_state = by_char.get(active_ck) if isinstance(by_char.get(active_ck), dict) else {}

    _is_sp_cast = (
        str(sel.get("format_category") or "") == "spiritual"
        or str(sel.get("production_format") or "").startswith("spiritual_")
        or bool(str(sel.get("deity_name") or "").strip())
    )
    rec_engine = "gemini" if _is_sp_cast else "z_image"
    protag_bible = str(eff.get("protagonist_visual_bible") or "").strip()
    lib_match, lib_matches = _find_library_portraits(access.workspace_id, char_name, eff_style)

    approved = None
    approved_id = str(active_state.get("approved_asset_id") or "").strip()
    if not approved_id and _char_key(char_name) == _char_key(characters[0]) and not by_char:
        approved_id = str(cp.get("approved_casting_asset_id") or "").strip()
    if approved_id:
        found = idx_by_id.get(approved_id)
        if found:
            approved = {
                "id": approved_id,
                "title": str(found.get("title") or char_name),
                "tags": list(found.get("tags") or []),
                "image_style": str(found.get("image_style") or eff_style),
                "preview_url": f"/api/v1/reference-library/{approved_id}/image",
            }

    raw_cands = (
        active_state.get("candidates")
        if isinstance(active_state.get("candidates"), list)
        else (
            cp.get("casting_candidates")
            if (_char_key(char_name) == _char_key(characters[0]) and not by_char and isinstance(cp.get("casting_candidates"), list))
            else []
        )
    )
    cands = [
        {
            "id": str(c.get("id") or ""),
            "label": str(c.get("label") or "Portrait"),
            "preview_url": f"/api/v1/songs/{song.id}/workflow/character-casting/preview/{c.get('id')}",
            "recommended": bool(c.get("recommended")),
            "recommendation_reason": str(c.get("recommendation_reason") or ""),
        }
        for c in raw_cands
        if isinstance(c, dict) and c.get("id")
    ]
    likeness_type = str(eff.get("character_likeness_type") or "").strip()
    if likeness_type not in {"real_historical_figure", "mythological_or_fictional"}:
        _low_c = char_name.lower()
        likeness_type = (
            "real_historical_figure"
            if any(k in _low_c for k in ("sai baba", "saibaba", "shirdi", "vivekananda", "ramana", "gandhi", "mother teresa", "paramahansa"))
            else "mythological_or_fictional"
        )
    # Build distinct saved actors from Reference Library so any new character name can alias an existing actor ($0: reuses portraits, 4-angle turnaround & voice!)
    from musicstudio.reference_library import load_reference_index as _load_ref_actors

    _all_ref_items = _load_ref_actors(access.workspace_id)
    _voice_by_actor_low: dict[str, dict] = {}
    try:
        _recent_v_plans = list(
            db.scalars(
                select(CreativePlan)
                .where(CreativePlan.workspace_id == access.workspace_id)
                .order_by(CreativePlan.created_at.desc())
                .limit(25)
            )
        )
        for _vp in _recent_v_plans:
            _vcp = _vp.checkpoint if isinstance(_vp.checkpoint, dict) else {}
            _cv_map = _vcp.get("character_voices") if isinstance(_vcp.get("character_voices"), dict) else {}
            for _vn, _vv in _cv_map.items():
                _vlow = str(_vn or "").strip().lower()
                if _vlow and _vlow not in _voice_by_actor_low and isinstance(_vv, dict) and (_vv.get("voice") or _vv.get("voice_id")):
                    _voice_by_actor_low[_vlow] = _vv
    except Exception:
        pass

    _actor_groups: dict[str, dict] = {}
    _skip_tags = {"character-casting", "studio-portrait", "studio-turnaround", "studio-clean", "auto-cast"}
    for _ri in _all_ref_items:
        _rid = str(_ri.get("id") or "").strip()
        if not _rid:
            continue
        _rtags = [str(t or "").strip() for t in (_ri.get("tags") or []) if str(t or "").strip()]
        _rtags_low = {t.lower() for t in _rtags}
        if _rtags_low & {"concert", "concert-member", "concert-turnaround", "band-collage"}:
            continue
        _sq = str(_ri.get("search_query") or "").strip()
        if not _sq:
            _sq = next((t for t in _rtags if not t.lower().startswith("style:") and t.lower() not in _skip_tags), "")
        if not _sq:
            _sq = str(_ri.get("title") or "").split("(")[0].strip()
        if not _sq:
            continue
        _ak = _sq.lower()
        _is_ta = any(t.lower() in {"studio-portrait", "studio-turnaround", "studio-clean"} for t in _rtags) or "clean studio" in str(_ri.get("title") or "").lower()
        grp = _actor_groups.setdefault(
            _ak,
            {
                "actor_name": _sq,
                "asset_id": _rid,
                "preview_url": f"/api/v1/reference-library/{_rid}/image",
                "turnaround_ids": [],
                "voice_label": str((_voice_by_actor_low.get(_ak) or {}).get("label") or ""),
                "voice_id": str((_voice_by_actor_low.get(_ak) or {}).get("voice_id") or ""),
            },
        )
        if _is_ta:
            if _rid not in grp["turnaround_ids"]:
                grp["turnaround_ids"].append(_rid)
        else:
            # Prefer non-turnaround hero portrait as primary thumbnail
            if grp["asset_id"] in grp["turnaround_ids"]:
                grp["asset_id"] = _rid
                grp["preview_url"] = f"/api/v1/reference-library/{_rid}/image"

    library_actors = [
        {
            "actor_name": g["actor_name"],
            "asset_id": g["asset_id"],
            "preview_url": g["preview_url"],
            "turnaround_count": len(g["turnaround_ids"]),
            "voice_label": g["voice_label"],
            "voice_id": g["voice_id"],
        }
        for g in _actor_groups.values()
    ][:24]
    _aliases_map = cp.get("character_aliases") if isinstance(cp.get("character_aliases"), dict) else {}

    _is_concert_cast = str((sel or {}).get("production_format") or "").strip().lower() == "concert"
    _cc_aid_cast = str(cp.get("concert_collage_asset_id") or "").strip()
    _bp_cast = cp.get("production_blueprint") if isinstance(cp.get("production_blueprint"), dict) else {}
    _auto_band_cast = cp.get("auto_saved_band") if isinstance(cp.get("auto_saved_band"), dict) else {}
    _band_name_cast = str(_auto_band_cast.get("name") or _bp_cast.get("band_name") or "").strip()
    _cc_cands_raw = cp.get("concert_collage_candidates") if isinstance(cp.get("concert_collage_candidates"), list) else []
    _cc_cands = [
        {
            "id": str(c.get("id") or ""),
            "label": str(c.get("label") or "Band Collage"),
            "engine": str(c.get("engine") or "gemini"),
            "preview_url": f"/api/v1/songs/{song.id}/workflow/concert-collage/candidates/{c.get('id')}",
        }
        for c in _cc_cands_raw
        if isinstance(c, dict) and c.get("id")
    ]
    _cc_members_raw = cp.get("concert_band_members") if isinstance(cp.get("concert_band_members"), list) else []
    if _is_concert_cast and _band_name_cast and not _cc_members_raw:
        # Auto-hydrate saved band members from Reference Library ($0, 0s) when reusing an existing band!
        try:
            _band_tag_h = _band_name_cast.lower()
            _ref_idx_h = load_reference_index(access.workspace_id)
            _saved_h: dict[str, dict] = {}
            _saved_ta_h: dict[str, dict] = {}
            for _it_h in _ref_idx_h:
                if not isinstance(_it_h, dict):
                    continue
                _tags_h = [str(t).lower() for t in (_it_h.get("tags") or [])]
                if _band_tag_h not in _tags_h:
                    continue
                if "concert-turnaround" in _tags_h:
                    for _t_h in _tags_h:
                        if _t_h not in {_band_tag_h, "concert-turnaround", "concert-member", "concert"} and _t_h not in _saved_ta_h:
                            _saved_ta_h[_t_h] = _it_h
                if "concert-member" in _tags_h:
                    for _t_h in _tags_h:
                        if _t_h not in {_band_tag_h, "concert-member", "concert-turnaround", "concert"} and _t_h not in _saved_h:
                            _saved_h[_t_h] = _it_h
            _hydrated_m: list[dict] = []
            _bp_chars_h = [c for c in (_bp_cast.get("characters") or []) if isinstance(c, dict) and str(c.get("name") or "").strip()]
            _matched_keys: set[str] = set()
            for _ch_h in _bp_chars_h:
                _nm_h = str(_ch_h.get("name") or "").strip()
                _kl_h = _nm_h.lower()
                _lh = _saved_h.get(_kl_h)
                if _lh and _lh.get("id"):
                    _ta_h = _saved_ta_h.get(_kl_h)
                    _hydrated_m.append({
                        "name": _nm_h,
                        "role": str(_ch_h.get("role") or "Band Member").strip(),
                        "asset_id": str(_lh["id"]),
                        "turnaround_asset_id": str(_ta_h["id"]) if (_ta_h and _ta_h.get("id")) else "",
                        "reused_from_library": True,
                    })
                    _matched_keys.add(_kl_h)
            # Also include any additional saved members for this band from Reference Library if blueprint names didn't cover them
            if not _hydrated_m and _saved_h:
                for _kl_h, _lh in _saved_h.items():
                    if not _lh.get("id"):
                        continue
                    _ta_h = _saved_ta_h.get(_kl_h)
                    _title_h = str(_lh.get("title") or "")
                    _disp_name = _kl_h.title()
                    _disp_role = "Band Member"
                    if "—" in _title_h:
                        _rhs = _title_h.split("—", 1)[1].strip()
                        if "(" in _rhs and _rhs.endswith(")"):
                            _disp_name = _rhs.split("(", 1)[0].strip() or _disp_name
                            _disp_role = _rhs.split("(", 1)[1][:-1].strip() or _disp_role
                        elif _rhs:
                            _disp_name = _rhs
                    _hydrated_m.append({
                        "name": _disp_name,
                        "role": _disp_role,
                        "asset_id": str(_lh["id"]),
                        "turnaround_asset_id": str(_ta_h["id"]) if (_ta_h and _ta_h.get("id")) else "",
                        "reused_from_library": True,
                    })
            if _hydrated_m:
                cp["concert_band_members"] = _hydrated_m
                plan.checkpoint = cp
                db.commit()
                _cc_members_raw = _hydrated_m
        except Exception:
            pass
    _cc_members = [
        {
            "name": str(m.get("name") or ""),
            "role": str(m.get("role") or ""),
            "asset_id": str(m.get("asset_id") or ""),
            "preview_url": f"/api/v1/reference-library/{m.get('asset_id')}/image" if m.get("asset_id") else "",
            "turnaround_asset_id": str(m.get("turnaround_asset_id") or ""),
            "turnaround_preview_url": (
                f"/api/v1/reference-library/{m.get('turnaround_asset_id')}/image"
                if m.get("turnaround_asset_id")
                else ""
            ),
            "reused_from_library": bool(m.get("reused_from_library", False)),
        }
        for m in _cc_members_raw
        if isinstance(m, dict) and m.get("name")
    ]

    all_locked = True if _is_concert_cast else (all(r["approved"] for r in char_roster) if char_roster else True)
    requires_manual = False if _is_concert_cast else (not all_locked)
    return {
        "character_name": char_name,
        "alias_of": str(_aliases_map.get(char_name) or ""),
        "characters": char_roster,
        "all_approved": True if _is_concert_cast else all(r["approved"] for r in char_roster),
        "is_concert": _is_concert_cast,
        "band_name": _band_name_cast,
        "concert_collage_approved": bool(_cc_aid_cast),
        "concert_collage_url": f"/api/v1/reference-library/{_cc_aid_cast}/image" if _cc_aid_cast else None,
        "concert_collage_candidates": _cc_cands,
        "concert_band_members": _cc_members,
        "image_style": eff_style,
        "recommended_engine": rec_engine,
        "character_likeness_type": likeness_type,
        "requires_manual_casting": requires_manual,
        "protagonist_visual_bible": protag_bible,
        "library_match": lib_match,
        "library_matches": lib_matches,
        "library_actors": library_actors,
        "approved": approved,
        "turnaround_ids": list(
            ((cp.get("turnaround_assets") or {}).get(char_name) or {}).values()
            if isinstance(cp.get("turnaround_assets"), dict) and isinstance((cp.get("turnaround_assets") or {}).get(char_name), dict)
            else []
        ),
        "candidates": cands,
    }


class ConcertCollageGenerateInput(BaseModel):
    engine: str = Field(default="gemini", max_length=30)
    tweak: str = Field(default="", max_length=400)


class ConcertCollageApproveInput(BaseModel):
    candidate_id: str = Field(min_length=4, max_length=80)
    engine: str = Field(default="gemini", max_length=30)


@router.get("/songs/{song_id}/workflow/concert-collage/candidates/{cand_id}")
def get_concert_collage_candidate(song_id: uuid.UUID, cand_id: str, db: DB, access: Tenant):
    """Serve a generated Master Concert Band Collage candidate PNG."""
    from fastapi import Response as _FastAPIResponse

    song = scoped(db, Song, song_id, access)
    safe_id = "".join(ch for ch in cand_id if ch.isalnum() or ch in "-_")
    key = f"workspaces/{access.workspace_id}/songs/{song.id}/concert-collage/{safe_id}.png"
    try:
        raw = storage().get(key)
    except Exception:
        raise HTTPException(404, "Collage candidate not found") from None
    return _FastAPIResponse(content=raw, media_type="image/png", headers={"Cache-Control": "private, max-age=3600"})


@router.delete("/songs/{song_id}/workflow/concert-collage/candidates/{cand_id}")
def delete_concert_collage_candidate(song_id: uuid.UUID, cand_id: str, db: DB, access: Tenant):
    """Delete a generated Master Concert Band Collage candidate."""
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        raise HTTPException(404, "Creative plan not found")
    safe_id = "".join(ch for ch in cand_id if ch.isalnum() or ch in "-_")
    cp = dict(plan.checkpoint or {})
    existing = list(cp.get("concert_collage_candidates") or [])
    cp["concert_collage_candidates"] = [c for c in existing if str((c or {}).get("id") or "") != safe_id]
    plan.checkpoint = cp
    db.commit()
    try:
        storage().delete(f"workspaces/{access.workspace_id}/songs/{song.id}/concert-collage/{safe_id}.png")
    except Exception:
        pass
    return {"deleted": safe_id}


def _extract_concert_blueprint_and_chars(plan: CreativePlan) -> tuple[dict, list[dict], str, str, str]:
    """Return (blueprint, characters, band_name, language_label, culture_label) from a concert CreativePlan."""
    cp = plan.checkpoint if isinstance(plan.checkpoint, dict) else {}
    sel = plan.selection if isinstance(plan.selection, dict) else {}
    eff = plan.effective if isinstance(plan.effective, dict) else {}
    bp = cp.get("production_blueprint") if isinstance(cp.get("production_blueprint"), dict) else {}
    if not bp:
        for st in (cp.get("pipeline_steps") or []):
            if isinstance(st, dict) and isinstance(st.get("output"), dict) and st["output"].get("characters"):
                bp = st["output"]
                break
    chars = [c for c in (bp.get("characters") or []) if isinstance(c, dict) and c.get("name")]
    if not chars:
        # Fallback: parse 'Name: description' lines from protagonist_visual_bible (works even if blueprint wasn't nested)
        import re as _re_cb
        _bible_txt = str(eff.get("protagonist_visual_bible") or "")
        _skip_hdrs = {
            "LOCKED BLUEPRINT DESCRIPTIONS",
            "IDENTITY AND CONTINUITY LOCKS",
            "CAST",
            "WARDROBE",
            "CHARACTERS",
            "STAGE",
            "NOTE",
        }
        _seen_n: set[str] = set()
        for _ln in _bible_txt.splitlines():
            _s = _ln.strip().lstrip("-•* ").strip()
            if not _s:
                continue
            _m = _re_cb.match(r"^([A-Za-z][A-Za-z0-9 .'-]{1,30})\s*[:—–-]\s+(.+)$", _s)
            if not _m:
                continue
            _nm = _m.group(1).strip()
            _desc = _m.group(2).strip()
            if _nm.upper() in _skip_hdrs or _nm.upper().startswith(("LOCKED ", "IDENTITY ", "BAND ", "STAGE ", "CONCERT ", "VISUAL ", "WORLD ", "LIGHTING ", "WARDROBE ")) or (_nm.isupper() and len(_nm) >= 5):
                continue
            if _nm.lower() in _seen_n:
                continue
            _seen_n.add(_nm.lower())
            chars.append(
                {
                    "name": _nm,
                    "role": "Band Member",
                    "wardrobe_and_ornaments": _desc[:240],
                    "signature_props": "",
                }
            )
            if len(chars) >= 6:
                break
    auto_band = cp.get("auto_saved_band") if isinstance(cp.get("auto_saved_band"), dict) else {}
    band_name = str(auto_band.get("name") or bp.get("band_name") or eff.get("suggested_title") or "Live Concert Band").strip()
    lang_map = {
        "te": "Telugu (South Indian)",
        "hi": "Hindi (Indian)",
        "ta": "Tamil (South Indian)",
        "kn": "Kannada (South Indian)",
        "ml": "Malayalam (South Indian)",
        "pa": "Punjabi (North Indian)",
        "bn": "Bengali (Indian)",
        "mr": "Marathi (Indian)",
        "gu": "Gujarati (Indian)",
        "en": "English",
        "es": "Spanish (Latin)",
        "ja": "Japanese",
        "ko": "Korean",
    }
    lang_code = str(sel.get("language") or "en").split("-")[0].strip().lower()
    lang_lbl = lang_map.get(lang_code, lang_code.upper())
    culture_lbl = str(sel.get("culture") or sel.get("country") or "").strip()
    return bp, chars, band_name, lang_lbl, culture_lbl


@router.post("/songs/{song_id}/workflow/concert-collage/generate")
def generate_concert_collage_candidate(
    song_id: uuid.UUID, data: ConcertCollageGenerateInput, db: DB, access: Tenant
):
    """Generate (or regenerate) a 16:9 Master Concert Band Collage candidate for review before approving."""
    import tempfile
    import time as _t_cc
    from pathlib import Path as _Path
    from musicstudio.media_providers import download_media, poll_fal, submit_fal, submit_image_openai, zimage_request
    from musicstudio.providers import provider_config

    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        raise HTTPException(404, "Creative plan not found")
    cp = dict(plan.checkpoint or {})
    eff = plan.effective if isinstance(plan.effective, dict) else {}
    bp, chars, band_name, lang_lbl, culture_lbl = _extract_concert_blueprint_and_chars(plan)
    mem_desc = "; ".join(
        f"{c.get('name')} ({c.get('gender','')}, {c.get('age','mid-20s')}, {c.get('race_ethnicity') or culture_lbl or lang_lbl}, "
        f"{c.get('role','')}, {c.get('physique_and_features','')}, wearing {c.get('wardrobe_and_ornaments','')}, with {c.get('signature_props','')})"
        for c in chars[:6]
    )
    if not mem_desc:
        mem_desc = str(eff.get("protagonist_visual_bible") or "")[:900]
    tweak_txt = str(data.tweak or "").strip()
    region_str = f"{lang_lbl} — {culture_lbl}" if culture_lbl else lang_lbl
    collage_prompt = (
        f"High-energy, edge-to-edge 16:9 live {region_str} concert band photo collage for '{band_name}'. "
        f"AUTHENTIC CULTURAL CASTING (MANDATORY): ALL band members and the cheering concert crowd MUST be authentic {region_str} men and women in their mid-20s matching their exact culture and region (strictly NO Western rock band clichés, NO brown corkboard background, NO 'Fillmore' or Western venue text!). "
        f"Featuring the EXACT same {len(chars) or 4} band members across EVERY photo panel in the collage: {mem_desc}. "
        f"Layout: edge-to-edge dark vibrant live concert photography panels separated by crisp white torn-paper edges (central wide live-stage action shot of the band performing under electric purple/amber/gold concert stage lights & pure abstract geometric neon LED equalizer/starburst backdrop — strictly NO text, NO letters, NO words on the LED stage screens! — surrounded by live close-ups of each member performing, band members high-fiving, and roaring local crowd with glow sticks) with 2 slightly tilted white Polaroid snapshots taped with masking tape directly over the panels (one Polaroid showing all band members standing together face-forward smiling in their exact locked concert outfits, one candid stage high-five Polaroid). "
        f"{f'Extra direction: {tweak_txt}. ' if tweak_txt else ''}"
        f"Ultra-photorealistic 35mm live concert photography, crisp clear faces, vibrant stage energy, zero AI distortion."
    )
    chosen_engine = str(data.engine or "gemini").strip().lower()
    cfg = provider_config()
    fal_plat = cfg.platforms.get("fal")
    fal_key = fal_plat.api_key.get_secret_value() if (fal_plat and fal_plat.api_key) else ""
    img_bytes: bytes | None = None
    used_engine = chosen_engine

    with tempfile.TemporaryDirectory(prefix="concert-collage-") as td:
        tmp_p = _Path(td) / "collage.png"
        if chosen_engine == "z_image" and fal_key:
            try:
                ep, body = zimage_request(collage_prompt[:1900], [], {"width": 1920, "height": 1024})
                task = submit_fal(fal_key, ep, body)
                for _ in range(90):
                    resp = poll_fal(fal_key, ep, task)
                    if resp and (resp.get("images") or []):
                        download_media(resp["images"][0]["url"], fal_plat.media_hosts, tmp_p, limit=32 * 1024 * 1024)
                        img_bytes = tmp_p.read_bytes()
                        break
                    _t_cc.sleep(1.2)
            except Exception:
                img_bytes = None
        elif chosen_engine != "openai" and fal_key:
            try:
                ep = "fal-ai/nano-banana-pro"
                task = submit_fal(fal_key, ep, {"prompt": collage_prompt[:1900], "aspect_ratio": "16:9", "num_images": 1, "output_format": "png"})
                for _ in range(90):
                    resp = poll_fal(fal_key, ep, task)
                    if resp and (resp.get("images") or []):
                        download_media(resp["images"][0]["url"], fal_plat.media_hosts, tmp_p, limit=32 * 1024 * 1024)
                        img_bytes = tmp_p.read_bytes()
                        break
                    _t_cc.sleep(1.5)
            except Exception:
                img_bytes = None

    if not img_bytes:
        oa_plat = cfg.platforms.get("openai")
        oa_key = oa_plat.api_key.get_secret_value() if (oa_plat and oa_plat.api_key) else ""
        if not oa_key:
            raise HTTPException(502, "Failed to generate concert band collage (check fal.ai / OpenAI credits)")
        oa_model = next(
            (r.model for r in cfg.roles.values() if r.platform == "openai" and r.model and ("image" in r.model or "dall-e" in r.model)),
            "gpt-image-2.6-sunburst",
        )
        img_bytes = submit_image_openai(oa_key, oa_model, collage_prompt[:3500], [], quality="medium")
        used_engine = "openai"

    cand_id = f"cc-{uuid.uuid4().hex[:10]}"
    lkey = f"workspaces/{access.workspace_id}/songs/{song.id}/concert-collage/{cand_id}.png"
    storage().put(lkey, img_bytes)
    existing = list(cp.get("concert_collage_candidates") or [])
    new_cand = {
        "id": cand_id,
        "label": f"{band_name} Collage #{len(existing) + 1}",
        "engine": used_engine,
        "logical_key": lkey,
    }
    existing.insert(0, new_cand)
    cp["concert_collage_candidates"] = existing[:6]
    plan.checkpoint = cp
    db.commit()
    return {
        "candidate": {
            "id": cand_id,
            "label": new_cand["label"],
            "engine": used_engine,
            "preview_url": f"/api/v1/songs/{song.id}/workflow/concert-collage/candidates/{cand_id}",
        },
        "band_name": band_name,
    }


@router.post("/songs/{song_id}/workflow/concert-collage/approve")
def approve_concert_collage_and_extract_members(
    song_id: uuid.UUID, data: ConcertCollageApproveInput, db: DB, access: Tenant
):
    """Approve Master Band Collage, save it to Reference Library under Band Name, AND extract named member portraits into Reference Library!"""
    import base64 as _b64_cca
    import io as _io_cca
    import tempfile
    import time as _t_cca
    from concurrent.futures import ThreadPoolExecutor as _MemberPool
    from pathlib import Path as _Path
    from PIL import Image as _PILImg
    from musicstudio.media_providers import download_media, poll_fal, submit_fal, submit_image_openai
    from musicstudio.providers import provider_config
    from musicstudio.reference_library import load_reference_index, save_reference_index
    from musicstudio.storage import checksum

    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        raise HTTPException(404, "Creative plan not found")
    cp = dict(plan.checkpoint or {})
    bp, chars, band_name, _lang_lbl_a, _cult_lbl_a = _extract_concert_blueprint_and_chars(plan)
    chars = chars[:6]

    safe_id = "".join(ch for ch in data.candidate_id if ch.isalnum() or ch in "-_")
    cand_key = f"workspaces/{access.workspace_id}/songs/{song.id}/concert-collage/{safe_id}.png"
    try:
        collage_bytes = storage().get(cand_key)
    except Exception:
        raise HTTPException(404, "Selected band collage not found") from None

    # 1. Save approved Master Band Collage to Reference Library under Band Name!
    collage_aid = uuid.uuid4()
    collage_ref_key = f"workspaces/{access.workspace_id}/reference_library/{collage_aid}.png"
    storage().put(collage_ref_key, collage_bytes)
    with _PILImg.open(_io_cca.BytesIO(collage_bytes)) as _cim:
        cw, ch = _cim.width, _cim.height
    db.add(
        Asset(
            id=collage_aid,
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
            logical_key=collage_ref_key,
            checksum=checksum(collage_bytes),
            size=len(collage_bytes),
            media_type="image/png",
            source="reference-library",
        )
    )
    db.flush()

    ref_index = load_reference_index(access.workspace_id)
    now_iso = datetime.now(timezone.utc).isoformat()
    band_tag = band_name.lower()
    # Do NOT store per-concert Stage Hero / Master Band Collage in the global Reference Library —
    # every concert generates a fresh Stage Hero with its own venue, background, and outfits.
    # The Asset row above still serves this concert's Stage Hero preview and image generation.

    # 2. If solid-background Band Members + 3-angle turnarounds were already auto-cast, keep them untouched!
    # Otherwise fall back to extracting individual named portraits from the approved image.
    existing_cast_members = [
        m for m in (cp.get("concert_band_members") or [])
        if isinstance(m, dict) and str(m.get("asset_id") or "").strip()
    ]
    if existing_cast_members:
        save_reference_index(access.workspace_id, ref_index)
        cp["concert_collage_asset_id"] = str(collage_aid)
        cp["concert_stage_hero_asset_id"] = str(collage_aid)
        cp["approved_casting_asset_id"] = str(collage_aid)
        plan.checkpoint = cp
        db.commit()
        return {
            "approved_collage_id": str(collage_aid),
            "band_name": band_name,
            "members": existing_cast_members,
        }

    # Fallback: Extract/generate individual named portraits for EVERY band member in parallel from the approved Collage!
    cfg = provider_config()
    fal_plat = cfg.platforms.get("fal")
    fal_key = fal_plat.api_key.get_secret_value() if (fal_plat and fal_plat.api_key) else ""
    oa_plat = cfg.platforms.get("openai")
    oa_key = oa_plat.api_key.get_secret_value() if (oa_plat and oa_plat.api_key) else ""
    oa_model = next(
        (r.model for r in cfg.roles.values() if r.platform == "openai" and r.model and ("image" in r.model or "dall-e" in r.model)),
        "gpt-image-2.6-sunburst",
    )
    collage_uri = "data:image/png;base64," + _b64_cca.b64encode(collage_bytes).decode("ascii")
    use_eng = str(data.engine or "gemini").strip().lower()

    def _extract_member(char_obj: dict) -> tuple[dict, bytes | None]:
        m_name = str(char_obj.get("name") or "").strip()
        m_role = str(char_obj.get("role") or "Band Member").strip()
        m_prompt = (
            f"Clean solo studio reference portrait of ONLY {m_name} ({m_role}) extracted directly from the provided Master Concert Band Collage of '{band_name}'. "
            f"The Master Concert Band Collage image is the SINGLE VISUAL TRUTH: copy {m_name}'s EXACT face, hairstyle, glasses/sunglasses, facial hair, "
            f"EXACT outfit color/fabric/embroidery as visually shown in the collage (do NOT change shirt/saree/dress colors!), "
            f"and their ONE single signature instrument ({char_obj.get('signature_props','') or m_role}) from the collage. "
            f"Medium chest-up portrait, neutral clean studio background, flattering crisp photography, ONLY this ONE single person (no other band members, no collage frames, no text)."
        )
        out_b: bytes | None = None
        if use_eng != "openai" and fal_key:
            try:
                with tempfile.TemporaryDirectory(prefix="cc-mem-") as mtd:
                    mp = _Path(mtd) / "m.png"
                    ep = "fal-ai/nano-banana-pro/edit"
                    task = submit_fal(
                        fal_key,
                        ep,
                        {"prompt": m_prompt[:2000], "image_urls": [collage_uri], "aspect_ratio": "1:1", "num_images": 1, "output_format": "png"},
                    )
                    for _ in range(90):
                        resp = poll_fal(fal_key, ep, task)
                        if resp and (resp.get("images") or []):
                            download_media(resp["images"][0]["url"], fal_plat.media_hosts, mp, limit=32 * 1024 * 1024)
                            out_b = mp.read_bytes()
                            break
                        _t_cca.sleep(1.2)
            except Exception:
                out_b = None
        if not out_b and oa_key:
            try:
                out_b = submit_image_openai(oa_key, oa_model, m_prompt[:3000], [collage_bytes], quality="medium")
            except Exception:
                out_b = None
        return char_obj, out_b

    extracted_members: list[dict] = []
    casting_by_char = dict(cp.get("casting_by_character") or {})
    if chars:
        with _MemberPool(max_workers=min(4, len(chars))) as mpool:
            results = [f.result() for f in [mpool.submit(_extract_member, c) for c in chars]]
        for char_obj, m_bytes in results:
            m_name = str(char_obj.get("name") or "").strip()
            m_role = str(char_obj.get("role") or "Band Member").strip()
            if not m_bytes:
                continue
            m_aid = uuid.uuid4()
            m_key = f"workspaces/{access.workspace_id}/reference_library/{m_aid}.png"
            storage().put(m_key, m_bytes)
            with _PILImg.open(_io_cca.BytesIO(m_bytes)) as _mim:
                mw, mh = _mim.width, _mim.height
            db.add(
                Asset(
                    id=m_aid,
                    workspace_id=access.workspace_id,
                    created_by_user_id=access.user_id,
                    logical_key=m_key,
                    checksum=checksum(m_bytes),
                    size=len(m_bytes),
                    media_type="image/png",
                    source="reference-library",
                )
            )
            db.flush()
            ref_index.insert(
                0,
                {
                    "id": str(m_aid),
                    "title": f"{band_name} — {m_name} ({m_role})",
                    "tags": [band_tag, m_name.lower(), m_role.lower(), "concert-member"],
                    "search_query": band_tag,
                    "source_url": "",
                    "width": mw,
                    "height": mh,
                    "created_at": now_iso,
                },
            )
            casting_by_char[m_name.lower()] = {
                "name": m_name,
                "role": m_role,
                "approved_asset_id": str(m_aid),
            }
            extracted_members.append(
                {
                    "name": m_name,
                    "role": m_role,
                    "asset_id": str(m_aid),
                    "preview_url": f"/api/v1/reference-library/{m_aid}/image",
                }
            )

    save_reference_index(access.workspace_id, ref_index)
    cp["concert_collage_asset_id"] = str(collage_aid)
    cp["approved_casting_asset_id"] = str(collage_aid)
    cp["concert_band_members"] = extracted_members
    cp["casting_by_character"] = casting_by_char
    plan.checkpoint = cp
    db.commit()

    return {
        "band_name": band_name,
        "approved_collage_id": str(collage_aid),
        "approved_collage_url": f"/api/v1/reference-library/{collage_aid}/image",
        "members": extracted_members,
    }


class ConcertAutoCastInput(BaseModel):
    engine: str = "z_image"  # z_image (~$0.01) | gemini (~$0.03) | openai
    force_regenerate_member: str = ""  # optional member name to regenerate just that one member
    tweak: str = ""


class ConcertStageHeroInput(BaseModel):
    engine: str = "gemini"  # gemini (~$0.03) | openai
    tweak: str = ""


@router.post("/songs/{song_id}/workflow/concert-band/auto-cast")
def auto_cast_concert_band(
    song_id: uuid.UUID, data: ConcertAutoCastInput, db: DB, access: Tenant
):
    """Auto-cast EVERY band member with a clean solid-background studio portrait + 3-angle turnaround sheet
    and save permanently to Reference Library under Band Name.
    If the band already has saved members in Reference Library (Saved Band reuse), loads them instantly ($0, 0s)!
    """
    import base64 as _b64_ac
    import io as _io_ac
    import tempfile
    import time as _t_ac
    from concurrent.futures import ThreadPoolExecutor as _CastPool
    from pathlib import Path as _Path
    from PIL import Image as _PILImg
    from musicstudio.media_providers import download_media, poll_fal, submit_fal, submit_image_openai, zimage_request
    from musicstudio.providers import provider_config
    from musicstudio.reference_library import load_reference_index, save_reference_index
    from musicstudio.storage import checksum

    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        raise HTTPException(404, "Creative plan not found")
    cp = dict(plan.checkpoint or {})
    bp, chars, band_name, lang_lbl, cult_lbl = _extract_concert_blueprint_and_chars(plan)
    chars = chars[:6]
    if not chars:
        raise HTTPException(400, "No band members found in script blueprint. Regenerate Song step first.")

    cfg = provider_config()
    fal_plat = cfg.platforms.get("fal")
    fal_key = fal_plat.api_key.get_secret_value() if (fal_plat and fal_plat.api_key) else ""
    oa_plat = cfg.platforms.get("openai")
    oa_key = oa_plat.api_key.get_secret_value() if (oa_plat and oa_plat.api_key) else ""
    oa_model = next(
        (r.model for r in cfg.roles.values() if r.platform == "openai" and r.model and ("image" in r.model or "dall-e" in r.model)),
        "gpt-image-2.6-sunburst",
    )

    ref_index = load_reference_index(access.workspace_id)
    band_tag = band_name.lower()
    force_name = str(data.force_regenerate_member or "").strip().lower()
    use_eng = str(data.engine or "z_image").strip().lower()
    tweak_txt = str(data.tweak or "").strip()
    age_cult = f"{lang_lbl} ({cult_lbl})" if (lang_lbl and cult_lbl) else (lang_lbl or cult_lbl or "authentic cultural")

    # Index existing saved member portraits & 3-angle turnarounds in Reference Library under this Band Name
    saved_by_name: dict[str, dict] = {}
    saved_ta_by_name: dict[str, dict] = {}
    for item in ref_index:
        if not isinstance(item, dict):
            continue
        tags = [str(t).lower() for t in (item.get("tags") or [])]
        if band_tag not in tags:
            continue
        if "concert-turnaround" in tags:
            for t in tags:
                if t not in {band_tag, "concert-turnaround", "concert-member", "concert"} and t not in saved_ta_by_name:
                    saved_ta_by_name[t] = item
        if "concert-member" in tags:
            for t in tags:
                if t not in {band_tag, "concert-member", "concert-turnaround", "concert"} and t not in saved_by_name:
                    saved_by_name[t] = item

    # Also keep already-cast members on this plan unless force_regenerate_member matches
    existing_on_plan: dict[str, dict] = {
        str(m.get("name") or "").strip().lower(): dict(m)
        for m in (cp.get("concert_band_members") or [])
        if isinstance(m, dict) and str(m.get("name") or "").strip() and str(m.get("asset_id") or "").strip()
    }

    def _cast_one_member(char_obj: dict) -> dict:
        m_name = str(char_obj.get("name") or "").strip()
        m_key_low = m_name.lower()
        m_role = str(char_obj.get("role") or "Band Member").strip()
        m_wardrobe = str(char_obj.get("wardrobe_and_ornaments") or "").strip()
        m_prop = str(char_obj.get("signature_props") or "").strip()
        m_app = str(char_obj.get("appearance") or "").strip()

        # 0. Reuse existing on-plan or Reference Library saved member ($0, 0s) unless explicitly regenerating this member
        if force_name != m_key_low:
            if m_key_low in existing_on_plan and existing_on_plan[m_key_low].get("turnaround_asset_id"):
                return {**existing_on_plan[m_key_low], "_new_hero": None, "_new_ta": None}
            lib_hero = saved_by_name.get(m_key_low)
            lib_ta = saved_ta_by_name.get(m_key_low)
            if lib_hero and lib_hero.get("id"):
                hero_id = str(lib_hero["id"])
                ta_id = str(lib_ta["id"]) if (lib_ta and lib_ta.get("id")) else ""
                return {
                    "name": m_name,
                    "role": m_role,
                    "asset_id": hero_id,
                    "turnaround_asset_id": ta_id,
                    "reused_from_library": True,
                    "_new_hero": None,
                    "_new_ta": None,
                }

        # 1. Generate clean SOLID-BACKGROUND studio portrait (authentic cultural look + gender-appropriate concert outfit + ONE signature instrument)
        _explicit_gender = str(char_obj.get("gender") or "").strip().lower()
        _m_phys = str(char_obj.get("physique_and_features") or "").strip()
        _combined_g = f"{m_name} {m_role} {m_app} {_m_phys} {m_wardrobe}".lower()
        if _explicit_gender in {"female", "woman", "girl", "f"}:
            _is_female_m = True
        elif _explicit_gender in {"male", "man", "boy", "m"}:
            _is_female_m = False
        else:
            _is_female_m = any(
                w in _combined_g
                for w in ("woman", "female", "girl", "she ", "her ", "saree", "lehenga", "anarkali", "gown", "salwar", "choli", "bangles")
            ) and not any(w in _combined_g for w in ("man ", "male", "beard", "mustache", "moustache", "kurta", "sherwani", "bandhgala", "boy"))
        _is_male_m = any(
            w in _combined_g
            for w in (" man", "male", "beard", "mustache", "moustache", "kurta", "sherwani", "bandhgala", "nehru", "trouser", "blazer", "suit")
        ) or not _is_female_m
        _venue_wardrobe_dir = str((plan.checkpoint or {}).get("concert_venue_wardrobe") or "").strip()
        if not _venue_wardrobe_dir:
            try:
                from musicstudio.source_rag import pick_concert_venue_theme
                _vw_obj = pick_concert_venue_theme(db, access.workspace_id, (plan.selection or {}).get("concert_venue"))
                _venue_wardrobe_dir = str(_vw_obj.get("wardrobe_direction") or "").strip()
            except Exception:
                _venue_wardrobe_dir = ""
        _clean_wardrobe = m_wardrobe
        if _is_male_m and not _is_female_m:
            _gender_phrase = f"a charismatic {age_cult} young MAN in his mid-20s ({m_role})"
            _wardrobe_lock = (
                "NEUTRAL STUDIO CASTING WARDROBE (TIMELESS REUSABLE BASE): Wearing a simple plain solid matte charcoal-black fitted crew-neck t-shirt and clean dark slim trousers (ZERO flashy jackets, ZERO sequins, ZERO stage costumes, ZERO logos — plain neutral casting clothes so every future concert can dress him in brand-new stage outfits!). "
                "STRICT MASCULINE WARDROBE ONLY: strictly NO sarees, NO lehengas, NO women's clothing!"
            )
        else:
            _gender_phrase = f"a charismatic {age_cult} young WOMAN in her mid-20s ({m_role})"
            _wardrobe_lock = (
                "NEUTRAL STUDIO CASTING WARDROBE (TIMELESS REUSABLE BASE): Wearing a simple plain solid matte charcoal-black fitted crew-neck top and clean dark jeans (ZERO flashy jackets, ZERO sequins, ZERO sarees/stage costumes, ZERO logos — plain neutral casting clothes so every future concert can dress her in brand-new stage outfits!). "
                "STRICT FEMININE LOOK: graceful woman in her mid-20s, strictly NO beard or mustache!"
            )
        hero_prompt = (
            f"Ultra-photorealistic 4-POSE STUDIO CHARACTER REFERENCE SHEET of {m_name}, {_gender_phrase}, "
            f"arranged neatly side-by-side in 4 clean panels across one 16:9 frame on a uniform SOLID light-grey studio backdrop: "
            f"(1) Front-facing close-up head & shoulders portrait, "
            f"(2) Three-quarter angled upper-body portrait, "
            f"(3) 90-degree side profile view, "
            f"(4) Full-body standing pose holding ONLY their ONE signature instrument ({m_prop or m_role}) naturally with solid physical support (strap or floor stand — never floating). "
            f"{m_app + '. ' if m_app else ''}"
            f"{_wardrobe_lock} "
            f"STRICT IDENTITY LOCK: 100% IDENTICAL face, skin tone, hairstyle, facial hair, glasses, build, and outfit across all 4 panels. "
            f"{'Extra direction: ' + tweak_txt + '. ' if tweak_txt else ''}"
            f"Crisp 85mm studio softbox lighting, sharp clear features, strictly NO text, NO labels, NO numbers, NO borders, NO concert crowd."
        )

        hero_bytes: bytes | None = None
        if use_eng == "z_image" and fal_key:
            try:
                ep, payload = zimage_request(hero_prompt[:1900], [], {"width": 1344, "height": 768})
                with tempfile.TemporaryDirectory(prefix="cc-hero-") as td:
                    hp = _Path(td) / "hero.png"
                    task = submit_fal(fal_key, ep, payload)
                    for _ in range(90):
                        resp = poll_fal(fal_key, ep, task)
                        if resp and (resp.get("images") or []):
                            download_media(resp["images"][0]["url"], fal_plat.media_hosts, hp, limit=32 * 1024 * 1024)
                            hero_bytes = hp.read_bytes()
                            break
                        _t_ac.sleep(1.0)
            except Exception:
                hero_bytes = None
        if not hero_bytes and use_eng != "openai" and fal_key:
            try:
                ep = "fal-ai/nano-banana-pro" if use_eng == "gemini_pro" else "fal-ai/nano-banana"
                with tempfile.TemporaryDirectory(prefix="cc-hero-") as td:
                    hp = _Path(td) / "hero.png"
                    task = submit_fal(fal_key, ep, {"prompt": hero_prompt[:2000], "aspect_ratio": "16:9", "num_images": 1, "output_format": "png"})
                    for _ in range(90):
                        resp = poll_fal(fal_key, ep, task)
                        if resp and (resp.get("images") or []):
                            download_media(resp["images"][0]["url"], fal_plat.media_hosts, hp, limit=32 * 1024 * 1024)
                            hero_bytes = hp.read_bytes()
                            break
                        _t_ac.sleep(1.2)
            except Exception:
                hero_bytes = None
        if not hero_bytes and oa_key:
            try:
                hero_bytes = submit_image_openai(oa_key, oa_model, hero_prompt[:3000], [], quality="medium")
            except Exception:
                hero_bytes = None

        if not hero_bytes:
            return {"name": m_name, "role": m_role, "asset_id": "", "turnaround_asset_id": "", "_new_hero": None, "_new_ta": None}

        # Single unified 4-pose sheet per member (half the images in Reference Library & half the API calls!)
        return {
            "name": m_name,
            "role": m_role,
            "gender": "female" if _is_female_m else "male",
            "reused_from_library": False,
            "_new_hero": hero_bytes,
            "_new_ta": None,
        }

    with _CastPool(max_workers=min(4, len(chars))) as pool:
        cast_results = [f.result() for f in [pool.submit(_cast_one_member, c) for c in chars]]

    now_iso = datetime.now(timezone.utc).isoformat()
    final_members: list[dict] = []
    casting_by_char = dict(cp.get("casting_by_character") or {})
    turnaround_assets = dict(cp.get("turnaround_assets") or {})
    reused_count = 0
    created_count = 0

    for res in cast_results:
        m_name = res["name"]
        m_role = res["role"]
        hero_bytes = res.pop("_new_hero", None)
        ta_bytes = res.pop("_new_ta", None)

        if hero_bytes:
            m_aid = uuid.uuid4()
            m_key = f"workspaces/{access.workspace_id}/reference_library/{m_aid}.png"
            storage().put(m_key, hero_bytes)
            with _PILImg.open(_io_ac.BytesIO(hero_bytes)) as _him:
                hw, hh = _him.width, _him.height
            db.add(
                Asset(
                    id=m_aid,
                    workspace_id=access.workspace_id,
                    created_by_user_id=access.user_id,
                    logical_key=m_key,
                    checksum=checksum(hero_bytes),
                    size=len(hero_bytes),
                    media_type="image/png",
                    source="reference-library",
                )
            )
            db.flush()
            _member_gender_tag = "female" if res.get("gender") == "female" else "male"
            ref_index.insert(
                0,
                {
                    "id": str(m_aid),
                    "title": f"{band_name} — {m_name} ({m_role} · 4-Pose Sheet)",
                    "tags": [band_tag, m_name.lower(), m_role.lower(), _member_gender_tag, "concert-member", "concert-turnaround", "concert"],
                    "search_query": band_tag,
                    "source_url": "",
                    "width": hw,
                    "height": hh,
                    "created_at": now_iso,
                },
            )
            res["asset_id"] = str(m_aid)
            res["turnaround_asset_id"] = str(m_aid)
            created_count += 1
        elif res.get("reused_from_library"):
            reused_count += 1

        if ta_bytes:
            t_aid = uuid.uuid4()
            t_key = f"workspaces/{access.workspace_id}/reference_library/{t_aid}.png"
            storage().put(t_key, ta_bytes)
            with _PILImg.open(_io_ac.BytesIO(ta_bytes)) as _tim:
                tw, th = _tim.width, _tim.height
            db.add(
                Asset(
                    id=t_aid,
                    workspace_id=access.workspace_id,
                    created_by_user_id=access.user_id,
                    logical_key=t_key,
                    checksum=checksum(ta_bytes),
                    size=len(ta_bytes),
                    media_type="image/png",
                    source="reference-library",
                )
            )
            db.flush()
            ref_index.insert(
                0,
                {
                    "id": str(t_aid),
                    "title": f"{band_name} — {m_name} (3-Angle Turnaround)",
                    "tags": [band_tag, m_name.lower(), "concert-turnaround", "concert"],
                    "search_query": band_tag,
                    "source_url": "",
                    "width": tw,
                    "height": th,
                    "created_at": now_iso,
                },
            )
            res["turnaround_asset_id"] = str(t_aid)

        if res.get("asset_id"):
            res["preview_url"] = f"/api/v1/reference-library/{res['asset_id']}/image"
            res["turnaround_preview_url"] = (
                f"/api/v1/reference-library/{res['turnaround_asset_id']}/image"
                if res.get("turnaround_asset_id")
                else ""
            )
            casting_by_char[m_name.lower()] = {
                "name": m_name,
                "role": m_role,
                "approved_asset_id": res["asset_id"],
            }
            if res.get("turnaround_asset_id"):
                turnaround_assets[m_name] = {"sheet": res["turnaround_asset_id"], "standing": res["asset_id"]}
            final_members.append(res)

    save_reference_index(access.workspace_id, ref_index)
    cp["concert_band_members"] = final_members
    cp["casting_by_character"] = casting_by_char
    cp["turnaround_assets"] = turnaround_assets
    plan.checkpoint = cp
    # Ensure this band is active in `performers` + `performer_members` so it immediately appears
    # under "Reuse Saved Band" on the Create Concert screen!
    try:
        from musicstudio.models import Performer as _PerfBand, PerformerMember as _PerfMem
        _b_row = db.scalar(
            select(_PerfBand).where(
                _PerfBand.workspace_id == access.workspace_id,
                _PerfBand.name.ilike(band_name),
            )
        )
        if _b_row:
            if _b_row.status == "deleted":
                _b_row.status = "active"
            _existing_pm = list(
                db.scalars(select(_PerfMem).where(_PerfMem.performer_id == _b_row.id))
            )
            if not _existing_pm and final_members:
                for _fm in final_members:
                    _role_l = str(_fm.get("role") or "Band Member")
                    _pmode = "vocal" if any(w in _role_l.lower() for w in ("vocal", "singer")) else "instrumental"
                    db.add(
                        _PerfMem(
                            performer_id=_b_row.id,
                            name=str(_fm.get("name") or "Member")[:160],
                            role=_role_l[:100],
                            performance_mode=_pmode,
                            instruments=[],
                            gender=str(_fm.get("gender") or "unspecified")[:30],
                        )
                    )
        elif final_members:
            _sel_b = plan.selection if isinstance(plan.selection, dict) else {}
            _new_b = _PerfBand(
                workspace_id=access.workspace_id,
                created_by_user_id=access.user_id,
                name=band_name[:160],
                performer_type="band",
                culture=str(_sel_b.get("culture") or _sel_b.get("country") or "Contemporary")[:100],
                region=str(_sel_b.get("country") or "")[:100],
                languages=[str(_sel_b.get("language") or "en")],
                status="active",
            )
            db.add(_new_b)
            db.flush()
            for _fm in final_members:
                _role_l = str(_fm.get("role") or "Band Member")
                _pmode = "vocal" if any(w in _role_l.lower() for w in ("vocal", "singer")) else "instrumental"
                db.add(
                    _PerfMem(
                        performer_id=_new_b.id,
                        name=str(_fm.get("name") or "Member")[:160],
                        role=_role_l[:100],
                        performance_mode=_pmode,
                        instruments=[],
                        gender=str(_fm.get("gender") or "unspecified")[:30],
                    )
                )
    except Exception:
        pass
    db.commit()

    return {
        "band_name": band_name,
        "members": final_members,
        "reused_count": reused_count,
        "created_count": created_count,
    }


@router.post("/songs/{song_id}/workflow/concert-band/stage-hero")
def generate_concert_stage_hero(
    song_id: uuid.UUID, data: ConcertStageHeroInput, db: DB, access: Tenant
):
    """Generate ONE clean full-bleed 16:9 Concert Arena & Band Stage Hero Shot featuring ALL locked
    band members wearing their EXACT studio outfits & holding their ONE signature instrument on this
    concert's stage — NO collage borders, NO Polaroid frames!
    """
    import base64 as _b64_sh
    import tempfile
    import time as _t_sh
    from pathlib import Path as _Path
    from musicstudio.media_providers import download_media, poll_fal, submit_fal, submit_image_openai
    from musicstudio.providers import provider_config

    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        raise HTTPException(404, "Creative plan not found")
    cp = dict(plan.checkpoint or {})
    bp, chars, band_name, lang_lbl, cult_lbl = _extract_concert_blueprint_and_chars(plan)
    members = [
        m for m in (cp.get("concert_band_members") or [])
        if isinstance(m, dict) and str(m.get("asset_id") or "").strip()
    ]
    if not members:
        raise HTTPException(400, "Auto-cast your Band Members first before generating the Concert Stage Hero Shot.")

    bp_by_name: dict[str, dict] = {
        str(c.get("name") or "").strip().lower(): c
        for c in (chars or [])
        if isinstance(c, dict) and str(c.get("name") or "").strip()
    }
    member_uris: list[str] = []
    member_raw_bytes: list[bytes] = []
    ref_lines: list[str] = []
    for idx, m in enumerate(members[:5], start=1):
        try:
            a_row = db.get(Asset, uuid.UUID(str(m["asset_id"])))
            if not a_row:
                continue
            mb = storage().get(a_row.logical_key)
            member_raw_bytes.append(mb)
            member_uris.append("data:image/png;base64," + _b64_sh.b64encode(mb).decode("ascii"))
            _bp_m = bp_by_name.get(str(m.get("name") or "").strip().lower()) or {}
            _fresh_outfit = str(_bp_m.get("wardrobe_and_ornaments") or "").strip()
            _outfit_dir = (
                f"DRESS IN FRESH CONCERT OUTFIT FOR THIS SHOW (DIFFERENT from Ref {idx}'s studio outfit): {_fresh_outfit}"
                if _fresh_outfit
                else f"DRESS IN A BRAND-NEW, FRESH, VENUE-APPROPRIATE CONCERT OUTFIT (DIFFERENT color, silhouette & style from Ref {idx}'s studio outfit!)"
            )
            ref_lines.append(
                f"Ref {idx}={m['name']} ({m.get('role') or 'Band Member'} — keep ONLY their EXACT face, skin tone, hairstyle, facial hair, build & ONE signature instrument from Ref {idx}; {_outfit_dir})"
            )
        except Exception:
            continue
    if not member_uris:
        raise HTTPException(400, "Could not load band member reference portraits.")

    tweak_txt = str(data.tweak or "").strip()
    age_cult = f"{lang_lbl} ({cult_lbl})" if (lang_lbl and cult_lbl) else (lang_lbl or cult_lbl or "live")
    venue_desc = str(cp.get("concert_venue_setting") or "").strip()
    if not venue_desc:
        try:
            from musicstudio.source_rag import pick_concert_venue_theme
            _v_sh = pick_concert_venue_theme(db, access.workspace_id, (plan.selection or {}).get("concert_venue"))
            venue_desc = (
                f"{_v_sh['name']} ({_v_sh['time_of_day']}): {_v_sh['visual_setting']} "
                f"Lighting & Atmosphere: {_v_sh['lighting_and_atmosphere']}"
            )
            cp["concert_venue_id"] = _v_sh["id"]
            cp["concert_venue_name"] = _v_sh["name"]
            cp["concert_venue_setting"] = venue_desc
            plan.checkpoint = cp
            db.commit()
        except Exception:
            venue_desc = "Open-air live concert stage with authentic concert lighting and a cheering crowd in front of the stage."
    _eff_sh = plan.effective if isinstance(plan.effective, dict) else {}
    _strip_terms_sh = [
        t for t in [
            band_name,
            str(cp.get("band_name") or "").strip(),
            str(_eff_sh.get("band_name") or "").strip(),
            str(song.title or "").strip(),
        ]
        if t and len(t) >= 3
    ]
    def _strip_proper_nouns_sh(txt: str) -> str:
        import re as _re_sh
        s = txt
        for _term_sh in sorted(set(_strip_terms_sh), key=len, reverse=True):
            s = _re_sh.sub(_re_sh.escape(_term_sh), "the live band", s, flags=_re_sh.IGNORECASE)
        return s
    venue_desc = _strip_proper_nouns_sh(venue_desc)
    _song_theme_sh = _strip_proper_nouns_sh(str(_eff_sh.get("chosen_story_theme") or "").strip()[:140])
    _beats_style_sh = _strip_proper_nouns_sh(str(_eff_sh.get("music_brief") or "").strip()[:180])
    # Never pass the band name, song title, or raw lyrics into the Stage Hero prompt,
    # otherwise Nano Banana paints those exact words onto the concert LED screen!
    _wardrobe_context_parts = [p for p in [
        f"Culture: {age_cult}" if age_cult else "",
        f"Song Vibe & Theme: {_song_theme_sh}" if _song_theme_sh else "",
        f"Beats & Musical Style: {_beats_style_sh}" if _beats_style_sh else "",
        f"Environment/Venue: {venue_desc[:220]}" if venue_desc else "",
    ] if p]
    _wardrobe_synthesis = " | ".join(_wardrobe_context_parts)

    # Auto-detect Male + Female Duet from Audio-Directed Shot Plan or song lyrics so BOTH vocalists get microphones!
    _duet_names_sh: list[str] = []
    _tl_sh = cp.get("concert_instrument_timeline") if isinstance(cp.get("concert_instrument_timeline"), list) else []
    for _tc_sh in _tl_sh:
        if isinstance(_tc_sh, dict) and str(_tc_sh.get("camera_type") or "").strip().lower() == "vocal_closeup":
            for _fn_sh in (_tc_sh.get("featured_members") or []):
                _fn_clean = str(_fn_sh or "").strip()
                if _fn_clean and _fn_clean not in _duet_names_sh:
                    _duet_names_sh.append(_fn_clean)
    _lyr_sh_txt = str(_eff_sh.get("song_lyrics") or "").lower()
    _has_duet_lyrics = ("female" in _lyr_sh_txt and "male" in _lyr_sh_txt) or ("duet" in _lyr_sh_txt) or ("duo:" in _lyr_sh_txt)
    if len(_duet_names_sh) >= 2:
        _duet_mic_rule = (
            f"DUET VOCALISTS MICROPHONE RULE: BOTH {_duet_names_sh[0]} AND {_duet_names_sh[1]} are singing this duet live — "
            f"BOTH of them MUST have visible microphones (handheld microphone or boom mic stand positioned right in front of them) while performing! "
        )
    elif _has_duet_lyrics and len(member_uris) >= 2:
        _duet_mic_rule = (
            "DUET VOCALISTS MICROPHONE RULE: This is a Male + Female DUET performance — "
            "BOTH the male lead singer AND a female co-singer MUST have visible microphones (handheld microphone or boom mic stand right in front of them) while singing! "
        )
    else:
        _duet_mic_rule = ""

    prompt = (
        f"SINGLE CLEAN FULL-BLEED 16:9 WIDE LIVE CONCERT STAGE HERO PHOTOGRAPH of the {age_cult} live music band performing together on stage. "
        f"BAND MEMBERS (EXACT COUNT: {len(member_uris)} musicians — depict ONLY ONE instance of each person, standing naturally on the stage floor with both feet planted or seated naturally at their instrument, NO jumping! STRICTLY ZERO extra uncast background drummers, drum kits, or extra musicians behind the band!): "
        f"{'; '.join(ref_lines)}. "
        f"{_duet_mic_rule}"
        f"MANDATORY COSTUME CHANGE RULE (CULTURE + SONG + LYRICS + BEATS + ENVIRONMENT): "
        f"COMPLETELY REPLACE the clothes shown in Ref 1..{len(member_uris)} — DO NOT reuse the plain casting t-shirts, jackets, colors, or outfits from Ref 1..{len(member_uris)}! "
        f"Use Ref 1..{len(member_uris)} STRICTLY for each musician's EXACT face, hairstyle, build, and signature instrument. "
        f"Dress ALL {len(member_uris)} band members in BRAND-NEW, VIVID, HIGH-BUDGET CONCERT STAGE OUTFITS synthesized from ALL FIVE pillars together ({_wardrobe_synthesis}) — distinct rich colors & silhouettes completely different from Ref 1..{len(member_uris)}, strictly gender-appropriate (male musicians wear ONLY menswear, female musicians wear ONLY womenswear). "
        f"CONCERT VENUE, TIME OF DAY & ENVIRONMENT (FOLLOW THIS EXACT SETTING — DO NOT default to a dark indoor neon arena unless specified here!): {venue_desc} "
        f"PHYSICAL GRAVITY & INSTRUMENT SUPPORT RULE: Every keyboard, synthesizer, and DJ deck MUST rest solidly on a sturdy matte-black metal X-stand or DJ booth table with visible legs planted firmly on the stage floor — NEVER floating or hanging in mid-air! Every carried dhol, percussion drum, or guitar MUST hang from a visible thick shoulder strap or rest on a solid floor stand — NEVER floating in air! "
        f"BACKDROP & ZERO-TEXT RULE: Behind the band, show ONLY pure abstract glowing geometric light beams, volumetric haze, and bokeh spotlights (NO giant text screen, NO banner, NO signboard!). STRICTLY ZERO readable text, ZERO letters, ZERO words anywhere in the frame, and ZERO brand logos on any amplifier or gear (pure unbranded matte-black equipment)! "
        f"{'DIRECTOR TWEAK: ' + tweak_txt + '. ' if tweak_txt else ''}"
        f"STRICTLY ONE SINGLE FULL-BLEED 35mm CONCERT PHOTOGRAPH — NO collage panels, NO Polaroid frames, NO split-screen, NO borders, NO text."
    )
    prompt = _strip_proper_nouns_sh(prompt)

    cfg = provider_config()
    fal_plat = cfg.platforms.get("fal")
    fal_key = fal_plat.api_key.get_secret_value() if (fal_plat and fal_plat.api_key) else ""
    oa_plat = cfg.platforms.get("openai")
    oa_key = oa_plat.api_key.get_secret_value() if (oa_plat and oa_plat.api_key) else ""
    oa_model = next(
        (r.model for r in cfg.roles.values() if r.platform == "openai" and r.model and ("image" in r.model or "dall-e" in r.model)),
        "gpt-image-2.6-sunburst",
    )

    img_bytes: bytes | None = None
    use_eng = str(data.engine or "gemini").strip().lower()
    if use_eng != "openai" and fal_key:
        try:
            ep = "fal-ai/nano-banana-pro/edit" if use_eng == "gemini_pro" else "fal-ai/nano-banana/edit"
            with tempfile.TemporaryDirectory(prefix="cc-stage-") as td:
                sp = _Path(td) / "stage.png"
                task = submit_fal(
                    fal_key,
                    ep,
                    {"prompt": prompt[:2400], "image_urls": member_uris, "aspect_ratio": "16:9", "num_images": 1, "output_format": "png"},
                )
                for _ in range(90):
                    resp = poll_fal(fal_key, ep, task)
                    if resp and (resp.get("images") or []):
                        download_media(resp["images"][0]["url"], fal_plat.media_hosts, sp, limit=32 * 1024 * 1024)
                        img_bytes = sp.read_bytes()
                        break
                    _t_sh.sleep(1.2)
        except Exception:
            img_bytes = None
    if not img_bytes and oa_key:
        try:
            img_bytes = submit_image_openai(oa_key, oa_model, prompt[:3000], member_raw_bytes[:4], quality="medium")
        except Exception:
            img_bytes = None
    if not img_bytes:
        raise HTTPException(502, "Failed to generate Concert Stage Hero Shot — check image provider credits.")

    cand_id = f"stage-{uuid.uuid4().hex[:10]}"
    cand_key = f"workspaces/{access.workspace_id}/songs/{song.id}/concert-collage/{cand_id}.png"
    storage().put(cand_key, img_bytes)
    existing = list(cp.get("concert_collage_candidates") or [])
    cand_obj = {
        "id": cand_id,
        "label": f"{band_name} Stage Hero #{len(existing) + 1}",
        "engine": use_eng,
    }
    existing.insert(0, cand_obj)
    cp["concert_collage_candidates"] = existing[:6]
    plan.checkpoint = cp
    db.commit()

    return {
        "band_name": band_name,
        "candidate": {
            **cand_obj,
            "preview_url": f"/api/v1/songs/{song.id}/workflow/concert-collage/candidates/{cand_id}",
        },
    }


@router.delete("/songs/{song_id}/workflow/character-casting/candidates")
def clear_character_casting_candidates(
    song_id: uuid.UUID,
    db: DB,
    access: Tenant,
    character: str = Query(default=""),
):
    """Clear the generated character casting candidate portraits for the active character."""
    access.require()
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        return {"cleared": 0}
    cp = dict(plan.checkpoint or {})
    cleared = 0
    if character.strip():
        ck = _char_key(character)
        by_char = dict(cp.get("casting_by_character") or {})
        cstate = dict(by_char.get(ck) or {})
        old_cands = cstate.pop("candidates", []) or []
        by_char[ck] = cstate
        cp["casting_by_character"] = by_char
        for c in old_cands:
            if isinstance(c, dict) and c.get("logical_key"):
                try:
                    storage().delete(str(c["logical_key"]))
                except Exception:
                    pass
        cleared += len(old_cands)
        # Only remove top-level legacy casting_candidates if they are NOT referenced by another character
        other_keys = {
            str(oc.get("logical_key") or "")
            for ock, ost in by_char.items()
            if ock != ck and isinstance(ost, dict)
            for oc in (ost.get("candidates") or [])
            if isinstance(oc, dict) and oc.get("logical_key")
        }
        old_top = cp.pop("casting_candidates", []) or []
        for c in old_top:
            lk = str(c.get("logical_key") or "") if isinstance(c, dict) else ""
            if lk and lk not in other_keys:
                try:
                    storage().delete(lk)
                except Exception:
                    pass
    else:
        old_top = cp.pop("casting_candidates", []) or []
        for c in old_top:
            if isinstance(c, dict) and c.get("logical_key"):
                try:
                    storage().delete(str(c["logical_key"]))
                except Exception:
                    pass
        cleared += len(old_top)
    plan.checkpoint = cp
    db.commit()
    return {"cleared": cleared}


@router.get("/songs/{song_id}/workflow/character-casting/preview/{cand_id}")
def preview_casting_candidate(song_id: uuid.UUID, cand_id: str, db: DB, access: Tenant):
    from fastapi.responses import Response

    song = scoped(db, Song, song_id, access)
    safe_id = "".join(ch for ch in cand_id if ch.isalnum() or ch in "-_")
    key = f"workspaces/{access.workspace_id}/songs/{song.id}/casting/{safe_id}.png"
    try:
        raw = storage().get(key)
    except Exception:
        raise HTTPException(404, "Casting candidate image not found") from None
    return Response(content=raw, media_type="image/png")


from pydantic import BaseModel as _CastingBaseModel, Field as _CastingField


class CastingGenerateInput(_CastingBaseModel):
    tweak_notes: str = _CastingField(default="", max_length=600)
    image_style: str = _CastingField(default="", max_length=60)
    image_engine: str = _CastingField(default="", max_length=32)
    character: str = _CastingField(default="", max_length=120)


@router.post("/songs/{song_id}/workflow/character-casting/generate")
def generate_character_casting(song_id: uuid.UUID, data: CastingGenerateInput, db: DB, access: Tenant):
    """Generate 3 distinct plain-gray solo casting portraits in parallel via fal-ai/nano-banana (~6-8s)."""
    from concurrent.futures import ThreadPoolExecutor
    import time as _time
    import tempfile as _tempfile
    from pathlib import Path as _Path
    from musicstudio.media_providers import download_media, poll_fal, submit_fal
    from musicstudio.providers import provider_config

    access.require()
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        raise HTTPException(409, "No creative plan found for this song")

    sel = (plan.selection or {}) if isinstance(plan.selection, dict) else {}
    eff = (plan.effective or {}) if isinstance(plan.effective, dict) else {}
    cp = (plan.checkpoint or {}) if isinstance(plan.checkpoint, dict) else {}
    eff_style = _resolve_plan_image_style(sel, eff, cp, data.image_style)

    chars_list = _parse_casting_characters(sel, song.title or "", eff, cp)
    char_name = data.character.strip() or chars_list[0]
    protag_bible = str(eff.get("protagonist_visual_bible") or "").strip()
    char_bible_slice = _extract_character_bible_slice(protag_bible, char_name, chars_list, cp)
    tweak = data.tweak_notes.strip()

    style_hint = {
        "mythological_vfx": (
            "Ultra-photorealistic Live-Action Epic Mythological Realism studio photograph shot on ARRI Alexa 65 70mm IMAX camera "
            "with 85mm prime lens — indistinguishable from a real live-action blockbuster film production still or real wildlife/actor photograph. "
            "Physically real micro-textures (natural human skin pores, real individual bird feathers and talons, authentic weathered metal and woven fabrics), "
            "natural optical depth of field, raw photographic realism — strictly NO cartoon, NO 3D video-game render, NO CGI toy look, NO painted sun halo, NO digital illustration"
        ),
        "realistic_grandeur": "70mm ARRI Alexa live-action cinema casting photograph, natural weathered skin pores or real wildlife textures, authentic handwoven garments, zero CGI or illustration",
        "digital_art": "Museum-grade luminous celestial devotional digital painting portrait, radiant divine grace",
        "oil_painting": "Classical Raja Ravi Varma devotional oil painting portrait, rich impasto brushwork",
        "3d": "Sculpted 3D temple murti sacred portrait, refined materials",
        "watercolor": "Luminous fine-art watercolor sacred portrait",
    }.get(eff_style, "70mm live-action cinema casting photograph, razor-sharp 85mm portrait lens")

    fal_plat = provider_config().platforms.get("fal")
    if not fal_plat or not fal_plat.api_key:
        raise HTTPException(503, "fal.ai provider is not configured")
    fal_key = fal_plat.api_key.get_secret_value()
    media_hosts = fal_plat.media_hosts

    _is_mythological_world = str(sel.get("world") or "").strip().lower() == "mythological"
    if _is_mythological_world:
        variants = [
            (
                "Divine Golden Radiance",
                "grand epic mythological divine lustre, radiant warm golden rim-light aura and subtle photorealistic celestial glow, regal ceremonial silks with intricate woven gold border, luminous sacred adornments and tilak, awe-inspiring divine majesty while preserving 100% authentic facial likeness",
            ),
            (
                "Celestial Temple Majesty",
                "monumental 70mm IMAX mythological cinema lighting with sculpted amber-gold & cool celestial rim highlights, rich saffron-gold-ivory ceremonial drapery, fresh sacred garland and authentic spiritual ornaments, commanding divine charisma and serene power",
            ),
            (
                "Cosmic Aura & Sacred Grace",
                "breathtaking live-action epic mythological hero lighting with soft optical volumetric golden light halo behind shoulders (real cinema lens glow, never flat cartoon), radiant compassionate eyes, grand ornate sacred attire and divine cosmic lustre",
            ),
        ]
    else:
        variants = [
            ("Natural Studio Key", "crisp natural 70mm live-action film studio lighting, commanding authentic presence, razor-sharp macro detail on real skin/feather/fabric textures"),
            ("Dramatic Cinema Rim", "sculpted cinema key light with subtle directional rim highlight on plain neutral gray, monumental live-action hero presence, optical depth"),
            ("Raw Close Study", "intimate 85mm telephoto live-action studio framing emphasizing lifelike eyes, natural micro-texture, raw unretouched film realism"),
        ]

    _is_sp_gen = (
        str(sel.get("format_category") or "") == "spiritual"
        or str(sel.get("production_format") or "").startswith("spiritual_")
        or bool(str(sel.get("deity_name") or "").strip())
    )
    chosen_engine = data.image_engine.strip() or ("gemini" if _is_sp_gen else "z_image")

    bp_g = cp.get("production_blueprint") if isinstance(cp.get("production_blueprint"), dict) else {}
    iconic_list_g = [
        str(x).strip().lower()
        for x in (cp.get("iconic_assets") or bp_g.get("iconic_assets") or [])
        if str(x or "").strip()
    ]
    _low_cn = char_name.lower()
    is_iconic_asset = (
        _low_cn in iconic_list_g
        or any(
            kw in _low_cn
            for kw in ("vimana", "chariot", "sword", "weapon", "bow", "palace", "temple", "fortress", "ship", "throne", "dwarkamai", "ashram", "chandrahasa")
        )
    )

    llm_asset_desc = ""
    if is_iconic_asset:
        existing_profiles = [
            p for p in (cp.get("iconic_asset_profiles") or bp_g.get("iconic_asset_profiles") or [])
            if isinstance(p, dict)
        ]
        matched_prof = next(
            (p for p in existing_profiles if str(p.get("name") or "").strip().lower() == _low_cn),
            None,
        )
        if not matched_prof:
            try:
                oa_plat = provider_config().platforms.get("openai")
                if oa_plat and oa_plat.api_key:
                    import httpx as _httpx_ld
                    import json as _json_ld

                    story_ctx = (
                        str(bp_g.get("enriched_story_prompt") or "")
                        or str(eff.get("story_summary") or "")
                        or str(bp_g.get("world_and_era_canon") or "")
                        or str(song.title or "")
                    )[:800]
                    ld_resp = _httpx_ld.post(
                        "https://api.openai.com/v1/chat/completions",
                        headers={
                            "Authorization": f"Bearer {oa_plat.api_key.get_secret_value()}",
                            "Content-Type": "application/json",
                        },
                        json={
                            "model": "gpt-4o",
                            "temperature": 0.4,
                            "max_tokens": 600,
                            "response_format": {"type": "json_object"},
                            "messages": [
                                {
                                    "role": "system",
                                    "content": (
                                        "You are an Academy-Award Production Designer writing a look-development brief "
                                        "for an iconic vehicle, weapon, artifact, or architectural set for a 70mm live-action film. "
                                        "Derive 100% of design, architecture, silhouette, materials, surface luster/shine/shimmer, colors, and light response "
                                        "authentically from the story, scripture, culture, era, and narrative function (for example, if characters stand, ride, or battle on an ancient mythic vehicle, "
                                        "preserve its true open-deck ancient architectural/chariot grandeur — NEVER modernize an ancient or mythological vehicle into an aerodynamic airplane, jet fuselage, or sci-fi tube!). "
                                        "Return ONLY a flat JSON object where EVERY value is a single plain-English sentence string (NO nested JSON objects or lists) "
                                        "with keys: name, asset_type, culture_and_era, materials_and_finish, silhouette_and_scale, lighting_and_atmosphere."
                                    ),
                                },
                                {
                                    "role": "user",
                                    "content": (
                                        f"Asset: {char_name}\n"
                                        f"Production title: {song.title or ''}\n"
                                        f"Visual style: {eff_style}\n"
                                        f"Story & world context: {story_ctx}"
                                    ),
                                },
                            ],
                        },
                        timeout=20.0,
                    )
                    if ld_resp.is_success:
                        raw_ld = ld_resp.json()["choices"][0]["message"]["content"]
                        parsed_ld = _json_ld.loads(raw_ld)
                        if isinstance(parsed_ld, dict) and parsed_ld.get("materials_and_finish"):
                            matched_prof = {
                                "name": char_name,
                                "asset_type": str(parsed_ld.get("asset_type") or "vehicle/artifact"),
                                "culture_and_era": str(parsed_ld.get("culture_and_era") or ""),
                                "materials_and_finish": str(parsed_ld.get("materials_and_finish") or ""),
                                "silhouette_and_scale": str(parsed_ld.get("silhouette_and_scale") or ""),
                                "lighting_and_atmosphere": str(parsed_ld.get("lighting_and_atmosphere") or ""),
                            }
                            updated_profiles = [*existing_profiles, matched_prof]
                            plan.checkpoint = {**(plan.checkpoint or {}), "iconic_asset_profiles": updated_profiles}
                            cp = dict(plan.checkpoint)
                            db.commit()
            except Exception as _ld_exc:
                import logging as _logging_ld
                _logging_ld.getLogger(__name__).warning(
                    "On-demand iconic asset look-dev spec skipped for %s: %s", char_name, _ld_exc
                )
        if isinstance(matched_prof, dict):
            parts = [
                f"{char_name} ({matched_prof.get('asset_type', '')}, {matched_prof.get('culture_and_era', '')})".strip(" ,()"),
                f"Materials & finish: {matched_prof.get('materials_and_finish', '')}",
                f"Silhouette & scale: {matched_prof.get('silhouette_and_scale', '')}",
                f"Lighting & surface response: {matched_prof.get('lighting_and_atmosphere', '')}",
            ]
            llm_asset_desc = ". ".join(p for p in parts if p and not p.endswith(": "))

    def _gen_one(v_label: str, v_nuance: str) -> dict | None:
        tweak_clause = f" User requested refinements: {tweak}." if tweak else ""
        if is_iconic_asset:
            world_desc = str(bp_g.get("world_and_era_canon") or eff.get("master_cinematic_vision") or "").strip()
            _asset_type_l = str((matched_prof or {}).get("asset_type") or "").lower()
            _is_location_set = any(
                tok in (_low_cn + " " + _asset_type_l)
                for tok in (
                    "cafe", "café", "coffee", "restaurant", "office", "home", "house", "apartment", "room",
                    "street", "park", "temple", "courtyard", "village", "building", "location", "interior",
                    "exterior", "setting", "venue", "hall", "palace", "shop", "market", "plaza", "campus", "garden",
                )
            )
            if _is_location_set:
                loc_angle = {
                    "Natural Studio Key": "wide-angle 35mm real-world architectural interior/exterior location photograph with bright natural daylight and clean crisp warm-white ambient lighting",
                    "Dramatic Cinema Rim": "cinematic golden-hour establishing location photograph with warm inviting natural lighting, glass reflections, and lush depth of field",
                    "Raw Close Study": "inviting eye-level interior atmosphere photograph showcasing authentic modern decor, real tables/lighting/textures, and lived-in realism",
                }.get(v_label, "wide-angle 35mm real-world architectural location photograph")
                asset_body = llm_asset_desc or f"Real-world authentic full-scale {char_name}. {world_desc[:360]}"
                prompt = (
                    f"Real-world 70mm live-action cinema location-scout photograph shot on ARRI Alexa 65 anamorphic lens. "
                    f"{loc_angle} of {char_name} — full-scale real physical environment, clean modern architectural lighting, "
                    f"zero people, zero animals. {asset_body[:900]}.{tweak_clause} "
                    f"Strictly NO miniature model, NO tabletop diorama, NO studio gray backdrop, NO vehicles or vans, NO gibberish signage text, NO cartoon."
                )
            else:
                camera_angle = {
                    "Natural Studio Key": "clean 3/4 establishing hero look-development angle under crisp directional studio key light",
                    "Dramatic Cinema Rim": "hero low-angle 3/4 view with sculpted directional rim light highlighting surface reflections and contours",
                    "Raw Close Study": "crisp high-key studio hero study showcasing full craftsmanship, surface luster, and fine architectural/material detail",
                }.get(v_label, "clean 3/4 establishing hero look-development angle")
                asset_body = llm_asset_desc or f"Authentic epic live-action cinema hero design of {char_name}. {world_desc[:360]}"
                prompt = (
                    f"Ultra-photorealistic 70mm cinema prop/object look-development photograph shot on ARRI Alexa 65 anamorphic lens. "
                    f"Solo study of ONE iconic {char_name} — {camera_angle}, ZERO people, ZERO animals, ZERO birds, ZERO living creatures. "
                    f"{asset_body[:950]}.{tweak_clause} "
                    f"Strictly NO cartoon, NO 3D video-game toy render, NO living creatures."
                )
        else:
            base_desc = (
                char_bible_slice
                if len(char_bible_slice) >= 15
                else f"Authentic live-action film casting photograph of {char_name} — single-headed, true physical form, natural anatomy, and authentic appearance true to {char_name}"
            )
            mythic_elev = (
                f" MYTHOLOGICAL DIVINE AVATAR ELEVATION (world='mythological'): Elevate {char_name} with grand, epic divine presence worthy of a revered mythological deity — "
                f"luminous golden-celestial rim light, authentic iconic traditional attire and sacred adornments/garlands/tilak true to {char_name}'s tradition, and transcendent magnetic charisma, "
                f"while preserving {char_name}'s 100% authentic recognizable facial likeness and spiritual essence."
                if _is_mythological_world
                else ""
            )
            prompt = (
                f"{style_hint}. Clean SOLO HOLLYWOOD STUDIO CHARACTER CASTING PORTRAIT of ONE SINGLE subject ({char_name}) "
                f"centered alone on a seamless uniform neutral studio backdrop (ONLY ONE figure in the entire frame, NO split-screen, NO side-by-side duplicate, NO text, NO labels, ZERO scenery, ZERO other characters): "
                f"a crisp three-quarter to full-body hero casting portrait facing slightly angled toward the camera so facial features, eyes, hair, ornaments, physique, and iconic attire are unmistakably clear. "
                f"STRICT GENDER-APPROPRIATE ATTIRE: male characters wear authentic men's clothing ONLY (strictly NO sarees, NO lehengas, NO dresses, NO women's blouses, NO feminine bangles); female characters wear authentic women's clothing ONLY (strictly NO beard or mustache). "
                f"Faithfully depict {char_name} in their true physical species and form strictly as described: "
                f"{base_desc[:540]}.{mythic_elev} Visual lighting nuance: {v_nuance}.{tweak_clause}"
            )
        if chosen_engine == "openai":
            cfg_oa = provider_config()
            oa_img_plat = cfg_oa.platforms.get("openai")
            oa_img_key = oa_img_plat.api_key.get_secret_value() if (oa_img_plat and oa_img_plat.api_key) else ""
            if not oa_img_key:
                raise RuntimeError("OpenAI API key not configured")
            oa_img_model = next(
                (r.model for r in cfg_oa.roles.values() if r.platform == "openai" and r.model and ("image" in r.model or "dall-e" in r.model)),
                "gpt-image-2.6-sunburst",
            )
            import base64 as _b64_oa
            import httpx as _httpx_oa

            r_oa = _httpx_oa.post(
                "https://api.openai.com/v1/images/generations",
                headers={"Authorization": f"Bearer {oa_img_key}", "Content-Type": "application/json"},
                json={
                    "model": oa_img_model,
                    "prompt": prompt[:3500],
                    "size": "1536x1024",
                    "quality": "medium",
                },
                timeout=90,
            )
            r_oa.raise_for_status()
            d_oa = (r_oa.json().get("data") or [{}])[0]
            b64_img = d_oa.get("b64_json")
            if b64_img:
                raw_oa_bytes = _b64_oa.b64decode(b64_img)
            elif d_oa.get("url"):
                raw_oa_bytes = _httpx_oa.get(d_oa["url"], timeout=60).content
            else:
                return None
            cand_id = uuid.uuid4().hex[:12]
            key = f"workspaces/{access.workspace_id}/songs/{song.id}/casting/{cand_id}.png"
            storage().put(key, raw_oa_bytes)
            return {"id": cand_id, "label": v_label, "logical_key": key}
        if chosen_engine == "z_image":
            ep = "fal-ai/z-image/turbo"
            payload_fal = {
                "prompt": prompt[:1850],
                "image_size": {"width": 1344, "height": 768},
                "num_inference_steps": 8,
                "num_images": 1,
                "output_format": "png",
                "enable_safety_checker": True,
            }
        elif chosen_engine == "imagen4":
            ep = "fal-ai/imagen4/preview"
            payload_fal = {
                "prompt": prompt[:1850],
                "aspect_ratio": "16:9",
                "num_images": 1,
            }
        else:
            ep = "fal-ai/nano-banana-pro"
            payload_fal = {
                "prompt": prompt[:1850],
                "aspect_ratio": "16:9",
                "num_images": 1,
                "output_format": "png",
            }
        task = submit_fal(fal_key, ep, payload_fal)
        res = None
        for _ in range(45):
            res = poll_fal(fal_key, ep, task)
            if res is not None:
                break
            _time.sleep(1.5)
        if not res or not (res.get("images") or []):
            return None
        cand_id = uuid.uuid4().hex[:12]
        with _tempfile.TemporaryDirectory(prefix="casting-") as td:
            out_p = _Path(td) / f"{cand_id}.png"
            download_media(res["images"][0]["url"], media_hosts, out_p, limit=16 * 1024 * 1024)
            key = f"workspaces/{access.workspace_id}/songs/{song.id}/casting/{cand_id}.png"
            storage().put(key, out_p.read_bytes())
        return {"id": cand_id, "label": v_label, "logical_key": key}

    gen_errors: list[str] = []

    def _gen_one_safe(v_label: str, v_nuance: str) -> dict | None:
        try:
            return _gen_one(v_label, v_nuance)
        except Exception as exc:
            resp = getattr(exc, "response", None)
            detail = ""
            if resp is not None:
                try:
                    detail = f"HTTP {resp.status_code}: {resp.text[:300]}"
                except Exception:
                    detail = str(exc)
            else:
                detail = str(exc)
            gen_errors.append(f"{v_label}: {detail}")
            return None

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [pool.submit(_gen_one_safe, lbl, nua) for lbl, nua in variants]
        created = [f.result() for f in futs]
    valid_cands = [c for c in created if c is not None]
    if not valid_cands:
        err_msg = gen_errors[0] if gen_errors else "Provider returned no images"
        raise HTTPException(502, f"Character casting failed ({chosen_engine}): {err_msg}")

    # ── AI VISION MYTHOLOGICAL / HISTORICAL CASTING CRITIC (~2s, ~$0.004) ────────
    # Automatically evaluates all generated portraits against authentic mythology/history
    # and marks the strongest match with a clear 1-2 sentence rationale.
    try:
        import base64 as _b64_ev
        import json as _json_ev
        import httpx as _httpx_ev

        oa_plat = provider_config().platforms.get("openai")
        oa_key = oa_plat.api_key.get_secret_value() if (oa_plat and oa_plat.api_key) else ""
        if oa_key and len(valid_cands) >= 2:
            content_parts: list[dict] = [
                {
                    "type": "text",
                    "text": (
                        f"You are an expert mythological, historical, and cinema casting director. "
                        f"Compare these {len(valid_cands)} casting portraits (Version 1 to Version {len(valid_cands)}) "
                        f"for '{char_name}' (context: {str(eff.get('chosen_story_theme') or sel.get('custom_theme') or char_name)[:200]}). "
                        f"Pick the SINGLE best version based on authentic mythology or real historical likeness, "
                        f"proper anatomy/iconography, absence of anachronistic clothes/props, and suitability for consistent video scenes. "
                        f"Reply ONLY with valid JSON: "
                        f'{{"recommended_index": 0, "reason": "1-2 concise sentences explaining why this version is the most authentic match"}} '
                        f"(where recommended_index is 0-based: 0=Version 1, 1=Version 2, 2=Version 3)."
                    ),
                }
            ]
            for idx_c, c_item in enumerate(valid_cands):
                c_bytes = storage().get(c_item["logical_key"])
                content_parts.append({"type": "text", "text": f"Version {idx_c + 1} ({c_item['label']}):"})
                content_parts.append(
                    {
                        "type": "image_url",
                        "image_url": {
                            "url": "data:image/png;base64," + _b64_ev.b64encode(c_bytes).decode("ascii"),
                            "detail": "low",
                        },
                    }
                )
            r_ev = _httpx_ev.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {oa_key}", "Content-Type": "application/json"},
                json={
                    "model": "gpt-4o-mini",
                    "response_format": {"type": "json_object"},
                    "max_tokens": 180,
                    "messages": [{"role": "user", "content": content_parts}],
                },
                timeout=20,
            )
            if r_ev.is_success:
                ev_txt = r_ev.json()["choices"][0]["message"]["content"]
                ev_obj = _json_ev.loads(ev_txt)
                rec_i = int(ev_obj.get("recommended_index", 0))
                rec_reason = str(ev_obj.get("reason") or "").strip()[:300]
                if 0 <= rec_i < len(valid_cands):
                    valid_cands[rec_i]["recommended"] = True
                    valid_cands[rec_i]["recommendation_reason"] = rec_reason
    except Exception:
        pass

    cp_gen = dict(plan.checkpoint or {})
    by_char_gen = dict(cp_gen.get("casting_by_character") or {})
    ck_gen = _char_key(char_name)
    cstate_gen = dict(by_char_gen.get(ck_gen) or {})
    cstate_gen["candidates"] = valid_cands
    by_char_gen[ck_gen] = cstate_gen
    cp_gen["casting_by_character"] = by_char_gen
    cp_gen["casting_candidates"] = valid_cands
    plan.checkpoint = cp_gen
    db.commit()
    return get_character_casting(song_id=song_id, db=db, access=access, image_style=eff_style, character=char_name)


class CastingSelectInput(_CastingBaseModel):
    candidate_id: str = _CastingField(default="", max_length=64)
    library_asset_id: str = _CastingField(default="", max_length=64)
    alias_actor_name: str = _CastingField(default="", max_length=120)
    tags: str = _CastingField(default="", max_length=300)
    image_style: str = _CastingField(default="", max_length=60)
    character: str = _CastingField(default="", max_length=120)


@router.post("/songs/{song_id}/workflow/character-casting/select")
def select_character_casting(song_id: uuid.UUID, data: CastingSelectInput, db: DB, access: Tenant):
    """Approve a generated portrait (saving + tagging it in Reference Library) or lock an existing library portrait."""
    from PIL import Image as _PILImage
    import io as _io
    from musicstudio.reference_library import load_reference_index, save_reference_index

    access.require()
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        raise HTTPException(409, "No creative plan found for this song")

    sel = dict(plan.selection or {})
    eff = (plan.effective or {}) if isinstance(plan.effective, dict) else {}
    cp = (plan.checkpoint or {}) if isinstance(plan.checkpoint, dict) else {}
    eff_style = (
        data.image_style.strip()
        or str(sel.get("image_style") or "").strip()
        or str(eff.get("recommended_image_style") or "mythological_vfx").strip()
    )
    if eff_style == "auto":
        eff_style = str(eff.get("recommended_image_style") or "mythological_vfx").strip()

    chars_list_sel = _parse_casting_characters(sel, song.title or "", eff, cp)
    char_name = data.character.strip() or chars_list_sel[0]

    if data.library_asset_id.strip():
        lib_id = data.library_asset_id.strip()
        idx_items = load_reference_index(access.workspace_id)
        found = next((it for it in idx_items if str(it.get("id") or "") == lib_id), None)
        if not found:
            raise HTTPException(404, "Reference library portrait not found")
        key = f"workspaces/{access.workspace_id}/reference_library/{lib_id}.png"
        approved_asset_id = lib_id
        approved_rec = {
            "id": lib_id,
            "title": str(found.get("title") or char_name),
            "tags": list(found.get("tags") or []),
            "image_style": str(found.get("image_style") or eff_style),
            "preview_url": f"/api/v1/reference-library/{lib_id}/image",
        }
    elif data.candidate_id.strip():
        safe_id = "".join(ch for ch in data.candidate_id.strip() if ch.isalnum() or ch in "-_")
        cand_key = f"workspaces/{access.workspace_id}/songs/{song.id}/casting/{safe_id}.png"
        try:
            png_bytes = storage().get(cand_key)
        except Exception:
            raise HTTPException(404, "Selected casting candidate not found") from None
        with _PILImage.open(_io.BytesIO(png_bytes)) as im:
            w, h = im.size
        asset_id = uuid.uuid4()
        key = f"workspaces/{access.workspace_id}/reference_library/{asset_id}.png"
        digest = storage().put(key, png_bytes)
        db.add(
            Asset(
                id=asset_id,
                workspace_id=access.workspace_id,
                created_by_user_id=access.user_id,
                logical_key=key,
                checksum=digest,
                size=len(png_bytes),
                media_type="image/png",
                source="reference-library",
            )
        )
        db.flush()
        raw_tags = [char_name, f"style:{eff_style}", "character-casting"]
        if data.tags.strip():
            raw_tags.extend(t.strip() for t in data.tags.split(",") if t.strip())
        dedup_tags = list(dict.fromkeys(t for t in raw_tags if t))
        title_str = f"{char_name} ({eff_style.replace('_', ' ')})"[:160]
        rec = {
            "id": str(asset_id),
            "title": title_str,
            "tags": dedup_tags,
            "image_style": eff_style,
            "search_query": char_name,
            "source_url": "",
            "width": w,
            "height": h,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        idx_items = load_reference_index(access.workspace_id)
        idx_items.insert(0, rec)
        save_reference_index(access.workspace_id, idx_items)
        approved_asset_id = str(asset_id)
        approved_rec = {**rec, "preview_url": f"/api/v1/reference-library/{asset_id}/image"}
    else:
        raise HTTPException(422, "Provide either candidate_id or library_asset_id")

    # Lock approved portrait per-character in CreativePlan.checkpoint (plan.selection is immutable after approval!)
    cp_sel = dict(plan.checkpoint or {})
    by_char_sel = dict(cp_sel.get("casting_by_character") or {})
    ck_sel = _char_key(char_name)
    cstate_sel = dict(by_char_sel.get(ck_sel) or {})
    cstate_sel["approved_asset_id"] = approved_asset_id
    cstate_sel["hero_portrait_key"] = key
    by_char_sel[ck_sel] = cstate_sel
    cp_sel["casting_by_character"] = by_char_sel
    cp_sel["hero_portrait_key"] = key
    cp_sel["approved_casting_asset_id"] = approved_asset_id

    # If reusing an existing Reference Library actor (Alias), also reuse their 4-angle turnaround & saved voice at $0!
    copied_ta_count = 0
    copied_voice_label = ""
    if data.library_asset_id.strip():
        _src_actor = data.alias_actor_name.strip() or str(approved_rec.get("title") or "").split("(")[0].strip()
        if _src_actor:
            _aliases_sel = dict(cp_sel.get("character_aliases") or {})
            if _src_actor.lower() != char_name.lower():
                _aliases_sel[char_name] = _src_actor
                cp_sel["character_aliases"] = _aliases_sel
            # Copy existing turnaround angles for _src_actor from Reference Library
            _ta_found: dict[str, str] = {}
            _src_low = _src_actor.lower()
            for _ri_a in idx_items:
                _rid_a = str(_ri_a.get("id") or "").strip()
                if not _rid_a:
                    continue
                _rt_low = [str(t or "").strip().lower() for t in (_ri_a.get("tags") or [])]
                _sq_low = str(_ri_a.get("search_query") or "").strip().lower()
                _ttl_low = str(_ri_a.get("title") or "").strip().lower()
                if _sq_low != _src_low and _src_low not in _rt_low and not _ttl_low.startswith(_src_low):
                    continue
                if "studio-portrait" in _rt_low or "studio-turnaround" in _rt_low or "clean studio" in _ttl_low:
                    if "side" in _ttl_low or "profile" in _ttl_low:
                        _ta_found.setdefault("side_profile", _rid_a)
                    elif "back" in _ttl_low:
                        _ta_found.setdefault("full_back", _rid_a)
                    elif "full" in _ttl_low:
                        _ta_found.setdefault("full_front", _rid_a)
                    elif "face" in _ttl_low or "close" in _ttl_low:
                        _ta_found.setdefault("closeup", _rid_a)
                    else:
                        _ta_found.setdefault(f"angle_{len(_ta_found)+1}", _rid_a)
            if _ta_found:
                _ta_all = dict(cp_sel.get("turnaround_assets") or {})
                _ta_all[char_name] = _ta_found
                cp_sel["turnaround_assets"] = _ta_all
                copied_ta_count = len(_ta_found)
            # Copy _src_actor's saved voice from any previous CreativePlan in this workspace
            try:
                _prev_plans_v = list(
                    db.scalars(
                        select(CreativePlan)
                        .where(CreativePlan.workspace_id == access.workspace_id)
                        .order_by(CreativePlan.created_at.desc())
                        .limit(25)
                    )
                )
                for _ppv in _prev_plans_v:
                    _pv_cp = _ppv.checkpoint if isinstance(_ppv.checkpoint, dict) else {}
                    _pv_map = _pv_cp.get("character_voices") if isinstance(_pv_cp.get("character_voices"), dict) else {}
                    for _pvn, _pvv in _pv_map.items():
                        if str(_pvn or "").strip().lower() == _src_low and isinstance(_pvv, dict) and (_pvv.get("voice") or _pvv.get("voice_id")):
                            _cur_cv = dict(cp_sel.get("character_voices") or {})
                            _cur_cv[char_name] = dict(_pvv)
                            cp_sel["character_voices"] = _cur_cv
                            copied_voice_label = str(_pvv.get("label") or _pvv.get("voice_id") or "")
                            break
                    if copied_voice_label:
                        break
            except Exception:
                pass

    plan.checkpoint = cp_sel
    latest_sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if latest_sv:
        latest_sv.checkpoint = {**(latest_sv.checkpoint or {}), "hero_portrait_key": key}
    db.commit()
    return {
        "approved": approved_rec,
        "turnaround_count": copied_ta_count,
        "copied_voice_label": copied_voice_label,
    }


class CastingUploadInput(_CastingBaseModel):
    image_data_url: str = _CastingField(min_length=20)
    tags: str = _CastingField(default="", max_length=300)
    image_style: str = _CastingField(default="", max_length=60)
    character: str = _CastingField(default="", max_length=120)


@router.post("/songs/{song_id}/workflow/character-casting/upload")
def upload_character_casting_reference(
    song_id: uuid.UUID,
    data: CastingUploadInput,
    db: DB,
    access: Tenant,
):
    """Upload a custom reference portrait (base64 data URL), save to Reference Library, and lock for all image generators."""
    import base64 as _b64
    from PIL import Image as _PILImage, ImageOps as _PILImageOps
    import io as _io
    from musicstudio.reference_library import load_reference_index, save_reference_index

    access.require()
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        raise HTTPException(409, "No creative plan found for this song")

    raw_b64 = data.image_data_url.strip()
    if "," in raw_b64:
        raw_b64 = raw_b64.split(",", 1)[1]
    try:
        raw_bytes = _b64.b64decode(raw_b64, validate=True)
    except Exception:
        raise HTTPException(400, "Invalid image encoding") from None
    if not raw_bytes:
        raise HTTPException(400, "Uploaded file is empty")
    if len(raw_bytes) >= 16 * 1024 * 1024:
        raise HTTPException(413, "Reference image must be smaller than 16 MB")

    try:
        with _PILImage.open(_io.BytesIO(raw_bytes)) as im:
            im = _PILImageOps.exif_transpose(im)
            if im.mode not in ("RGB", "RGBA"):
                im = im.convert("RGB")
            w, h = im.size
            buf = _io.BytesIO()
            im.save(buf, format="PNG")
            png_bytes = buf.getvalue()
    except Exception:
        raise HTTPException(400, "Invalid image file; please upload a PNG, JPG, or WebP image") from None

    sel = dict(plan.selection or {})
    eff = (plan.effective or {}) if isinstance(plan.effective, dict) else {}
    cp = (plan.checkpoint or {}) if isinstance(plan.checkpoint, dict) else {}
    eff_style = (
        data.image_style.strip()
        or str(sel.get("image_style") or "").strip()
        or str(eff.get("recommended_image_style") or "mythological_vfx").strip()
    )
    if eff_style == "auto":
        eff_style = str(eff.get("recommended_image_style") or "mythological_vfx").strip()

    chars_list_sel = _parse_casting_characters(sel, song.title or "", eff, cp)
    char_name = data.character.strip() or chars_list_sel[0]
    asset_id = uuid.uuid4()
    key = f"workspaces/{access.workspace_id}/reference_library/{asset_id}.png"
    digest = storage().put(key, png_bytes)
    db.add(
        Asset(
            id=asset_id,
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
            logical_key=key,
            checksum=digest,
            size=len(png_bytes),
            media_type="image/png",
            source="reference-library",
        )
    )
    db.flush()

    raw_tags = [char_name, f"style:{eff_style}", "uploaded-reference"]
    if data.tags.strip():
        raw_tags.extend(t.strip() for t in data.tags.split(",") if t.strip())
    dedup_tags = list(dict.fromkeys(t for t in raw_tags if t))
    title_str = f"{char_name} ({eff_style.replace('_', ' ')} · uploaded)"[:160]
    rec = {
        "id": str(asset_id),
        "title": title_str,
        "tags": dedup_tags,
        "image_style": eff_style,
        "search_query": char_name,
        "source_url": "",
        "width": w,
        "height": h,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    idx_items = load_reference_index(access.workspace_id)
    idx_items.insert(0, rec)
    save_reference_index(access.workspace_id, idx_items)

    approved_asset_id = str(asset_id)
    cp_up = dict(plan.checkpoint or {})
    by_char_up = dict(cp_up.get("casting_by_character") or {})
    ck_up = _char_key(data.character.strip() or char_name)
    cstate_up = dict(by_char_up.get(ck_up) or {})
    cstate_up["approved_asset_id"] = approved_asset_id
    cstate_up["hero_portrait_key"] = key
    by_char_up[ck_up] = cstate_up
    cp_up["casting_by_character"] = by_char_up
    cp_up["hero_portrait_key"] = key
    cp_up["approved_casting_asset_id"] = approved_asset_id
    plan.checkpoint = cp_up
    latest_sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if latest_sv:
        latest_sv.checkpoint = {**(latest_sv.checkpoint or {}), "hero_portrait_key": key}
    db.commit()
    return {"approved": {**rec, "preview_url": f"/api/v1/reference-library/{asset_id}/image"}}


@router.post("/songs/{song_id}/workflow/character-casting/extract-portrait")
def extract_clean_studio_portrait(
    song_id: uuid.UUID,
    db: DB,
    access: Tenant,
    character: str = Query(default=""),
    asset_id: str = Query(default=""),
):
    """Generate a 4-angle studio turnaround sheet in parallel (Front Face · 90° Side Profile · Full-Body Front · Full-Body Back).
    All 4 views are saved to the Reference Library and locked onto the plan checkpoint for every scene.
    """
    import base64 as _b64
    from concurrent.futures import ThreadPoolExecutor
    import io as _io
    import tempfile as _tempfile
    import time as _time
    from pathlib import Path as _Path
    from PIL import Image as _PILImage
    from musicstudio.media_providers import download_media, poll_fal, submit_fal
    from musicstudio.providers import provider_config
    from musicstudio.reference_library import load_reference_index, save_reference_index

    access.require()
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        raise HTTPException(409, "No creative plan found for this song")

    cp = dict(plan.checkpoint or {})
    src_key = ""
    if asset_id.strip():
        try:
            a_row = db.scalar(
                select(Asset).where(Asset.id == uuid.UUID(asset_id.strip()), Asset.workspace_id == access.workspace_id)
            )
            if a_row and a_row.logical_key:
                src_key = a_row.logical_key
        except Exception:
            src_key = ""
    if not src_key:
        src_key = str(cp.get("hero_portrait_key") or "").strip()
    if not src_key:
        raise HTTPException(409, "Lock a reference image first before extracting studio portraits")
    try:
        src_bytes = storage().get(src_key)
    except Exception:
        raise HTTPException(404, "Active reference image not found in storage") from None

    fal_plat = provider_config().platforms.get("fal")
    if not fal_plat or not fal_plat.api_key or not fal_plat.api_key.get_secret_value():
        raise HTTPException(503, "fal.ai provider is not configured")
    fal_key = fal_plat.api_key.get_secret_value()
    media_hosts = fal_plat.media_hosts

    sel = dict(plan.selection or {})
    eff = (plan.effective or {}) if isinstance(plan.effective, dict) else {}
    eff_style = str(sel.get("image_style") or eff.get("recommended_image_style") or "realistic_grandeur").strip()
    if eff_style == "auto":
        eff_style = str(eff.get("recommended_image_style") or "realistic_grandeur").strip()
    chars_list_ext = _parse_casting_characters(sel, song.title or "", eff, cp)
    char_name = character.strip() or chars_list_ext[0]
    _low_ext = char_name.lower()
    _bp_ext = cp.get("production_blueprint") if isinstance(cp.get("production_blueprint"), dict) else {}
    _bp_assets_ext = [
        str((a or {}).get("name") or "").strip().lower()
        for a in (_bp_ext.get("iconic_asset_profiles") or [])
        if isinstance(a, dict)
    ]
    _is_location_ext = (_low_ext in _bp_assets_ext) or any(
        tok in _low_ext
        for tok in (
            "cafe", "café", "coffee", "restaurant", "office", "home", "house", "apartment", "room",
            "street", "park", "temple", "courtyard", "village", "building", "location", "interior",
            "exterior", "setting", "venue", "hall", "palace", "shop", "market", "plaza", "campus",
            "garden", "stage", "chariot", "ship", "vehicle", "bridge", "fort", "square", "monument",
        )
    )
    # Infer entity-type tag: 'asset' | 'animal' | 'female' | 'male'
    _entity_tag = "asset" if _is_location_ext else ""
    if not _entity_tag:
        _bp_char_match = next(
            (
                c for c in (_bp_ext.get("characters") or [])
                if isinstance(c, dict) and str(c.get("name") or "").strip().lower() == _low_ext
            ),
            None,
        )
        _sp_ext = str((_bp_char_match or {}).get("species_or_type") or "").strip().lower()
        _gn_ext = str((_bp_char_match or {}).get("gender") or "").strip().lower()
        _all_desc_ext = f"{_low_ext} {_sp_ext} {str((_bp_char_match or {}).get('role') or '').lower()} {str((_bp_char_match or {}).get('physique_and_features') or '').lower()}"
        _animal_words = (
            "animal", "dog", "pup", "puppy", "retriever", "cat", "bird", "eagle", "lion", "tiger",
            "horse", "elephant", "cow", "bull", "peacock", "deer", "monkey", "wolf", "bear", "snake",
            "garuda", "jatayu", "nandi", "creature", "pet", "wildlife",
        )
        if any(w in _all_desc_ext for w in _animal_words) and _sp_ext != "human":
            _entity_tag = "animal"
        elif _gn_ext in {"female", "woman", "girl", "f"}:
            _entity_tag = "female"
        elif _gn_ext in {"male", "man", "boy", "m"}:
            _entity_tag = "male"
        elif any(w in _all_desc_ext for w in ("woman", "female", "girl", "goddess", "devi", "mother", "amma", "lakshmi", "sita", "durga", "saraswati", "wife", "sister", "daughter")):
            _entity_tag = "female"
        else:
            _entity_tag = "male"

    data_uri = "data:image/png;base64," + _b64.b64encode(src_bytes).decode("ascii")
    ep = "fal-ai/nano-banana/edit"

    if _is_location_ext:
        specs = [
            (
                "sheet",
                "16:9",
                f"{char_name} (4-Angle Location & Asset Sheet)",
                (
                    f"Create ONE clean 16:9 4-PANEL ARCHITECTURAL & SET REFERENCE SHEET of this EXACT SAME {char_name}, "
                    f"arranged neatly side-by-side in 4 crisp panels: "
                    f"(1) Exterior / Wide Establishing View, (2) 3/4 Left Angle Overview, (3) 3/4 Right Angle View, (4) Reverse / Architectural Detail Angle. "
                    f"Preserve 100% of its exact architecture, materials, colors, lighting, and decor from the reference photo across all 4 panels. "
                    f"Zero people, zero animals, zero text, zero labels, crisp 70mm cinema photography."
                ),
            ),
        ]
    elif _entity_tag == "animal":
        specs = [
            (
                "sheet",
                "16:9",
                f"{char_name} (4-Pose Studio Sheet)",
                (
                    f"Create ONE clean 16:9 4-POSE STUDIO CHARACTER REFERENCE SHEET of this EXACT SAME animal/creature ({char_name}), "
                    f"arranged neatly side-by-side in 4 crisp panels on a uniform plain neutral mid-gray studio backdrop: "
                    f"(1) Front face close-up, (2) 90-degree side profile, (3) Full-body standing front view, (4) Full-body rear/back view. "
                    f"Preserve 100% of its exact fur/feathers, markings, eyes, ears, stature, and colors from the reference photo across all 4 panels — "
                    f"completely remove all background scenery. Soft even neutral studio lighting, zero text, zero labels."
                ),
            ),
        ]
    else:
        _is_recurring_film_cast = str(sel.get("production_format") or "").strip().lower().startswith(("movie_", "webseries_"))
        _film_neutral_outfit_rule = (
            "Dress them in clean, timeless NEUTRAL STUDIO CASTING CLOTHES (plain matte charcoal-black fitted crew-neck t-shirt/top and clean dark trousers/jeans — zero costume props!) so this actor sheet can be reused across future episodes in brand-new outfits. "
            if _is_recurring_film_cast
            else "Preserve 100% of their exact outfit from the reference photo across all 4 panels. "
        )
        specs = [
            (
                "sheet",
                "16:9",
                f"{char_name} (4-Pose Studio Sheet)",
                (
                    f"Create ONE clean 16:9 4-POSE STUDIO CHARACTER REFERENCE SHEET of this EXACT SAME person ({char_name}), "
                    f"arranged neatly side-by-side in 4 crisp panels on a uniform plain neutral mid-gray studio backdrop: "
                    f"(1) Front-facing head-and-shoulders close-up, (2) 90-degree side profile view, "
                    f"(3) Full-body standing front view (head-to-toe), (4) Full-body rear/back view (head-to-toe). "
                    f"Preserve 100% of their exact face, eyes, hair, facial hair, grooming, and build from the reference photo across all 4 panels. "
                    f"{_film_neutral_outfit_rule}"
                    f"Completely remove all background scenery and props. Soft even neutral studio lighting, crisp 85mm studio casting photography, zero text, zero labels."
                ),
            ),
        ]

    def _run_extract(kind: str, aspect: str, title: str, prompt_txt: str) -> tuple[str, str, bytes] | None:
        try:
            task = submit_fal(
                fal_key,
                ep,
                {
                    "prompt": prompt_txt,
                    "image_urls": [data_uri],
                    "aspect_ratio": aspect,
                    "num_images": 1,
                    "output_format": "png",
                },
            )
            res = None
            for _ in range(45):
                res = poll_fal(fal_key, ep, task)
                if res is not None:
                    break
                _time.sleep(1.5)
            if res and (res.get("images") or []):
                with _tempfile.TemporaryDirectory(prefix=f"extract-{kind}-") as td:
                    out_p = _Path(td) / f"{kind}.png"
                    download_media(res["images"][0]["url"], media_hosts, out_p, limit=16 * 1024 * 1024)
                    return kind, title, out_p.read_bytes()
        except Exception:
            pass
        # Automatic OpenAI /v1/images/edits fallback if fal.ai is locked or unavailable
        cfg_ext = provider_config()
        oa_ext_plat = cfg_ext.platforms.get("openai")
        oa_ext_key = oa_ext_plat.api_key.get_secret_value() if (oa_ext_plat and oa_ext_plat.api_key) else ""
        if not oa_ext_key:
            return None
        oa_ext_model = next(
            (r.model for r in cfg_ext.roles.values() if r.platform == "openai" and r.model and ("image" in r.model or "dall-e" in r.model)),
            "gpt-image-2.6-sunburst",
        )
        oa_size = "1536x1024" if aspect == "16:9" else ("1024x1536" if aspect == "2:3" else "1024x1024")
        import httpx as _httpx_ext

        r_ext = _httpx_ext.post(
            "https://api.openai.com/v1/images/edits",
            headers={"Authorization": f"Bearer {oa_ext_key}"},
            data={"model": oa_ext_model, "prompt": prompt_txt[:3500], "size": oa_size, "quality": "medium"},
            files={"image": ("ref.png", src_bytes, "image/png")},
            timeout=120,
        )
        r_ext.raise_for_status()
        d_ext = (r_ext.json().get("data") or [{}])[0]
        if d_ext.get("b64_json"):
            return kind, title, _b64.b64decode(d_ext["b64_json"])
        if d_ext.get("url"):
            return kind, title, _httpx_ext.get(d_ext["url"], timeout=60).content
        return None

    with ThreadPoolExecutor(max_workers=4) as pool:
        futs = [pool.submit(_run_extract, k, a, t, p) for k, a, t, p in specs]
        extracted = [f.result() for f in futs]

    valid = [x for x in extracted if x is not None]
    if not valid:
        raise HTTPException(502, "Could not extract clean studio portraits; please retry")

    idx_items = load_reference_index(access.workspace_id)
    # Remove the raw single approved portrait from Reference Library so ONLY the clean 1-image 4-Pose Sheet stays!
    if asset_id:
        _src_aid_str = str(asset_id).strip()
        idx_items = [it for it in idx_items if str(it.get("id") or "") != _src_aid_str]
    saved_recs: dict[str, tuple[str, str, dict]] = {}
    for kind, title, png_bytes in valid:
        with _PILImage.open(_io.BytesIO(png_bytes)) as im:
            w, h = im.size
        new_aid = uuid.uuid4()
        key = f"workspaces/{access.workspace_id}/reference_library/{new_aid}.png"
        digest = storage().put(key, png_bytes)
        db.add(
            Asset(
                id=new_aid,
                workspace_id=access.workspace_id,
                created_by_user_id=access.user_id,
                logical_key=key,
                checksum=digest,
                size=len(png_bytes),
                media_type="image/png",
                source="reference-library",
            )
        )
        _sheet_tags = [char_name, _entity_tag, f"style:{eff_style}", "studio-portrait", "4-pose-sheet"]
        rec = {
            "id": str(new_aid),
            "title": title[:160],
            "tags": list(dict.fromkeys(t for t in _sheet_tags if t)),
            "image_style": eff_style,
            "search_query": char_name,
            "source_url": "",
            "width": w,
            "height": h,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        idx_items.insert(0, rec)
        saved_recs[kind] = (str(new_aid), key, {**rec, "preview_url": f"/api/v1/reference-library/{new_aid}/image"})

    db.flush()
    save_reference_index(access.workspace_id, idx_items)

    primary = saved_recs.get("sheet") or saved_recs.get("standing") or saved_recs.get("closeup")
    secondary = saved_recs.get("closeup") if "standing" in saved_recs else None
    assert primary is not None
    primary_id, primary_key, primary_rec = primary

    turnaround_map = dict((plan.checkpoint or {}).get("turnaround_assets") or {})
    turnaround_map[char_name] = {k: v[0] for k, v in saved_recs.items()}

    new_cp = {
        **(plan.checkpoint or {}),
        "hero_portrait_key": primary_key,
        "approved_casting_asset_id": primary_id,
        "turnaround_assets": turnaround_map,
    }
    if secondary:
        new_cp["approved_secondary_asset_id"] = secondary[0]
    else:
        new_cp.pop("approved_secondary_asset_id", None)
    plan.checkpoint = new_cp

    latest_sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if latest_sv:
        latest_sv.checkpoint = {**(latest_sv.checkpoint or {}), "hero_portrait_key": primary_key, "turnaround_assets": turnaround_map}
    db.commit()
    return {
        "approved": primary_rec,
        "secondary": secondary[2] if secondary else None,
        "turnaround": {k: v[2] for k, v in saved_recs.items()},
    }


class DirectorsCutInput(BaseModel):
    shot_order: list[int] = Field(default_factory=list, max_length=200)
    transitions: dict[str, str] = Field(default_factory=dict)


@router.post("/songs/{song_id}/workflow/directors-cut")
def save_directors_cut(song_id: uuid.UUID, data: DirectorsCutInput, db: DB, access: Tenant):
    """Save non-destructive Director's Cut timeline (shot reorder/omit + per-cut transition styles)."""
    access.require()
    song = scoped(db, Song, song_id, access)
    sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if not sv:
        raise HTTPException(404, "No storyboard/video found for this song")
    allowed_tr = {"auto", "hard_cut", "fade", "fadeblack", "flash_white"}
    clean_tr = {str(k): str(v) for k, v in (data.transitions or {}).items() if str(v) in allowed_tr}
    cp = dict(sv.checkpoint or {})
    cp["directors_cut"] = {"shot_order": [int(x) for x in data.shot_order], "transitions": clean_tr}
    sv.checkpoint = cp
    db.commit()
    return {"song_video_id": str(sv.id), "directors_cut": cp["directors_cut"]}


@router.post("/songs/{song_id}/workflow/preview-cut")
def render_rough_cut_preview(
    song_id: uuid.UUID,
    db: DB,
    access: Tenant,
    cinemascope_239: bool = Query(default=False),
    beat_sync: bool = Query(default=True),
    speed_ramp: bool = Query(default=True),
    title_cards: bool = Query(default=True),
    smart_clip_extension: bool = Query(default=True),
):
    """Render a fast (~15s) 720p Director's Rough Cut proxy preview using existing video clips + cached foley."""
    import tempfile
    from musicstudio.models import Asset
    from musicstudio.song_video_jobs import materialize, render_motion
    from musicstudio.storage import storage as _storage

    access.require()
    song = scoped(db, Song, song_id, access)
    sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if not sv:
        raise HTTPException(409, "Generate Video Clips first before rendering a Rough Cut preview.")
    clips = list(
        db.scalars(
            select(SongVideoClip)
            .where(SongVideoClip.song_video_id == sv.id, SongVideoClip.workspace_id == access.workspace_id)
            .order_by(SongVideoClip.position.asc())
        )
    )
    if not clips:
        raise HTTPException(409, "No video clips ready yet for Rough Cut preview.")
    ov_ver_id = (sv.checkpoint or {}).get("override_song_version_id")
    ver_id = uuid.UUID(str(ov_ver_id)) if ov_ver_id else sv.song_version_id
    version = db.get(SongVersion, ver_id) if ver_id else None
    if not version or not version.asset_id:
        raise HTTPException(409, "Audio track is required for Rough Cut preview.")
    plan_row = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    bp = (plan_row.checkpoint or {}).get("production_blueprint") if (plan_row and isinstance(plan_row.checkpoint, dict)) else {}
    opts = sv.payload.get("options") or {}
    is_spiritual_p = (
        opts.get("theme") in {"spiritual_devotional", "spiritual_mantra"}
        or opts.get("mood") == "devotional"
        or bool((opts.get("deity_name") or "").strip())
    )
    with tempfile.TemporaryDirectory(prefix="studio-roughcut-") as tmp:
        root = Path(tmp)
        clip_paths = [materialize(db, c.asset_id, sv.workspace_id, root, f"clip-{c.position}") for c in clips]
        audio_p = materialize(db, version.asset_id, sv.workspace_id, root, "audio")
        out_mp4 = root / "rough-cut-720p.mp4"
        cache_root = _storage().path(f"workspaces/{sv.workspace_id}/song-videos/{sv.id}/720p-preview-cache")
        render_motion(
            clip_paths,
            audio_p,
            out_mp4,
            sv.payload["duration_seconds"],
            "720p",
            sv.payload.get("vfx") or {},
            sv.payload["timeline"],
            False,
            cache_dir=cache_root,
            smart_clip_extension=smart_clip_extension,
            is_spiritual=is_spiritual_p,
            production_format=str(opts.get("production_format") or ""),
            cinemascope_239=cinemascope_239,
            enable_beat_sync=beat_sync,
            enable_speed_ramp=speed_ramp,
            enable_ai_foley=False,
            opening_title_card=str((bp or {}).get("opening_title_card") or song.title or "") if title_cards else "",
            closing_epilogue_line=str((bp or {}).get("closing_epilogue_line") or "") if title_cards else "",
            directors_cut=(sv.checkpoint or {}).get("directors_cut") if isinstance((sv.checkpoint or {}).get("directors_cut"), dict) else None,
            dialogue_characters=(bp or {}).get("characters") if isinstance((bp or {}).get("characters"), list) else None,
            dialogue_language=str(song.language or "en"),
            no_repeat_shots=bool(
                str((plan_row.selection if plan_row and isinstance(plan_row.selection, dict) else {}).get("format_category") or opts.get("format_category") or "") == "storytelling"
                or str((plan_row.selection if plan_row and isinstance(plan_row.selection, dict) else {}).get("storytelling_audio_mode") or opts.get("storytelling_audio_mode") or "") in {"suno_pure_bgm", "suno_bgm_tts", "tts_builtin_bgm"}
            ),
        )
        aid = uuid.uuid4()
        logical = f"workspaces/{sv.workspace_id}/song-videos/{sv.id}/rough-cut-720p-{aid.hex[:8]}.mp4"
        raw_bytes = out_mp4.read_bytes()
        digest = _storage().put(logical, raw_bytes)
        db.add(
            Asset(
                id=aid,
                workspace_id=sv.workspace_id,
                created_by_user_id=access.user_id,
                logical_key=logical,
                checksum=digest,
                size=len(raw_bytes),
                media_type="video/mp4",
                source="song-video-preview",
            )
        )
        cp = dict(sv.checkpoint or {})
        cp["rough_cut_asset_id"] = str(aid)
        sv.checkpoint = cp
        db.commit()
        return {"asset_id": str(aid), "size_mb": round(len(raw_bytes) / (1024 * 1024), 2)}


@router.post("/songs/{song_id}/workflow/vertical-trailer")
def render_vertical_trailer_endpoint(
    song_id: uuid.UUID,
    db: DB,
    access: Tenant,
    target_seconds: int = Query(default=24, ge=12, le=45),
):
    """1-click 9:16 Vertical Trailer (YouTube Shorts / Reels, 1080x1920) auto-cut from top climax/building shots."""
    import tempfile
    from musicstudio.cinema_polish import render_vertical_trailer_9x16
    from musicstudio.models import Asset
    from musicstudio.song_video_jobs import materialize
    from musicstudio.storage import storage as _storage

    access.require()
    song = scoped(db, Song, song_id, access)
    sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if not sv:
        raise HTTPException(409, "Generate Video Clips first before building a 9:16 Vertical Trailer.")
    clips = list(
        db.scalars(
            select(SongVideoClip)
            .where(SongVideoClip.song_video_id == sv.id, SongVideoClip.workspace_id == access.workspace_id)
            .order_by(SongVideoClip.position.asc())
        )
    )
    if not clips:
        raise HTTPException(409, "No video clips ready yet for 9:16 Vertical Trailer.")
    ov_ver_id = (sv.checkpoint or {}).get("override_song_version_id")
    ver_id = uuid.UUID(str(ov_ver_id)) if ov_ver_id else sv.song_version_id
    version = db.get(SongVersion, ver_id) if ver_id else None
    if not version or not version.asset_id:
        raise HTTPException(409, "Audio track is required for 9:16 Vertical Trailer.")
    plan_row = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    bp = (plan_row.checkpoint or {}).get("production_blueprint") if (plan_row and isinstance(plan_row.checkpoint, dict)) else {}
    trailer_title = str((bp or {}).get("opening_title_card") or song.title or "").strip()
    with tempfile.TemporaryDirectory(prefix="studio-vtrailer-") as tmp:
        root = Path(tmp)
        clip_paths = [materialize(db, c.asset_id, sv.workspace_id, root, f"clip-{c.position}") for c in clips]
        audio_p = materialize(db, version.asset_id, sv.workspace_id, root, "audio")
        out_mp4 = root / "vertical-trailer-9x16.mp4"
        res_p = render_vertical_trailer_9x16(
            clip_paths,
            audio_p,
            sv.payload.get("timeline") or [],
            trailer_title,
            out_mp4,
            target_seconds=float(target_seconds),
        )
        if not res_p or not res_p.exists():
            raise HTTPException(500, "Failed to render 9:16 vertical trailer")
        aid = uuid.uuid4()
        logical = f"workspaces/{sv.workspace_id}/song-videos/{sv.id}/vertical-trailer-9x16-{aid.hex[:8]}.mp4"
        raw_bytes = res_p.read_bytes()
        digest = _storage().put(logical, raw_bytes)
        db.add(
            Asset(
                id=aid,
                workspace_id=sv.workspace_id,
                created_by_user_id=access.user_id,
                logical_key=logical,
                checksum=digest,
                size=len(raw_bytes),
                media_type="video/mp4",
                source="song-video-trailer",
            )
        )
        cp = dict(sv.checkpoint or {})
        cp["vertical_trailer_asset_id"] = str(aid)
        sv.checkpoint = cp
        db.commit()
        return {"asset_id": str(aid), "size_mb": round(len(raw_bytes) / (1024 * 1024), 2)}


@router.post("/songs/{song_id}/workflow/qa-clips")
def scan_clips_motion_qa(song_id: uuid.UUID, db: DB, access: Tenant):
    """Run 3-frame Vision Motion QA across all existing generated clips (~$0.0005/clip) to flag hallucinations, extra limbs, watches, or distortion."""
    import tempfile
    from concurrent.futures import ThreadPoolExecutor
    from musicstudio.cinema_polish import check_clip_motion_qa
    from musicstudio.providers import provider_config
    from musicstudio.song_video_jobs import materialize

    access.require()
    song = scoped(db, Song, song_id, access)
    sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if not sv:
        raise HTTPException(404, "No video clips found for this song")
    oa_p = provider_config().platforms.get("openai")
    oa_k = oa_p.api_key.get_secret_value() if (oa_p and oa_p.api_key) else ""
    if not oa_k:
        raise HTTPException(409, "OpenAI API key is required for Vision Motion QA")
    clips = list(
        db.scalars(
            select(SongVideoClip)
            .where(SongVideoClip.song_video_id == sv.id, SongVideoClip.workspace_id == access.workspace_id)
            .order_by(SongVideoClip.position.asc())
        )
    )
    if not clips:
        raise HTTPException(409, "No generated video clips to scan yet")
    with tempfile.TemporaryDirectory(prefix="studio-qa-scan-") as tmp:
        root = Path(tmp)
        mat_clips = [(c.position, materialize(db, c.asset_id, sv.workspace_id, root, f"qa-clip-{c.position}")) for c in clips]
        results: dict[str, dict] = {}
        _tl_qa = sv.payload.get("timeline") or []
        _cm_qa = (sv.checkpoint or {}).get("clip_models") or {}
        with ThreadPoolExecutor(max_workers=4) as pool:
            futs = {}
            for pos, p in mat_clips:
                _sh_q = _tl_qa[pos] if pos < len(_tl_qa) and isinstance(_tl_qa[pos], dict) else {}
                _ctx_q = {
                    "shot_number": pos + 1,
                    "chain_to_next": bool(_sh_q.get("chain_to_next")),
                    "fal_model": str(_cm_qa.get(str(pos)) or _sh_q.get("fal_model") or ""),
                }
                futs[pool.submit(check_clip_motion_qa, p, oa_k, _ctx_q)] = pos
            for fut, pos in futs.items():
                results[str(pos)] = fut.result()
    cp = dict(sv.checkpoint or {})
    cp["clip_qa"] = {**(cp.get("clip_qa") or {}), **results}
    sv.checkpoint = cp
    db.commit()
    flagged = [int(k) + 1 for k, v in results.items() if not v.get("pass", True)]
    return {"scanned": len(results), "flagged_shots": sorted(flagged), "results": results}


@router.post("/songs/{song_id}/qa-scan-images")
def qa_scan_song_images(song_id: uuid.UUID, db: DB, access: Tenant):
    """Run high-detail Vision QA across all generated storyboard images and flag anatomy, cloning, or style defects."""
    from concurrent.futures import ThreadPoolExecutor
    from pathlib import Path
    import tempfile
    from musicstudio.cinema_polish import check_image_qa
    from musicstudio.media_jobs import materialize
    from musicstudio.providers import provider_config

    access.require()
    song = scoped(db, Song, song_id, access)
    sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if not sv:
        raise HTTPException(404, "No storyboard images found for this song")
    oa_p = provider_config().platforms.get("openai")
    oa_k = oa_p.api_key.get_secret_value() if (oa_p and oa_p.api_key) else ""
    if not oa_k:
        raise HTTPException(409, "OpenAI API key is required for Vision Image QA")
    pictures = list(
        db.scalars(
            select(SongVideoImage)
            .where(SongVideoImage.song_video_id == sv.id, SongVideoImage.workspace_id == access.workspace_id)
            .order_by(SongVideoImage.position.asc())
        )
    )
    if not pictures:
        raise HTTPException(409, "No generated images to scan yet")
    img_style = str((sv.payload.get("options") or {}).get("image_style") or "")
    prompts_list = sv.payload.get("prompts") or []
    tweaks_map = (sv.checkpoint or {}).get("prompt_tweaks") or {}
    with tempfile.TemporaryDirectory(prefix="studio-img-qa-") as tmp:
        root = Path(tmp)
        mat_imgs = [(p.position, materialize(db, p.asset_id, sv.workspace_id, root, f"qa-img-{p.position}")) for p in pictures]
        results: dict[str, dict] = {}
        with ThreadPoolExecutor(max_workers=6) as pool:
            futs = {}
            for pos, path_i in mat_imgs:
                p_txt = str(tweaks_map.get(str(pos)) or (prompts_list[pos] if pos < len(prompts_list) else "") or "")
                ctx_i = {
                    "shot_number": pos + 1,
                    "image_style": img_style,
                    "prompt": p_txt[:260],
                }
                futs[pool.submit(check_image_qa, path_i, oa_k, ctx_i)] = pos
            for fut, pos in futs.items():
                results[str(pos)] = fut.result()
    cp = dict(sv.checkpoint or {})
    cp["image_qa"] = {**(cp.get("image_qa") or {}), **results}
    sv.checkpoint = cp
    db.commit()
    flagged = [int(k) + 1 for k, v in results.items() if not v.get("pass", True)]
    return {"scanned": len(results), "flagged_shots": sorted(flagged), "results": results}


from pydantic import BaseModel as _LangEdBaseModel, Field as _LangEdField
from typing import Literal as _LangEdLiteral


class LanguageEditionsInput(_LangEdBaseModel):
    languages: list[str] = _LangEdField(min_length=1, max_length=8)
    voice_gender: _LangEdLiteral["male", "female"] = "male"
    localize_overlays: bool = False


_LANG_EDITION_LABELS: dict[str, str] = {
    "en": "English",
    "te": "Telugu (తెలుగు)",
    "hi": "Hindi (हिन्दी)",
    "ta": "Tamil (தமிழ்)",
    "kn": "Kannada (ಕನ್ನಡ)",
    "ml": "Malayalam (മലയാളം)",
    "es": "Spanish (Español)",
    "fr": "French (Français)",
    "de": "German (Deutsch)",
    "pt": "Portuguese (Português)",
    "ja": "Japanese (日本語)",
    "ko": "Korean (한국어)",
    "ar": "Arabic (العربية)",
}


@router.post("/songs/{song_id}/workflow/language-editions")
def generate_language_editions(song_id: uuid.UUID, data: LanguageEditionsInput, db: DB, access: Tenant):
    """Generate localized 4K multi-language voiceover editions (Option A: instant stream-copy; Option B: native-script overlays)."""
    import json
    import subprocess
    import tempfile
    from pathlib import Path
    import httpx
    from musicstudio.media_jobs import materialize, save_asset
    from musicstudio.providers import provider_config
    from musicstudio.story_narration import synthesize_story_narration_mp3
    from musicstudio.cinema_polish import render_lower_third_png

    access.require()
    song = scoped(db, Song, song_id, access)
    sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if not sv or not sv.video_asset_id:
        raise HTTPException(409, "Finish Assemble 4K first before generating Language Editions.")
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    # Extract source narration / script text
    src_script = ""
    if plan and plan.lyrics_document_id:
        lv = db.scalar(
            select(LyricsVersion)
            .where(LyricsVersion.document_id == plan.lyrics_document_id, LyricsVersion.workspace_id == access.workspace_id)
            .order_by(LyricsVersion.version.desc())
        )
        if lv and isinstance(lv.sections, list):
            parts = []
            for sec in lv.sections:
                if isinstance(sec, dict) and (sec.get("text") or "").strip():
                    lbl = str(sec.get("label") or sec.get("kind") or "Chapter").strip()
                    parts.append(f"[{lbl}]\n{str(sec.get('text')).strip()}")
            src_script = "\n\n".join(parts)
    if not src_script and plan and isinstance(plan.generated, dict):
        src_script = str(plan.generated.get("song_lyrics") or plan.generated.get("story_summary") or "").strip()
    if not src_script:
        raise HTTPException(409, "No narration script found for this production.")

    oa_p = provider_config().platforms.get("openai")
    oa_k = oa_p.api_key.get_secret_value() if (oa_p and oa_p.api_key) else ""
    if not oa_k:
        raise HTTPException(409, "OpenAI API key is required for cultural script translation.")

    # Optional original BGM audio (if pure BGM track exists)
    bgm_asset_id = None
    if plan and isinstance(plan.checkpoint, dict):
        bgm_asset_id = plan.checkpoint.get("bgm_audio_asset_id") or None

    clean_langs = []
    for lc in data.languages:
        c = str(lc or "").strip().lower()[:10]
        if c and c not in clean_langs:
            clean_langs.append(c)
    if not clean_langs:
        raise HTTPException(422, "Select at least one target language.")

    created_editions: dict[str, dict] = {}
    with tempfile.TemporaryDirectory(prefix="studio-lang-ed-") as tmp:
        root = Path(tmp)
        master_4k = materialize(db, sv.video_asset_id, sv.workspace_id, root, "master-4k")
        bgm_path = materialize(db, uuid.UUID(str(bgm_asset_id)), sv.workspace_id, root, "bgm") if bgm_asset_id else None

        # Probe master video duration
        try:
            pr_d = subprocess.run(
                ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(master_4k)],
                check=True, capture_output=True, text=True, timeout=20,
            )
            vid_dur = max(10.0, float((pr_d.stdout or "60").strip()))
        except Exception:
            vid_dur = float(sv.payload.get("duration_seconds") or 60.0)

        for lc in clean_langs:
            lang_label = _LANG_EDITION_LABELS.get(lc, lc.upper())
            # 1. Culturally adapt script + YouTube title/description into target language
            tr_prompt = (
                f"You are an acclaimed broadcast documentary translator & YouTube producer for {lang_label}. "
                f"Culturally adapt this documentary narration script into natural, engaging, idiomatic {lang_label} (NATIVE SCRIPT — e.g., Telugu script for Telugu, Devanagari for Hindi, natural English for English). "
                f"Keep EVERY [Chapter N] tag in English brackets so chapter splitting stays intact, and keep each chapter's spoken length closely matched to the original so it stays synced to the {vid_dur:.0f}-second 4K video. "
                f"Also write a compelling native {lang_label} YouTube title (<=95 chars), description (<=900 chars), and (if requested) a short native-script documentary banner subtitle (<=75 chars). "
                f'Return ONLY JSON: {{"narration_script": "...", "youtube_title": "...", "youtube_description": "...", "banner_label": "..."}}\n\n'
                f"TITLE: {song.title}\n\nSOURCE SCRIPT:\n{src_script[:10000]}"
            )
            resp = httpx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {oa_k}"},
                json={
                    "model": "gpt-4o-mini",
                    "response_format": {"type": "json_object"},
                    "messages": [{"role": "user", "content": tr_prompt}],
                },
                timeout=90.0,
            )
            if not resp.is_success:
                raise HTTPException(502, f"Translation failed for {lang_label}: HTTP {resp.status_code}")
            tr_obj = json.loads(resp.json()["choices"][0]["message"]["content"])
            adapted_script = str(tr_obj.get("narration_script") or src_script).strip()
            yt_title_l = str(tr_obj.get("youtube_title") or f"{song.title} ({lang_label})")[:100]
            yt_desc_l = str(tr_obj.get("youtube_description") or yt_title_l)[:4900]
            banner_lbl = str(tr_obj.get("banner_label") or yt_title_l)[:80]

            # 2. Synthesize native Neural TTS + auto-ducked BGM
            lang_dir = root / f"lang-{lc}"
            lang_dir.mkdir(parents=True, exist_ok=True)
            nar_mp3, _ch_timings = synthesize_story_narration_mp3(
                adapted_script,
                lc,
                data.voice_gender,
                lang_dir,
                bgm_audio_path=bgm_path,
            )

            # 3. Mux localized audio onto 4K Master (Option A: instant stream-copy; Option B: native-script overlay card)
            out_mp4 = lang_dir / f"edition-{lc}.mp4"
            if data.localize_overlays and banner_lbl:
                ov_png = render_lower_third_png(3840, 2160, banner_lbl, lang_dir / f"ov-{lc}.png", fact_callout=yt_title_l)
                if ov_png and ov_png.exists():
                    subprocess.run(
                        [
                            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                            "-i", str(master_4k), "-i", str(nar_mp3), "-loop", "1", "-i", str(ov_png),
                            "-filter_complex",
                            "[0:v][2:v]overlay=0:0:shortest=1:enable='between(t,1.0,7.0)'[vout]",
                            "-map", "[vout]", "-map", "1:a:0",
                            "-c:v", "libx264", "-preset", "ultrafast", "-crf", "18", "-pix_fmt", "yuv420p",
                            "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", "-shortest",
                            str(out_mp4),
                        ],
                        check=True, capture_output=True, timeout=1800,
                    )
                else:
                    subprocess.run(
                        [
                            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                            "-i", str(master_4k), "-i", str(nar_mp3),
                            "-map", "0:v:0", "-map", "1:a:0",
                            "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", "-shortest",
                            str(out_mp4),
                        ],
                        check=True, capture_output=True, timeout=300,
                    )
            else:
                subprocess.run(
                    [
                        "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                        "-i", str(master_4k), "-i", str(nar_mp3),
                        "-map", "0:v:0", "-map", "1:a:0",
                        "-c:v", "copy", "-c:a", "aac", "-b:a", "320k", "-movflags", "+faststart", "-shortest",
                        str(out_mp4),
                    ],
                    check=True, capture_output=True, timeout=300,
                )

            aid = uuid.uuid4()
            logical = f"workspaces/{sv.workspace_id}/song-videos/{sv.id}/edition-{lc}-{aid.hex[:8]}.mp4"
            save_asset(
                db,
                sv.workspace_id,
                access.user_id,
                aid,
                "video",
                logical,
                out_mp4,
                "song-video-render",
                "video/mp4",
            )
            created_editions[lc] = {
                "language": lc,
                "label": lang_label,
                "asset_id": str(aid),
                "localize_overlays": bool(data.localize_overlays),
                "youtube_title": yt_title_l,
                "youtube_description": yt_desc_l,
                "created_at": datetime.now(timezone.utc).isoformat(),
            }

    cp_sv = dict(sv.checkpoint or {})
    cp_sv["language_editions"] = {**(cp_sv.get("language_editions") or {}), **created_editions}
    sv.checkpoint = cp_sv
    db.commit()
    return {"created": list(created_editions.keys()), "editions": created_editions}


@router.post("/songs/{song_id}/workflow/upload-all-editions")
def upload_all_mapped_editions(
    song_id: uuid.UUID,
    db: DB,
    access: Tenant,
    privacy: str = Query(default="private"),
):
    """Automatically upload each generated Language Edition (or main 4K Master) to its mapped YouTube channel; report unmapped languages cleanly."""
    from musicstudio.models import YouTubeChannel
    from musicstudio.youtube_packaging import generate_youtube_package

    access.require()
    song = scoped(db, Song, song_id, access)
    sv = db.scalar(
        select(SongVideo)
        .where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
        .order_by(SongVideo.created_at.desc())
    )
    if not sv or not sv.video_asset_id:
        raise HTTPException(409, "Finish Assemble 4K first before uploading to YouTube.")
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    plan_sel = (plan.selection or {}) if (plan and isinstance(plan.selection, dict)) else {}
    pf = str(plan_sel.get("production_format") or (sv.payload.get("options") or {}).get("production_format") or "").lower()
    fc = str(plan_sel.get("format_category") or (sv.payload.get("options") or {}).get("format_category") or "").lower()
    is_doc = bool(fc == "documentary" or pf.startswith("doc_") or pf in {"spiritual_places_by_religion", "spiritual_places_by_country"})
    prod_type = "documentary" if is_doc else "music"

    connected_channels = list(
        db.scalars(
            select(YouTubeChannel)
            .where(
                YouTubeChannel.workspace_id == access.workspace_id,
                YouTubeChannel.status != "disconnected",
            )
            .order_by(YouTubeChannel.created_at.desc())
        )
    )

    def _find_channel_for(lang_code: str) -> YouTubeChannel | None:
        exact_match = None
        fallback_match = None
        for ch in connected_channels:
            rt = (ch.details or {}).get("routing") if isinstance(ch.details, dict) else None
            if not isinstance(rt, dict):
                continue
            ch_lang = str(rt.get("language") or "all").strip().lower()
            ch_type = str(rt.get("content_type") or "all").strip().lower()
            if ch_lang != lang_code:
                continue
            if ch_type == prod_type:
                exact_match = ch
                break
            if ch_type == "all" and fallback_match is None:
                fallback_match = ch
        return exact_match or fallback_match

    priv = (privacy or "private").strip().lower()
    if priv not in {"private", "unlisted", "public"}:
        priv = "private"

    cp_cur = dict(sv.checkpoint or {})
    if not (cp_cur.get("youtube_package") or {}).get("primary_title"):
        generate_youtube_package(db, song, sv, plan_sel, package_language=str(song.language or "en"), channel_name="")
        db.refresh(sv)
        cp_cur = dict(sv.checkpoint or {})

    lang_eds = cp_cur.get("language_editions") if isinstance(cp_cur.get("language_editions"), dict) else {}
    targets: list[tuple[str, str, str]] = []
    for lc, ed in lang_eds.items():
        if isinstance(ed, dict) and ed.get("asset_id"):
            targets.append((str(lc).lower(), f"lang_{str(lc).lower()}", str(ed.get("label") or lc.upper())))
    if not targets:
        base_lc = str(song.language or "en").strip().lower()
        _is_short_auto = (
            str(plan_sel.get("delivery_format") or cp_cur.get("delivery_format") or "long").strip().lower() == "short"
            or bool((cp_cur.get("youtube_short") or {}).get("is_native_short"))
        )
        targets.append((base_lc, "short" if _is_short_auto else "long", _LANG_EDITION_LABELS.get(base_lc, base_lc.upper())))

    ups = dict(cp_cur.get("youtube_uploads") or {})
    queued_list: list[dict] = []
    skipped_list: list[dict] = []
    missing_list: list[dict] = []

    for lc, vk, lbl in targets:
        ch = _find_channel_for(lc)
        if not ch:
            missing_list.append({"language": lc, "label": lbl, "content_type": prod_type})
            continue
        upload_key = f"{vk}:{ch.id}"
        existing = ups.get(upload_key)
        if isinstance(existing, dict) and str(existing.get("status") or "") in {"queued", "uploading", "published"}:
            skipped_list.append({"language": lc, "label": lbl, "channel": ch.title, "status": existing.get("status")})
            continue
        up_job_id = uuid.uuid4()
        db.add(
            Job(
                id=up_job_id,
                workspace_id=access.workspace_id,
                created_by_user_id=access.user_id,
                idempotency_key=f"youtube-upload-{up_job_id.hex}",
                kind="youtube_workflow_upload",
                queue="render",
                status="queued",
                payload={
                    "song_video_id": str(sv.id),
                    "channel_id": str(ch.id),
                    "video_kind": vk,
                    "privacy": priv,
                    "upload_key": upload_key,
                },
            )
        )
        ups[upload_key] = {
            "status": "queued",
            "job_id": str(up_job_id),
            "video_kind": vk,
            "privacy": priv,
            "channel_id": str(ch.id),
            "channel_title": ch.title,
            "progress_pct": 0,
            "started_at": datetime.now(timezone.utc).isoformat(),
            "error": None,
        }
        queued_list.append({"language": lc, "label": lbl, "channel": ch.title, "job_id": str(up_job_id)})

    if queued_list:
        cp_cur["youtube_uploads"] = ups
        sv.checkpoint = cp_cur
        db.commit()

    return {
        "content_type": prod_type,
        "queued": queued_list,
        "skipped": skipped_list,
        "missing_channels": missing_list,
    }


class SongTitleUpdate(BaseModel):
    title: str = Field(min_length=1, max_length=160)


@router.patch("/songs/{song_id}/title")
def rename_song_title(
    song_id: uuid.UUID,
    data: SongTitleUpdate,
    db: DB,
    access: Tenant,
):
    access.require()
    song = scoped(db, Song, song_id, access)
    new_title = data.title.strip()
    if not new_title:
        raise HTTPException(status_code=400, detail="Title cannot be empty")
    song.title = new_title
    latest_plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if latest_plan:
        latest_plan.title = new_title
    db.commit()
    return {"id": str(song.id), "title": song.title}


class CharacterVoicesUpdate(BaseModel):
    voices: dict[str, dict[str, str]]


@router.get("/songs/{song_id}/workflow/character-voices")
def get_character_voices(
    song_id: uuid.UUID,
    db: DB,
    access: Tenant,
):
    """Return every screenplay character (Lead vs Supporting, gender) with auto-assigned distinct voices + selectable options."""
    from musicstudio.cinema_polish import assign_default_character_voices, get_voice_options_for_language

    access.require()
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    lang = str((song.language or "") or ((plan.selection or {}).get("language") if plan else "") or "en")
    eff = (plan.effective or {}) if (plan and isinstance(plan.effective, dict)) else {}
    cp_pl = (plan.checkpoint or {}) if (plan and isinstance(plan.checkpoint, dict)) else {}
    bp = (
        cp_pl.get("production_blueprint")
        if isinstance(cp_pl.get("production_blueprint"), dict)
        else (eff.get("production_blueprint") if isinstance(eff.get("production_blueprint"), dict) else {})
    )
    chars = (
        cp_pl.get("characters")
        if isinstance(cp_pl.get("characters"), list) and cp_pl.get("characters")
        else (bp.get("characters") if isinstance(bp.get("characters"), list) else [])
    )
    saved = cp_pl.get("character_voices") if isinstance(cp_pl.get("character_voices"), dict) else {}
    assigned = assign_default_character_voices(chars, lang, saved_overrides=saved)
    return {
        "language": lang,
        "characters": assigned,
        "voice_options": get_voice_options_for_language(lang),
    }


@router.patch("/songs/{song_id}/workflow/character-voices")
def update_character_voices(
    song_id: uuid.UUID,
    data: CharacterVoicesUpdate,
    db: DB,
    access: Tenant,
):
    """Persist custom per-character voice mappings onto the active CreativePlan checkpoint."""
    from musicstudio.cinema_polish import assign_default_character_voices, get_voice_options_for_language

    access.require()
    song = scoped(db, Song, song_id, access)
    plan = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not plan:
        raise HTTPException(404, "No creative plan found for this production.")
    cp = dict(plan.checkpoint or {}) if isinstance(plan.checkpoint, dict) else {}
    cur = dict(cp.get("character_voices") or {}) if isinstance(cp.get("character_voices"), dict) else {}
    for ch_name, v_cfg in (data.voices or {}).items():
        if ch_name and isinstance(v_cfg, dict) and v_cfg.get("voice"):
            cur[ch_name] = {
                "voice_id": str(v_cfg.get("voice_id") or f"{v_cfg['voice']}|0|+0Hz"),
                "voice": str(v_cfg["voice"]),
                "rate": str(v_cfg.get("rate") or "+0%"),
                "pitch": str(v_cfg.get("pitch") or "+0Hz"),
                "label": str(v_cfg.get("label") or v_cfg["voice"]),
            }
    cp["character_voices"] = cur
    plan.checkpoint = cp
    db.commit()
    lang = str((song.language or "") or ((plan.selection or {}).get("language") if plan else "") or "en")
    eff = (plan.effective or {}) if isinstance(plan.effective, dict) else {}
    bp = eff.get("production_blueprint") if isinstance(eff.get("production_blueprint"), dict) else {}
    chars = bp.get("characters") if isinstance(bp.get("characters"), list) else []
    return {
        "language": lang,
        "characters": assign_default_character_voices(chars, lang, saved_overrides=cur),
        "voice_options": get_voice_options_for_language(lang),
    }
