"""Private runtime JSON configuration. Keys never cross the public API boundary."""

import hashlib
import json
import re
from datetime import date
from decimal import Decimal
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field, SecretStr, model_validator

from musicstudio.config import settings


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Platform(ConfigModel):
    api_key: SecretStr = SecretStr("")
    media_hosts: list[str] = Field(default_factory=list, max_length=30)
    base_url: str = ""
    vast_env: str = "prod"
    vast_port: int = 8080
    state_dir: str = ""


class Route(ConfigModel):
    platform: str = Field(max_length=60)
    model: str = Field(default="", max_length=200)
    enabled: bool = False


class Price(ConfigModel):
    input_usd_per_million: Decimal | None = Field(default=None, gt=0)
    output_usd_per_million: Decimal | None = Field(default=None, gt=0)
    verified_on: date | None = None
    usd_per_generation: Decimal | None = Field(default=None, ge=0)
    usd_per_second: Decimal | None = Field(default=None, ge=0)
    model: str = ""
    basis: str = "custom"
    source: str = ""
    note: str = ""


class OAuthKeys(ConfigModel):
    client_id: str = ""
    client_secret: SecretStr = SecretStr("")


class YouTubeKeys(OAuthKeys):
    token_encryption_key: SecretStr = SecretStr("")
    allow_public: bool = False


class BlobKeys(ConfigModel):
    account_url: str = ""
    container: str = "musicstudio"
    connection_string: SecretStr = SecretStr("")


class Services(ConfigModel):
    google_oauth: OAuthKeys = Field(default_factory=OAuthKeys)
    youtube_oauth: YouTubeKeys = Field(default_factory=YouTubeKeys)
    azure_blob: BlobKeys = Field(default_factory=BlobKeys)


class ProviderConfig(ConfigModel):
    platforms: dict[str, Platform] = Field(default_factory=dict)
    roles: dict[str, Route] = Field(default_factory=lambda: {"lyrics": Route(platform="openai")})
    pricing: dict[str, Price] = Field(default_factory=dict)
    services: Services = Field(default_factory=Services)

    @model_validator(mode="after")
    def lyrics_provider(self):
        self.roles.setdefault("lyrics", Route(platform="openai"))
        self.roles.setdefault("music", Route(platform="musicapi", model="sonic-v6"))
        if self.roles["lyrics"].platform not in {"openai", "gemini"}:
            raise ValueError("Lyrics provider must be openai or gemini")
        return self


def provider_config() -> ProviderConfig:
    path = settings().provider_config_file
    if not path:
        return ProviderConfig()
    try:
        p = Path(path)
        if p.stat().st_size > 128 * 1024:
            raise ValueError("Oversized config")
        return ProviderConfig.model_validate_json(p.read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        # Validation exceptions can contain the original input (including keys); never propagate them.
        raise RuntimeError(
            "Private provider JSON is missing or invalid; check the server configuration"
        ) from None


def price_for(cfg, platform, role, model):
    from musicstudio.pricing_catalog import catalog_price

    price = cfg.pricing.get(platform + "/" + model) or cfg.pricing.get(platform + "_" + role)
    if price and (not price.model or price.model == model):
        valid = (
            (price.input_usd_per_million and price.output_usd_per_million)
            if role in {"lyrics", "text"}
            else (price.usd_per_generation or price.usd_per_second)
        )
        if valid:
            return price
    bundled = catalog_price(platform, model, role)
    if bundled:
        return Price.model_validate(bundled)
    raise ValueError("No budget estimate is available for this provider/model")


def pricing_snapshot(price):
    return {
        "verified_on": str(price.verified_on) if price.verified_on else None,
        "pricing_basis": price.basis,
        "pricing_source": price.source,
        "pricing_note": price.note,
        "pricing_model": price.model,
    }


def public_config():
    from musicstudio.pricing_catalog import CATALOG

    cfg = provider_config()
    roles = []
    for name, role in cfg.roles.items():
        plat_obj = cfg.platforms.get(role.platform)
        configured = bool(
            plat_obj
            and (
                plat_obj.api_key.get_secret_value()
                or (role.platform == "local-vastai" and (plat_obj.base_url or plat_obj.state_dir))
            )
        )
        implemented = (name in {"lyrics", "brief"} and role.platform in {"openai", "gemini"}) or (
            name == "music" and role.platform in {"musicapi", "elevenlabs", "stability"}
        )
        if name in {"image", "video", "lip_sync", "character_image", "cinematic_video"}:
            implemented = (
                (name in {"image", "character_image"} and role.platform == "openai")
                or role.platform == "fal"
                or (name in {"video", "cinematic_video", "lip_sync"} and role.platform == "local-vastai")
            )
        try:
            price = price_for(cfg, role.platform, name, role.model)
            pricing = price.model_dump(mode="json")
        except ValueError:
            pricing = None
        roles.append(
            {
                "role": name,
                "platform": role.platform,
                "model": role.model,
                "enabled": role.enabled,
                "key_configured": configured,
                "adapter_implemented": implemented,
                "pricing_configured": bool(pricing),
                "pricing_verified": bool(pricing and pricing["basis"] != "estimate"),
                "pricing": pricing,
                "available": implemented
                and role.enabled
                and configured
                and bool(role.model)
                and bool(pricing),
            }
        )
    return {
        "roles": roles,
        "platforms": [
            {"name": name, "key_configured": bool(p.api_key.get_secret_value())}
            for name, p in cfg.platforms.items()
        ],
        "pricing_catalog": [{"platform": key.split("/", 1)[0], **value} for key, value in CATALOG.items()],
        "configuration_source": "Private server JSON with bundled model pricing",
        "music_import_available": True,
    }


def lyrics_configuration(role_name="lyrics"):
    cfg = provider_config()
    role = cfg.roles.get(role_name, cfg.roles.get("lyrics", Route(platform="openai")))
    price = price_for(cfg, role.platform, "lyrics", role.model)
    if not role or role.platform not in {"openai", "gemini"} or not role.enabled or not role.model:
        raise ValueError(
            "Enable the selected brief/lyrics role and select a supported model in the private provider JSON"
        )
    if not re.fullmatch(r"[a-zA-Z0-9._-]{1,200}", role.model):
        raise ValueError("Invalid configured lyrics model identifier")
    platform = cfg.platforms.get(role.platform)
    if not platform or not platform.api_key.get_secret_value():
        raise ValueError("Selected lyrics platform API key is not configured")
    snapshot = {
        "platform": role.platform,
        "model": role.model,
        "input_rate": str(price.input_usd_per_million),
        "output_rate": str(price.output_usd_per_million),
        **pricing_snapshot(price),
    }
    fingerprint = hashlib.sha256(
        (json.dumps(snapshot, sort_keys=True) + platform.api_key.get_secret_value()).encode()
    ).hexdigest()
    return role, platform.api_key.get_secret_value(), snapshot, fingerprint


# Compatibility for Phase 3 callers created before the dedicated lyrics role.
def text_configuration():
    return lyrics_configuration()


def google_credentials():
    cfg = provider_config().services.google_oauth
    return (
        cfg.client_id or settings().google_client_id,
        cfg.client_secret.get_secret_value() or settings().google_client_secret,
    )


def music_configuration():
    cfg = provider_config()
    role = cfg.roles["music"]
    platform = cfg.platforms.get(role.platform)
    if role.platform not in {"musicapi", "elevenlabs", "stability"} or not role.enabled or not role.model:
        raise ValueError("Enable music and choose MusicAPI.ai, ElevenLabs or Stability in the private JSON")
    if not platform or not platform.api_key.get_secret_value():
        raise ValueError("Selected music provider key is not configured")
    price = price_for(cfg, role.platform, "music", role.model)
    snapshot = {
        "platform": role.platform,
        "model": role.model,
        "usd_per_generation": str(price.usd_per_generation or 0),
        "usd_per_second": str(price.usd_per_second or 0),
        **pricing_snapshot(price),
    }
    fingerprint = hashlib.sha256(
        (json.dumps(snapshot, sort_keys=True) + platform.api_key.get_secret_value()).encode()
    ).hexdigest()
    return role, platform.api_key.get_secret_value(), snapshot, fingerprint


def media_configuration(role_name):
    from musicstudio.media_providers import MODELS

    cfg = provider_config()
    route = cfg.roles.get(role_name)
    base_role = {"character_image": "image", "cinematic_video": "video"}.get(role_name, role_name)
    if base_role not in {"image", "video", "lip_sync"} or not route or not route.enabled or not route.model:
        raise ValueError("Enable and configure this media role in the private provider JSON")
    if route.platform == "openai":
        if base_role != "image" or not re.fullmatch(r"gpt-image-[A-Za-z0-9._-]+", route.model):
            raise ValueError("OpenAI image editing requires a documented GPT Image model")
    elif route.platform == "fal":
        if route.model not in MODELS[base_role]:
            raise ValueError("Select a supported documented fal endpoint for this role")
    else:
        raise ValueError("This media provider is not implemented")
    platform = cfg.platforms.get(route.platform)
    if not platform or not platform.api_key.get_secret_value():
        raise ValueError("Media provider API key is not configured")
    price = price_for(cfg, route.platform, base_role, route.model)
    snapshot = {
        "platform": route.platform,
        "model": route.model,
        "role": role_name,
        "usd_per_generation": str(price.usd_per_generation or 0),
        "usd_per_second": str(price.usd_per_second or 0),
        **pricing_snapshot(price),
    }
    fingerprint = hashlib.sha256(
        (json.dumps(snapshot, sort_keys=True) + platform.api_key.get_secret_value()).encode()
    ).hexdigest()
    return route, platform.api_key.get_secret_value(), snapshot, fingerprint
