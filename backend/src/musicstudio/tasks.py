"""PostgreSQL is the durable outbox. Redis messages are expendable wakeups."""

import logging
import threading
import uuid
from datetime import UTC, datetime, timedelta

from celery import Celery
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.config import settings
from musicstudio.creative_plans import brief_job
from musicstudio.db import engine
from musicstudio.edit_preview import preview_job
from musicstudio.finishing_jobs import finish_job
from musicstudio.identity_image_jobs import identity_images_job
from musicstudio.studio_images import studio_image_job
from musicstudio.artist_loras import lora_train_job
from musicstudio.media_jobs import ingest_job, visual_job
from musicstudio.models import AuditLog, Job
from musicstudio.music_generation_jobs import JobPending, music_job
from musicstudio.music_jobs import TerminalJobError, audio_job, lyrics_job, stop_unfinished
from musicstudio.security import authorized_job
from musicstudio.services import job_candidates, record_asset, verify_storage
from musicstudio.song_video_jobs import extended_broadcast_job, song_video_job
from musicstudio.story_narration import story_narration_job
from musicstudio.youtube_data import maintenance
from musicstudio.youtube_jobs import analytics_job, clip_job, package_job, publication_job, sync_job
from musicstudio.youtube_packaging import youtube_short_job, youtube_workflow_upload_job

log = logging.getLogger(__name__)
celery = Celery("musicstudio", broker=settings().redis_url)
celery.conf.update(
    task_default_queue="generation",
    task_acks_late=True,
    task_reject_on_worker_lost=True,
    worker_prefetch_multiplier=1,
    task_serializer="json",
    accept_content=["json"],
    task_soft_time_limit=90,
    task_time_limit=120,
    broker_connection_retry_on_startup=True,
    broker_transport_options={"visibility_timeout": 28800},
    beat_schedule={
        "durable-outbox": {"task": "musicstudio.dispatch", "schedule": 5.0},
        "youtube-cache-expiry": {"task": "musicstudio.youtube_cleanup", "schedule": 3600.0},
    },
    task_routes={"musicstudio.dispatch": {"queue": "generation"}},
)


@celery.task(name="musicstudio.youtube_cleanup")
def youtube_cleanup():
    return maintenance()


MAX_CONCURRENT_PRODUCTIONS = 2
_PRODUCTION_JOB_KINDS = {"brief_generate", "music_generate", "story_narration", "song_video"}


def _resolve_job_song_id(db: Session, job: Job) -> uuid.UUID | None:
    """Resolve the owning song_id for a production pipeline job so we can cap concurrent productions per workspace."""
    from musicstudio.models import CreativePlan, MusicGeneration, SongVideo

    payload = job.payload if isinstance(job.payload, dict) else {}
    raw_sid = payload.get("song_id")
    if raw_sid:
        try:
            return uuid.UUID(str(raw_sid))
        except Exception:
            pass
    if job.kind == "brief_generate":
        cid = payload.get("creative_plan_id") or str(job.id)
        try:
            cp = db.get(CreativePlan, uuid.UUID(str(cid)))
            if cp and cp.song_id:
                return cp.song_id
        except Exception:
            pass
    elif job.kind == "music_generate":
        mid = payload.get("music_generation_id") or str(job.id)
        try:
            mg = db.get(MusicGeneration, uuid.UUID(str(mid)))
            if mg and mg.song_id:
                return mg.song_id
        except Exception:
            pass
    elif job.kind == "song_video":
        svid = payload.get("song_video_id") or str(job.id)
        try:
            sv = db.get(SongVideo, uuid.UUID(str(svid)))
            if sv and sv.song_id:
                return sv.song_id
        except Exception:
            pass
    return None


@celery.task(name="musicstudio.dispatch")
def dispatch():
    now = datetime.now(UTC)
    with Session(engine()) as db:
        # Track currently running production song_ids per workspace so at most MAX_CONCURRENT_PRODUCTIONS run in parallel.
        active_songs_by_ws: dict[uuid.UUID, set[uuid.UUID]] = {}
        running_jobs = db.scalars(
            select(Job).where(
                Job.status == "running",
                Job.lease_until >= now,
                Job.kind.in_(_PRODUCTION_JOB_KINDS),
            )
        ).all()
        for rj in running_jobs:
            sid = _resolve_job_song_id(db, rj)
            if sid:
                active_songs_by_ws.setdefault(rj.workspace_id, set()).add(sid)

        jobs = db.scalars(
            select(Job)
            .where(job_candidates(now))
            .order_by(Job.created_at.asc())
            .limit(50)
            .with_for_update(skip_locked=True)
        ).all()
        for job in jobs:
            if job.attempts >= 3:
                stop_unfinished(db, job, "Worker recovery limit reached; verify provider state")
                job.status = "failed"
                job.error = "Retry limit reached; manual retry required"
                continue
            if job.status == "running":
                job.status = "queued"
            if job.kind in _PRODUCTION_JOB_KINDS:
                sid = _resolve_job_song_id(db, job)
                if sid:
                    ws_active = active_songs_by_ws.setdefault(job.workspace_id, set())
                    if sid not in ws_active:
                        if len(ws_active) >= MAX_CONCURRENT_PRODUCTIONS:
                            # Hold in durable queue until one of the active productions finishes 4K assembly or is stopped
                            job.next_dispatch_at = now + timedelta(seconds=5)
                            continue
                        ws_active.add(sid)
            options = (
                {"soft_time_limit": 21600, "time_limit": 21720}
                if job.kind in {"final_render", "song_video", "extended_broadcast"}
                else {"soft_time_limit": 900, "time_limit": 960}
                if job.kind.startswith("youtube_")
                else {"soft_time_limit": 900, "time_limit": 960}
                if job.kind in {"media_ingest", "timeline_preview", "lora_train", "story_narration", "audio_analyze"}
                else {"soft_time_limit": 600, "time_limit": 660}
                if job.kind == "brief_generate"
                else {"soft_time_limit": 270, "time_limit": 300}
                if job.kind in {"media_generate", "identity_images", "lyrics_generate"}
                else {}
            )
            execute.apply_async(args=[str(job.id)], queue=job.queue, **options)
            job.next_dispatch_at = now + timedelta(seconds=30)
        db.commit()


def renew_render_lease(identifier, attempt, stopped):
    while not stopped.wait(30):
        try:
            with Session(engine()) as db:
                job = db.scalar(select(Job).where(Job.id == identifier).with_for_update())
                if not job or job.status != "running" or job.attempts != attempt:
                    return
                job.lease_until = datetime.now(UTC) + timedelta(seconds=300)
                db.commit()
        except Exception:
            return


@celery.task(name="musicstudio.execute")
def execute(job_id: str):
    identifier = uuid.UUID(job_id)
    now = datetime.now(UTC)
    with Session(engine()) as db:
        job = db.scalar(select(Job).where(Job.id == identifier).with_for_update())
        if not job or job.status in {"succeeded", "failed", "cancelled"}:
            return
        if job.status == "running" and job.lease_until and job.lease_until > now:
            return
        if not authorized_job(db, job):
            stop_unfinished(db, job, "Initiator authorization revoked")
            job.status = "failed"
            job.error = "Initiating user no longer has permission in the job workspace"
            db.commit()
            return
        workspace_id = job.workspace_id
        job.status = "running"
        job.attempts += 1
        job.lease_until = now + timedelta(
            seconds=300
            if job.kind in {"final_render", "song_video", "extended_broadcast"} or job.kind.startswith("youtube_")
            else 1200
            if job.kind in {"media_ingest", "timeline_preview", "lora_train", "story_narration", "audio_analyze"}
            else 300
            if job.kind in {"media_generate", "identity_images", "brief_generate", "lyrics_generate"}
            else 180
        )
        attempt = job.attempts
        kind = job.kind
        db.commit()
    from musicstudio.model_inputs import model_job

    model_context = model_job.set(identifier)
    stopped = threading.Event()
    heartbeat = None
    if kind in {"final_render", "identity_images", "song_video", "extended_broadcast", "lora_train", "brief_generate", "story_narration", "audio_analyze"} or kind.startswith("youtube_"):
        heartbeat = threading.Thread(
            target=renew_render_lease, args=(identifier, attempt, stopped), daemon=True
        )
        heartbeat.start()
    try:
        if kind == "storage_verify":
            result = verify_storage(identifier, workspace_id)
        elif kind == "audio_analyze":
            result = audio_job(identifier)
        elif kind == "brief_generate":
            result = brief_job(identifier)
        elif kind == "lyrics_generate":
            result = lyrics_job(identifier)
        elif kind == "music_generate":
            result = music_job(identifier)
        elif kind == "story_narration":
            result = story_narration_job(identifier)
        elif kind == "media_ingest":
            result = ingest_job(identifier)
        elif kind == "song_video":
            result = song_video_job(identifier, attempt)
        elif kind == "extended_broadcast":
            result = extended_broadcast_job(identifier, attempt)
        elif kind == "identity_images":
            result = identity_images_job(identifier, attempt)
        elif kind == "studio_image_generate":
            result = studio_image_job(identifier, attempt)
        elif kind == "lora_train":
            result = lora_train_job(identifier, attempt)
        elif kind == "media_generate":
            result = visual_job(identifier)
        elif kind == "final_render":
            result = finish_job(identifier, attempt)
        elif kind.startswith("youtube_"):
            result = {
                "youtube_package": package_job,
                "youtube_clip": clip_job,
                "youtube_publish": publication_job,
                "youtube_sync": sync_job,
                "youtube_analytics": analytics_job,
                "youtube_short": youtube_short_job,
                "youtube_workflow_upload": youtube_workflow_upload_job,
            }[kind](identifier, attempt)
        elif kind == "timeline_preview":
            result = preview_job(identifier)
        else:
            raise TerminalJobError("Unsupported job kind")
        with Session(engine()) as db:
            job = db.scalar(select(Job).where(Job.id == identifier).with_for_update())
            if job.status != "running" or job.attempts != attempt:
                return
            if not authorized_job(db, job):
                job.status = "failed"
                job.error = "Authorization revoked before result commit"
                db.commit()
                return
            if kind == "storage_verify":
                record_asset(db, identifier, result)
            job.result, job.status, job.error, job.lease_until = result, "succeeded", None, None
            db.add(
                AuditLog(
                    action="job.succeeded",
                    entity_id=identifier,
                    workspace_id=job.workspace_id,
                    created_by_user_id=job.created_by_user_id,
                )
            )
            db.commit()
    except JobPending as pending:
        with Session(engine()) as db:
            job = db.scalar(select(Job).where(Job.id == identifier).with_for_update())
            if job.status == "running" and job.attempts == attempt:
                job.status = "queued"
                job.attempts -= 1
                job.lease_until = None
                job.next_dispatch_at = datetime.now(UTC) + timedelta(seconds=getattr(pending, "delay", 20))
                db.commit()
    except Exception as error:
        log.error("job execution failed: %s: %s", type(error).__name__, error, exc_info=True, extra={"job_id": job_id, "kind": kind})
        err_summary = f"{type(error).__name__}: {str(error)[:240]}" if str(error) else type(error).__name__
        with Session(engine()) as db:
            job = db.scalar(select(Job).where(Job.id == identifier).with_for_update())
            if job.status == "running" and job.attempts == attempt:
                if attempt >= 3 or isinstance(error, TerminalJobError):
                    stop_unfinished(
                        db,
                        job,
                        str(error)
                        if isinstance(error, TerminalJobError)
                        else err_summary,
                    )
                job.status = "failed" if attempt >= 3 or isinstance(error, TerminalJobError) else "queued"
                job.error = (
                    str(error)
                    if isinstance(error, TerminalJobError)
                    else err_summary
                )
                job.lease_until = None
                job.next_dispatch_at = now + timedelta(seconds=2**attempt * 5)
                db.commit()

    finally:
        model_job.reset(model_context)
        stopped.set()
        if heartbeat:
            heartbeat.join(timeout=2)
