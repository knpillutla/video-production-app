"""Paid visual generation proposals tied to approved production continuity."""

import json
import uuid
from datetime import datetime, timezone
from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import Field
from sqlalchemy import select

from musicstudio.creative_context import artist_context, visual_direction
from musicstudio.media import new_job
from musicstudio.models import (
    AudioAnalysis,
    CharacterReference,
    DirectionPlan,
    IdentityVersion,
    Job,
    LookBible,
    MediaClip,
    MediaGeneration,
    Production,
    Song,
    SongVersion,
)
from musicstudio.music import Input, Reconcile, budget, view
from musicstudio.production import audit, scoped
from musicstudio.providers import media_configuration
from musicstudio.security import ADMIN_ROLES, DB, Tenant
from musicstudio.storage import checksum

router = APIRouter(prefix="/api/v1")


class GenerateMedia(Input):
    role: Literal["image", "video", "lip_sync"]
    look_bible_id: uuid.UUID
    direction_id: uuid.UUID | None = None
    shot_number: int | None = Field(default=None, ge=1, le=1000)
    prompt: str = Field(min_length=5, max_length=6000)
    performance_style: Literal[
        "auto", "concert", "casual", "soulful", "romantic", "melody", "folk", "devotional", "energetic"
    ] = "auto"
    member_ids: list[uuid.UUID] = Field(default_factory=list, max_length=16)
    source_clip_id: uuid.UUID | None = None
    song_version_id: uuid.UUID | None = None
    singer_member_id: uuid.UUID | None = None
    audio_start: float = Field(default=0, ge=0, le=1800)
    video_start: float = Field(default=0, ge=0, le=1800)
    duration_seconds: Literal[5, 10] = 5
    license_evidence: str = Field(min_length=5, max_length=4000)


class MediaPaidApproval(Input):
    acknowledge_paid_operation: Literal[True]
    acknowledge_external_transfer: Literal[True]


def build_payload(db, p, data, access, platform, variation_key=None):
    look = scoped(db, LookBible, data.look_bible_id, access)
    if look.production_id != p.id or look.status != "approved":
        raise HTTPException(409, "Use this production’s approved Look Bible")
    identity = scoped(db, IdentityVersion, p.identity_version_id, access) if p.identity_version_id else None
    members = {m["member_id"]: m for m in identity.members} if identity else {}
    if (
        len(set(data.member_ids)) != len(data.member_ids)
        or not {str(m) for m in data.member_ids} <= members.keys()
    ):
        raise HTTPException(422, "Choose unique members from the locked identity")
    shot = None
    if data.direction_id:
        direction = scoped(db, DirectionPlan, data.direction_id, access)
        if (
            direction.production_id != p.id
            or direction.look_bible_id != look.id
            or direction.status != "approved"
        ):
            raise HTTPException(409, "Use an approved direction matching this Look Bible")
        shot = next((s for s in direction.content["shots"] if s["number"] == data.shot_number), None)
        if not shot or not {str(m) for m in data.member_ids} <= set(shot["member_ids"]):
            raise HTTPException(422, "Shot and cast must match the approved direction")
    elif data.shot_number:
        raise HTTPException(422, "Shot numbers require an approved direction plan")
    source = None
    if data.source_clip_id:
        source = scoped(db, MediaClip, data.source_clip_id, access)
        expected = "video" if data.role == "lip_sync" else "image"
        if source.production_id != p.id or source.status != "approved" or source.kind != expected:
            raise HTTPException(409, "Select approved source media of the correct type from this production")
        if not {str(m) for m in data.member_ids} <= set(source.details.get("member_ids", [])):
            raise HTTPException(422, "Requested cast differs from the source-media review")
    if data.role in {"video", "lip_sync"} and not source:
        raise HTTPException(422, "Video and lip-sync need an approved source clip")
    if source and source.details.get("look_bible_id") and source.details["look_bible_id"] != str(look.id):
        raise HTTPException(409, "Source media references another Look Bible version")
    if source and data.role == "video" and not data.member_ids and source.details.get("member_ids"):
        if len(source.details["member_ids"]) > 16:
            raise HTTPException(422, "Select at most sixteen source cast members")
        data = data.model_copy(
            update={"member_ids": [uuid.UUID(value) for value in source.details["member_ids"]]}
        )
    if (
        shot
        and source
        and data.role == "video"
        and not set(source.details.get("member_ids", [])) <= set(shot["member_ids"])
    ):
        raise HTTPException(422, "Source-image cast exceeds the approved shot cast")
    refs = []
    for member in data.member_ids:
        reference = db.scalar(
            select(CharacterReference).where(
                CharacterReference.identity_version_id == identity.id,
                CharacterReference.member_id == member,
                CharacterReference.view == "master_portrait",
            )
        )
        if not reference:
            raise HTTPException(409, "Approved character master reference is missing")
        refs.append(str(reference.asset_id))
    if (
        data.role == "image"
        and platform == "fal"
        and not source
        and len(refs) != 1
        and media_configuration("image")[0].model != "fal-ai/z-image/turbo"
    ):
        raise HTTPException(
            422, "This fal image adapter needs one member reference or an approved group image"
        )
    language = None
    if data.role == "lip_sync":
        if (
            not data.singer_member_id
            or str(data.singer_member_id) not in members
            or not source
            or str(data.singer_member_id) not in source.details.get("member_ids", [])
        ):
            raise HTTPException(422, "Identify the reviewed on-screen singer from the locked identity")
        if data.singer_member_id not in data.member_ids:
            raise HTTPException(422, "Include the singer in the requested cast")
        if not data.song_version_id:
            raise HTTPException(422, "Lip-sync requires a separate approved vocal track")
        vocal = scoped(db, SongVersion, data.song_version_id, access)
        song = scoped(db, Song, vocal.song_id, access)
        if vocal.status != "approved" or vocal.role != "vocal" or song.performer_id != p.performer_id:
            raise HTTPException(409, "Use an approved vocal track associated with this performer")
        analysis = db.scalar(
            select(AudioAnalysis)
            .where(AudioAnalysis.song_version_id == vocal.id)
            .order_by(AudioAnalysis.revision.desc())
            .limit(1)
        )
        if (
            not analysis
            or data.audio_start + data.duration_seconds > analysis.report["duration_seconds"] + 0.001
        ):
            raise HTTPException(422, "Vocal segment exceeds the analyzed track")
        if data.video_start + data.duration_seconds > source.details["report"]["duration_seconds"] + 0.001:
            raise HTTPException(422, "Video segment exceeds its source")
        language = song.language
    if source and data.role == "image" and len(refs) > 15:
        raise HTTPException(422, "At most sixteen total image references are supported")
    context = look.content.get("cultural_context") or artist_context(db, p)
    direction = visual_direction(
        {**context, "generation_instructions": data.prompt},
        variation_key or str(p.id),
        data.performance_style,
    )
    description = {
        "cultural_context": context,
        "song_performance_direction": direction,
        "approved_visual_direction": look.content.get("visual_direction"),
        "creative_brief": data.prompt,
        "shot": shot,
        "environment": look.content["environment"],
        "lighting": look.content["lighting"],
        "palette": look.content["palette"],
        "cast": [m for m in look.content["members"] if m["member_id"] in {str(i) for i in data.member_ids}],
        "rules": look.content["continuity_rules"],
        "instruction": "Original fictional production. Preserve approved identity, costume, instruments and stage. Never invent rights, billing approval or real-concert provenance.",
    }
    prompt = json.dumps(description, ensure_ascii=False)
    if len(prompt) > 20000:
        raise HTTPException(422, "Reduce the cast or shot brief to fit provider input limits")
    return {
        **data.model_dump(mode="json"),
        "identity_version_id": str(identity.id) if identity else None,
        "reference_asset_ids": refs,
        "provider_prompt": prompt,
        "language": language,
        "review_required": [
            "Human identity/costume/stage review",
            "Lip-sync and instrument realism are not guaranteed",
            "Source master audio must remain unchanged",
        ],
    }


@router.post("/productions/{production_id}/media/generation-requests", status_code=201)
def propose(
    production_id: uuid.UUID,
    data: GenerateMedia,
    db: DB,
    access: Tenant,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=100)],
):
    access.require()
    p = scoped(db, Production, production_id, access, True)
    try:
        route, _, snapshot, fingerprint = media_configuration(data.role)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(503, str(error)) from None
    variation_key = checksum((str(p.id) + ":" + idempotency_key).encode())
    payload = build_payload(db, p, data, access, route.platform, variation_key)
    key = checksum((str(access.workspace_id) + ":media:" + idempotency_key).encode())
    existing = db.scalar(select(MediaGeneration).where(MediaGeneration.idempotency_key == key))
    if existing:
        if existing.production_id != p.id or existing.payload != payload:
            raise HTTPException(409, "Idempotency key was already used for another request")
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
    row = MediaGeneration(
        production_id=p.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        role=data.role,
        idempotency_key=key,
        payload=payload,
        provider=snapshot,
        fingerprint=fingerprint,
        estimate_microusd=estimate,
    )
    db.add(row)
    db.flush()
    audit(db, access, "media.generation_proposed", row.id)
    db.commit()
    return view(row)


@router.get("/productions/{production_id}/media/generation-requests")
def history(production_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Production, production_id, access)
    return [
        view(r)
        for r in db.scalars(
            select(MediaGeneration)
            .where(
                MediaGeneration.production_id == production_id,
                MediaGeneration.workspace_id == access.workspace_id,
            )
            .order_by(MediaGeneration.created_at.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.post("/media-generation/{request_id}/approve")
def approve(request_id: uuid.UUID, data: MediaPaidApproval, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, MediaGeneration, request_id, access, True)
    if row.status != "proposed":
        return view(row)
    try:
        _, _, _, fingerprint = media_configuration(row.role)
    except (ValueError, RuntimeError) as error:
        raise HTTPException(503, str(error)) from None
    if fingerprint != row.fingerprint:
        raise HTTPException(409, "Provider/model/pricing changed; create a new proposal")
    funds = budget(db, access.workspace_id)
    if funds.spent_microusd + funds.reserved_microusd + row.estimate_microusd > funds.limit_microusd:
        raise HTTPException(409, "Insufficient workspace budget")
    funds.reserved_microusd += row.estimate_microusd
    row.status = "approved"
    row.approved_by_user_id = access.user_id
    new_job(db, access, "media_generate", {"request_id": str(row.id)}, row.id)
    audit(db, access, "media.generation_approved_external_transfer", row.id)
    db.commit()
    return view(row)


@router.post("/media-generation/{request_id}/resume")
def resume(request_id: uuid.UUID, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, MediaGeneration, request_id, access, True)
    job = scoped(db, Job, request_id, access, True)
    if (
        row.status != "needs_reconciliation"
        or row.provider["platform"] != "fal"
        or not row.provider_job_id
        or job.status == "running"
    ):
        raise HTTPException(409, "Only a stopped known fal task can resume polling")
    row.status = "submitted"
    row.response_data = {**row.response_data, "poll_started_at": datetime.now(timezone.utc).isoformat()}
    row.error = None
    job.status = "queued"
    job.attempts = 0
    db.commit()
    return view(row)


@router.post("/media-generation/{request_id}/reconcile")
def reconcile(request_id: uuid.UUID, data: Reconcile, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, MediaGeneration, request_id, access, True)
    job = scoped(db, Job, request_id, access, True)
    if row.status not in {"succeeded", "sent", "needs_reconciliation"} or job.status == "running":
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
    audit(db, access, "media.billing_reconciled", row.id)
    db.commit()
    return view(row)
