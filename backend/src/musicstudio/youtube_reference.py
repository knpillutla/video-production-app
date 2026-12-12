"""Evaluate a reference YouTube URL via Gemini native video/audio understanding (with oEmbed + thumbnail fallback)
to extract a 100% copyright-safe musical, lyrical-cadence, and visual Style Blueprint."""

from __future__ import annotations

import base64
import json
import re
from urllib.parse import parse_qs, urlparse

import httpx

from musicstudio.providers import provider_config

_YT_ID_RE = re.compile(r"^[A-Za-z0-9_-]{11}$")


def extract_youtube_video_id(text: str) -> str | None:
    raw = (text or "").strip()
    if not raw or ("youtube.com" not in raw.lower() and "youtu.be" not in raw.lower()):
        return None
    m = re.search(r"https?://[^\s]+", raw)
    url = m.group(0) if m else raw
    if not url.startswith(("http://", "https://")):
        url = "https://" + url
    try:
        parsed = urlparse(url)
        host = (parsed.netloc or "").lower()
        if "youtu.be" in host:
            vid = parsed.path.strip("/").split("/")[0]
            return vid if _YT_ID_RE.match(vid) else None
        if "youtube.com" in host:
            qs = parse_qs(parsed.query)
            if qs.get("v"):
                vid = qs["v"][0]
                return vid if _YT_ID_RE.match(vid) else None
            parts = [p for p in parsed.path.strip("/").split("/") if p]
            if len(parts) >= 2 and parts[0] in {"shorts", "embed", "live"}:
                vid = parts[1]
                return vid if _YT_ID_RE.match(vid) else None
    except Exception:
        return None
    return None


_ANALYSIS_PROMPT = (
    "You are an expert music producer, lyricist, and film art director. "
    "Analyze this reference YouTube music video's musical style, lyrical cadence, and visual aesthetic so a studio can "
    "create a 100% ORIGINAL new song and video in the same captivating pattern (NEVER copy copyrighted lyrics or recording artist names). "
    "If the video is an ancient public-domain traditional Sanskrit Stotram or Vedic chant (such as Shiva Tandava Stotram, Mahishasura Mardini Stotram, Kalabhairava Ashtakam), "
    "explicitly name its traditional classical Stotram meter (e.g. 16-syllable Panchachamara Chhandas rapid alliterative cadence), "
    "authentic acoustic temple percussion (damaru, pakhawaj, mridangam, shankha conch, brass bells, tanpura drone), and resonant Vedic baritone/chorus chanting — "
    "and NEVER label it as 'cinematic film song', 'Bollywood/Tollywood mass beat', 'EDM', or 'pop'. "
    "Return ONLY compact JSON with these exact string keys:\n"
    '{"musical_pattern": "tempo/BPM feel, percussion/rhythm groove, melodic/raga scale mood, instrumentation, vocal delivery, intro-to-climax energy arc",'
    ' "lyrical_cadence": "poetic meter, syllable rhythm, verse/chorus structure, call-and-response hook feel, emotional tone (no copied lyrics)",'
    ' "visual_style": "art medium (photorealistic cinema vs digital art vs 3D), color palette, lighting, camera pacing, elemental VFX energy",'
    ' "recommended_image_style": "ONE exact key matching the video visual medium: mythological_vfx (for epic Indian mythological blockbuster live-action + feature-film CGI/VFX spectacle with dramatic storm skies, molten-gold energy VFX, armor, or mythical creatures), realistic_grandeur (for grounded photorealistic live-action cinema or devotional epic photography), 3d (for stylized 3D CGI animation), digital_art (for 2D digital painting/illustration), oil_painting (for classical painted art), or anime (for 2D anime)",'
    ' "recommended_suno_descriptors": "concise comma-separated Suno style descriptors (no copyrighted film titles or recording artist names)"}'
)


def _fetch_oembed(canonical_url: str) -> dict:
    try:
        with httpx.Client(timeout=8) as client:
            r = client.get("https://www.youtube.com/oembed", params={"url": canonical_url, "format": "json"})
            if r.is_success:
                data = r.json()
                return {
                    "title": str(data.get("title") or ""),
                    "author_name": str(data.get("author_name") or ""),
                    "thumbnail_url": str(data.get("thumbnail_url") or ""),
                }
    except Exception:
        pass
    return {}


def _gemini_json_call(api_key: str, parts: list[dict], timeout: int = 45) -> dict | None:
    url = "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent"
    body = {
        "contents": [{"parts": parts}],
        "generationConfig": {"responseMimeType": "application/json", "temperature": 0.2},
    }
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.post(url, params={"key": api_key}, json=body)
            if not r.is_success:
                return None
            data = r.json()
            text = (
                data.get("candidates", [{}])[0]
                .get("content", {})
                .get("parts", [{}])[0]
                .get("text", "")
            )
            parsed = json.loads(text)
            if isinstance(parsed, dict) and parsed.get("musical_pattern"):
                return parsed
    except Exception:
        return None
    return None


def _openai_vision_json_call(api_key: str, prompt_text: str, image_b64: str | None = None, timeout: int = 35) -> dict | None:
    content: list[dict] = [{"type": "text", "text": prompt_text}]
    if image_b64:
        content.append(
            {
                "type": "image_url",
                "image_url": {"url": f"data:image/jpeg;base64,{image_b64}"},
            }
        )
    try:
        with httpx.Client(timeout=timeout) as client:
            r = client.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": "gpt-4o-mini",
                    "response_format": {"type": "json_object"},
                    "temperature": 0.2,
                    "messages": [{"role": "user", "content": content}],
                },
            )
            if not r.is_success:
                return None
            text = r.json()["choices"][0]["message"]["content"]
            parsed = json.loads(text)
            if isinstance(parsed, dict) and parsed.get("musical_pattern"):
                return parsed
    except Exception:
        return None
    return None


def analyze_youtube_reference(url_or_text: str) -> dict | None:
    """Return a structured Style Blueprint for a YouTube URL (Gemini native video -> Gemini thumbnail -> OpenAI GPT-4o Vision thumbnail -> oEmbed)."""
    vid = extract_youtube_video_id(url_or_text)
    if not vid:
        return None
    canonical_url = f"https://www.youtube.com/watch?v={vid}"
    meta = _fetch_oembed(canonical_url)

    cfg = provider_config()
    g_plat = cfg.platforms.get("gemini")
    api_key = g_plat.api_key.get_secret_value() if g_plat and g_plat.api_key else ""
    o_plat = cfg.platforms.get("openai")
    openai_key = o_plat.api_key.get_secret_value() if o_plat and o_plat.api_key else ""

    hint = f" Reference metadata hint: title='{meta.get('title', '')}', channel='{meta.get('author_name', '')}'." if meta.get("title") else ""

    # 1. Primary path: Gemini 2.5 Flash native YouTube video + audio evaluation
    if api_key:
        parsed = _gemini_json_call(
            api_key,
            [
                {"file_data": {"file_uri": canonical_url}},
                {"text": _ANALYSIS_PROMPT + hint},
            ],
            timeout=50,
        )
        if parsed:
            return {
                "source": "gemini_youtube_video",
                "video_id": vid,
                "reference_title": meta.get("title", ""),
                **parsed,
            }

    # Fetch HD thumbnail once for Vision fallbacks
    thumb_b64: str | None = None
    thumb_url = meta.get("thumbnail_url") or f"https://i.ytimg.com/vi/{vid}/hqdefault.jpg"
    try:
        with httpx.Client(timeout=10) as client:
            tr = client.get(thumb_url)
            if tr.is_success and tr.content:
                thumb_b64 = base64.b64encode(tr.content).decode("ascii")
    except Exception:
        pass

    # 2. Gemini Thumbnail Vision fallback
    if api_key:
        thumb_parts: list[dict] = [{"text": _ANALYSIS_PROMPT + hint}]
        if thumb_b64:
            thumb_parts.append({"inline_data": {"mime_type": "image/jpeg", "data": thumb_b64}})
        parsed_fb = _gemini_json_call(api_key, thumb_parts, timeout=30)
        if parsed_fb:
            return {
                "source": "gemini_thumbnail_metadata",
                "video_id": vid,
                "reference_title": meta.get("title", ""),
                **parsed_fb,
            }

    # 3. OpenAI GPT-4o Vision Thumbnail + Metadata fallback (works even without a Gemini key!)
    if openai_key:
        parsed_oai = _openai_vision_json_call(openai_key, _ANALYSIS_PROMPT + hint, image_b64=thumb_b64, timeout=35)
        if parsed_oai:
            return {
                "source": "openai_vision_thumbnail",
                "video_id": vid,
                "reference_title": meta.get("title", ""),
                **parsed_oai,
            }

    return {"source": "oembed_only", "video_id": vid, "reference_title": meta.get("title", "")} if meta else None
