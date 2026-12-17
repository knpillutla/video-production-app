"""Documented OpenAI images and fal queue adapters; no paid POST retries."""

import base64
import ipaddress
import json
import re
import socket
from pathlib import Path
from urllib.parse import urlsplit

import httpx

from musicstudio.model_inputs import model_post, model_stream

MODELS = {
    "image": {
        "fal-ai/flux/dev/image-to-image",
        "fal-ai/flux-2/edit",
        "fal-ai/flux-lora",
        "fal-ai/flux-lora-fast-training",
        "fal-ai/z-image/turbo",
        "fal-ai/z-image/turbo/image-to-image",
        "fal-ai/z-image-trainer",
        "fal-ai/z-image/turbo/lora",
        "fal-ai/nano-banana",
        "fal-ai/nano-banana/edit",
        "fal-ai/nano-banana-pro",
        "fal-ai/nano-banana-pro/edit",
        "fal-ai/imagen4/preview",
        "fal-ai/flux-pro/v1.1-ultra",
    },
    "video": {
        "gemini-omni-1.2-flash",
        "fal-ai/kling-video/o3/standard/reference-to-video",
        "fal-ai/kling-video/v2.1/standard/image-to-video",
        "fal-ai/kling-video/v2.5-turbo/pro/image-to-video",
        "fal-ai/veo3.1/fast/image-to-video",
        "fal-ai/veo3.1/fast/first-last-frame-to-video",
    },
    "lip_sync": {"fal-ai/kling-video/lipsync/audio-to-video", "fal-ai/sync-lipsync/v2"},
    "audio": {"fal-ai/mmaudio-v2"},
}


def data_uri(data, media_type):
    return "data:" + media_type + ";base64," + base64.b64encode(data).decode()


IMAGE_NEGATIVE_PROMPT = (
    "hallucination, visual artifacts, multiple heads, extra heads, ten heads, duplicate heads, "
    "extra wings, duplicate wings, extra limbs, duplicate arms, third arm, extra hands, "
    "duplicate legs, extra legs, extra fingers, fused fingers, mutated hands, floating hands, "
    "duplicate shoulders, distorted hips, twisted torso, merged bodies, cloned person, duplicate people, "
    "extra watches, double wristwatch, hallucinated clothing, warped face, melted eyes, deformed anatomy, "
    "text, watermark, logo, captions"
)


NON_PHOTO_NEGATIVE_PROMPT = (
    "photograph, photorealistic, real life photo, DSLR, camera lens, 35mm film, raw photo, "
    "hyperrealistic skin pores, live action, candid photograph, real person photo, film still"
)


def zimage_request(prompt, images, image_size=None, extra_negative=""):
    model = "fal-ai/z-image/turbo"
    neg = f"{IMAGE_NEGATIVE_PROMPT}, {extra_negative}" if extra_negative else IMAGE_NEGATIVE_PROMPT
    body = {
        "prompt": prompt, "negative_prompt": neg, "image_size": image_size or {"width": 1280, "height": 768},
        "num_inference_steps": 8, "num_images": 1, "output_format": "png",
        "enable_safety_checker": True, "enable_prompt_expansion": False,
    }
    if images:
        model += "/image-to-image"
        body.update(image_url=data_uri(images[0], "image/png"), strength=0.6)
    return model, body


def bounded(response, limit):
    response.raise_for_status()
    data = bytearray()
    for chunk in response.iter_bytes():
        if len(data) + len(chunk) > limit:
            raise ValueError("Provider response exceeded the size limit")
        data.extend(chunk)
    return bytes(data)


def submit_image_openai(key, model, prompt, images, quality="low"):
    if not re.fullmatch(r"(?:gpt|chatgpt)-image-[A-Za-z0-9._-]+", model):
        raise ValueError("Select a documented GPT Image model")
    with httpx.Client(timeout=150, follow_redirects=False) as client:
        fields = {
            "model": model,
            "prompt": prompt,
            "size": "1536x1024",
            "quality": quality,
            "output_format": "png",
            "n": "1",
        }
        if images:
            edit_fields = {**fields, "input_fidelity": "high"}
            request = {
                "data": edit_fields,
                "files": [
                    ("image[]", (f"reference-{i}.png", data, "image/png")) for i, data in enumerate(images)
                ],
            }
            url = "https://api.openai.com/v1/images/edits"
        else:
            request = {"json": {**fields, "n": 1}}
            url = "https://api.openai.com/v1/images/generations"
        with model_stream(client, "POST", url, headers={"Authorization": "Bearer " + key}, **request) as response:
            data = json.loads(bounded(response, 48 * 1024 * 1024))
    encoded = data["data"][0]["b64_json"]
    if len(encoded) > 44 * 1024 * 1024:
        raise ValueError("Image result too large")
    return base64.b64decode(encoded, validate=True)



def upload_fal_file(key, data, file_name, content_type):
    with httpx.Client(timeout=120, follow_redirects=False) as client:
        init = client.post(
            "https://rest.alpha.fal.ai/storage/upload/initiate?storage_type=fal-cdn-v3",
            headers={"Authorization": "Key " + key, "Content-Type": "application/json"},
            json={"file_name": file_name, "content_type": content_type},
        )
        init.raise_for_status()
        payload = init.json()
        upload_url = payload["upload_url"]
        file_url = payload["file_url"]
        put = client.put(upload_url, content=data, headers={"Content-Type": content_type})
        put.raise_for_status()
        return file_url


def submit_gemini_omni_video(
    api_key: str,
    prompt: str,
    image_bytes: bytes,
    duration_seconds: int = 5,
    tail_image_bytes: bytes | None = None,
) -> str:
    """Submit an async image-to-video generation to Google Gemini Omni 1.2 Flash via /v1beta/interactions."""
    b64_img = base64.b64encode(image_bytes).decode("ascii")
    inputs: list[dict] = [
        {"type": "image", "mime_type": "image/png", "data": b64_img},
    ]
    if tail_image_bytes:
        inputs.append({"type": "image", "mime_type": "image/png", "data": base64.b64encode(tail_image_bytes).decode("ascii")})
    dur_clamped = max(3, min(15, int(duration_seconds or 5)))
    clean_text = (
        f"Animate this reference image into a natural 1x real-time speed (NOT slow motion), continuous {dur_clamped}-second 16:9 live-action cinema shot "
        f"with realistic human gait, hands, gestures, and physical momentum, zero frozen frames or artificial slow-mo. "
        f"{prompt[:1400]}"
    )
    inputs.append({"type": "text", "text": clean_text})
    headers = {"x-goog-api-key": api_key, "Content-Type": "application/json"}
    url = "https://generativelanguage.googleapis.com/v1beta/interactions"
    payload = {
        "model": "gemini-omni-1.2-flash",
        "background": True,
        "response_modalities": ["video"],
        "input": inputs,
        "generation_config": {
            "video_config": {
                "task": "image_to_video",
                "duration_seconds": dur_clamped,
            }
        },
    }
    with httpx.Client(timeout=60, follow_redirects=False) as client:
        r = client.post(url, headers=headers, json=payload)
        if r.status_code == 400:
            # Fallback without duration_seconds if API revision infers duration from prompt text
            payload_base = {
                "model": "gemini-omni-1.2-flash",
                "background": True,
                "response_modalities": ["video"],
                "input": inputs,
                "generation_config": {
                    "video_config": {
                        "task": "image_to_video",
                    }
                },
            }
            r = client.post(url, headers=headers, json=payload_base)
            if r.status_code == 400:
                payload_min = {
                    "model": "gemini-omni-1.2-flash",
                    "background": True,
                    "response_modalities": ["video"],
                    "input": inputs,
                }
                r = client.post(url, headers=headers, json=payload_min)
        r.raise_for_status()
        data = r.json()
        iid = str(data.get("id") or data.get("name") or "").strip()
        if not iid:
            raise ValueError(f"Gemini Omni returned no interaction id: {str(data)[:240]}")
        return iid


def poll_gemini_omni_video(api_key: str, interaction_id: str, out_path: Path) -> bool:
    """Poll a Gemini Omni 1.2 Flash interaction; writes MP4 to out_path and returns True when complete, False if still running."""
    headers = {"x-goog-api-key": api_key}
    clean_id = interaction_id.split("/")[-1]
    url = f"https://generativelanguage.googleapis.com/v1beta/interactions/{clean_id}"
    with httpx.Client(timeout=90, follow_redirects=True) as client:
        r = client.get(url, headers=headers)
        r.raise_for_status()
        data = r.json()
        st = str(data.get("status") or "").strip().lower()
        if st in {"in_progress", "pending", "queued", "running", "processing", ""}:
            return False
        if st in {"failed", "cancelled", "error"}:
            err_msg = str(data.get("errors") or data.get("error") or data)[:260]
            raise ValueError(f"Gemini Omni video failed ({st}): {err_msg}")
        # Extract video output from steps[].content[] (model_output) AND outputs[] (supports inline base64 data OR uri)
        outputs = list(data.get("outputs") or [])
        for step in (data.get("steps") or []):
            if isinstance(step, dict) and str(step.get("type") or "").lower() in {"model_output", "output", ""}:
                for item in (step.get("content") or []):
                    if isinstance(item, dict):
                        outputs.append(item)
        if isinstance(data.get("output_video"), dict):
            outputs = [data["output_video"], *outputs]
        for out in outputs:
            if not isinstance(out, dict):
                continue
            otype = str(out.get("type") or "").lower()
            mime = str(out.get("mime_type") or out.get("mimeType") or "").lower()
            if otype == "video" or mime.startswith("video/") or "video" in out:
                vid_obj = out.get("video") if isinstance(out.get("video"), dict) else out
                b64_data = vid_obj.get("data")
                if isinstance(b64_data, str) and len(b64_data) > 100:
                    out_path.write_bytes(base64.b64decode(b64_data))
                    return True
                v_uri = vid_obj.get("uri") or vid_obj.get("url")
                if isinstance(v_uri, str) and v_uri.startswith("http"):
                    dl = client.get(v_uri, headers=headers)
                    dl.raise_for_status()
                    out_path.write_bytes(dl.content)
                    return True
        raise ValueError(f"Gemini Omni completed without video output: {str(data)[:300]}")


def submit_fal(key, model, body):
    if model not in set().union(*MODELS.values()):
        raise ValueError("Unsupported fal media endpoint")
    with httpx.Client(timeout=150, follow_redirects=False) as client:
        response = model_post(client, 
            "https://queue.fal.run/" + model, headers={"Authorization": "Key " + key}, json=body
        )
        response.raise_for_status()
        data = response.json()
        identifier = data.get("request_id")
        if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identifier):
            raise ValueError("Provider task ID is missing")
        return identifier


def poll_fal(key, model, identifier):
    if model not in set().union(*MODELS.values()) or not re.fullmatch(r"[A-Za-z0-9_-]{1,200}", identifier):
        raise ValueError("Invalid queued request")
    root = "/".join(model.split("/")[:2])
    url = "https://queue.fal.run/" + root + "/requests/" + identifier
    with httpx.Client(timeout=35, follow_redirects=False) as client:
        headers = {"Authorization": "Key " + key}
        response = client.get(url + "/status", headers=headers)
        if response.status_code in {202, 429} or response.status_code >= 500:
            return None
        response.raise_for_status()
        state = response.json().get("status")
        if state in {"IN_QUEUE", "IN_PROGRESS"}:
            return None
        if state != "COMPLETED":
            raise ValueError("Provider generation failed")
        result = client.get(url, headers=headers)
        if result.status_code in {202, 429} or result.status_code >= 500:
            return None
        result.raise_for_status()
        data = result.json()
        if data.get("has_nsfw_concepts") and any(data["has_nsfw_concepts"]):
            raise ValueError("Provider safety review rejected the result")
        return data


def download_media(url, hosts, path, limit=128 * 1024 * 1024):
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or not parsed.hostname
        or not (parsed.hostname in hosts or any(parsed.hostname.endswith("." + h) for h in hosts))
        or parsed.username
        or parsed.password
        or parsed.port not in {None, 443}
    ):
        raise ValueError("Provider delivery CDN is not approved")
    addresses = socket.getaddrinfo(parsed.hostname, 443, type=socket.SOCK_STREAM)
    if not addresses or any(not ipaddress.ip_address(a[4][0]).is_global for a in addresses):
        raise ValueError("Media CDN must resolve to public addresses")
    with httpx.Client(timeout=90, follow_redirects=False, trust_env=False) as client:
        with client.stream("GET", url) as response:
            response.raise_for_status()
            size = 0
            with Path(path).open("wb") as output:
                for chunk in response.iter_bytes():
                    size += len(chunk)
                    if size > limit:
                        raise ValueError("Provider result exceeds supported size")
                    output.write(chunk)


_VAST_URL_CACHE: dict[str, tuple[float, str]] = {}


def resolve_local_vastai_config(*, force_refresh: bool = False) -> tuple[str, str]:
    """Resolve (base_url, api_key) for the self-hosted Vast.ai LTX-2.5 REST API.

    Uses `platforms['local-vastai'].base_url` if explicitly set; otherwise auto-discovers
    the live `public_ipaddr:HostPort` of the tracked instance in read-only `/run/vast-setup`
    (`.vast_instance_state.json` + `config.toml`), matching `vast-ai-setup/api/test_api_client.py`.
    """
    import json as _json_v
    import time as _time_v
    import tomllib as _tomllib_v
    from musicstudio.providers import provider_config

    plat = provider_config().platforms.get("local-vastai")
    if not plat:
        raise ValueError("Platform 'local-vastai' is not configured in providers.local.json")
    api_key = plat.api_key.get_secret_value().strip() if plat.api_key else ""
    if plat.base_url and plat.base_url.strip():
        return plat.base_url.strip().rstrip("/"), api_key

    env_name = (plat.vast_env or "prod").strip() or "prod"
    port = int(plat.vast_port or 8080)
    cache_key = f"{env_name}:{port}"
    now = _time_v.monotonic()
    if not force_refresh and cache_key in _VAST_URL_CACHE:
        ts, cached_url = _VAST_URL_CACHE[cache_key]
        if now - ts < 60.0 and cached_url:
            return cached_url, api_key

    state_dir = Path(plat.state_dir or "/run/vast-setup")
    cfg_path = state_dir / "config.toml"
    state_path = state_dir / ".vast_instance_state.json"
    if not cfg_path.exists() or not state_path.exists():
        raise ValueError(
            f"local-vastai auto-discovery files missing in {state_dir} "
            "(set platforms['local-vastai'].base_url or mount vast-ai-setup read-only)."
        )

    cfg_data = _tomllib_v.loads(cfg_path.read_text(encoding="utf-8"))
    account = cfg_data.get("account") or {}
    vast_api_key = str(account.get("api_key") or "").strip()
    vast_api_base = str(account.get("api_base_url") or "https://console.vast.ai/api/v0").rstrip("/")
    state_data = _json_v.loads(state_path.read_text(encoding="utf-8"))
    instances = state_data.get("instances") if isinstance(state_data, dict) else []
    tracked = [item for item in (instances or []) if isinstance(item, dict) and item.get("env") == env_name]
    if not tracked:
        raise ValueError(f"No tracked '{env_name}' Vast.ai instance found in {state_path}.")

    inst_id = int(tracked[-1]["id"])
    headers = {"Accept": "application/json"}
    if vast_api_key:
        headers["Authorization"] = f"Bearer {vast_api_key}"
    with httpx.Client(timeout=20, follow_redirects=True) as client:
        r = client.get(f"{vast_api_base}/instances/{inst_id}/", headers=headers)
        r.raise_for_status()
        data = r.json()
    inst = data.get("instances") if isinstance(data, dict) and isinstance(data.get("instances"), dict) else data
    public_ip = (inst or {}).get("public_ipaddr") if isinstance(inst, dict) else None
    mapped = ((inst or {}).get("ports") or {}).get(f"{port}/tcp") if isinstance(inst, dict) else None
    if public_ip and isinstance(mapped, list) and mapped and mapped[0].get("HostPort"):
        url = f"http://{public_ip}:{mapped[0]['HostPort']}"
    else:
        raise ValueError(
            f"Vast.ai instance {inst_id} ({env_name}) has no mapped public port {port}/tcp "
            "(instance may be stopped or still booting)."
        )
    _VAST_URL_CACHE[cache_key] = (now, url)
    return url, api_key


def is_local_vastai_configured() -> bool:
    """True when `local-vastai` platform is present with either an explicit `base_url` or `state_dir`."""
    try:
        from musicstudio.providers import provider_config

        plat = provider_config().platforms.get("local-vastai")
        if not plat:
            return False
        if plat.base_url and plat.base_url.strip():
            return True
        if plat.state_dir and Path(plat.state_dir).exists():
            return True
        return False
    except Exception:
        return False


def submit_local_vastai_video(
    prompt: str,
    *,
    image_bytes: bytes | None = None,
    duration_seconds: int = 5,
    style: str = "none",
    image_strength: float = 1.0,
    seed: int = 42,
    disable_audio: bool = False,
    audio_bytes: bytes | None = None,
    audio_start_time: float = 0.0,
    audio_filename: str = "audio.wav",
) -> str:
    """Submit an async LTX-2.5 video generation job to the self-hosted Vast.ai REST API."""
    base_url, api_key = resolve_local_vastai_config()
    dur_clamped = max(1, min(12, int(duration_seconds or 5)))
    clean_prompt = str(prompt or "").strip()[:1950] or "Cinematic live-action shot with smooth natural motion."
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    def _post_once(dur_val: int) -> httpx.Response:
        with httpx.Client(timeout=90, follow_redirects=False) as client:
            if audio_bytes:
                files: dict[str, tuple[str, bytes, str]] = {
                    "audio": (audio_filename, audio_bytes, "application/octet-stream"),
                }
                if image_bytes:
                    files["image"] = ("keyframe.png", image_bytes, "image/png")
                data_fields = {
                    "prompt": clean_prompt,
                    "style": style or "none",
                    "duration": str(dur_val),
                    "audio_start_time": f"{max(0.0, float(audio_start_time)):.3f}",
                    "seed": str(int(seed or 42)),
                }
                return client.post(f"{base_url}/jobs/audio", headers=headers, data=data_fields, files=files)
            if image_bytes:
                data_fields = {
                    "prompt": clean_prompt,
                    "style": "none",
                    "duration": str(dur_val),
                    "image_strength": f"{max(0.1, min(1.0, float(image_strength or 1.0))):.2f}",
                    "seed": str(int(seed or 42)),
                    "disable_audio": "true" if disable_audio else "false",
                }
                files = {"image": ("keyframe.png", image_bytes, "image/png")}
                return client.post(f"{base_url}/jobs/image", headers=headers, data=data_fields, files=files)
            payload = {
                "model": "ltx-2.5",
                "prompt": clean_prompt,
                "duration": dur_val,
                "style": style or "realistic",
                "seed": int(seed or 42),
                "disable_audio": bool(disable_audio),
            }
            return client.post(f"{base_url}/jobs", headers=headers, json=payload)

    r = _post_once(dur_clamped)
    if r.status_code == 422 and dur_clamped > 10:
        # Graceful compatibility fallback if the Vast.ai API container still enforces le=10
        r = _post_once(10)
    r.raise_for_status()
    data = r.json()
    job_id = str(data.get("job_id") or "").strip()
    if not job_id:
        raise ValueError(f"local-vastai returned no job_id: {str(data)[:240]}")
    return job_id


def poll_local_vastai_video(job_id: str, out_path: Path) -> bool:
    """Poll a local-vastai LTX-2.5 job; downloads MP4 to out_path and returns True when complete."""
    base_url, api_key = resolve_local_vastai_config()
    headers = {"Accept": "application/json"}
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"

    with httpx.Client(timeout=120, follow_redirects=False) as client:
        r = client.get(f"{base_url}/jobs/{job_id}", headers=headers)
        if r.status_code in {429, 500, 502, 503, 504}:
            return False
        r.raise_for_status()
        data = r.json()
        st = str(data.get("status") or "").strip().lower()
        if st in {"queued", "running", "pending", ""}:
            return False
        if st == "failed":
            err = str(data.get("error") or "Unknown LTX-2.5 error")[:600]
            raise ValueError(f"local-vastai LTX-2.5 job '{job_id}' failed: {err}")
        if st != "completed":
            return False

        dl_headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        with client.stream("GET", f"{base_url}/jobs/{job_id}/download", headers=dl_headers) as dl:
            dl.raise_for_status()
            tmp = out_path.with_suffix(".tmp.mp4")
            with tmp.open("wb") as fh:
                for chunk in dl.iter_bytes():
                    fh.write(chunk)
            if tmp.stat().st_size < 4096:
                tmp.unlink(missing_ok=True)
                raise ValueError(f"local-vastai returned empty MP4 for job '{job_id}'")
            tmp.replace(out_path)
        return True



