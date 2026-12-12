"""Verify approved Phase 3 records and original audio across a local restart."""
import hashlib
import json
import sys
from pathlib import Path
import httpx

values = {'MUSICSTUDIO_API_TOKEN': 'e2e-only-no-live-provider-keys', 'MUSICSTUDIO_API_PORT': '18001'}
base='http://localhost:'+values.get('MUSICSTUDIO_API_PORT','8000')+'/api/v1'
state_path=Path('test-results/phase3-persistence.json')

def digest(value):return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()

with httpx.Client(base_url=base,headers={'Authorization':'Bearer '+values['MUSICSTUDIO_API_TOKEN']},timeout=15,trust_env=False) as client:
    def get(path):
        response=client.get(path);response.raise_for_status();return response.json()
    def audio(identifier):
        response=client.get('/assets/'+identifier+'/download');response.raise_for_status()
        return hashlib.sha256(response.content).hexdigest()
    if sys.argv[1]=='record':
        document=get('/lyrics?q=Original%20Telugu')['items'][0]
        lyrics=get('/lyrics/'+document['id']+'/versions')
        song=get('/songs?q=Original%20master')['items'][0]
        versions=get('/songs/'+song['id']+'/versions')
        assert versions[0]['status']=='approved' and any(v['status']=='approved' for v in lyrics)
        version=versions[0]
        reports=get('/song-versions/'+version['id']+'/analysis')
        state={'document_id':document['id'],'song_id':song['id'],'version_id':version['id'],'asset_id':version['asset_id'],
               'lyrics':digest(lyrics),'versions':digest(versions),'reports':digest(reports),'audio':audio(version['asset_id'])}
        state_path.write_text(json.dumps(state))
        print('Recorded approved lyrics, audio versions, analysis history and original checksum.')
    else:
        state=json.loads(state_path.read_text())
        assert digest(get('/lyrics/'+state['document_id']+'/versions'))==state['lyrics']
        assert digest(get('/songs/'+state['song_id']+'/versions'))==state['versions']
        assert digest(get('/song-versions/'+state['version_id']+'/analysis'))==state['reports']
        assert audio(state['asset_id'])==state['audio']
        print('Phase 3 records and original audio survived the service restart unchanged.')

