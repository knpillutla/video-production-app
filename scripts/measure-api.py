import json
import statistics
import time
from musicstudio.cli import request

samples=[]
for _ in range(100):
    started=time.perf_counter()
    request('GET','/performers',params={'limit':24})
    samples.append((time.perf_counter()-started)*1000)
samples.sort()
result={'requests':len(samples),'p50_ms':round(statistics.median(samples),2),'p95_ms':round(samples[94],2),'budget_ms':250}
print(json.dumps(result))
if result['p95_ms']>250:
    raise SystemExit(1)
