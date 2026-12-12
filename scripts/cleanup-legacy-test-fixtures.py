"""Remove only known timestamped fixtures created by the earlier live E2E runner."""
import json
import os
import re

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.models import LyricsDocument, Performer, Song

patterns=[('songs',Song,r'^(?:Original master|Cinematic French) \d+$'),('lyrics',LyricsDocument,r'^(?:Original Telugu|Cinematic French) \d+$'),('artists',Performer,r'^(?:E2E Telugu Solo|Verification Solo|Phase 2 E2E Band|Direction E2E|Image Plan E2E) \d+$')]
selected=[]
with Session(engine()) as db:
    for kind,cls,pattern in patterns:
        for row in db.scalars(select(cls)):
            name=getattr(row,'name',getattr(row,'title',''))
            if re.fullmatch(pattern,name): selected.append((kind,str(row.id),name))
removed=[]
with httpx.Client(base_url='http://localhost:8000/api/v1',headers={'Authorization':'Bearer '+os.environ['MUSICSTUDIO_API_TOKEN']},timeout=120) as client:
    for kind,identifier,name in selected:
        check=client.get(f'/artifacts/{kind}/{identifier}/deletion-preview')
        if check.status_code==404: continue
        check.raise_for_status()
        if check.json()['name']!=name: raise RuntimeError('Fixture name changed; stopping cleanup')
        result=client.request('DELETE',f'/artifacts/{kind}/{identifier}',json={'confirm_name':name})
        result.raise_for_status()
        if result.json()['status']!='succeeded': raise RuntimeError('File cleanup incomplete; inspect deletion history')
        removed.append({'kind':kind,'id':identifier,'name':name,'deletion_id':result.json()['id']})
        if len(removed)%10==0: print(json.dumps({'removed_so_far':len(removed)}),flush=True)
print(json.dumps({'removed_roots':len(removed),'removed':removed}),flush=True)
