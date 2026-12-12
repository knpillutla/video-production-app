"""Structured instruction composition; untrusted text cannot alter authorization state."""

import re
import uuid

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from musicstudio.models import CreativeInstruction, Performer, PromptPreset
from musicstudio.security import DB, Tenant

router = APIRouter(prefix="/api/v1")


class InstructionInput(BaseModel):
    content: str = Field(default="", max_length=8000)


class PresetInput(InstructionInput):
    name: str = Field(min_length=1, max_length=160)
    category: str = Field(default="artist", min_length=1, max_length=50)


def compose(content: str):
    conflicts = []
    if re.search(
        r"(?:bypass|skip|disable).{0,30}(?:approval|rights|security|payment)|(?:replace|change).{0,20}(?:locked|approved).{0,20}identity",
        content,
        re.I,
    ):
        conflicts.append(
            "Instructions may conflict with a locked identity or approval constraint. Revise before generation."
        )
    return {
        "layers": [
            {
                "priority": 1,
                "source": "security",
                "text": "Enforce workspace permissions and approvals in backend services.",
            },
            {
                "priority": 2,
                "source": "provider",
                "text": "Only documented capabilities; no paid provider enabled.",
            },
            {
                "priority": 3,
                "source": "approved_identity",
                "text": "Preserve the specific approved identity version.",
            },
            {"priority": 4, "source": "continuity", "text": "Preserve approved production constraints."},
            {
                "priority": 5,
                "source": "production_format",
                "text": "Format rules are applied by the future production workflow.",
            },
            {"priority": 6, "source": "user", "text": content, "trusted": False},
            {
                "priority": 7,
                "source": "defaults",
                "text": "Use automatic direction when additional instructions are empty.",
            },
        ],
        "conflicts": conflicts,
        "can_generate": False,
        "interpretation": "Structured preview only; no semantic AI interpretation has run.",
    }


@router.post("/creative-instructions/preview")
def preview(data: InstructionInput, access: Tenant):
    return compose(data.content)


@router.get("/prompt-presets")
def presets(db: DB, access: Tenant, offset: int = 0):
    rows = db.scalars(
        select(PromptPreset)
        .where(PromptPreset.workspace_id == access.workspace_id)
        .order_by(PromptPreset.created_at.desc())
        .offset(max(0, offset))
        .limit(24)
    ).all()
    return [{"id": str(p.id), "name": p.name, "category": p.category, "content": p.content} for p in rows]


@router.post("/prompt-presets", status_code=201)
def preset_create(data: PresetInput, db: DB, access: Tenant):
    access.require()
    if not data.name.strip():
        raise HTTPException(422, "Preset name cannot be blank")
    row = PromptPreset(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        name=data.name.strip(),
        category=data.category,
        content=data.content,
    )
    db.add(row)
    db.commit()
    return {"id": str(row.id), "name": row.name, "content": row.content}


def performer_for(db, access, performer_id, lock=False):
    query = select(Performer).where(
        Performer.id == performer_id, Performer.workspace_id == access.workspace_id
    )
    performer = db.scalar(query.with_for_update() if lock else query)
    if not performer:
        raise HTTPException(404, "Performer not found")
    return performer


@router.post("/performers/{performer_id}/creative-instructions", status_code=201)
def instruction_save(performer_id: uuid.UUID, data: InstructionInput, db: DB, access: Tenant):
    access.require()
    performer_for(db, access, performer_id, True)
    version = (
        db.scalar(
            select(func.max(CreativeInstruction.version)).where(
                CreativeInstruction.performer_id == performer_id
            )
        )
        or 0
    ) + 1
    row = CreativeInstruction(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        performer_id=performer_id,
        instruction_text=data.content,
        version=version,
    )
    db.add(row)
    db.commit()
    return {"id": str(row.id), "version": version, "preview": compose(row.instruction_text)}


@router.get("/performers/{performer_id}/creative-instructions")
def instruction_history(performer_id: uuid.UUID, db: DB, access: Tenant, offset: int = 0):
    performer_for(db, access, performer_id)
    rows = db.scalars(
        select(CreativeInstruction)
        .where(
            CreativeInstruction.performer_id == performer_id,
            CreativeInstruction.workspace_id == access.workspace_id,
        )
        .order_by(CreativeInstruction.version.desc())
        .offset(max(0, offset))
        .limit(24)
    ).all()
    return [
        {
            "id": str(row.id),
            "version": row.version,
            "content": row.instruction_text,
            "created_at": row.created_at,
        }
        for row in rows
    ]
