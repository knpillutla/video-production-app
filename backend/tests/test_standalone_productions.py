from unittest.mock import patch

from sqlalchemy import select

from musicstudio.models import Performer, Production


def test_standalone_formats_and_performance_guard(client, auth, db):
    for kind in ["music_video_still", "cinematic_music_video"]:
        response = client.post(
            "/api/v1/productions",
            headers=auth,
            json={
                "title": "Artistless landscape",
                "format_key": kind,
            },
        )
        assert response.status_code == 201, response.text
        project = response.json()
        assert project["performer_id"] is None
        assert project["identity_version_id"] is None
        assert project["look_bible"]["content"]["members"] == []
        assert client.get("/api/v1/productions/" + project["id"], headers=auth).status_code == 200
    response = client.post(
        "/api/v1/productions",
        headers=auth,
        json={
            "title": "Performance",
            "format_key": "studio_session",
        },
    )
    assert response.status_code == 409
    assert db.scalar(select(Performer)) is None


def test_llm_brief_requires_approval_and_runs_once(client, auth, tmp_path, monkeypatch):
    from test_phase3 import configure

    from musicstudio.tasks import execute

    configure(tmp_path, monkeypatch)
    response = client.post(
        "/api/v1/creative-plans",
        headers={**auth, "Idempotency-Key": "llm-context-test"},
        json={
            "title": "Spiritual fantasy",
            "theme": "spiritual_devotional",
            "subject": "Shirdi Sai Baba",
            "world": "fantasy",
            "visual_grandeur": "epic",
        },
    )
    assert response.status_code == 201, response.text
    plan = response.json()
    assert plan["status"] == "proposed" and plan["estimate_microusd"] > 0
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 1000000})
    assert (
        client.post("/api/v1/creative-plans/" + plan["id"] + "/approve", headers=auth, json={}).status_code
        == 422
    )
    response = client.post(
        "/api/v1/creative-plans/" + plan["id"] + "/approve",
        headers=auth,
        json={
            "acknowledge_paid_operation": True,
            "acknowledge_external_transfer": True,
        },
    )
    assert response.status_code == 200, response.text
    generated = {
        "lyrics_brief": "Respectful Telugu devotional lyrics.",
        "music_brief": "Telugu orchestral devotional melody.",
        "image_brief": "Epic luminous spacious fantasy temple.",
    }
    with patch(
        "musicstudio.creative_plans.provider_generate",
        return_value={
            "content": generated,
            "usage": {"input_tokens": 10, "output_tokens": 20},
            "response_id": "mock-brief",
        },
    ) as provider:
        execute(plan["id"])
        execute(plan["id"])
    assert provider.call_count == 1
    assert "Shirdi Sai Baba" in provider.call_args.args[3]
    assert "fantasy" in provider.call_args.args[3]
    ready = client.get("/api/v1/creative-plans/" + plan["id"], headers=auth).json()
    assert ready["status"] == "ready" and ready["effective"] == generated
    funds = client.get("/api/v1/budget", headers=auth).json()
    assert funds["reserved_microusd"] == 0 and funds["spent_microusd"] == 50


def test_reviewed_context_starts_artistless_song_and_production(client, auth, db):
    headers = {**auth, "Idempotency-Key": "standalone-creative-plan"}
    selection = {
        "title": "Devotional fantasy",
        "language": "te",
        "theme": "spiritual_devotional",
        "subject": "Shirdi Sai Baba",
        "world": "fantasy",
        "image_count": 3,
        "visual_grandeur": "epic",
        "brief_override": "A luminous, dignified devotional fantasy with orchestral melody.",
    }
    with patch(
        "musicstudio.creative_plans.lyrics_configuration",
        side_effect=AssertionError("No LLM call for override"),
    ):
        response = client.post("/api/v1/creative-plans", headers=headers, json=selection)
    assert response.status_code == 201, response.text
    plan = response.json()
    assert plan["status"] == "ready"
    assert plan["estimate_microusd"] == 0
    briefs = {
        "lyrics_brief": "User-reviewed dignified Telugu devotional lyrics.",
        "music_brief": "Telugu devotional orchestral melody with a hummable refrain.",
        "image_brief": "Epic luminous fantasy temple, dignified Sai Baba, spacious composition.",
    }
    from fastapi import HTTPException

    with patch("musicstudio.music.propose_generation", side_effect=HTTPException(503, "Disabled")):
        response = client.post(
            "/api/v1/creative-plans/" + plan["id"] + "/start", headers=auth, json={"briefs": briefs}
        )
    assert response.status_code == 200, response.text
    started = response.json()
    project = db.scalar(select(Production))
    assert project.performer_id is None and project.identity_version_id is None
    assert str(project.song_id) == started["song_id"]
    assert project.instructions == briefs["image_brief"]
    context = client.get("/api/v1/songs/" + started["song_id"] + "/creative-context", headers=auth).json()
    assert context["plan"]["effective"] == briefs
    assert context["plan"]["selection"]["image_count"] == 3
    repeat = client.post(
        "/api/v1/creative-plans/" + plan["id"] + "/start", headers=auth, json={"briefs": briefs}
    )
    assert repeat.json()["song_id"] == started["song_id"]
    assert len(db.scalars(select(Production)).all()) == 1
    assert db.scalar(select(Performer)) is None
