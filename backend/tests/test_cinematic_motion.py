import json
import shutil
import subprocess
from unittest.mock import patch

import httpx
import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from test_phase2 import approved_band
from test_phase3 import song, upload, wav
from test_phase5 import configured_media
from test_security import people  # noqa: F401
from test_song_videos import REVIEW, png

from musicstudio.cinematic_motion import motion_request
from musicstudio.scene_options import SceneOptions, scene_timeline
from musicstudio.tasks import execute


def setup(client, auth, tmp_path, monkeypatch, seconds=11, **options):
    path, cfg = configured_media(tmp_path, monkeypatch)
    cfg["roles"]["cinematic_video"] = {
        "platform": "fal",
        "model": "fal-ai/kling-video/o3/standard/reference-to-video",
        "enabled": True,
    }
    cfg["roles"]["character_image"] = {"platform": "openai", "model": "gpt-image-1", "enabled": True}
    path.write_text(json.dumps(cfg))
    s = song(client, auth)
    version, result = upload(client, auth, s["id"], wav(seconds=seconds))
    execute(result["job_id"])
    assert client.post("/api/v1/song-versions/" + version["id"] + "/approve", headers=auth).status_code == 200
    response = client.post(
        "/api/v1/songs/" + s["id"] + "/videos",
        headers={**auth, "Idempotency-Key": "cinematic-scenes-test"},
        json={
            "song_version_id": version["id"],
            "video_type": "motion_cinematic",
            "mood": "romantic",
            "scene_locations": [
                {"background": "Swiss Alps valley", "country": "Switzerland", "city": "Lauterbrunnen"},
                {"background": "Waterfall", "country": "Switzerland"},
            ],
            **options,
        },
    )
    assert response.status_code == 201, response.text
    return s, response.json()


def storyboard(client, auth, row):
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 100000000})
    assert (
        client.post("/api/v1/song-videos/" + row["id"] + "/approve", headers=auth, json=REVIEW).status_code
        == 200
    )
    with patch("musicstudio.song_video_jobs.submit_image_openai", return_value=png("navy")) as image:
        for _ in range(row["payload"]["options"]["image_count"] + 1):
            execute(row["id"])
    return image


def quote_approve(client, auth, row):
    response = client.post(
        "/api/v1/song-videos/" + row["id"] + "/motion-plan",
        headers=auth,
        json={"replacement_allowance_percent": 20},
    )
    assert response.status_code == 200, response.text
    assert response.json()["motion"]["approved"] is False
    result = client.post(
        "/api/v1/song-videos/" + row["id"] + "/motion-approve",
        headers=auth,
        json={
            **REVIEW,
            "storyboard_and_cast_reviewed": True,
        },
    )
    assert result.status_code == 200, result.text
    return result.json()


def test_unique_shots_storyboard_approval_and_full_length_render(client, auth, tmp_path, monkeypatch):
    s, row = setup(client, auth, tmp_path, monkeypatch)
    timeline = row["payload"]["timeline"]
    assert row["payload"]["options"]["image_count"] == 3
    assert [shot["duration_seconds"] for shot in timeline] == [5, 5, 1]
    assert [shot["location"]["background"] for shot in timeline] == [
        "Swiss Alps valley",
        "Waterfall",
        "Swiss Alps valley",
    ]
    assert (
        client.post("/api/v1/song-videos/" + row["id"] + "/motion-plan", headers=auth, json={}).status_code
        == 409
    )
    with patch("musicstudio.cinematic_motion.submit_fal") as paid_motion:
        storyboard(client, auth, row)
    paid_motion.assert_not_called()
    current = client.get("/api/v1/songs/" + s["id"] + "/videos", headers=auth).json()[0]
    assert current["status"] == "storyboard_review" and current["video_asset_id"] is None
    approved = quote_approve(client, auth, row)
    assert approved["motion"]["generated_seconds"] == 15
    assert approved["motion"]["reserve_microusd"] > approved["motion"]["base_microusd"]
    sample = tmp_path / "clip.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=320x180:r=24:d=5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(sample),
        ],
        check=True,
    )
    with (
        patch("musicstudio.cinematic_motion.submit_fal", return_value="known-task") as submit,
        patch(
            "musicstudio.cinematic_motion.poll_fal",
            return_value={"video": {"url": "https://fal.media/clip.mp4"}},
        ),
        patch(
            "musicstudio.cinematic_motion.download_media",
            side_effect=lambda url, hosts, output: shutil.copyfile(sample, output),
        ),
    ):
        for _ in range(4):
            execute(row["id"])
        assert submit.call_count == 3
        assert all(c.args[2]["generate_audio"] is False for c in submit.call_args_list)
    final = client.get("/api/v1/songs/" + s["id"] + "/videos", headers=auth).json()[0]
    assert final["status"] == "ready" and len(final["clips"]) == 3
    funds = client.get("/api/v1/budget", headers=auth).json()
    assert funds["reserved_microusd"] == 0
    assert funds["spent_microusd"] == row["estimate_microusd"] + approved["motion"]["base_microusd"]
    movie = tmp_path / "final.mp4"
    movie.write_bytes(client.get("/api/v1/song-videos/" + row["id"] + "/media", headers=auth).content)
    report = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_format", "-show_streams", "-of", "json", str(movie)]
        )
    )
    assert abs(float(report["format"]["duration"]) - 11) < 0.1
    assert {stream["codec_type"] for stream in report["streams"]} == {"audio", "video"}
    workflow = client.get("/api/v1/songs/" + s["id"] + "/workflow", headers=auth)
    assert workflow.status_code == 200
    replacement = client.post(
        "/api/v1/song-videos/" + row["id"] + "/retake",
        headers=auth,
        json={
            "position": 0,
            "prompt": "A gentler cinematic dolly with stable faces and natural motion",
            "reason": "Improve camera movement",
        },
    )
    assert replacement.status_code == 201, replacement.text
    replacement = replacement.json()
    assert len(replacement["clips"]) == 2 and replacement["estimate_microusd"] == 0
    quote = quote_approve(client, auth, replacement)
    assert quote["motion"]["generated_seconds"] == 5
    with (
        patch("musicstudio.cinematic_motion.submit_fal", return_value="retake-task") as submit,
        patch(
            "musicstudio.cinematic_motion.poll_fal",
            return_value={"video": {"url": "https://fal.media/clip.mp4"}},
        ),
        patch(
            "musicstudio.cinematic_motion.download_media",
            side_effect=lambda url, hosts, output: shutil.copyfile(sample, output),
        ),
        patch(
            "musicstudio.song_video_jobs.submit_image_openai",
            side_effect=AssertionError("Do not regenerate artwork"),
        ),
    ):
        execute(replacement["id"])
        execute(replacement["id"])
        assert submit.call_count == 1
    videos = client.get("/api/v1/songs/" + s["id"] + "/videos", headers=auth).json()
    assert len(videos) == 2 and all(v["status"] == "ready" for v in videos)


def test_uncertain_motion_is_not_submitted_twice(client, auth, tmp_path, monkeypatch):
    s, row = setup(client, auth, tmp_path, monkeypatch, seconds=3)
    storyboard(client, auth, row)
    quote_approve(client, auth, row)
    with patch("musicstudio.cinematic_motion.submit_fal", side_effect=httpx.ReadTimeout("unknown")) as submit:
        execute(row["id"])
        execute(row["id"])
    assert submit.call_count == 1
    current = client.get("/api/v1/songs/" + s["id"] + "/videos", headers=auth).json()[0]
    assert current["status"] == "needs_reconciliation"
    assert client.post("/api/v1/song-videos/" + row["id"] + "/resume", headers=auth).status_code == 409
    assert client.get("/api/v1/budget", headers=auth).json()["reserved_microusd"] > 0


def test_cast_references_and_wardrobe_are_reused_across_locations(client, auth, tmp_path, monkeypatch, db):
    artist, identity = approved_band(client, auth, count=2)
    choices = [
        {
            "performer_id": artist["id"],
            "identity_version_id": identity["id"],
            "member_id": m["member_id"],
            "wardrobe": "Same cream winter outfit and hairstyle",
        }
        for m in identity["members"]
    ]
    _, row = setup(
        client,
        auth,
        tmp_path,
        monkeypatch,
        cast_mode="duet",
        male_artist=choices[0],
        female_artist=choices[1],
    )
    assert row["payload"]["image_role"] == "character_image"
    assert len(row["payload"]["context"]["cast"]) == 2
    image = storyboard(client, auth, row)
    assert all(len(call.args[3]) == 2 for call in image.call_args_list)
    assert all("Same cream winter outfit" in p for p in row["payload"]["prompts"])
    with pytest.raises(DBAPIError):
        db.execute(text("UPDATE song_videos SET male_identity_id=NULL WHERE id=:id"), {"id": row["id"]})
    db.rollback()


def test_four_requests_in_flight_and_no_resubmission_while_polling(client, auth, tmp_path, monkeypatch):
    s, row = setup(client, auth, tmp_path, monkeypatch, seconds=25)
    storyboard(client, auth, row)
    quote_approve(client, auth, row)
    with (
        patch(
            "musicstudio.cinematic_motion.submit_fal",
            side_effect=["task1", "task2", "task3", "task4", "task5"],
        ) as submit,
        patch("musicstudio.cinematic_motion.poll_fal", return_value=None) as poll,
    ):
        execute(row["id"])
        current = client.get("/api/v1/songs/" + s["id"] + "/videos", headers=auth).json()[0]
        assert submit.call_count == 4 and len(current["checkpoint"]["motion_tasks"]) == 4
        execute(row["id"])
        assert submit.call_count == 4 and poll.call_count == 8
        sample = tmp_path / "sample.mp4"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-f",
                "lavfi",
                "-i",
                "color=c=navy:s=320x180:r=24:d=5",
                "-c:v",
                "libx264",
                "-pix_fmt",
                "yuv420p",
                "-y",
                str(sample),
            ],
            check=True,
        )
        with (
            patch(
                "musicstudio.cinematic_motion.poll_fal",
                return_value={"video": {"url": "https://fal.media/sample.mp4"}},
            ),
            patch(
                "musicstudio.cinematic_motion.download_media",
                side_effect=lambda url, hosts, output: shutil.copyfile(sample, output),
            ),
        ):
            execute(row["id"])
        current = client.get("/api/v1/songs/" + s["id"] + "/videos", headers=auth).json()[0]
        assert len(current["clips"]) == 4
        execute(row["id"])
        current = client.get("/api/v1/songs/" + s["id"] + "/videos", headers=auth).json()[0]
        assert submit.call_count == 5 and len(current["checkpoint"]["motion_tasks"]) == 1


def test_mixed_batch_retains_known_requests_when_one_submission_is_uncertain(
    client, auth, tmp_path, monkeypatch
):
    s, row = setup(client, auth, tmp_path, monkeypatch, seconds=10)
    storyboard(client, auth, row)
    quote_approve(client, auth, row)
    sample = tmp_path / "sample.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=320x180:r=24:d=5",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-y",
            str(sample),
        ],
        check=True,
    )
    with patch(
        "musicstudio.cinematic_motion.submit_fal", side_effect=["known-task", httpx.ReadTimeout("unknown")]
    ) as submit:
        with patch("musicstudio.cinematic_motion.poll_fal", return_value=None):
            execute(row["id"])
        with (
            patch(
                "musicstudio.cinematic_motion.poll_fal",
                return_value={"video": {"url": "https://fal.media/sample.mp4"}},
            ),
            patch(
                "musicstudio.cinematic_motion.download_media",
                side_effect=lambda url, hosts, output: shutil.copyfile(sample, output),
            ),
        ):
            execute(row["id"])
            execute(row["id"])
        assert submit.call_count == 2
    current = client.get("/api/v1/songs/" + s["id"] + "/videos", headers=auth).json()[0]
    assert current["status"] == "needs_reconciliation" and len(current["clips"]) == 1
    assert len(current["checkpoint"]["motion_tasks"]) == 1
    assert client.get("/api/v1/budget", headers=auth).json()["reserved_microusd"] > 0


def test_motion_and_cast_are_tenant_scoped(client, tmp_path, monkeypatch, people):  # noqa: F811
    (_, _, ha), (_, _, hb) = people
    artist, identity = approved_band(client, ha, count=1)
    s, row = setup(client, ha, tmp_path, monkeypatch, seconds=3)
    for suffix in ["motion-plan", "retake", "effects"]:
        body = {} if suffix != "retake" else {"position": 0, "prompt": "A new shot", "reason": "Replace shot"}
        h = {**hb, "Idempotency-Key": "other-tenant-effects"}
        assert (
            client.post("/api/v1/song-videos/" + row["id"] + "/" + suffix, headers=h, json=body).status_code
            == 404
        )
    other = client.post(
        "/api/v1/songs", headers=hb, json={"title": "Other workspace song", "language": "te"}
    ).json()
    version, result = upload(client, hb, other["id"], wav(seconds=3))
    execute(result["job_id"])
    client.post("/api/v1/song-versions/" + version["id"] + "/approve", headers=hb)
    response = client.post(
        "/api/v1/songs/" + other["id"] + "/videos",
        headers={**hb, "Idempotency-Key": "other-tenant-cast"},
        json={
            "song_version_id": version["id"],
            "cast_mode": "male_solo",
            "male_artist": {
                "performer_id": artist["id"],
                "identity_version_id": identity["id"],
                "member_id": identity["members"][0]["member_id"],
            },
        },
    )
    assert response.status_code == 404


def test_scene_options_cast_validation_and_reference_adapter():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        SceneOptions(cast_mode="duet")
    options = SceneOptions(video_type="motion_cinematic", shot_seconds=5)
    assert len(scene_timeline(120, options)) == 24
    assert all(s["generation_seconds"] == 5 for s in scene_timeline(120, options))
    with pytest.raises(ValidationError):
        SceneOptions(video_type="motion_cinematic", shot_seconds=10)
    assert sum(s["duration_seconds"] for s in scene_timeline(21.1, options)) == pytest.approx(21.125)
    cast = [{"role": "male_artist", "reference_asset_ids": ["front", "side"]}]
    body = motion_request(
        "fal-ai/kling-video/o3/standard/reference-to-video",
        "Walk through the valley",
        b"image",
        cast,
        {"front": b"front", "side": b"side"},
        5,
    )
    assert "elements" in body and "@Element1" in body["prompt"] and body["generate_audio"] is False
