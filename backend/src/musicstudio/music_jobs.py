"""Durable audio processing and at-most-once paid submission checkpoints."""

import uuid
from pathlib import Path

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.audio import analyze_audio
from musicstudio.db import engine
from musicstudio.models import Asset, AudioAnalysis, Job, LyricsDocument, LyricsGeneration, SongVersion
from musicstudio.music import budget, new_lyrics
from musicstudio.providers import lyrics_configuration
from musicstudio.security import authorized_job
from musicstudio.songwriting import LyricsContent, charge, provider_generate
from musicstudio.storage import checksum, storage


class TerminalJobError(Exception):
    pass


def stop_unfinished(db, job, message):
    if job.kind == "brief_generate":
        from musicstudio.creative_plans import stop
        from musicstudio.models import CreativePlan

        stop(db, db.get(CreativePlan, job.id), message)
        return
    if job.kind == "song_video":
        from musicstudio.models import SongVideo
        from musicstudio.song_videos import stop

        stop(db, db.get(SongVideo, job.id), message)
        return
    if job.kind.startswith("youtube_"):
        from musicstudio.models import YouTubeClip, YouTubePackage, YouTubeRelease

        model = {
            "youtube_package": YouTubePackage,
            "youtube_clip": YouTubeClip,
            "youtube_publish": YouTubeRelease,
        }.get(job.kind)
        row = db.get(model, job.id) if model else None
        if row and row.status in {"processing", "approved", "uploading"}:
            row.status = "needs_attention" if job.kind == "youtube_publish" else "failed"
            if job.kind == "youtube_publish":
                row.error = message
        return
    if job.kind == "final_render":
        from musicstudio.models import FinalExport

        row = db.get(FinalExport, job.id)
        if row and row.status in {"queued", "rendering"}:
            row.status = "failed"
            row.error = message
            row.report = {**row.report, "processing_error": message}
        return
    if job.kind == "audio_analyze":
        version = db.get(SongVersion, uuid.UUID(job.payload["version_id"]))
        if version and version.status == "processing":
            version.status = "rejected"
        return
    if job.kind == "media_ingest":
        from musicstudio.models import MediaClip

        clip = db.get(MediaClip, uuid.UUID(job.payload["clip_id"]))
        if clip and clip.status == "processing":
            clip.status = "rejected"
        return
    if job.kind == "identity_images":
        from musicstudio.identity_images import stop_plan
        from musicstudio.models import IdentityImagePlan

        row = db.scalar(select(IdentityImagePlan).where(IdentityImagePlan.id == job.id).with_for_update())
        if row:
            stop_plan(db, row, message)
        return
    if job.kind not in {"lyrics_generate", "music_generate", "media_generate"}:
        return
    from musicstudio.models import MediaGeneration, MusicGeneration

    model = (
        LyricsGeneration
        if job.kind == "lyrics_generate"
        else MediaGeneration
        if job.kind == "media_generate"
        else MusicGeneration
    )
    request = db.scalar(select(model).where(model.id == job.id).with_for_update())
    if request and request.status == "approved":
        funds = budget(db, job.workspace_id)
        funds.reserved_microusd -= request.estimate_microusd
        request.status = "failed"
        request.error = message
    elif request and request.status in {"sent", "submitted", "responded", "downloaded"}:
        request.status = "needs_reconciliation"
        request.error = message


def audio_job(identifier):
    with Session(engine()) as db:
        job = db.get(Job, identifier)
        version = db.scalar(
            select(SongVersion)
            .where(
                SongVersion.id == uuid.UUID(job.payload["version_id"]),
                SongVersion.workspace_id == job.workspace_id,
            )
            .with_for_update()
        )
        if not version or not authorized_job(db, job):
            raise TerminalJobError("Audio job authorization failed")
        previous = db.scalar(
            select(AudioAnalysis).where(AudioAnalysis.song_version_id == version.id).limit(1)
        )
        if previous:
            return {"analysis_id": str(previous.id), "version_id": str(version.id)}
        asset = db.get(Asset, version.asset_id)
        if not asset or asset.workspace_id != job.workspace_id:
            raise TerminalJobError("Audio asset is missing")
        try:
            payload = storage().get(asset.logical_key)
            if checksum(payload) != asset.checksum:
                raise ValueError("Audio checksum mismatch")
            report, preview = analyze_audio(payload, Path(version.filename).suffix.lower())
        except (ValueError, FileNotFoundError):
            version.status = "rejected"
            db.commit()
            raise TerminalJobError("Audio is invalid, corrupt or exceeds supported limits") from None
        if not authorized_job(db, job):
            raise TerminalJobError("Authorization revoked during audio analysis")
        preview_id = uuid.uuid5(version.id, "preview")
        key = f"workspaces/{job.workspace_id}/audio/{preview_id}.mp3"
        digest = storage().put(key, preview)
        db.add(
            Asset(
                id=preview_id,
                workspace_id=job.workspace_id,
                created_by_user_id=job.created_by_user_id,
                logical_key=key,
                checksum=digest,
                size=len(preview),
                media_type="audio/mpeg",
                source="audio-preview",
            )
        )
        report["preview_asset_id"] = str(preview_id)
        report["timing_source"] = "heuristic"
        row = AudioAnalysis(
            song_version_id=version.id,
            workspace_id=job.workspace_id,
            created_by_user_id=job.created_by_user_id,
            revision=1,
            report=report,
        )
        db.add(row)
        if (job.payload or {}).get("auto_approve"):
            for other in db.scalars(
                select(SongVersion).where(
                    SongVersion.song_id == version.song_id,
                    SongVersion.workspace_id == job.workspace_id,
                    SongVersion.id != version.id,
                    SongVersion.status == "approved",
                )
            ):
                other.status = "draft"
            version.status = "approved"
        else:
            version.status = "draft"
        db.flush()
        result = {"analysis_id": str(row.id), "version_id": str(version.id)}
        db.commit()
        return result


def lyrics_job(identifier):
    with Session(engine()) as db:
        job = db.get(Job, identifier)
        request = db.scalar(
            select(LyricsGeneration)
            .where(LyricsGeneration.id == identifier, LyricsGeneration.workspace_id == job.workspace_id)
            .with_for_update()
        )
        if not request or not authorized_job(db, job):
            raise TerminalJobError("Lyrics job authorization failed")
        if request.status == "succeeded":
            return {"lyrics_version_id": request.response_data["lyrics_version_id"]}
        if request.status in {"sent", "needs_reconciliation"}:
            request.status = "needs_reconciliation"
            request.error = (
                "Submission may have been charged; reconcile with provider before creating another request"
            )
            db.commit()
            raise TerminalJobError("Paid request needs reconciliation; automatic resubmission is disabled")
        if request.status not in {"approved", "responded"}:
            raise TerminalJobError("Paid request is not approved")
        if request.status == "approved":
            try:
                route, key, _, fingerprint = lyrics_configuration()
                if fingerprint != request.fingerprint:
                    raise ValueError("Configuration changed")
            except (ValueError, RuntimeError):
                stop_unfinished(db, job, "Provider configuration changed before submission")
                db.commit()
                raise TerminalJobError(
                    "Provider configuration changed; create a new approved proposal"
                ) from None
            # Commit BEFORE external I/O. A redelivery never automatically repeats an uncertain charge.
            request.status = "sent"
            prompt = request.prompt
            snapshot = request.provider
            db.commit()
            try:
                result = provider_generate(route.platform, key, route.model, prompt)
            except Exception:
                request = db.scalar(
                    select(LyricsGeneration).where(LyricsGeneration.id == identifier).with_for_update()
                )
                request.status = "needs_reconciliation"
                request.error = "Provider response unavailable; verify billing before retrying"
                db.commit()
                raise TerminalJobError(
                    "Provider submission uncertain; reserved budget retained for reconciliation"
                ) from None
            request = db.scalar(
                select(LyricsGeneration).where(LyricsGeneration.id == identifier).with_for_update()
            )
            request.response_data = result
            request.actual_microusd = charge(
                result["usage"]["input_tokens"], result["usage"]["output_tokens"], snapshot
            )
            request.status = "responded"
            db.commit()
        # A stored response can finish after a crash without another paid call.
        request = db.scalar(
            select(LyricsGeneration).where(LyricsGeneration.id == identifier).with_for_update()
        )
        funds = budget(db, job.workspace_id)
        funds.reserved_microusd -= request.estimate_microusd
        funds.spent_microusd += request.actual_microusd
        result = request.response_data
        error = result.get("error")
        if not authorized_job(db, job):
            error = "Authorization was revoked before output commit"
        if not error:
            doc = db.scalar(
                select(LyricsDocument).where(LyricsDocument.id == request.document_id).with_for_update()
            )
            try:
                row = new_lyrics(
                    db,
                    doc,
                    LyricsContent.model_validate(result["content"]),
                    {
                        "source": request.provider["platform"],
                        "model": request.provider["model"],
                        "response_id": result["response_id"],
                        "generation_request_id": str(request.id),
                    },
                    job.created_by_user_id,
                )
                request.response_data = {**result, "lyrics_version_id": str(row.id)}
            except (ValueError, HTTPException):
                error = "Generated lyrics failed document or singer validation"
        request.status = "failed" if error else "succeeded"
        request.error = error
        db.commit()
        if error:
            raise TerminalJobError(error)
        return {
            "lyrics_version_id": request.response_data["lyrics_version_id"],
            "actual_microusd": request.actual_microusd,
        }
