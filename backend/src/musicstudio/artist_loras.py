"""Character LoRA training on fal.ai (flux-lora-fast-training) for rock-solid face consistency."""

from __future__ import annotations

import base64
import io
import re
import uuid
import zipfile
from typing import Literal

import httpx
from fastapi import APIRouter, Body, HTTPException
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.media import new_job
from musicstudio.media_providers import poll_fal, submit_fal
from musicstudio.models import (
    Asset,
    CharacterReference,
    IdentityImagePlan,
    IdentityVersion,
    Job,
    Performer,
    PerformerLora,
)
from musicstudio.music import budget
from musicstudio.music_generation_jobs import JobPending
from musicstudio.music_jobs import TerminalJobError
from musicstudio.production import audit, scoped
from musicstudio.providers import provider_config
from musicstudio.security import ADMIN_ROLES, DB, Tenant, authorized_job
from musicstudio.storage import storage

router = APIRouter(prefix="/api/v1")

LORA_TRAINING_MICROUSD = 2_000_000  # ~$2.00 flat estimate for 1000-step LoRA training


class TrainLoraInput(BaseModel):
    base_model: Literal["z-image-turbo", "flux-dev"] = "z-image-turbo"


def _lora_view(row: PerformerLora) -> dict:
    return {
        "id": str(row.id),
        "performer_id": str(row.performer_id),
        "status": row.status,
        "base_model": getattr(row, "base_model", "flux-dev") or "flux-dev",
        "trigger_word": row.trigger_word,
        "lora_url": row.lora_url,
        "steps": row.steps,
        "image_count": row.image_count,
        "estimate_microusd": row.estimate_microusd,
        "actual_microusd": row.actual_microusd,
        "error": row.error,
        "created_at": row.created_at,
    }


def _collect_reference_asset_ids(db: Session, performer_id: uuid.UUID, workspace_id: uuid.UUID) -> list[uuid.UUID]:
    ids: list[uuid.UUID] = []
    for aid in db.scalars(
        select(CharacterReference.asset_id)
        .join(IdentityVersion, CharacterReference.identity_version_id == IdentityVersion.id)
        .where(
            IdentityVersion.performer_id == performer_id,
            IdentityVersion.workspace_id == workspace_id,
        )
        .order_by(
            (IdentityVersion.status == "approved").desc(),
            IdentityVersion.version.desc(),
            CharacterReference.created_at.desc(),
        )
    ).all():
        if aid and aid not in ids:
            ids.append(aid)
    if not ids:
        for aid in db.scalars(
            select(IdentityImagePlan.group_asset_id)
            .where(
                IdentityImagePlan.performer_id == performer_id,
                IdentityImagePlan.workspace_id == workspace_id,
                IdentityImagePlan.group_asset_id.is_not(None),
            )
            .order_by(IdentityImagePlan.created_at.desc())
        ).all():
            if aid and aid not in ids:
                ids.append(aid)
    return ids[:20]


@router.get("/performers/{performer_id}/loras")
def list_loras(performer_id: uuid.UUID, db: DB, access: Tenant):
    scoped(db, Performer, performer_id, access)
    rows = db.scalars(
        select(PerformerLora)
        .where(
            PerformerLora.performer_id == performer_id,
            PerformerLora.workspace_id == access.workspace_id,
        )
        .order_by(PerformerLora.created_at.desc())
        .limit(10)
    ).all()
    return [_lora_view(r) for r in rows]


@router.post("/performers/{performer_id}/loras/train", status_code=201)
def train_lora(performer_id: uuid.UUID, db: DB, access: Tenant, data: TrainLoraInput | None = Body(default=None)):
    access.require(ADMIN_ROLES)
    artist = scoped(db, Performer, performer_id, access, True)
    cfg = provider_config()
    fal_key = cfg.platforms["fal"].api_key.get_secret_value() if "fal" in cfg.platforms and cfg.platforms["fal"].api_key else ""
    if not fal_key:
        raise HTTPException(503, "Configure a fal.ai API key in providers.local.json before training a LoRA")

    running = db.scalar(
        select(PerformerLora.id).where(
            PerformerLora.performer_id == artist.id,
            PerformerLora.workspace_id == access.workspace_id,
            PerformerLora.status == "running",
        )
    )
    if running:
        raise HTTPException(409, "A LoRA training job is already running for this artist")

    ref_ids = _collect_reference_asset_ids(db, artist.id, access.workspace_id)
    if not ref_ids:
        raise HTTPException(409, "Generate or upload at least one portrait for this artist before training a LoRA")

    funds = budget(db, access.workspace_id)
    if funds.spent_microusd + funds.reserved_microusd + LORA_TRAINING_MICROUSD > funds.limit_microusd:
        raise HTTPException(409, "Insufficient workspace budget; increase the spending limit (needs $2.00)")
    funds.reserved_microusd += LORA_TRAINING_MICROUSD

    slug = re.sub(r"[^A-Za-z0-9]+", "", artist.name).upper()[:12] or "ARTIST"
    lora_id = uuid.uuid4()
    trigger_word = f"{slug}_{str(lora_id)[:6].upper()}"
    chosen_model = (data.base_model if data else "z-image-turbo")
    row = PerformerLora(
        id=lora_id,
        workspace_id=access.workspace_id,
        performer_id=artist.id,
        created_by_user_id=access.user_id,
        status="running",
        base_model=chosen_model,
        trigger_word=trigger_word,
        steps=1000,
        image_count=len(ref_ids),
        estimate_microusd=LORA_TRAINING_MICROUSD,
    )
    db.add(row)
    db.flush()
    new_job(
        db,
        access,
        "lora_train",
        {"lora_id": str(lora_id), "ref_asset_ids": [str(a) for a in ref_ids]},
        lora_id,
    )
    audit(db, access, "performer.lora_training_started", lora_id)
    db.commit()
    return _lora_view(row)


@router.delete("/loras/{lora_id}")
def delete_lora(lora_id: uuid.UUID, db: DB, access: Tenant):
    access.require()
    row = scoped(db, PerformerLora, lora_id, access, True)
    if row.status == "running" and row.estimate_microusd > 0:
        funds = budget(db, access.workspace_id)
        funds.reserved_microusd = max(0, funds.reserved_microusd - row.estimate_microusd)
    db.delete(row)
    audit(db, access, "performer.lora_deleted", lora_id)
    db.commit()
    return {"deleted": str(lora_id)}


def lora_train_job(identifier: uuid.UUID, attempt: int):
    with Session(engine()) as db:
        job = db.get(Job, identifier)
        row = db.scalar(select(PerformerLora).where(PerformerLora.id == identifier).with_for_update())
        if not row or row.status == "ready":
            return {"lora_id": str(identifier)}
        try:
            if not authorized_job(db, job):
                raise TerminalJobError("LoRA training permission revoked")
            cfg = provider_config()
            fal_key = cfg.platforms["fal"].api_key.get_secret_value() if "fal" in cfg.platforms and cfg.platforms["fal"].api_key else ""
            if not fal_key:
                raise TerminalJobError("fal.ai API key is not configured")

            is_zimage = (getattr(row, "base_model", "flux-dev") or "flux-dev") == "z-image-turbo"
            endpoint = "fal-ai/z-image-trainer" if is_zimage else "fal-ai/flux-lora-fast-training"
            task_id = row.fal_task
            if not task_id:
                ref_ids = (job.payload or {}).get("ref_asset_ids") or []
                buf = io.BytesIO()
                count = 0
                with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as zf:
                    for idx, aid in enumerate(ref_ids):
                        asset = db.get(Asset, uuid.UUID(aid))
                        if not asset or asset.workspace_id != row.workspace_id:
                            continue
                        raw = storage().get(asset.logical_key)
                        ext = "jpg" if "jpeg" in (asset.media_type or "") else "png"
                        zf.writestr(f"ref_{idx + 1:02d}.{ext}", raw)
                        count += 1
                if count == 0:
                    raise TerminalJobError("No valid reference images found for LoRA training")
                zip_uri = "data:application/zip;base64," + base64.b64encode(buf.getvalue()).decode()
                train_body = (
                    {
                        "images_data_url": zip_uri,
                        "trigger_word": row.trigger_word,
                        "steps": row.steps,
                    }
                    if is_zimage
                    else {
                        "images_data_url": zip_uri,
                        "trigger_word": row.trigger_word,
                        "steps": row.steps,
                        "is_style": False,
                        "create_masks": True,
                    }
                )
                task_id = submit_fal(fal_key, endpoint, train_body)
                row.fal_task = task_id
                db.commit()

            response = poll_fal(fal_key, endpoint, task_id)
            if response is None:
                raise JobPending("Training character LoRA on fal.ai (~2–4 minutes)...")

            lora_file = response.get("diffusers_lora_file") or {}
            config_file = response.get("config_file") or {}
            lora_url = lora_file.get("url") or ""
            if not lora_url:
                raise TerminalJobError("fal.ai training completed without a LoRA weights URL")

            row.lora_url = lora_url
            row.config_url = config_file.get("url") or ""
            row.status = "ready"
            row.error = None
            row.actual_microusd = row.estimate_microusd
            funds = budget(db, row.workspace_id)
            funds.reserved_microusd = max(0, funds.reserved_microusd - row.estimate_microusd)
            funds.spent_microusd += row.estimate_microusd
            db.commit()
            return {"lora_id": str(row.id), "lora_url": lora_url, "trigger_word": row.trigger_word}
        except JobPending:
            raise
        except Exception as e:
            db.rollback()
            row = db.scalar(select(PerformerLora).where(PerformerLora.id == identifier).with_for_update())
            if row and row.status != "ready":
                funds = budget(db, row.workspace_id)
                funds.reserved_microusd = max(0, funds.reserved_microusd - row.estimate_microusd)
                row.actual_microusd = 0
                row.status = "failed"
                row.error = (
                    f"fal.ai rejected LoRA training (HTTP {e.response.status_code})"
                    if isinstance(e, httpx.HTTPStatusError)
                    else str(e)[:400]
                )
                db.commit()
            raise TerminalJobError(str(e)[:400]) from None

