"""Background ingest and paid-media checkpoints. No original/master rewrites."""

import io
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.media import new_job
from musicstudio.media_processing import crop_audio, crop_video, inspect_media
from musicstudio.media_providers import (
    data_uri,
    download_media,
    poll_fal,
    submit_fal,
    submit_image_openai,
    zimage_request,
)
from musicstudio.models import Asset, Job, MediaClip, MediaGeneration, SongVersion
from musicstudio.music import budget
from musicstudio.music_generation_jobs import JobPending
from musicstudio.music_jobs import TerminalJobError
from musicstudio.providers import media_configuration, provider_config
from musicstudio.security import Access, authorized_job
from musicstudio.storage import file_checksum, get_file, put_file


def materialize(db, identifier, workspace, root, label):
    asset = db.get(Asset, identifier)
    if not asset or asset.workspace_id != workspace:
        raise TerminalJobError("Source asset authorization failed")
    path = root / (label + Path(asset.logical_key).suffix)
    get_file(asset.logical_key, path)
    if file_checksum(path) != asset.checksum:
        raise TerminalJobError("Source asset integrity check failed")
    return path


def save_asset(db, job, path, key, identifier, media_type, source):
    digest = put_file(key, path)
    existing = db.get(Asset, identifier)
    if existing:
        existing.logical_key = key
        existing.checksum = digest
        existing.size = path.stat().st_size
        existing.media_type = media_type
        existing.source = source
        existing.created_at = datetime.now(timezone.utc)
        db.flush()
        return existing
    row = Asset(
        id=identifier,
        workspace_id=job.workspace_id,
        created_by_user_id=job.created_by_user_id,
        logical_key=key,
        checksum=digest,
        size=path.stat().st_size,
        media_type=media_type,
        source=source,
    )
    db.add(row)
    db.flush()
    return row


def ingest_job(identifier):
    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-media-") as directory:
        root = Path(directory)
        job = db.get(Job, identifier)
        clip = db.scalar(
            select(MediaClip)
            .where(
                MediaClip.id == uuid.UUID(job.payload["clip_id"]), MediaClip.workspace_id == job.workspace_id
            )
            .with_for_update()
        )
        if not clip or not authorized_job(db, job):
            raise TerminalJobError("Media processing authorization failed")
        if clip.proxy_asset_id:
            return {"clip_id": str(clip.id)}
        try:
            source = materialize(db, clip.asset_id, job.workspace_id, root, "original")
            report, proxy, poster = inspect_media(source, clip.kind, root)
        except (ValueError, OSError):
            clip.status = "rejected"
            clip.details = {
                **clip.details,
                "processing_error": "Unsupported, corrupt, oversized or over-duration media",
            }
            db.commit()
            raise TerminalJobError("Media validation failed; import a supported source") from None
        if not authorized_job(db, job):
            raise TerminalJobError("Media authorization revoked during processing")
        proxy_id = uuid.uuid5(clip.id, "proxy")
        key = f"workspaces/{job.workspace_id}/media/{clip.id}/proxy{proxy.suffix}"
        row = save_asset(
            db,
            job,
            proxy,
            key,
            proxy_id,
            "video/mp4" if clip.kind == "video" else "audio/mpeg" if clip.kind == "audio" else "image/jpeg",
            "editing-proxy",
        )
        clip.proxy_asset_id = row.id
        if poster:
            if poster == proxy:
                clip.poster_asset_id = row.id
            else:
                poster_id = uuid.uuid5(clip.id, "poster")
                row = save_asset(
                    db,
                    job,
                    poster,
                    f"workspaces/{job.workspace_id}/media/{clip.id}/poster.jpg",
                    poster_id,
                    "image/jpeg",
                    "media-poster",
                )
                clip.poster_asset_id = row.id
        clip.status = "draft"
        clip.details = {
            **clip.details,
            "report": report,
            "quality_status": "Human review required; no automatic identity or lip-sync guarantee",
        }
        db.commit()
        return {"clip_id": str(clip.id), "proxy_asset_id": str(clip.proxy_asset_id)}


def png_bytes(path):
    with Image.open(path) as source:
        if source.width * source.height > 40000000:
            raise ValueError("Reference image too large")
        image = source.convert("RGB")
        image.thumbnail((1536, 1536))
        out = io.BytesIO()
        image.save(out, format="PNG")
        return out.getvalue()


def visual_job(identifier):
    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-visual-") as directory:
        root = Path(directory)
        job = db.get(Job, identifier)
        row = db.scalar(
            select(MediaGeneration)
            .where(MediaGeneration.id == identifier, MediaGeneration.workspace_id == job.workspace_id)
            .with_for_update()
        )
        if not row or not authorized_job(db, job):
            raise TerminalJobError("Media generation authorization failed")
        if row.status == "succeeded":
            return {"clip_id": row.response_data["clip_id"]}
        if row.status in {"sent", "needs_reconciliation"}:
            row.status = "needs_reconciliation"
            row.error = "Submission uncertain; reconcile billing instead of resubmitting"
            db.commit()
            raise TerminalJobError(row.error)
        if row.status not in {"approved", "submitted", "downloaded"}:
            raise TerminalJobError("Media request is not approved")
        if row.status == "approved":
            try:
                route, key, _, fingerprint = media_configuration(row.role)
                if fingerprint != row.fingerprint:
                    raise ValueError("Provider settings changed")
            except (ValueError, RuntimeError):
                funds = budget(db, row.workspace_id)
                funds.reserved_microusd -= row.estimate_microusd
                row.status = "failed"
                row.error = "Media configuration changed before submission"
                db.commit()
                raise TerminalJobError(row.error) from None
            p = row.payload
            source = None
            if p.get("source_clip_id"):
                source = db.get(MediaClip, uuid.UUID(p["source_clip_id"]))
            images = []
            if row.role == "image":
                if source:
                    images.append(
                        png_bytes(
                            materialize(db, source.proxy_asset_id, row.workspace_id, root, "source-image")
                        )
                    )
                for i, asset in enumerate(p["reference_asset_ids"]):
                    images.append(
                        png_bytes(materialize(db, uuid.UUID(asset), row.workspace_id, root, f"ref-{i}"))
                    )
            body = {}
            if route.platform == "fal":
                if row.role == "image":
                    body = {
                        "prompt": p["provider_prompt"],
                        **({"image_url": data_uri(images[0], "image/png")} if images else {}),
                        "num_images": 1,
                        "output_format": "png",
                        "strength": 0.65,
                        "enable_safety_checker": True,
                    }
                elif row.role == "video":
                    image = materialize(db, source.proxy_asset_id, row.workspace_id, root, "video-image")
                    body = {
                        "prompt": p["provider_prompt"],
                        "image_url": data_uri(png_bytes(image), "image/png"),
                        "duration": str(p["duration_seconds"]),
                        "enable_safety_checker": True,
                    }
                    if '/o3/' in route.model:
                        from musicstudio.cinematic_motion import motion_request
                        body = motion_request(route.model, p['provider_prompt'], png_bytes(image), [], {}, p['duration_seconds'])
                else:
                    vocal = db.get(SongVersion, uuid.UUID(p["song_version_id"]))
                    audio = materialize(db, vocal.asset_id, row.workspace_id, root, "vocal")
                    video = materialize(db, source.proxy_asset_id, row.workspace_id, root, "video")
                    cropped_audio = root / "segment.wav"
                    cropped_video = root / "segment.mp4"
                    crop_audio(audio, cropped_audio, p["audio_start"], p["duration_seconds"])
                    crop_video(video, cropped_video, p["video_start"], p["duration_seconds"])
                    if cropped_video.stat().st_size > 20 * 1024 * 1024:
                        raise TerminalJobError("Lip-sync segment exceeds provider input bound")
                    body = {
                        "video_url": data_uri(cropped_video.read_bytes(), "video/mp4"),
                        "audio_url": data_uri(cropped_audio.read_bytes(), "audio/wav"),
                        "sync_mode": "cut_off",
                        "model": "lipsync-2",
                        "enable_safety_checker": True,
                    }
            if not authorized_job(db, job):
                raise TerminalJobError("Authorization revoked before submission")
            row.status = "sent"
            row.response_data = {
                **row.response_data,
                "poll_started_at": datetime.now(timezone.utc).isoformat(),
            }
            db.commit()
            try:
                if route.platform == "openai":
                    output = root / "generated.png"
                    output.write_bytes(submit_image_openai(key, route.model, p["provider_prompt"], images))
                    logical = f"workspaces/{row.workspace_id}/visual/{row.id}.png"
                    digest = put_file(logical, output)
                    result = {
                        "logical_key": logical,
                        "checksum": digest,
                        "size": output.stat().st_size,
                        "extension": ".png",
                    }
                    row = db.scalar(
                        select(MediaGeneration).where(MediaGeneration.id == identifier).with_for_update()
                    )
                    row.response_data = {"output": result}
                    row.status = "downloaded"
                else:
                    endpoint = route.model
                    if row.role == "image" and endpoint.startswith("fal-ai/z-image/turbo"):
                        endpoint, body = zimage_request(p["provider_prompt"], images)
                    task_id = submit_fal(key, endpoint, body)
                    row = db.scalar(
                        select(MediaGeneration).where(MediaGeneration.id == identifier).with_for_update()
                    )
                    row.provider_job_id = task_id
                    row.status = "submitted"
                db.commit()
            except Exception:
                row = db.scalar(
                    select(MediaGeneration).where(MediaGeneration.id == identifier).with_for_update()
                )
                row.status = "needs_reconciliation"
                row.error = "Provider response unavailable; verify billing before another paid request"
                db.commit()
                raise TerminalJobError(row.error) from None
            if row.status == "submitted":
                raise JobPending()
        row = db.scalar(select(MediaGeneration).where(MediaGeneration.id == identifier).with_for_update())
        if row.status == "submitted":
            try:
                cfg = provider_config().platforms[row.provider["platform"]]
                poll_started = (
                    datetime.fromisoformat(row.response_data["poll_started_at"])
                    if row.response_data.get("poll_started_at")
                    else row.created_at
                )
                if (datetime.now(timezone.utc) - poll_started).total_seconds() > 7200:
                    raise ValueError("Provider task exceeded two hours")
                result = poll_fal(cfg.api_key.get_secret_value(), row.provider["model"], row.provider_job_id)
                if result is None:
                    raise JobPending()
                url = result["images"][0]["url"] if row.role == "image" else result["video"]["url"]
                extension = ".png" if row.role == "image" else ".mp4"
                output = root / ("generated" + extension)
                download_media(url, cfg.media_hosts, output)
                logical = f"workspaces/{row.workspace_id}/visual/{row.id}{extension}"
                digest = put_file(logical, output)
                row.response_data = {
                    "output": {
                        "logical_key": logical,
                        "checksum": digest,
                        "size": output.stat().st_size,
                        "extension": extension,
                    }
                }
                row.status = "downloaded"
                db.commit()
            except JobPending:
                raise
            except Exception:
                row.status = "needs_reconciliation"
                row.error = "Provider result or CDN download unavailable; a known fal task can resume without another submission"
                db.commit()
                raise TerminalJobError(row.error) from None
        row = db.scalar(select(MediaGeneration).where(MediaGeneration.id == identifier).with_for_update())
        if not authorized_job(db, job):
            raise TerminalJobError("Authorization revoked before media result commit")
        output = row.response_data["output"]
        asset_id = uuid.uuid5(row.id, "original")
        clip_id = uuid.uuid5(row.id, "clip")
        db.add(
            Asset(
                id=asset_id,
                workspace_id=row.workspace_id,
                created_by_user_id=job.created_by_user_id,
                logical_key=output["logical_key"],
                checksum=output["checksum"],
                size=output["size"],
                media_type="image/png" if row.role == "image" else "video/mp4",
                source="generated-" + row.role + ":" + row.provider["platform"],
            )
        )
        db.flush()
        details = {
            **row.payload,
            "filename": str(row.id) + output["extension"],
            "generation_role": row.role,
            "generation_request_id": str(row.id),
            "provider": row.provider,
            "provider_job_id": row.provider_job_id,
            "source_master_modified": False,
        }
        clip = MediaClip(
            id=clip_id,
            production_id=row.production_id,
            workspace_id=row.workspace_id,
            created_by_user_id=job.created_by_user_id,
            asset_id=asset_id,
            kind="image" if row.role == "image" else "video",
            origin="generated",
            status="processing",
            details=details,
        )
        db.add(clip)
        db.flush()
        new_job(
            db,
            Access(job.created_by_user_id, job.workspace_id, "producer"),
            "media_ingest",
            {"clip_id": str(clip_id)},
        )
        funds = budget(db, row.workspace_id)
        funds.reserved_microusd -= row.estimate_microusd
        funds.spent_microusd += row.estimate_microusd
        row.response_data = {
            **row.response_data,
            "clip_id": str(clip_id),
            "cost_status": "Estimated spend; invoice reconciliation pending",
        }
        row.status = "succeeded"
        db.commit()
        return {"clip_id": str(clip_id), "estimated_microusd": row.estimate_microusd}
