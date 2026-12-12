"""Channel authorization, editorial packages and explicit publication plans."""

import hashlib
import io
import json
import uuid
import zipfile
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, HTTPException, Query, Request
from fastapi.responses import RedirectResponse, Response
from redis import Redis
from sqlalchemy import DateTime, cast, func, select

from musicstudio import youtube_client as yt
from musicstudio.config import settings
from musicstudio.media import file_response, new_job, playback_access
from musicstudio.models import (
    Asset,
    EditVersion,
    FinalExport,
    Job,
    Production,
    WorkspaceBudget,
    YouTubeAnalytics,
    YouTubeChannel,
    YouTubeClip,
    YouTubePackage,
    YouTubeRelease,
)
from musicstudio.music import view
from musicstudio.production import APPROVERS, audit, scoped
from musicstudio.security import ADMIN_ROLES, DB, Current, Tenant
from musicstudio.storage import storage
from musicstudio.youtube_contracts import (
    AnalyticsRequest,
    ClipRequest,
    ClipReview,
    Editorial,
    PackageRequest,
    PackageReview,
    Reconcile,
    ReleaseApproval,
    ReleaseRequest,
    video_tags,
    vtt,
)
from musicstudio.youtube_data import purge_channel

router = APIRouter(prefix="/api/v1")


def channel_view(row):
    return {
        k: getattr(row, k)
        for k in ["id", "youtube_id", "title", "status", "scopes", "details", "expires_at", "created_at"]
    }


def release_view(row):
    data = view(row)
    data.pop("checkpoint", None)
    data["progress"] = {k: row.checkpoint[k] for k in ["stage", "offset", "size"] if k in row.checkpoint}
    return data


def api_error(error):
    raise HTTPException(503, str(error)) from None


def redirect_uri():
    return settings().public_url.rstrip("/") + "/api/v1/youtube/oauth/callback"


@router.get("/youtube/config")
def status(db: DB, access: Tenant):
    try:
        cfg = yt.config()
        yt.cipher()
        ready = bool(cfg.client_id and cfg.client_secret.get_secret_value())
        cid = cfg.client_id or ""
        masked = (cid[:12] + "..." + cid[-18:]) if len(cid) > 34 else cid
        return {
            "oauth_ready": ready,
            "public_enabled": cfg.allow_public,
            "redirect_uri": redirect_uri(),
            "client_id_preview": masked if ready else "",
            "live_verified": False,
        }
    except (RuntimeError, yt.YouTubeError):
        return {
            "oauth_ready": False,
            "public_enabled": False,
            "redirect_uri": redirect_uri(),
            "live_verified": False,
        }


@router.post("/youtube/credentials")
async def upload_credentials(request: Request, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    raw = await request.body()
    if not raw or len(raw) > 256 * 1024:
        raise HTTPException(400, "Upload a valid Google OAuth client_secret JSON file (max 256 KB)")
    try:
        res = yt.save_uploaded_credentials(raw)
    except yt.YouTubeError as error:
        raise HTTPException(422, str(error)) from None
    audit(db, access, "youtube.credentials_uploaded", access.workspace_id)
    db.commit()
    return res


@router.post("/youtube/connect")
def connect(db: DB, access: Tenant, current: Current, privacy_accepted: bool = False):
    access.require(ADMIN_ROLES)
    if not privacy_accepted:
        raise HTTPException(400, "Accept the YouTube data policy and YouTube Terms before connecting")
    try:
        state, verifier, url = yt.oauth_start(redirect_uri())
        Redis.from_url(settings().redis_url).setex(
            "youtube:oauth:" + hashlib.sha256(state.encode()).hexdigest(),
            600,
            yt.seal(
                {
                    "verifier": verifier,
                    "user_id": str(access.user_id),
                    "workspace_id": str(access.workspace_id),
                    "session_id": str(current.session_id),
                    "service_link": current.service,
                }
            ),
        )
        return {"authorization_url": url}
    except (RuntimeError, yt.YouTubeError) as error:
        api_error(error)


@router.get("/youtube/oauth/callback")
def callback(
    request: Request,
    db: DB,
    current: Current,
    state: str = Query("", max_length=200),
    code: str = Query("", max_length=4096),
    error: str = Query("", max_length=200),
):
    try:
        raw = Redis.from_url(settings().redis_url).getdel(
            "youtube:oauth:" + hashlib.sha256(state.encode()).hexdigest()
        )
        if not raw or error or not code:
            raise HTTPException(400, "YouTube authorization expired or was declined; start again")
        pending = yt.unseal(raw.decode())
        if pending["user_id"] != str(current.user_id) or (
            not pending.get("service_link") and pending["session_id"] != str(current.session_id)
        ):
            raise HTTPException(403, "YouTube authorization belongs to another studio session")
        access = playback_access(db, current, uuid.UUID(pending["workspace_id"]))
        access.require(ADMIN_ROLES)
        token = yt.exchange(code, pending["verifier"], redirect_uri())
        channels = yt.mine(token["access_token"])
        if not channels:
            raise HTTPException(409, "This Google authorization has no YouTube channel")
        for item in channels:
            row = db.scalar(
                select(YouTubeChannel)
                .where(
                    YouTubeChannel.workspace_id == access.workspace_id,
                    YouTubeChannel.youtube_id == item["id"],
                )
                .with_for_update()
            )
            if not row:
                row = YouTubeChannel(
                    workspace_id=access.workspace_id,
                    created_by_user_id=access.user_id,
                    youtube_id=item["id"],
                    title=item["snippet"]["title"],
                    credentials="",
                )
                db.add(row)
            row.title = item["snippet"]["title"]
            row.status = "connected"
            row.credentials = yt.seal(token)
            row.scopes = token["scope"].split()
            row.expires_at = datetime.now(timezone.utc) + timedelta(
                seconds=int(token.get("expires_in", 3600))
            )
            row.details = {
                "authorized_at": datetime.now(timezone.utc).isoformat(),
                "description": item["snippet"].get("description", ""),
                "country": item["snippet"].get("country"),
                "uploads_playlist": item.get("contentDetails", {}).get("relatedPlaylists", {}).get("uploads"),
            }
        audit(db, access, "youtube.channels_connected", access.workspace_id)
        db.commit()
        return RedirectResponse("/youtube?connected=1", status_code=303)
    except (RuntimeError, yt.YouTubeError) as error:
        api_error(error)


@router.get("/youtube/channels")
def channels(db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    return [
        channel_view(c)
        for c in db.scalars(
            select(YouTubeChannel)
            .where(YouTubeChannel.workspace_id == access.workspace_id)
            .order_by(YouTubeChannel.created_at.desc())
            .offset(offset)
            .limit(24)
        )
    ]


from pydantic import BaseModel as _YtRouteModel, Field as _YtRouteField
from typing import Literal as _YtRouteLiteral


class ChannelRoutingInput(_YtRouteModel):
    content_type: _YtRouteLiteral["all", "documentary", "music"] = "all"
    language: str = _YtRouteField(default="all", min_length=2, max_length=12)


@router.patch("/youtube/channels/{channel_id}/routing")
def update_channel_routing(channel_id: uuid.UUID, data: ChannelRoutingInput, db: DB, access: Tenant):
    """Assign default content type (documentary / music / all) and language routing to a connected YouTube channel."""
    access.require()
    row = scoped(db, YouTubeChannel, channel_id, access, True)
    det = dict(row.details or {})
    det["routing"] = {
        "content_type": data.content_type,
        "language": str(data.language or "all").strip().lower(),
    }
    row.details = det
    audit(db, access, "youtube.channel.routing_updated", row.id, det["routing"])
    db.commit()
    return channel_view(row)


@router.post("/youtube/channels/{channel_id}/delete-data")
@router.post("/youtube/channels/{channel_id}/disconnect")
def disconnect(channel_id: uuid.UUID, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, YouTubeChannel, channel_id, access, True)
    # Disconnect locally even when Google revocation is unavailable; no token is exposed.
    revoked = False
    if row.credentials:
        try:
            import httpx

            token = yt.unseal(row.credentials)
            with httpx.Client(timeout=20, follow_redirects=False) as client:
                r = client.post(
                    "https://oauth2.googleapis.com/revoke",
                    data={"token": token.get("refresh_token", token["access_token"])},
                )
            revoked = r.status_code == 200
        except (httpx.HTTPError, yt.YouTubeError, RuntimeError):
            pass
    purge_channel(db, row, revoked=revoked)
    audit(db, access, "youtube.disconnected", row.id)
    db.commit()
    return {"disconnected": True, "google_revoked": revoked}


@router.get("/youtube/channels/{channel_id}/playlists")
def playlists(channel_id: uuid.UUID, db: DB, access: Tenant, page_token: str = Query("", max_length=500)):
    row = scoped(db, YouTubeChannel, channel_id, access)
    try:
        token = yt.access_token(db, row)
        return yt.request(
            token,
            "GET",
            "/youtube/v3/playlists",
            params={
                "part": "snippet",
                "mine": "true",
                "maxResults": 50,
                **({"pageToken": page_token} if page_token else {}),
            },
        ).json()
    except yt.YouTubeError as error:
        api_error(error)


@router.post("/productions/{production_id}/youtube/packages", status_code=201)
def create_package(production_id: uuid.UUID, data: PackageRequest, db: DB, access: Tenant):
    access.require()
    p = scoped(db, Production, production_id, access, True)
    final = scoped(db, FinalExport, data.final_export_id, access)
    if final.production_id != p.id or final.status != "approved":
        raise HTTPException(409, "Choose an approved final export from this production")
    edit = scoped(db, EditVersion, final.edit_id, access)
    if any(t >= edit.content["duration_seconds"] for t in data.thumbnail_times):
        raise HTTPException(422, "Thumbnail frame exceeds the approved final video")
    row = YouTubePackage(
        production_id=p.id,
        final_export_id=final.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        version=(
            db.scalar(select(func.max(YouTubePackage.version)).where(YouTubePackage.production_id == p.id))
            or 0
        )
        + 1,
        content=data.model_dump(mode="json"),
    )
    db.add(row)
    db.flush()
    new_job(db, access, "youtube_package", {"package_id": str(row.id)}, row.id)
    audit(db, access, "youtube.package_requested", row.id)
    db.commit()
    return view(row)


@router.get("/productions/{production_id}/youtube/packages")
def packages(production_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Production, production_id, access)
    return [
        view(row)
        for row in db.scalars(
            select(YouTubePackage)
            .where(
                YouTubePackage.production_id == production_id,
                YouTubePackage.workspace_id == access.workspace_id,
            )
            .order_by(YouTubePackage.version.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.get("/youtube/packages/{package_id}")
def package(package_id: uuid.UUID, db: DB, access: Tenant):
    return view(scoped(db, YouTubePackage, package_id, access))


@router.post("/youtube/packages/{package_id}/versions", status_code=201)
def revise(package_id: uuid.UUID, data: Editorial, db: DB, access: Tenant):
    access.require()
    old = scoped(db, YouTubePackage, package_id, access)
    p = scoped(db, Production, old.production_id, access, True)
    if old.status not in {"draft", "approved"}:
        raise HTTPException(409, "Wait for editorial assets to finish")
    if set(map(str, data.thumbnail_asset_ids)) != set(old.content["thumbnail_asset_ids"]):
        raise HTTPException(422, "Use this package’s generated thumbnail candidates")
    final = scoped(db, FinalExport, old.final_export_id, access)
    edit = scoped(db, EditVersion, final.edit_id, access)
    if any(c.end > edit.content["duration_seconds"] for c in data.captions):
        raise HTTPException(422, "Captions exceed the final video")
    for identifier in data.thumbnail_asset_ids:
        scoped(db, Asset, identifier, access)
    row = YouTubePackage(
        production_id=p.id,
        final_export_id=old.final_export_id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        version=(
            db.scalar(select(func.max(YouTubePackage.version)).where(YouTubePackage.production_id == p.id))
            or 0
        )
        + 1,
        status="draft",
        content={**old.content, **data.model_dump(mode="json")},
    )
    db.add(row)
    db.flush()
    audit(db, access, "youtube.package_revised", row.id)
    db.commit()
    return view(row)


@router.post("/youtube/packages/{package_id}/approve")
def approve_package(package_id: uuid.UUID, data: PackageReview, db: DB, access: Tenant):
    access.require(APPROVERS)
    row = scoped(db, YouTubePackage, package_id, access, True)
    if row.status == "approved":
        return view(row)
    if row.status != "draft":
        raise HTTPException(409, "Wait for complete editorial assets")
    editorial = Editorial.model_validate(
        {key: row.content[key] for key in Editorial.model_fields if key in row.content}
    )
    for identifier in editorial.thumbnail_asset_ids:
        scoped(db, Asset, identifier, access)
    row.content = {**row.content, "tags": editorial.tags, "approval": data.model_dump(mode="json")}
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    audit(db, access, "youtube.package_approved", row.id)
    db.commit()
    return view(row)


@router.get("/youtube/packages/{package_id}/asset/{asset_id}")
def editorial_asset(
    package_id: uuid.UUID, asset_id: uuid.UUID, db: DB, current: Current, workspace_id: uuid.UUID
):
    access = playback_access(db, current, workspace_id)
    row = scoped(db, YouTubePackage, package_id, access)
    if str(asset_id) not in row.content.get("thumbnail_asset_ids", []):
        raise HTTPException(404, "Thumbnail does not belong to this package")
    return file_response(scoped(db, Asset, asset_id, access), "image/jpeg", integrity_cache=True)


@router.get("/youtube/packages/{package_id}/download")
def package_zip(package_id: uuid.UUID, db: DB, access: Tenant):
    row = scoped(db, YouTubePackage, package_id, access)
    final = scoped(db, FinalExport, row.final_export_id, access)
    if row.status not in {"draft", "approved"}:
        raise HTTPException(409, "Package is processing")
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", compression=zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("metadata.json", json.dumps(row.content, ensure_ascii=False, indent=2))
        archive.writestr("captions.vtt", vtt(row.content.get("captions", [])))
        archive.writestr("quality-report.json", json.dumps(final.report, ensure_ascii=False, indent=2))
        archive.writestr(
            "rights-report.json",
            json.dumps(
                {
                    "evidence": row.content.get("rights_evidence"),
                    "review": row.content.get("approval"),
                    "disclosure": row.content.get("disclosure_note"),
                    "monetization_guaranteed": False,
                },
                ensure_ascii=False,
                indent=2,
            ),
        )
        funds = db.get(WorkspaceBudget, access.workspace_id)
        archive.writestr(
            "cost-report.json",
            json.dumps(
                {
                    "scope": "workspace totals, not allocated production costs",
                    "limit_microusd": funds.limit_microusd if funds else 0,
                    "spent_microusd": funds.spent_microusd if funds else 0,
                    "reserved_microusd": funds.reserved_microusd if funds else 0,
                }
            ),
        )
        manifest = []
        for i, identifier in enumerate(row.content.get("thumbnail_asset_ids", [])):
            asset = scoped(db, Asset, uuid.UUID(identifier), access)
            payload = storage().get(asset.logical_key)
            if len(payload) > 2 * 1024 * 1024 or hashlib.sha256(payload).hexdigest() != asset.checksum:
                raise HTTPException(409, "Thumbnail integrity/size check failed")
            archive.writestr(f"thumbnail-{i + 1}.jpg", payload)
            manifest.append({"asset_id": str(asset.id), "sha256": asset.checksum})
        video = scoped(db, Asset, final.video_asset_id, access)
        archive.writestr(
            "deliverables.json",
            json.dumps(
                {
                    "final_video_asset_id": str(video.id),
                    "final_video_sha256": video.checksum,
                    "video_download_api": f"/api/v1/assets/{video.id}/download",
                    "thumbnails": manifest,
                    "note": "Final 4K video is downloaded separately to avoid duplicating large media in the editorial ZIP.",
                },
                indent=2,
            ),
        )
    return Response(
        output.getvalue(),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="youtube-package-v{row.version}.zip"',
            "Cache-Control": "private, no-store",
        },
    )


@router.post("/exports/{export_id}/youtube/clips", status_code=201)
def clip_create(export_id: uuid.UUID, data: ClipRequest, db: DB, access: Tenant):
    access.require()
    final = scoped(db, FinalExport, export_id, access)
    edit = scoped(db, EditVersion, final.edit_id, access)
    if final.status != "approved":
        raise HTTPException(409, "Promotional clips require an approved final export")
    if data.start + data.duration > edit.content["duration_seconds"] + 0.001:
        raise HTTPException(422, "Clip exceeds the approved final video")
    row = YouTubeClip(
        final_export_id=final.id,
        production_id=final.production_id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        settings=data.model_dump(mode="json"),
    )
    db.add(row)
    db.flush()
    new_job(db, access, "youtube_clip", {"clip_id": str(row.id)}, row.id)
    audit(db, access, "youtube.clip_requested", row.id)
    db.commit()
    return view(row)


@router.get("/productions/{production_id}/youtube/clips")
def clips(production_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Production, production_id, access)
    return [
        view(c)
        for c in db.scalars(
            select(YouTubeClip)
            .where(
                YouTubeClip.production_id == production_id, YouTubeClip.workspace_id == access.workspace_id
            )
            .order_by(YouTubeClip.created_at.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.post("/youtube/clips/{clip_id}/approve")
def clip_approve(clip_id: uuid.UUID, data: ClipReview, db: DB, access: Tenant):
    access.require(APPROVERS)
    row = scoped(db, YouTubeClip, clip_id, access, True)
    if row.status == "approved":
        return view(row)
    if row.status != "draft" or not row.asset_id:
        raise HTTPException(409, "Wait for the clip to render")
    if row.report.get("technical_status") != "passed":
        raise HTTPException(409, "Clip technical checks failed; render a corrected clip")
    row.report = {**row.report, "review": data.model_dump(mode="json")}
    row.status = "approved"
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    audit(db, access, "youtube.clip_approved", row.id)
    db.commit()
    return view(row)


@router.get("/youtube/clips/{clip_id}/play")
def clip_play(clip_id: uuid.UUID, db: DB, current: Current, workspace_id: uuid.UUID, download: bool = False):
    access = playback_access(db, current, workspace_id)
    row = scoped(db, YouTubeClip, clip_id, access)
    if not row.asset_id:
        raise HTTPException(409, "Clip is not ready")
    return file_response(
        scoped(db, Asset, row.asset_id, access), "video/mp4", download=download, integrity_cache=True
    )


@router.post("/youtube/releases", status_code=201)
def release_create(data: ReleaseRequest, db: DB, access: Tenant):
    access.require()
    pack = scoped(db, YouTubePackage, data.package_id, access)
    channel = scoped(db, YouTubeChannel, data.channel_id, access)
    if pack.status != "approved":
        raise HTTPException(409, "Approve the editorial package first")
    if channel.status != "connected":
        raise HTTPException(409, "Connect the target channel first")
    final = scoped(db, FinalExport, pack.final_export_id, access)
    title = pack.content["title"]
    cues = pack.content.get("captions", [])
    if data.clip_id:
        clip = scoped(db, YouTubeClip, data.clip_id, access)
        if clip.status != "approved" or clip.final_export_id != final.id:
            raise HTTPException(409, "Choose an approved clip from this final export")
        title = clip.settings["title"]
        cues_text = vtt(cues, clip.settings["start"], clip.settings["duration"])
    else:
        cues_text = vtt(cues)
    description = pack.content["description"]
    if pack.content["credits"] not in description:
        description += "\n\n" + pack.content["credits"]
    if len(description.encode()) > 5000:
        raise HTTPException(
            422, "Shorten the description/credits to fit YouTube’s 5000-byte description limit"
        )
    plan = {
        "request": data.model_dump(mode="json"),
        "title": title,
        "series": pack.content.get("series", ""),
        "episode": pack.content.get("episode", ""),
        "description": description,
        "tags": video_tags(pack.content["language"], pack.content["tags"]),
        "language": pack.content["language"],
        "thumbnail_asset_id": pack.content["selected_thumbnail_id"],
        "captions_vtt": cues_text if data.include_captions and cues else "",
        "contains_synthetic_media": pack.content["contains_synthetic_media"],
        "made_for_kids": pack.content["made_for_kids"],
    }
    row = YouTubeRelease(
        package_id=pack.id,
        channel_id=channel.id,
        clip_id=data.clip_id,
        production_id=pack.production_id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        plan=plan,
        remote_video_id=data.existing_video_id,
    )
    db.add(row)
    db.flush()
    audit(db, access, "youtube.release_drafted", row.id)
    db.commit()
    return release_view(row)


@router.get("/youtube/releases")
def releases(
    db: DB,
    access: Tenant,
    offset: int = Query(0, ge=0),
    channel_id: uuid.UUID | None = None,
    production_id: uuid.UUID | None = None,
    month: str = Query("", pattern=r"^$|^[0-9]{4}-[0-9]{2}$"),
):
    q = select(YouTubeRelease).where(YouTubeRelease.workspace_id == access.workspace_id)
    if channel_id:
        q = q.where(YouTubeRelease.channel_id == channel_id)
    if production_id:
        q = q.where(YouTubeRelease.production_id == production_id)
    if month:
        try:
            start = datetime.strptime(month, "%Y-%m").replace(tzinfo=timezone.utc)
            end = (
                start.replace(year=start.year + 1, month=1)
                if start.month == 12
                else start.replace(month=start.month + 1)
            )
        except ValueError:
            raise HTTPException(422, "Choose a valid calendar month") from None
        moment = func.coalesce(
            cast(YouTubeRelease.plan["request"]["publish_at"].astext, DateTime(timezone=True)),
            YouTubeRelease.created_at,
        )
        q = q.where(moment >= start, moment < end)
    total = db.scalar(select(func.count()).select_from(q.subquery()))
    return {
        "items": [
            release_view(r)
            for r in db.scalars(q.order_by(YouTubeRelease.created_at.desc()).offset(offset).limit(24))
        ],
        "total": total,
        "offset": offset,
        "limit": 24,
    }


@router.get("/youtube/releases/{release_id}")
def release_detail(release_id: uuid.UUID, db: DB, access: Tenant):
    return release_view(scoped(db, YouTubeRelease, release_id, access))


@router.post("/youtube/releases/{release_id}/approve")
def release_approve(release_id: uuid.UUID, data: ReleaseApproval, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, YouTubeRelease, release_id, access, True)
    channel = scoped(db, YouTubeChannel, row.channel_id, access)
    if row.status != "draft":
        raise HTTPException(409, "Only a draft release can receive a new publication approval")
    plan = ReleaseRequest.model_validate(row.plan["request"])
    try:
        if (plan.privacy != "private" or plan.publish_at) and not yt.config().allow_public:
            raise HTTPException(
                409,
                "Administrator must enable public/unlisted/scheduled operations after reviewing Google project/channel restrictions",
            )
        yt.cipher()
    except (RuntimeError, yt.YouTubeError) as error:
        api_error(error)
    if channel.status != "connected":
        raise HTTPException(409, "Reconnect the selected channel")
    if plan.publish_at and plan.publish_at <= datetime.now(timezone.utc) + timedelta(minutes=5):
        raise HTTPException(422, "Choose a publication time at least five minutes in the future")
    row.plan = {**row.plan, "approval": data.model_dump(mode="json")}
    row.approved_at = datetime.now(timezone.utc)
    row.approved_by_user_id = access.user_id
    row.status = "approved"
    new_job(db, access, "youtube_publish", {"release_id": str(row.id)}, row.id)
    audit(db, access, "youtube.external_publication_approved", row.id)
    db.commit()
    return release_view(row)


@router.post("/youtube/releases/{release_id}/cancel")
def release_cancel(release_id: uuid.UUID, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, YouTubeRelease, release_id, access, True)
    if row.status not in {"draft", "approved", "uploading", "needs_attention", "uncertain"}:
        raise HTTPException(
            409,
            "This release may already be live or scheduled. Changing it requires a new explicitly approved update or YouTube Studio.",
        )
    row.status = "cancelled"
    job = db.get(Job, row.id)
    if job:
        job.status = "cancelled"
        job.lease_until = None
    audit(db, access, "youtube.release_cancelled", row.id)
    db.commit()
    return release_view(row)


@router.post("/youtube/releases/{release_id}/resume")
def release_resume(release_id: uuid.UUID, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, YouTubeRelease, release_id, access, True)
    job = scoped(db, Job, row.id, access, True)
    if row.status != "needs_attention" or job.status == "running":
        raise HTTPException(
            409,
            "Only stopped, known publication checkpoints may resume; uncertain writes require reconciliation",
        )
    row.status = "approved"
    row.error = None
    job.status = "queued"
    job.attempts = 0
    job.error = None
    job.next_dispatch_at = datetime.now(timezone.utc)
    db.commit()
    return release_view(row)


@router.post("/youtube/releases/{release_id}/reconcile")
def release_reconcile(release_id: uuid.UUID, data: Reconcile, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, YouTubeRelease, release_id, access, True)
    channel = scoped(db, YouTubeChannel, row.channel_id, access)
    job = scoped(db, Job, row.id, access, True)
    if row.status != "uncertain" or job.status == "running":
        raise HTTPException(409, "Only stopped uncertain releases can be reconciled")
    try:
        remote = yt.remote_video(yt.access_token(db, channel), data.video_id, channel.youtube_id)
    except yt.YouTubeError as error:
        api_error(error)
    row = scoped(db, YouTubeRelease, release_id, access, True)
    row.remote_video_id = data.video_id
    row.remote_status = remote
    row.checkpoint = {**row.checkpoint, "stage": "uploaded", "reconciliation_note": data.note}
    row.status = "needs_attention"
    row.error = "Existing video verified; resume only after checking any uncertain caption/playlist operation in YouTube Studio"
    audit(db, access, "youtube.release_reconciled", row.id)
    db.commit()
    return release_view(row)


@router.post("/youtube/releases/{release_id}/sync")
def release_sync(release_id: uuid.UUID, db: DB, access: Tenant):
    access.require()
    row = scoped(db, YouTubeRelease, release_id, access)
    if not row.remote_video_id:
        raise HTTPException(409, "No remote video ID is available yet")
    job = new_job(db, access, "youtube_sync", {"release_id": str(row.id)})
    job.queue = "publishing"
    db.commit()
    return {"job_id": job.id}


@router.post("/youtube/channels/{channel_id}/analytics", status_code=202)
def analytics_request(channel_id: uuid.UUID, data: AnalyticsRequest, db: DB, access: Tenant):
    access.require()
    channel = scoped(db, YouTubeChannel, channel_id, access)
    if channel.status != "connected":
        raise HTTPException(409, "Reconnect the channel")
    job = new_job(
        db, access, "youtube_analytics", {"channel_id": str(channel_id), **data.model_dump(mode="json")}
    )
    job.queue = "analytics"
    db.commit()
    return {"job_id": job.id}


@router.get("/youtube/channels/{channel_id}/analytics")
def analytics_history(channel_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, YouTubeChannel, channel_id, access)
    return [
        view(r)
        for r in db.scalars(
            select(YouTubeAnalytics)
            .where(
                YouTubeAnalytics.channel_id == channel_id,
                YouTubeAnalytics.workspace_id == access.workspace_id,
            )
            .order_by(YouTubeAnalytics.created_at.desc())
            .offset(offset)
            .limit(24)
        )
    ]


@router.get("/youtube/clips/{clip_id}")
def clip_detail(clip_id: uuid.UUID, db: DB, access: Tenant):
    return view(scoped(db, YouTubeClip, clip_id, access))
