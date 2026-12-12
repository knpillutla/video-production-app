import copy
import uuid

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_phase4 import setup
from test_phase5 import approve, movie, upload
from test_security import people  # noqa: F401

from musicstudio.editing import Recipe
from musicstudio.finishing_contracts import FinishSettings, windows
from musicstudio.tasks import execute


def prepare(client, auth, tmp_path, aspect="16:9"):
    p, _, _ = setup(client, auth)
    clip = approve(client, auth, upload(client, auth, p, movie(tmp_path)))
    picture = str(uuid.uuid4())
    titles = str(uuid.uuid4())
    credit = str(uuid.uuid4())
    recipe = {
        "duration_seconds": 2,
        "fps": 25,
        "aspect": aspect,
        "tracks": [
            {"id": picture, "name": "Picture and live audio", "kind": "video"},
            {"id": titles, "name": "Credits", "kind": "text"},
        ],
        "entries": [
            {
                "id": str(uuid.uuid4()),
                "track_id": picture,
                "clip_id": clip["id"],
                "start": 0,
                "source_out": 2,
            },
            {
                "id": credit,
                "track_id": titles,
                "start": 0,
                "source_out": 2,
                "text": "Music and video: Studio test",
                "y": 0.8,
                "height": 0.18,
                "font_size": 36,
            },
        ],
        "markers": [{"seconds": 0, "kind": "chapter", "label": "Opening = chapter #1"}],
    }
    edit = client.post(f"/api/v1/productions/{p['id']}/edits", headers=auth, json={"recipe": recipe}).json()
    approved = client.post(f"/api/v1/edits/{edit['id']}/approve", headers=auth)
    assert approved.status_code == 200, approved.text
    return p, clip, edit, {"resolution": "2160p", "credits_entry_id": credit, "source_color_reviewed": True}


def complete(client, auth, row):
    for _ in range(15):
        execute(row["id"])
        job = client.get(f"/api/v1/jobs/{row['id']}", headers=auth).json()
        if job["status"] in {"succeeded", "failed"}:
            break
    assert job["status"] == "succeeded", job
    result = client.get(f"/api/v1/exports/{row['id']}", headers=auth).json()
    assert result["status"] == "needs_review", result
    return result


def review():
    return {
        **{
            k: True
            for k in [
                "identity_continuity",
                "costumes_instruments_stage",
                "lip_sync_av_sync",
                "vocals_and_mix",
                "crowd_motion_frames",
                "subtitles_credits_rights",
                "warnings_reviewed",
            ]
        },
        "note": "Reviewed the final master, continuity, credits and every measured warning",
    }


@pytest.mark.parametrize("aspect,dimensions", [("16:9", [3840, 2160]), ("9:16", [2160, 3840])])
def test_actual_4k_original_render_master_qc_approval(client, auth, tmp_path, db, aspect, dimensions):
    from musicstudio.models import Asset
    from musicstudio.storage import storage

    p, clip, edit, settings = prepare(client, auth, tmp_path, aspect)
    original = client.get(f"/api/v1/assets/{clip['asset_id']}/download", headers=auth).content
    proxy = db.get(Asset, uuid.UUID(clip["proxy_asset_id"]))
    # Losing a playback proxy must not degrade or block original-source finishing.
    storage().path(proxy.logical_key).unlink()
    pre = client.post(f"/api/v1/edits/{edit['id']}/finishing/preflight", headers=auth, json=settings)
    assert pre.status_code == 200, pre.text
    assert pre.json()["expected_dimensions"] == dimensions and not pre.json()["native_4k_certified"]
    row = client.post(f"/api/v1/edits/{edit['id']}/exports", headers=auth, json=settings)
    assert row.status_code == 201, row.text
    result = complete(client, auth, row.json())
    assert result["report"]["technical_status"] == "passed", result["report"]
    assert [result["report"]["video"]["width"], result["report"]["video"]["height"]] == dimensions
    assert result["report"]["video"]["full_decode_passed"]
    assert result["report"]["encoded_audio"]["true_peak_dbtp"] <= -0.9
    assert result["report"]["mastering"]["original_masters_modified"] is False
    workspace = client.get("/api/v1/workspaces", headers=auth).json()[0]["id"]
    assert (
        client.get(
            f"/api/v1/exports/{result['id']}/file?workspace_id={workspace}",
            headers={**auth, "Range": "bytes=0-99"},
        ).status_code
        == 206
    )
    master = client.get(
        f"/api/v1/exports/{result['id']}/file?workspace_id={workspace}&kind=audio", headers=auth
    )
    assert master.status_code == 200 and len(master.content) > 48000
    assert client.get(f"/api/v1/assets/{clip['asset_id']}/download", headers=auth).content == original
    assert (
        client.post(
            f"/api/v1/exports/{result['id']}/approve", headers=auth, json={"note": "Missing attestations"}
        ).status_code
        == 422
    )
    final = client.post(f"/api/v1/exports/{result['id']}/approve", headers=auth, json=review())
    assert final.status_code == 200 and final.json()["status"] == "approved"
    assert client.get(f"/api/v1/exports/{result['id']}/report", headers=auth).json()["review"][
        "identity_continuity"
    ]
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE final_exports SET report='{}' WHERE id=:id"), {"id": result["id"]})
        db.commit()
    db.rollback()
    with pytest.raises(DBAPIError):
        db.execute(
            text("UPDATE media_assets SET checksum='changed' WHERE id=:id"), {"id": result["video_asset_id"]}
        )
        db.commit()
    db.rollback()
    delivered = db.get(Asset, uuid.UUID(result["video_asset_id"]))
    path = storage().path(delivered.logical_key)
    payload = path.read_bytes()
    path.write_bytes(bytes([payload[0] ^ 1]) + payload[1:])
    assert (
        client.get(f"/api/v1/exports/{result['id']}/file?workspace_id={workspace}", headers=auth).status_code
        == 409
    )
    path.write_bytes(payload)
    assert (
        client.get(
            f"/api/v1/exports/{result['id']}/file?workspace_id={workspace}",
            headers={**auth, "Range": "bytes=0-99"},
        ).status_code
        == 206
    )


def test_finishing_preflight_cancel_and_versioning(client, auth, tmp_path):
    p, clip, edit, settings = prepare(client, auth, tmp_path)
    assert (
        client.post(
            f"/api/v1/edits/{edit['id']}/exports",
            headers=auth,
            json={**settings, "credits_entry_id": str(uuid.uuid4())},
        ).status_code
        == 422
    )
    assert (
        client.post(
            f"/api/v1/edits/{edit['id']}/exports", headers=auth, json={**settings, "target_lufs": 0}
        ).status_code
        == 422
    )
    row = client.post(f"/api/v1/edits/{edit['id']}/exports", headers=auth, json=settings).json()
    assert client.post(f"/api/v1/edits/{edit['id']}/exports", headers=auth, json=settings).status_code == 409
    assert client.post(f"/api/v1/exports/{row['id']}/approve", headers=auth, json=review()).status_code == 409
    assert client.post(f"/api/v1/exports/{row['id']}/cancel", headers=auth).json()["status"] == "cancelled"
    execute(row["id"])
    assert client.get(f"/api/v1/jobs/{row['id']}", headers=auth).json()["status"] == "cancelled"
    newer = client.post(f"/api/v1/edits/{edit['id']}/exports", headers=auth, json=settings).json()
    assert newer["version"] == 2
    assert client.post(f"/api/v1/exports/{row['id']}/resume", headers=auth).status_code == 409


def test_frame_windows_have_no_gap_or_rounding_drift():
    track = str(uuid.uuid4())
    recipe = Recipe.model_validate(
        {
            "duration_seconds": 61.01,
            "fps": 30,
            "tracks": [{"id": track, "name": "Text", "kind": "text"}],
            "entries": [
                {
                    "id": str(uuid.uuid4()),
                    "track_id": track,
                    "start": 0.013,
                    "source_out": 1.017,
                    "text": "Credits",
                }
            ],
        }
    )
    plan = windows(recipe)
    assert sum(round(d * 30) for _, d in plan) == 1831
    assert all(abs((a + d) - b) < 1e-8 for (a, d), (b, _) in zip(plan, plan[1:], strict=False))


def test_checkpoint_recovery_and_failed_qc_block_approval(client, auth, tmp_path, monkeypatch, db):
    from unittest.mock import patch

    from musicstudio.models import FinalExport
    from musicstudio.music_jobs import TerminalJobError

    p, clip, edit, settings = prepare(client, auth, tmp_path)
    settings["resolution"] = "1080p"
    row = client.post(f"/api/v1/edits/{edit['id']}/exports", headers=auth, json=settings).json()
    execute(row["id"])
    stored = db.get(FinalExport, uuid.UUID(row["id"]))
    assert stored.checkpoint["stage"] == "assemble" and len(stored.checkpoint["chunks"]) == 1
    with patch(
        "musicstudio.finishing_jobs.restore", side_effect=TerminalJobError("Simulated disk unavailable")
    ):
        execute(row["id"])
    failed = client.get(f"/api/v1/exports/{row['id']}", headers=auth).json()
    assert failed["status"] == "failed"
    assert client.post(f"/api/v1/exports/{row['id']}/resume", headers=auth).status_code == 200
    with (
        patch("musicstudio.finishing_jobs.render_recipe") as render,
        patch(
            "musicstudio.finishing_jobs.quality",
            return_value={
                "technical_status": "failed",
                "findings": [
                    {"code": "clipping", "severity": "error", "message": "Injected clipping failure"}
                ],
            },
        ),
    ):
        result = complete(client, auth, row)
        assert not render.called
    assert client.post(f"/api/v1/exports/{row['id']}/approve", headers=auth, json=review()).status_code == 409
    assert result["report"]["technical_status"] == "failed"


def test_export_permissions_and_cross_workspace(client, tmp_path, db, people):  # noqa: F811
    from musicstudio.models import Membership

    (_, wa, ha), (ub, wb, hb) = people
    p, clip, edit, settings = prepare(client, ha, tmp_path)
    row = client.post(f"/api/v1/edits/{edit['id']}/exports", headers=ha, json=settings).json()
    assert client.get(f"/api/v1/exports/{row['id']}", headers=hb).status_code == 404
    assert client.get(f"/api/v1/exports/{row['id']}/report", headers=hb).status_code == 404
    assert client.get(f"/api/v1/exports/{row['id']}/file?workspace_id={wa}", headers=hb).status_code == 404
    db.add(Membership(user_id=ub, workspace_id=wa, role="viewer"))
    db.commit()
    viewer = {**hb, "X-Workspace-ID": str(wa)}
    assert client.get(f"/api/v1/exports/{row['id']}", headers=viewer).status_code == 200
    assert client.post(f"/api/v1/exports/{row['id']}/cancel", headers=viewer).status_code == 403
    assert (
        client.post(f"/api/v1/exports/{row['id']}/approve", headers=viewer, json=review()).status_code == 403
    )
    assert (
        client.post(f"/api/v1/edits/{edit['id']}/exports", headers=viewer, json=settings).status_code == 403
    )


def test_actual_qc_reports_wrong_raster_and_black_intervals(tmp_path):
    import subprocess

    from musicstudio.finishing_qc import quality

    path = tmp_path / "black.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-nostdin",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=black:s=320x180:r=25:d=3",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=3",
            "-c:v",
            "libx264",
            "-threads",
            "2",
            "-c:a",
            "aac",
            "-y",
            str(path),
        ],
        check=True,
    )
    recipe = Recipe.model_validate(
        {"duration_seconds": 3, "tracks": [{"id": str(uuid.uuid4()), "name": "Empty", "kind": "video"}]}
    )
    settings = FinishSettings(resolution="1080p", credits_entry_id=uuid.uuid4(), source_color_reviewed=True)
    report = quality(path, recipe, settings)
    assert report["technical_status"] == "failed"
    assert any(f["code"] == "resolution" for f in report["findings"])
    assert report["video"]["width"] == 320 and report["video"]["height"] == 180
    assert report["video"]["black_intervals"]


def test_silent_or_muted_timeline_is_blocked(client, auth, tmp_path):
    p, clip, edit, settings = prepare(client, auth, tmp_path)
    content = copy.deepcopy(edit["content"])
    content["entries"][0]["gain_db"] = -60
    draft = client.post(f"/api/v1/productions/{p['id']}/edits", headers=auth, json={"recipe": content}).json()
    assert client.post(f"/api/v1/edits/{draft['id']}/exports", headers=auth, json=settings).status_code == 409
    client.post(f"/api/v1/edits/{draft['id']}/approve", headers=auth)
    response = client.post(f"/api/v1/edits/{draft['id']}/exports", headers=auth, json=settings)
    assert response.status_code == 422 and "missing_audio" in response.text


def test_cancelled_worker_stops_running_process(client, auth, tmp_path):
    import sys

    from musicstudio.finishing_jobs import guarded_run
    from musicstudio.music_jobs import TerminalJobError

    p, clip, edit, settings = prepare(client, auth, tmp_path)
    row = client.post(f"/api/v1/edits/{edit['id']}/exports", headers=auth, json=settings).json()
    client.post(f"/api/v1/exports/{row['id']}/cancel", headers=auth)
    with pytest.raises(TerminalJobError, match="cancelled"):
        guarded_run([sys.executable, "-c", "import time; time.sleep(30)"], 60, uuid.UUID(row["id"]), 0)


def test_render_lease_heartbeat_is_owned_by_attempt(client, auth, tmp_path, db):
    from datetime import datetime, timedelta, timezone
    from unittest.mock import Mock

    from musicstudio.models import Job
    from musicstudio.tasks import renew_render_lease

    p, clip, edit, settings = prepare(client, auth, tmp_path)
    row = client.post(f"/api/v1/edits/{edit['id']}/exports", headers=auth, json=settings).json()
    job = db.get(Job, uuid.UUID(row["id"]))
    job.status = "running"
    job.attempts = 2
    job.lease_until = datetime.now(timezone.utc) - timedelta(seconds=10)
    db.commit()
    renew_render_lease(job.id, 2, Mock(wait=Mock(side_effect=[False, True])))
    db.expire_all()
    job = db.get(Job, job.id)
    assert job.lease_until > datetime.now(timezone.utc) + timedelta(seconds=200)
    unchanged = job.lease_until
    renew_render_lease(job.id, 1, Mock(wait=Mock(return_value=False)))
    db.expire_all()
    assert db.get(Job, job.id).lease_until == unchanged
