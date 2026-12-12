import io
import json
import uuid
from datetime import datetime, timedelta, timezone
from urllib.parse import parse_qs, urlsplit

import httpx
import pytest
from cryptography.fernet import Fernet
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from test_phase6 import prepare
from test_security import people  # noqa:F401

from musicstudio import youtube_client as yt
from musicstudio.config import settings
from musicstudio.models import (
    Asset,
    FinalExport,
    Job,
    Membership,
    YouTubeChannel,
)
from musicstudio.tasks import execute


def configure(tmp_path, monkeypatch, public=False):
    path = tmp_path / "youtube.json"
    data = {
        "services": {
            "youtube_oauth": {
                "client_id": "test-client",
                "client_secret": "test-secret",
                "token_encryption_key": Fernet.generate_key().decode(),
                "allow_public": public,
            }
        }
    }
    path.write_text(json.dumps(data))
    monkeypatch.setattr(settings(), "provider_config_file", str(path))
    return path, data


def fixture(client, auth, db, tmp_path, language="en"):
    p, clip, edit, opts = prepare(client, auth, tmp_path)
    original = db.get(Asset, uuid.UUID(clip["asset_id"]))
    final = FinalExport(
        production_id=uuid.UUID(p["id"]),
        edit_id=uuid.UUID(edit["id"]),
        workspace_id=original.workspace_id,
        created_by_user_id=original.created_by_user_id,
        version=1,
        status="approved",
        settings=opts,
        report={"technical_status": "passed", "video": {"width": 320, "height": 180, "duration_seconds": 2}},
        video_asset_id=original.id,
        audio_asset_id=original.id,
        approved_at=datetime.now(timezone.utc),
        approved_by_user_id=original.created_by_user_id,
    )
    db.add(final)
    db.commit()
    channel = YouTubeChannel(
        workspace_id=original.workspace_id,
        created_by_user_id=original.created_by_user_id,
        youtube_id="UCfixture",
        title="Authorized test channel",
        credentials=yt.seal({"access_token": "secret-access", "refresh_token": "secret-refresh"}),
        scopes=yt.SCOPES,
        expires_at=datetime.now(timezone.utc) + timedelta(hours=1),
    )
    db.add(channel)
    db.commit()
    result = client.post(
        f"/api/v1/productions/{p['id']}/youtube/packages",
        headers=auth,
        json={
            "final_export_id": str(final.id),
            "language": language,
            "series": "Test sessions",
            "episode": "Episode 1",
        },
    )
    assert result.status_code == 201, result.text
    execute(result.json()["id"])
    pack = client.get(f"/api/v1/youtube/packages/{result.json()['id']}", headers=auth).json()
    assert pack["status"] == "draft", pack
    return p, final, channel, pack


def approve_pack(client, auth, pack):
    r = client.post(
        f"/api/v1/youtube/packages/{pack['id']}/approve",
        headers=auth,
        json={
            "rights_reviewed": True,
            "disclosure_reviewed": True,
            "accurate_metadata_thumbnails": True,
            "captions_credits_reviewed": True,
            "note": "Checked licensing, disclosure, captions and exact editorial assets",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def release(client, auth, pack, channel, **kwargs):
    r = client.post(
        "/api/v1/youtube/releases",
        headers=auth,
        json={"package_id": pack["id"], "channel_id": str(channel.id), **kwargs},
    )
    assert r.status_code == 201, r.text
    return r.json()


def approve_release(client, auth, row):
    r = client.post(
        f"/api/v1/youtube/releases/{row['id']}/approve",
        headers=auth,
        json={
            "acknowledge_external_write": True,
            "channel_visibility_schedule_reviewed": True,
            "rights_disclosure_reviewed": True,
            "note": "Approve this exact target channel, metadata and private upload",
        },
    )
    assert r.status_code == 200, r.text


class Google:
    def __init__(self):
        self.calls = []
        self.done = False
        self.privacy = "private"
        self.publish_at = None
        self.lose_chunk = False
        self.lose_init = False

    def respond(self, r):
        self.calls.append(r)
        path = r.url.path
        if path == "/token":
            return httpx.Response(
                200,
                json={
                    "access_token": "fresh-secret",
                    "refresh_token": "fresh-refresh",
                    "expires_in": 3600,
                    "scope": " ".join(yt.SCOPES),
                },
            )
        if path.endswith("/channels"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": "UCfixture",
                            "snippet": {"title": "Authorized test channel"},
                            "contentDetails": {},
                        }
                    ]
                },
            )
        if path == "/upload/youtube/v3/videos" and r.method == "POST":
            assert json.loads(r.content)["status"]["privacyStatus"] == "private"
            if self.lose_init:
                raise httpx.ReadTimeout("lost init")
            return httpx.Response(
                200,
                headers={
                    "Location": "https://www.googleapis.com/upload/youtube/v3/videos?upload_id=private-upload-secret"
                },
            )
        if path == "/upload/youtube/v3/videos" and r.method == "PUT":
            if r.headers["content-range"].startswith("bytes */"):
                return httpx.Response(200, json={"id": "video_test"}) if self.done else httpx.Response(308)
            self.done = True
            if self.lose_chunk:
                self.lose_chunk = False
                raise httpx.ReadTimeout("lost final response")
            return httpx.Response(201, json={"id": "video_test"})
        if path.endswith("/videos") and r.method == "PUT":
            data = json.loads(r.content)
            if "status" in data:
                self.privacy = data["status"]["privacyStatus"]
                self.publish_at = data["status"].get("publishAt")
            return httpx.Response(200, json={"id": "video_test"})
        if path.endswith("/videos"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "id": r.url.params.get("id", "video_test"),
                            "snippet": {"channelId": "UCfixture", "title": "Test"},
                            "status": {
                                "privacyStatus": self.privacy,
                                **({"publishAt": self.publish_at} if self.publish_at else {}),
                            },
                            "processingDetails": {"processingStatus": "succeeded"},
                            "statistics": {"viewCount": "5"},
                        }
                    ]
                },
            )
        if path.endswith("/thumbnails/set"):
            assert r.content.startswith(b"\xff\xd8")
            return httpx.Response(200, json={"items": []})
        if path.endswith("/reports"):
            return httpx.Response(
                200, json={"columnHeaders": [{"name": "day"}, {"name": "views"}], "rows": [["2026-11-01", 5]]}
            )
        if path.endswith("/revoke"):
            return httpx.Response(200)
        return httpx.Response(200, json={"items": []})


def mock_google(monkeypatch, google):
    original = httpx.Client
    monkeypatch.setattr(
        httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(google.respond), **kw)
    )


def finish_release(client, auth, row):
    for _ in range(15):
        execute(row["id"])
        job = client.get(f"/api/v1/jobs/{row['id']}", headers=auth).json()
        if job["status"] in {"failed", "succeeded"}:
            break
    return client.get("/api/v1/youtube/releases", headers=auth).json()["items"][0], job


@pytest.mark.parametrize("language", ["te", "ta", "hi", "en"])
def test_local_editorial_packages_unicode_and_immutable_approval(
    client, auth, db, tmp_path, monkeypatch, language
):
    configure(tmp_path, monkeypatch)
    p, final, channel, pack = fixture(client, auth, db, tmp_path, language)
    assert len(pack["content"]["title_candidates"]) == 6 and len(pack["content"]["thumbnail_asset_ids"]) == 3
    assert pack["content"]["language"] == language
    for identifier in pack["content"]["thumbnail_asset_ids"]:
        r = client.get(
            f"/api/v1/youtube/packages/{pack['id']}/asset/{identifier}?workspace_id={channel.workspace_id}",
            headers=auth,
        )
        assert r.status_code == 200 and r.content.startswith(b"\xff\xd8")
    downloaded = client.get(f"/api/v1/youtube/packages/{pack['id']}/download", headers=auth)
    import zipfile

    with zipfile.ZipFile(io.BytesIO(downloaded.content)) as archive:
        assert (
            "captions.vtt" in archive.namelist()
            and "quality-report.json" in archive.namelist()
            and len([n for n in archive.namelist() if n.endswith(".jpg")]) == 3
        )
    approve_pack(client, auth, pack)
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE youtube_packages SET content='{}' WHERE id=:id"), {"id": pack["id"]})
        db.commit()
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(
            text("UPDATE media_assets SET checksum='bad' WHERE id=:id"),
            {"id": pack["content"]["selected_thumbnail_id"]},
        )
        db.commit()
    db.rollback()


def test_explicit_private_publication_resumable_and_no_duplicate(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    p, final, channel, pack = fixture(client, auth, db, tmp_path)
    approve_pack(client, auth, pack)
    google = Google()
    mock_google(monkeypatch, google)
    row = release(client, auth, pack, channel)
    assert not google.calls and not db.get(Job, uuid.UUID(row["id"]))
    assert (
        client.post(f"/api/v1/youtube/releases/{row['id']}/approve", headers=auth, json={}).status_code == 422
    )
    approve_release(client, auth, row)
    result, job = finish_release(client, auth, row)
    assert job["status"] == "succeeded", job
    assert result["status"] == "private" and result["remote_video_id"] == "video_test"
    assert "secret-access" not in json.dumps(result) and "private-upload-secret" not in json.dumps(result)
    execute(row["id"])
    assert (
        len([r for r in google.calls if r.method == "POST" and r.url.path == "/upload/youtube/v3/videos"])
        == 1
    )
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE youtube_releases SET plan='{}' WHERE id=:id"), {"id": row["id"]})
        db.commit()
    db.rollback()
    channels = client.get("/api/v1/youtube/channels", headers=auth)
    assert "secret-refresh" not in channels.text and "credentials" not in channels.text


def test_interrupted_final_chunk_resumes_existing_session(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    _, _, channel, pack = fixture(client, auth, db, tmp_path)
    approve_pack(client, auth, pack)
    google = Google()
    google.lose_chunk = True
    mock_google(monkeypatch, google)
    row = release(client, auth, pack, channel)
    approve_release(client, auth, row)
    result, job = finish_release(client, auth, row)
    assert result["status"] == "needs_attention" and job["status"] == "failed"
    assert client.post(f"/api/v1/youtube/releases/{row['id']}/resume", headers=auth).status_code == 200
    result, job = finish_release(client, auth, row)
    assert result["status"] == "private" and job["status"] == "succeeded"
    assert (
        len([r for r in google.calls if r.method == "POST" and r.url.path == "/upload/youtube/v3/videos"])
        == 1
    )


def test_uncertain_session_never_restarts_and_public_is_gated(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    _, _, channel, pack = fixture(client, auth, db, tmp_path)
    approve_pack(client, auth, pack)
    public = release(client, auth, pack, channel, privacy="public")
    assert (
        client.post(
            f"/api/v1/youtube/releases/{public['id']}/approve",
            headers=auth,
            json={
                "acknowledge_external_write": True,
                "channel_visibility_schedule_reviewed": True,
                "rights_disclosure_reviewed": True,
                "note": "Reviewed public visibility and rights",
            },
        ).status_code
        == 409
    )
    google = Google()
    google.lose_init = True
    mock_google(monkeypatch, google)
    row = release(client, auth, pack, channel)
    approve_release(client, auth, row)
    result, job = finish_release(client, auth, row)
    assert result["status"] == "uncertain"
    assert client.post(f"/api/v1/youtube/releases/{row['id']}/resume", headers=auth).status_code == 409
    execute(row["id"])
    assert (
        len([r for r in google.calls if r.method == "POST" and r.url.path == "/upload/youtube/v3/videos"])
        == 1
    )


def test_shorts_are_real_video_and_need_review(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    _, final, channel, pack = fixture(client, auth, db, tmp_path)
    response = client.post(
        f"/api/v1/exports/{final.id}/youtube/clips",
        headers=auth,
        json={"start": 0, "duration": 1, "kind": "short", "title": "Test short"},
    )
    assert response.status_code == 201, response.text
    execute(response.json()["id"])
    clips = client.get(f"/api/v1/productions/{pack['production_id']}/youtube/clips", headers=auth).json()
    clip = clips[0]
    assert clip["status"] == "draft", clip
    assert (
        clip["report"]["width"] == 720
        and clip["report"]["height"] == 1280
        and clip["report"]["source_modified"] is False
    )
    assert (
        client.post(
            f"/api/v1/youtube/clips/{clip['id']}/approve",
            headers=auth,
            json={"framing_audio_rights_reviewed": True, "note": "Reviewed exact framing, audio and rights"},
        ).status_code
        == 200
    )
    r = client.get(
        f"/api/v1/youtube/clips/{clip['id']}/play?workspace_id={channel.workspace_id}",
        headers={**auth, "Range": "bytes=0-99"},
    )
    assert r.status_code == 206


def test_actual_analytics_rows_not_invented(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    _, _, channel, _ = fixture(client, auth, db, tmp_path)
    google = Google()
    mock_google(monkeypatch, google)
    response = client.post(
        f"/api/v1/youtube/channels/{channel.id}/analytics",
        headers=auth,
        json={"start_date": "2026-11-01", "end_date": "2026-11-02"},
    )
    assert response.status_code == 202, response.text
    execute(response.json()["job_id"])
    report = client.get(f"/api/v1/youtube/channels/{channel.id}/analytics", headers=auth).json()[0]["report"]
    assert report["rows"] == [["2026-11-01", 5]] and report["ctr"] is None and report["impressions"] is None
    assert not any(r.method != "GET" for r in google.calls)


def test_oauth_pkce_single_use_state_and_encrypted_tokens(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    google = Google()
    mock_google(monkeypatch, google)
    assert client.post("/api/v1/youtube/connect", headers=auth).status_code == 400
    started = client.post("/api/v1/youtube/connect?privacy_accepted=true", headers=auth)
    assert started.status_code == 200, started.text
    params = parse_qs(urlsplit(started.json()["authorization_url"]).query)
    assert params["code_challenge_method"] == ["S256"] and params["access_type"] == ["offline"]
    url = "/api/v1/youtube/oauth/callback?state=" + params["state"][0] + "&code=authorized-code"
    response = client.get(url, headers=auth, follow_redirects=False)
    assert response.status_code == 303, response.text
    channel = db.scalar(select(YouTubeChannel))
    assert channel and "fresh-secret" not in channel.credentials
    assert yt.unseal(channel.credentials)["access_token"] == "fresh-secret"
    assert client.get(url, headers=auth, follow_redirects=False).status_code == 400


def test_channel_and_publication_tenant_permissions(client, db, tmp_path, monkeypatch, people):  # noqa:F811
    configure(tmp_path, monkeypatch)
    (_, wa, ha), (ub, wb, hb) = people
    _, _, channel, pack = fixture(client, ha, db, tmp_path)
    approve_pack(client, ha, pack)
    row = release(client, ha, pack, channel)
    assert client.get(f"/api/v1/youtube/packages/{pack['id']}", headers=hb).status_code == 404
    assert client.get(f"/api/v1/youtube/packages/{pack['id']}/download", headers=hb).status_code == 404
    assert (
        client.get(
            f"/api/v1/youtube/packages/{pack['id']}/asset/{pack['content']['selected_thumbnail_id']}?workspace_id={wa}",
            headers=hb,
        ).status_code
        == 404
    )
    db.add(Membership(workspace_id=wa, user_id=ub, role="viewer"))
    db.commit()
    viewer = {**hb, "X-Workspace-ID": str(wa)}
    assert client.post("/api/v1/youtube/connect", headers=viewer).status_code == 403
    assert (
        client.post(
            f"/api/v1/youtube/releases/{row['id']}/approve",
            headers=viewer,
            json={
                "acknowledge_external_write": True,
                "channel_visibility_schedule_reviewed": True,
                "rights_disclosure_reviewed": True,
                "note": "Viewer cannot authorize writes",
            },
        ).status_code
        == 403
    )
    assert (
        client.get("/api/v1/youtube/releases", headers={**hb, "X-Workspace-ID": str(wb)}).json()["total"] == 0
    )


@pytest.mark.parametrize("mode", ["public", "schedule", "update"])
def test_public_schedule_and_owned_metadata_updates_are_explicit(
    client, auth, db, tmp_path, monkeypatch, mode
):
    configure(tmp_path, monkeypatch, public=True)
    _, _, channel, pack = fixture(client, auth, db, tmp_path)
    approve_pack(client, auth, pack)
    google = Google()
    mock_google(monkeypatch, google)
    options = (
        {"privacy": "public"}
        if mode == "public"
        else {"publish_at": (datetime.now(timezone.utc) + timedelta(days=1)).isoformat()}
        if mode == "schedule"
        else {"action": "update", "existing_video_id": "video_test", "privacy": "unlisted"}
    )
    row = release(client, auth, pack, channel, **options)
    assert not google.calls
    approve_release(client, auth, row)
    result, job = finish_release(client, auth, row)
    assert job["status"] == "succeeded", job
    assert result["status"] == {"public": "published", "schedule": "scheduled", "update": "unlisted"}[mode]
    inserts = [r for r in google.calls if r.method == "POST" and r.url.path == "/upload/youtube/v3/videos"]
    assert len(inserts) == (0 if mode == "update" else 1)
    if mode == "schedule":
        assert result["remote_status"]["status"]["publishAt"] == options["publish_at"]


def test_stale_schedule_never_becomes_immediate_publication(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch, public=True)
    _, _, channel, pack = fixture(client, auth, db, tmp_path)
    approve_pack(client, auth, pack)
    from musicstudio import youtube_jobs

    due = datetime.now(timezone.utc) + timedelta(days=1)
    row = release(client, auth, pack, channel, publish_at=due.isoformat())
    approve_release(client, auth, row)

    class Later(datetime):
        @classmethod
        def now(cls, tz=None):
            return due + timedelta(minutes=1)

    monkeypatch.setattr(youtube_jobs, "datetime", Later)
    google = Google()
    mock_google(monkeypatch, google)
    result, job = finish_release(client, auth, row)
    assert result["status"] == "needs_attention" and job["status"] == "failed"
    assert not [
        r
        for r in google.calls
        if r.method == "PUT" and r.url.path.endswith("/videos") and r.url.params.get("part") == "status"
    ]


def test_caption_and_playlist_insertions_are_checkpointed(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    _, _, channel, pack = fixture(client, auth, db, tmp_path)
    from musicstudio.youtube_contracts import Editorial

    metadata = {key: pack["content"][key] for key in Editorial.model_fields}
    metadata["captions"] = [{"start": 0, "end": 1, "text": "తెలుగు தமிழ் हिन्दी English"}]
    revised = client.post(f"/api/v1/youtube/packages/{pack['id']}/versions", headers=auth, json=metadata)
    assert revised.status_code == 201, revised.text
    pack = revised.json()
    approve_pack(client, auth, pack)

    class Attachments(Google):
        def respond(self, r):
            if r.url.path.endswith("/playlists"):
                self.calls.append(r)
                return httpx.Response(
                    200, json={"items": [{"id": "PLowned", "snippet": {"channelId": "UCfixture"}}]}
                )
            return super().respond(r)

    google = Attachments()
    mock_google(monkeypatch, google)
    row = release(client, auth, pack, channel, playlist_id="PLowned")
    approve_release(client, auth, row)
    result, job = finish_release(client, auth, row)
    assert job["status"] == "succeeded", job
    captions = [r for r in google.calls if r.method == "POST" and r.url.path.endswith("/captions")]
    playlists = [r for r in google.calls if r.method == "POST" and r.url.path.endswith("/playlistItems")]
    assert len(captions) == len(playlists) == 1
    assert "తెలుగు".encode() in captions[0].content and b"WEBVTT" in captions[0].content


def test_expired_grant_requires_reauthorization_and_never_exposes_tokens(
    client, auth, db, tmp_path, monkeypatch
):
    configure(tmp_path, monkeypatch)
    _, _, channel, _ = fixture(client, auth, db, tmp_path)
    channel.expires_at = datetime.now(timezone.utc) - timedelta(seconds=5)
    db.commit()
    original = httpx.Client
    monkeypatch.setattr(
        httpx,
        "Client",
        lambda **kw: original(
            transport=httpx.MockTransport(
                lambda r: httpx.Response(
                    400, json={"error": "invalid_grant", "error_description": "private-token-do-not-echo"}
                )
            ),
            **kw,
        ),
    )
    response = client.get(f"/api/v1/youtube/channels/{channel.id}/playlists", headers=auth)
    assert response.status_code == 503 and "private-token" not in response.text
    db.expire_all()
    assert db.get(YouTubeChannel, channel.id).status == "reauthorization_required"


def test_custom_thumbnail_frames_and_calendar_month_validation(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    p, final, channel, pack = fixture(client, auth, db, tmp_path)
    response = client.post(
        f"/api/v1/productions/{p['id']}/youtube/packages",
        headers=auth,
        json={
            "final_export_id": str(final.id),
            "language": "te",
            "thumbnail_times": [0, 0.2, 0.5, 1, 1.8],
            "thumbnail_text": "తెలుగు సంగీతం",
            "thumbnail_style": "concert",
        },
    )
    assert response.status_code == 201, response.text
    execute(response.json()["id"])
    result = client.get(f"/api/v1/youtube/packages/{response.json()['id']}", headers=auth).json()
    assert result["status"] == "draft" and len(result["content"]["thumbnail_asset_ids"]) == 5
    assert (
        client.post(
            f"/api/v1/productions/{p['id']}/youtube/packages",
            headers=auth,
            json={"final_export_id": str(final.id), "thumbnail_times": [10, 11, 12]},
        ).status_code
        == 422
    )
    assert client.get("/api/v1/youtube/releases?month=2026-99", headers=auth).status_code == 422
    approve_pack(client, auth, pack)
    row = release(client, auth, pack, channel)
    assert client.get("/api/v1/youtube/releases?month=1990-01", headers=auth).json()["total"] == 0
    month = datetime.now(timezone.utc).strftime("%Y-%m")
    assert (
        client.get("/api/v1/youtube/releases?month=" + month, headers=auth).json()["items"][0]["id"]
        == row["id"]
    )


def test_uncertain_caption_reconciles_without_duplicate_insert(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    _, _, channel, pack = fixture(client, auth, db, tmp_path)
    from musicstudio.youtube_contracts import Editorial

    body = {k: pack["content"][k] for k in Editorial.model_fields}
    body["captions"] = [{"start": 0, "end": 1, "text": "Original caption"}]
    pack = client.post(f"/api/v1/youtube/packages/{pack['id']}/versions", headers=auth, json=body).json()
    approve_pack(client, auth, pack)

    class LostCaption(Google):
        added = False

        def respond(self, r):
            if r.url.path.endswith("/captions") and r.method == "POST":
                self.calls.append(r)
                self.added = True
                raise httpx.ReadTimeout("lost caption response")
            if r.url.path.endswith("/captions") and r.method == "GET" and self.added:
                self.calls.append(r)
                return httpx.Response(
                    200,
                    json={
                        "items": [
                            {
                                "id": "known-caption",
                                "snippet": {"name": "Studio " + pack["id"], "language": "en"},
                            }
                        ]
                    },
                )
            return super().respond(r)

    google = LostCaption()
    mock_google(monkeypatch, google)
    row = release(client, auth, pack, channel)
    approve_release(client, auth, row)
    result, job = finish_release(client, auth, row)
    assert result["status"] == "uncertain" and result["remote_video_id"] == "video_test"
    reconciled = client.post(
        f"/api/v1/youtube/releases/{row['id']}/reconcile",
        headers=auth,
        json={
            "video_id": "video_test",
            "verified_approved_export": True,
            "note": "Confirmed the uploaded video and caption in Studio",
        },
    )
    assert reconciled.status_code == 200, reconciled.text
    assert client.post(f"/api/v1/youtube/releases/{row['id']}/resume", headers=auth).status_code == 200
    result, job = finish_release(client, auth, row)
    assert result["status"] == "private", job
    assert len([r for r in google.calls if r.method == "POST" and r.url.path.endswith("/captions")]) == 1


def test_cancellation_before_upload_session_prevents_external_write(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    _, _, channel, pack = fixture(client, auth, db, tmp_path)
    approve_pack(client, auth, pack)
    row = release(client, auth, pack, channel)
    approve_release(client, auth, row)

    class CancelDuringRead(Google):
        def respond(self, r):
            if r.url.path.endswith("/channels"):
                client.post(f"/api/v1/youtube/releases/{row['id']}/cancel", headers=auth)
            return super().respond(r)

    google = CancelDuringRead()
    mock_google(monkeypatch, google)
    execute(row["id"])
    assert client.get(f"/api/v1/youtube/releases/{row['id']}", headers=auth).json()["status"] == "cancelled"
    assert not [r for r in google.calls if r.method == "POST"]


@pytest.mark.parametrize(
    "url",
    [
        "http://www.googleapis.com/upload/youtube/v3/videos?upload_id=x",
        "https://evil.example/upload/youtube/v3/videos",
        "https://www.googleapis.com@evil.example/upload/youtube/v3/videos",
        "https://www.googleapis.com:444/upload/youtube/v3/videos",
        "https://www.googleapis.com/other",
    ],
)
def test_upload_session_url_never_leaks_bearer_to_untrusted_hosts(url):
    with pytest.raises(yt.YouTubeError):
        yt.session_url(url)


def test_lost_visibility_response_is_confirmed_by_read_only_sync(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch, public=True)
    _, _, channel, pack = fixture(client, auth, db, tmp_path)
    approve_pack(client, auth, pack)

    class LostVisibility(Google):
        def respond(self, r):
            result = super().respond(r)
            if r.method == "PUT" and r.url.path.endswith("/videos") and r.url.params.get("part") == "status":
                raise httpx.ReadTimeout("lost visibility response")
            return result

    google = LostVisibility()
    mock_google(monkeypatch, google)
    row = release(client, auth, pack, channel, privacy="public")
    approve_release(client, auth, row)
    result, job = finish_release(client, auth, row)
    assert result["status"] == "needs_attention" and google.privacy == "public"
    sync = client.post(f"/api/v1/youtube/releases/{row['id']}/sync", headers=auth).json()
    execute(sync["job_id"])
    assert client.get(f"/api/v1/youtube/releases/{row['id']}", headers=auth).json()["status"] == "published"
    assert client.get(f"/api/v1/jobs/{row['id']}", headers=auth).json()["status"] == "succeeded"
    assert (
        len(
            [
                r
                for r in google.calls
                if r.method == "PUT"
                and r.url.path.endswith("/videos")
                and r.url.params.get("part") == "status"
            ]
        )
        == 1
    )


@pytest.mark.parametrize(
    "language,name", [("te", "Telugu"), ("ta", "Tamil"), ("hi", "Hindi"), ("en", "English")]
)
def test_contextual_metadata_and_required_tags(language, name):
    from musicstudio.youtube_contracts import contextual_metadata, video_tags

    titles, description, tags = contextual_metadata(
        "Evening",
        "Anika",
        language,
        {
            "song_type": "love song",
            "mood": "soulful",
            "theme": "reunion",
            "genre": "acoustic",
            "audience": "romantic melody listeners",
            "keywords": ["romantic", "ROMANTIC", "extra " * 100],
        },
        "solo_music_video",
    )
    assert len(set(titles)) == 6 and all(len(t) <= 100 for t in titles)
    assert any("love song" in t for t in titles) and any("reunion" in t for t in titles)
    assert all(
        v in description for v in [name, "soulful", "reunion", "acoustic", "romantic melody listeners"]
    )
    assert set(video_tags(language)) <= set(tags)
    assert f"{name} music orchestra" in tags and "soulful song" in tags
    assert sum(len(t) + 3 for t in tags) <= 500
    assert len({t.casefold() for t in tags}) == len(tags)


def test_disconnect_purges_google_data_but_keeps_local_media(client, auth, db, tmp_path, monkeypatch):
    from musicstudio.models import YouTubeAnalytics, YouTubePackage, YouTubeRelease

    configure(tmp_path, monkeypatch)
    _, final, channel, pack = fixture(client, auth, db, tmp_path)
    approve_pack(client, auth, pack)
    row = release(client, auth, pack, channel)
    approve_release(client, auth, row)
    db.add(
        YouTubeAnalytics(
            channel_id=channel.id,
            workspace_id=channel.workspace_id,
            created_by_user_id=channel.created_by_user_id,
            report={"rows": [[123]]},
        )
    )
    db.commit()
    google = Google()
    mock_google(monkeypatch, google)
    result = client.post(f"/api/v1/youtube/channels/{channel.id}/delete-data", headers=auth)
    assert result.status_code == 200 and result.json()["disconnected"]
    db.expire_all()
    saved = db.get(YouTubeChannel, channel.id)
    assert saved.credentials == "" and saved.youtube_id.startswith("removed-")
    assert saved.title == "Disconnected channel" and saved.scopes == []
    assert db.get(YouTubeRelease, uuid.UUID(row["id"])) is None
    assert db.scalar(select(YouTubeAnalytics).where(YouTubeAnalytics.channel_id == channel.id)) is None
    job = db.get(Job, uuid.UUID(row["id"]))
    assert job.status == "cancelled" and job.payload == {} and job.result == {}
    assert db.get(YouTubePackage, uuid.UUID(pack["id"])).status == "approved"
    assert db.get(FinalExport, final.id).video_asset_id is not None
    execute(row["id"])
    assert not [r for r in google.calls if r.method == "DELETE" or r.url.path.endswith("/videos")]


def test_cache_expiry_requires_reconnect_and_preserves_authored_assets(
    client, auth, db, tmp_path, monkeypatch
):
    from musicstudio.youtube_data import expire_caches

    configure(tmp_path, monkeypatch)
    _, final, channel, pack = fixture(client, auth, db, tmp_path)
    channel.details = {"authorized_at": (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()}
    db.commit()
    assert expire_caches(db) == 1
    db.commit()
    db.expire_all()
    assert db.get(YouTubeChannel, channel.id).status == "reauthorization_required"
    assert db.get(YouTubeChannel, channel.id).credentials == ""
    assert db.get(FinalExport, final.id).status == "approved"
    assert client.get(f"/api/v1/youtube/packages/{pack['id']}", headers=auth).status_code == 200


def test_editorial_cannot_remove_required_tags(client, auth, db, tmp_path, monkeypatch):
    from musicstudio.youtube_contracts import Editorial, video_tags

    configure(tmp_path, monkeypatch)
    _, _, _, pack = fixture(client, auth, db, tmp_path, language="te")
    data = {key: pack["content"][key] for key in Editorial.model_fields}
    data["tags"] = ["romantic melody", "TELUGU SONG"]
    response = client.post(f"/api/v1/youtube/packages/{pack['id']}/versions", headers=auth, json=data)
    assert response.status_code == 201, response.text
    assert set(video_tags("te")) <= set(response.json()["content"]["tags"])
    assert "romantic melody" in response.json()["content"]["tags"]
    data["language"] = "hi"
    response = client.post(f"/api/v1/youtube/packages/{pack['id']}/versions", headers=auth, json=data)
    assert response.status_code == 201
    assert set(video_tags("hi")) <= set(response.json()["content"]["tags"])
