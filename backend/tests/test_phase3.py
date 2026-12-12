import io
import json
import math
import struct
import uuid
import wave
from datetime import date
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from musicstudio.config import settings
from musicstudio.models import Job, LyricsGeneration, MusicGeneration
from musicstudio.providers import ProviderConfig
from musicstudio.tasks import execute


def wav(channels=2, seconds=1, silent=False):
    out = io.BytesIO()
    with wave.open(out, "wb") as f:
        f.setnchannels(channels)
        f.setsampwidth(2)
        f.setframerate(16000)
        f.writeframes(
            b"".join(
                struct.pack("<h", 0 if silent else int(12000 * math.sin(2 * math.pi * 440 * i / 16000)))
                * channels
                for i in range(int(seconds * 16000))
            )
        )
    return out.getvalue()


def content(text="మన కలల పాట"):
    return {
        "sections": [{"label": "Pallavi", "kind": "lyrics", "text": text, "singer_member_id": None}],
        "hook": "Hope",
        "production_brief": "Original acoustic song",
        "transliteration": "Mana kalala paata",
        "translation": "A song of our dreams",
    }


def doc(client, auth, language="te"):
    response = client.post(
        "/api/v1/lyrics",
        headers=auth,
        json={"title": "Original song", "language": language, "brief": {"theme": "Hope"}},
    )
    assert response.status_code == 201, response.text
    return response.json()


def configure(tmp_path, monkeypatch, lyrics="openai", music="musicapi"):
    models = {"musicapi": "sonic-v6", "elevenlabs": "music_v1", "stability": "stable-audio-2.5"}
    data = {
        "platforms": {
            p: {"api_key": "private-" + p}
            for p in ["openai", "gemini", "musicapi", "elevenlabs", "stability"]
        },
        "roles": {
            "lyrics": {"platform": lyrics, "model": "test-model", "enabled": True},
            "music": {"platform": music, "model": models[music], "enabled": True},
        },
        "pricing": {
            **{
                p + "_lyrics": {
                    "input_usd_per_million": 1,
                    "output_usd_per_million": 2,
                    "verified_on": date.today().isoformat(),
                }
                for p in ["openai", "gemini"]
            },
            **{
                p + "_music": {"usd_per_generation": 0.25, "verified_on": date.today().isoformat()}
                for p in models
            },
        },
    }
    path = tmp_path / "providers.json"
    path.write_text(json.dumps(data))
    monkeypatch.setattr(settings(), "provider_config_file", str(path))
    return path, data


def song(client, auth):
    response = client.post("/api/v1/songs", headers=auth, json={"title": "Original master", "language": "te"})
    assert response.status_code == 201, response.text
    return response.json()


def upload(client, auth, song_id, payload=None, role="master"):
    row = client.post(
        f"/api/v1/songs/{song_id}/imports",
        headers=auth,
        json={"filename": "original.wav", "role": role, "license_evidence": "Owned synthetic fixture"},
    ).json()
    response = client.put(
        f"/api/v1/song-versions/{row['id']}/audio",
        headers={**auth, "Content-Type": "application/octet-stream"},
        content=payload if payload is not None else wav(),
    )
    assert response.status_code == 202, response.text
    return row, response.json()


def test_defaults_and_public_config(client, auth, tmp_path, monkeypatch):
    assert ProviderConfig().roles["lyrics"].platform == "openai"
    assert ProviderConfig().roles["music"].platform == "musicapi"
    _, data = configure(tmp_path, monkeypatch, lyrics="gemini")
    response = client.get("/api/v1/providers", headers=auth)
    assert response.status_code == 200
    assert "private-" not in response.text
    assert next(r for r in response.json()["roles"] if r["role"] == "lyrics")["platform"] == "gemini"
    path = tmp_path / "bad.json"
    path.write_text('{"api_key":"secret-do-not-print"')
    monkeypatch.setattr(settings(), "provider_config_file", str(path))
    response = client.get("/api/v1/providers", headers=auth)
    assert response.status_code == 503 and "secret-do-not-print" not in response.text


@pytest.mark.parametrize(
    "language,text_value",
    [
        ("te", "మన పాట"),
        ("ta", "நமது பாடல்"),
        ("kn", "ನಮ್ಮ ಹಾಡು"),
        ("ml", "നമ്മുടെ പാട്ട്"),
        ("hi", "हमारा गीत"),
        ("en", "Our song"),
    ],
)
def test_multilingual_versions_approval_and_export(client, auth, db, language, text_value):
    document = doc(client, auth, language)
    row = client.post(
        f"/api/v1/lyrics/{document['id']}/versions",
        headers=auth,
        json={"content": content(text_value), "provenance_note": "Original test writing"},
    ).json()
    assert row["version"] == 1 and row["status"] == "draft"
    assert (
        client.post(f"/api/v1/lyrics-versions/{row['id']}/approve", headers=auth).json()["status"]
        == "approved"
    )
    exported = client.get(f"/api/v1/lyrics-versions/{row['id']}/export", headers=auth)
    assert text_value in exported.text and "[Production brief]" in exported.text
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE lyrics_versions SET content='{}' WHERE id=:id"), {"id": row["id"]})
        db.commit()
    db.rollback()
    second = client.post(
        f"/api/v1/lyrics/{document['id']}/versions",
        headers=auth,
        json={"content": content("Revised original"), "provenance_note": "Original manual revision"},
    ).json()
    assert second["version"] == 2


def test_audio_real_ffmpeg_approval_corrections_and_original_integrity(client, auth, db):
    s = song(client, auth)
    original = wav()
    version, result = upload(client, auth, s["id"], original)
    execute(result["job_id"])
    reports = client.get(f"/api/v1/song-versions/{version['id']}/analysis", headers=auth).json()
    assert len(reports) == 1, reports
    report = reports[0]["report"]
    assert report["channels"] == 2 and report["sample_rate"] == 16000 and len(report["waveform"]) == 512
    assert report["duration_seconds"] == pytest.approx(1, abs=0.02)
    preview = client.get(f"/api/v1/song-versions/{version['id']}/preview", headers=auth)
    assert (
        preview.status_code == 200
        and preview.headers["content-type"] == "audio/mpeg"
        and len(preview.content) > 100
    )
    asset = result["version"]["asset_id"]
    assert client.get(f"/api/v1/assets/{asset}/download", headers=auth).content == original
    correction = {
        "tempo_bpm": 120,
        "beat_positions": [0, 0.5],
        "markers": [{"start": 0, "end": 0.5, "label": "Opening", "kind": "section"}],
        "note": "Manual timing verification",
    }
    response = client.post(f"/api/v1/song-versions/{version['id']}/analysis", headers=auth, json=correction)
    assert response.status_code == 201 and response.json()["revision"] == 2
    assert (
        client.post(f"/api/v1/song-versions/{version['id']}/approve", headers=auth).json()["status"]
        == "approved"
    )
    for statement in [
        "UPDATE song_versions SET filename='changed.wav' WHERE id=:id",
        "DELETE FROM media_assets WHERE id=:id",
    ]:
        with pytest.raises(DBAPIError):
            db.execute(text(statement), {"id": asset if "media_assets" in statement else version["id"]})
            db.commit()
        db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(text("DELETE FROM audio_analyses WHERE id=:id"), {"id": reports[0]["id"]})
        db.commit()
    db.rollback()
    execute(result["job_id"])
    assert len(client.get(f"/api/v1/song-versions/{version['id']}/analysis", headers=auth).json()) == 2
    correction["markers"][0]["end"] = 2
    assert (
        client.post(
            f"/api/v1/song-versions/{version['id']}/analysis", headers=auth, json=correction
        ).status_code
        == 422
    )


def test_invalid_audio_and_mono_master(client, auth):
    s = song(client, auth)
    version, result = upload(client, auth, s["id"], b"not a wave")
    execute(result["job_id"])
    assert client.get(f"/api/v1/jobs/{result['job_id']}", headers=auth).json()["status"] == "failed"
    assert client.post(f"/api/v1/song-versions/{version['id']}/approve", headers=auth).status_code == 409
    version, result = upload(client, auth, s["id"], wav(1))
    execute(result["job_id"])
    assert client.post(f"/api/v1/song-versions/{version['id']}/approve", headers=auth).status_code == 409
    assert (
        client.post(
            f"/api/v1/songs/{s['id']}/imports",
            headers=auth,
            json={"filename": "evil.exe", "license_evidence": "Owned file"},
        ).status_code
        == 422
    )


def test_lyrics_budget_idempotency_and_single_submission(client, auth, tmp_path, monkeypatch, db):
    configure(tmp_path, monkeypatch)
    document = doc(client, auth)
    headers = {**auth, "Idempotency-Key": "lyric-test-123"}
    request = client.post(
        f"/api/v1/lyrics/{document['id']}/generation-requests", headers=headers, json={}
    ).json()
    assert (
        client.post(f"/api/v1/lyrics/{document['id']}/generation-requests", headers=headers, json={}).json()[
            "id"
        ]
        == request["id"]
    )
    assert (
        client.post(
            f"/api/v1/lyrics/{document['id']}/generation-requests",
            headers=headers,
            json={"instructions": "Different"},
        ).status_code
        == 409
    )
    approve = f"/api/v1/lyrics-generation/{request['id']}/approve"
    assert client.post(approve, headers=auth, json={"acknowledge_paid_operation": True}).status_code == 409
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 1000000})
    assert client.post(approve, headers=auth, json={"acknowledge_paid_operation": True}).status_code == 200
    result = {
        "usage": {"input_tokens": 10, "output_tokens": 20},
        "response_id": "response-test",
        "content": content(),
        "error": None,
    }
    with patch("musicstudio.music_jobs.provider_generate", return_value=result) as provider:
        execute(request["id"])
        execute(request["id"])
    assert provider.call_count == 1
    row = db.get(LyricsGeneration, uuid.UUID(request["id"]))
    assert row.status == "succeeded"
    assert client.get("/api/v1/budget", headers=auth).json()["spent_microusd"] == 50
    assert client.get("/api/v1/budget", headers=auth).json()["reserved_microusd"] == 0
    versions = client.get(f"/api/v1/lyrics/{document['id']}/versions", headers=auth).json()
    assert versions[0]["status"] == "draft" and versions[0]["provenance"]["source"] == "openai"


def test_uncertain_lyrics_never_resubmits_and_can_reconcile(client, auth, tmp_path, monkeypatch, db):
    configure(tmp_path, monkeypatch)
    document = doc(client, auth)
    req = client.post(
        f"/api/v1/lyrics/{document['id']}/generation-requests",
        headers={**auth, "Idempotency-Key": "uncertain-lyrics"},
        json={},
    ).json()
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 1000000})
    client.post(
        f"/api/v1/lyrics-generation/{req['id']}/approve",
        headers=auth,
        json={"acknowledge_paid_operation": True},
    )
    with patch(
        "musicstudio.music_jobs.provider_generate", side_effect=TimeoutError("transport unavailable")
    ) as provider:
        execute(req["id"])
        execute(req["id"])
    assert provider.call_count == 1
    assert db.get(LyricsGeneration, uuid.UUID(req["id"])).status == "needs_reconciliation"
    assert client.get("/api/v1/budget", headers=auth).json()["reserved_microusd"] == req["estimate_microusd"]
    assert client.post(f"/api/v1/jobs/{req['id']}/retry", headers=auth).status_code == 409
    r = client.post(
        f"/api/v1/lyrics-generation/{req['id']}/reconcile",
        headers=auth,
        json={"actual_microusd": 0, "evidence": "Provider invoice confirms no charge"},
    )
    assert (
        r.status_code == 200 and client.get("/api/v1/budget", headers=auth).json()["reserved_microusd"] == 0
    )


def test_musicapi_submission_polling_pair_and_budget(client, auth, tmp_path, monkeypatch, db):
    configure(tmp_path, monkeypatch)
    s = song(client, auth)
    request = client.post(
        f"/api/v1/songs/{s['id']}/generation-requests",
        headers={**auth, "Idempotency-Key": "music-pair-test"},
        json={
            "prompt": "Original piano instrumental",
            "instrumental": True,
            "duration_seconds": 30,
            "license_evidence": "Paid plan with original rights",
        },
    ).json()
    assert request["provider"]["platform"] == "musicapi", request
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 1000000})
    assert (
        client.post(
            f"/api/v1/music-generation/{request['id']}/approve",
            headers=auth,
            json={"acknowledge_paid_operation": True},
        ).status_code
        == 200
    )
    tracks = [
        {"clip_id": "take-a", "audio_url": "https://cdn1.suno.ai/a.mp3", "model_reported": "sonic-v6"},
        {"clip_id": "take-b", "audio_url": "https://cdn1.suno.ai/b.mp3", "model_reported": "sonic-v6"},
    ]
    with (
        patch(
            "musicstudio.music_generation_jobs.submit", return_value={"provider_job_id": "provider-task"}
        ) as provider,
        patch("musicstudio.music_generation_jobs.poll_musicapi", side_effect=[None, tracks]) as polling,
        patch("musicstudio.music_generation_jobs.fetch_audio", return_value=b"provider-audio"),
    ):
        execute(request["id"])
        polling.assert_not_called()
        assert client.get(f"/api/v1/jobs/{request['id']}", headers=auth).json()["status"] == "queued"
        execute(request["id"])
        execute(request["id"])
    assert provider.call_count == 1
    completed_job = db.get(Job, uuid.UUID(request["id"]))
    completed_job.status = "queued"
    db.commit()
    with patch("musicstudio.music_generation_jobs.submit") as duplicate:
        execute(request["id"])
    duplicate.assert_not_called()
    row = db.get(MusicGeneration, uuid.UUID(request["id"]))
    assert row.status == "succeeded" and row.actual_microusd is None
    assert len(row.response_data["song_version_ids"]) == 2
    variants = client.get(f"/api/v1/songs/{s['id']}/versions", headers=auth).json()
    assert all(v["status"] == "processing" for v in variants)
    funds = client.get("/api/v1/budget", headers=auth).json()
    assert funds["spent_microusd"] == 250000 and funds["reserved_microusd"] == 0
    assert (
        client.post(
            f"/api/v1/music-generation/{request['id']}/reconcile",
            headers=auth,
            json={"actual_microusd": 200000, "evidence": "Verified provider invoice for this task"},
        ).status_code
        == 200
    )
    assert client.get("/api/v1/budget", headers=auth).json()["spent_microusd"] == 200000


@pytest.mark.parametrize("platform", ["musicapi", "elevenlabs", "stability"])
def test_music_adapters_documented_requests(platform):
    from musicstudio.music_providers import submit

    payload = {
        "title": "Original",
        "prompt": "Original piano music",
        "style": "acoustic",
        "lyrics": "",
        "duration_seconds": 30,
        "instrumental": True,
    }
    models = {"musicapi": "sonic-v6", "elevenlabs": "music_v1", "stability": "stable-audio-2.5"}
    calls = []

    def handler(request):
        calls.append(request)
        if platform == "musicapi":
            assert request.url.path == "/api/v1/sonic/create"
            assert json.loads(request.content)["mv"] == "sonic-v6"
            return httpx.Response(200, json={"code": 200, "task_id": "test-task"})
        assert request.url.host in {"api.elevenlabs.io", "api.stability.ai"}
        if platform == "stability":
            assert "multipart/form-data" in request.headers["content-type"]
        return httpx.Response(200, content=b"test-audio", headers={"content-type": "audio/mpeg"})

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with patch("musicstudio.music_providers.httpx.Client", return_value=client):
        result = submit(platform, "secret-test", models[platform], payload)
    assert len(calls) == 1
    assert (
        result.get("provider_job_id") == "test-task"
        if platform == "musicapi"
        else result["audio_bytes"] == b"test-audio"
    )


@pytest.mark.parametrize("platform", ["openai", "gemini"])
def test_lyrics_adapters_parse_structured_usage(platform):
    from musicstudio.songwriting import provider_generate

    def handler(request):
        body = json.loads(request.content)
        if platform == "openai":
            assert request.url.path == "/v1/responses" and body["text"]["format"]["strict"] is True
            return httpx.Response(
                200,
                json={
                    "id": "openai-response",
                    "status": "completed",
                    "usage": {"input_tokens": 10, "output_tokens": 20},
                    "output": [{"content": [{"type": "output_text", "text": json.dumps(content())}]}],
                },
            )
        assert (
            request.url.path.endswith(":generateContent")
            and request.headers["x-goog-api-key"] == "secret-test"
        )
        return httpx.Response(
            200,
            json={
                "responseId": "gemini-response",
                "usageMetadata": {
                    "promptTokenCount": 10,
                    "candidatesTokenCount": 18,
                    "thoughtsTokenCount": 2,
                },
                "candidates": [
                    {"finishReason": "STOP", "content": {"parts": [{"text": json.dumps(content())}]}}
                ],
            },
        )

    client = httpx.Client(transport=httpx.MockTransport(handler))
    with patch("musicstudio.songwriting.httpx.Client", return_value=client):
        result = provider_generate(platform, "secret-test", "test-model", "Write original lyrics")
    assert result["usage"] == {"input_tokens": 10, "output_tokens": 20} and result["content"] == content()


def test_audio_and_lyrics_cross_tenant_and_viewer_denials(client, auth, db):
    from fastapi import Response

    from musicstudio.models import LyricsDocument, Membership
    from musicstudio.security import make_session, provision

    document = doc(client, auth)
    s = song(client, auth)
    version, result = upload(client, auth, s["id"])
    user = provision(db, "test", "phase3-other", "Other", "other@example.com", True)
    token = make_session(db, user.id, Response(), True)
    headers = {"Authorization": "Bearer " + token}
    for path in [
        f"/lyrics/{document['id']}",
        f"/lyrics/{document['id']}/versions",
        f"/songs/{s['id']}",
        f"/songs/{s['id']}/versions",
        f"/song-versions/{version['id']}/analysis",
        f"/song-versions/{version['id']}/preview",
    ]:
        assert client.get("/api/v1" + path, headers=headers).status_code == 404, path
    workspace = db.get(LyricsDocument, uuid.UUID(document["id"])).workspace_id
    db.add(Membership(workspace_id=workspace, user_id=user.id, role="viewer"))
    db.commit()
    headers["X-Workspace-ID"] = str(workspace)
    assert client.post("/api/v1/songs", headers=headers, json={"title": "Denied"}).status_code == 403
    assert (
        client.post(
            f"/api/v1/lyrics/{document['id']}/versions",
            headers=headers,
            json={"content": content(), "provenance_note": "Original writing"},
        ).status_code
        == 403
    )
    assert client.put("/api/v1/budget", headers=headers, json={"limit_microusd": 100}).status_code == 403
    assert client.post(f"/api/v1/song-versions/{version['id']}/approve", headers=headers).status_code == 403


def test_generation_fails_closed_without_configuration(client, auth, monkeypatch):
    monkeypatch.setattr(settings(), "provider_config_file", "")
    document = doc(client, auth)
    s = song(client, auth)
    assert (
        client.post(
            f"/api/v1/lyrics/{document['id']}/generation-requests",
            headers={**auth, "Idempotency-Key": "no-config-test"},
            json={},
        ).status_code
        == 503
    )
    assert (
        client.post(
            f"/api/v1/songs/{s['id']}/generation-requests",
            headers={**auth, "Idempotency-Key": "no-music-config"},
            json={"prompt": "Original piano", "instrumental": True, "license_evidence": "Owned plan"},
        ).status_code
        == 503
    )


def test_approved_master_drives_direction_and_pins_analysis(client, auth):
    from test_phase2 import approved_band, create_production

    artist, identity = approved_band(client, auth, 1)
    production = create_production(client, auth, artist, identity)
    client.post(f"/api/v1/looks/{production['look_bible']['id']}/approve", headers=auth)
    s = song(client, auth)
    version, result = upload(client, auth, s["id"])
    execute(result["job_id"])
    assert client.post(f"/api/v1/song-versions/{version['id']}/approve", headers=auth).status_code == 200
    assert (
        client.post(
            f"/api/v1/productions/{production['id']}/audio",
            headers=auth,
            json={"song_version_id": version["id"]},
        ).status_code
        == 200
    )
    response = client.post(
        f"/api/v1/productions/{production['id']}/direction/generate",
        headers=auth,
        json={
            "look_bible_id": production["look_bible"]["id"],
            "setlist": [
                {"title": "Approved original", "duration_seconds": 180, "song_version_id": version["id"]}
            ],
        },
    )
    assert response.status_code == 201, response.text
    plan = response.json()
    item = plan["content"]["setlist"][0]
    assert (
        item["duration_seconds"] == pytest.approx(1)
        and item["audio_provenance"] == "approved_audio"
        and item["audio_analysis_id"]
    )
    assert client.post(f"/api/v1/direction/{plan['id']}/approve", headers=auth).status_code == 200
    assert (
        client.get(f"/api/v1/productions/{production['id']}/audio", headers=auth).json()["version"]["id"]
        == version["id"]
    )


def test_configuration_rotation_releases_unsent_music_budget(client, auth, tmp_path, monkeypatch):
    path, config = configure(tmp_path, monkeypatch)
    s = song(client, auth)
    row = client.post(
        f"/api/v1/songs/{s['id']}/generation-requests",
        headers={**auth, "Idempotency-Key": "rotation-music"},
        json={"prompt": "Original piano", "instrumental": True, "license_evidence": "Licensed account"},
    ).json()
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 1000000})
    client.post(
        f"/api/v1/music-generation/{row['id']}/approve",
        headers=auth,
        json={"acknowledge_paid_operation": True},
    )
    config["platforms"]["musicapi"]["api_key"] = "rotated-key"
    path.write_text(json.dumps(config))
    with patch("musicstudio.music_generation_jobs.submit") as submit:
        execute(row["id"])
    submit.assert_not_called()
    assert client.get("/api/v1/budget", headers=auth).json()["reserved_microusd"] == 0
    assert client.get(f"/api/v1/jobs/{row['id']}", headers=auth).json()["status"] == "failed"


def test_uncertain_music_never_submits_twice(client, auth, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    s = song(client, auth)
    row = client.post(
        f"/api/v1/songs/{s['id']}/generation-requests",
        headers={**auth, "Idempotency-Key": "uncertain-music"},
        json={"prompt": "Original piano", "instrumental": True, "license_evidence": "Licensed account"},
    ).json()
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 1000000})
    client.post(
        f"/api/v1/music-generation/{row['id']}/approve",
        headers=auth,
        json={"acknowledge_paid_operation": True},
    )
    with patch("musicstudio.music_generation_jobs.submit", side_effect=TimeoutError()) as submit:
        execute(row["id"])
        execute(row["id"])
    assert submit.call_count == 1
    assert client.get("/api/v1/budget", headers=auth).json()["reserved_microusd"] == 250000
    assert client.post(f"/api/v1/music-generation/{row['id']}/resume", headers=auth).status_code == 409
    assert (
        client.post(
            f"/api/v1/music-generation/{row['id']}/reconcile",
            headers=auth,
            json={"actual_microusd": 0, "evidence": "Provider confirms request was not charged"},
        ).status_code
        == 200
    )


def test_resume_existing_musicapi_task_does_not_submit(client, auth, tmp_path, monkeypatch, db):
    configure(tmp_path, monkeypatch)
    s = song(client, auth)
    row = client.post(
        f"/api/v1/songs/{s['id']}/generation-requests",
        headers={**auth, "Idempotency-Key": "resume-music"},
        json={"prompt": "Original piano", "instrumental": True, "license_evidence": "Licensed account"},
    ).json()
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 1000000})
    client.post(
        f"/api/v1/music-generation/{row['id']}/approve",
        headers=auth,
        json={"acknowledge_paid_operation": True},
    )
    with (
        patch("musicstudio.music_generation_jobs.submit", return_value={"provider_job_id": "known-task"}),
        patch("musicstudio.music_generation_jobs.poll_musicapi", side_effect=TimeoutError()),
    ):
        execute(row["id"])
        execute(row["id"])
    assert client.post(f"/api/v1/music-generation/{row['id']}/resume", headers=auth).status_code == 200
    with (
        patch("musicstudio.music_generation_jobs.submit") as submit,
        patch("musicstudio.music_generation_jobs.poll_musicapi", return_value=None),
    ):
        execute(row["id"])
    submit.assert_not_called()
    assert client.get(f"/api/v1/jobs/{row['id']}", headers=auth).json()["status"] == "queued"


def test_media_download_host_and_private_address_guards():
    from musicstudio.music_providers import fetch_audio

    for url in [
        "http://cdn.example.com/a.mp3",
        "https://127.0.0.1/a.mp3",
        "https://evil.example.com/a.mp3",
        "https://user:pass@cdn.example.com/a.mp3",
    ]:
        with pytest.raises(ValueError):
            fetch_audio(url, ["cdn.example.com"])
    with (
        patch(
            "musicstudio.music_providers.socket.getaddrinfo", return_value=[(2, 1, 6, "", ("127.0.0.1", 443))]
        ),
        pytest.raises(ValueError),
    ):
        fetch_audio("https://cdn.example.com/a.mp3", ["cdn.example.com"])


def test_invalid_singer_and_unapproved_lyrics_for_music(client, auth, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    document = doc(client, auth)
    s = song(client, auth)
    bad = content()
    bad["sections"][0]["singer_member_id"] = str(uuid.uuid4())
    assert (
        client.post(
            f"/api/v1/lyrics/{document['id']}/versions",
            headers=auth,
            json={"content": bad, "provenance_note": "Original writing"},
        ).status_code
        == 422
    )
    row = client.post(
        f"/api/v1/lyrics/{document['id']}/versions",
        headers=auth,
        json={"content": content(), "provenance_note": "Original writing"},
    ).json()
    assert (
        client.post(
            f"/api/v1/songs/{s['id']}/generation-requests",
            headers={**auth, "Idempotency-Key": "unapproved-vocals"},
            json={
                "prompt": "Original vocal song",
                "lyrics_version_id": row["id"],
                "license_evidence": "Licensed account",
            },
        ).status_code
        == 409
    )
