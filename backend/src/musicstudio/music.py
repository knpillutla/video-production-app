"""Workspace-scoped lyrics, approved audio and explicit paid-generation proposals."""

import json
import uuid
from datetime import datetime, timezone
from pathlib import Path
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query, Request
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert

from musicstudio.cinematic_music import COMPOSER_STYLES, cinematic_direction
from musicstudio.models import (
    Asset,
    AudioAnalysis,
    Job,
    LyricsDocument,
    LyricsGeneration,
    LyricsVersion,
    Performer,
    PerformerMember,
    Production,
    Song,
    SongVersion,
    WorkspaceBudget,
)
from musicstudio.production import APPROVERS, audit, scoped
from musicstudio.providers import lyrics_configuration, public_config
from musicstudio.security import ADMIN_ROLES, DB, Tenant
from musicstudio.songwriting import (
    LANGUAGES,
    MAX_OUTPUT,
    SYSTEM,
    TELUGU_PRESETS,
    DocumentInput,
    LyricsContent,
    LyricsInput,
    charge,
)
from musicstudio.storage import checksum, storage

router = APIRouter(prefix="/api/v1")
AUDIO_TYPES = {
    ".wav": "audio/wav",
    ".mp3": "audio/mpeg",
    ".flac": "audio/flac",
    ".ogg": "audio/ogg",
    ".m4a": "audio/mp4",
}
MAX_UPLOAD = 64 * 1024 * 1024


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class SongInput(Input):
    title: str = Field(min_length=1, max_length=160)
    language: str = Field(default="te", min_length=2, max_length=20, pattern=r"^[A-Za-z-]+$")
    performer_id: uuid.UUID | None = None
    music_brief: str = Field(default="", max_length=8000)


class ImportInput(Input):
    filename: str = Field(min_length=1, max_length=200)
    role: Literal["master", "vocal", "instrumental", "stem", "speech", "ambience", "applause"] = "master"
    license_evidence: str = Field(min_length=5, max_length=4000)
    source: str = Field(default="Manual licensed import", min_length=1, max_length=100)
    voice_notes: str = Field(default="", max_length=4000)
    lyrics_version_id: uuid.UUID | None = None


class Marker(Input):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    kind: Literal["section", "vocal", "instrumental", "lyric", "emotion", "peak"] = "section"
    label: str = Field(min_length=1, max_length=500)
    singer_member_id: uuid.UUID | None = None


class Correction(Input):
    tempo_bpm: float | None = Field(default=None, ge=30, le=240)
    beat_positions: list[float] = Field(default_factory=list, max_length=5000)
    markers: list[Marker] = Field(default_factory=list, max_length=2000)
    note: str = Field(min_length=5, max_length=2000)


class BudgetInput(Input):
    limit_microusd: int = Field(ge=0, le=10**12)


class PaidApproval(Input):
    acknowledge_paid_operation: Literal[True]


class GenerationInput(Input):
    instructions: str = Field(default="", max_length=8000)
    revise_version_id: uuid.UUID | None = None


class Reconcile(Input):
    actual_microusd: int = Field(ge=0, le=10**12)
    evidence: str = Field(min_length=10, max_length=4000)


def view(row):
    omitted = {"workspace_id", "created_by_user_id", "fingerprint", "prompt", "idempotency_key"}
    return {c.name: getattr(row, c.name) for c in row.__table__.columns if c.name not in omitted}


def paged(db, model, access, offset, q=""):
    query = select(model).where(model.workspace_id == access.workspace_id)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(model.title.ilike(f"%{escaped}%", escape="\\"))
    return {
        "items": [
            view(r)
            for r in db.scalars(query.order_by(model.created_at.desc(), model.id).offset(offset).limit(24))
        ],
        "total": db.scalar(select(func.count()).select_from(query.subquery())),
        "offset": offset,
        "limit": 24,
    }


def validate_singers(db, performer_id, content):
    allowed = (
        {
            str(m)
            for m in db.scalars(
                select(PerformerMember.id).where(PerformerMember.performer_id == performer_id)
            )
        }
        if performer_id
        else set()
    )
    if any(s.singer_member_id and str(s.singer_member_id) not in allowed for s in content.sections):
        raise HTTPException(422, "Singer must belong to the selected performer")


def new_lyrics(db, doc, content, provenance, user_id):
    validate_singers(db, doc.performer_id, content)
    number = (
        db.scalar(select(func.max(LyricsVersion.version)).where(LyricsVersion.document_id == doc.id)) or 0
    ) + 1
    row = LyricsVersion(
        document_id=doc.id,
        workspace_id=doc.workspace_id,
        created_by_user_id=user_id,
        version=number,
        content=content.model_dump(mode="json"),
        provenance=provenance,
    )
    db.add(row)
    db.flush()
    return row


@router.get("/lyrics/options")
def options(access: Tenant):
    return {"languages": LANGUAGES, "telugu_presets": TELUGU_PRESETS, "composer_styles": COMPOSER_STYLES}


@router.get("/providers")
def providers(access: Tenant):
    try:
        return public_config()
    except RuntimeError as error:
        raise HTTPException(503, str(error)) from None


@router.post("/lyrics", status_code=201)
def create_lyrics(data: DocumentInput, db: DB, access: Tenant):
    access.require()
    if data.performer_id:
        scoped(db, Performer, data.performer_id, access)
    row = LyricsDocument(
        **data.model_dump(mode="json", exclude={"performer_id"}),
        performer_id=data.performer_id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
    )
    db.add(row)
    db.flush()
    audit(db, access, "lyrics.created", row.id)
    db.commit()
    return view(row)


@router.get("/lyrics")
def list_lyrics(db: DB, access: Tenant, offset: int = Query(0, ge=0), q: str = Query("", max_length=160)):
    return paged(db, LyricsDocument, access, offset, q)


@router.get("/lyrics/{document_id}")
def lyrics_detail(document_id: uuid.UUID, db: DB, access: Tenant):
    return view(scoped(db, LyricsDocument, document_id, access))


@router.get("/lyrics/{document_id}/versions")
def lyrics_versions(document_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, LyricsDocument, document_id, access)
    return [
        view(r)
        for r in db.scalars(
            select(LyricsVersion)
            .where(
                LyricsVersion.document_id == document_id, LyricsVersion.workspace_id == access.workspace_id
            )
            .order_by(LyricsVersion.version.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.post("/lyrics/{document_id}/versions", status_code=201)
def add_lyrics(document_id: uuid.UUID, data: LyricsInput, db: DB, access: Tenant):
    access.require()
    doc = scoped(db, LyricsDocument, document_id, access, True)
    row = new_lyrics(
        db, doc, data.content, {"source": "manual", "note": data.provenance_note}, access.user_id
    )
    audit(db, access, "lyrics.version_created", row.id)
    db.commit()
    return view(row)


@router.post("/lyrics-versions/{version_id}/approve")
def approve_lyrics(version_id: uuid.UUID, db: DB, access: Tenant):
    access.require(APPROVERS)
    row = scoped(db, LyricsVersion, version_id, access, True)
    if row.status == "approved":
        return view(row)
    if not any(
        section["kind"] == "lyrics" and section["text"].strip() for section in row.content["sections"]
    ):
        raise HTTPException(409, "Add original lyric text before approving this version")
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    audit(db, access, "lyrics.approved", row.id)
    db.commit()
    return view(row)


@router.get("/lyrics-versions/{version_id}/export")
def export_lyrics(version_id: uuid.UUID, db: DB, access: Tenant):
    row = scoped(db, LyricsVersion, version_id, access)
    doc = scoped(db, LyricsDocument, row.document_id, access)
    names = (
        {
            str(m.id): m.name
            for m in db.scalars(
                select(PerformerMember).where(PerformerMember.performer_id == doc.performer_id)
            )
        }
        if doc.performer_id
        else {}
    )
    c = row.content
    parts = [doc.title, f"Language: {doc.language}", f"Lyrics version: {row.version} ({row.status})"]
    for s in c["sections"]:
        singer = names.get(s["singer_member_id"], "")
        parts += [f"[{s['label']} | {s['kind']}" + (f" | {singer}" if singer else "") + "]", s["text"]]
    parts += [
        "[Hook]",
        c["hook"],
        "[Production brief]",
        c["production_brief"],
        "[Transliteration]",
        c["transliteration"],
        "[Translation]",
        c["translation"],
    ]
    return Response(
        "\n\n".join(parts),
        media_type="text/plain",
        headers={"Content-Disposition": f'attachment; filename="lyrics-{row.id}.txt"'},
    )


def budget(db, workspace_id):
    db.execute(
        insert(WorkspaceBudget)
        .values(workspace_id=workspace_id, limit_microusd=0, spent_microusd=0, reserved_microusd=0)
        .on_conflict_do_nothing()
    )
    return db.scalar(
        select(WorkspaceBudget).where(WorkspaceBudget.workspace_id == workspace_id).with_for_update()
    )


@router.get("/budget")
def get_budget(db: DB, access: Tenant):
    from musicstudio.auto_reconcile import reconcile_workspace

    result = reconcile_workspace(db, access.workspace_id, include_balances=False)
    db.commit()
    return result["budget"]


@router.post("/budget/reconcile")
def auto_reconcile_budget(db: DB, access: Tenant):
    from musicstudio.auto_reconcile import reconcile_workspace

    result = reconcile_workspace(db, access.workspace_id, include_balances=True)
    db.commit()
    return result


@router.put("/budget")
def set_budget(data: BudgetInput, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = budget(db, access.workspace_id)
    if data.limit_microusd < row.spent_microusd + row.reserved_microusd:
        raise HTTPException(409, "Limit cannot be below spent plus reserved funds")
    row.limit_microusd = data.limit_microusd
    audit(db, access, "budget.updated", access.workspace_id)
    db.commit()
    return view(row)


@router.post("/lyrics/{document_id}/generation-requests", status_code=201)
def propose_generation(
    document_id: uuid.UUID,
    data: GenerationInput,
    db: DB,
    access: Tenant,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=100)],
):
    access.require()
    doc = scoped(db, LyricsDocument, document_id, access, True)
    try:
        role, _, snapshot, fingerprint = lyrics_configuration()
    except (ValueError, RuntimeError) as error:
        raise HTTPException(503, str(error)) from None
    previous = None
    if data.revise_version_id:
        old = scoped(db, LyricsVersion, data.revise_version_id, access)
        if old.document_id != doc.id:
            raise HTTPException(422, "Revision must belong to this lyrics document")
        previous = old.content
    members = (
        [
            {"member_id": str(m.id), "name": m.name, "role": m.role}
            for m in db.scalars(
                select(PerformerMember).where(PerformerMember.performer_id == doc.performer_id)
            )
        ]
        if doc.performer_id
        else []
    )
    prompt = json.dumps(
        {
            "title": doc.title,
            "language": doc.language,
            "brief": doc.brief,
            "cinematic_direction": cinematic_direction(doc.language, doc.brief.get("composer_style", "auto")),
            "members": members,
            "previous": previous,
            "instructions": data.instructions,
        },
        ensure_ascii=False,
    )
    if len(prompt.encode()) > 128000:
        raise HTTPException(422, "Generation context is too large; shorten the selected version")
    key = checksum((str(access.workspace_id) + ":lyrics:" + idempotency_key).encode())
    existing = db.scalar(select(LyricsGeneration).where(LyricsGeneration.idempotency_key == key))
    if existing:
        if existing.document_id != doc.id or existing.prompt != prompt:
            raise HTTPException(409, "Idempotency key was used for another request")
        return view(existing)
    # UTF-8 bytes conservatively bound text token counts; include schema and protocol overhead.
    tokens = len((prompt + SYSTEM + json.dumps(LyricsContent.model_json_schema())).encode()) + 8192
    estimate = charge(tokens, MAX_OUTPUT, snapshot)
    row = LyricsGeneration(
        document_id=doc.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        idempotency_key=key,
        provider=snapshot,
        fingerprint=fingerprint,
        prompt=prompt,
        estimate_microusd=estimate,
    )
    db.add(row)
    db.flush()
    audit(db, access, "lyrics.generation_proposed", row.id)
    db.commit()
    return view(row)


@router.get("/lyrics/{document_id}/generation-requests")
def generation_history(document_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, LyricsDocument, document_id, access)
    return [
        view(r)
        for r in db.scalars(
            select(LyricsGeneration)
            .where(
                LyricsGeneration.document_id == document_id,
                LyricsGeneration.workspace_id == access.workspace_id,
            )
            .order_by(LyricsGeneration.created_at.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.post("/lyrics-generation/{request_id}/approve")
def approve_generation(request_id: uuid.UUID, data: PaidApproval, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, LyricsGeneration, request_id, access, True)
    if row.status != "proposed":
        return view(row)
    try:
        _, _, _, fingerprint = lyrics_configuration()
    except (ValueError, RuntimeError) as error:
        raise HTTPException(503, str(error)) from None
    if fingerprint != row.fingerprint:
        raise HTTPException(409, "Provider configuration changed; create a new proposal")
    funds = budget(db, access.workspace_id)
    if funds.spent_microusd + funds.reserved_microusd + row.estimate_microusd > funds.limit_microusd:
        raise HTTPException(409, "Insufficient workspace budget; set a limit before approving")
    funds.reserved_microusd += row.estimate_microusd
    row.status = "approved"
    row.approved_by_user_id = access.user_id
    db.add(
        Job(
            id=row.id,
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
            idempotency_key=checksum(("lyrics-job:" + str(row.id)).encode()),
            kind="lyrics_generate",
            queue="generation",
            payload={"request_id": str(row.id)},
        )
    )
    audit(db, access, "lyrics.generation_approved", row.id)
    db.commit()
    return view(row)


@router.post("/lyrics-generation/{request_id}/reconcile")
def reconcile(request_id: uuid.UUID, data: Reconcile, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, LyricsGeneration, request_id, access, True)
    job = scoped(db, Job, row.id, access, True)
    if row.status not in {"sent", "needs_reconciliation"} or job.status == "running":
        raise HTTPException(409, "Only an uncertain, stopped request can be reconciled")
    funds = budget(db, access.workspace_id)
    funds.reserved_microusd -= row.estimate_microusd
    funds.spent_microusd += data.actual_microusd
    row.actual_microusd = data.actual_microusd
    row.status = "reconciled"
    row.response_data = {"reconciliation_evidence": data.evidence}
    audit(db, access, "lyrics.generation_reconciled", row.id)
    db.commit()
    return view(row)


@router.post("/songs", status_code=201)
def create_song(data: SongInput, db: DB, access: Tenant):
    access.require()
    if data.performer_id:
        scoped(db, Performer, data.performer_id, access)
    row = Song(**data.model_dump(), workspace_id=access.workspace_id, created_by_user_id=access.user_id)
    db.add(row)
    db.flush()
    audit(db, access, "song.created", row.id)
    db.commit()
    return view(row)


@router.get("/songs")
def list_songs(db: DB, access: Tenant, offset: int = Query(0, ge=0), q: str = Query("", max_length=160)):
    from musicstudio.models import SongVideo as _SV
    from musicstudio.song_workflow import workflow_data as _wf_data

    from musicstudio.models import CreativePlan as _CP, Job as _Job, MusicGeneration as _MG

    result = paged(db, Song, access, offset, q)
    for item in result["items"]:
        try:
            wf = _wf_data(item["id"], db, access)
            stages_list = wf.get("stages") or []
            active_stages = [s for s in stages_list if not s.get("skipped")]
            done_stages = sum(1 for s in active_stages if s.get("complete"))
            total_stages = len(active_stages) or len(stages_list) or 1
            item["production_minutes"] = wf.get("total_minutes")
            item["stages_completed"] = done_stages
            item["stages_total"] = total_stages
            item["progress_pct"] = round((done_stages / total_stages) * 100)

            # Determine live production status badge: running | queued | stopped | error | completed | idle
            sid = item["id"]
            rel_ids: list[uuid.UUID] = []
            cp_row = db.scalar(
                select(_CP).where(_CP.song_id == sid, _CP.workspace_id == access.workspace_id).order_by(_CP.created_at.desc())
            )
            if cp_row:
                rel_ids.append(cp_row.id)
            mg_row = db.scalar(
                select(_MG).where(_MG.song_id == sid, _MG.workspace_id == access.workspace_id).order_by(_MG.created_at.desc())
            )
            if mg_row:
                rel_ids.append(mg_row.id)
            sv_row = db.scalar(
                select(_SV).where(_SV.song_id == sid, _SV.workspace_id == access.workspace_id).order_by(_SV.created_at.desc())
            )
            if sv_row:
                rel_ids.append(sv_row.id)
            rel_jobs = list(db.scalars(select(_Job).where(_Job.id.in_(rel_ids)))) if rel_ids else []
            job_statuses = {j.status for j in rel_jobs}
            assemble_done = any(s.get("key") == "assemble" and s.get("complete") for s in stages_list)
            any_stage_running = any(
                str(st.get("status") or "") == "running"
                for s in stages_list
                for st in (s.get("pipeline_steps") or [])
            )
            any_stage_error = any(
                str(a.get("status") or "") in {"failed", "needs_reconciliation", "error"}
                for s in stages_list
                for a in (s.get("artifacts") or [])
            )
            stopped_by_user = (
                "cancelled" in job_statuses
                or any(
                    "stopped by user" in str(getattr(r, "error", "") or "").lower()
                    for r in (cp_row, mg_row, sv_row)
                    if r is not None
                )
            )
            if "running" in job_statuses or any_stage_running:
                p_status = "running"
            elif "queued" in job_statuses:
                p_status = "queued"
            elif stopped_by_user:
                p_status = "stopped"
            elif "failed" in job_statuses or any_stage_error:
                p_status = "error"
            elif assemble_done:
                p_status = "completed"
            elif done_stages > 0:
                p_status = "in_progress"
            else:
                p_status = "idle"
            item["production_status"] = p_status
        except Exception:
            item["production_minutes"] = None
            item["stages_completed"] = None
            item["stages_total"] = None
            item["progress_pct"] = None
            item["production_status"] = None
    return result


@router.get("/songs/{song_id}")
def song_detail(song_id: uuid.UUID, db: DB, access: Tenant):
    return view(scoped(db, Song, song_id, access))


@router.get("/songs/{song_id}/versions")
def song_versions(song_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Song, song_id, access)
    return [
        view(r)
        for r in db.scalars(
            select(SongVersion)
            .where(SongVersion.song_id == song_id, SongVersion.workspace_id == access.workspace_id)
            .order_by(SongVersion.version.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.post("/songs/{song_id}/imports", status_code=201)
def init_import(song_id: uuid.UUID, data: ImportInput, db: DB, access: Tenant):
    access.require()
    song = scoped(db, Song, song_id, access, True)
    if Path(data.filename).suffix.lower() not in AUDIO_TYPES:
        raise HTTPException(422, "Use WAV, MP3, FLAC, OGG or M4A")
    if data.lyrics_version_id:
        lyrics = scoped(db, LyricsVersion, data.lyrics_version_id, access)
        doc = scoped(db, LyricsDocument, lyrics.document_id, access)
        if lyrics.status != "approved" or (doc.performer_id and doc.performer_id != song.performer_id):
            raise HTTPException(409, "Select approved lyrics for this performer")
    version = (
        db.scalar(select(func.max(SongVersion.version)).where(SongVersion.song_id == song.id)) or 0
    ) + 1
    row = SongVersion(
        **data.model_dump(),
        song_id=song.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        version=version,
    )
    db.add(row)
    db.flush()
    audit(db, access, "song.import_initialized", row.id)
    db.commit()
    return view(row)


@router.put("/song-versions/{version_id}/audio", status_code=202)
async def upload_audio(version_id: uuid.UUID, request: Request, db: DB, access: Tenant):
    access.require()
    row = scoped(db, SongVersion, version_id, access, True)
    if row.status != "upload_pending":
        raise HTTPException(409, "This version already has an upload; create a new variant")
    payload = bytearray()
    async for chunk in request.stream():
        if len(payload) + len(chunk) > MAX_UPLOAD:
            raise HTTPException(413, "Audio upload limit is 64 MiB")
        payload.extend(chunk)
    if not payload:
        raise HTTPException(422, "Audio file is empty")
    extension = Path(row.filename).suffix.lower()
    identifier = uuid.uuid4()
    key = f"workspaces/{access.workspace_id}/audio/{row.id}{extension}"
    digest = storage().put(key, bytes(payload))
    asset = Asset(
        id=identifier,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        logical_key=key,
        checksum=digest,
        size=len(payload),
        media_type=AUDIO_TYPES[extension],
        source="licensed-audio-import",
    )
    db.add(asset)
    db.flush()
    row.asset_id = asset.id
    row.status = "processing"
    job = Job(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        idempotency_key=checksum(("audio:" + str(row.id)).encode()),
        kind="audio_analyze",
        queue="generation",
        payload={"version_id": str(row.id)},
    )
    db.add(job)
    db.flush()
    audit(db, access, "song.audio_uploaded", row.id)
    db.commit()
    return {"version": view(row), "job_id": job.id}


@router.get("/song-versions/{version_id}/analysis")
def analysis(version_id: uuid.UUID, db: DB, access: Tenant):
    scoped(db, SongVersion, version_id, access)
    return [
        view(r)
        for r in db.scalars(
            select(AudioAnalysis)
            .where(
                AudioAnalysis.song_version_id == version_id, AudioAnalysis.workspace_id == access.workspace_id
            )
            .order_by(AudioAnalysis.revision.desc())
            .limit(24)
        )
    ]


@router.post("/song-versions/{version_id}/analysis", status_code=201)
def correct_analysis(version_id: uuid.UUID, data: Correction, db: DB, access: Tenant):
    access.require()
    version = scoped(db, SongVersion, version_id, access, True)
    latest = db.scalar(
        select(AudioAnalysis)
        .where(AudioAnalysis.song_version_id == version.id)
        .order_by(AudioAnalysis.revision.desc())
        .limit(1)
    )
    if not latest:
        raise HTTPException(409, "Wait for audio analysis before correcting timing")
    duration = latest.report["duration_seconds"]
    song = scoped(db, Song, version.song_id, access)
    allowed = (
        set(db.scalars(select(PerformerMember.id).where(PerformerMember.performer_id == song.performer_id)))
        if song.performer_id
        else set()
    )
    if data.beat_positions != sorted(set(data.beat_positions)) or any(
        not 0 <= p < duration for p in data.beat_positions
    ):
        raise HTTPException(422, "Beat positions must be sorted, unique and inside the audio duration")
    for m in data.markers:
        if not m.start < m.end <= duration or (m.singer_member_id and m.singer_member_id not in allowed):
            raise HTTPException(422, "Marker timing or singer assignment is invalid")
    report = {
        **latest.report,
        **data.model_dump(mode="json", exclude={"note"}),
        "tempo_confidence": None,
        "timing_source": "manual",
        "correction_note": data.note,
        "corrected_by": str(access.user_id),
    }
    row = AudioAnalysis(
        song_version_id=version.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        revision=latest.revision + 1,
        report=report,
    )
    db.add(row)
    db.flush()
    audit(db, access, "audio.timing_corrected", row.id)
    db.commit()
    return view(row)


@router.post("/song-versions/{version_id}/approve")
def approve_audio(version_id: uuid.UUID, db: DB, access: Tenant):
    access.require(APPROVERS)
    row = scoped(db, SongVersion, version_id, access, True)
    if row.status == "approved":
        return view(row)
    report = db.scalar(
        select(AudioAnalysis)
        .where(AudioAnalysis.song_version_id == row.id)
        .order_by(AudioAnalysis.revision.desc())
        .limit(1)
    )
    if row.status != "draft" or not report or not row.asset_id:
        raise HTTPException(409, "A valid analyzed audio import is required")
    if row.role == "master" and report.report["channels"] != 2:
        raise HTTPException(409, "A master must be stereo; import mono audio as a vocal, stem or other track")
    asset = scoped(db, Asset, row.asset_id, access)
    if checksum(storage().get(asset.logical_key)) != asset.checksum:
        raise HTTPException(409, "Original audio integrity check failed")
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    audit(db, access, "audio.approved", row.id)
    db.commit()
    return view(row)


@router.get("/song-versions/{version_id}/preview")
def preview(version_id: uuid.UUID, db: DB, access: Tenant):
    scoped(db, SongVersion, version_id, access)
    report = db.scalar(
        select(AudioAnalysis)
        .where(AudioAnalysis.song_version_id == version_id)
        .order_by(AudioAnalysis.revision.desc())
        .limit(1)
    )
    if not report:
        raise HTTPException(409, "Preview is available after analysis")
    asset = scoped(db, Asset, uuid.UUID(report.report["preview_asset_id"]), access)
    payload = storage().get(asset.logical_key)
    if checksum(payload) != asset.checksum:
        raise HTTPException(409, "Preview integrity check failed")
    return Response(payload, media_type="audio/mpeg", headers={"Cache-Control": "private, no-store"})


class AudioLink(Input):
    song_version_id: uuid.UUID


@router.post("/productions/{production_id}/audio")
def attach_audio(production_id: uuid.UUID, data: AudioLink, db: DB, access: Tenant):
    access.require()
    p = scoped(db, Production, production_id, access, True)
    version = scoped(db, SongVersion, data.song_version_id, access)
    song = scoped(db, Song, version.song_id, access)
    if (
        version.status != "approved"
        or version.role != "master"
        or (song.performer_id and song.performer_id != p.performer_id)
    ):
        raise HTTPException(409, "Select an approved stereo master for this performer")
    p.song_version_id = version.id
    audit(db, access, "production.audio_attached", p.id)
    db.commit()
    return {"song_version_id": version.id}


@router.get("/productions/{production_id}/audio")
def production_audio(production_id: uuid.UUID, db: DB, access: Tenant):
    production = scoped(db, Production, production_id, access)
    if not production.song_version_id:
        return None
    version = scoped(db, SongVersion, production.song_version_id, access)
    song = scoped(db, Song, version.song_id, access)
    analysis = db.scalar(
        select(AudioAnalysis)
        .where(AudioAnalysis.song_version_id == version.id)
        .order_by(AudioAnalysis.revision.desc())
        .limit(1)
    )
    return {"version": view(version), "song": view(song), "analysis": view(analysis) if analysis else None}
