import copy
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_phase2 import approved_band, create_production

from musicstudio.direction import Plan


def setup(client, auth, format="hybrid_music_video"):
    artist, ident = approved_band(client, auth, 3)
    p = create_production(client, auth, artist, ident, format)
    look = client.post(f"/api/v1/looks/{p['look_bible']['id']}/approve", headers=auth).json()
    return p, look, ident


def generate(client, auth, p, look, **kw):
    body = {
        "look_bible_id": look["id"],
        "coverage": "cinematic",
        "camera_count": 3,
        "setlist": [
            {"title": "తెలుగు ప్రారంభం", "duration_seconds": 120, "story": "A hopeful reunion"},
            {"title": "Interlude", "kind": "interlude", "duration_seconds": 30},
            {"title": "Encore", "kind": "encore", "duration_seconds": 90},
        ],
        **kw,
    }
    r = client.post(f"/api/v1/productions/{p['id']}/direction/generate", headers=auth, json=body)
    assert r.status_code == 201, r.text
    return r.json()


def manual_payload(row):
    return {
        "look_bible_id": row["look_bible_id"],
        "plan": copy.deepcopy({k: v for k, v in row["content"].items() if k in Plan.model_fields}),
    }


def test_direction_timeline_format_history_immutability_export(client, auth, db):
    p, look, ident = setup(client, auth)
    row = generate(client, auth, p, look)
    c = row["content"]
    assert len(c["shots"]) == 30 and c["shots"][0]["start"] == 0 and c["shots"][-1]["end"] == 240
    assert {s["scene"] for s in c["shots"]} == {"performance", "narrative"}
    assert [c["start"] for c in c["chapters"]] == [0, 120, 150]
    assert {p["member_id"] for p in c["stage"]["positions"]} == {m["member_id"] for m in ident["members"]}
    assert c["approvals"] == {"cost": False, "rights": False, "publication": False}
    r = client.post(f"/api/v1/direction/{row['id']}/approve", headers=auth)
    assert r.status_code == 200 and r.json()["status"] == "approved"
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE direction_plans SET content='{}' WHERE id=:id"), {"id": row["id"]})
        db.commit()
    db.rollback()
    payload = manual_payload(row)
    payload["plan"]["shots"][0]["description"] = "Manual revision"
    revised = client.post(f"/api/v1/productions/{p['id']}/direction", headers=auth, json=payload)
    assert (
        revised.status_code == 201 and revised.json()["version"] == 2 and revised.json()["status"] == "draft"
    )
    assert client.get(f"/api/v1/direction/{row['id']}", headers=auth).json()["content"] == c
    assert len(client.get(f"/api/v1/productions/{p['id']}/direction", headers=auth).json()) == 2
    csv = client.get(f"/api/v1/direction/{row['id']}/export?format=csv", headers=auth)
    assert csv.status_code == 200 and "camera_id" in csv.text and "తెలుగు" in csv.text


@pytest.mark.parametrize("coverage,count", [("quick", 12), ("extended", 60), ("full", 100)])
def test_coverage_and_short_audio(client, auth, coverage, count):
    p, look, _ = setup(client, auth, "performance_music_video")
    row = generate(client, auth, p, look, coverage=coverage)
    assert len(row["content"]["shots"]) == count
    assert all(s["scene"] == "performance" for s in row["content"]["shots"])
    short = generate(
        client, auth, p, look, coverage=coverage, setlist=[{"title": "Short", "duration_seconds": 5}]
    )
    assert len(short["content"]["shots"]) == 2


@pytest.mark.parametrize(
    "mutation", ["gap", "overlap", "outside", "camera", "member", "instrument", "duplicate", "nonfinite"]
)
def test_invalid_manual_plans(client, auth, mutation):
    p, look, _ = setup(client, auth)
    row = generate(client, auth, p, look)
    body = manual_payload(row)
    plan = body["plan"]
    if mutation == "gap":
        plan["shots"][1]["start"] += 1
    if mutation == "overlap":
        plan["shots"][1]["start"] -= 1
    if mutation == "outside":
        plan["stage"]["positions"][0]["x"] = 99
    if mutation == "camera":
        plan["shots"][0]["camera_id"] = "unknown"
    if mutation == "member":
        plan["stage"]["positions"][0]["member_id"] = str(uuid.uuid4())
    if mutation == "instrument":
        plan["shots"][0]["instrument"] = "unassigned tuba"
    if mutation == "duplicate":
        plan["stage"]["cameras"][1]["id"] = plan["stage"]["cameras"][0]["id"]
    if mutation == "nonfinite":
        plan["budget_usd"] = "NaN"
    assert client.post(f"/api/v1/productions/{p['id']}/direction", headers=auth, json=body).status_code == 422


def test_stage_versions_reuse_and_guards(client, auth, db):
    p, look, _ = setup(client, auth)
    row = generate(client, auth, p, look)
    payload = {"name": "Original concert stage", "stage": row["content"]["stage"]}
    profile = client.post("/api/v1/stages", headers=auth, json=payload).json()
    assert profile["version"] == 1 and profile["status"] == "draft"
    request = {
        "look_bible_id": look["id"],
        "stage_profile_id": profile["id"],
        "setlist": [{"title": "Stage reuse", "duration_seconds": 90}],
    }
    assert (
        client.post(
            f"/api/v1/productions/{p['id']}/direction/generate", headers=auth, json=request
        ).status_code
        == 409
    )
    assert client.post(f"/api/v1/stages/{profile['id']}/approve", headers=auth).status_code == 200
    assert (
        client.post(
            f"/api/v1/productions/{p['id']}/direction/generate", headers=auth, json=request
        ).status_code
        == 201
    )
    with pytest.raises(DBAPIError):
        db.execute(text("DELETE FROM stage_profiles WHERE id=:id"), {"id": profile["id"]})
        db.commit()
    db.rollback()
    assert client.post("/api/v1/stages", headers=auth, json=payload).json()["version"] == 2
    assert len(client.get("/api/v1/stages", headers=auth).json()) == 2


def test_context_requires_approved_look_and_matching_production(client, auth):
    artist, ident = approved_band(client, auth, 1)
    p = create_production(client, auth, artist, ident)
    body = {"look_bible_id": p["look_bible"]["id"], "setlist": [{"title": "Test", "duration_seconds": 60}]}
    assert (
        client.post(f"/api/v1/productions/{p['id']}/direction/generate", headers=auth, json=body).status_code
        == 409
    )
    client.post(f"/api/v1/looks/{p['look_bible']['id']}/approve", headers=auth)
    other = create_production(client, auth, artist, ident)
    assert (
        client.post(
            f"/api/v1/productions/{other['id']}/direction/generate", headers=auth, json=body
        ).status_code
        == 409
    )


def test_cross_workspace_and_roles(client, auth, db):
    from fastapi import Response

    from musicstudio.models import DirectionPlan, Membership
    from musicstudio.security import make_session, provision

    p, look, _ = setup(client, auth)
    row = generate(client, auth, p, look)
    stage = client.post(
        "/api/v1/stages", headers=auth, json={"name": "Protected", "stage": row["content"]["stage"]}
    ).json()
    user = provision(db, "test", "phase4-other", "Other", "other@example.com", True)
    token = make_session(db, user.id, Response(), True)
    headers = {"Authorization": "Bearer " + token}
    for path in [
        f"/productions/{p['id']}/direction",
        f"/direction/{row['id']}",
        f"/direction/{row['id']}/export",
    ]:
        assert client.get("/api/v1" + path, headers=headers).status_code == 404
    assert client.get("/api/v1/stages", headers=headers).json() == []
    assert client.post(f"/api/v1/direction/{row['id']}/approve", headers=headers).status_code == 404
    assert client.post(f"/api/v1/stages/{stage['id']}/approve", headers=headers).status_code == 404
    workspace = db.get(DirectionPlan, uuid.UUID(row["id"])).workspace_id
    member = Membership(workspace_id=workspace, user_id=user.id, role="viewer")
    db.add(member)
    db.commit()
    headers["X-Workspace-ID"] = str(workspace)
    assert client.get(f"/api/v1/direction/{row['id']}", headers=headers).status_code == 200
    assert client.post(f"/api/v1/direction/{row['id']}/approve", headers=headers).status_code == 403
    assert (
        client.post(
            f"/api/v1/productions/{p['id']}/direction", headers=headers, json=manual_payload(row)
        ).status_code
        == 403
    )
    assert (
        client.post(
            "/api/v1/stages", headers=headers, json={"name": "Denied", "stage": row["content"]["stage"]}
        ).status_code
        == 403
    )
    member.role = "producer"
    db.commit()
    assert client.post(f"/api/v1/direction/{row['id']}/approve", headers=headers).status_code == 403
    member.role = "reviewer"
    db.commit()
    assert client.post(f"/api/v1/direction/{row['id']}/approve", headers=headers).status_code == 200


def test_cli_direction_uses_shared_api():
    from unittest.mock import patch

    from typer.testing import CliRunner

    from musicstudio.cli import app

    identifier = str(uuid.uuid4())
    with patch("musicstudio.cli.request", return_value=[]) as request:
        r = CliRunner().invoke(app, ["direction", "list", identifier, "--json"])
    assert r.exit_code == 0, r.output
    assert request.call_args.args == ("GET", f"/productions/{identifier}/direction")


def test_invalid_generation_duration_and_singer_fail_validation(client, auth):
    p, look, _ = setup(client, auth)
    for item in [
        {"title": "Tiny", "duration_seconds": 0.000001},
        {"title": "Unknown singer", "duration_seconds": 60, "singer_member_ids": [str(uuid.uuid4())]},
    ]:
        response = client.post(
            f"/api/v1/productions/{p['id']}/direction/generate",
            headers=auth,
            json={"look_bible_id": look["id"], "setlist": [item]},
        )
        assert response.status_code == 422, response.text
