"""Cost proposals and approvals for the independently routed music provider."""

import uuid
from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import Field
from sqlalchemy import select

from musicstudio.cinematic_music import ComposerStyle, cinematic_direction, music_style_text
from musicstudio.models import CreativePlan, Job, LyricsDocument, LyricsVersion, MusicGeneration, Song
from musicstudio.music import Input, PaidApproval, Reconcile, budget, view
from musicstudio.music_providers import validate_request
from musicstudio.production import audit, scoped
from musicstudio.providers import music_configuration
from musicstudio.security import ADMIN_ROLES, DB, Tenant
from musicstudio.storage import checksum

router = APIRouter(prefix="/api/v1")


class MusicInput(Input):
    composer_style: ComposerStyle | Literal["inherit"] = "inherit"
    prompt: str = Field(default="", max_length=4000)
    style: str = Field(default="", max_length=1000)
    duration_seconds: int = Field(default=180, ge=3, le=600)
    instrumental: bool = False
    lyrics_version_id: uuid.UUID | None = None
    license_evidence: str = Field(min_length=5, max_length=4000)
    voice_notes: str = Field(default="", max_length=4000)


@router.post("/songs/{song_id}/generation-requests", status_code=201)
def propose(
    song_id: uuid.UUID,
    data: MusicInput,
    db: DB,
    access: Tenant,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=100)],
):
    access.require()
    song = scoped(db, Song, song_id, access, True)
    try:
        role, _, snapshot, fingerprint = music_configuration()
    except (ValueError, RuntimeError) as error:
        raise HTTPException(503, str(error)) from None
    if data.instrumental and data.lyrics_version_id:
        raise HTTPException(422, "Instrumental generation does not accept a lyrics version; clear that field")
    creative = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if creative and "duration_seconds" not in data.model_fields_set:
        data = data.model_copy(update={"duration_seconds": creative.selection["target_duration_seconds"]})
    resolved_prompt = data.prompt.strip() or (
        creative.effective.get("music_brief", "") if creative else song.music_brief
    )
    if len(resolved_prompt) < 5:
        raise HTTPException(422, "Create a selection-driven brief or supply a music brief")
    selected_lyrics_id = data.lyrics_version_id
    if not data.instrumental and not selected_lyrics_id and creative:
        selected_lyrics_id = db.scalar(
            select(LyricsVersion.id)
            .where(
                LyricsVersion.document_id == creative.lyrics_document_id,
                LyricsVersion.status == "approved",
                LyricsVersion.workspace_id == access.workspace_id,
            )
            .order_by(LyricsVersion.version.desc())
        )
    text = ""
    lyrics_brief = {}
    production_brief = ""
    if not data.instrumental:
        if not selected_lyrics_id:
            raise HTTPException(422, "Choose approved lyrics for vocal generation")
        lyrics = scoped(db, LyricsVersion, selected_lyrics_id, access)
        doc = scoped(db, LyricsDocument, lyrics.document_id, access)
        if lyrics.status != "approved" or (doc.performer_id and doc.performer_id != song.performer_id):
            raise HTTPException(409, "Choose approved lyrics for this performer")
        text = "\n\n".join(f"[{s['label']}]\n{s['text']}" for s in lyrics.content["sections"])
        lyrics_brief = doc.brief
        production_brief = lyrics.content.get("production_brief", "")
    selected_style = (
        lyrics_brief.get("composer_style", "auto")
        if data.composer_style == "inherit"
        else data.composer_style
    )
    direction = cinematic_direction(song.language, selected_style)
    payload = {
        **data.model_dump(mode="json"),
        "title": song.title,
        "lyrics": text,
        "cinematic_direction": direction,
        "cinematic_style": music_style_text(
            direction, compact=role.platform == "musicapi" and role.model in {"sonic-v4", "sonic-v3-5"}
        ),
        "lyrics_production_brief": production_brief,
        "song_music_brief": song.music_brief,
    }
    payload.update(
        prompt=resolved_prompt, lyrics_version_id=str(selected_lyrics_id) if selected_lyrics_id else None
    )
    if creative:
        payload["effective_music_brief"] = resolved_prompt
    try:
        validate_request(role.platform, role.model, payload)
    except ValueError as error:
        raise HTTPException(422, str(error)) from None
    key = checksum((str(access.workspace_id) + ":music:" + idempotency_key).encode())
    existing = db.scalar(select(MusicGeneration).where(MusicGeneration.idempotency_key == key))
    if existing:
        if existing.song_id != song.id or existing.payload != payload:
            raise HTTPException(409, "Idempotency key used for another music request")
        return view(existing)
    estimate = int(
        (
            (
                Decimal(snapshot["usd_per_generation"])
                + Decimal(snapshot["usd_per_second"]) * data.duration_seconds
            )
            * 1000000
        ).to_integral_value(rounding=ROUND_CEILING)
    )
    row = MusicGeneration(
        song_id=song.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        idempotency_key=key,
        provider=snapshot,
        fingerprint=fingerprint,
        payload=payload,
        estimate_microusd=estimate,
    )
    db.add(row)
    db.flush()
    audit(db, access, "music.generation_proposed", row.id)
    db.commit()
    return view(row)


@router.get("/songs/{song_id}/generation-requests")
def history(song_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Song, song_id, access)
    return [
        view(r)
        for r in db.scalars(
            select(MusicGeneration)
            .where(MusicGeneration.song_id == song_id, MusicGeneration.workspace_id == access.workspace_id)
            .order_by(MusicGeneration.created_at.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.post("/music-generation/{request_id}/approve")
def approve(request_id: uuid.UUID, data: PaidApproval, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, MusicGeneration, request_id, access, True)
    if row.status != "proposed":
        return view(row)
    try:
        _, _, _, fingerprint = music_configuration()
    except (ValueError, RuntimeError) as error:
        raise HTTPException(503, str(error)) from None
    if row.fingerprint != fingerprint:
        raise HTTPException(409, "Music provider configuration changed; create a new proposal")
    funds = budget(db, access.workspace_id)
    if funds.spent_microusd + funds.reserved_microusd + row.estimate_microusd > funds.limit_microusd:
        raise HTTPException(409, "Insufficient workspace budget")
    funds.reserved_microusd += row.estimate_microusd
    row.status = "approved"
    row.approved_by_user_id = access.user_id
    db.add(
        Job(
            id=row.id,
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
            idempotency_key=checksum(("music-job:" + str(row.id)).encode()),
            kind="music_generate",
            queue="generation",
            payload={"request_id": str(row.id)},
        )
    )
    audit(db, access, "music.generation_approved", row.id)
    db.commit()
    return view(row)


@router.post("/music-generation/{request_id}/resume")
def resume(request_id: uuid.UUID, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, MusicGeneration, request_id, access, True)
    job = scoped(db, Job, request_id, access, True)
    if (
        not row.provider_job_id
        or row.provider["platform"] != "musicapi"
        or row.status != "needs_reconciliation"
        or job.status == "running"
    ):
        raise HTTPException(
            409, "Only a stopped, known MusicAPI task can resume polling without resubmission"
        )
    from datetime import datetime, timezone

    row.status = "submitted"
    row.error = None
    job.status = "queued"
    job.attempts = 0
    job.next_dispatch_at = datetime.now(timezone.utc)
    db.commit()
    return view(row)


@router.post("/music-generation/{request_id}/reconcile")
def reconcile(request_id: uuid.UUID, data: Reconcile, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, MusicGeneration, request_id, access, True)
    job = scoped(db, Job, request_id, access, True)
    if row.status not in {"succeeded", "needs_reconciliation", "sent"} or job.status == "running":
        raise HTTPException(409, "Stop processing before reconciling billing")
    funds = budget(db, access.workspace_id)
    if row.status == "succeeded":
        funds.spent_microusd += data.actual_microusd - (
            row.actual_microusd if row.actual_microusd is not None else row.estimate_microusd
        )
    else:
        funds.reserved_microusd -= row.estimate_microusd
        funds.spent_microusd += data.actual_microusd
        row.status = "reconciled"
    row.actual_microusd = data.actual_microusd
    row.response_data = {**row.response_data, "billing_evidence": data.evidence}
    audit(db, access, "music.billing_reconciled", row.id)
    db.commit()
    return view(row)
