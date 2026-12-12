"""Record/verify Phase 5 database and original-media fingerprints across restart."""
import hashlib
import json
import sys
from pathlib import Path
import httpx

values = {'MUSICSTUDIO_API_TOKEN': 'e2e-only-no-live-provider-keys', 'MUSICSTUDIO_API_PORT': '18001'}
base='http://localhost:'+values.get('MUSICSTUDIO_API_PORT','8000')+'/api/v1'
headers={'Authorization':'Bearer '+values['MUSICSTUDIO_API_TOKEN']}
state_path=Path('test-results/phase5-persistence.json')

client=httpx.Client(base_url=base,headers=headers,timeout=30)
def get(path):
    r=client.get(base+path);r.raise_for_status();return r.json()
def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True).encode()).hexdigest()
def asset_hash(identifier):
    result=hashlib.sha256()
    with httpx.stream('GET',base+f'/assets/{identifier}/download',headers=headers,timeout=30) as r:
        r.raise_for_status()
        for chunk in r.iter_bytes():result.update(chunk)
    return result.hexdigest()
if sys.argv[1]=='record':
    edits=[]
    for offset in range(0,1000,100):
        projects=get(f'/productions?limit=100&offset={offset}')['items']
        for p in projects:
            candidates=get(f"/productions/{p['id']}/edits")
            if len(candidates)>=2:
                edits=candidates;break
        if edits or len(projects)<100:break
    assert edits,'No versioned Phase 5 edit available'
    detail={e['id']:get('/edits/'+e['id']) for e in edits}
    media={key:clip for e in detail.values() for key,clip in e['media'].items()}
    state={'edits':{key:digest(value) for key,value in detail.items()},'media':{key:digest(value) for key,value in media.items()},'comments':{key:digest(get('/edits/'+key+'/comments')) for key in detail},'originals':{c['asset_id']:asset_hash(c['asset_id']) for c in media.values()}}
    state_path.write_text(json.dumps(state));print('Recorded edit versions, media, comments and original checksums.')
else:
    state=json.loads(state_path.read_text())
    for key,expected in state['edits'].items():assert digest(get('/edits/'+key))==expected
    for key,expected in state['media'].items():assert digest(get('/media/'+key))==expected
    for key,expected in state['comments'].items():assert digest(get('/edits/'+key+'/comments'))==expected
    for key,expected in state['originals'].items():assert asset_hash(key)==expected
    print('Edit versions, media, comments and original bytes survived restart unchanged.')

