import json
import uuid
from unittest.mock import patch

import httpx
import pytest
from test_phase3 import configure, content

from musicstudio.cinematic_music import cinematic_direction
from musicstudio.models import Job, LyricsGeneration
from musicstudio.music_providers import combined_prompt, submit


@pytest.mark.parametrize('code,name', [('te','Telugu'),('ta','Tamil'),('fr','French'),('ja','Japanese'),('ar','Arabic'),('es','Spanish')])
def test_every_language_has_its_own_cinematic_target(code, name):
    direction = cinematic_direction(code, 'ar_rahman')
    assert name in direction['quality_target']
    assert 'hummable' in direction['music']
    if code != 'te':
        assert 'Telugu' not in json.dumps(direction)


def test_lyrics_and_suno_share_selected_direction_without_paid_generation(client, auth, db, tmp_path, monkeypatch):
    configure(tmp_path, monkeypatch)
    doc = client.post('/api/v1/lyrics', headers=auth, json={'title':'French film song','language':'fr','brief':{'composer_style':'ar_rahman','theme':'Hope'}}).json()
    proposal = client.post(f"/api/v1/lyrics/{doc['id']}/generation-requests", headers={**auth,'Idempotency-Key':'cinematic-french-lyrics'}, json={})
    assert proposal.status_code == 201, proposal.text
    stored = db.get(LyricsGeneration, uuid.UUID(proposal.json()['id']))
    direction = json.loads(stored.prompt)['cinematic_direction']
    assert direction['language_name'] == 'French' and direction['composer_style'] == 'ar_rahman'
    version = client.post(f"/api/v1/lyrics/{doc['id']}/versions", headers=auth, json={'content':content('Une melodie originale'), 'provenance_note':'Original test lyrics'}).json()
    assert client.post(f"/api/v1/lyrics-versions/{version['id']}/approve", headers=auth).status_code == 200
    song = client.post('/api/v1/songs', headers=auth, json={'title':'Film melody','language':'fr','music_brief':'Warm lyrical orchestration'}).json()
    response = client.post(f"/api/v1/songs/{song['id']}/generation-requests", headers={**auth,'Idempotency-Key':'cinematic-french-music'}, json={'prompt':'Emotional love melody','lyrics_version_id':version['id'],'license_evidence':'Licensed original music'})
    assert response.status_code == 201, response.text
    payload = response.json()['payload']
    assert payload['cinematic_direction']['composer_style'] == 'ar_rahman'
    assert payload['lyrics_production_brief'] == 'Original acoustic song'
    assert db.get(Job, uuid.UUID(response.json()['id'])) is None
    calls = []
    def handler(request):
        body = json.loads(request.content)
        calls.append(body)
        assert 'French-language film song' in body['tags']
        assert 'hummable' in body['tags'] and 'world fusion' in body['tags']
        assert 'Warm lyrical orchestration' in body['tags']
        assert 'Une melodie originale' in body['prompt']
        assert 'High-budget' not in body['prompt']
        return httpx.Response(200, json={'code':200,'task_id':'mock-task'})
    with patch('musicstudio.music_providers.httpx.Client', return_value=httpx.Client(transport=httpx.MockTransport(handler))):
        submit('musicapi','test-key','sonic-v6',payload)
    assert len(calls) == 1
    assert 'French-language' in combined_prompt(payload)
    override = client.post(f"/api/v1/songs/{song['id']}/generation-requests", headers={**auth,'Idempotency-Key':'cinematic-style-override'}, json={'prompt':'Gentle soulful melody','composer_style':'ilayaraja','lyrics_version_id':version['id'],'license_evidence':'Licensed original music'})
    assert override.status_code == 201, override.text
    assert override.json()['payload']['cinematic_direction']['composer_style'] == 'ilayaraja'


def test_invalid_composer_option_is_rejected(client, auth):
    response = client.post('/api/v1/lyrics', headers=auth, json={'title':'Invalid','brief':{'composer_style':'unknown'}})
    assert response.status_code == 422
