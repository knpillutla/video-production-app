import json
import logging
import time
import uuid
from contextlib import asynccontextmanager
from typing import Annotated

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import Response
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from redis import Redis
from sqlalchemy import func, select, text
from sqlalchemy.orm import Session
from starlette.middleware.sessions import SessionMiddleware

from musicstudio.artifact_management import router as artifact_router
from musicstudio.audio_studio import router as audio_studio_router
from musicstudio.cinematic_motion import router as cinematic_motion_router
from musicstudio.config import settings
from musicstudio.creative_plans import router as creative_plans_router
from musicstudio.db import engine, session
from musicstudio.direction import router as direction_router
from musicstudio.finishing import router as finishing_router
from musicstudio.identity_images import router as identity_images_router
from musicstudio.studio_images import router as studio_images_router
from musicstudio.artist_loras import router as artist_loras_router
from musicstudio.media import file_response
from musicstudio.media import router as media_router
from musicstudio.media_generation import router as media_generation_router
from musicstudio.model_inputs import router as model_inputs_router
from musicstudio.models import Asset, Job, Performer
from musicstudio.music import router as music_router
from musicstudio.music_generation import router as music_generation_router
from musicstudio.production import router as production_router
from musicstudio.prompts import router as prompt_router
from musicstudio.schemas import AssetView, JobInput, JobView, PerformerInput, PerformerView
from musicstudio.security import Tenant
from musicstudio.security import router as security_router
from musicstudio.services import create_performer, enqueue, list_performers
from musicstudio.song_videos import router as song_videos_router
from musicstudio.reference_library import router as reference_library_router
from musicstudio.song_workflow import router as song_workflow_router
from musicstudio.youtube import router as youtube_router

logging.basicConfig(level=logging.INFO, format="%(message)s")
log = logging.getLogger("musicstudio.http")


@asynccontextmanager
async def lifespan(app):
    settings()
    yield
    engine().dispose()


app = FastAPI(title="AI Music Video Studio", version="0.1.0", lifespan=lifespan)
app.add_middleware(
    SessionMiddleware,
    secret_key=settings().session_secret,
    session_cookie="musicstudio_oidc",
    max_age=600,
    same_site="lax",
    https_only=settings().environment != "local",
)
app.include_router(artifact_router)
app.include_router(audio_studio_router)
app.include_router(creative_plans_router)
app.include_router(song_workflow_router)
app.include_router(reference_library_router)
app.include_router(song_videos_router)
app.include_router(cinematic_motion_router)
app.include_router(model_inputs_router)
app.include_router(security_router)
app.include_router(direction_router)
app.include_router(music_router)
app.include_router(media_router)
app.include_router(finishing_router)
app.include_router(youtube_router)
app.include_router(identity_images_router)
app.include_router(studio_images_router)
app.include_router(artist_loras_router)
app.include_router(media_generation_router)
app.include_router(music_generation_router)
FastAPIInstrumentor.instrument_app(app, excluded_urls="health/live,auth/google/callback")
DB = Annotated[Session, Depends(session)]


@app.middleware("http")
async def request_log(request: Request, call_next):
    start = time.perf_counter()
    request_id = str(uuid.uuid4())
    response = await call_next(request)
    elapsed = (time.perf_counter() - start) * 1000
    response.headers["X-Request-ID"] = request_id
    response.headers["Server-Timing"] = f"app;dur={elapsed:.2f}"
    response.headers["X-Content-Type-Options"] = "nosniff"
    log.info(
        json.dumps(
            {
                "event": "http_request",
                "request_id": request_id,
                "method": request.method,
                "path": request.url.path,
                "status": response.status_code,
                "duration_ms": round(elapsed, 2),
            }
        )
    )
    return response


@app.get("/api/v1/health/live")
def live():
    return {"status": "ok", "version": "0.1.0"}


@app.get("/api/v1/health/ready")
def ready():
    checks = {}
    try:
        with engine().connect() as connection:
            connection.execute(text("SELECT 1 FROM alembic_version"))
        checks["postgres"] = "ok"
    except Exception:
        checks["postgres"] = "unavailable"
    try:
        Redis.from_url(settings().redis_url, socket_connect_timeout=2, socket_timeout=2).ping()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "unavailable"
    healthy = all(v == "ok" for v in checks.values())
    return Response(
        json.dumps({"status": "ok" if healthy else "degraded", "checks": checks}),
        status_code=200 if healthy else 503,
        media_type="application/json",
    )


@app.get("/api/v1/overview")
def overview(db: DB, access: Tenant):
    from musicstudio.providers import public_config

    try:
        paid_available = any(role["available"] for role in public_config()["roles"])
    except RuntimeError:
        paid_available = False
    return {
        "performers": db.scalar(
            select(func.count()).select_from(Performer).where(Performer.workspace_id == access.workspace_id)
        ),
        "assets": db.scalar(
            select(func.count()).select_from(Asset).where(Asset.workspace_id == access.workspace_id)
        ),
        "active_jobs": db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.workspace_id == access.workspace_id)
            .where(Job.status.in_(["queued", "running"]))
        ),
        "completed_jobs": db.scalar(
            select(func.count())
            .select_from(Job)
            .where(Job.workspace_id == access.workspace_id)
            .where(Job.status == "succeeded")
        ),
        "mode": "local production studio",
        "paid_providers_enabled": paid_available,
    }


@app.post("/api/v1/performers", response_model=PerformerView, status_code=201)
def performers_create(data: PerformerInput, db: DB, access: Tenant):
    return create_performer(db, data, access)


@app.get("/api/v1/performers")
def performers_list(
    db: DB,
    access: Tenant,
    q: str = Query("", max_length=160),
    offset: int = Query(0, ge=0),
    limit: int = Query(24, ge=1, le=100),
):
    return list_performers(db, q, offset, limit, access)


@app.get("/api/v1/assets")
def assets_list(db: DB, access: Tenant, offset: int = Query(0, ge=0), limit: int = Query(24, ge=1, le=100)):
    rows = db.scalars(
        select(Asset)
        .where(Asset.workspace_id == access.workspace_id)
        .order_by(Asset.created_at.desc(), Asset.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return {
        "items": [AssetView.model_validate(a) for a in rows],
        "total": db.scalar(
            select(func.count()).select_from(Asset).where(Asset.workspace_id == access.workspace_id)
        ),
        "offset": offset,
        "limit": limit,
    }


@app.get("/api/v1/assets/{asset_id}/download")
def download(asset_id: uuid.UUID, db: DB, access: Tenant):
    asset = db.scalar(select(Asset).where(Asset.id == asset_id, Asset.workspace_id == access.workspace_id))
    if not asset:
        raise HTTPException(404, "Asset not found")
    return file_response(asset, download=True)


@app.post("/api/v1/jobs", response_model=JobView, status_code=202)
def jobs_create(
    data: JobInput,
    db: DB,
    access: Tenant,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=100)],
):
    try:
        return enqueue(db, idempotency_key, data.kind, data.queue, access)
    except ValueError as error:
        raise HTTPException(409, str(error)) from error


@app.get("/api/v1/jobs")
def jobs_list(db: DB, access: Tenant, offset: int = Query(0, ge=0), limit: int = Query(24, ge=1, le=100)):
    rows = db.scalars(
        select(Job)
        .where(Job.workspace_id == access.workspace_id)
        .order_by(Job.created_at.desc(), Job.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return {
        "items": [JobView.model_validate(row) for row in rows],
        "total": db.scalar(
            select(func.count()).select_from(Job).where(Job.workspace_id == access.workspace_id)
        ),
        "offset": offset,
        "limit": limit,
    }


@app.get("/api/v1/jobs/{job_id}", response_model=JobView)
def jobs_get(job_id: uuid.UUID, db: DB, access: Tenant):
    job = db.scalar(select(Job).where(Job.id == job_id, Job.workspace_id == access.workspace_id))
    if not job:
        raise HTTPException(404, "Job not found")
    return job


@app.post("/api/v1/jobs/{job_id}/retry", response_model=JobView)
def jobs_retry(job_id: uuid.UUID, db: DB, access: Tenant):
    access.require()
    job = db.scalar(
        select(Job).where(Job.id == job_id, Job.workspace_id == access.workspace_id).with_for_update()
    )
    if not job:
        raise HTTPException(404, "Job not found")
    if job.kind in {
        "brief_generate",
        "lyrics_generate",
        "music_generate",
        "media_generate",
        "identity_images",
        "song_video",
        "youtube_publish",
    }:
        raise HTTPException(
            409,
            "Paid requests cannot be retried here; reconcile uncertain billing or create a new approved proposal",
        )
    if job.status != "failed":
        raise HTTPException(409, "Only failed jobs may be retried")
    job.status, job.attempts, job.error = "queued", 0, None
    job.next_dispatch_at = func.now()
    db.commit()
    return job


app.include_router(prompt_router)

app.include_router(production_router)
