"""Explicit owner/admin deletion with dependency previews and durable file cleanup."""

import uuid
from collections import defaultdict

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import Text, cast, delete, or_, select, text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Session

from musicstudio.db import Base, engine
from musicstudio.models import (
    Album,
    ArtifactDeletion,
    Asset,
    Job,
    LyricsDocument,
    Performer,
    Production,
    Song,
    SongVideo,
)
from musicstudio.music import view
from musicstudio.production import audit, scoped
from musicstudio.security import ADMIN_ROLES, DB, Tenant
from musicstudio.storage import AzureBlobStorage, LocalStorage, storage, validate_key

router = APIRouter(prefix="/api/v1")
ROOTS = {
    "artists": Performer,
    "albums": Album,
    "songs": Song,
    "videos": Production,
    "lyrics": LyricsDocument,
    "song-videos": SongVideo,
}
EXCLUDED = {
    "users",
    "workspaces",
    "workspace_members",
    "sessions",
    "workspace_invitations",
    "workspace_budgets",
    "audit_logs",
    "artifact_deletions",
    "youtube_channels",
    "youtube_analytics",
}


def identifiers(value):
    if isinstance(value, dict):
        return set().union(*(identifiers(v) for v in value.values())) if value else set()
    if isinstance(value, list):
        return set().union(*(identifiers(v) for v in value)) if value else set()
    try:
        return {uuid.UUID(str(value))}
    except (ValueError, TypeError):
        return set()


def graph(db, access, kind, identifier):
    if kind not in ROOTS:
        raise HTTPException(404, "Unknown artifact type")
    root = scoped(db, ROOTS[kind], identifier, access, True)
    found = defaultdict(set)
    found[root.__tablename__].add(identifier)
    if kind == "videos" and getattr(root, "song_id", None) and root.format_key == "music_video_still":
        found["songs"].add(root.song_id)
    tables = [t for t in Base.metadata.sorted_tables if t.name not in EXCLUDED and t.name != "media_assets"]
    changed = True
    while changed:
        changed = False
        for table in tables:
            predicates = [
                c.in_(found[f.column.table.name])
                for c in table.c
                for f in c.foreign_keys
                if found[f.column.table.name]
            ]
            if not predicates:
                continue
            query = select(table.c.id).where(or_(*predicates))
            if "workspace_id" in table.c:
                query = query.where(table.c.workspace_id == access.workspace_id)
            rows = set(db.scalars(query))
            if not rows <= found[table.name]:
                found[table.name] |= rows
                changed = True
        all_ids = set().union(*found.values())
        for job in db.scalars(select(Job).where(Job.workspace_id == access.workspace_id)):
            if job.id in all_ids or identifiers(job.payload) & all_ids or identifiers(job.result) & all_ids:
                if job.id not in found[Job.__tablename__]:
                    found[Job.__tablename__].add(job.id)
                    changed = True
    rows = {
        t.name: list(db.execute(select(t).where(t.c.id.in_(found[t.name]))).mappings())
        for t in tables
        if found[t.name]
    }
    running = [str(r["id"]) for r in rows.get(Job.__tablename__, []) if r["status"] == "running"]
    candidates = set()
    keys = set()
    for table in tables:
        for row in rows.get(table.name, []):
            for c in table.c:
                if any(f.column.table.name == "media_assets" for f in c.foreign_keys) and row[c.name]:
                    candidates.add(row[c.name])
            if table.name == "model_calls":
                keys.add(row["logical_key"])

            # Recorded provider outputs/checkpoints may exist before an Asset row commits.
            def logicals(value):
                if isinstance(value, dict):
                    for k, v in value.items():
                        if (
                            k in {"logical_key", "output", "key"}
                            and isinstance(v, str)
                            and v.startswith(f"workspaces/{access.workspace_id}/")
                        ):
                            keys.add(v)
                        else:
                            logicals(v)
                elif isinstance(value, list):
                    for v in value:
                        logicals(v)

            for c in table.c:
                if isinstance(c.type, JSONB):
                    logicals(row[c.name])
    # Include unregistered provider/checkpoint outputs owned by deleted records.
    owned_ids = set().union(*found.values())
    adapter = storage()
    prefix = f"workspaces/{access.workspace_id}/"
    if isinstance(adapter, LocalStorage):
        workspace_path = adapter.path(prefix.rstrip("/"))
        logical_files = [
            p.relative_to(adapter.root).as_posix() for p in workspace_path.rglob("*") if p.is_file()
        ]
    elif isinstance(adapter, AzureBlobStorage):
        logical_files = [b.name for b in adapter.container.list_blobs(name_starts_with=prefix)]
    else:
        logical_files = []
    for key in logical_files:
        if identifiers([part.split(".")[0] for part in key.split("/")]) & owned_ids:
            keys.add(key)
    assets = []
    for asset in db.scalars(
        select(Asset).where(Asset.id.in_(candidates), Asset.workspace_id == access.workspace_id)
    ):
        shared = False
        for table in tables:
            predicates = [
                c == asset.id
                for c in table.c
                for f in c.foreign_keys
                if f.column.table.name == "media_assets"
            ]
            predicates += [
                cast(c, Text).contains(str(asset.id)) for c in table.c if isinstance(c.type, JSONB)
            ]
            if predicates and db.scalar(
                select(table.c.id).where(or_(*predicates), table.c.id.not_in(found[table.name])).limit(1)
            ):
                shared = True
                break
        if not shared:
            assets.append(asset)
            keys.add(asset.logical_key)
    # Never remove an object still registered as an unrelated/shared asset.
    selected_assets = {a.id for a in assets}
    retained = set(
        db.scalars(
            select(Asset.logical_key).where(Asset.logical_key.in_(keys), Asset.id.not_in(selected_assets))
        )
    )
    keys -= retained
    counts = {name: len(ids) for name, ids in found.items() if ids}
    if assets:
        counts["media_assets"] = len(assets)
    return root, found, rows, assets, sorted(keys), counts, running


def preview_data(result):
    root, found, rows, assets, keys, counts, running = result
    return {
        "name": getattr(root, "name", getattr(root, "title", "Artifact")),
        "counts": counts,
        "files": len(keys),
        "bytes": sum(a.size for a in assets),
        "running_jobs": running,
        "note": "Deletes local dependent productions, lyrics, media, model-input records and jobs. Shared assets remain. Published YouTube videos are not removed from YouTube.",
    }


@router.get("/artifacts/{kind}/{identifier}/deletion-preview")
def preview(kind: str, identifier: uuid.UUID, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    return preview_data(graph(db, access, kind, identifier))


class Confirm(BaseModel):
    confirm_name: str = Field(min_length=1, max_length=160)


@router.delete("/artifacts/{kind}/{identifier}")
def remove(kind: str, identifier: uuid.UUID, data: Confirm, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    result = graph(db, access, kind, identifier)
    root, found, rows, assets, keys, counts, running = result
    if data.confirm_name != preview_data(result)["name"]:
        raise HTTPException(422, "Type the exact artifact name to confirm deletion")
    from musicstudio.music import budget
    from musicstudio.music_jobs import stop_unfinished

    reserved_release = 0
    for name in [
        "creative_plans",
        "lyrics_generation_requests",
        "music_generation_requests",
        "media_generation_requests",
        "identity_image_plans",
        "song_videos",
    ]:
        for r in rows.get(name, []):
            cp = r.get("checkpoint") or {}
            reserved_release += int(cp.get("reserved_remaining") or cp.get("remaining") or 0)
    if reserved_release > 0:
        funds = budget(db, access.workspace_id)
        funds.reserved_microusd = max(0, funds.reserved_microusd - reserved_release)

    for job in db.scalars(select(Job).where(Job.id.in_(found[Job.__tablename__])).with_for_update()):
        if job.status in {"queued", "running"}:
            stop_unfinished(db, job, "Artifact deleted by workspace administrator")
    # Acquire locks on all dependent rows before the final preview and mutation.
    for table in Base.metadata.sorted_tables:
        if found[table.name]:
            db.execute(select(table.c.id).where(table.c.id.in_(found[table.name])).with_for_update()).all()
    batch = ArtifactDeletion(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        payload={"kind": kind, "root_id": str(identifier), "counts": counts, "keys": keys},
    )
    db.add(batch)
    db.flush()
    db.execute(text("SET LOCAL musicstudio.authorized_purge='on'"))
    for table in reversed(Base.metadata.sorted_tables):
        if found[table.name]:
            db.execute(delete(table).where(table.c.id.in_(found[table.name])))
    for asset in assets:
        db.execute(delete(Asset).where(Asset.id == asset.id))
    audit(db, access, "artifact.deleted", identifier)
    batch_id = batch.id
    db.commit()
    cleanup(batch_id)
    db.expire_all()
    return view(db.get(ArtifactDeletion, batch_id))


def cleanup(identifier):
    with Session(engine()) as db:
        row = db.scalar(select(ArtifactDeletion).where(ArtifactDeletion.id == identifier).with_for_update())
        if not row or row.status == "succeeded":
            return
        try:
            adapter = storage()
            for key in row.payload["keys"]:
                validate_key(key)
                if not key.startswith(f"workspaces/{row.workspace_id}/"):
                    raise ValueError("Media key is outside the workspace")
                if isinstance(adapter, LocalStorage):
                    adapter.path(key).unlink(missing_ok=True)
                elif isinstance(adapter, AzureBlobStorage):
                    from azure.core.exceptions import ResourceNotFoundError

                    try:
                        adapter.container.get_blob_client(key).delete_blob()
                    except ResourceNotFoundError:
                        pass
                else:
                    raise ValueError("Storage adapter does not support deletion")
            row.status = "succeeded"
            row.error = None
        except Exception:
            row.status = "pending"
            row.error = "Records removed; media cleanup is pending. Retry cleanup."
        db.commit()


@router.get("/artifact-deletions")
def deletions(db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    return [
        view(r)
        for r in db.scalars(
            select(ArtifactDeletion)
            .where(ArtifactDeletion.workspace_id == access.workspace_id)
            .order_by(ArtifactDeletion.created_at.desc())
            .limit(50)
        )
    ]


@router.post("/artifact-deletions/{identifier}/retry")
def retry(identifier: uuid.UUID, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    scoped(db, ArtifactDeletion, identifier, access)
    cleanup(identifier)
    db.expire_all()
    return view(db.get(ArtifactDeletion, identifier))


class AlbumInput(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    performer_id: uuid.UUID | None = None


@router.get("/albums")
def albums(db: DB, access: Tenant):
    return [
        view(r)
        for r in db.scalars(
            select(Album).where(Album.workspace_id == access.workspace_id).order_by(Album.created_at.desc())
        )
    ]


@router.post("/albums", status_code=201)
def create_album(data: AlbumInput, db: DB, access: Tenant):
    access.require()
    if data.performer_id:
        scoped(db, Performer, data.performer_id, access)
    row = Album(**data.model_dump(), workspace_id=access.workspace_id, created_by_user_id=access.user_id)
    db.add(row)
    db.commit()
    return view(row)


@router.put("/albums/{album_id}/songs/{song_id}")
def assign_song(album_id: uuid.UUID, song_id: uuid.UUID, db: DB, access: Tenant):
    access.require()
    album = scoped(db, Album, album_id, access, True)
    song = scoped(db, Song, song_id, access, True)
    if album.performer_id and song.performer_id != album.performer_id:
        raise HTTPException(409, "Choose a song by this album artist, or use a compilation album")
    song.album_id = album.id
    db.commit()
    return view(song)
