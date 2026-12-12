"""Workspace-scoped identities, production planning and continuity review."""

import base64
import binascii
import io
import uuid
import warnings
from dataclasses import asdict
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import delete, func, select

from musicstudio.creative_context import artist_context, visual_direction
from musicstudio.formats import FORMATS, formats
from musicstudio.models import (
    Asset,
    AuditLog,
    CharacterReference,
    ContinuityReport,
    IdentityImagePlan,
    IdentityVersion,
    LookBible,
    Performer,
    PerformerMember,
    Production,
)
from musicstudio.prompts import compose
from musicstudio.security import ADMIN_ROLES, DB, Tenant
from musicstudio.storage import checksum, storage

router = APIRouter(prefix="/api/v1")
APPROVERS = ADMIN_ROLES | {"reviewer"}


class StrictInput(BaseModel):
    model_config = ConfigDict(extra="forbid")


class MemberEdit(StrictInput):
    name: str = Field(min_length=1, max_length=160)
    role: str = Field(min_length=1, max_length=100)
    gender: Literal["unspecified", "female", "male", "non_binary"] = "unspecified"
    age: int | None = Field(default=None, ge=18, le=90)
    performance_mode: Literal["vocal", "instrumental", "both", "character"] = "vocal"
    instruments: list[str] = Field(default_factory=list, max_length=30)

    @field_validator("name", "role")
    @classmethod
    def nonblank(cls, value):
        if not value.strip():
            raise ValueError("Cannot be blank")
        return value.strip()


class ReferenceInput(StrictInput):
    member_id: uuid.UUID
    view: Literal[
        "master_portrait", "front", "profile", "three_quarter", "full_body", "instrument", "neutral"
    ] = "master_portrait"
    image_base64: str = Field(min_length=1, max_length=1400000)
    permission_evidence: str = Field(min_length=5, max_length=2000)

    @field_validator("permission_evidence")
    @classmethod
    def evidence(cls, value):
        if len(value.strip()) < 5:
            raise ValueError("Provide ownership or permission evidence")
        return value.strip()


class MemberLook(StrictInput):
    member_id: uuid.UUID
    costume: str = Field(min_length=1, max_length=1000)
    hairstyle: str = Field(default="Preserve approved identity styling", max_length=300)
    makeup: str = Field(default="Natural stage-appropriate makeup", max_length=300)


class LookInput(StrictInput):
    environment: str = Field(min_length=1, max_length=2000)
    lighting: str = Field(min_length=1, max_length=1000)
    palette: list[str] = Field(min_length=1, max_length=10)
    camera: str = Field(min_length=1, max_length=1000)
    member_looks: list[MemberLook] = Field(min_length=0, max_length=200)

    @field_validator("environment", "lighting", "camera")
    @classmethod
    def nonblank_fields(cls, v):
        if not v.strip():
            raise ValueError("Look fields cannot be blank")
        return v.strip()

    @field_validator("palette")
    @classmethod
    def color_names(cls, values):
        if any(not v.strip() or len(v) > 100 for v in values):
            raise ValueError("Use short, nonblank color names")
        return [v.strip() for v in values]


class ProductionInput(StrictInput):
    performer_id: uuid.UUID | None = None
    identity_version_id: uuid.UUID | None = None
    song_id: uuid.UUID | None = None
    title: str = Field(min_length=1, max_length=160)
    format_key: str = Field(max_length=60)
    creative_mode: Literal["automatic", "proposal", "manual"] = "proposal"
    instructions: str = Field(default="", max_length=8000)
    manual_look: LookInput | None = None

    @field_validator("title")
    @classmethod
    def title_not_blank(cls, v):
        if not v.strip():
            raise ValueError("Title cannot be blank")
        return v.strip()


class ObservedMember(StrictInput):
    member_id: uuid.UUID
    role: str = Field(max_length=100)
    instruments: list[str] = Field(default_factory=list, max_length=30)
    costume: str = Field(max_length=1000)
    reference_asset_id: uuid.UUID
    identity_confidence: float | None = Field(default=None, ge=0, le=1)


class Observation(StrictInput):
    look_bible_id: uuid.UUID
    identity_version_id: uuid.UUID | None = None
    environment: str = Field(max_length=2000)
    members: list[ObservedMember] = Field(max_length=200)


def scoped(db, model, identifier, access, lock=False):
    query = select(model).where(model.id == identifier, model.workspace_id == access.workspace_id)
    row = db.scalar(query.with_for_update() if lock else query)
    if not row:
        raise HTTPException(404, "Record not found in this workspace")
    return row


def audit(db, access, action, identifier):
    db.add(
        AuditLog(
            action=action,
            entity_id=identifier,
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
        )
    )


def identity_view(db, row):
    refs = db.scalars(
        select(CharacterReference)
        .where(CharacterReference.identity_version_id == row.id)
        .order_by(CharacterReference.created_at, CharacterReference.id)
    ).all()
    return {
        "id": row.id,
        "performer_id": row.performer_id,
        "version": row.version,
        "status": row.status,
        "members": row.members,
        "approved_at": row.approved_at,
        "approved_by": row.approved_by_user_id,
        "references": [
            {
                "id": r.id,
                "member_id": r.member_id,
                "asset_id": r.asset_id,
                "view": r.view,
                "permission_evidence": r.permission_evidence,
            }
            for r in refs
        ],
    }


def production_view(row):
    return {
        key: getattr(row, key)
        for key in (
            "id",
            "title",
            "performer_id",
            "identity_version_id",
            "song_version_id",
            "song_id",
            "format_key",
            "creative_mode",
            "instructions",
            "created_at",
        )
    }


def look_view(row):
    return {
        "id": row.id,
        "production_id": row.production_id,
        "version": row.version,
        "status": row.status,
        "content": row.content,
        "approved_at": row.approved_at,
        "approved_by": row.approved_by_user_id,
    }


@router.get("/performers/{performer_id}")
def performer_get(performer_id: uuid.UUID, db: DB, access: Tenant):
    from musicstudio.schemas import MemberView, PerformerView

    p = scoped(db, Performer, performer_id, access)
    view = PerformerView.model_validate(p)
    view.members = [
        MemberView.model_validate(m)
        for m in db.scalars(
            select(PerformerMember).where(PerformerMember.performer_id == p.id).order_by(PerformerMember.id)
        ).all()
    ]
    return view


@router.patch("/performers/{performer_id}/members/{member_id}")
def member_edit(performer_id: uuid.UUID, member_id: uuid.UUID, data: MemberEdit, db: DB, access: Tenant):
    access.require()
    scoped(db, Performer, performer_id, access, True)
    if db.scalar(
        select(IdentityImagePlan.id).where(
            IdentityImagePlan.performer_id == performer_id,
            IdentityImagePlan.status.in_(["approved", "running"]),
        )
    ):
        raise HTTPException(
            409, "Member details are locked while approved identity images are being generated"
        )
    if db.scalar(
        select(IdentityVersion.id)
        .where(IdentityVersion.performer_id == performer_id, IdentityVersion.status == "approved")
        .limit(1)
    ):
        raise HTTPException(
            409, "Approved membership and roles are locked; create a separate performer for a changed lineup"
        )
    member = db.scalar(
        select(PerformerMember).where(
            PerformerMember.id == member_id, PerformerMember.performer_id == performer_id
        )
    )
    if not member:
        raise HTTPException(404, "Member not found")
    for key, value in data.model_dump().items():
        setattr(member, key, value)
    audit(db, access, "member.identity_edited", member.id)
    db.commit()
    return {"id": member.id, **data.model_dump()}


@router.post("/performers/{performer_id}/identities", status_code=201)
def identity_create(performer_id: uuid.UUID, db: DB, access: Tenant):
    access.require()
    scoped(db, Performer, performer_id, access, True)
    members = db.scalars(
        select(PerformerMember)
        .where(PerformerMember.performer_id == performer_id)
        .order_by(PerformerMember.id)
    ).all()
    if not members:
        raise HTTPException(409, "Add performer members before creating an identity")
    number = (
        db.scalar(
            select(func.max(IdentityVersion.version)).where(IdentityVersion.performer_id == performer_id)
        )
        or 0
    ) + 1
    row = IdentityVersion(
        performer_id=performer_id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        version=number,
        members=[
            {
                "member_id": str(m.id),
                "name": m.name,
                "role": m.role,
                "gender": m.gender,
                "age": m.age,
                "performance_mode": m.performance_mode,
                "instruments": m.instruments,
            }
            for m in members
        ],
    )
    db.add(row)
    db.flush()
    audit(db, access, "identity.created", row.id)
    db.commit()
    return identity_view(db, row)


@router.delete("/identities/{identity_id}")
def identity_delete(identity_id: uuid.UUID, db: DB, access: Tenant):
    access.require()
    row = scoped(db, IdentityVersion, identity_id, access, True)
    if row.status != "draft":
        raise HTTPException(
            409, "Only draft identity versions can be deleted; approved identities are immutable"
        )
    if db.scalar(
        select(IdentityImagePlan.id).where(
            IdentityImagePlan.identity_id == row.id,
            IdentityImagePlan.status.in_(["approved", "running"]),
        )
    ):
        raise HTTPException(409, "Cannot delete a draft identity while its image generation is running")
    if db.scalar(select(Production.id).where(Production.identity_version_id == row.id).limit(1)):
        raise HTTPException(409, "This draft identity is referenced by a production")
    plans = db.scalars(
        select(IdentityImagePlan).where(IdentityImagePlan.identity_id == row.id)
    ).all()
    if plans:
        from musicstudio.music import budget

        funds = budget(db, access.workspace_id)
        for plan in plans:
            remaining = int((plan.checkpoint or {}).get("reserved_remaining") or 0)
            if remaining > 0:
                funds.reserved_microusd = max(0, funds.reserved_microusd - remaining)
            db.delete(plan)
    db.execute(delete(CharacterReference).where(CharacterReference.identity_version_id == row.id))
    db.delete(row)
    audit(db, access, "identity.draft_deleted", identity_id)
    db.commit()
    return {"deleted": str(identity_id)}


@router.get("/performers/{performer_id}/identities")
def identities(
    performer_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0), approved_only: bool = False
):
    scoped(db, Performer, performer_id, access)
    rows = db.scalars(
        select(IdentityVersion)
        .where(
            IdentityVersion.performer_id == performer_id,
            IdentityVersion.workspace_id == access.workspace_id,
            IdentityVersion.status == "approved" if approved_only else True,
        )
        .order_by(IdentityVersion.version.desc())
        .offset(offset)
        .limit(24)
    ).all()
    return [identity_view(db, row) for row in rows]


def canonical_image(encoded):
    from PIL import Image, UnidentifiedImageError

    try:
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > 1024 * 1024:
            raise ValueError("Reference upload limit is 1 MiB")
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as im:
                if im.width > 4096 or im.height > 4096 or im.width * im.height > 16000000:
                    raise ValueError("Reference must be at most 4096 pixels per edge and 16 megapixels")
                if getattr(im, "n_frames", 1) != 1:
                    raise ValueError("Animated images are not accepted")
                im.verify()
            with Image.open(io.BytesIO(raw), formats=["PNG", "JPEG", "WEBP"]) as im:
                im.load()
                out = io.BytesIO()
                im.convert("RGB").save(out, format="PNG")
        result = out.getvalue()
        if len(result) > 8 * 1024 * 1024:
            raise ValueError("Decoded reference exceeds storage limit")
        return result
    except (
        binascii.Error,
        ValueError,
        OSError,
        UnidentifiedImageError,
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
    ) as error:
        raise HTTPException(422, "Invalid reference image: " + str(error)) from error


@router.post("/identities/{identity_id}/references", status_code=201)
def reference_upload(identity_id: uuid.UUID, data: ReferenceInput, db: DB, access: Tenant):
    access.require()
    row = scoped(db, IdentityVersion, identity_id, access, True)
    if row.status != "draft":
        raise HTTPException(409, "Approved identities are immutable")
    if str(data.member_id) not in {m["member_id"] for m in row.members}:
        raise HTTPException(422, "Member is not part of this identity snapshot")
    if db.scalar(
        select(CharacterReference.id).where(
            CharacterReference.identity_version_id == row.id,
            CharacterReference.member_id == data.member_id,
            CharacterReference.view == data.view,
        )
    ):
        raise HTTPException(409, "Reference view already exists; create a new identity version to replace it")
    payload = canonical_image(data.image_base64)
    identifier = uuid.uuid4()
    key = f"workspaces/{access.workspace_id}/references/{identifier}.png"
    digest = storage().put(key, payload)
    asset = Asset(
        id=identifier,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        logical_key=key,
        checksum=digest,
        size=len(payload),
        media_type="image/png",
        source="user-reference",
    )
    db.add(asset)
    db.flush()
    ref = CharacterReference(
        identity_version_id=row.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        member_id=data.member_id,
        asset_id=asset.id,
        view=data.view,
        permission_evidence=data.permission_evidence,
    )
    db.add(ref)
    db.flush()
    audit(db, access, "reference.uploaded", ref.id)
    db.commit()
    return identity_view(db, row)


@router.get("/references/{reference_id}/preview")
def reference_preview(reference_id: uuid.UUID, db: DB, access: Tenant):
    ref = scoped(db, CharacterReference, reference_id, access)
    asset = scoped(db, Asset, ref.asset_id, access)
    try:
        payload = storage().get(asset.logical_key)
    except FileNotFoundError:
        raise HTTPException(404, "Reference bytes are missing") from None
    if checksum(payload) != asset.checksum:
        raise HTTPException(409, "Reference integrity check failed")
    from PIL import Image

    with Image.open(io.BytesIO(payload)) as im:
        im.thumbnail((384, 384))
        out = io.BytesIO()
        im.save(out, format="PNG")
    return Response(out.getvalue(), media_type="image/png", headers={"Cache-Control": "private, no-store"})


@router.post("/identities/{identity_id}/approve")
def identity_approve(identity_id: uuid.UUID, db: DB, access: Tenant):
    access.require(APPROVERS)
    initial = scoped(db, IdentityVersion, identity_id, access)
    scoped(db, Performer, initial.performer_id, access, True)
    row = scoped(db, IdentityVersion, identity_id, access, True)
    if row.status == "approved":
        return identity_view(db, row)
    refs = db.scalars(
        select(CharacterReference).where(CharacterReference.identity_version_id == row.id)
    ).all()
    masters = {str(r.member_id) for r in refs if r.view == "master_portrait"}
    if masters != {m["member_id"] for m in row.members}:
        raise HTTPException(409, "Every member needs a permitted master portrait before identity approval")
    current = db.scalars(
        select(PerformerMember).where(PerformerMember.performer_id == row.performer_id)
    ).all()
    live = {str(m.id): (m.name, m.role, m.instruments) for m in current}
    if any(live.get(m["member_id"]) != (m["name"], m["role"], m["instruments"]) for m in row.members) or len(
        current
    ) != len(row.members):
        raise HTTPException(409, "Member details changed after snapshot; create a new identity version")
    for ref in refs:
        asset = scoped(db, Asset, ref.asset_id, access)
        try:
            valid = checksum(storage().get(asset.logical_key)) == asset.checksum
        except FileNotFoundError:
            valid = False
        if not valid:
            raise HTTPException(409, "Reference missing or corrupt; approval blocked")
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    scoped(db, Performer, row.performer_id, access).status = "identity_approved"
    audit(db, access, "identity.approved", row.id)
    db.commit()
    return identity_view(db, row)


@router.get("/productions/formats")
def format_list(access: Tenant):
    return formats()


def build_look(db, production, identity, manual=None):
    spec = FORMATS[production.format_key]
    refs = (
        db.scalars(
            select(CharacterReference).where(CharacterReference.identity_version_id == identity.id)
        ).all()
        if identity
        else []
    )
    masters = {str(r.member_id): str(r.asset_id) for r in refs if r.view == "master_portrait"}
    context = artist_context(db, production)
    content = {
        "cultural_context": context,
        "visual_direction": visual_direction(context, production.id),
        "concept": production.title,
        "identity_version_id": str(identity.id) if identity else None,
        "format": asdict(spec),
        "environment": spec.environment,
        "lighting": spec.lighting,
        "palette": {
            "unplugged_concert": ["cream", "amber", "natural wood"],
            "festival_concert": ["sunset gold", "saffron", "deep teal"],
        }.get(production.format_key, ["warm gold", "charcoal", "natural timber"]),
        "camera": spec.camera,
        "lens_preferences": "35mm ensemble, 85mm expressive close-ups; suggestions only",
        "background_direction": "Original environment; no third-party logos or copied stage designs",
        "members": [
            {
                **m,
                "reference_asset_id": masters[m["member_id"]],
                "costume": spec.costume,
                "hairstyle": "Preserve approved identity styling",
                "makeup": "Natural stage-appropriate makeup",
                "position": f"Position {i + 1}",
            }
            for i, m in enumerate(identity.members if identity else [])
        ],
        "continuity_rules": [
            "Lock identity version and member IDs",
            "Keep roles and instruments consistent",
            "Match approved costumes and stage within this production",
        ],
        "instructions": compose(production.instructions),
        "budget": {
            "planning_provider_cost": 0,
            "currency": "USD",
            "media_estimate": None,
            "status": "Not estimated; paid operations require separate approval",
        },
        "approvals": {"cost": False, "rights": False, "publication": False},
        "reference_assets": [str(r.asset_id) for r in refs],
        "limitations": [
            "Rule-based local planning; creative text is preserved for review, not semantically interpreted by AI",
            "Visual identity, lip-sync and instrument motion require human review",
        ],
    }
    if manual:
        overrides = manual.model_dump(mode="json")
        looks = overrides.pop("member_looks")
        by_id = {m["member_id"]: m for m in looks}
        if len(by_id) != len(looks) or set(by_id) != {
            m["member_id"] for m in (identity.members if identity else [])
        }:
            raise HTTPException(422, "Manual looks must cover each locked member exactly once")
        content.update(overrides)
        content["members"] = [{**m, **by_id[m["member_id"]]} for m in content["members"]]
    return content


def new_look(db, p, identity, access, manual=None):
    version = (db.scalar(select(func.max(LookBible.version)).where(LookBible.production_id == p.id)) or 0) + 1
    content = build_look(db, p, identity, manual)
    auto = p.creative_mode == "automatic" and not p.instructions
    row = LookBible(
        production_id=p.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        version=version,
        content=content,
        status="approved" if auto else "draft",
        approved_at=datetime.now(timezone.utc) if auto else None,
        approved_by_user_id=access.user_id if auto else None,
    )
    db.add(row)
    db.flush()
    audit(db, access, "look.auto_approved" if auto else "look.created", row.id)
    return row


@router.post("/productions", status_code=201)
def production_create(data: ProductionInput, db: DB, access: Tenant):
    access.require()
    performer = scoped(db, Performer, data.performer_id, access) if data.performer_id else None
    identity = (
        scoped(db, IdentityVersion, data.identity_version_id, access) if data.identity_version_id else None
    )
    if data.format_key not in {"music_video_still", "music_video_motion", "cinematic_music_video"} and (
        not performer or not identity
    ):
        raise HTTPException(409, "This performance format requires an approved artist identity")
    if identity and (not performer or identity.performer_id != performer.id or identity.status != "approved"):
        raise HTTPException(409, "Select this performer’s approved identity version")
    if data.song_id:
        from musicstudio.models import Song

        scoped(db, Song, data.song_id, access)
    if data.format_key not in FORMATS:
        raise HTTPException(422, "Unknown production format")
    if data.creative_mode == "manual" and not data.manual_look:
        raise HTTPException(422, "Manual mode requires a complete manual look")
    if compose(data.instructions)["conflicts"]:
        raise HTTPException(409, "Instructions conflict with locked identity or approvals; revise them")
    p = Production(
        **data.model_dump(exclude={"manual_look"}),
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
    )
    db.add(p)
    db.flush()
    look = new_look(db, p, identity, access, data.manual_look)
    audit(db, access, "production.created", p.id)
    db.commit()
    return {**production_view(p), "look_bible": look_view(look)}


@router.get("/productions")
def productions(db: DB, access: Tenant, offset: int = Query(0, ge=0), limit: int = Query(24, ge=1, le=100)):
    query = select(Production).where(Production.workspace_id == access.workspace_id)
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    return {
        "items": [
            production_view(p)
            for p in db.scalars(
                query.order_by(Production.created_at.desc(), Production.id).offset(offset).limit(limit)
            ).all()
        ],
        "total": total,
        "offset": offset,
        "limit": limit,
    }


@router.get("/productions/{production_id}")
def production_get(production_id: uuid.UUID, db: DB, access: Tenant):
    p = scoped(db, Production, production_id, access)
    return {
        **production_view(p),
        "performer_name": scoped(db, Performer, p.performer_id, access).name
        if p.performer_id
        else "Standalone production",
    }


@router.get("/productions/{production_id}/looks")
def looks(production_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Production, production_id, access)
    return [
        look_view(row)
        for row in db.scalars(
            select(LookBible)
            .where(LookBible.production_id == production_id, LookBible.workspace_id == access.workspace_id)
            .order_by(LookBible.version.desc())
            .offset(offset)
            .limit(24)
        ).all()
    ]


@router.post("/productions/{production_id}/looks", status_code=201)
def look_generate(production_id: uuid.UUID, db: DB, access: Tenant, data: LookInput | None = None):
    access.require()
    p = scoped(db, Production, production_id, access, True)
    if p.creative_mode == "manual" and data is None:
        raise HTTPException(422, "Provide manual look fields")
    row = new_look(
        db,
        p,
        scoped(db, IdentityVersion, p.identity_version_id, access) if p.identity_version_id else None,
        access,
        data,
    )
    db.commit()
    return look_view(row)


@router.post("/looks/{look_id}/approve")
def look_approve(look_id: uuid.UUID, db: DB, access: Tenant):
    access.require(APPROVERS)
    row = scoped(db, LookBible, look_id, access, True)
    if row.status == "approved":
        return look_view(row)
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    audit(db, access, "look.approved", row.id)
    db.commit()
    return look_view(row)


@router.post("/productions/{production_id}/continuity", status_code=201)
def continuity(production_id: uuid.UUID, data: Observation, db: DB, access: Tenant):
    access.require(APPROVERS | {"producer"})
    p = scoped(db, Production, production_id, access)
    look = scoped(db, LookBible, data.look_bible_id, access)
    if look.production_id != p.id or look.status != "approved":
        raise HTTPException(409, "Continuity requires this production’s approved Look Bible")
    findings = []

    def issue(code, message, member=None):
        findings.append(
            {
                "code": code,
                "severity": "error",
                "message": message,
                "member_id": member,
                "confidence": 1.0,
                "correction": "Match the locked identity and approved Look Bible",
            }
        )

    if data.identity_version_id != p.identity_version_id:
        issue("identity_version", "Identity version differs from the production lock")
    if data.environment != look.content["environment"]:
        issue("stage", "Stage or environment differs from the approved look")
    expected = {m["member_id"]: m for m in look.content["members"]}
    observed = {str(m.member_id): m for m in data.members}
    if len(observed) != len(data.members):
        issue("duplicate_member", "Duplicate member observations")
    if set(expected) != set(observed):
        issue("membership", "Member lineup differs from the locked identity")
    for key, m in observed.items():
        if key not in expected:
            continue
        e = expected[key]
        for code, valid in [
            ("role", m.role == e["role"]),
            ("instrument", sorted(m.instruments) == sorted(e["instruments"])),
            ("costume", m.costume == e["costume"]),
            ("reference", str(m.reference_asset_id) == e["reference_asset_id"]),
        ]:
            if not valid:
                issue(code, f"{code.title()} differs from the approved plan", key)
        if m.identity_confidence is None or m.identity_confidence < 0.9:
            findings.append(
                {
                    "code": "identity_uncertain",
                    "severity": "review",
                    "member_id": key,
                    "confidence": m.identity_confidence,
                    "message": "Human identity review required; no visual similarity model ran",
                    "correction": "Review the approved reference against the actual footage",
                }
            )
    findings.append(
        {
            "code": "visual_review_required",
            "severity": "review",
            "confidence": None,
            "message": "This is a metadata comparison of supplied observations, not automated image or video analysis",
            "correction": "Review actual faces, costumes, instruments and stage footage",
        }
    )
    status = "failed" if any(f["severity"] == "error" for f in findings) else "needs_review"
    row = ContinuityReport(
        production_id=p.id,
        look_bible_id=look.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        status=status,
        findings=findings,
        observed=data.model_dump(mode="json"),
    )
    db.add(row)
    db.flush()
    audit(db, access, "continuity.checked", row.id)
    db.commit()
    return {"id": row.id, "status": status, "findings": findings, "metadata_matches": status != "failed"}


@router.get("/productions/{production_id}/continuity")
def continuity_history(production_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Production, production_id, access)
    rows = db.scalars(
        select(ContinuityReport)
        .where(
            ContinuityReport.production_id == production_id,
            ContinuityReport.workspace_id == access.workspace_id,
        )
        .order_by(ContinuityReport.created_at.desc())
        .offset(offset)
        .limit(24)
    ).all()
    return [
        {
            "id": r.id,
            "status": r.status,
            "findings": r.findings,
            "observed": r.observed,
            "created_at": r.created_at,
        }
        for r in rows
    ]
