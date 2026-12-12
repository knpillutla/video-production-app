import io
import json
import subprocess
import uuid
from unittest.mock import patch

import httpx
import pytest
from PIL import Image
from sqlalchemy import select
from test_phase3 import song, upload, wav
from test_phase5 import configured_media
from test_security import people  # noqa: F401

from musicstudio.models import Job, WorkspaceBudget
from musicstudio.song_video_jobs import frame_allocation, render_stills
from musicstudio.tasks import execute

REVIEW = {"acknowledge_paid_operation": True, "acknowledge_external_transfer": True, "rights_reviewed": True}


def setup_video(client, auth, tmp_path, monkeypatch, count=1, style="realistic", platform="openai"):
    config_path, config = configured_media(tmp_path, monkeypatch, platform=platform)
    if platform == "fal":
        config["roles"]["image"]["model"] = "fal-ai/z-image/turbo"
        config["pricing"].pop("fal_image")
        config_path.write_text(json.dumps(config))
    s = song(client, auth)
    variant, result = upload(client, auth, s["id"], wav(seconds=3))
    execute(result["job_id"])
    assert client.post(f"/api/v1/song-versions/{variant['id']}/approve", headers=auth).status_code == 200
    response = client.post(
        f"/api/v1/songs/{s['id']}/videos",
        headers={**auth, "Idempotency-Key": "static-song-video-test"},
        json={
            "song_version_id": variant["id"],
            "image_count": count,
            "image_style": style,
            "mood": "romantic",
            "culture": "Telangana",
            "instructions": "A spacious elegant lakeside scene",
        },
    )
    assert response.status_code == 201, response.text
    return s, variant, response.json()


def png(color):
    result = io.BytesIO()
    Image.new("RGB", (320, 180), color).save(result, "PNG")
    return result.getvalue()


def approve(client, auth, row):
    client.put("/api/v1/budget", headers=auth, json={"limit_microusd": 10_000_000})
    result = client.post(f"/api/v1/song-videos/{row['id']}/approve", headers=auth, json=REVIEW)
    assert result.status_code == 200, result.text


@pytest.mark.parametrize(
    "style", ["realistic", "animated", "anime", "3d", "watercolor", "oil_painting", "digital_art", "custom"]
)
def test_context_count_and_style_are_saved_before_paid_generation(
    client, auth, db, tmp_path, monkeypatch, style
):
    s, variant, row = setup_video(client, auth, tmp_path, monkeypatch, 3, style)
    assert row["payload"]["options"]["image_count"] == 3
    assert row["payload"]["seconds_per_image"] == 1
    assert len(set(row["payload"]["prompts"])) == 3
    assert row["payload"]["context"]["image_style"] == style
    assert row["payload"]["context"]["language_name"] == "Telugu"
    assert row["estimate_microusd"] == 3 * row["payload"]["unit_estimate_microusd"]
    assert "romantic" in row["payload"]["prompts"][0] and "Telangana" in row["payload"]["prompts"][0]
    assert db.get(Job, uuid.UUID(row["id"])) is None
    assert row["images"] == []


def test_generated_images_rotate_across_full_audio_and_retry_render_is_free(
    client, auth, db, tmp_path, monkeypatch
):
    s, variant, row = setup_video(client, auth, tmp_path, monkeypatch, 3, "anime")
    approve(client, auth, row)
    with patch(
        "musicstudio.song_video_jobs.submit_image_openai", side_effect=[png("red"), png("lime"), png("blue")]
    ) as paid:
        for _ in range(3):
            execute(row["id"])
        # A local-render failure keeps all artwork for a free render resume.
        with patch(
            "musicstudio.song_video_jobs.render_stills", side_effect=RuntimeError("local encoder interrupted")
        ):
            execute(row["id"])
        current = client.get(f"/api/v1/songs/{s['id']}/videos", headers=auth).json()[0]
        assert current["status"] == "failed" and len(current["images"]) == 3
        assert client.post(f"/api/v1/song-videos/{row['id']}/resume", headers=auth).status_code == 200
        execute(row["id"])
        assert paid.call_count == 3
    current = client.get(f"/api/v1/songs/{s['id']}/videos", headers=auth).json()[0]
    assert current["status"] == "ready" and current["video_asset_id"]
    video = client.get(f"/api/v1/song-videos/{row['id']}/media", headers=auth)
    assert video.status_code == 200
    path = tmp_path / "verify.mp4"
    path.write_bytes(video.content)
    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)]
        )
    )
    assert abs(float(probe["format"]["duration"]) - 3) < 0.1
    assert {v["codec_type"] for v in probe["streams"]} == {"audio", "video"}
    for second, channel in [(0.5, 0), (1.5, 1), (2.5, 2)]:
        pixel = subprocess.check_output(
            [
                "ffmpeg",
                "-v",
                "error",
                "-ss",
                str(second),
                "-i",
                str(path),
                "-frames:v",
                "1",
                "-vf",
                "scale=1:1",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                "-",
            ]
        )
        assert pixel[channel] > 150 and sum(pixel) - pixel[channel] < 100
    db.expire_all()
    funds = db.scalar(select(WorkspaceBudget))
    assert funds.reserved_microusd == 0 and funds.spent_microusd == row["estimate_microusd"]
    assert (
        client.request(
            "DELETE",
            f"/api/v1/artifacts/song-videos/{row['id']}",
            headers=auth,
            json={"confirm_name": row["title"]},
        ).status_code
        == 200
    )


def test_default_one_and_unapproved_audio_and_invalid_count(client, auth, tmp_path, monkeypatch):
    s, variant, row = setup_video(client, auth, tmp_path, monkeypatch)
    for count in [0, 13]:
        result = client.post(
            f"/api/v1/songs/{s['id']}/videos",
            headers={**auth, "Idempotency-Key": f"invalid-images-{count}"},
            json={"song_version_id": variant["id"], "image_count": count},
        )
        assert result.status_code == 422
    assert row["payload"]["options"]["image_count"] == 1
    assert frame_allocation(180, 6) == [720] * 6
    assert sum(frame_allocation(3.17, 7)) == 77
    assert client.post(f"/api/v1/song-videos/{row['id']}/approve", headers=auth, json={}).status_code == 422


def test_uncertain_paid_image_is_not_repeated(client, auth, tmp_path, monkeypatch):
    s, variant, row = setup_video(client, auth, tmp_path, monkeypatch)
    approve(client, auth, row)
    with patch(
        "musicstudio.song_video_jobs.submit_image_openai", side_effect=httpx.ReadTimeout("unknown outcome")
    ) as paid:
        execute(row["id"])
        execute(row["id"])
        assert paid.call_count == 1
    current = client.get(f"/api/v1/songs/{s['id']}/videos", headers=auth).json()[0]
    assert current["status"] == "needs_reconciliation"
    assert client.post(f"/api/v1/song-videos/{row['id']}/resume", headers=auth).status_code == 409
    result = client.post(
        f"/api/v1/song-videos/{row['id']}/reconcile",
        headers=auth,
        json={"actual_microusd": 0, "evidence": "Provider confirms no billable generation"},
    )
    assert result.status_code == 200


def test_fal_slideshow_polling_does_not_repeat_paid_submissions(client, auth, tmp_path, monkeypatch):
    s, variant, row = setup_video(client, auth, tmp_path, monkeypatch, 2, "animated", "fal")
    assert row["estimate_microusd"] == 20_000
    approve(client, auth, row)

    def downloaded(url, hosts, path, **kwargs):
        path.write_bytes(png("orange"))

    result = {"images": [{"url": "https://fal.media/mock.png"}]}
    with (
        patch("musicstudio.song_video_jobs.submit_fal", side_effect=["first-image", "second-image"]) as paid,
        patch("musicstudio.song_video_jobs.poll_fal", side_effect=[None, result, result]),
        patch("musicstudio.song_video_jobs.download_media", side_effect=downloaded),
    ):
        for _ in range(4):
            execute(row["id"])
        assert paid.call_count == 2
        assert all(call.args[1] == "fal-ai/z-image/turbo" for call in paid.call_args_list)
        assert "Animated-film" in paid.call_args_list[0].args[2]["prompt"]
    assert client.get(f"/api/v1/songs/{s['id']}/videos", headers=auth).json()[0]["status"] == "ready"


def test_song_video_is_workspace_scoped(client, auth, people, tmp_path, monkeypatch):  # noqa: F811
    s, variant, row = setup_video(client, auth, tmp_path, monkeypatch)
    outsider = people[1][2]
    assert client.get(f"/api/v1/songs/{s['id']}/videos", headers=outsider).status_code == 404
    assert client.get(f"/api/v1/song-videos/{row['id']}/media?image=0", headers=outsider).status_code == 404
    assert (
        client.post(f"/api/v1/song-videos/{row['id']}/approve", headers=outsider, json=REVIEW).status_code
        == 404
    )


def test_single_static_image_spans_whole_song(tmp_path):
    picture = tmp_path / "single.png"
    picture.write_bytes(png("purple"))
    audio = tmp_path / "audio.wav"
    audio.write_bytes(wav(seconds=2))
    output = tmp_path / "single.mp4"
    render_stills([picture], audio, output, 2, "1080p")
    report = json.loads(
        subprocess.check_output(["ffprobe", "-v", "error", "-show_format", "-of", "json", str(output)])
    )
    assert abs(float(report["format"]["duration"]) - 2) < 0.1
    assert frame_allocation(2, 1) == [48]

