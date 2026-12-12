"""Workspace-authorized media ingest, proxy playback and edit review."""

import tempfile
import uuid
from datetime import datetime, timezone
from functools import lru_cache
from pathlib import Path
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import FileResponse
from pydantic import Field
from sqlalchemy import func, select
from starlette.background import BackgroundTask

from musicstudio.editing import Recipe
from musicstudio.models import (
    Asset,
    AudioAnalysis,
    DirectionPlan,
    EditComment,
    EditVersion,
    Job,
    MediaClip,
    Membership,
    Production,
    Song,
    SongVersion,
)
from musicstudio.music import Input, view
from musicstudio.production import APPROVERS, audit, scoped
from musicstudio.security import DB, WRITE_ROLES, Access, Current, Tenant
from musicstudio.storage import checksum, file_checksum, get_file, put_file

router = APIRouter(prefix="/api/v1")
EXTENSIONS = {
    "video": {".mp4", ".mov", ".mkv", ".webm"},
    "image": {".png", ".jpg", ".jpeg", ".webp"},
    "audio": {".wav", ".mp3", ".flac", ".m4a", ".ogg"},
}
LIMITS = {"video": 1024 * 1024 * 1024, "image": 40 * 1024 * 1024, "audio": 128 * 1024 * 1024}


class ImportMedia(Input):
    filename: str = Field(min_length=1, max_length=200)
    kind: Literal["image", "video", "audio"]
    origin: Literal["recorded", "external_generated"] = "recorded"
    camera_label: str = Field(default="", max_length=100)
    declared_timecode: str = Field(default="", max_length=50)
    license_evidence: str = Field(min_length=5, max_length=4000)
    venue_release: str = Field(min_length=5, max_length=4000)
    performer_release: str = Field(min_length=5, max_length=4000)
    member_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    resolution_origin: Literal["native", "upscaled", "unknown"] = "unknown"
    capture_notes: str = Field(default="", max_length=2000)


class MediaApproval(Input):
    identity_checked: Literal[True]
    rights_checked: Literal[True]
    review_note: str = Field(min_length=10, max_length=4000)
    lip_sync_reviewed: bool = False


class LinkAudio(Input):
    song_version_id: uuid.UUID


class SyncInput(Input):
    reference_clip_id: uuid.UUID
    target_clip_id: uuid.UUID


class EditInput(Input):
    recipe: Recipe


class CommentInput(Input):
    seconds: float = Field(ge=0, le=28800)
    text: str = Field(min_length=1, max_length=4000)


class PreviewInput(Input):
    start_seconds: float = Field(default=0, ge=0, le=28800)
    duration_seconds: float = Field(default=30, ge=0.1, le=120)


def new_job(db, access, kind, payload, identifier=None):
    row = Job(
        id=identifier or uuid.uuid4(),
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        idempotency_key=checksum((kind + ":" + str(identifier or uuid.uuid4())).encode()),
        kind=kind,
        queue="publishing"
        if kind.startswith("youtube_")
        else "render"
        if kind in {"media_ingest", "timeline_preview"}
        else "generation",
        payload=payload,
    )
    db.add(row)
    db.flush()
    return row


def member_ids(db, production):
    from musicstudio.models import IdentityVersion

    return (
        {m["member_id"] for m in db.get(IdentityVersion, production.identity_version_id).members}
        if production.identity_version_id
        else set()
    )


@router.post("/productions/{production_id}/media/imports", status_code=201)
def begin_import(production_id: uuid.UUID, data: ImportMedia, db: DB, access: Tenant):
    access.require()
    p = scoped(db, Production, production_id, access)
    if Path(data.filename).suffix.lower() not in EXTENSIONS[data.kind]:
        raise HTTPException(422, "Use a supported image, video or audio file")
    if not {str(m) for m in data.member_ids} <= member_ids(db, p):
        raise HTTPException(422, "Cast must belong to the locked production identity")
    row = MediaClip(
        production_id=p.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        kind=data.kind,
        origin=data.origin,
        details=data.model_dump(mode="json"),
    )
    db.add(row)
    db.flush()
    audit(db, access, "media.import_initialized", row.id)
    db.commit()
    return view(row)


@router.put("/media/{clip_id}/original", status_code=202)
async def upload(clip_id: uuid.UUID, request: Request, db: DB, access: Tenant):
    access.require()
    clip = scoped(db, MediaClip, clip_id, access, True)
    if clip.status != "uploading":
        raise HTTPException(409, "Original already uploaded; create another take")
    with tempfile.TemporaryDirectory(prefix="studio-upload-") as directory:
        path = Path(directory) / "original"
        size = 0
        with path.open("wb") as output:
            async for chunk in request.stream():
                size += len(chunk)
                if size > LIMITS[clip.kind]:
                    raise HTTPException(413, "Original exceeds this media type’s upload limit")
                output.write(chunk)
        if not size:
            raise HTTPException(422, "Original is empty")
        ext = Path(clip.details["filename"]).suffix.lower()
        key = f"workspaces/{access.workspace_id}/media/{clip.id}/original{ext}"
        try:
            digest = put_file(key, path)
        except FileExistsError:
            raise HTTPException(
                409, "A different original is already stored for this take; create another take"
            ) from None
    asset = Asset(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        logical_key=key,
        checksum=digest,
        size=size,
        media_type="application/octet-stream",
        source="recorded-original" if clip.origin == "recorded" else "external-generated-original",
    )
    db.add(asset)
    db.flush()
    clip.asset_id = asset.id
    clip.status = "processing"
    job = new_job(db, access, "media_ingest", {"clip_id": str(clip.id)})
    audit(db, access, "media.original_uploaded", clip.id)
    db.commit()
    return {"clip": view(clip), "job_id": job.id}


@router.get("/productions/{production_id}/media")
def library(
    production_id: uuid.UUID,
    db: DB,
    access: Tenant,
    offset: int = Query(0, ge=0),
    q: str = Query("", max_length=160),
):
    scoped(db, Production, production_id, access)
    query = select(MediaClip).where(
        MediaClip.production_id == production_id, MediaClip.workspace_id == access.workspace_id
    )
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(MediaClip.details["filename"].astext.ilike("%" + escaped + "%", escape="\\"))
    return {
        "items": [
            view(r) for r in db.scalars(query.order_by(MediaClip.created_at.desc()).offset(offset).limit(24))
        ],
        "offset": offset,
        "limit": 24,
        "total": db.scalar(select(func.count()).select_from(query.subquery())),
    }


@router.get("/media/{clip_id}")
def clip_detail(clip_id: uuid.UUID, db: DB, access: Tenant):
    return view(scoped(db, MediaClip, clip_id, access))


@router.post("/media/{clip_id}/approve")
def approve_media(clip_id: uuid.UUID, data: MediaApproval, db: DB, access: Tenant):
    access.require(APPROVERS)
    clip = scoped(db, MediaClip, clip_id, access, True)
    if clip.status == "approved":
        return view(clip)
    if clip.status != "draft" or not clip.proxy_asset_id:
        raise HTTPException(409, "Wait for validated proxy processing")
    if clip.details.get("generation_role") == "lip_sync" and not data.lip_sync_reviewed:
        raise HTTPException(
            409, "Review singer identity, vocal timing and mouth motion before approving lip-sync"
        )
    clip.details = {**clip.details, "review": data.model_dump(mode="json")}
    clip.status = "approved"
    clip.approved_at = datetime.now(timezone.utc)
    clip.approved_by_user_id = access.user_id
    audit(db, access, "media.approved", clip.id)
    db.commit()
    return view(clip)


def playback_access(db, current, workspace_id):
    membership = db.scalar(
        select(Membership).where(
            Membership.workspace_id == workspace_id, Membership.user_id == current.user_id
        )
    )
    if not membership:
        raise HTTPException(404, "Workspace not found")
    return Access(current.user_id, workspace_id, membership.role)


@lru_cache(maxsize=256)
def verified_final_file(path, digest, size, modified_ns, changed_ns):
    # Private immutable deliverables: rehash whenever the filesystem signature changes.
    return file_checksum(Path(path)) == digest


def file_response(asset, media_type=None, download=False, integrity_cache=False):
    from musicstudio.storage import LocalStorage, storage

    adapter = storage()
    cleanup = None
    if isinstance(adapter, LocalStorage):
        path = adapter.path(asset.logical_key)
    else:
        handle = tempfile.NamedTemporaryFile(delete=False)
        handle.close()
        path = Path(handle.name)
        cleanup = BackgroundTask(path.unlink, missing_ok=True)
        try:
            get_file(asset.logical_key, path)
        except Exception:
            path.unlink(missing_ok=True)
            raise
    try:
        stat = path.stat()
        valid = (
            verified_final_file(str(path), asset.checksum, stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns)
            if integrity_cache
            else file_checksum(path) == asset.checksum
        )
        if not valid or stat.st_size != asset.size:
            raise HTTPException(409, "Media integrity check failed")
    except FileNotFoundError:
        if cleanup:
            path.unlink(missing_ok=True)
        raise HTTPException(404, "Media bytes are missing") from None
    except Exception:
        if cleanup:
            path.unlink(missing_ok=True)
        raise
    return FileResponse(
        path,
        media_type=media_type or "application/octet-stream",
        filename=(str(asset.id) + Path(asset.logical_key).suffix) if download else None,
        headers={"Cache-Control": "private, no-store"},
        background=cleanup,
    )


@router.get("/media/{clip_id}/play")
def play(clip_id: uuid.UUID, db: DB, current: Current, workspace_id: uuid.UUID, poster: bool = False):
    access = playback_access(db, current, workspace_id)
    clip = scoped(db, MediaClip, clip_id, access)
    identifier = clip.poster_asset_id if poster else clip.proxy_asset_id
    if not identifier:
        raise HTTPException(409, "Proxy is not ready")
    asset = scoped(db, Asset, identifier, access)
    return file_response(
        asset,
        "image/jpeg"
        if poster or clip.kind == "image"
        else "video/mp4"
        if clip.kind == "video"
        else "audio/mpeg",
    )


@router.post("/productions/{production_id}/media/audio-source", status_code=201)
def link_audio(production_id: uuid.UUID, data: LinkAudio, db: DB, access: Tenant):
    access.require()
    p = scoped(db, Production, production_id, access)
    version = scoped(db, SongVersion, data.song_version_id, access)
    song = scoped(db, Song, version.song_id, access)
    if version.status != "approved" or (song.performer_id and song.performer_id != p.performer_id):
        raise HTTPException(409, "Select approved audio for this performer")
    analysis = db.scalar(
        select(AudioAnalysis)
        .where(AudioAnalysis.song_version_id == version.id)
        .order_by(AudioAnalysis.revision.desc())
        .limit(1)
    )
    if not analysis:
        raise HTTPException(409, "Audio analysis is required")
    row = MediaClip(
        production_id=p.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        kind="audio",
        origin="approved_audio",
        status="approved",
        asset_id=version.asset_id,
        proxy_asset_id=uuid.UUID(analysis.report["preview_asset_id"]),
        approved_at=version.approved_at,
        approved_by_user_id=version.approved_by_user_id,
        details={
            "filename": version.filename,
            "song_version_id": str(version.id),
            "license_evidence": version.license_evidence,
            "report": {**analysis.report, "has_audio": True},
            "member_ids": [],
        },
    )
    db.add(row)
    db.flush()
    audit(db, access, "media.approved_audio_linked", row.id)
    db.commit()
    return view(row)


@router.post("/productions/{production_id}/media/sync")
def sync(production_id: uuid.UUID, data: SyncInput, db: DB, access: Tenant):
    from musicstudio.media_processing import sync_suggestion

    scoped(db, Production, production_id, access)
    clips = [
        scoped(db, MediaClip, identifier, access)
        for identifier in (data.reference_clip_id, data.target_clip_id)
    ]
    if any(
        c.production_id != production_id
        or c.origin != "recorded"
        or not c.details.get("report", {}).get("envelope")
        for c in clips
    ):
        raise HTTPException(409, "Synchronization needs two recorded sources with analyzed audio")
    return sync_suggestion(clips[0].details["report"]["envelope"], clips[1].details["report"]["envelope"])


def validate_sources(db, access, production_id, recipe, approved=False):
    clips = {}
    for entry in recipe.entries:
        track = next(t for t in recipe.tracks if t.id == entry.track_id)
        if not entry.clip_id:
            continue
        clip = clips.get(str(entry.clip_id)) or scoped(db, MediaClip, entry.clip_id, access)
        if clip.production_id != production_id or clip.status not in (
            {"approved"} if approved else {"draft", "approved"}
        ):
            raise HTTPException(
                409,
                "Use processed media from this production; all sources must be approved for edit approval",
            )
        if (
            track.kind == "audio"
            and clip.kind not in {"audio", "video"}
            or track.kind in {"video", "overlay"}
            and clip.kind not in {"video", "image"}
        ):
            raise HTTPException(422, "Source type does not fit the track")
        if entry.source_out > clip.details["report"]["duration_seconds"] + 0.001:
            raise HTTPException(422, "Trim exceeds source duration")
        clips[str(clip.id)] = clip
    return clips


def edit_view(db, row, access):
    data = view(row)
    recipe = Recipe.model_validate(row.content)
    data["media"] = {
        key: view(clip) for key, clip in validate_sources(db, access, row.production_id, recipe).items()
    }
    return data


@router.post("/productions/{production_id}/edits", status_code=201)
def save_edit(production_id: uuid.UUID, data: EditInput, db: DB, access: Tenant):
    access.require()
    p = scoped(db, Production, production_id, access, True)
    validate_sources(db, access, p.id, data.recipe)
    version = (
        db.scalar(select(func.max(EditVersion.version)).where(EditVersion.production_id == p.id)) or 0
    ) + 1
    row = EditVersion(
        production_id=p.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        version=version,
        content=data.recipe.model_dump(mode="json"),
    )
    db.add(row)
    db.flush()
    audit(db, access, "edit.version_saved", row.id)
    db.commit()
    return edit_view(db, row, access)


@router.get("/productions/{production_id}/edits")
def edits(production_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Production, production_id, access)
    return [
        view(r)
        for r in db.scalars(
            select(EditVersion)
            .where(
                EditVersion.production_id == production_id, EditVersion.workspace_id == access.workspace_id
            )
            .order_by(EditVersion.version.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.get("/edits/{edit_id}")
def edit_detail(edit_id: uuid.UUID, db: DB, access: Tenant):
    return edit_view(db, scoped(db, EditVersion, edit_id, access), access)


@router.post("/edits/{edit_id}/approve")
def approve_edit(edit_id: uuid.UUID, db: DB, access: Tenant):
    access.require(APPROVERS)
    row = scoped(db, EditVersion, edit_id, access, True)
    if row.status == "approved":
        return view(row)
    recipe = Recipe.model_validate(row.content)
    if not recipe.entries:
        raise HTTPException(409, "Add media or titles before approving the edit")
    validate_sources(db, access, row.production_id, recipe, True)
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    audit(db, access, "edit.approved", row.id)
    db.commit()
    return view(row)


@router.get("/edits/{edit_id}/compare/{other_id}")
def compare(edit_id: uuid.UUID, other_id: uuid.UUID, db: DB, access: Tenant):
    a = scoped(db, EditVersion, edit_id, access)
    b = scoped(db, EditVersion, other_id, access)
    if a.production_id != b.production_id:
        raise HTTPException(422, "Compare versions of the same production")
    left = {e["id"]: e for e in a.content["entries"]}
    right = {e["id"]: e for e in b.content["entries"]}
    return {
        "added": sorted(right.keys() - left.keys()),
        "removed": sorted(left.keys() - right.keys()),
        "changed": [key for key in left.keys() & right.keys() if left[key] != right[key]],
        "settings_changed": any(
            a.content[k] != b.content[k]
            for k in ("fps", "aspect", "target_resolution", "duration_seconds", "markers", "tracks")
        ),
    }


@router.get("/edits/{edit_id}/export")
def export_edit(edit_id: uuid.UUID, db: DB, access: Tenant):
    row = scoped(db, EditVersion, edit_id, access)
    return {
        "schema": "musicstudio.edit.v1",
        "edit": view(row),
        "provenance": "Nondestructive recipe; source originals unchanged; final finishing is Phase 6",
    }


@router.post("/edits/{edit_id}/comments", status_code=201)
def comment(edit_id: uuid.UUID, data: CommentInput, db: DB, access: Tenant):
    access.require(WRITE_ROLES | APPROVERS)
    edit = scoped(db, EditVersion, edit_id, access)
    if data.seconds > edit.content["duration_seconds"]:
        raise HTTPException(422, "Comment time is outside the edit")
    row = EditComment(
        edit_id=edit.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        **data.model_dump(),
    )
    db.add(row)
    db.flush()
    audit(db, access, "edit.comment_added", row.id)
    db.commit()
    return view(row)


@router.get("/edits/{edit_id}/comments")
def comments(edit_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, EditVersion, edit_id, access)
    return [
        view(r)
        for r in db.scalars(
            select(EditComment)
            .where(EditComment.edit_id == edit_id, EditComment.workspace_id == access.workspace_id)
            .order_by(EditComment.created_at.desc())
            .offset(offset)
            .limit(100)
        )
    ]


@router.post("/edit-comments/{comment_id}/resolve")
def resolve(comment_id: uuid.UUID, db: DB, access: Tenant):
    access.require(WRITE_ROLES | APPROVERS)
    row = scoped(db, EditComment, comment_id, access, True)
    if row.created_by_user_id != access.user_id:
        access.require(APPROVERS)
    row.resolved = True
    audit(db, access, "edit.comment_resolved", row.id)
    db.commit()
    return view(row)


@router.post("/edits/{edit_id}/preview", status_code=202)
def preview(edit_id: uuid.UUID, data: PreviewInput, db: DB, access: Tenant):
    access.require()
    edit = scoped(db, EditVersion, edit_id, access)
    if data.start_seconds >= edit.content["duration_seconds"]:
        raise HTTPException(422, "Preview starts beyond the timeline")
    job = new_job(db, access, "timeline_preview", {"edit_id": str(edit.id), **data.model_dump()})
    audit(db, access, "edit.preview_queued", job.id)
    db.commit()
    return {"job_id": job.id}


@router.get("/edit-previews/{job_id}/play")
def play_preview(job_id: uuid.UUID, db: DB, current: Current, workspace_id: uuid.UUID):
    access = playback_access(db, current, workspace_id)
    job = scoped(db, Job, job_id, access)
    if job.kind != "timeline_preview" or job.status != "succeeded":
        raise HTTPException(409, "Review proxy is not ready")
    return file_response(scoped(db, Asset, uuid.UUID(job.result["asset_id"]), access), "video/mp4")


class DirectionSeed(Input):
    direction_id: uuid.UUID


@router.post("/productions/{production_id}/edits/from-direction", status_code=201)
def from_direction(production_id: uuid.UUID, data: DirectionSeed, db: DB, access: Tenant):
    from musicstudio.editing import EditMarker, Entry, Track

    access.require()
    p = scoped(db, Production, production_id, access, True)
    plan = scoped(db, DirectionPlan, data.direction_id, access)
    if plan.production_id != p.id or plan.status != "approved":
        raise HTTPException(409, "Choose an approved direction for this production")
    media = list(
        db.scalars(
            select(MediaClip)
            .where(
                MediaClip.production_id == p.id,
                MediaClip.workspace_id == access.workspace_id,
                MediaClip.status == "approved",
            )
            .order_by(MediaClip.created_at.desc())
        )
    )
    video_track = Track(id=uuid.uuid4(), name="Directed picture", kind="video")
    audio_track = Track(id=uuid.uuid4(), name="Approved master", kind="audio")
    entries = []
    markers = []
    missing = []
    for shot in plan.content["shots"]:
        markers.append(EditMarker(seconds=shot["start"], kind="scene", label="Shot " + str(shot["number"])))
        clip = next(
            (
                c
                for c in media
                if c.details.get("direction_id") == str(plan.id)
                and c.details.get("shot_number") == shot["number"]
                and c.kind in {"image", "video"}
            ),
            None,
        )
        if clip:
            entries.append(
                Entry(
                    id=uuid.uuid4(),
                    track_id=video_track.id,
                    clip_id=clip.id,
                    start=shot["start"],
                    source_out=min(shot["end"] - shot["start"], clip.details["report"]["duration_seconds"]),
                    gain_db=-60,
                )
            )
        else:
            missing.append(shot["number"])
    for chapter in plan.content["chapters"]:
        markers.append(EditMarker(seconds=chapter["start"], kind="chapter", label=chapter["title"]))
    cursor = 0
    for item in plan.content["setlist"]:
        if item.get("song_version_id"):
            clip = next(
                (
                    c
                    for c in media
                    if c.details.get("song_version_id") == item["song_version_id"] and c.kind == "audio"
                ),
                None,
            )
            if clip:
                entries.append(
                    Entry(
                        id=uuid.uuid4(),
                        track_id=audio_track.id,
                        clip_id=clip.id,
                        start=cursor,
                        source_out=min(item["duration_seconds"], clip.details["report"]["duration_seconds"]),
                    )
                )
        cursor += item["duration_seconds"]
    recipe = Recipe(
        duration_seconds=plan.content["duration_seconds"],
        tracks=[video_track, audio_track],
        entries=entries,
        markers=markers,
        notes=f"Direction {plan.id}. Missing approved shot media: "
        + (", ".join(map(str, missing)) or "none")
        + ". Gaps or short source clips need manual editing before final finishing.",
    )
    return save_edit(production_id, EditInput(recipe=recipe), db, access)


@router.get("/media/{clip_id}/download")
def download_original(clip_id: uuid.UUID, db: DB, current: Current, workspace_id: uuid.UUID):
    access = playback_access(db, current, workspace_id)
    clip = scoped(db, MediaClip, clip_id, access)
    if not clip.asset_id:
        raise HTTPException(409, "Original has not been uploaded")
    return file_response(scoped(db, Asset, clip.asset_id, access), download=True)
