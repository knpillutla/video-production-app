import json
import uuid
from datetime import datetime, timedelta, timezone

from test_phase2 import approved_band, create_production
from test_security import people  # noqa: F401
from test_song_videos import png, setup_video

from musicstudio.models import (
    Asset,
    EditVersion,
    FinalExport,
    Production,
    SongVideo,
    SongVideoImage,
    YouTubeChannel,
    YouTubePackage,
    YouTubeRelease,
)
from musicstudio.storage import checksum, storage


def save_asset(db, access, name, body, media_type):
    identifier = uuid.uuid4()
    key = f"workspaces/{access.workspace_id}/workflow-test/{identifier}.{name}"
    storage().put(key, body)
    row = Asset(
        id=identifier,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        logical_key=key,
        checksum=checksum(body),
        size=len(body),
        media_type=media_type,
        source="test-workflow",
    )
    db.add(row)
    db.flush()
    return row


def stages(client, auth, song):
    r = client.get(f"/api/v1/songs/{song['id']}/workflow", headers=auth)
    assert r.status_code == 200, r.text
    return {s["key"]: s for s in r.json()["stages"]}


def test_song_flow_tracks_partial_images_audio_video_and_previews(
    client, auth, db, access, tmp_path, monkeypatch
):
    song, version, proposal = setup_video(client, auth, tmp_path, monkeypatch, 2, "anime")
    initial = stages(client, auth, song)
    assert initial["song"]["complete"] and initial["audio"]["complete"]
    assert (
        not initial["images"]["complete"]
        and not initial["video"]["complete"]
        and not initial["youtube"]["complete"]
    )
    picture1 = save_asset(db, access, "png", png("red"), "image/png")
    row = db.get(SongVideo, uuid.UUID(proposal["id"]))
    db.add(
        SongVideoImage(
            workspace_id=access.workspace_id, song_video_id=row.id, asset_id=picture1.id, position=0
        )
    )
    db.commit()
    partial = stages(client, auth, song)
    assert not partial["images"]["complete"]
    first = next(a for a in partial["images"]["artifacts"] if a["kind"] == "image")
    assert client.get("/api/v1" + first["media_url"], headers=auth).content == png("red")
    picture2 = save_asset(db, access, "png", png("blue"), "image/png")
    video = save_asset(db, access, "mp4", b"local-video-artifact", "video/mp4")
    db.add(
        SongVideoImage(
            workspace_id=access.workspace_id, song_video_id=row.id, asset_id=picture2.id, position=1
        )
    )
    row.status = "ready"
    row.video_asset_id = video.id
    db.commit()
    complete = stages(client, auth, song)
    assert complete["images"]["complete"] and complete["video"]["complete"]
    assert len([a for a in complete["images"]["artifacts"] if a["kind"] == "image"]) == 2
    unrelated = save_asset(db, access, "png", png("lime"), "image/png")
    db.commit()
    assert (
        client.get(f"/api/v1/songs/{song['id']}/workflow/assets/{unrelated.id}", headers=auth).status_code
        == 404
    )


def test_youtube_draft_is_gray_and_published_release_is_green_without_credentials(
    client, auth, db, access, tmp_path, monkeypatch
):
    song, version, proposal = setup_video(client, auth, tmp_path, monkeypatch)
    artist, identity = approved_band(client, auth, count=1)
    production = create_production(client, auth, artist, identity)
    p = db.get(Production, uuid.UUID(production["id"]))
    p.song_version_id = uuid.UUID(version["id"])
    common = {"workspace_id": access.workspace_id, "created_by_user_id": access.user_id}
    edit = EditVersion(production_id=p.id, version=1, status="draft", content={}, **common)
    db.add(edit)
    db.flush()
    export = FinalExport(
        production_id=p.id,
        edit_id=edit.id,
        version=1,
        status="needs_review",
        settings={},
        report={},
        checkpoint={},
        review={},
        **common,
    )
    db.add(export)
    db.flush()
    package = YouTubePackage(
        production_id=p.id,
        final_export_id=export.id,
        version=1,
        status="draft",
        content={"title": "Original video", "description": "Original song", "tags": ["French song"]},
        **common,
    )
    db.add(package)
    channel = YouTubeChannel(
        youtube_id="channel-fixture",
        title="Test channel",
        credentials="PRIVATE_CREDENTIALS_MUST_NOT_APPEAR",
        scopes=[],
        details={},
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
        **common,
    )
    db.add(channel)
    db.flush()
    release = YouTubeRelease(
        package_id=package.id,
        production_id=p.id,
        channel_id=channel.id,
        status="draft",
        plan={},
        checkpoint={},
        remote_status={},
        **common,
    )
    db.add(release)
    db.commit()
    assert not stages(client, auth, song)["youtube"]["complete"]
    release.remote_video_id = "abcdefghijk"
    release.status = "published"
    db.commit()
    result = stages(client, auth, song)
    assert result["youtube"]["complete"]
    assert "PRIVATE_CREDENTIALS" not in json.dumps(result)
    assert any(
        a.get("youtube_url") == "https://www.youtube.com/watch?v=abcdefghijk"
        for a in result["youtube"]["artifacts"]
    )


def test_song_workflow_is_scoped_to_workspace(client, auth, people, tmp_path, monkeypatch):  # noqa: F811
    song, version, row = setup_video(client, auth, tmp_path, monkeypatch)
    assert client.get(f"/api/v1/songs/{song['id']}/workflow", headers=people[1][2]).status_code == 404
