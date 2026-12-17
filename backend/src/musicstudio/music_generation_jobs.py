"""Music submission checkpoints, free polling and local variant ingestion."""

import uuid
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.models import Asset, CreativePlan, Job, MusicGeneration, Song, SongVersion
from musicstudio.music import budget
from musicstudio.music_jobs import TerminalJobError
from musicstudio.music_providers import effective_tags, fetch_audio, poll_musicapi, submit, submit_musicapi_extend
from musicstudio.providers import music_configuration, provider_config
from musicstudio.security import authorized_job
from musicstudio.storage import checksum, storage


class JobPending(Exception):
    pass


def store_output(request, index, audio, metadata=None, audio_format: str = "wav"):
    from musicstudio.cinema_polish import master_clean_audio_bytes

    fmt = "mp3" if str(audio_format or "wav").strip().lower() == "mp3" else "wav"
    cleaned_audio = master_clean_audio_bytes(audio, output_format=fmt, sample_rate=48000)
    # If FFmpeg fallback returned raw MP3 bytes instead of WAV header, preserve accurate extension/MIME
    if fmt == "wav" and not cleaned_audio[:4] == b"RIFF":
        fmt = "mp3"
    mime = "audio/wav" if fmt == "wav" else "audio/mpeg"
    key = f"workspaces/{request.workspace_id}/music/{request.id}/{index}.{fmt}"
    digest = storage().put(key, cleaned_audio)
    return {
        "logical_key": key,
        "checksum": digest,
        "size": len(cleaned_audio),
        "ext": fmt,
        "media_type": mime,
        **(metadata or {}),
    }


def music_job(identifier):
    with Session(engine()) as db:
        job = db.get(Job, identifier)
        row = db.scalar(
            select(MusicGeneration)
            .where(MusicGeneration.id == identifier, MusicGeneration.workspace_id == job.workspace_id)
            .with_for_update()
        )
        if not row or not authorized_job(db, job):
            raise TerminalJobError("Music job authorization failed")
        # Default to uncompressed 48 kHz WAV unless user opted for compressed MP3
        _plan_aud = db.scalar(
            select(CreativePlan)
            .where(CreativePlan.song_id == row.song_id, CreativePlan.workspace_id == row.workspace_id)
            .order_by(CreativePlan.created_at.desc())
        )
        _plan_aud_sel = (_plan_aud.selection or {}) if _plan_aud and isinstance(_plan_aud.selection, dict) else {}
        _target_audio_fmt = str(
            (row.payload or {}).get("audio_format")
            or _plan_aud_sel.get("audio_output_format")
            or "wav"
        ).strip().lower()
        if _target_audio_fmt not in {"wav", "mp3"}:
            _target_audio_fmt = "wav"
        if row.status == "succeeded":
            return {"song_version_ids": row.response_data["song_version_ids"]}
        if row.status in {"sent", "needs_reconciliation"}:
            row.status = "needs_reconciliation"
            row.error = "Submission uncertain; reconcile billing instead of resubmitting"
            db.commit()
            raise TerminalJobError(row.error)
        if row.status not in {"approved", "submitted", "downloaded"}:
            raise TerminalJobError("Music request is not approved")
        if row.status == "approved":
            try:
                route, key, _, fingerprint = music_configuration()
                if fingerprint != row.fingerprint:
                    raise ValueError("Provider configuration changed")
            except (ValueError, RuntimeError):
                funds = budget(db, job.workspace_id)
                funds.reserved_microusd -= row.estimate_microusd
                row.status = "failed"
                row.error = "Provider configuration changed before submission"
                db.commit()
                raise TerminalJobError(row.error) from None
            row.status = "sent"
            payload = row.payload
            db.commit()
            try:
                result = submit(route.platform, key, route.model, payload)
                outputs = [store_output(row, 0, result["audio_bytes"], audio_format=_target_audio_fmt)] if "audio_bytes" in result else None
            except Exception as exc:
                row = db.scalar(
                    select(MusicGeneration).where(MusicGeneration.id == identifier).with_for_update()
                )
                row.status = "needs_reconciliation"
                row.error = f"Provider response unavailable ({type(exc).__name__}: {exc}); check billing before another submission"
                db.commit()
                raise TerminalJobError(row.error) from None
            row = db.scalar(select(MusicGeneration).where(MusicGeneration.id == identifier).with_for_update())
            row.provider_job_id = result.get("provider_job_id") or None
            row.response_data = {"outputs": outputs} if outputs else {}
            row.status = "downloaded" if outputs else "submitted"
            db.commit()
            if not outputs:
                raise JobPending()  # First status poll waits for the documented polling interval.
        row = db.scalar(select(MusicGeneration).where(MusicGeneration.id == identifier).with_for_update())
        if row.status == "submitted":
            try:
                platform = provider_config().platforms[row.provider["platform"]]
                if (datetime.now(timezone.utc) - row.created_at).total_seconds() > 7200:
                    raise ValueError("Music task exceeded two hours")
                tracks = poll_musicapi(platform.api_key.get_secret_value(), row.provider_job_id)
                if tracks is None:
                    row.response_data = {**row.response_data, "polls": row.response_data.get("polls", 0) + 1}
                    db.commit()
                    raise JobPending()
                outputs = []
                _req_dur_s = int((row.payload or {}).get("duration_seconds") or 0)
                _ext_bytes_0 = None
                # True 6-8 min continuous Suno chaining: when user requested >= 300s (5-8 min) and Suno's first
                # clip is significantly shorter, auto-extend clip 0 via MusicAPI `extend_music` (idempotent via extend_task_id)
                if _req_dur_s >= 300 and tracks and tracks[0].get("clip_id"):
                    try:
                        import subprocess as _sp_ext
                        import tempfile as _tf_ext
                        import time as _t_ext

                        _base_b0 = fetch_audio(tracks[0]["audio_url"], platform.media_hosts)
                        with _tf_ext.TemporaryDirectory() as _td_e:
                            _p1 = Path(_td_e) / "part1.mp3"
                            _p1.write_bytes(_base_b0)
                            _d1_s = float(
                                _sp_ext.check_output(
                                    ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "default=noprint_wrappers=1:nokey=1", str(_p1)],
                                    timeout=15,
                                ).decode().strip() or 0.0
                            )
                            if 60.0 <= _d1_s < (_req_dur_s - 45):
                                _ext_tid = str((row.response_data or {}).get("extend_task_id") or "")
                                if not _ext_tid:
                                    _ext_tid = submit_musicapi_extend(
                                        platform.api_key.get_secret_value(),
                                        row.provider["model"],
                                        tracks[0]["clip_id"],
                                        int(max(30, _d1_s - 10)),
                                        row.payload.get("title") or "",
                                        effective_tags(row.payload),
                                        "[Breakdown Build]\n[Explosive Final Drop & Climax]\n[Outro]",
                                        bool(row.payload.get("instrumental")),
                                    )
                                    row.response_data = {**(row.response_data or {}), "extend_task_id": _ext_tid}
                                    db.commit()
                                _ext_tracks = None
                                _t_e0 = _t_ext.monotonic()
                                while _t_ext.monotonic() - _t_e0 < 240.0:
                                    _ext_tracks = poll_musicapi(platform.api_key.get_secret_value(), _ext_tid)
                                    if _ext_tracks is not None:
                                        break
                                    _t_ext.sleep(5.0)
                                if _ext_tracks and _ext_tracks[0].get("audio_url"):
                                    _p2 = Path(_td_e) / "part2.mp3"
                                    _p2.write_bytes(fetch_audio(_ext_tracks[0]["audio_url"], platform.media_hosts))
                                    _p_out = Path(_td_e) / "chained.mp3"
                                    _cut_pt = round(max(30.0, _d1_s - 10.0), 2)
                                    _sp_ext.run(
                                        [
                                            "ffmpeg", "-hide_banner", "-loglevel", "error", "-y",
                                            "-i", str(_p1), "-i", str(_p2),
                                            "-filter_complex",
                                            f"[0:a]atrim=0:{_cut_pt:.2f},asetpts=PTS-STARTPTS[a1];"
                                            f"[1:a]asetpts=PTS-STARTPTS[a2];"
                                            f"[a1][a2]acrossfade=d=2.0:c1=tri:c2=tri[aout]",
                                            "-map", "[aout]", "-c:a", "libmp3lame", "-b:a", "320k",
                                            str(_p_out),
                                        ],
                                        check=True, timeout=60,
                                    )
                                    if _p_out.exists() and _p_out.stat().st_size > 50000:
                                        _ext_bytes_0 = _p_out.read_bytes()
                    except Exception:
                        _ext_bytes_0 = None
                for index, track in enumerate(tracks):
                    _aud_b = _ext_bytes_0 if (index == 0 and _ext_bytes_0 is not None) else fetch_audio(track["audio_url"], platform.media_hosts)
                    outputs.append(
                        store_output(
                            row,
                            index,
                            _aud_b,
                            {"clip_id": track["clip_id"], "model_reported": track["model_reported"], "extended_chain": bool(index == 0 and _ext_bytes_0 is not None)},
                            audio_format=_target_audio_fmt,
                        )
                    )
                row.response_data = {**row.response_data, "outputs": outputs}
                row.status = "downloaded"
                db.commit()
            except JobPending:
                raise
            except Exception as exc:
                row.status = "needs_reconciliation"
                row.error = f"Music polling or download failed ({type(exc).__name__}: {exc}). A known task can resume polling without another charge."
                db.commit()
                raise TerminalJobError(row.error) from None
        row = db.scalar(select(MusicGeneration).where(MusicGeneration.id == identifier).with_for_update())
        if not authorized_job(db, job):
            raise TerminalJobError("Authorization revoked before music import")
        song = db.scalar(select(Song).where(Song.id == row.song_id).with_for_update())
        version = db.scalar(select(func.max(SongVersion.version)).where(SongVersion.song_id == song.id)) or 0
        identifiers = []
        for index, output in enumerate(row.response_data["outputs"]):
            asset_id = uuid.uuid5(row.id, "asset" + str(index))
            variant_id = uuid.uuid5(row.id, "variant" + str(index))
            _out_ext = str(output.get("ext") or ("wav" if str(output.get("logical_key", "")).endswith(".wav") else "mp3"))
            _out_mime = str(output.get("media_type") or ("audio/wav" if _out_ext == "wav" else "audio/mpeg"))
            db.add(
                Asset(
                    id=asset_id,
                    workspace_id=row.workspace_id,
                    created_by_user_id=job.created_by_user_id,
                    logical_key=output["logical_key"],
                    checksum=output["checksum"],
                    size=output["size"],
                    media_type=_out_mime,
                    source="generated-audio:" + row.provider["platform"],
                )
            )
            db.flush()
            variant = SongVersion(
                id=variant_id,
                song_id=song.id,
                workspace_id=row.workspace_id,
                created_by_user_id=job.created_by_user_id,
                version=version + index + 1,
                status="processing",
                role="master",
                filename=f"{row.id}-{index}.{_out_ext}",
                asset_id=asset_id,
                lyrics_version_id=uuid.UUID(row.payload["lyrics_version_id"])
                if row.payload.get("lyrics_version_id")
                else None,
                license_evidence=row.payload["license_evidence"],
                source=row.provider["platform"],
                voice_notes=row.payload["voice_notes"],
            )
            db.add(variant)
            db.add(
                Job(
                    workspace_id=row.workspace_id,
                    created_by_user_id=job.created_by_user_id,
                    idempotency_key=checksum(("audio:" + str(variant_id)).encode()),
                    kind="audio_analyze",
                    queue="generation",
                    payload={"version_id": str(variant_id)},
                )
            )
            identifiers.append(str(variant_id))
        funds = budget(db, row.workspace_id)
        funds.reserved_microusd -= row.estimate_microusd
        funds.spent_microusd += row.estimate_microusd
        row.response_data = {
            **row.response_data,
            "song_version_ids": identifiers,
            "cost_status": "Estimated spend booked; reconcile against provider invoice",
        }
        row.status = "succeeded"
        db.commit()
        # Automatically run Audio-Directed Shot Plan (Layer 3) for ALL Suno Music Videos & Concerts
        # right inside the Music / MP3 step so shot counts, vocal lip-sync cues, and EDL cuts are ready by default!
        if identifiers:
            try:
                from musicstudio.models import CreativePlan as _L3Plan
                from musicstudio.song_workflow import _run_audio_directed_layer3_for_song

                first_ver = db.get(SongVersion, uuid.UUID(identifiers[0]))
                latest_plan = db.scalar(
                    select(_L3Plan)
                    .where(_L3Plan.song_id == song.id, _L3Plan.workspace_id == row.workspace_id)
                    .order_by(_L3Plan.created_at.desc())
                    .limit(1)
                )
                if first_ver is not None and latest_plan is not None:
                    _run_audio_directed_layer3_for_song(db, song, latest_plan, first_ver, force=False)
            except Exception:
                pass
        return {"song_version_ids": identifiers, "estimated_microusd": row.estimate_microusd}
