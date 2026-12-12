"""Verify approved YouTube editorial records and media checksums after restart."""
import hashlib
import json
import sys
from pathlib import Path
import httpx

values = {'MUSICSTUDIO_API_TOKEN': 'e2e-only-no-live-provider-keys', 'MUSICSTUDIO_API_PORT': '18001'}
base = "http://localhost:" + values.get("MUSICSTUDIO_API_PORT", "8000") + "/api/v1"
client = httpx.Client(headers={"Authorization": "Bearer " + values["MUSICSTUDIO_API_TOKEN"]}, timeout=60)
state_path = Path("test-results/phase7-persistence.json")

def get(path):
    result = client.get(base + path)
    result.raise_for_status()
    return result.json()

def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True).encode()).hexdigest()

def asset_hash(identifier):
    checksum = hashlib.sha256()
    with client.stream("GET", base + f"/assets/{identifier}/download") as result:
        result.raise_for_status()
        for chunk in result.iter_bytes():
            checksum.update(chunk)
    return checksum.hexdigest()

if sys.argv[1] == "record":
    ids = json.loads(Path("test-results/phase7-ids.json").read_text())
    package = get("/youtube/packages/" + ids["package_id"])
    clip = get("/youtube/clips/" + ids["clip_id"])
    assert package["status"] == clip["status"] == "approved"
    assets = package["content"]["thumbnail_asset_ids"] + [clip["asset_id"]]
    state = {"package_id": package["id"], "clip_id": clip["id"], "package": digest(package), "clip": digest(clip), "assets": {key: asset_hash(key) for key in assets}}
    state_path.write_text(json.dumps(state))
    print("Recorded approved package, clip and thumbnail/media checksums.")
else:
    state = json.loads(state_path.read_text())
    assert digest(get("/youtube/packages/" + state["package_id"])) == state["package"]
    assert digest(get("/youtube/clips/" + state["clip_id"])) == state["clip"]
    for key, expected in state["assets"].items():
        assert asset_hash(key) == expected
    print("PASS: approved publishing package, clip and media survived restart unchanged.")

