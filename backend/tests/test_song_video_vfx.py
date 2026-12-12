import json
import subprocess
from unittest.mock import patch

import pytest
from PIL import Image
from pydantic import ValidationError
from test_phase3 import wav
from test_song_videos import approve, png, setup_video

from musicstudio.song_video_jobs import render_stills
from musicstudio.song_video_vfx import VFXOptions, resolve_vfx
from musicstudio.tasks import execute


@pytest.mark.parametrize(
    "context,preset",
    [
        ({"theme": "spiritual_devotional", "world": "fantasy", "subject": "Shirdi Sai Baba"}, "golden_light"),
        ({"theme": "romance", "language": "fr"}, "warm_glow"),
        ({"world": "fantasy", "language": "ja"}, "fantasy"),
        ({"mood": "concert"}, "visualizer"),
        ({"brief_override": "A snowy winter landscape"}, "snow"),
        ({"instructions": "A monsoon evening"}, "rain"),
        ({"brief_override": "Drifting petals in a garden"}, "petals"),
        ({"mood": "soulful"}, "cinematic"),
        ({"brief_override": "Restrained light and fine grain, no rain"}, "cinematic"),
    ],
)
def test_context_selection_and_explicit_override(context, preset):
    assert resolve_vfx({"vfx_preset": "auto"}, context)["vfx_preset"] == preset
    assert resolve_vfx({"vfx_preset": "none"}, context)["vfx_preset"] == "none"
    assert resolve_vfx({"vfx_preset": "rain"}, context)["vfx_preset"] == "rain"


@pytest.mark.parametrize(
    "preset",
    ["none", "cinematic", "warm_glow", "golden_light", "fantasy", "rain", "snow", "petals", "visualizer"],
)
def test_real_render_vfx_preserves_duration_audio_and_dimensions(tmp_path, preset):
    images = []
    for i, color in enumerate(["navy", "maroon"]):
        path = tmp_path / f"{i}.png"
        Image.new("RGB", (320, 180), color).save(path)
        images.append(path)
    audio = tmp_path / "audio.wav"
    audio.write_bytes(wav(seconds=1.5))
    output = tmp_path / "video.mp4"
    recipe = resolve_vfx(
        {
            "vfx_preset": preset,
            "camera_motion": "slow_zoom",
            "image_transition": "crossfade",
            "vfx_intensity": "high",
        },
        {},
    )
    try:
        render_stills(images, audio, output, 1.5, "1080p", recipe)
    except subprocess.CalledProcessError as error:
        pytest.fail(error.stderr.decode())
    probe = json.loads(
        subprocess.check_output(
            ["ffprobe", "-v", "error", "-show_streams", "-show_format", "-of", "json", str(output)]
        )
    )
    video = next(s for s in probe["streams"] if s["codec_type"] == "video")
    assert (video["width"], video["height"]) == (1920, 1080)
    assert abs(float(probe["format"]["duration"]) - 1.5) < 0.1
    assert any(s["codec_type"] == "audio" for s in probe["streams"])
    assert int(video["nb_frames"]) == 36


def test_saved_artwork_vfx_is_local_idempotent_and_keeps_original(client, auth, tmp_path, monkeypatch):
    song, _, source = setup_video(client, auth, tmp_path, monkeypatch)
    approve(client, auth, source)
    with patch("musicstudio.song_video_jobs.submit_image_openai", return_value=png("navy")):
        execute(source["id"])
        execute(source["id"])
    budget_before = client.get("/api/v1/budget", headers=auth).json()
    headers = {**auth, "Idempotency-Key": "reuse-artwork-vfx-test"}
    body = {"vfx_preset": "auto", "vfx_intensity": "medium"}
    with patch(
        "musicstudio.song_videos.media_configuration", side_effect=AssertionError("No provider needed")
    ):
        result = client.post("/api/v1/song-videos/" + source["id"] + "/effects", headers=headers, json=body)
    assert result.status_code == 201, result.text
    row = result.json()
    assert row["estimate_microusd"] == 0 and row["actual_microusd"] == 0
    assert row["payload"]["vfx"]["vfx_preset"] == "warm_glow"
    assert len(row["images"]) == 1
    repeat = client.post("/api/v1/song-videos/" + source["id"] + "/effects", headers=headers, json=body)
    assert repeat.json()["id"] == row["id"]
    conflict = client.post(
        "/api/v1/song-videos/" + source["id"] + "/effects", headers=headers, json={"vfx_preset": "snow"}
    )
    assert conflict.status_code == 409
    with patch(
        "musicstudio.song_video_jobs.submit_image_openai", side_effect=AssertionError("No paid request")
    ):
        execute(row["id"])
    videos = client.get("/api/v1/songs/" + song["id"] + "/videos", headers=auth).json()
    assert len(videos) == 2 and all(v["status"] == "ready" for v in videos)
    assert client.get("/api/v1/budget", headers=auth).json() == budget_before
    assert client.get("/api/v1/song-videos/" + row["id"] + "/media", headers=auth).status_code == 200


def test_vfx_rejects_untrusted_filter_values():
    with pytest.raises(ValidationError):
        VFXOptions(vfx_preset="movie=/etc/passwd")
    with pytest.raises(ValidationError):
        VFXOptions(vfx_intensity="1;movie=secret")
