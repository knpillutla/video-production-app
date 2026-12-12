import uuid
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, datetime, timedelta
from unittest.mock import patch

import pytest
from pydantic import ValidationError
from sqlalchemy import func, select
from typer.testing import CliRunner

from musicstudio.cli import app as cli
from musicstudio.config import Settings, settings
from musicstudio.models import Asset, AuditLog, Job, PerformerMember
from musicstudio.schemas import PerformerInput
from musicstudio.services import enqueue
from musicstudio.storage import LocalStorage, checksum
from musicstudio.tasks import dispatch, execute


def test_health_auth_and_validation(client, auth):
    assert client.get("/api/v1/health/live").status_code == 200
    assert client.get("/api/v1/health/ready").json()["checks"] == {"postgres": "ok", "redis": "ok"}
    assert client.get("/api/v1/performers").status_code == 401
    assert client.post("/api/v1/performers", headers=auth, json={"name": "   "}).status_code == 422
    assert (
        client.post(
            "/api/v1/performers", headers=auth, json={"name": "Artist", "performer_type": "unknown"}
        ).status_code
        == 422
    )
    assert client.get("/api/v1/performers?limit=101", headers=auth).status_code == 422
    assert client.get("/api/v1/jobs/not-a-uuid", headers=auth).status_code == 422


def test_create_solo_multilingual_search_and_pagination(client, auth, db):
    response = client.post(
        "/api/v1/performers",
        headers=auth,
        json={"name": "వెన్నెల", "culture": "Telugu", "languages": ["te", "en"]},
    )
    assert response.status_code == 201
    artist = response.json()
    assert artist["culture"] == "Telugu"
    assert len(artist["members"]) == 1
    assert artist["members"][0]["name"] == "వెన్నెల"
    assert db.scalar(select(func.count()).select_from(PerformerMember)) == 1
    assert db.scalar(select(func.count()).select_from(AuditLog)) == 2
    assert client.get("/api/v1/performers?q=వెన్నెల", headers=auth).json()["total"] == 1
    assert client.get("/api/v1/performers?offset=1", headers=auth).json()["items"] == []
    assert client.get("/api/v1/performers?q=%25", headers=auth).json()["total"] == 0
    band = {
        "name": "Seven",
        "performer_type": "band",
        "members": [{"name": str(i), "role": "guitar"} for i in range(7)],
    }
    created = client.post("/api/v1/performers", headers=auth, json=band).json()
    assert len({m["id"] for m in created["members"]}) == 7


@pytest.mark.parametrize("key", ["../secret", "/absolute", "a//b", "a/../b", "C:/secret", "a\\b", "a?b", ""])
def test_unsafe_keys(key, tmp_path):
    with pytest.raises(ValueError):
        LocalStorage(tmp_path).put(key, b"unsafe")


def test_immutable_storage_and_concurrent_writes(tmp_path):
    store = LocalStorage(tmp_path)
    with ThreadPoolExecutor(max_workers=4) as pool:
        values = list(pool.map(lambda _: store.put("assets/original.txt", b"original"), range(8)))
    assert len(set(values)) == 1
    assert checksum(store.get("assets/original.txt")) == values[0]
    with pytest.raises(FileExistsError):
        store.put("assets/original.txt", b"overwrite")
    assert not list(tmp_path.rglob("*.tmp"))


def test_symlink_cannot_escape_storage(tmp_path):
    root = tmp_path / "media"
    store = LocalStorage(root)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "escape").symlink_to(outside, target_is_directory=True)
    with pytest.raises(ValueError):
        store.put("escape/file.txt", b"escape")


def test_job_idempotency_worker_download_integrity(client, auth, db):
    headers = {**auth, "Idempotency-Key": "test-idempotent-key"}
    first = client.post("/api/v1/jobs", headers=headers, json={}).json()
    assert client.post("/api/v1/jobs", headers=headers, json={}).json()["id"] == first["id"]
    assert client.post("/api/v1/jobs", headers=headers, json={"queue": "render"}).status_code == 409
    execute(first["id"])
    execute(first["id"])
    result = client.get("/api/v1/jobs/" + first["id"], headers=auth).json()
    assert result["status"] == "succeeded" and result["attempts"] == 1
    assert db.scalar(select(func.count()).select_from(Asset)) == 1
    download = client.get("/api/v1/assets/" + first["id"] + "/download", headers=auth)
    assert download.status_code == 200
    assert checksum(download.content) == result["result"]["checksum"]
    assert client.get("/api/v1/assets/" + first["id"] + "/download").status_code == 401
    store = LocalStorage(settings().media_root)
    store.path(result["result"]["logical_key"]).write_bytes(b"tampered")
    assert client.get("/api/v1/assets/" + first["id"] + "/download", headers=auth).status_code == 409


def test_durable_outbox_and_expired_lease(db, access):
    job = enqueue(db, "durable-outbox-key", "storage_verify", "render", access)
    job.status = "running"
    job.attempts = 1
    job.lease_until = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    with patch("musicstudio.tasks.execute.apply_async") as send:
        dispatch()
        send.assert_called_once_with(args=[str(job.id)], queue="render")
    execute(str(job.id))
    db.expire_all()
    assert db.get(Job, job.id).status == "succeeded"
    assert db.get(Job, job.id).attempts == 2


def test_retries_dead_letter_and_manual_resume(client, auth, db, access):
    job = enqueue(db, "retry-failure-key", "storage_verify", "generation", access)
    with patch("musicstudio.tasks.verify_storage", side_effect=OSError("simulated disk failure")):
        for _ in range(3):
            execute(str(job.id))
    db.expire_all()
    assert db.get(Job, job.id).status == "failed"
    assert db.get(Job, job.id).attempts == 3
    assert client.post(f"/api/v1/jobs/{job.id}/retry", headers=auth).status_code == 200
    execute(str(job.id))
    assert client.get(f"/api/v1/jobs/{job.id}", headers=auth).json()["status"] == "succeeded"
    assert client.post(f"/api/v1/jobs/{job.id}/retry", headers=auth).status_code == 409


def test_duplicate_delivery_does_not_steal_active_lease(db, access):
    job = enqueue(db, "active-lease-key", "storage_verify", "generation", access)
    job.status = "running"
    job.attempts = 1
    job.lease_until = datetime.now(UTC) + timedelta(minutes=2)
    db.commit()
    with patch("musicstudio.tasks.verify_storage") as verify:
        execute(str(job.id))
        verify.assert_not_called()


def test_unknown_job_and_paid_operations_rejected(client, auth):
    assert (
        client.post(
            "/api/v1/jobs", headers={**auth, "Idempotency-Key": "test-paid-block"}, json={"kind": "publish"}
        ).status_code
        == 422
    )
    assert client.get(f"/api/v1/jobs/{uuid.uuid4()}", headers=auth).status_code == 404


def test_no_sqlite_or_weak_production_configuration():
    with pytest.raises(ValidationError):
        Settings(database_url="sqlite:///test.db")
    with pytest.raises(ValidationError):
        Settings(environment="production", api_token="short")
    with pytest.raises(ValidationError):
        Settings(storage_backend="imaginary")
    assert PerformerInput(name="Solo", languages=["TE", "te"]).languages == ["te"]


def test_cli_uses_same_api(client, auth):
    def call(method, url, **kwargs):
        kwargs.pop("timeout", None)
        return client.request(method, "/api/v1" + url.split("/api/v1")[1], **kwargs)

    with patch("musicstudio.cli.httpx.request", side_effect=call):
        result = CliRunner().invoke(
            cli, ["performers", "create", "--name", "CLI Solo", "--language", "te", "--json"]
        )
    assert result.exit_code == 0, result.output
    assert "CLI Solo" in result.output
    assert client.get("/api/v1/performers?q=CLI", headers=auth).json()["total"] == 1


def test_cli_error_exit_code():
    import httpx

    with patch("musicstudio.cli.httpx.request", side_effect=httpx.ConnectError("API offline")):
        result = CliRunner().invoke(cli, ["doctor", "--json"])
    assert result.exit_code == 1
    assert "error" in result.output
