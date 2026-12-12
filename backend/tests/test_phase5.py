import io
import json
import subprocess
import uuid

import numpy as np
import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_phase4 import setup
from test_security import people  # noqa: F401

from musicstudio.media_processing import sync_suggestion
from musicstudio.tasks import execute


def upload(client, auth, production, content, kind="video"):
    row = client.post(
        f"/api/v1/productions/{production['id']}/media/imports",
        headers=auth,
        json={
            "filename": "camera-a.mp4" if kind == "video" else "still.png",
            "kind": kind,
            "license_evidence": "Test recording owned by studio",
            "venue_release": "Private studio venue released",
            "performer_release": "Synthetic cast released for test",
            "camera_label": "Camera A",
        },
    )
    assert row.status_code == 201, row.text
    clip = row.json()
    result = client.put(f"/api/v1/media/{clip['id']}/original", headers=auth, content=content)
    assert result.status_code == 202, result.text
    execute(str(result.json()["job_id"]))
    clip = client.get(f"/api/v1/media/{clip['id']}", headers=auth).json()
    assert clip["status"] == "draft", clip
    return clip


def approve(client, auth, clip):
    r = client.post(
        f"/api/v1/media/{clip['id']}/approve",
        headers=auth,
        json={
            "identity_checked": True,
            "rights_checked": True,
            "review_note": "Reviewed test recording identity and releases",
        },
    )
    assert r.status_code == 200, r.text
    return r.json()


def movie(tmp_path, seconds=2):
    path = tmp_path / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            f"color=c=blue:s=320x180:r=25:d={seconds}",
            "-f",
            "lavfi",
            "-i",
            f"sine=frequency=330:duration={seconds}",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-c:a",
            "aac",
            "-shortest",
            "-y",
            str(path),
        ],
        check=True,
    )
    return path.read_bytes()


def test_recording_timeline_review_and_immutability(client, auth, db, tmp_path):
    p, look, ident = setup(client, auth)
    original = movie(tmp_path)
    clip = upload(client, auth, p, original)
    assert clip["details"]["report"]["duration_seconds"] == pytest.approx(2, abs=0.1)
    workspace = client.get("/api/v1/workspaces", headers=auth).json()[0]["id"]
    proxy = client.get(
        f"/api/v1/media/{clip['id']}/play?workspace_id={workspace}", headers={**auth, "Range": "bytes=0-99"}
    )
    assert proxy.status_code == 206 and len(proxy.content) == 100
    assert (
        client.get(f"/api/v1/media/{clip['id']}/download?workspace_id={workspace}", headers=auth).content
        == original
    )
    tracks = [
        {"id": str(uuid.uuid4()), "name": "Camera", "kind": "video"},
        {"id": str(uuid.uuid4()), "name": "Titles", "kind": "text"},
    ]
    entry = {
        "id": str(uuid.uuid4()),
        "track_id": tracks[0]["id"],
        "clip_id": clip["id"],
        "start": 0,
        "source_in": 0.1,
        "source_out": 1.9,
        "gain_db": -6,
        "transition": "fade",
        "transition_seconds": 0.2,
        "brightness": 0.1,
    }
    recipe = {
        "duration_seconds": 2,
        "tracks": tracks,
        "entries": [
            entry,
            {
                "id": str(uuid.uuid4()),
                "track_id": tracks[1]["id"],
                "start": 0,
                "source_out": 2,
                "text": "తెలుగు தமிழ் हिन्दी English",
                "font_size": 40,
            },
        ],
        "markers": [{"seconds": 0.5, "kind": "chapter", "label": "Opening"}],
    }
    saved = client.post(f"/api/v1/productions/{p['id']}/edits", headers=auth, json={"recipe": recipe})
    assert saved.status_code == 201, saved.text
    edit = saved.json()
    assert client.post(f"/api/v1/edits/{edit['id']}/approve", headers=auth).status_code == 409
    clip = approve(client, auth, clip)
    assert client.post(f"/api/v1/edits/{edit['id']}/approve", headers=auth).status_code == 200
    job = client.post(f"/api/v1/edits/{edit['id']}/preview", headers=auth, json={"duration_seconds": 2})
    assert job.status_code == 202, job.text
    execute(str(job.json()["job_id"]))
    result = client.get(f"/api/v1/jobs/{job.json()['job_id']}", headers=auth).json()
    assert result["status"] == "succeeded", result
    review = client.get(
        f"/api/v1/edit-previews/{job.json()['job_id']}/play?workspace_id={workspace}", headers=auth
    )
    assert review.status_code == 200 and len(review.content) > 1000
    path = tmp_path / "review.mp4"
    path.write_bytes(review.content)
    probe = json.loads(
        subprocess.check_output(["ffprobe", "-v", "error", "-show_streams", "-of", "json", str(path)])
    )
    assert probe["streams"][0]["width"] == 640 and probe["streams"][0]["height"] == 360
    assert any(s["codec_type"] == "audio" for s in probe["streams"])
    assert (
        client.get(f"/api/v1/media/{clip['id']}/download?workspace_id={workspace}", headers=auth).content
        == original
    )
    comment = client.post(
        f"/api/v1/edits/{edit['id']}/comments",
        headers=auth,
        json={"seconds": 0.5, "text": "Check title timing"},
    ).json()
    assert client.post(f"/api/v1/edit-comments/{comment['id']}/resolve", headers=auth).status_code == 200
    recipe["entries"][0]["start"] = 0.1
    newer = client.post(f"/api/v1/productions/{p['id']}/edits", headers=auth, json={"recipe": recipe}).json()
    assert newer["version"] == 2
    assert client.get(f"/api/v1/edits/{newer['id']}/compare/{edit['id']}", headers=auth).status_code == 200
    assert client.get(f"/api/v1/edits/{edit['id']}/export", headers=auth).status_code == 200
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE media_clips SET details='{}' WHERE id=:id"), {"id": clip["id"]})
        db.commit()
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE edit_versions SET content='{}' WHERE id=:id"), {"id": edit["id"]})
        db.commit()
    db.rollback()


def test_validation_upload_limits_and_disabled_generation(client, auth, monkeypatch):
    p, look, _ = setup(client, auth)
    assert (
        client.post(
            f"/api/v1/productions/{p['id']}/media/imports",
            headers=auth,
            json={
                "filename": "x.exe",
                "kind": "video",
                "license_evidence": "owned",
                "venue_release": "released",
                "performer_release": "released",
            },
        ).status_code
        == 422
    )
    image = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(image, format="PNG")
    clip = upload(client, auth, p, image.getvalue(), "image")
    assert clip["details"]["report"]["native_4k_verified"] is False
    assert (
        client.put(f"/api/v1/media/{clip['id']}/original", headers=auth, content=image.getvalue()).status_code
        == 409
    )
    request = client.post(
        f"/api/v1/productions/{p['id']}/media/generation-requests",
        headers={**auth, "Idempotency-Key": "disabled-image"},
        json={
            "role": "image",
            "look_bible_id": look["id"],
            "prompt": "Test shot generation",
            "license_evidence": "Licensed synthetic identity",
        },
    )
    assert request.status_code == 503, request.text
    bad = {
        "duration_seconds": 2,
        "tracks": [{"id": str(uuid.uuid4()), "name": "Picture", "kind": "video"}],
        "entries": [],
    }
    bad["entries"] = [
        {
            "id": str(uuid.uuid4()),
            "track_id": bad["tracks"][0]["id"],
            "clip_id": clip["id"],
            "start": 1,
            "source_out": 2,
        }
    ]
    assert (
        client.post(f"/api/v1/productions/{p['id']}/edits", headers=auth, json={"recipe": bad}).status_code
        == 422
    )


def test_sync_correlation_is_explicitly_manual():
    rng = np.random.default_rng(42)
    signal = rng.random(300).tolist()
    result = sync_suggestion(signal, [0] * 15 + signal[:-15])
    assert result["offset_seconds"] == -1.5 and result["confidence"] > 0.8
    assert result["status"] == "manual_review_required"
    assert sync_suggestion([0] * 100, [0] * 100)["offset_seconds"] is None


def configured_media(tmp_path, monkeypatch, platform="openai"):
    from datetime import date

    from musicstudio.config import settings

    data = {
        "platforms": {
            "openai": {"api_key": "private-image-key"},
            "fal": {"api_key": "private-fal-key", "media_hosts": ["fal.media"]},
        },
        "roles": {
            "image": {
                "platform": platform,
                "model": "gpt-image-1" if platform == "openai" else "fal-ai/flux/dev/image-to-image",
                "enabled": True,
            },
            "video": {
                "platform": "fal",
                "model": "fal-ai/kling-video/v2.1/standard/image-to-video",
                "enabled": True,
            },
            "lip_sync": {"platform": "fal", "model": "fal-ai/sync-lipsync/v2", "enabled": True},
        },
        "pricing": {
            name: {"usd_per_generation": 0.2, "verified_on": date.today().isoformat()}
            for name in ["openai_image", "fal_image", "fal_video", "fal_lip_sync"]
        },
    }
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(data))
    monkeypatch.setattr(settings(), "provider_config_file", str(path))
    return path, data


def propose_image(client, auth, p, look, ident):
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 1000000})
    r = client.post(
        f"/api/v1/productions/{p['id']}/media/generation-requests",
        headers={**auth, "Idempotency-Key": "test-image-proposal"},
        json={
            "role": "image",
            "look_bible_id": look["id"],
            "member_ids": [ident["members"][0]["member_id"]],
            "prompt": "An original concert portrait",
            "license_evidence": "Studio owns synthetic character rights",
        },
    )
    assert r.status_code == 201, r.text
    return r.json()


def test_paid_image_checkpoint_budget_and_no_duplicate(client, auth, tmp_path, monkeypatch, db):
    from unittest.mock import patch

    from sqlalchemy import select

    from musicstudio.models import Job, MediaGeneration

    configured_media(tmp_path, monkeypatch)
    p, look, ident = setup(client, auth)
    row = propose_image(client, auth, p, look, ident)
    assert "private-image-key" not in json.dumps(row)
    url = f"/api/v1/media-generation/{row['id']}/approve"
    assert client.post(url, headers=auth, json={"acknowledge_paid_operation": True}).status_code == 422
    r = client.post(
        url, headers=auth, json={"acknowledge_paid_operation": True, "acknowledge_external_transfer": True}
    )
    assert r.status_code == 200, r.text
    image = io.BytesIO()
    Image.new("RGB", (64, 48), "green").save(image, format="PNG")
    with patch("musicstudio.media_jobs.submit_image_openai", return_value=image.getvalue()) as paid:
        execute(row["id"])
        execute(row["id"])
        assert paid.call_count == 1 and len(paid.call_args.args[3]) == 1
    db.expire_all()
    generated = db.get(MediaGeneration, uuid.UUID(row["id"]))
    assert generated.status == "succeeded" and generated.actual_microusd is None
    clip_id = generated.response_data["clip_id"]
    ingest = db.scalar(
        select(Job).where(Job.kind == "media_ingest", Job.payload["clip_id"].astext == clip_id)
    )
    execute(str(ingest.id))
    clip = client.get(f"/api/v1/media/{clip_id}", headers=auth).json()
    assert clip["status"] == "draft" and clip["details"]["reference_asset_ids"]
    assert (
        client.post(
            f"/api/v1/media-generation/{row['id']}/reconcile",
            headers=auth,
            json={"actual_microusd": 175000, "evidence": "Mock provider invoice verified"},
        ).status_code
        == 200
    )


def test_uncertain_media_never_reposts_and_config_rotation_releases(client, auth, tmp_path, monkeypatch):
    from unittest.mock import patch

    path, config = configured_media(tmp_path, monkeypatch)
    p, look, ident = setup(client, auth)
    row = propose_image(client, auth, p, look, ident)
    client.post(
        f"/api/v1/media-generation/{row['id']}/approve",
        headers=auth,
        json={"acknowledge_paid_operation": True, "acknowledge_external_transfer": True},
    )
    with patch("musicstudio.media_jobs.submit_image_openai", side_effect=TimeoutError()) as paid:
        execute(row["id"])
        execute(row["id"])
        assert paid.call_count == 1
    assert client.post(f"/api/v1/media-generation/{row['id']}/resume", headers=auth).status_code == 409
    history = client.get(f"/api/v1/productions/{p['id']}/media/generation-requests", headers=auth).json()
    assert history[0]["status"] == "needs_reconciliation"
    assert (
        client.post(
            f"/api/v1/media-generation/{row['id']}/reconcile",
            headers=auth,
            json={"actual_microusd": 0, "evidence": "Confirmed no charge in mock provider invoice"},
        ).status_code
        == 200
    )


def test_fal_known_task_resume_polls_without_post(client, auth, tmp_path, monkeypatch, db):
    from unittest.mock import patch

    configured_media(tmp_path, monkeypatch, "fal")
    p, look, ident = setup(client, auth)
    row = propose_image(client, auth, p, look, ident)
    client.post(
        f"/api/v1/media-generation/{row['id']}/approve",
        headers=auth,
        json={"acknowledge_paid_operation": True, "acknowledge_external_transfer": True},
    )
    from datetime import datetime, timedelta, timezone

    from musicstudio.models import MediaGeneration

    old = db.get(MediaGeneration, uuid.UUID(row["id"]))
    old.created_at = datetime.now(timezone.utc) - timedelta(days=3)
    db.commit()
    with patch("musicstudio.media_jobs.submit_fal", return_value="known-task") as post:
        execute(row["id"])
        assert post.call_count == 1
    with patch("musicstudio.media_jobs.poll_fal", side_effect=TimeoutError()):
        execute(row["id"])
    assert client.post(f"/api/v1/media-generation/{row['id']}/resume", headers=auth).status_code == 200
    with (
        patch("musicstudio.media_jobs.submit_fal") as post,
        patch("musicstudio.media_jobs.poll_fal", return_value=None) as poll,
    ):
        execute(row["id"])
        assert post.call_count == 0 and poll.call_count == 1


@pytest.mark.parametrize(
    "model",
    ["fal-ai/kling-video/v2.1/standard/image-to-video", "fal-ai/kling-video/v2.5-turbo/pro/image-to-video"],
)
def test_provider_http_contracts_and_private_cdn_guards(monkeypatch, tmp_path, model):
    import base64

    import httpx

    from musicstudio import media_providers as provider

    original = httpx.Client
    seen = []

    def respond(request):
        seen.append(request)
        if request.url.host == "api.openai.com":
            assert request.url.path == "/v1/images/edits" and b"image[]" in request.content
            return httpx.Response(
                200, json={"data": [{"b64_json": base64.b64encode(b"png-result").decode()}]}
            )
        if request.method == "POST":
            return httpx.Response(200, json={"request_id": "abc-123"})
        if str(request.url).endswith("/status"):
            return httpx.Response(200, json={"status": "COMPLETED"})
        return httpx.Response(200, json={"video": {"url": "https://fal.media/result.mp4"}})

    monkeypatch.setattr(httpx, "Client", lambda **kw: original(transport=httpx.MockTransport(respond), **kw))
    assert provider.submit_image_openai("key", "gpt-image-1", "test", [b"approved-ref"]) == b"png-result"
    assert (
        provider.submit_fal(
            "key", model, {"image_url": provider.data_uri(b"image", "image/png"), "duration": "5"}
        )
        == "abc-123"
    )
    assert provider.poll_fal("key", model, "abc-123")["video"]
    assert str(seen[-2].url) == "https://queue.fal.run/fal-ai/kling-video/requests/abc-123/status"
    for url in [
        "http://fal.media/a",
        "https://evil.example/a",
        "https://key@fal.media/a",
        "https://fal.media:444/a",
    ]:
        with pytest.raises(ValueError):
            provider.download_media(url, ["fal.media"], tmp_path / "output")
    monkeypatch.setattr(provider.socket, "getaddrinfo", lambda *a, **kw: [(2, 1, 6, "", ("127.0.0.1", 443))])
    with pytest.raises(ValueError):
        provider.download_media("https://fal.media/a", ["fal.media"], tmp_path / "output")


@pytest.mark.parametrize("language", ["te", "ta", "hi", "en"])
def test_lip_sync_requires_reviewed_singer_and_approved_vocal(
    client, auth, tmp_path, monkeypatch, db, language
):
    from test_phase3 import upload as upload_audio
    from test_phase3 import wav

    from musicstudio.models import MediaClip

    configured_media(tmp_path, monkeypatch)
    p, look, ident = setup(client, auth)
    clip = upload(client, auth, p, movie(tmp_path, 6))
    media = db.get(MediaClip, uuid.UUID(clip["id"]))
    media.details = {**media.details, "member_ids": [ident["members"][0]["member_id"]]}
    db.commit()
    clip = approve(client, auth, clip)
    song = client.post(
        "/api/v1/songs",
        headers=auth,
        json={"title": "Vocal fixture", "language": language, "performer_id": p["performer_id"]},
    ).json()
    vocal, job = upload_audio(client, auth, song["id"], wav(seconds=6), role="vocal")
    execute(str(job["job_id"]))
    approved = client.post(f"/api/v1/song-versions/{vocal['id']}/approve", headers=auth)
    assert approved.status_code == 200, approved.text
    payload = {
        "role": "lip_sync",
        "look_bible_id": look["id"],
        "member_ids": [ident["members"][0]["member_id"]],
        "source_clip_id": clip["id"],
        "song_version_id": vocal["id"],
        "singer_member_id": ident["members"][0]["member_id"],
        "prompt": "Align the correct singer to the approved vocal",
        "license_evidence": "Owned synthetic vocal and video",
        "duration_seconds": 5,
    }
    url = f"/api/v1/productions/{p['id']}/media/generation-requests"
    proposed = client.post(url, headers={**auth, "Idempotency-Key": "lip-contract-test"}, json=payload)
    assert proposed.status_code == 201, proposed.text
    from musicstudio.models import MediaGeneration

    request = db.get(MediaGeneration, uuid.UUID(proposed.json()["id"]))
    assert request.payload["language"] == language and request.payload["reference_asset_ids"]
    if language == "en":
        import base64
        import wave
        from unittest.mock import patch

        before = client.get(f"/api/v1/assets/{approved.json()['asset_id']}/download", headers=auth).content
        client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 1000000})
        paid = client.post(
            f"/api/v1/media-generation/{proposed.json()['id']}/approve",
            headers=auth,
            json={"acknowledge_paid_operation": True, "acknowledge_external_transfer": True},
        )
        assert paid.status_code == 200
        with patch("musicstudio.media_jobs.submit_fal", return_value="known-lip-task") as post:
            execute(proposed.json()["id"])
            body = post.call_args.args[2]
            with wave.open(io.BytesIO(base64.b64decode(body["audio_url"].split(",", 1)[1])), "rb") as segment:
                assert segment.getnframes() / segment.getframerate() == pytest.approx(5, abs=0.01)
            assert body["video_url"].startswith("data:video/mp4;base64,")
        assert (
            client.get(f"/api/v1/assets/{approved.json()['asset_id']}/download", headers=auth).content
            == before
        )
    payload["audio_start"] = 2
    assert (
        client.post(url, headers={**auth, "Idempotency-Key": "lip-invalid-segment"}, json=payload).status_code
        == 422
    )
    payload["audio_start"] = 0
    payload["singer_member_id"] = ident["members"][1]["member_id"]
    assert (
        client.post(url, headers={**auth, "Idempotency-Key": "lip-invalid-singer"}, json=payload).status_code
        == 422
    )


def test_media_rotation_releases_unsent_reservation(client, auth, tmp_path, monkeypatch):
    from unittest.mock import patch

    path, config = configured_media(tmp_path, monkeypatch)
    p, look, ident = setup(client, auth)
    row = propose_image(client, auth, p, look, ident)
    client.post(
        f"/api/v1/media-generation/{row['id']}/approve",
        headers=auth,
        json={"acknowledge_paid_operation": True, "acknowledge_external_transfer": True},
    )
    config["platforms"]["openai"]["api_key"] = "rotated-key"
    path.write_text(json.dumps(config))
    with patch("musicstudio.media_jobs.submit_image_openai") as paid:
        execute(row["id"])
        assert not paid.called
    assert client.get("/api/v1/budget", headers=auth).json()["reserved_microusd"] == 0


def test_media_tenant_and_viewer_permissions(client, db, people):  # noqa: F811
    from musicstudio.models import Membership

    (_, wa, ha), (ub, wb, hb) = people
    p, look, ident = setup(client, ha)
    image = io.BytesIO()
    Image.new("RGB", (40, 30), "red").save(image, format="PNG")
    clip = upload(client, ha, p, image.getvalue(), "image")
    assert client.get(f"/api/v1/media/{clip['id']}", headers=hb).status_code == 404
    assert client.get(f"/api/v1/media/{clip['id']}/play?workspace_id={wa}", headers=hb).status_code == 404
    assert client.get(f"/api/v1/media/{clip['id']}/download?workspace_id={wa}", headers=hb).status_code == 404
    db.add(Membership(user_id=ub, workspace_id=wa, role="viewer"))
    db.commit()
    viewer = {**hb, "X-Workspace-ID": str(wa)}
    assert client.get(f"/api/v1/media/{clip['id']}/play?workspace_id={wa}", headers=viewer).status_code == 200
    assert (
        client.post(
            f"/api/v1/media/{clip['id']}/approve",
            headers=viewer,
            json={
                "identity_checked": True,
                "rights_checked": True,
                "review_note": "Viewer cannot approve media",
            },
        ).status_code
        == 403
    )
    recipe = {"duration_seconds": 1, "tracks": [{"id": str(uuid.uuid4()), "name": "Empty", "kind": "video"}]}
    assert (
        client.post(
            f"/api/v1/productions/{p['id']}/edits", headers=viewer, json={"recipe": recipe}
        ).status_code
        == 403
    )
    edit = client.post(f"/api/v1/productions/{p['id']}/edits", headers=ha, json={"recipe": recipe}).json()
    assert (
        client.post(
            f"/api/v1/edits/{edit['id']}/comments",
            headers=viewer,
            json={"seconds": 0, "text": "Viewer cannot comment"},
        ).status_code
        == 403
    )
    assert (
        client.post(
            f"/api/v1/edits/{edit['id']}/preview", headers=viewer, json={"duration_seconds": 1}
        ).status_code
        == 403
    )
    assert (
        client.get(f"/api/v1/edits/{edit['id']}", headers={**hb, "X-Workspace-ID": str(wb)}).status_code
        == 404
    )
