import uuid

import httpx
import pytest
from sqlalchemy import select
from test_phase2 import approved_band, create_production
from test_security import people  # noqa: F401

from musicstudio.model_inputs import model_job
from musicstudio.models import Asset, Job, ModelCall, Performer
from musicstudio.music_providers import submit
from musicstudio.storage import storage


def test_exact_model_body_saved_without_authorization_and_tenant_scoped(client, auth, db, access, people):  # noqa: F811
    job = Job(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        kind="music_generate",
        queue="generation",
        idempotency_key="log-model-test",
        payload={},
    )
    db.add(job)
    db.commit()
    payload = {
        "title": "Original",
        "prompt": "Cinematic instrumental",
        "style": "hummable",
        "lyrics": "",
        "duration_seconds": 30,
        "instrumental": True,
    }
    bodies = []

    def handler(request):
        bodies.append(request.content)
        assert request.headers["Authorization"] == "Bearer PRIVATE_KEY_MUST_NOT_BE_SAVED"
        return httpx.Response(200, json={"code": 200, "task_id": "mock-id"})

    from unittest.mock import patch

    token = model_job.set(job.id)
    try:
        with patch(
            "musicstudio.music_providers.httpx.Client",
            return_value=httpx.Client(transport=httpx.MockTransport(handler)),
        ):
            submit("musicapi", "PRIVATE_KEY_MUST_NOT_BE_SAVED", "sonic-v6", payload)
    finally:
        model_job.reset(token)
    row = db.scalar(select(ModelCall))
    assert storage().get(row.logical_key) == bodies[0]
    assert b"PRIVATE_KEY_MUST_NOT_BE_SAVED" not in storage().get(row.logical_key)
    logs = client.get("/api/v1/model-inputs", headers=auth).json()
    assert logs[0]["summary"]["tags"] == "hummable"
    assert client.get(f"/api/v1/model-inputs/{row.id}/body", headers=auth).content == bodies[0]
    outsider = people[1][2]
    assert client.get(f"/api/v1/model-inputs/{row.id}/body", headers=outsider).status_code == 404


def test_delete_approved_artist_cascades_and_removes_files(client, auth, db):
    artist, ident = approved_band(client, auth, count=2)
    p = create_production(client, auth, artist, ident)
    assets = list(db.scalars(select(Asset)))
    assert assets
    paths = [a.logical_key for a in assets]
    preview = client.get(f"/api/v1/artifacts/artists/{artist['id']}/deletion-preview", headers=auth)
    assert preview.status_code == 200, preview.text
    assert preview.json()["counts"]["productions"] == 1
    wrong = client.request(
        "DELETE", f"/api/v1/artifacts/artists/{artist['id']}", headers=auth, json={"confirm_name": "wrong"}
    )
    assert wrong.status_code == 422
    response = client.request(
        "DELETE",
        f"/api/v1/artifacts/artists/{artist['id']}",
        headers=auth,
        json={"confirm_name": artist["name"]},
    )
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "succeeded", response.text
    assert client.get(f"/api/v1/performers/{artist['id']}", headers=auth).status_code == 404
    assert client.get(f"/api/v1/productions/{p['id']}", headers=auth).status_code == 404
    for key in paths:
        with pytest.raises(FileNotFoundError):
            storage().get(key)


def test_video_delete_preserves_artist_reference_media(client, auth, db):
    artist, ident = approved_band(client, auth, count=1)
    p = create_production(client, auth, artist, ident)
    assets = list(db.scalars(select(Asset)))
    response = client.request(
        "DELETE", f"/api/v1/artifacts/videos/{p['id']}", headers=auth, json={"confirm_name": p["title"]}
    )
    assert response.status_code == 200, response.text
    assert client.get(f"/api/v1/performers/{artist['id']}", headers=auth).status_code == 200
    for asset in assets:
        assert storage().get(asset.logical_key)


def test_album_delete_removes_member_songs_and_is_tenant_scoped(client, auth, db, people):  # noqa: F811
    album = client.post("/api/v1/albums", headers=auth, json={"title": "Original album"}).json()
    song = client.post("/api/v1/songs", headers=auth, json={"title": "Album song"}).json()
    assert client.put(f"/api/v1/albums/{album['id']}/songs/{song['id']}", headers=auth).status_code == 200
    assert (
        client.get(
            f"/api/v1/artifacts/albums/{album['id']}/deletion-preview", headers=people[1][2]
        ).status_code
        == 404
    )
    result = client.request(
        "DELETE",
        f"/api/v1/artifacts/albums/{album['id']}",
        headers=auth,
        json={"confirm_name": album["title"]},
    )
    assert result.status_code == 200, result.text
    assert client.get(f"/api/v1/songs/{song['id']}", headers=auth).status_code == 404


def test_running_job_blocks_delete(client, auth, db, access):
    artist = client.post(
        "/api/v1/performers", headers=auth, json={"name": "Busy band", "performer_type": "band"}
    ).json()
    db.add(
        Job(
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
            kind="identity_images",
            queue="generation",
            status="running",
            idempotency_key="busy-delete-test",
            payload={"performer_id": artist["id"]},
        )
    )
    db.commit()
    result = client.request(
        "DELETE",
        f"/api/v1/artifacts/artists/{artist['id']}",
        headers=auth,
        json={"confirm_name": artist["name"]},
    )
    assert result.status_code == 409
    assert db.get(Performer, uuid.UUID(artist["id"]))


def test_failed_file_cleanup_is_visible_and_retryable(client,auth,db):
    from unittest.mock import patch
    artist,ident=approved_band(client,auth,count=1)
    assets=list(db.scalars(select(Asset)))
    with patch('musicstudio.artifact_management.storage',return_value=object()):
        result=client.request('DELETE',f"/api/v1/artifacts/artists/{artist['id']}",headers=auth,json={'confirm_name':artist['name']})
    assert result.status_code==200,result.text
    assert result.json()['status']=='pending' and result.json()['error']
    for asset in assets:
        assert storage().get(asset.logical_key)
    retry=client.post(f"/api/v1/artifact-deletions/{result.json()['id']}/retry",headers=auth)
    assert retry.json()['status']=='succeeded',retry.text
    for asset in assets:
        with pytest.raises(FileNotFoundError):
            storage().get(asset.logical_key)
