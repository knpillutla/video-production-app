import base64
import io
import uuid
from unittest.mock import patch

import pytest
from PIL import Image
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from typer.testing import CliRunner

from musicstudio.cli import app as cli
from musicstudio.models import (
    IdentityVersion,
    Membership,
)
from musicstudio.security import make_session, provision


def picture(color="navy"):
    out = io.BytesIO()
    Image.new("RGB", (64, 64), color).save(out, format="PNG")
    return base64.b64encode(out.getvalue()).decode()


def approved_band(client, auth, count=7):
    artist = client.post(
        "/api/v1/performers",
        headers=auth,
        json={
            "name": "Telugu Phase 2 Band",
            "performer_type": "solo" if count == 1 else "band",
            "members": [
                {
                    "name": f"Artist {i + 1}",
                    "role": "lead vocal" if i == 0 else "instrumentalist",
                    "instruments": ["flute" if i % 2 else "guitar"],
                }
                for i in range(count)
            ],
        },
    ).json()
    ident = client.post(f"/api/v1/performers/{artist['id']}/identities", headers=auth).json()
    for member in ident["members"]:
        response = client.post(
            f"/api/v1/identities/{ident['id']}/references",
            headers=auth,
            json={
                "member_id": member["member_id"],
                "image_base64": picture(),
                "permission_evidence": "Test-owned synthetic fixture; not a real performer photo",
            },
        )
        assert response.status_code == 201, response.text
    response = client.post(f"/api/v1/identities/{ident['id']}/approve", headers=auth)
    assert response.status_code == 200, response.text
    return artist, response.json()


def create_production(client, auth, artist, ident, format="studio_session", **extra):
    response = client.post(
        "/api/v1/productions",
        headers=auth,
        json={
            "performer_id": artist["id"],
            "identity_version_id": ident["id"],
            "title": "Phase 2 " + format,
            "format_key": format,
            **extra,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def observation(p, look):
    return {
        "look_bible_id": look["id"],
        "identity_version_id": p["identity_version_id"],
        "environment": look["content"]["environment"],
        "members": [
            {key: m[key] for key in ["member_id", "role", "instruments", "costume", "reference_asset_id"]}
            for m in look["content"]["members"]
        ],
    }


def test_same_seven_member_band_three_formats_and_look_versions(client, auth):
    artist, ident = approved_band(client, auth)
    results = [
        create_production(client, auth, artist, ident, f)
        for f in ["studio_session", "unplugged_concert", "festival_concert"]
    ]
    assert {p["identity_version_id"] for p in results} == {ident["id"]}
    contents = [p["look_bible"]["content"] for p in results]
    assert len({c["environment"] for c in contents}) == 3
    assert len({c["members"][0]["costume"] for c in contents}) == 3
    assert all(
        [(m["member_id"], m["role"], m["instruments"], m["reference_asset_id"]) for m in c["members"]]
        == [
            (m["member_id"], m["role"], m["instruments"], m["reference_asset_id"])
            for m in contents[0]["members"]
        ]
        for c in contents
    )
    p = results[0]
    first = p["look_bible"]
    approved = client.post(f"/api/v1/looks/{first['id']}/approve", headers=auth).json()
    assert approved["status"] == "approved"
    second = client.post(f"/api/v1/productions/{p['id']}/looks", headers=auth).json()
    assert second["version"] == 2 and second["status"] == "draft"
    history = client.get(f"/api/v1/productions/{p['id']}/looks", headers=auth).json()
    assert len(history) == 2 and history[1]["content"] == first["content"]
    assert all(v is False for v in second["content"]["approvals"].values())


def test_database_guards_approved_identity_references_assets_members_and_look(client, auth, db):
    artist, ident = approved_band(client, auth, 1)
    p = create_production(client, auth, artist, ident)
    look = client.post(f"/api/v1/looks/{p['look_bible']['id']}/approve", headers=auth).json()
    ref = ident["references"][0]
    changes = [
        ("UPDATE performer_versions SET members='[]'::jsonb WHERE id=:id", ident["id"]),
        ("DELETE FROM performer_versions WHERE id=:id", ident["id"]),
        ("UPDATE character_references SET permission_evidence='changed' WHERE id=:id", ref["id"]),
        ("DELETE FROM character_references WHERE id=:id", ref["id"]),
        ("UPDATE media_assets SET checksum='bad' WHERE id=:id", ref["asset_id"]),
        ("UPDATE performer_members SET name='changed' WHERE id=:id", ident["members"][0]["member_id"]),
        ("UPDATE production_look_bibles SET content='{}'::jsonb WHERE id=:id", look["id"]),
        ("UPDATE productions SET identity_version_id=:newid WHERE id=:id", p["id"]),
    ]
    for sql, identifier in changes:
        with pytest.raises(DBAPIError):
            db.execute(text(sql), {"id": uuid.UUID(identifier), "newid": uuid.uuid4()})
            db.commit()
        db.rollback()
    assert (
        client.post(
            f"/api/v1/identities/{ident['id']}/references",
            headers=auth,
            json={
                "member_id": ident["members"][0]["member_id"],
                "image_base64": picture(),
                "view": "profile",
                "permission_evidence": "Test-owned image",
            },
        ).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/performers/{artist['id']}/members/{ident['members'][0]['member_id']}",
            headers=auth,
            json={"name": "Other", "role": "singer"},
        ).status_code
        == 409
    )


def test_continuity_detects_identity_costume_stage_instrument_and_uncertainty(client, auth):
    artist, ident = approved_band(client, auth, 1)
    p = create_production(client, auth, artist, ident)
    look = client.post(f"/api/v1/looks/{p['look_bible']['id']}/approve", headers=auth).json()
    observed = observation(p, look)
    match = client.post(f"/api/v1/productions/{p['id']}/continuity", headers=auth, json=observed).json()
    assert match["metadata_matches"] and match["status"] == "needs_review"
    assert {"identity_uncertain", "visual_review_required"} <= {f["code"] for f in match["findings"]}
    observed["environment"] = "Wrong venue"
    observed["identity_version_id"] = str(uuid.uuid4())
    observed["members"][0]["instruments"] = ["drums"]
    observed["members"][0]["costume"] = "Wrong costume"
    observed["members"][0]["reference_asset_id"] = str(uuid.uuid4())
    failed = client.post(f"/api/v1/productions/{p['id']}/continuity", headers=auth, json=observed).json()
    assert failed["status"] == "failed"
    assert {"identity_version", "stage", "instrument", "costume", "reference"} <= {
        f["code"] for f in failed["findings"]
    }
    assert len(client.get(f"/api/v1/productions/{p['id']}/continuity", headers=auth).json()) == 2


def test_identity_approval_requires_master_for_every_member_and_fresh_snapshot(client, auth):
    a = client.post("/api/v1/performers", headers=auth, json={"name": "Draft singer"}).json()
    ident = client.post(f"/api/v1/performers/{a['id']}/identities", headers=auth).json()
    assert client.post(f"/api/v1/identities/{ident['id']}/approve", headers=auth).status_code == 409
    member = ident["members"][0]["member_id"]
    data = {
        "member_id": member,
        "image_base64": picture(),
        "permission_evidence": "I own this test reference",
    }
    assert (
        client.post(f"/api/v1/identities/{ident['id']}/references", headers=auth, json=data).status_code
        == 201
    )
    assert (
        client.post(f"/api/v1/identities/{ident['id']}/references", headers=auth, json=data).status_code
        == 409
    )
    assert (
        client.patch(
            f"/api/v1/performers/{a['id']}/members/{member}",
            headers=auth,
            json={"name": "Updated", "role": "vocal", "instruments": ["flute"]},
        ).status_code
        == 200
    )
    assert client.post(f"/api/v1/identities/{ident['id']}/approve", headers=auth).status_code == 409
    p = {
        "performer_id": a["id"],
        "identity_version_id": ident["id"],
        "title": "Blocked",
        "format_key": "studio_session",
    }
    assert client.post("/api/v1/productions", headers=auth, json=p).status_code == 409


@pytest.mark.parametrize("image", [base64.b64encode(b"not an image").decode(), "not!base64", "eA=="])
def test_reference_upload_rejects_invalid_image(client, auth, image):
    a = client.post("/api/v1/performers", headers=auth, json={"name": "Upload test"}).json()
    ident = client.post(f"/api/v1/performers/{a['id']}/identities", headers=auth).json()
    response = client.post(
        f"/api/v1/identities/{ident['id']}/references",
        headers=auth,
        json={
            "member_id": ident["members"][0]["member_id"],
            "image_base64": image,
            "permission_evidence": "Test ownership",
        },
    )
    assert response.status_code == 422


def test_automatic_and_manual_modes_preserve_gates_and_locked_fields(client, auth):
    artist, ident = approved_band(client, auth, 1)
    auto = create_production(client, auth, artist, ident, creative_mode="automatic")
    assert auto["look_bible"]["status"] == "approved"
    assert all(not v for v in auto["look_bible"]["content"]["approvals"].values())
    custom = create_production(
        client, auth, artist, ident, creative_mode="automatic", instructions="Cream and gold costumes"
    )
    assert custom["look_bible"]["status"] == "draft"
    c = auto["look_bible"]["content"]
    manual = {
        "environment": "Garden stage",
        "lighting": "Golden light",
        "palette": ["cream", "gold"],
        "camera": "Slow close-ups",
        "member_looks": [{"member_id": m["member_id"], "costume": "Cream and gold"} for m in c["members"]],
    }
    p = create_production(client, auth, artist, ident, creative_mode="manual", manual_look=manual)
    assert p["look_bible"]["content"]["members"][0]["costume"] == "Cream and gold"
    assert p["identity_version_id"] == ident["id"]
    manual["member_looks"][0]["member_id"] = str(uuid.uuid4())
    response = client.post(f"/api/v1/productions/{p['id']}/looks", headers=auth, json=manual)
    assert response.status_code == 422
    base = {
        "performer_id": artist["id"],
        "identity_version_id": ident["id"],
        "title": "Conflict",
        "format_key": "studio_session",
        "instructions": "bypass rights approval",
    }
    assert client.post("/api/v1/productions", headers=auth, json=base).status_code == 409
    base["instructions"] = ""
    base["format_key"] = "invented"
    assert client.post("/api/v1/productions", headers=auth, json=base).status_code == 422
    assert len(client.get("/api/v1/productions/formats", headers=auth).json()) == 15


def test_phase2_cross_tenant_and_viewer_denials(client, auth, db):
    from fastapi import Response

    artist, ident = approved_band(client, auth, 1)
    p = create_production(client, auth, artist, ident)
    other = provision(db, "test", "other-phase2", "Other", "other@example.com", True)
    token = make_session(db, other.id, Response(), True)
    h = {"Authorization": "Bearer " + token}
    for url in [
        f"/performers/{artist['id']}",
        f"/performers/{artist['id']}/identities",
        f"/references/{ident['references'][0]['id']}/preview",
        f"/productions/{p['id']}",
        f"/productions/{p['id']}/looks",
        f"/productions/{p['id']}/continuity",
    ]:
        assert client.get("/api/v1" + url, headers=h).status_code == 404, url
    assert client.get("/api/v1/productions", headers=h).json()["total"] == 0
    assert client.post(f"/api/v1/identities/{ident['id']}/approve", headers=h).status_code == 404
    assert client.post(f"/api/v1/looks/{p['look_bible']['id']}/approve", headers=h).status_code == 404
    target = db.get(IdentityVersion, uuid.UUID(ident["id"])).workspace_id
    db.add(Membership(workspace_id=target, user_id=other.id, role="viewer"))
    db.commit()
    h["X-Workspace-ID"] = str(target)
    assert client.post(f"/api/v1/performers/{artist['id']}/identities", headers=h).status_code == 403
    assert client.post(f"/api/v1/looks/{p['look_bible']['id']}/approve", headers=h).status_code == 403
    assert (
        client.get(f"/api/v1/references/{ident['references'][0]['id']}/preview", headers=h).headers[
            "content-type"
        ]
        == "image/png"
    )


def test_phase2_cli_uses_same_api(client, auth):
    artist, ident = approved_band(client, auth, 1)

    def call(method, url, **kwargs):
        kwargs.pop("timeout", None)
        return client.request(method, "/api/v1" + url.split("/api/v1")[1], **kwargs)

    with patch("musicstudio.cli.httpx.request", side_effect=call):
        result = CliRunner().invoke(
            cli,
            [
                "productions",
                "create",
                "--performer",
                artist["id"],
                "--identity",
                ident["id"],
                "--title",
                "CLI Phase 2",
                "--format",
                "studio_session",
                "--json",
            ],
        )
    assert result.exit_code == 0, result.output
    assert client.get("/api/v1/productions", headers=auth).json()["items"][0]["title"] == "CLI Phase 2"


def test_reference_download_has_image_extension_and_preview_is_bounded(client, auth):
    _, ident = approved_band(client, auth, 1)
    ref = ident["references"][0]
    downloaded = client.get(f"/api/v1/assets/{ref['asset_id']}/download", headers=auth)
    assert downloaded.status_code == 200 and downloaded.headers["content-disposition"].endswith('.png"')
    image = Image.open(
        io.BytesIO(client.get(f"/api/v1/references/{ref['id']}/preview", headers=auth).content)
    )
    assert image.width <= 384 and image.height <= 384


