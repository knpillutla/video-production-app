"""Verify approved finishing records and all deliverable checksums across restart."""
import hashlib
import json
import sys
from pathlib import Path
import httpx
values = {'MUSICSTUDIO_API_TOKEN': 'e2e-only-no-live-provider-keys', 'MUSICSTUDIO_API_PORT': '18001'}
base='http://localhost:'+values.get('MUSICSTUDIO_API_PORT','8000')+'/api/v1'
client=httpx.Client(headers={'Authorization':'Bearer '+values['MUSICSTUDIO_API_TOKEN']},timeout=60)
state_path=Path('test-results/phase6-persistence.json')
def get(path):
    r=client.get(base+path);r.raise_for_status();return r.json()
def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
def asset_hash(identifier):
    hashed=hashlib.sha256()
    with client.stream('GET',base+f'/assets/{identifier}/download') as r:
        r.raise_for_status()
        for chunk in r.iter_bytes():hashed.update(chunk)
    return hashed.hexdigest()
if sys.argv[1]=='record':
    ids=json.loads(Path('test-results/phase6-ids.json').read_text())
    row=get('/exports/'+ids['export_id']);assert row['status']=='approved'
    state={'id':row['id'],'record':digest(row),'review_report':digest(get('/exports/'+row['id']+'/report')),'assets':{row[key]:asset_hash(row[key]) for key in ['video_asset_id','audio_asset_id','report_asset_id']}}
    state_path.write_text(json.dumps(state));print('Recorded approved final master, quality review and three deliverable hashes.')
else:
    state=json.loads(state_path.read_text());assert digest(get('/exports/'+state['id']))==state['record'];assert digest(get('/exports/'+state['id']+'/report'))==state['review_report']
    for identifier,expected in state['assets'].items():assert asset_hash(identifier)==expected
    print('Approved final export, human review, MP4, mastered WAV and QC report survived restart unchanged.')

