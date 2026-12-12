"""Shared scene locations and automatic LoRA / portrait-backed on-screen cast."""

import math
import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import Field, model_validator
from sqlalchemy import select

from musicstudio.models import (
    Asset,
    CharacterReference,
    IdentityImagePlan,
    IdentityVersion,
    Performer,
    PerformerLora,
    PerformerMember,
)
from musicstudio.music import Input
from musicstudio.production import scoped
from musicstudio.song_video_vfx import VFXOptions


class Location(Input):
    background: str = Field(default="Scenic landscape", min_length=1, max_length=120)
    country: str = Field(default="", max_length=100)
    region: str = Field(default="", max_length=120)
    city: str = Field(default="", max_length=100)
    details: str = Field(default="", max_length=1000)


class CastChoice(Input):
    performer_id: uuid.UUID | None = None
    identity_version_id: uuid.UUID | None = None
    member_id: uuid.UUID | None = None
    wardrobe: str = Field(
        default="", max_length=1000
    )

    @model_validator(mode="after")
    def has_artist(self):
        if not self.performer_id and not self.identity_version_id:
            raise ValueError("Select an artist for each requested cast role")
        return self


class SceneOptions(VFXOptions):
    video_type: Literal["still", "motion_cinematic", "motion_visualizer"] = "still"
    scene_locations: list[Location] = Field(default_factory=lambda: [Location()], min_length=1, max_length=12)
    cast_mode: Literal["scenery", "male_solo", "female_solo", "duet"] = "scenery"
    male_artist: CastChoice | None = None
    female_artist: CastChoice | None = None
    shot_seconds: Literal[5] = 5
    motion_concurrency: int = Field(default=4, ge=1, le=4)
    replacement_allowance_percent: int = Field(default=20, ge=0, le=50)

    @model_validator(mode="after")
    def cast_matches_mode(self):
        expected = {
            "scenery": (False, False),
            "male_solo": (True, False),
            "female_solo": (False, True),
            "duet": (True, True),
        }[self.cast_mode]
        if (bool(self.male_artist), bool(self.female_artist)) != expected:
            raise ValueError(
                "Select artist(s) for the requested cast arrangement, or choose scenery only"
            )
        if self.male_artist and self.female_artist:
            m_key = (
                self.male_artist.performer_id or self.male_artist.identity_version_id,
                self.male_artist.member_id,
            )
            f_key = (
                self.female_artist.performer_id or self.female_artist.identity_version_id,
                self.female_artist.member_id,
            )
            if m_key == f_key:
                raise ValueError("Choose different artists for the two on-screen roles")
        return self


def _resolve_lora(db, performer_id: uuid.UUID, workspace_id: uuid.UUID):
    return db.scalar(
        select(PerformerLora)
        .where(
            PerformerLora.performer_id == performer_id,
            PerformerLora.workspace_id == workspace_id,
            PerformerLora.status == "ready",
            PerformerLora.lora_url != "",
        )
        .order_by(PerformerLora.created_at.desc())
        .limit(1)
    )


def cast_snapshot(db, options, access):
    cast = []
    for role in ["male_artist", "female_artist"]:
        choice = getattr(options, role)
        if not choice:
            continue

        selected_asset_ids: list[str] = []
        identity_id_str: str | None = None
        member_id_str: str | None = None
        performer_id: uuid.UUID | None = choice.performer_id
        name = ""
        gender = "male" if role == "male_artist" else "female"
        age = 27 if gender == "male" else 25
        culture = ""

        if choice.identity_version_id and choice.member_id:
            identity = scoped(db, IdentityVersion, choice.identity_version_id, access)
            if choice.performer_id and choice.performer_id != identity.performer_id:
                raise HTTPException(409, "Selected identity belongs to a different artist")
            performer_id = identity.performer_id
            member = next((m for m in identity.members if m["member_id"] == str(choice.member_id)), None)
            if identity.status != "approved" or not member:
                raise HTTPException(409, "Choose a member from an approved identity version")
            refs = list(
                db.scalars(
                    select(CharacterReference)
                    .where(
                        CharacterReference.identity_version_id == identity.id,
                        CharacterReference.member_id == choice.member_id,
                        CharacterReference.workspace_id == access.workspace_id,
                    )
                    .order_by(CharacterReference.created_at)
                )
            )
            master = next((r for r in refs if r.view == "master_portrait"), None)
            if not master:
                raise HTTPException(409, "Approve a master portrait for each selected on-screen artist")
            picked = [master] + [r for r in refs if r.id != master.id][:1]
            for reference in picked:
                scoped(db, Asset, reference.asset_id, access)
            selected_asset_ids = [str(r.asset_id) for r in picked]
            identity_id_str = str(identity.id)
            member_id_str = str(choice.member_id)
            name = member["name"]
            artist = db.get(Performer, performer_id)
            if artist:
                culture = artist.culture or ""
        else:
            artist = scoped(db, Performer, choice.performer_id, access)
            performer_id = artist.id
            name = artist.name
            culture = artist.culture or ""
            pm = db.scalar(
                select(PerformerMember)
                .where(PerformerMember.performer_id == artist.id)
                .order_by(PerformerMember.id)
                .limit(1)
            )
            if pm:
                member_id_str = str(pm.id)
                if pm.gender in {"male", "female"}:
                    gender = pm.gender
                if pm.age:
                    age = pm.age
            # Prefer latest approved identity portrait, then any identity portrait, then auto-generated portrait
            ref_row = db.scalar(
                select(CharacterReference)
                .join(IdentityVersion, CharacterReference.identity_version_id == IdentityVersion.id)
                .where(
                    IdentityVersion.performer_id == artist.id,
                    IdentityVersion.workspace_id == access.workspace_id,
                )
                .order_by(
                    (IdentityVersion.status == "approved").desc(),
                    (CharacterReference.view == "master_portrait").desc(),
                    IdentityVersion.version.desc(),
                    CharacterReference.created_at.desc(),
                )
                .limit(1)
            )
            if ref_row:
                scoped(db, Asset, ref_row.asset_id, access)
                selected_asset_ids = [str(ref_row.asset_id)]
                identity_id_str = str(ref_row.identity_version_id)
            else:
                plan_asset = db.scalar(
                    select(IdentityImagePlan.group_asset_id)
                    .where(
                        IdentityImagePlan.performer_id == artist.id,
                        IdentityImagePlan.workspace_id == access.workspace_id,
                        IdentityImagePlan.group_asset_id.is_not(None),
                    )
                    .order_by(IdentityImagePlan.created_at.desc())
                    .limit(1)
                )
                if plan_asset:
                    scoped(db, Asset, plan_asset, access)
                    selected_asset_ids = [str(plan_asset)]

        lora = _resolve_lora(db, performer_id, access.workspace_id) if performer_id else None
        if not selected_asset_ids and not lora:
            raise HTTPException(
                409,
                f"{name or 'Selected artist'} needs a saved portrait or trained Character LoRA first",
            )

        ref_start = 1 + sum(len(c["reference_asset_ids"]) for c in cast)
        cast.append(
            {
                "role": role,
                "reference_input_numbers": list(range(ref_start, ref_start + len(selected_asset_ids))),
                "name": name,
                "gender": gender,
                "age": age,
                "culture": culture,
                "member_id": member_id_str,
                "identity_version_id": identity_id_str,
                "performer_id": str(performer_id) if performer_id else None,
                "reference_asset_ids": selected_asset_ids,
                "lora_url": lora.lora_url if lora else "",
                "lora_base_model": (getattr(lora, "base_model", "flux-dev") or "flux-dev") if lora else "",
                "trigger_word": lora.trigger_word if lora else "",
                "wardrobe": choice.wardrobe or "",
            }
        )
    return cast


def scene_timeline(duration, options):
    cinematic = options.video_type == "motion_cinematic"
    count = math.ceil(duration / options.shot_seconds) if cinematic else options.image_count
    if count > 180:
        raise HTTPException(422, "Motion supports songs up to 15 minutes, with at most 180 five-second shots")
    total_frames = math.ceil(duration * 24)
    cameras = [
        "Wide establishing view, slow forward dolly",
        "Medium two-shot or environmental portrait, gentle tracking",
        "Expressive close-up, restrained movement",
        "Wide lateral tracking view with natural foreground depth",
        "Over-the-shoulder or scenic detail, gentle focus shift",
        "Wide closing composition, slow pull back",
    ]
    result = []
    for i in range(count):
        start = i * options.shot_seconds * 24 if cinematic else round(i * total_frames / count)
        end = (
            min(total_frames, (i + 1) * options.shot_seconds * 24)
            if cinematic
            else round((i + 1) * total_frames / count)
        )
        location = options.scene_locations[i % len(options.scene_locations)].model_dump()
        result.append(
            {
                "position": i,
                "start_seconds": start / 24,
                "duration_seconds": (end - start) / 24,
                "generation_seconds": options.shot_seconds,
                "location": location,
                "camera": cameras[i % len(cameras)],
                "motion_prompt": f"{cameras[i % len(cameras)]}. {location['background']}, {location['region']}, {location['city']}, {location['country']}. {location['details']} Natural cinematic motion, stable faces and wardrobe, no new people, no cuts inside this shot. Preserve the approved first-frame composition and cast. Original song audio is added separately.",
            }
        )
    return result
