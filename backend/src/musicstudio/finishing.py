"""Workspace-scoped final rendering and quality review API."""

import json
import uuid
from datetime import datetime, timezone

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from sqlalchemy import func, select

from musicstudio.editing import Recipe
from musicstudio.finishing_contracts import FinalReview, FinishSettings, preflight
from musicstudio.media import file_response, new_job, playback_access, validate_sources
from musicstudio.models import Asset, EditVersion, FinalExport, Job, Production
from musicstudio.music import view
from musicstudio.production import APPROVERS, audit, scoped
from musicstudio.security import DB, Current, Tenant

router = APIRouter(prefix="/api/v1")


def export_view(row):
    result = view(row)
    result.pop("checkpoint", None)
    return result


@router.post("/edits/{edit_id}/finishing/preflight")
def check(edit_id: uuid.UUID, data: FinishSettings, db: DB, access: Tenant):
    edit = scoped(db, EditVersion, edit_id, access)
    p = scoped(db, Production, edit.production_id, access)
    recipe = Recipe.model_validate(edit.content)
    clips = validate_sources(db, access, p.id, recipe, approved=True)
    report = preflight(recipe, clips, data, p)
    if edit.status != "approved":
        report["findings"].append(
            {
                "code": "edit_not_approved",
                "severity": "error",
                "message": "Approve this edit before final rendering.",
            }
        )
    return report


@router.post("/edits/{edit_id}/exports", status_code=201)
def create(edit_id: uuid.UUID, data: FinishSettings, db: DB, access: Tenant):
    access.require()
    edit = scoped(db, EditVersion, edit_id, access)
    p = scoped(db, Production, edit.production_id, access, True)
    if edit.status != "approved":
        raise HTTPException(409, "Final rendering requires an approved edit version")
    recipe = Recipe.model_validate(edit.content)
    clips = validate_sources(db, access, p.id, recipe, approved=True)
    report = preflight(recipe, clips, data, p)
    if any(f["severity"] == "error" for f in report["findings"]):
        raise HTTPException(422, report)
    active = db.scalar(
        select(FinalExport).where(
            FinalExport.production_id == p.id, FinalExport.status.in_(["queued", "rendering"])
        )
    )
    if active:
        raise HTTPException(409, "A final render is already active for this production")
    version = (
        db.scalar(select(func.max(FinalExport.version)).where(FinalExport.production_id == p.id)) or 0
    ) + 1
    row = FinalExport(
        production_id=p.id,
        edit_id=edit.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        version=version,
        settings=data.model_dump(mode="json"),
        report={"preflight": report},
        checkpoint={"stage": "render", "chunks": []},
    )
    db.add(row)
    db.flush()
    job = new_job(db, access, "final_render", {"export_id": str(row.id)}, row.id)
    job.queue = "render"
    audit(db, access, "finishing.queued", row.id)
    db.commit()
    return export_view(row)


@router.get("/productions/{production_id}/exports")
def history(production_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Production, production_id, access)
    return [
        export_view(row)
        for row in db.scalars(
            select(FinalExport)
            .where(
                FinalExport.production_id == production_id, FinalExport.workspace_id == access.workspace_id
            )
            .order_by(FinalExport.version.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.get("/exports/{export_id}")
def detail(export_id: uuid.UUID, db: DB, access: Tenant):
    return export_view(scoped(db, FinalExport, export_id, access))


@router.post("/exports/{export_id}/approve")
def approve(export_id: uuid.UUID, data: FinalReview, db: DB, access: Tenant):
    access.require(APPROVERS)
    row = scoped(db, FinalExport, export_id, access, True)
    if row.status == "approved":
        return export_view(row)
    if (
        row.status != "needs_review"
        or not row.video_asset_id
        or not row.audio_asset_id
        or not row.report_asset_id
    ):
        raise HTTPException(409, "Wait for completed deliverables and quality checks")
    if row.report.get("technical_status") != "passed":
        raise HTTPException(
            409, "Technical quality gates failed; fix the edit or mastering settings and create a new version"
        )
    for asset_id in [row.video_asset_id, row.audio_asset_id, row.report_asset_id]:
        scoped(db, Asset, asset_id, access)
    row.review = data.model_dump(mode="json")
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    audit(db, access, "finishing.approved", row.id)
    db.commit()
    return export_view(row)


@router.post("/exports/{export_id}/cancel")
def cancel(export_id: uuid.UUID, db: DB, access: Tenant):
    access.require()
    row = scoped(db, FinalExport, export_id, access, True)
    if row.status not in {"queued", "rendering"}:
        raise HTTPException(409, "Only an active render can be cancelled")
    row.status = "cancelled"
    job = scoped(db, Job, row.id, access, True)
    job.status = "cancelled"
    job.lease_until = None
    audit(db, access, "finishing.cancelled", row.id)
    db.commit()
    return export_view(row)


@router.post("/exports/{export_id}/resume")
def resume(export_id: uuid.UUID, db: DB, access: Tenant):
    access.require()
    row = scoped(db, FinalExport, export_id, access, True)
    job = scoped(db, Job, row.id, access, True)
    if row.status != "failed" or job.status not in {"failed", "queued"}:
        raise HTTPException(409, "Only a stopped failed render can resume")
    scoped(db, Production, row.production_id, access, True)
    another = db.scalar(
        select(FinalExport).where(
            FinalExport.production_id == row.production_id,
            FinalExport.id != row.id,
            FinalExport.status.in_(["queued", "rendering"]),
        )
    )
    if another:
        raise HTTPException(409, "Another final render is active for this production")
    row.status = "queued"
    row.error = None
    job.status = "queued"
    job.attempts = 0
    job.error = None
    job.next_dispatch_at = datetime.now(timezone.utc)
    audit(db, access, "finishing.resumed", row.id)
    db.commit()
    return export_view(row)


@router.get("/exports/{export_id}/report")
def report(export_id: uuid.UUID, db: DB, access: Tenant):
    row = scoped(db, FinalExport, export_id, access)
    return Response(
        json.dumps(
            {**export_view(row), "report_kind": "final-quality-report"},
            default=str,
            ensure_ascii=False,
            indent=2,
        ),
        media_type="application/json",
        headers={
            "Content-Disposition": f'attachment; filename="quality-v{row.version}.json"',
            "Cache-Control": "private, no-store",
        },
    )


@router.get("/exports/{export_id}/file")
def download(
    export_id: uuid.UUID,
    db: DB,
    current: Current,
    workspace_id: uuid.UUID,
    kind: str = "video",
    inline: bool = False,
):
    access = playback_access(db, current, workspace_id)
    row = scoped(db, FinalExport, export_id, access)
    key = {"video": row.video_asset_id, "audio": row.audio_asset_id, "qc": row.report_asset_id}.get(kind)
    if not key:
        raise HTTPException(404, "Deliverable is not available")
    return file_response(
        scoped(db, Asset, key, access),
        "video/mp4" if kind == "video" else "audio/wav" if kind == "audio" else "application/json",
        download=not inline,
        integrity_cache=True,
    )
