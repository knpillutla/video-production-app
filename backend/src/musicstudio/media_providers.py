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
    "lip_sync": {"fal-ai/sync-lipsync/v2"},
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


