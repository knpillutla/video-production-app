"""Local editorial assets and authorized resumable YouTube publication jobs."""

import json
import tempfile
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path

import httpx
from PIL import Image, ImageDraw
from sqlalchemy.orm import Session

from musicstudio import youtube_client as yt
from musicstudio.db import engine
from musicstudio.edit_preview import text_image
from musicstudio.editing import Entry
from musicstudio.finishing_contracts import FinishSettings
from musicstudio.finishing_qc import loudness, probe
from musicstudio.media_jobs import materialize, save_asset
from musicstudio.media_processing import run
from musicstudio.models import (
    Asset,
    EditVersion,
    FinalExport,
    Job,
    Performer,
    Production,
    YouTubeAnalytics,
    YouTubeChannel,
    YouTubeClip,
    YouTubePackage,
    YouTubeRelease,
)
from musicstudio.music_generation_jobs import JobPending
from musicstudio.music_jobs import TerminalJobError
from musicstudio.security import authorized_job
from musicstudio.youtube_contracts import ReleaseRequest, clock, contextual_metadata


class YouTubePending(JobPending):
    delay = 5


class ProcessingPending(JobPending):
    delay = 60


def authorize(db, job):
    expected = getattr(job, "_youtube_attempt", job.attempts)
    job._youtube_attempt = expected
    db.refresh(job)
    if job.attempts != expected or job.status != "running" or not authorized_job(db, job):
        raise TerminalJobError("YouTube job cancelled or initiator authorization revoked")


def package_job(identifier, attempt=None):
    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-youtube-") as directory:
        root = Path(directory)
        job = db.get(Job, identifier)
        job._youtube_attempt = attempt if attempt is not None else job.attempts
        authorize(db, job)
        row = db.get(YouTubePackage, identifier)
        if row.status in {"draft", "approved"}:
            return {"package_id": str(row.id)}
        final = db.get(FinalExport, row.final_export_id)
        if final.status != "approved" or final.workspace_id != job.workspace_id:
            raise TerminalJobError("Approved final export unavailable")
        production = db.get(Production, row.production_id)
        artist = db.get(Performer, production.performer_id)
        edit = db.get(EditVersion, final.edit_id)
        video = materialize(db, final.video_asset_id, job.workspace_id, root, "approved-final")
        duration = edit.content["duration_seconds"]
        titles, summary, tags = contextual_metadata(
            production.title, artist.name, row.content["language"], row.content, production.format_key
        )
        ids = []
        times = []
        frame_times = row.content.get("thumbnail_times") or [duration * f for f in [0.1, 0.5, 0.9]]
        for index, chosen_time in enumerate(frame_times):
            asset_id = uuid.uuid5(row.id, "thumbnail-" + str(index))
            time = min(max(0, chosen_time), max(0, duration - 0.1))
            times.append(time)
            if not db.get(Asset, asset_id):
                frame = root / f"frame-{index}.png"
                run(
                    [
                        "ffmpeg",
                        "-nostdin",
                        "-v",
                        "error",
                        "-threads",
                        "2",
                        "-ss",
                        str(time),
                        "-i",
                        str(video),
                        "-frames:v",
                        "1",
                        "-vf",
                        "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2",
                        "-y",
                        str(frame),
                    ],
                    180,
                )
                with Image.open(frame) as source:
                    image = source.convert("RGBA")
                draw = ImageDraw.Draw(image)
                y = (
                    0
                    if (
                        index
                        + (
                            ["artist", "story", "group", "concert", "festival", "series"].index(
                                row.content.get("thumbnail_style", "artist")
                            )
                        )
                    )
                    % 2
                    == 1
                    else 380
                )
                draw.rectangle((0, y, 1280, y + 340), fill=(12, 18, 12, 220))
                draw.rectangle(
                    (0, y, 18, y + 340), fill=[(199, 221, 139), (229, 179, 104), (156, 193, 216)][index % 3]
                )
                text = root / f"type-{index}.png"
                entry = Entry(
                    id=uuid.uuid4(),
                    track_id=uuid.uuid4(),
                    start=0,
                    source_out=1,
                    text=row.content.get("thumbnail_text") or production.title,
                    font_size=90,
                )
                text_image(entry, text, 1200, 300, 720)
                with Image.open(text) as overlay:
                    image.alpha_composite(overlay, (40, y + 15))
                out = root / f"thumbnail-{index}.jpg"
                image.convert("RGB").save(out, quality=90, optimize=True)
                if out.stat().st_size > 2 * 1024 * 1024:
                    raise TerminalJobError("Thumbnail exceeded local 2 MiB compatibility limit")
                authorize(db, job)
                save_asset(
                    db,
                    job,
                    out,
                    f"workspaces/{job.workspace_id}/youtube/{row.id}/thumbnail-{index}.jpg",
                    asset_id,
                    "image/jpeg",
                    "youtube-thumbnail",
                )
                db.commit()
            ids.append(str(asset_id))
        captions = []
        tracks = {t["id"]: t for t in edit.content["tracks"]}
        for e in sorted(edit.content["entries"], key=lambda e: e["start"]):
            if tracks[e["track_id"]]["kind"] == "subtitle" and not tracks[e["track_id"]]["muted"]:
                captions.append(
                    {
                        "start": e["start"],
                        "end": e["start"] + (e["source_out"] - e["source_in"]) / e["speed"],
                        "text": e["text"],
                    }
                )
        markers = sorted(
            [m for m in edit.content["markers"] if m["kind"] in {"song", "chapter"}],
            key=lambda m: m["seconds"],
        )
        chapter_ready = (
            len(markers) >= 3
            and markers[0]["seconds"] == 0
            and all(
                (markers[i + 1]["seconds"] if i + 1 < len(markers) else duration) - m["seconds"] >= 10
                for i, m in enumerate(markers)
            )
        )
        chapters = "\n".join(clock(m["seconds"]) + " " + m["label"] for m in markers) if chapter_ready else ""
        credits = f"Artist: {artist.name}\nProduction: {production.title}\nCredits: see the reviewed final video and original media rights records."
        description = summary + "\n\n" + credits + ("\n\nChapters\n" + chapters if chapters else "")
        row.content = {
            **row.content,
            "title_candidates": titles,
            "title": titles[0],
            "description": description,
            "credits": credits,
            "tags": tags,
            "thumbnail_asset_ids": ids,
            "selected_thumbnail_id": ids[0],
            "thumbnail_times": dict(zip(ids, times, strict=True)),
            "captions": captions,
            "playlist_recommendation": row.content.get("series") or artist.name + " · music productions",
            "contains_synthetic_media": True,
            "made_for_kids": False,
            "rights_evidence": "Review approved source releases and the final export record " + str(final.id),
            "disclosure_note": "Review AI-generated music and realistic altered/synthetic imagery before approving disclosure.",
            "chapters": markers,
            "chapters_ready": chapter_ready,
            "shorts_suggestions": [
                {"start": m["seconds"], "duration": min(30, duration - m["seconds"]), "title": m["label"]}
                for m in (markers or [{"seconds": 0, "label": production.title}])[:12]
                if duration - m["seconds"] >= 1
            ],
            "title_method": "Local editorial suggestions from the production title, artist, language, format and supplied song context; human review required. No measured CTR claim or paid text generation.",
            "thumbnail_method": "Approved final-video frames plus deterministic Unicode typography; no fabricated scene.",
            "policy_review_links": [
                "https://support.google.com/youtube/answer/14328491",
                "https://support.google.com/youtube/answer/1311392",
            ],
        }
        authorize(db, job)
        row.status = "draft"
        db.commit()
        return {"package_id": str(row.id), "thumbnails": len(ids)}


def clip_job(identifier, attempt=None):
    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-short-") as directory:
        root = Path(directory)
        job = db.get(Job, identifier)
        job._youtube_attempt = attempt if attempt is not None else job.attempts
        authorize(db, job)
        row = db.get(YouTubeClip, identifier)
        if row.asset_id:
            return {"clip_id": str(row.id), "asset_id": str(row.asset_id)}
        final = db.get(FinalExport, row.final_export_id)
        if final.status != "approved" or final.workspace_id != job.workspace_id:
            raise TerminalJobError("Approved final export unavailable")
        source = materialize(db, final.video_asset_id, job.workspace_id, root, "source")
        s = row.settings
        out = root / "clip.mp4"
        vf = (
            "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,setsar=1"
            if s["kind"] == "short"
            else "scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2,setsar=1"
        )
        run(
            [
                "ffmpeg",
                "-nostdin",
                "-v",
                "error",
                "-threads",
                "2",
                "-filter_threads",
                "1",
                "-ss",
                str(s["start"]),
                "-i",
                str(source),
                "-t",
                str(s["duration"]),
                "-vf",
                vf,
                "-c:v",
                "libx264",
                "-threads",
                "2",
                "-preset",
                "veryfast",
                "-crf",
                "20",
                "-c:a",
                "aac",
                "-b:a",
                "192k",
                "-ar",
                "48000",
                "-ac",
                "2",
                "-map_metadata",
                "-1",
                "-movflags",
                "+faststart",
                "-y",
                str(out),
            ],
            900,
        )
        data = probe(out)
        levels = loudness(out, FinishSettings(credits_entry_id=uuid.uuid4(), source_color_reviewed=True))
        video = next(v for v in data["streams"] if v["codec_type"] == "video")
        authorize(db, job)
        save_asset(
            db,
            job,
            out,
            f"workspaces/{job.workspace_id}/youtube-clips/{row.id}.mp4",
            row.id,
            "video/mp4",
            "youtube-" + s["kind"],
        )
        row.asset_id = row.id
        row.status = "draft"
        row.report = {
            "width": video["width"],
            "height": video["height"],
            "duration_seconds": float(data["format"]["duration"]),
            "integrated_lufs": levels["input_i"],
            "true_peak_dbtp": levels["input_tp"],
            "review_required": [
                "Crop/framing, burned-in credits/subtitles and audio after re-encoding need review.",
                "YouTube determines Shorts eligibility; rights/Content ID restrictions may affect availability.",
            ],
            "source_final_export_id": str(final.id),
            "source_modified": False,
            "technical_status": "passed"
            if levels.get("input_tp") is not None
            and levels["input_tp"] < 0
            and abs(float(data["format"]["duration"]) - s["duration"]) < 0.15
            else "failed",
        }
        db.commit()
        return {"clip_id": str(row.id), "asset_id": str(row.asset_id)}


def snapshot(row, remote):
    row.remote_status = {
        "id": remote["id"],
        "snippet": remote.get("snippet", {}),
        "status": remote.get("status", {}),
        "processingDetails": remote.get("processingDetails", {}),
        "statistics": remote.get("statistics", {}),
        "observed_at": datetime.now(timezone.utc).isoformat(),
    }


def publication_job(identifier, attempt=None):
    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-upload-") as directory:
        root = Path(directory)
        job = db.get(Job, identifier)
        job._youtube_attempt = attempt if attempt is not None else job.attempts
        authorize(db, job)
        row = db.get(YouTubeRelease, identifier)
        if row.status in {"published", "private", "unlisted", "scheduled"}:
            return {"release_id": str(row.id), "video_id": row.remote_video_id}
        if row.status in {"cancelled", "uncertain"} or not row.approved_at:
            raise TerminalJobError("Publication is cancelled, uncertain or unapproved")
        channel = db.get(YouTubeChannel, row.channel_id)
        pack = db.get(YouTubePackage, row.package_id)
        if (
            channel.workspace_id != job.workspace_id
            or pack.workspace_id != job.workspace_id
            or pack.status != "approved"
        ):
            raise TerminalJobError("Publication workspace or editorial approval unavailable")
        request = ReleaseRequest.model_validate(row.plan["request"])
        cp = dict(row.checkpoint)
        stage = cp.get("stage", "new")
        try:
            token = yt.access_token(db, channel)
            authorize(db, job)
            if request.action == "update" and stage == "new":
                existing = yt.remote_video(token, row.remote_video_id, channel.youtube_id)
                if request.publish_at and existing.get("status", {}).get("privacyStatus") != "private":
                    raise yt.YouTubeError(
                        "Only a never-published private video can be scheduled; inspect YouTube Studio"
                    )
                cp["stage"] = "uploaded"
                stage = "uploaded"
            if stage == "init_sent":
                row.status = "uncertain"
                row.error = (
                    "Upload session creation is uncertain; reconcile before authorizing any new upload"
                )
                db.commit()
                raise TerminalJobError(row.error)
            if stage == "new":
                mine = yt.mine(token)
                if len(mine) != 1 or mine[0]["id"] != channel.youtube_id:
                    raise yt.YouTubeError(
                        "Reconnect with the exact intended channel selected; this grant is not uniquely bound to the target upload channel"
                    )
                final = db.get(FinalExport, pack.final_export_id)
                asset = db.get(
                    Asset, db.get(YouTubeClip, row.clip_id).asset_id if row.clip_id else final.video_asset_id
                )
                if final.status != "approved" or (
                    row.clip_id and db.get(YouTubeClip, row.clip_id).status != "approved"
                ):
                    raise TerminalJobError("Approved final/clip is unavailable")
                authorize(db, job)
                row.checkpoint = {
                    **cp,
                    "stage": "init_sent",
                    "size": asset.size,
                    "source_asset_id": str(asset.id),
                }
                row.status = "uploading"
                db.commit()
                body = {
                    "snippet": {
                        "title": row.plan["title"],
                        "description": row.plan["description"],
                        "tags": row.plan["tags"],
                        "categoryId": "10",
                        "defaultLanguage": row.plan["language"],
                    },
                    "status": {
                        "privacyStatus": "private",
                        "selfDeclaredMadeForKids": row.plan["made_for_kids"],
                        "containsSyntheticMedia": row.plan["contains_synthetic_media"],
                    },
                }
                authorize(db, job)
                url = yt.upload_start(token, body, asset.size)
                authorize(db, job)
                cp = {**row.checkpoint, "stage": "uploading", "session": yt.seal({"url": url}), "offset": 0}
                row.checkpoint = cp
                db.commit()
                raise YouTubePending()
            if stage == "uploading":
                url = yt.unseal(cp["session"])["url"]
                size = cp["size"]
                progress = yt.upload_put(token, url, size)
                if progress.get("video_id"):
                    row.remote_video_id = progress["video_id"]
                    cp = {
                        **cp,
                        "stage": "uploaded",
                        "offset": size,
                        "processing_started_at": datetime.now(timezone.utc).isoformat(),
                    }
                else:
                    path = materialize(
                        db, uuid.UUID(cp["source_asset_id"]), job.workspace_id, root, "upload-source"
                    )
                    offset = progress["offset"]
                    with path.open("rb") as source:
                        for _ in range(16):
                            authorize(db, job)
                            source.seek(offset)
                            data = source.read(8 * 1024 * 1024)
                            if not data:
                                raise yt.YouTubeError("Server upload offset does not match the source")
                            result = yt.upload_put(token, url, size, data, offset)
                            if result.get("video_id"):
                                row.remote_video_id = result["video_id"]
                                cp = {
                                    **cp,
                                    "stage": "uploaded",
                                    "offset": size,
                                    "processing_started_at": datetime.now(timezone.utc).isoformat(),
                                }
                                break
                            if result["offset"] <= offset:
                                raise yt.YouTubeError(
                                    "Upload made no progress; resume after checking the connection"
                                )
                            offset = result["offset"]
                            cp = {**cp, "offset": offset}
                            row.checkpoint = cp
                            db.commit()
                authorize(db, job)
                row.checkpoint = cp
                db.commit()
                raise YouTubePending()
            remote = yt.remote_video(token, row.remote_video_id, channel.youtube_id)
            snapshot(row, remote)
            processing = remote.get("processingDetails", {}).get("processingStatus")
            if processing in {"failed", "terminated"} or remote.get("status", {}).get("uploadStatus") in {
                "failed",
                "rejected",
                "deleted",
            }:
                raise yt.YouTubeError(
                    "YouTube processing/review rejected this upload; inspect YouTube Studio"
                )
            if processing not in {"succeeded", None}:
                started = datetime.fromisoformat(cp.get("processing_started_at", row.approved_at.isoformat()))
                if datetime.now(timezone.utc) - started > timedelta(hours=24):
                    raise yt.YouTubeError(
                        "YouTube processing exceeded 24 hours; inspect Studio and resume later"
                    )
                row.checkpoint = cp
                db.commit()
                raise ProcessingPending()
            if not cp.get("metadata_done"):
                authorize(db, job)
                yt.request(
                    token,
                    "PUT",
                    "/youtube/v3/videos",
                    params={"part": "snippet"},
                    json={
                        "id": row.remote_video_id,
                        "snippet": {
                            "title": row.plan["title"],
                            "description": row.plan["description"],
                            "tags": row.plan["tags"],
                            "categoryId": "10",
                            "defaultLanguage": row.plan["language"],
                        },
                    },
                )
                cp["metadata_done"] = True
                row.checkpoint = cp
                db.commit()
                raise YouTubePending()
            if not cp.get("thumbnail_done"):
                asset = db.get(Asset, uuid.UUID(row.plan["thumbnail_asset_id"]))
                path = materialize(db, asset.id, job.workspace_id, root, "thumbnail")
                authorize(db, job)
                yt.request(
                    token,
                    "POST",
                    "/upload/youtube/v3/thumbnails/set",
                    params={"videoId": row.remote_video_id, "uploadType": "media"},
                    content=path.read_bytes(),
                    headers={"Content-Type": "image/jpeg"},
                )
                cp["thumbnail_done"] = True
                row.checkpoint = cp
                db.commit()
                raise YouTubePending()
            if row.plan["captions_vtt"] and not cp.get("captions_done"):
                name = "Studio " + str(row.package_id)
                items = (
                    yt.request(
                        token,
                        "GET",
                        "/youtube/v3/captions",
                        params={"part": "snippet", "videoId": row.remote_video_id},
                    )
                    .json()
                    .get("items", [])
                )
                exists = next(
                    (
                        item
                        for item in items
                        if item["snippet"].get("name") == name
                        and item["snippet"].get("language") == row.plan["language"]
                    ),
                    None,
                )
                if not exists:
                    if cp.get("captions_sent"):
                        raise yt.YouTubeError(
                            "Caption insertion is uncertain; verify the existing caption track in YouTube Studio before reconciliation"
                        )
                    cp["captions_sent"] = True
                    row.checkpoint = cp
                    db.commit()
                    authorize(db, job)
                    boundary = "studio_" + uuid.uuid4().hex
                    metadata = json.dumps(
                        {
                            "snippet": {
                                "videoId": row.remote_video_id,
                                "language": row.plan["language"],
                                "name": name,
                                "isDraft": False,
                            }
                        }
                    )
                    payload = (
                        f"--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n"
                        + metadata
                        + f"\r\n--{boundary}\r\nContent-Type: text/vtt; charset=UTF-8\r\n\r\n"
                        + row.plan["captions_vtt"]
                        + f"\r\n--{boundary}--\r\n"
                    ).encode()
                    yt.request(
                        token,
                        "POST",
                        "/upload/youtube/v3/captions",
                        params={"part": "snippet", "uploadType": "multipart"},
                        content=payload,
                        headers={"Content-Type": "multipart/related; boundary=" + boundary},
                    )
                cp["captions_done"] = True
                row.checkpoint = cp
                db.commit()
                raise YouTubePending()
            if request.playlist_id and not cp.get("playlist_done"):
                playlists = (
                    yt.request(
                        token,
                        "GET",
                        "/youtube/v3/playlists",
                        params={"part": "snippet", "id": request.playlist_id},
                    )
                    .json()
                    .get("items", [])
                )
                if not playlists or playlists[0]["snippet"]["channelId"] != channel.youtube_id:
                    raise yt.YouTubeError("Playlist does not belong to the selected channel")
                items = (
                    yt.request(
                        token,
                        "GET",
                        "/youtube/v3/playlistItems",
                        params={
                            "part": "id",
                            "playlistId": request.playlist_id,
                            "videoId": row.remote_video_id,
                            "maxResults": 50,
                        },
                    )
                    .json()
                    .get("items", [])
                )
                if not items:
                    if cp.get("playlist_sent"):
                        raise yt.YouTubeError(
                            "Playlist insertion is uncertain; verify membership in YouTube Studio before reconciliation"
                        )
                    cp["playlist_sent"] = True
                    row.checkpoint = cp
                    db.commit()
                    authorize(db, job)
                    yt.request(
                        token,
                        "POST",
                        "/youtube/v3/playlistItems",
                        params={"part": "snippet"},
                        json={
                            "snippet": {
                                "playlistId": request.playlist_id,
                                "resourceId": {"kind": "youtube#video", "videoId": row.remote_video_id},
                            }
                        },
                    )
                cp["playlist_done"] = True
                row.checkpoint = cp
                db.commit()
                raise YouTubePending()
            if (request.privacy != "private" or request.publish_at) and not yt.config().allow_public:
                raise yt.YouTubeError(
                    "Public operations were disabled; re-enable only after reviewing channel/project eligibility"
                )
            if request.publish_at and request.publish_at <= datetime.now(timezone.utc) + timedelta(
                seconds=60
            ):
                raise yt.YouTubeError(
                    "Scheduled time is too close or has passed; create a new release approval. Automatic immediate public publishing is blocked."
                )
            authorize(db, job)
            cp["stage"] = "visibility_sent"
            row.checkpoint = cp
            db.commit()
            state = {
                "privacyStatus": request.privacy,
                "selfDeclaredMadeForKids": row.plan["made_for_kids"],
                "containsSyntheticMedia": row.plan["contains_synthetic_media"],
            }
            if request.publish_at:
                state["publishAt"] = request.publish_at.isoformat()
            yt.request(
                token,
                "PUT",
                "/youtube/v3/videos",
                params={"part": "status"},
                json={"id": row.remote_video_id, "status": state},
            )
            actual = yt.remote_video(token, row.remote_video_id, channel.youtube_id)
            authorize(db, job)
            snapshot(row, actual)
            if request.publish_at:
                if actual.get("status", {}).get("privacyStatus") != "private" or not actual.get(
                    "status", {}
                ).get("publishAt"):
                    raise yt.YouTubeError("YouTube did not confirm the requested publication schedule")
                confirmed = datetime.fromisoformat(actual["status"]["publishAt"].replace("Z", "+00:00"))
                if abs((confirmed - request.publish_at).total_seconds()) > 1:
                    raise yt.YouTubeError(
                        "YouTube returned a different scheduled time; inspect the actual publication status"
                    )
                row.status = "scheduled"
            else:
                if actual.get("status", {}).get("privacyStatus") != request.privacy:
                    raise yt.YouTubeError(
                        "YouTube did not confirm the requested privacy; inspect project audit/channel restrictions"
                    )
                row.status = "published" if request.privacy == "public" else request.privacy
            row.checkpoint = {**cp, "stage": "completed"}
            row.error = None
            db.commit()
            return {"release_id": str(row.id), "video_id": row.remote_video_id, "status": row.status}
        except (yt.YouTubeError, httpx.HTTPError) as error:
            db.rollback()
            row = db.get(YouTubeRelease, identifier)
            if row is None or row.status == "cancelled":
                raise TerminalJobError("Publication cancelled or connected channel data removed") from None
            cp = row.checkpoint
            uncertain = (
                cp.get("stage") == "init_sent"
                or (cp.get("captions_sent") and not cp.get("captions_done"))
                or (cp.get("playlist_sent") and not cp.get("playlist_done"))
            )
            row.status = "uncertain" if uncertain else "needs_attention"
            row.error = (
                str(error)
                if isinstance(error, yt.YouTubeError)
                else "YouTube transport interrupted; resume its known upload checkpoint or reconcile uncertain writes"
            )
            db.commit()
            raise TerminalJobError(row.error) from None


def sync_job(identifier, attempt=None):
    with Session(engine()) as db:
        job = db.get(Job, identifier)
        job._youtube_attempt = attempt if attempt is not None else job.attempts
        authorize(db, job)
        row = db.get(YouTubeRelease, uuid.UUID(job.payload["release_id"]))
        channel = db.get(YouTubeChannel, row.channel_id)
        if row.workspace_id != job.workspace_id:
            raise TerminalJobError("Publication is outside this workspace")
        token = yt.access_token(db, channel)
        remote = yt.remote_video(token, row.remote_video_id, channel.youtube_id)
        authorize(db, job)
        snapshot(row, remote)
        if row.status in {"scheduled", "published", "private", "unlisted"}:
            privacy = remote.get("status", {}).get("privacyStatus")
            row.status = (
                "scheduled"
                if privacy == "private" and remote.get("status", {}).get("publishAt")
                else "published"
                if privacy == "public"
                else privacy
                if privacy in {"private", "unlisted"}
                else row.status
            )
        if row.status == "needs_attention" and row.checkpoint.get("stage") == "visibility_sent":
            plan = ReleaseRequest.model_validate(row.plan["request"])
            state = remote.get("status", {})
            privacy = state.get("privacyStatus")
            confirmed = None
            if plan.publish_at:
                remote_time = state.get("publishAt")
                if (
                    privacy == "private"
                    and remote_time
                    and abs(
                        (
                            datetime.fromisoformat(remote_time.replace("Z", "+00:00")) - plan.publish_at
                        ).total_seconds()
                    )
                    <= 1
                ):
                    confirmed = "scheduled"
                elif privacy == "public" and datetime.now(timezone.utc) >= plan.publish_at:
                    confirmed = "published"
            elif privacy == plan.privacy:
                confirmed = "published" if privacy == "public" else privacy
            if confirmed:
                original = db.get(Job, row.id)
                if original.status != "running":
                    row.status = confirmed
                    row.error = None
                    row.checkpoint = {**row.checkpoint, "stage": "completed"}
                    original.status = "succeeded"
                    original.error = None
                    original.lease_until = None
                    original.result = {
                        "release_id": str(row.id),
                        "video_id": row.remote_video_id,
                        "confirmed_by_status_sync": True,
                    }
        db.commit()
        return {"release_id": str(row.id), "status": row.status}


def analytics_job(identifier, attempt=None):
    with Session(engine()) as db:
        job = db.get(Job, identifier)
        job._youtube_attempt = attempt if attempt is not None else job.attempts
        authorize(db, job)
        channel = db.get(YouTubeChannel, uuid.UUID(job.payload["channel_id"]))
        if channel.workspace_id != job.workspace_id:
            raise TerminalJobError("Analytics channel is outside this workspace")
        token = yt.access_token(db, channel)
        p = job.payload
        if p.get("video_id"):
            yt.remote_video(token, p["video_id"], channel.youtube_id)
        report = yt.analytics(
            token,
            channel.youtube_id,
            p["start_date"],
            p["end_date"],
            p.get("video_id"),
            p.get("retention", False),
        )
        authorize(db, job)
        if not db.get(YouTubeAnalytics, identifier):
            db.add(
                YouTubeAnalytics(
                    id=identifier,
                    channel_id=channel.id,
                    workspace_id=job.workspace_id,
                    created_by_user_id=job.created_by_user_id,
                    report=report,
                )
            )
        db.commit()
        return {"analytics_id": str(identifier)}
