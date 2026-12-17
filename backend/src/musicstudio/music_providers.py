"""Documented music API adapters. No automatic POST retries or endpoint substitution."""

import ipaddress
import logging
import re
import socket
from urllib.parse import urlsplit

import httpx

from musicstudio.model_inputs import model_post, model_stream

logging.getLogger("httpx").setLevel(logging.WARNING)
LIMIT = 64 * 1024 * 1024


def read_audio(response):
    response.raise_for_status()
    data = bytearray()
    for chunk in response.iter_bytes():
        if len(data) + len(chunk) > LIMIT:
            raise ValueError("Provider audio exceeds 64 MiB")
        data.extend(chunk)
    if not data:
        raise ValueError("Provider returned empty audio")
    return bytes(data)


def combined_prompt(payload):
    if payload.get("effective_music_brief"):
        return "\n".join(
            filter(None, [payload["effective_music_brief"], payload.get("style"), payload.get("lyrics")])
        )
    return (
        payload["prompt"]
        + ("\nDirection: " + payload["cinematic_style"] if payload.get("cinematic_style") else "")
        + (
            "\nProduction: " + payload["lyrics_production_brief"]
            if payload.get("lyrics_production_brief")
            else ""
        )
        + ("\nSong brief: " + payload["song_music_brief"] if payload.get("song_music_brief") else "")
        + ("\nStyle: " + payload["style"] if payload["style"] else "")
        + ("\n" + payload["lyrics"] if payload["lyrics"] else "")
    )


def effective_tags(payload):
    if payload.get("effective_music_brief"):
        return "; ".join(filter(None, [payload["effective_music_brief"], payload.get("style")]))
    original = (
        payload["style"]
        if payload["instrumental"]
        else "; ".join(filter(None, [payload["style"], payload["prompt"]]))
    )
    return "; ".join(
        filter(
            None,
            [
                payload.get("cinematic_style"),
                original,
                payload.get("lyrics_production_brief"),
                payload.get("song_music_brief"),
            ],
        )
    )


def validate_request(platform, model, payload):
    if platform == "musicapi":
        if model not in {
            "sonic-v6",
            "sonic-v6-wild",
            "sonic-v6-mini",
            "sonic-v5-5",
            "sonic-v5",
            "sonic-v4-5-plus",
            "sonic-v4-5",
            "sonic-v4",
            "sonic-v3-5",
        }:
            raise ValueError("Unsupported MusicAPI Sonic model")
        max_lyrics = 3000 if model in {"sonic-v4", "sonic-v3-5"} else 5000
        if len(payload["lyrics"]) > max_lyrics or len(effective_tags(payload)) > (
            200 if max_lyrics == 3000 else 1000
        ):
            raise ValueError(
                "Lyrics or combined style, cinematic direction and production briefs exceed this Sonic model's limit; shorten the brief or style before proposing"
            )
        if len(payload["title"]) > 80:
            raise ValueError("MusicAPI song titles must be 80 characters or fewer")
        if payload["instrumental"] and len(payload["prompt"]) > 400:
            payload["prompt"] = payload["prompt"][:395].rstrip()
        if not 10 <= payload["duration_seconds"] <= 360:
            raise ValueError("MusicAPI duration hint must be 10–360 seconds")
    elif platform == "elevenlabs":
        if model not in {"music_v1", "music_v2", "music_v2_5"}:
            raise ValueError("Unsupported ElevenLabs Music model")
        if len(combined_prompt(payload)) > 4100:
            raise ValueError("ElevenLabs music prompt and lyrics must fit 4100 characters")
        if payload["duration_seconds"] > 600:
            raise ValueError("ElevenLabs Music supports at most 600 seconds")
    elif platform == "stability":
        if model not in {"stable-audio-2", "stable-audio-2.5"}:
            raise ValueError("Select stable-audio-2 or stable-audio-2.5")
        if not payload["instrumental"]:
            raise ValueError(
                "Stable Audio adapter is for instrumental music and sound beds; choose another provider for sung lyrics"
            )
        if payload["duration_seconds"] > 190:
            raise ValueError("Stable Audio 2.x supports at most 190 seconds")
    else:
        raise ValueError("Unsupported music provider")


def submit(platform, key, model, payload):
    validate_request(platform, model, payload)
    with httpx.Client(timeout=65, follow_redirects=False) as client:
        if platform == "musicapi":
            tags_str = effective_tags(payload)
            use_custom = (not payload["instrumental"]) or bool(tags_str)
            body = {
                "task_type": "create_music",
                "mv": model,
                "title": payload["title"],
                "tags": tags_str,
                "custom_mode": use_custom,
                "make_instrumental": payload["instrumental"],
                "duration": payload["duration_seconds"],
            }
            if payload["instrumental"] and not use_custom:
                body["gpt_description_prompt"] = payload["prompt"]
            elif payload["instrumental"]:
                body["prompt"] = ""
            else:
                body["prompt"] = payload["lyrics"]
            response = model_post(
                client,
                "https://api.musicapi.ai/api/v1/sonic/create",
                headers={"Authorization": "Bearer " + key},
                json=body,
            )
            response.raise_for_status()
            data = response.json()
            identifier = data.get("task_id")
            if (
                data.get("code", 200) != 200
                or not isinstance(identifier, str)
                or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identifier)
            ):
                raise ValueError("MusicAPI submission did not return a valid task ID")
            return {"provider_job_id": identifier}
        if platform == "elevenlabs":
            body = {
                "model_id": model,
                "prompt": combined_prompt(payload),
                "music_length_ms": payload["duration_seconds"] * 1000,
                "force_instrumental": payload["instrumental"],
            }
            with model_stream(
                client,
                "POST",
                "https://api.elevenlabs.io/v1/music",
                headers={"xi-api-key": key},
                params={"output_format": "mp3_44100_128"},
                json=body,
            ) as response:
                return {
                    "audio_bytes": read_audio(response),
                    "provider_job_id": response.headers.get("song-id", ""),
                }
        fields = {
            "prompt": combined_prompt(payload),
            "duration": str(payload["duration_seconds"]),
            "model": model,
            "output_format": "mp3",
        }
        with model_stream(
            client,
            "POST",
            "https://api.stability.ai/v2beta/audio/stable-audio-2/text-to-audio",
            headers={"Authorization": "Bearer " + key, "Accept": "audio/*"},
            files={k: (None, v) for k, v in fields.items()},
        ) as response:
            return {"audio_bytes": read_audio(response), "provider_job_id": response.headers.get("id", "")}


def submit_musicapi_extend(key, model, continue_clip_id, continue_at, title, tags, prompt, instrumental=False):
    """Extend an existing Suno/MusicAPI clip seamlessly for 6-8 minute continuous anthems."""
    with httpx.Client(timeout=65, follow_redirects=False) as client:
        body = {
            "task_type": "extend_music",
            "mv": model,
            "continue_clip_id": str(continue_clip_id),
            "continue_at": max(15, int(continue_at)),
            "title": str(title or ""),
            "tags": str(tags or ""),
            "custom_mode": True,
            "make_instrumental": bool(instrumental),
            "prompt": "" if instrumental else str(prompt or ""),
        }
        response = model_post(
            client,
            "https://api.musicapi.ai/api/v1/sonic/create",
            headers={"Authorization": "Bearer " + key},
            json=body,
        )
        response.raise_for_status()
        data = response.json()
        identifier = data.get("task_id")
        if (
            data.get("code", 200) != 200
            or not isinstance(identifier, str)
            or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identifier)
        ):
            raise ValueError("MusicAPI extend submission did not return a valid task ID")
        return identifier


def poll_musicapi(key, identifier):
    if not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identifier):
        raise ValueError("Invalid provider task ID")
    with httpx.Client(timeout=30, follow_redirects=False) as client:
        r = client.get(
            "https://api.musicapi.ai/api/v1/sonic/task/" + identifier,
            headers={"Authorization": "Bearer " + key},
        )
        if r.status_code in {202, 429} or r.status_code >= 500:
            return None  # GET-only backoff never reissues the paid submission.
        r.raise_for_status()
        data = r.json()
        if (
            data.get("state") == "failed"
            or data.get("type") in {"failed", "forbidden", "error", "api_error"}
            or data.get("retriable") is False
        ):
            err_msg = (
                data.get("message")
                or data.get("error")
                or ((data.get("data") or {}).get("message") if isinstance(data.get("data"), dict) else None)
            )
            refunded = bool(data.get("already_refunded")) or (
                isinstance(data.get("data"), dict) and bool(data["data"].get("refund_processed"))
            )
            suffix = " (credits refunded by MusicAPI)" if refunded else "; verify any credit refund"
            raise ValueError(f"MusicAPI generation failed: {err_msg or 'provider error'}{suffix}")
        tracks = data.get("data")
        if isinstance(tracks, dict) and tracks.get("type") in {"api_error", "error", "failed"}:
            err_msg = tracks.get("message") or data.get("error") or "provider error"
            suffix = " (credits refunded by MusicAPI)" if tracks.get("refund_processed") else ""
            raise ValueError(f"MusicAPI generation failed: {err_msg}{suffix}")
        if not isinstance(tracks, list) or not tracks:
            return None
        if any(t.get("state") == "failed" for t in tracks):
            raise ValueError("MusicAPI track generation failed; verify billing")
        if not all(t.get("state") == "succeeded" for t in tracks):
            return None
        if len(tracks) > 10:
            raise ValueError("Unexpected number of provider variants")
        return [
            {
                "clip_id": t.get("clip_id", ""),
                "audio_url": t.get("audio_url", ""),
                "model_reported": t.get("mv", ""),
            }
            for t in tracks
        ]


def fetch_audio(url, allowed_hosts):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or parsed.username
        or parsed.password
        or parsed.port not in {None, 443}
        or not (
            parsed.hostname in allowed_hosts
            or any(parsed.hostname.endswith("." + h) for h in allowed_hosts)
        )
    ):
        raise ValueError(
            f"Provider media host '{parsed.hostname}' is not approved; add it to musicapi.media_hosts in private JSON"
        )
    addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(item[4][0]).is_global for item in addresses):
        raise ValueError("Provider media host must resolve to public addresses")
    # Never forward API credentials to a media CDN or follow redirects to another host.
    with httpx.Client(timeout=45, follow_redirects=False, trust_env=False) as client:
        with client.stream("GET", url) as response:
            return read_audio(response)
