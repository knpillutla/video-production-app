import io
import json
import uuid
from unittest.mock import patch

import httpx
import pytest
from PIL import Image
from sqlalchemy import select, text
from sqlalchemy.exc import DBAPIError
from test_phase5 import configured_media
from test_security import people  # noqa: F401

from musicstudio.models import IdentityImagePlan, Job, Membership, WorkspaceBudget
from musicstudio.tasks import execute

REVIEW = {
    "acknowledge_paid_operation": True,
    "acknowledge_external_transfer": True,
    "fictional_character_rights_reviewed": True,
}


def test_fal_zimage_queue_uses_group_reference_without_resubmission(client, auth, db, tmp_path, monkeypatch):
    path, config = configured_media(tmp_path, monkeypatch, platform="fal")
    config["roles"]["image"]["model"] = "fal-ai/z-image/turbo"
    config["pricing"].pop("fal_image")
    path.write_text(json.dumps(config))
    artist, plan = make_plan(client, auth)
    assert plan["estimate_microusd"] == 20_000
    assert plan["payload"]["image_sizes"][0] == {"width": 1920, "height": 1024}
    assert "generous visible gaps" in plan["payload"]["group_prompt"]
    def download(url, hosts, output, **kwargs):
        output.write_bytes(png())
    result = {"images": [{"url": "https://fal.media/result.png"}]}
    with patch("musicstudio.identity_image_jobs.submit_fal", side_effect=["group", "portrait1", "portrait2"]) as paid, \
         patch("musicstudio.identity_image_jobs.poll_fal", side_effect=[None, result, result, result]), \
         patch("musicstudio.identity_image_jobs.download_media", side_effect=download), \
         patch("musicstudio.identity_image_jobs.submit_image_openai") as openai:
        approve(client, auth, plan)
        for _ in range(4):
            execute(plan["id"])
        assert paid.call_count == 3
        assert paid.call_args_list[0].args[1] == "fal-ai/z-image/turbo"
        assert "image_url" not in paid.call_args_list[0].args[2]
        assert paid.call_args_list[1].args[1] == "fal-ai/z-image/turbo/image-to-image"
        assert paid.call_args_list[1].args[2]["image_url"].startswith("data:image/png;base64,")
        assert paid.call_args_list[1].args[2]["enable_prompt_expansion"] is False
        openai.assert_not_called()
    assert client.get(f"/api/v1/performers/{artist['id']}/image-plans", headers=auth).json()[0]["status"] == "needs_review"


def make_plan(client, auth, count=2):
    artist = client.post(
        "/api/v1/performers",
        headers=auth,
        json={
            "name": "Bootstrap jam band",
            "performer_type": "band",
            "languages": ["te"],
            "culture": "Telangana",
            "creative_instructions": "Soulful linen-clad acoustic session",
            "members": [
                {"name": f"Character {i + 1}", "role": "musician", "instruments": ["guitar"]}
                for i in range(count)
            ],
        },
    ).json()
    response = client.post(
        f"/api/v1/performers/{artist['id']}/image-plans",
        headers={**auth, "Idempotency-Key": "bootstrap-image-plan"},
        json={"performance_style": "soulful", "instructions": "Comfortable chairs and a timber backdrop"},
    )
    assert response.status_code == 201, response.text
    return artist, response.json()


def png():
    output = io.BytesIO()
    Image.new("RGB", (320, 200), "teal").save(output, "PNG")
    return output.getvalue()


def approve(client, auth, plan):
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 10_000_000})
    response = client.post(f"/api/v1/identity-image-plans/{plan['id']}/approve", headers=auth, json=REVIEW)
    assert response.status_code == 200, response.text
    return response.json()


def test_plan_counts_cost_and_no_generation_before_explicit_approval(client, auth, db, tmp_path, monkeypatch):
    configured_media(tmp_path, monkeypatch)
    with patch("musicstudio.identity_image_jobs.submit_image_openai", return_value=png()) as paid:
        artist, plan = make_plan(client, auth, 7)
        assert plan["payload"]["character_count"] == 7 and plan["payload"]["image_count"] == 8
        assert plan["payload"]["unit_estimate_microusd"] == 200_000
        assert plan["estimate_microusd"] == 8 * plan["payload"]["unit_estimate_microusd"]
        assert db.get(Job, uuid.UUID(plan["id"])) is None
        assert client.get(f"/api/v1/performers/{artist['id']}/identities", headers=auth).json() == []
        assert (
            client.post(
                f"/api/v1/identity-image-plans/{plan['id']}/approve", headers=auth, json={}
            ).status_code
            == 422
        )
        assert (
            client.post(
                f"/api/v1/identity-image-plans/{plan['id']}/approve", headers=auth, json=REVIEW
            ).status_code
            == 409
        )
        paid.assert_not_called()


def test_group_and_portraits_create_draft_identity_once_and_settle_budget(
    client, auth, db, tmp_path, monkeypatch
):
    configured_media(tmp_path, monkeypatch)
    artist, plan = make_plan(client, auth)
    with patch("musicstudio.identity_image_jobs.submit_image_openai", return_value=png()) as paid:
        approved = approve(client, auth, plan)
        assert approved["identity_id"]
        member = artist["members"][0]
        assert (
            client.patch(
                f"/api/v1/performers/{artist['id']}/members/{member['id']}",
                headers=auth,
                json={"name": "Changed", "role": "musician", "instruments": []},
            ).status_code
            == 409
        )
        for _ in range(3):
            execute(plan["id"])
        assert paid.call_count == 3
        assert paid.call_args_list[0].args[3] == []
        assert paid.call_args_list[1].args[3] == [png()]
        assert all(call.kwargs["quality"] == "high" for call in paid.call_args_list)
        execute(plan["id"])
        assert paid.call_count == 3
    latest = client.get(f"/api/v1/performers/{artist['id']}/image-plans", headers=auth).json()[0]
    assert latest["status"] == "needs_review" and latest["group_asset_id"]
    identities = client.get(f"/api/v1/performers/{artist['id']}/identities", headers=auth).json()
    assert identities[0]["status"] == "draft" and len(identities[0]["references"]) == 2
    assert client.get(f"/api/v1/identity-image-plans/{plan['id']}/preview", headers=auth).status_code == 200
    assert client.post(f"/api/v1/identities/{identities[0]['id']}/approve", headers=auth).status_code == 200
    db.expire_all()
    row = db.get(IdentityImagePlan, uuid.UUID(plan["id"]))
    funds = db.scalar(select(WorkspaceBudget).where(WorkspaceBudget.workspace_id == row.workspace_id))
    assert funds.reserved_microusd == 0 and funds.spent_microusd == plan["estimate_microusd"]
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE identity_image_plans SET payload='{}' WHERE id=:id"), {"id": plan["id"]})
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(
            text("UPDATE media_assets SET checksum='changed' WHERE id=:id"), {"id": latest["group_asset_id"]}
        )
    db.rollback()


def test_unknown_paid_response_never_repeats_and_can_reconcile(client, auth, db, tmp_path, monkeypatch):
    configured_media(tmp_path, monkeypatch)
    _, plan = make_plan(client, auth)
    approve(client, auth, plan)
    with patch(
        "musicstudio.identity_image_jobs.submit_image_openai",
        side_effect=httpx.ReadTimeout("private response"),
    ) as paid:
        execute(plan["id"])
        execute(plan["id"])
        assert paid.call_count == 1
    latest = client.get(f"/api/v1/performers/{plan['performer_id']}/image-plans", headers=auth).json()[0]
    assert latest["status"] == "needs_reconciliation" and "private response" not in latest["error"]
    assert client.post(f"/api/v1/jobs/{plan['id']}/retry", headers=auth).status_code == 409
    assert client.post(f"/api/v1/identity-image-plans/{plan['id']}/resume", headers=auth).status_code == 409
    assert (
        client.post(
            f"/api/v1/identity-image-plans/{plan['id']}/reconcile",
            headers=auth,
            json={
                "actual_microusd": 0,
                "evidence": "Provider invoice confirms the failed request had no charge",
            },
        ).status_code
        == 200
    )
    db.expire_all()
    funds = db.scalar(select(WorkspaceBudget))
    assert funds.reserved_microusd == funds.spent_microusd == 0


def test_saved_response_recovers_without_repeating_paid_post(client, auth, tmp_path, monkeypatch):
    configured_media(tmp_path, monkeypatch)
    artist, plan = make_plan(client, auth, 1)
    approve(client, auth, plan)
    with patch("musicstudio.identity_image_jobs.submit_image_openai", return_value=png()) as paid:
        with patch(
            "musicstudio.identity_image_jobs.save_asset", side_effect=RuntimeError("interrupted import")
        ):
            execute(plan["id"])
        assert paid.call_count == 1
        assert (
            client.post(f"/api/v1/identity-image-plans/{plan['id']}/resume", headers=auth).status_code == 200
        )
        execute(plan["id"])
        assert paid.call_count == 1
        execute(plan["id"])
        assert paid.call_count == 2
    assert (
        client.get(f"/api/v1/performers/{artist['id']}/image-plans", headers=auth).json()[0]["status"]
        == "needs_review"
    )


def test_tenant_and_viewer_cannot_approve_image_charges(client, db, people, tmp_path, monkeypatch):  # noqa: F811
    configured_media(tmp_path, monkeypatch)
    (_, workspace, owner), (other_user, _, outsider) = people
    artist, plan = make_plan(client, owner)
    assert (
        client.post(
            f"/api/v1/identity-image-plans/{plan['id']}/approve", headers=outsider, json=REVIEW
        ).status_code
        == 404
    )
    db.add(Membership(workspace_id=workspace, user_id=other_user, role="viewer"))
    db.commit()
    viewer = {**outsider, "X-Workspace-ID": str(workspace)}
    assert (
        client.post(
            f"/api/v1/identity-image-plans/{plan['id']}/approve", headers=viewer, json=REVIEW
        ).status_code
        == 403
    )
    assert client.get(f"/api/v1/performers/{artist['id']}/image-plans", headers=viewer).status_code == 200
