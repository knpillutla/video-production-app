"""Verify Phase 4 records across a service restart; stores only IDs and hashes."""
import hashlib
import json
import sys
from pathlib import Path
import httpx

values = {'MUSICSTUDIO_API_TOKEN': 'e2e-only-no-live-provider-keys', 'MUSICSTUDIO_API_PORT': '18001'}
base = 'http://localhost:' + values.get('MUSICSTUDIO_API_PORT', '8000') + '/api/v1'
headers = {'Authorization': 'Bearer ' + values['MUSICSTUDIO_API_TOKEN']}
state_path = Path('test-results/phase4-persistence.json')

def get(path):
    response = httpx.get(base + path, headers=headers, timeout=15)
    response.raise_for_status()
    return response.json()

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

if sys.argv[1] == 'record':
    plans = []
    for production in get('/productions?limit=100')['items']:
        plans.extend(get(f"/productions/{production['id']}/direction"))
        if plans:
            break
    assert plans, 'No direction records available'
    stages = get('/stages')
    state_path.write_text(json.dumps({'plans': {p['id']: digest(p) for p in plans}, 'stages': digest(stages)}))
    print('Recorded direction and stage fingerprints for restart verification.')
else:
    state = json.loads(state_path.read_text())
    for identifier, expected in state['plans'].items():
        assert digest(get('/direction/' + identifier)) == expected
    assert digest(get('/stages')) == state['stages']
    print('Direction versions and reusable stages survived the API/web restart unchanged.')

