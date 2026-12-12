"""Local, deterministic direction planning. No media or paid provider calls."""

import csv
import io
import uuid
from datetime import datetime, timezone
from typing import Literal

from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from pydantic import BaseModel, ConfigDict, Field, model_validator
from sqlalchemy import func, select

from musicstudio.models import DirectionPlan, IdentityVersion, LookBible, Production, StageProfile
from musicstudio.production import APPROVERS, audit, scoped
from musicstudio.security import DB, Tenant

router = APIRouter(prefix="/api/v1")
COVERAGE = {"quick": 12, "cinematic": 30, "extended": 60, "full": 100}


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True, allow_inf_nan=False)


class Point(Input):
    x: float = Field(ge=-100, le=100)
    y: float = Field(ge=-100, le=100)


class Position(Point):
    member_id: uuid.UUID
    microphone: str = Field(default="vocal microphone", max_length=160)


class Zone(Point):
    name: str = Field(min_length=1, max_length=100)
    purpose: str = Field(min_length=1, max_length=500)


class Camera(Zone):
    id: str = Field(min_length=1, max_length=40, pattern=r"^[a-zA-Z0-9_-]+$")
    lens_mm: int = Field(default=50, ge=10, le=400)


class Stage(Input):
    width_m: float = Field(default=16, ge=2, le=100)
    depth_m: float = Field(default=10, ge=2, le=100)
    geometry: Literal["rectangle", "thrust", "round"] = "rectangle"
    environment: str = Field(min_length=1, max_length=2000)
    lighting: list[Zone] = Field(min_length=1, max_length=20)
    audience: list[Zone] = Field(default_factory=list, max_length=20)
    led_backdrop: str = Field(default="Original abstract visuals", max_length=1000)
    positions: list[Position] = Field(min_length=1, max_length=200)
    cameras: list[Camera] = Field(min_length=1, max_length=12)
    reference_asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def coordinates(self):
        for item in [*self.positions, *self.cameras, *self.lighting, *self.audience]:
            if abs(item.x) > self.width_m / 2 or abs(item.y) > self.depth_m / 2:
                raise ValueError("All stage coordinates must lie within the stage footprint")
        if len({p.member_id for p in self.positions}) != len(self.positions):
            raise ValueError("Duplicate performer position")
        if len({c.id for c in self.cameras}) != len(self.cameras):
            raise ValueError("Duplicate camera ID")
        return self


class Guest(Input):
    name: str = Field(min_length=1, max_length=160)
    role: str = Field(min_length=1, max_length=100)
    permission_evidence: str = Field(min_length=5, max_length=2000)


class SetItem(Input):
    title: str = Field(min_length=1, max_length=160)
    kind: Literal[
        "song", "introduction", "interlude", "solo", "applause", "audience", "encore", "credits"
    ] = "song"
    duration_seconds: float = Field(ge=0.1, le=3600)
    story: str = Field(default="", max_length=4000)
    singer_member_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    guests: list[Guest] = Field(default_factory=list, max_length=20)
    song_version_id: uuid.UUID | None = None
    audio_analysis_id: uuid.UUID | None = None
    audio_provenance: Literal["manual_timing_unverified", "approved_audio"] = "manual_timing_unverified"


class Shot(Input):
    number: int = Field(ge=1, le=1000)
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    setlist_index: int = Field(ge=0)
    camera_id: str = Field(min_length=1, max_length=40)
    scene: Literal["performance", "narrative", "audience", "credits"]
    framing: str = Field(min_length=1, max_length=200)
    movement: str = Field(min_length=1, max_length=300)
    description: str = Field(min_length=1, max_length=2000)
    transition: str = Field(default="cut", min_length=1, max_length=100)
    member_ids: list[uuid.UUID] = Field(default_factory=list, max_length=200)
    instrument: str = Field(default="", max_length=200)


class Plan(Input):
    coverage: Literal["quick", "cinematic", "extended", "full"] = "cinematic"
    mood: str = Field(default="Expressive and intimate", min_length=1, max_length=500)
    budget_usd: float = Field(default=0, ge=0, le=10000000)
    stage: Stage
    setlist: list[SetItem] = Field(min_length=1, max_length=100)
    shots: list[Shot] = Field(min_length=1, max_length=1000)
    notes: str = Field(default="", max_length=8000)

    @model_validator(mode="after")
    def timeline(self):
        boundaries = [0.0]
        for item in self.setlist:
            boundaries.append(boundaries[-1] + item.duration_seconds)
        if boundaries[-1] > 28800:
            raise ValueError("Concerts are limited to eight hours")
        cameras = {c.id for c in self.stage.cameras}
        members = {p.member_id for p in self.stage.positions}
        cursor = 0
        for i, shot in enumerate(self.shots):
            if shot.number != i + 1 or abs(shot.start - cursor) > 0.01 or shot.end <= shot.start:
                raise ValueError("Shots must be numbered, contiguous and have positive duration")
            if shot.camera_id not in cameras or not set(shot.member_ids) <= members:
                raise ValueError("Shot references an unknown camera or performer")
            idx = shot.setlist_index
            if (
                idx >= len(self.setlist)
                or shot.start < boundaries[idx] - 0.01
                or shot.end > boundaries[idx + 1] + 0.01
            ):
                raise ValueError("Shots must stay inside their setlist item")
            cursor = shot.end
        if abs(cursor - boundaries[-1]) > 0.01:
            raise ValueError("Shots must cover the complete setlist")
        if any(not set(s.singer_member_ids) <= members for s in self.setlist):
            raise ValueError("Singer assignments must reference the locked cast")
        return self


class Generate(Input):
    look_bible_id: uuid.UUID
    coverage: Literal["quick", "cinematic", "extended", "full"] = "cinematic"
    mood: str = Field(default="Expressive and intimate", min_length=1, max_length=500)
    budget_usd: float = Field(default=0, ge=0, le=10000000)
    camera_count: int = Field(default=3, ge=1, le=12)
    stage_profile_id: uuid.UUID | None = None
    setlist: list[SetItem] = Field(min_length=1, max_length=100)
    notes: str = Field(default="", max_length=8000)

    @model_validator(mode="after")
    def duration_limit(self):
        if sum(s.duration_seconds for s in self.setlist) > 28800:
            raise ValueError("Concerts are limited to eight hours")
        return self


class Manual(Input):
    look_bible_id: uuid.UUID
    plan: Plan


class StageInput(Input):
    name: str = Field(min_length=1, max_length=160)
    stage: Stage


def view(row):
    keys = ["id", "version", "status", "content", "created_at", "approved_at", "approved_by_user_id"]
    keys += ["production_id", "look_bible_id"] if isinstance(row, DirectionPlan) else ["name"]
    return {key: getattr(row, key) for key in keys}


def validate_context(db, access, production, look_id, plan=None):
    look = scoped(db, LookBible, look_id, access)
    if look.production_id != production.id or look.status != "approved":
        raise HTTPException(409, "Direction requires this production’s approved Look Bible")
    if not production.identity_version_id:
        raise HTTPException(409,'This scene-only production has no locked performers. Use its song artwork/video flow or Media workspace; stage direction is for performer-based productions.')
    identity = scoped(db, IdentityVersion, production.identity_version_id, access)
    if plan:
        if {str(p.member_id) for p in plan.stage.positions} != {m["member_id"] for m in identity.members}:
            raise HTTPException(422, "Stage positions must cover every locked performer exactly once")
        validate_references(db, access, plan.stage)
        # Instruments are selected from the approved identity, never reassigned by the director.
        instruments = {m["member_id"]: m.get("instruments", []) for m in identity.members}
        for shot in plan.shots:
            if shot.instrument and not any(shot.instrument in instruments[str(m)] for m in shot.member_ids):
                raise HTTPException(422, "Instrument coverage must match a locked performer’s instruments")
    return look, identity


def validate_references(db, access, stage):
    from musicstudio.models import Asset

    for identifier in stage.reference_asset_ids:
        scoped(db, Asset, identifier, access)


def validate_audio_sources(db, access, production, items, hydrate=False):
    from musicstudio.models import AudioAnalysis, LyricsVersion, Song, SongVersion

    result = []
    for item in items:
        if not item.song_version_id:
            if item.audio_provenance == "approved_audio" or item.audio_analysis_id:
                raise HTTPException(422, "Approved timing requires a specific song version")
            result.append(item)
            continue
        version = scoped(db, SongVersion, item.song_version_id, access)
        song = scoped(db, Song, version.song_id, access)
        if (
            version.status != "approved"
            or version.role != "master"
            or (song.performer_id and song.performer_id != production.performer_id)
        ):
            raise HTTPException(409, "Direction requires an approved master for the locked performer")
        if item.audio_analysis_id:
            analysis = scoped(db, AudioAnalysis, item.audio_analysis_id, access)
            if analysis.song_version_id != version.id:
                raise HTTPException(422, "Analysis belongs to another audio version")
        else:
            analysis = db.scalar(
                select(AudioAnalysis)
                .where(AudioAnalysis.song_version_id == version.id)
                .order_by(AudioAnalysis.revision.desc())
                .limit(1)
            )
        if not analysis:
            raise HTTPException(409, "Audio analysis is missing")
        duration = analysis.report["duration_seconds"]
        if hydrate:
            story = item.story
            if not story and version.lyrics_version_id:
                lyrics = scoped(db, LyricsVersion, version.lyrics_version_id, access)
                story = "\n".join(section["text"] for section in lyrics.content["sections"])[:4000]
            item = item.model_copy(
                update={
                    "duration_seconds": duration,
                    "audio_analysis_id": analysis.id,
                    "audio_provenance": "approved_audio",
                    "story": story,
                }
            )
        elif (
            abs(item.duration_seconds - duration) > 0.01
            or item.audio_analysis_id != analysis.id
            or item.audio_provenance != "approved_audio"
        ):
            raise HTTPException(
                422,
                "Use pinned analysis duration for approved audio; regenerate to adopt another timing revision",
            )
        result.append(item)
    return result


def default_stage(look, members, camera_count):
    n = len(members)
    return Stage(
        environment=look.content["environment"],
        lighting=[Zone(name="Key", purpose=look.content["lighting"], x=0, y=-3)],
        audience=[
            Zone(
                name="Audience",
                purpose="Generated audience; never presented as a genuine recording",
                x=0,
                y=-5,
            )
        ],
        positions=[
            Position(member_id=m["member_id"], x=round(-6 + 12 * (i + 1) / (n + 1), 3), y=1)
            for i, m in enumerate(members)
        ],
        cameras=[
            Camera(
                id=f"cam{i + 1}",
                name=f"Camera {i + 1}",
                purpose=["Master wide", "Vocal close-up", "Instrument detail"][i % 3],
                x=round(-7 + 14 * (i + 1) / (camera_count + 1), 3),
                y=-4,
                lens_mm=[35, 85, 50][i % 3],
            )
            for i in range(camera_count)
        ],
    )


def generate_plan(data, production, look, identity, stage):
    total = sum(s.duration_seconds for s in data.setlist)
    target = min(COVERAGE[data.coverage], max(len(data.setlist), int(total // 2)))
    # Each item gets coverage; extra shots use largest remainders for stable allocation.
    counts = [1] * len(data.setlist)
    for _ in range(max(0, target - len(counts))):
        k = max(range(len(counts)), key=lambda i: data.setlist[i].duration_seconds / counts[i])
        counts[k] += 1
    shots = []
    cursor = 0.0
    members = identity.members
    for idx, (item, count) in enumerate(zip(data.setlist, counts, strict=True)):
        for j in range(count):
            number = len(shots) + 1
            member = members[((number // 3 - 1) if number % 3 == 0 else (number - 1)) % len(members)]
            scene = "performance"
            if production.format_key == "cinematic_music_video" or (
                production.format_key == "hybrid_music_video" and number % 2 == 0
            ):
                scene = "narrative"
            if item.kind in {"audience", "applause"}:
                scene = "audience"
            if item.kind == "credits":
                scene = "credits"
            instrument = (
                member.get("instruments", [""])[0]
                if member.get("instruments") and number % 3 == 0 and scene == "performance"
                else ""
            )
            vocalists = [m for m in members if any(term in m["role"].lower() for term in ("vocal", "sing"))]
            assigned = item.singer_member_ids or [uuid.UUID(m["member_id"]) for m in (vocalists or members)]
            if number % 3 == 1:
                assigned = [uuid.UUID(m["member_id"]) for m in members]
            if scene in {"audience", "credits"}:
                assigned = []
            shots.append(
                Shot(
                    number=number,
                    start=round(cursor + item.duration_seconds * j / count, 6),
                    end=round(cursor + item.duration_seconds * (j + 1) / count, 6),
                    setlist_index=idx,
                    camera_id=stage.cameras[(number - 1) % len(stage.cameras)].id,
                    scene=scene,
                    framing=[
                        "Ensemble wide",
                        "Expressive close-up",
                        "Instrument detail" if instrument else "Medium portrait",
                    ][(number - 1) % 3],
                    movement=["Locked tripod", "Slow lateral track", "Gentle push-in"][(number - 1) % 3],
                    description=((item.story or item.title) + " · " + data.mood)[:2000],
                    member_ids=[uuid.UUID(member["member_id"])] if instrument else assigned,
                    instrument=instrument,
                    transition="dissolve" if j == count - 1 and idx < len(data.setlist) - 1 else "cut",
                )
            )
        cursor += item.duration_seconds
    return Plan(
        coverage=data.coverage,
        mood=data.mood,
        budget_usd=data.budget_usd,
        stage=stage,
        setlist=data.setlist,
        shots=shots,
        notes=data.notes,
    )


def content(plan, production, look):
    data = plan.model_dump(mode="json")
    cursor = 0
    chapters = []
    for item in plan.setlist:
        chapters.append({"start": round(cursor, 6), "title": item.title, "kind": item.kind})
        cursor += item.duration_seconds
    return {
        **data,
        "chapters": chapters,
        "duration_seconds": cursor,
        "identity_version_id": str(production.identity_version_id),
        "look_bible_id": str(look.id),
        "continuity": {
            "reference_assets": look.content["reference_assets"],
            "members": look.content["members"],
            "rules": look.content["continuity_rules"],
        },
        "provenance": "Local rule-based planning with manual overrides; no media generated",
        "timing_status": "Pinned approved master and analysis"
        if all(i.audio_provenance == "approved_audio" for i in plan.setlist)
        else "Contains manual timing; verify unlinked items against approved audio",
        "approvals": {"cost": False, "rights": False, "publication": False},
        "limitations": [
            "Story text is a user-authored brief, not automated semantic lyrics analysis.",
            "Camera paths and stage layout require physical feasibility review.",
            "Budget is a planning allowance, not a provider quote.",
        ],
    }


def save_plan(db, access, production, look, plan):
    validate_context(db, access, production, look.id, plan)
    validate_audio_sources(db, access, production, plan.setlist)
    version = (
        db.scalar(select(func.max(DirectionPlan.version)).where(DirectionPlan.production_id == production.id))
        or 0
    ) + 1
    row = DirectionPlan(
        production_id=production.id,
        look_bible_id=look.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        version=version,
        content=content(plan, production, look),
    )
    db.add(row)
    db.flush()
    audit(db, access, "direction.created", row.id)
    db.commit()
    return view(row)


@router.post("/productions/{production_id}/direction/generate", status_code=201)
def generate(production_id: uuid.UUID, data: Generate, db: DB, access: Tenant):
    access.require()
    p = scoped(db, Production, production_id, access, True)
    look, identity = validate_context(db, access, p, data.look_bible_id)
    data = data.model_copy(update={"setlist": validate_audio_sources(db, access, p, data.setlist, True)})
    member_ids = {m["member_id"] for m in identity.members}
    if any(not {str(m) for m in item.singer_member_ids} <= member_ids for item in data.setlist):
        raise HTTPException(422, "Singer assignments must reference the locked cast")
    if data.stage_profile_id:
        profile = scoped(db, StageProfile, data.stage_profile_id, access)
        if profile.status != "approved":
            raise HTTPException(409, "Approve the reusable stage profile first")
        stage = Stage.model_validate(profile.content)
    else:
        stage = default_stage(look, identity.members, data.camera_count)
    if {str(position.member_id) for position in stage.positions} != member_ids:
        raise HTTPException(
            422, "Reusable stage cast differs from the production identity; create a revised profile"
        )
    return save_plan(db, access, p, look, generate_plan(data, p, look, identity, stage))


@router.post("/productions/{production_id}/direction", status_code=201)
def manual(production_id: uuid.UUID, data: Manual, db: DB, access: Tenant):
    access.require()
    p = scoped(db, Production, production_id, access, True)
    look, _ = validate_context(db, access, p, data.look_bible_id)
    return save_plan(db, access, p, look, data.plan)


@router.get("/productions/{production_id}/direction")
def history(production_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Production, production_id, access)
    return [
        view(r)
        for r in db.scalars(
            select(DirectionPlan)
            .where(
                DirectionPlan.production_id == production_id,
                DirectionPlan.workspace_id == access.workspace_id,
            )
            .order_by(DirectionPlan.version.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.get("/direction/{plan_id}")
def detail(plan_id: uuid.UUID, db: DB, access: Tenant):
    return view(scoped(db, DirectionPlan, plan_id, access))


@router.post("/direction/{plan_id}/approve")
def approve(plan_id: uuid.UUID, db: DB, access: Tenant):
    access.require(APPROVERS)
    row = scoped(db, DirectionPlan, plan_id, access, True)
    if row.status == "approved":
        return view(row)
    p = scoped(db, Production, row.production_id, access)
    fields = {k: v for k, v in row.content.items() if k in Plan.model_fields}
    validate_context(db, access, p, row.look_bible_id, Plan.model_validate(fields))
    validate_audio_sources(db, access, p, Plan.model_validate(fields).setlist)
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    audit(db, access, "direction.approved", row.id)
    db.commit()
    return view(row)


@router.get("/direction/{plan_id}/export")
def export(plan_id: uuid.UUID, db: DB, access: Tenant, format: Literal["json", "csv"] = "json"):
    row = scoped(db, DirectionPlan, plan_id, access)
    if format == "json":
        return view(row)
    out = io.StringIO()
    writer = csv.writer(out)
    fields = list(Shot.model_fields)
    writer.writerow(["setlist_title", *fields])
    for shot in row.content["shots"]:
        values = [row.content["setlist"][shot["setlist_index"]]["title"], *[shot[k] for k in fields]]
        # Spreadsheet-safe user text.
        writer.writerow(
            [
                ("'" + v) if isinstance(v, str) and v.startswith(("=", "+", "-", "@", "\t", "\r")) else v
                for v in values
            ]
        )
    return Response(
        out.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": f'attachment; filename="direction-{row.id}.csv"'},
    )


@router.post("/stages", status_code=201)
def create_stage(data: StageInput, db: DB, access: Tenant):
    from musicstudio.models import Workspace

    access.require()
    scoped_workspace = db.scalar(
        select(Workspace).where(Workspace.id == access.workspace_id).with_for_update()
    )
    if not scoped_workspace:
        raise HTTPException(404, "Workspace not found")
    validate_references(db, access, data.stage)
    version = (
        db.scalar(
            select(func.max(StageProfile.version)).where(
                StageProfile.workspace_id == access.workspace_id, StageProfile.name == data.name
            )
        )
        or 0
    ) + 1
    row = StageProfile(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        name=data.name,
        version=version,
        content=data.stage.model_dump(mode="json"),
    )
    db.add(row)
    db.flush()
    audit(db, access, "stage.created", row.id)
    db.commit()
    return view(row)


@router.get("/stages")
def stages(db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    return [
        view(r)
        for r in db.scalars(
            select(StageProfile)
            .where(StageProfile.workspace_id == access.workspace_id)
            .order_by(StageProfile.created_at.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.post("/stages/{stage_id}/approve")
def approve_stage(stage_id: uuid.UUID, db: DB, access: Tenant):
    access.require(APPROVERS)
    row = scoped(db, StageProfile, stage_id, access, True)
    if row.status == "approved":
        return view(row)
    validate_references(db, access, Stage.model_validate(row.content))
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    audit(db, access, "stage.approved", row.id)
    db.commit()
    return view(row)

