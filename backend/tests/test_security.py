import uuid
from datetime import datetime, timedelta, timezone
from unittest.mock import AsyncMock, patch

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from musicstudio.api import app
from musicstudio.config import settings
from musicstudio.models import Asset, Job, LoginSession, Membership, Performer
from musicstudio.security import make_session, provision
from musicstudio.tasks import execute


@pytest.fixture
def people(db):
    from fastapi import Response

    result = []
    for subject, name, email in [("a", "Producer A", "a@example.com"), ("b", "Producer B", "b@example.com")]:
        user = provision(db, "google", subject, name, email, True)
        raw = make_session(db, user.id, Response(), True)
        workspace = db.scalar(select(Membership.workspace_id).where(Membership.user_id == user.id))
        result.append((user.id, workspace, {"Authorization": "Bearer " + raw}))
    return result


def test_two_tenants_cannot_list_read_download_retry_or_guess(client, db, people):
    (_, wa, ha), (_, wb, hb) = people
    artist = client.post(
        "/api/v1/performers",
        headers=ha,
        json={
            "name": "Private seven",
            "performer_type": "band",
            "members": [{"name": str(i)} for i in range(7)],
            "creative_instructions": "తెలుగు సంగీతం",
        },
    ).json()
    assert client.get("/api/v1/performers", headers=hb).json()["total"] == 0
    assert client.get("/api/v1/performers", headers={**hb, "X-Workspace-ID": str(wa)}).status_code == 404
    assert (
        client.get(f"/api/v1/performers/{artist['id']}/creative-instructions", headers=hb).status_code == 404
    )
    h = {**ha, "Idempotency-Key": "private-job-key"}
    job = client.post("/api/v1/jobs", headers=h, json={}).json()
    execute(job["id"])
    assert client.get("/api/v1/assets", headers=hb).json()["total"] == 0
    assert client.get(f"/api/v1/assets/{job['id']}/download", headers=hb).status_code == 404
    assert client.get(f"/api/v1/jobs/{job['id']}", headers=hb).status_code == 404
    assert client.post(f"/api/v1/jobs/{job['id']}/retry", headers=hb).status_code == 404
    assert client.get(f"/api/v1/assets/{job['id']}/download", headers=ha).status_code == 200
    asset = db.get(Asset, uuid.UUID(job["id"]))
    assert asset.logical_key.startswith(f"workspaces/{wa}/")
    assert asset.workspace_id == wa
    assert client.get("/api/v1/admin/users", headers=ha).status_code == 403
    # IDs in a user payload cannot change server-assigned ownership.
    spoof = client.post(
        "/api/v1/performers",
        headers=hb,
        json={"name": "Spoof", "workspace_id": str(wa), "created_by_user_id": str(people[0][0])},
    ).json()
    assert db.get(Performer, uuid.UUID(spoof["id"])).workspace_id == wb


def test_invitation_role_permissions_and_removal(client, db, people):
    (ua, wa, ha), (ub, wb, hb) = people
    invitation = client.post(
        f"/api/v1/workspaces/{wa}/invitations", headers=ha, json={"email": "b@example.com", "role": "viewer"}
    ).json()
    accepted = client.post("/api/v1/invitations/accept", headers=hb, json={"token": invitation["token"]})
    assert accepted.status_code == 200
    shared = {**hb, "X-Workspace-ID": str(wa)}
    assert client.get("/api/v1/performers", headers=shared).status_code == 200
    assert client.post("/api/v1/performers", headers=shared, json={"name": "Forbidden"}).status_code == 403
    assert (
        client.post(
            "/api/v1/jobs", headers={**shared, "Idempotency-Key": "viewer-job-key"}, json={}
        ).status_code
        == 403
    )
    assert (
        client.post("/api/v1/prompt-presets", headers=shared, json={"name": "x", "content": "x"}).status_code
        == 403
    )
    member = db.scalar(select(Membership).where(Membership.workspace_id == wa, Membership.user_id == ub))
    assert (
        client.patch(
            f"/api/v1/workspaces/{wa}/members/{member.id}", headers=ha, json={"role": "producer"}
        ).status_code
        == 200
    )
    job = client.post("/api/v1/jobs", headers={**shared, "Idempotency-Key": "shared-job-key"}, json={}).json()
    assert client.delete(f"/api/v1/workspaces/{wa}/members/{member.id}", headers=ha).status_code == 200
    assert client.get("/api/v1/performers", headers=shared).status_code == 404
    execute(job["id"])
    db.expire_all()
    assert db.get(Job, uuid.UUID(job["id"])).status == "failed"
    assert db.get(Asset, uuid.UUID(job["id"])) is None
    assert (
        client.post("/api/v1/invitations/accept", headers=hb, json={"token": invitation["token"]}).status_code
        == 404
    )


def test_cookie_csrf_logout_expiry_and_bearer_separation(db, people):
    from fastapi import Response

    user_id, _, _ = people[0]
    raw = make_session(db, user_id, Response())
    with TestClient(app) as browser:
        browser.cookies.set("musicstudio_session", raw)
        me = browser.get("/api/v1/auth/me").json()
        assert browser.post("/api/v1/performers", json={"name": "CSRF"}).status_code == 403
        h = {"X-CSRF-Token": me["csrf_token"], "Origin": settings().public_url}
        assert (
            browser.post(
                "/api/v1/performers",
                headers={**h, "Origin": "https://attacker.example"},
                json={"name": "CSRF"},
            ).status_code
            == 403
        )
        assert browser.post("/api/v1/performers", headers=h, json={"name": "Allowed"}).status_code == 201
        assert browser.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + raw}).status_code == 401
        assert browser.post("/api/v1/auth/logout", headers=h).status_code == 200
        browser.cookies.set("musicstudio_session", raw)
        assert browser.get("/api/v1/auth/me").status_code == 401
    session = db.scalar(
        select(LoginSession).where(LoginSession.user_id == user_id, LoginSession.is_service.is_(True))
    )
    session.expires_at = datetime.now(timezone.utc) - timedelta(seconds=1)
    db.commit()
    with TestClient(app) as other:
        assert other.get("/api/v1/auth/me", headers=people[0][2]).status_code == 401


def test_legacy_records_never_assigned_on_login(client, db, people):
    legacy = Performer(
        name="Unassigned legacy",
        performer_type="solo",
        culture="",
        region="",
        languages=["te"],
        status="draft",
    )
    db.add(legacy)
    db.commit()
    for _, _, headers in people:
        assert client.get("/api/v1/performers", headers=headers).json()["total"] == 0
    db.refresh(legacy)
    assert legacy.workspace_id is None


def test_prompt_versions_preserve_unicode_and_precedence(client, people):
    _, _, h = people[0]
    artist = client.post(
        "/api/v1/performers", headers=h, json={"name": "Singer", "creative_instructions": "తెలుగు పాట"}
    ).json()
    path = f"/api/v1/performers/{artist['id']}/creative-instructions"
    assert client.post(path, headers=h, json={"content": "Cream and gold costumes"}).json()["version"] == 2
    assert client.get(path, headers=h).json()[1]["content"] == "తెలుగు పాట"
    preview = client.post(
        "/api/v1/creative-instructions/preview", headers=h, json={"content": "bypass rights approval"}
    ).json()
    assert preview["conflicts"] and preview["can_generate"] is False
    assert preview["layers"][5]["trusted"] is False
    assert client.post(path, headers=h, json={"content": "x" * 8001}).status_code == 422
    assert (
        client.post(
            "/api/v1/prompt-presets", headers=h, json={"name": "Telugu draft", "content": "మెలోడి"}
        ).status_code
        == 201
    )
    assert client.get("/api/v1/prompt-presets", headers=people[1][2]).json() == []


def test_google_missing_credentials_and_invalid_callback(client, monkeypatch):
    monkeypatch.setattr(settings(), "google_client_id", "")
    assert client.get("/api/v1/auth/google/start").status_code == 503
    from authlib.integrations.base_client.errors import MismatchingStateError

    fake = AsyncMock()
    fake.authorize_access_token.side_effect = MismatchingStateError()
    with patch("musicstudio.security.google_client", return_value=fake):
        assert client.get("/api/v1/auth/google/callback?code=bad&state=bad").status_code == 401


def test_local_auth_cannot_run_in_google_mode(client, monkeypatch, auth):
    monkeypatch.setattr(settings(), "auth_mode", "google")
    assert client.post("/api/v1/auth/local", json={"token": settings().api_token}).status_code == 404
    assert client.get("/api/v1/performers", headers=auth).status_code == 401


def test_oidc_pkce_and_cryptographic_callback(client, db, monkeypatch):
    import time
    from urllib.parse import parse_qs, urlparse

    from authlib.jose import JsonWebKey, jwt

    from musicstudio.security import google_client

    monkeypatch.setattr(settings(), "google_client_id", "test-google-client")
    monkeypatch.setattr(settings(), "google_client_secret", "test-only-secret")
    google = google_client()
    metadata = {
        "issuer": "https://accounts.google.com",
        "authorization_endpoint": "https://accounts.google.com/o/oauth2/v2/auth",
        "token_endpoint": "https://oauth2.googleapis.com/token",
        "jwks_uri": "https://www.googleapis.com/oauth2/v3/certs",
        "id_token_signing_alg_values_supported": ["RS256"],
    }
    google.load_server_metadata = AsyncMock(return_value=metadata)
    key = JsonWebKey.generate_key("RSA", 2048, {"kid": "offline-test"}, is_private=True)
    google.fetch_jwk_set = AsyncMock(return_value={"keys": [key.as_dict(is_private=False)]})
    with patch("musicstudio.security.google_client", return_value=google):
        start = client.get("/api/v1/auth/google/start", follow_redirects=False)
        query = parse_qs(urlparse(start.headers["location"]).query)
        assert query["code_challenge_method"] == ["S256"]
        assert query["code_challenge"] and query["state"] and query["nonce"]
        assert set(query["scope"][0].split()) == {"openid", "email", "profile"}
        claims = {
            "iss": metadata["issuer"],
            "aud": "test-google-client",
            "sub": "offline-verified-subject",
            "iat": int(time.time()),
            "exp": int(time.time()) + 600,
            "nonce": query["nonce"][0],
            "email": "oidc@example.com",
            "email_verified": True,
            "name": "Offline OIDC",
        }
        signed = jwt.encode({"alg": "RS256", "kid": "offline-test"}, claims, key).decode()
        google.fetch_access_token = AsyncMock(
            return_value={"id_token": signed, "access_token": "offline-access-token", "token_type": "Bearer"}
        )
        callback = client.get(
            "/api/v1/auth/google/callback",
            params={"code": "offline-code", "state": query["state"][0]},
            follow_redirects=False,
        )
        assert callback.status_code == 303
        google.fetch_access_token.assert_awaited_once()
        assert google.fetch_access_token.call_args.kwargs.get("code_verifier")
        assert "HttpOnly" in callback.headers["set-cookie"]
        assert client.get("/api/v1/auth/me").json()["provider"] == "google"
        assert not any("youtube" in value for value in query["scope"])


@pytest.mark.parametrize("invalid", ["signature", "issuer", "audience", "expiry", "nonce"])
def test_oidc_rejects_invalid_signed_claims(client, monkeypatch, invalid):
    import asyncio
    import time

    from authlib.jose import JsonWebKey, jwt
    from joserfc.errors import JoseError

    from musicstudio.security import google_client

    monkeypatch.setattr(settings(), "google_client_id", "test-google-client")
    monkeypatch.setattr(settings(), "google_client_secret", "test-only-secret")
    google = google_client()
    google.load_server_metadata = AsyncMock(
        return_value={
            "issuer": "https://accounts.google.com",
            "id_token_signing_alg_values_supported": ["RS256"],
        }
    )
    key = JsonWebKey.generate_key("RSA", 2048, {"kid": "offline-test"}, is_private=True)
    google.fetch_jwk_set = AsyncMock(return_value={"keys": [key.as_dict(is_private=False)]})
    claims = {
        "iss": "https://accounts.google.com",
        "aud": "test-google-client",
        "sub": "test",
        "iat": int(time.time()),
        "exp": int(time.time()) + 600,
        "nonce": "expected",
    }
    if invalid == "signature":
        signing = JsonWebKey.generate_key("RSA", 2048, {"kid": "offline-test"}, is_private=True)
    else:
        signing = key
    if invalid == "issuer":
        claims["iss"] = "https://attacker.example"
    if invalid == "audience":
        claims["aud"] = "wrong-client"
    if invalid == "expiry":
        claims["exp"] = int(time.time()) - 1000
    if invalid == "nonce":
        claims["nonce"] = "replayed"
    signed = jwt.encode({"alg": "RS256", "kid": "offline-test"}, claims, signing).decode()
    with pytest.raises((JoseError, ValueError)):
        asyncio.run(google.parse_id_token({"id_token": signed, "access_token": "offline"}, nonce="expected"))


def test_cli_pairing_requires_approval_and_is_one_time(client, people):
    grant = client.post("/api/v1/auth/cli/start").json()
    assert (
        client.post("/api/v1/auth/cli/poll", json={"device_code": grant["device_code"]}).json()["status"]
        == "pending"
    )
    assert client.post("/api/v1/auth/cli/approve", json={"user_code": grant["user_code"]}).status_code == 401
    assert (
        client.post(
            "/api/v1/auth/cli/approve", headers=people[0][2], json={"user_code": grant["user_code"]}
        ).status_code
        == 200
    )
    token = client.post("/api/v1/auth/cli/poll", json={"device_code": grant["device_code"]}).json()["token"]
    assert client.post("/api/v1/auth/cli/poll", json={"device_code": grant["device_code"]}).status_code == 404
    profile = client.get("/api/v1/auth/me", headers={"Authorization": "Bearer " + token}).json()
    assert profile["id"] == str(people[0][0])


def test_explicit_legacy_assignment_preserves_bytes(db, people, tmp_path):
    from typer.testing import CliRunner

    from musicstudio.cli import app as cli
    from musicstudio.storage import LocalStorage, checksum

    ua, wa, _ = people[0]
    store = LocalStorage(settings().media_root)
    payload = b"legacy original, preserve me"
    store.put("checks/legacy.txt", payload)
    asset = Asset(
        logical_key="checks/legacy.txt",
        checksum=checksum(payload),
        size=len(payload),
        media_type="text/plain",
        source="legacy",
    )
    db.add(asset)
    db.commit()
    asset_id = asset.id
    runner = CliRunner()
    arguments = ["admin", "assign-legacy", str(wa), str(ua)]
    assert runner.invoke(cli, arguments).exit_code == 2
    result = runner.invoke(cli, [*arguments, "--confirm"])
    assert result.exit_code == 0, result.output
    db.expire_all()
    updated = db.get(Asset, asset_id)
    assert updated.workspace_id == wa and updated.created_by_user_id == ua
    assert store.get(updated.logical_key) == payload
    assert store.get("checks/legacy.txt") == payload
