import json
import uuid

from test_phase2 import approved_band, create_production
from test_phase5 import configured_media

from musicstudio.models import Performer


def test_world_language_tags_and_custom_culture_are_saved(client, auth):
    response = client.post(
        "/api/v1/performers",
        headers=auth,
        json={
            "name": "Global ensemble",
            "performer_type": "band",
            "languages": ["es-419", "sw", "zh-Hant", "x-studio"],
            "culture": "Coastal diaspora / contemporary fusion",
            "creative_instructions": "Soulful acoustic sessions with comfortable seating",
        },
    )
    assert response.status_code == 201, response.text
    assert response.json()["languages"] == ["es-419", "sw", "zh-hant", "x-studio"]
    assert response.json()["culture"] == "Coastal diaspora / contemporary fusion"


def test_cultural_style_context_and_new_take_variation_preserve_idempotency(
    client, auth, db, tmp_path, monkeypatch
):
    configured_media(tmp_path, monkeypatch)
    artist, identity = approved_band(client, auth, count=1)
    row = db.get(Performer, uuid.UUID(artist["id"]))
    row.languages = ["es-419"]
    row.culture = "Mexican acoustic fusion"
    row.region = "Oaxaca"
    db.commit()
    instruction = client.post(
        f"/api/v1/performers/{artist['id']}/creative-instructions",
        headers=auth,
        json={"content": "Soulful sessions, linen shirts, comfortable chairs, no religious symbols"},
    )
    assert instruction.status_code == 201
    production = create_production(client, auth, artist, identity)
    look = production["look_bible"]
    assert client.post(f"/api/v1/looks/{look['id']}/approve", headers=auth).status_code == 200
    assert look["content"]["cultural_context"]["language_names"] == ["Spanish"]
    assert "linen shirts" in look["content"]["cultural_context"]["artist_instructions"]
    body = {
        "role": "image",
        "look_bible_id": look["id"],
        "member_ids": [identity["members"][0]["member_id"]],
        "prompt": "Quiet soulful jam with soft window light",
        "performance_style": "soulful",
        "license_evidence": "Original synthetic performers owned by the studio",
    }

    def propose(key):
        response = client.post(
            f"/api/v1/productions/{production['id']}/media/generation-requests",
            headers={**auth, "Idempotency-Key": key},
            json=body,
        )
        assert response.status_code == 201, response.text
        return response.json()

    first = propose("culture-session-first")
    same = propose("culture-session-first")
    another = propose("culture-session-second")
    assert first["id"] == same["id"] != another["id"]
    prompt = json.loads(first["payload"]["provider_prompt"])
    assert prompt["cultural_context"]["culture"] == "Mexican acoustic fusion"
    assert prompt["cultural_context"]["region"] == "Oaxaca"
    assert prompt["song_performance_direction"]["style"] == "soulful"
    assert "seating" in prompt["song_performance_direction"]["wardrobe_background_seating"]
    assert prompt["cast"][0]["member_id"] == identity["members"][0]["member_id"]
    assert (
        json.loads(another["payload"]["provider_prompt"])["song_performance_direction"]["variation_id"]
        != prompt["song_performance_direction"]["variation_id"]
    )
