import json
from decimal import Decimal

import pytest

from musicstudio.config import settings
from musicstudio.providers import (
    ProviderConfig,
    lyrics_configuration,
    media_configuration,
    music_configuration,
    price_for,
    public_config,
)


def configure(tmp_path, monkeypatch, role, platform, model, pricing=None):
    path = tmp_path / "providers.json"
    config = {
        "platforms": {platform: {"api_key": "test-private-key"}},
        "roles": {role: {"platform": platform, "model": model, "enabled": True}},
        "pricing": pricing or {},
    }
    path.write_text(json.dumps(config))
    monkeypatch.setattr(settings(), "provider_config_file", str(path))
    return path, config


@pytest.mark.parametrize(
    "role,platform,model",
    [
        ("lyrics", "openai", "gpt-6.1-sol"),
        ("lyrics", "gemini", "gemini-2.5-flash"),
        ("music", "musicapi", "sonic-v6"),
        ("music", "elevenlabs", "music_v2_5"),
        ("music", "stability", "stable-audio-2.5"),
        ("image", "openai", "gpt-image-2.6-sunburst"),
        ("image", "fal", "fal-ai/flux/dev/image-to-image"),
        ("video", "fal", "fal-ai/kling-video/v2.5-turbo/pro/image-to-video"),
        ("lip_sync", "fal", "fal-ai/sync-lipsync/v2"),
    ],
)
def test_enabled_routes_work_without_manual_prices(tmp_path, monkeypatch, role, platform, model):
    configure(tmp_path, monkeypatch, role, platform, model)
    result = (
        lyrics_configuration()
        if role == "lyrics"
        else music_configuration()
        if role == "music"
        else media_configuration(role)
    )
    assert result[2]["model"] == model
    assert result[2]["pricing_source"].startswith("https://")
    info = next(r for r in public_config()["roles"] if r["role"] == role)
    assert info["available"] and info["pricing_configured"]
    assert "test-private-key" not in json.dumps(public_config())


def test_enabled_flag_and_old_saved_price_do_not_require_price_edits(tmp_path, monkeypatch):
    path, config = configure(
        tmp_path,
        monkeypatch,
        "image",
        "openai",
        "gpt-image-2.6-sunburst",
        {"openai_image": {"usd_per_generation": 0.42, "verified_on": "2010-01-01"}},
    )
    assert media_configuration("image")[2]["usd_per_generation"] == "0.42"
    config["roles"]["image"]["enabled"] = False
    path.write_text(json.dumps(config))
    with pytest.raises(ValueError, match="Enable"):
        media_configuration("image")
    assert not next(r for r in public_config()["roles"] if r["role"] == "image")["available"]
    config["roles"]["image"]["enabled"] = True
    path.write_text(json.dumps(config))
    assert media_configuration("image")[2]["usd_per_generation"] == "0.42"
    assert json.loads(path.read_text())["pricing"] == config["pricing"]


def test_switching_models_uses_matching_rate_not_previous_models_price():
    cfg = ProviderConfig.model_validate(
        {
            "pricing": {
                "openai_lyrics": {
                    "model": "gpt-6-luna",
                    "input_usd_per_million": 0.1,
                    "output_usd_per_million": 0.5,
                }
            }
        }
    )
    assert price_for(cfg, "openai", "lyrics", "gpt-6-luna").input_usd_per_million == Decimal(".1")
    assert price_for(cfg, "openai", "lyrics", "gpt-6.1-sol").input_usd_per_million == Decimal("2")
    unknown = price_for(cfg, "openai", "lyrics", "new-model")
    assert unknown.basis == "estimate" and "not a published" in unknown.note


def test_model_override_without_date_and_empty_legacy_override():
    cfg = ProviderConfig.model_validate(
        {
            "pricing": {
                "openai/gpt-image-2.6-sunburst": {"usd_per_generation": 0.3},
                "fal_video": {"usd_per_generation": None, "verified_on": None},
            }
        }
    )
    assert price_for(cfg, "openai", "image", "gpt-image-2.6-sunburst").usd_per_generation == Decimal(".3")
    assert price_for(
        cfg, "fal", "video", "fal-ai/kling-video/v2.5-turbo/pro/image-to-video"
    ).usd_per_second == Decimal(".07")
