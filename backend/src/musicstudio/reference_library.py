"""Workspace Reference Image Library: internet image search, multi-select saving, tagging, and automatic tag matching for production."""

from __future__ import annotations

from datetime import datetime, timezone
import html
import io
import ipaddress
import json
from pathlib import Path
import re
import socket
import uuid
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Query, Request, Response
import httpx
from PIL import Image
from pydantic import BaseModel, Field
from sqlalchemy import select

from musicstudio.media import file_response
from musicstudio.models import (
    Album,
    Asset,
    CreativeInstruction,
    CreativePlan,
    IdentityImagePlan,
    IdentityVersion,
    LyricsDocument,
    Performer,
    PerformerLora,
    PerformerMember,
    Production,
    Song,
    SongVideo,
    SongVideoImage,
    StudioImage,
)
from musicstudio.security import DB, Tenant
from musicstudio.storage import storage

router = APIRouter(prefix="/api/v1")

_HONORIFICS = {"shri", "sri", "shree", "sree", "lord", "goddess", "devi", "swami", "maa", "mata", "bhagavan", "bhagwan", "sant", "saint"}
_SEARCH_HEADERS = {
    "User-Agent": (
        "Mozilla/5.0 (Windows NT 10.0; Win64; x64) "
        "AppleWebKit/537.36 (KHTML, like Gecko) Chrome/126.0.0.0 Safari/537.36"
    ),
    "Accept-Language": "en-US,en;q=0.9",
}


def _index_key(workspace_id: uuid.UUID) -> str:
    return f"workspaces/{workspace_id}/reference_library/index.json"


def _normalize_tag(tag: str) -> str:
    return re.sub(r"\s+", " ", (tag or "").strip().lower())


def _strip_honorifics(text: str) -> str:
    tokens = [t for t in re.findall(r"[a-z0-9]+", text.lower()) if t not in _HONORIFICS]
    return " ".join(tokens)


def load_reference_index(workspace_id: uuid.UUID) -> list[dict]:
    try:
        raw = storage().get(_index_key(workspace_id))
        data = json.loads(raw.decode("utf-8"))
        return data if isinstance(data, list) else []
    except Exception:
        return []


def save_reference_index(workspace_id: uuid.UUID, items: list[dict]) -> None:
    store = storage()
    key = _index_key(workspace_id)
    try:
        store.delete(key)
    except Exception:
        pass
    store.put(
        key,
        json.dumps(items, indent=2, ensure_ascii=False).encode("utf-8"),
    )


def find_matching_references(workspace_id: uuid.UUID, query_terms: list[str], limit: int = 3) -> list[dict]:
    """Match saved reference images by tag against deity names / production subject terms."""
    items = load_reference_index(workspace_id)
    if not items or not query_terms:
        return []

    cleaned_queries: list[tuple[str, str, set[str]]] = []
    for raw in query_terms:
        norm = _normalize_tag(raw)
        if not norm:
            continue
        stripped = _strip_honorifics(norm)
        tokens = set(stripped.split()) if stripped else set(re.findall(r"[a-z0-9]+", norm))
        cleaned_queries.append((norm, stripped, tokens))
    if not cleaned_queries:
        return []

    scored: list[tuple[int, int, dict]] = []
    for idx, item in enumerate(items):
        tags = item.get("tags") or []
        best = 0
        for raw_tag in tags:
            tnorm = _normalize_tag(raw_tag)
            if not tnorm:
                continue
            tstrip = _strip_honorifics(tnorm)
            ttokens = set(tstrip.split()) if tstrip else set(re.findall(r"[a-z0-9]+", tnorm))
            for qnorm, qstrip, qtokens in cleaned_queries:
                if tnorm == qnorm or (tstrip and qstrip and tstrip == qstrip):
                    best = max(best, 100)
                elif (tstrip and qstrip and (tstrip in qstrip or qstrip in tstrip)) or (tnorm in qnorm or qnorm in tnorm):
                    best = max(best, 80)
                else:
                    overlap = len(ttokens & qtokens)
                    if overlap >= 2 or (overlap == 1 and len(ttokens) == 1 and len(next(iter(ttokens))) >= 4):
                        best = max(best, 50 + overlap * 10)
        if best > 0:
            scored.append((best, -idx, item))

    scored.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [item for _, _, item in scored[:limit]]


def _assert_public_http_url(url: str) -> None:
    parsed = urlsplit(url)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("Only public HTTP/HTTPS image URLs are allowed")
    host = parsed.hostname
    if host.lower() in {"localhost", "127.0.0.1", "::1"}:
        raise ValueError("Localhost URLs are not allowed")
    try:
        infos = socket.getaddrinfo(host, parsed.port or (443 if parsed.scheme == "https" else 80), type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise ValueError(f"Could not resolve host {host}") from e
    for info in infos:
        ip = ipaddress.ip_address(info[4][0])
        if ip.is_private or ip.is_loopback or ip.is_link_local or ip.is_multicast or ip.is_reserved:
            raise ValueError("Private or internal network URLs are not allowed")


def _search_bing(query: str, limit: int, page: int = 1) -> list[dict]:
    results: list[dict] = []
    seen: set[str] = set()
    first = 1 + (max(1, page) - 1) * limit
    try:
        with httpx.Client(timeout=15, follow_redirects=True, headers=_SEARCH_HEADERS) as client:
            r = client.get("https://www.bing.com/images/search", params={"q": query, "form": "HDRSC2", "first": first, "count": limit})
            r.raise_for_status()
            text = r.text
        for m in re.finditer(r'class="iusc"[^>]*\sm="([^"]+)"', text):
            try:
                meta = json.loads(html.unescape(m.group(1)))
            except Exception:
                continue
            murl = (meta.get("murl") or "").strip()
            turl = (meta.get("turl") or murl).strip()
            title = (meta.get("t") or query).strip()
            if not murl.startswith(("http://", "https://")) or murl in seen:
                continue
            seen.add(murl)
            results.append({"url": murl, "thumbnail_url": turl, "title": title[:160], "source": "bing"})
            if len(results) >= limit:
                break
        if not results:
            for murl in re.findall(r'murl&quot;:&quot;(https?://[^&]+?)&quot;', text):
                u = html.unescape(murl)
                if u in seen:
                    continue
                seen.add(u)
                results.append({"url": u, "thumbnail_url": u, "title": query[:160], "source": "bing"})
                if len(results) >= limit:
                    break
    except Exception:
        pass
    return results


def _search_wikimedia(query: str, limit: int, page: int = 1) -> list[dict]:
    results: list[dict] = []
    offset = (max(1, page) - 1) * limit
    try:
        with httpx.Client(timeout=15, headers={"User-Agent": "MusicStudioReferenceLibrary/1.0"}) as client:
            r = client.get(
                "https://commons.wikimedia.org/w/api.php",
                params={
                    "action": "query",
                    "generator": "search",
                    "gsrsearch": query,
                    "gsrnamespace": 6,
                    "gsrlimit": min(24, limit),
                    "gsroffset": offset,
                    "prop": "imageinfo",
                    "iiprop": "url|size|mime",
                    "iiurlwidth": 600,
                    "format": "json",
                },
            )
            r.raise_for_status()
            pages = (r.json().get("query") or {}).get("pages") or {}
            for page in pages.values():
                infos = page.get("imageinfo") or []
                if not infos:
                    continue
                info = infos[0]
                if not (info.get("mime") or "").startswith("image/"):
                    continue
                u = info.get("url") or ""
                tu = info.get("thumburl") or u
                title = (page.get("title") or query).removeprefix("File:")
                if u:
                    results.append({"url": u, "thumbnail_url": tu, "title": title[:160], "source": "wikimedia"})
    except Exception:
        pass
    return results


def _search_local_generated_images(
    db: DB,
    workspace_id: uuid.UUID,
    query: str,
    limit: int = 24,
) -> list[dict]:
    """Find locally generated workspace images (SongVideoImage & StudioImage) matching the search query."""
    qnorm = _normalize_tag(query)
    if not qnorm:
        return []
    qstrip = _strip_honorifics(qnorm)
    qtokens = set(qstrip.split()) if qstrip else set(re.findall(r"[a-z0-9]+", qnorm))
    if not qtokens:
        qtokens = {qnorm}

    def _score_text(haystack: str) -> int:
        hnorm = _normalize_tag(haystack)
        if not hnorm:
            return 0
        hstrip = _strip_honorifics(hnorm)
        if qnorm in hnorm or (qstrip and len(qstrip) >= 3 and qstrip in hstrip):
            return 100
        htokens = set(re.findall(r"[a-z0-9]+", hnorm))
        overlap = len(qtokens & htokens)
        if overlap >= 2:
            return 60 + overlap * 10
        if overlap == 1:
            matched = next(iter(qtokens & htokens))
            if len(matched) >= 3:
                return 55
        # Prefix/substring match for partial words like "sai" in "saibaba"
        for qt in qtokens:
            if len(qt) >= 3 and qt in hnorm:
                return 50
        return 0

    candidates: list[tuple[int, float, dict]] = []
    seen_assets: set[uuid.UUID] = set()

    # Preload CreativePlan metadata by song_id so deity_name / custom_theme / prompt match reliably
    plan_text_by_song: dict[uuid.UUID, str] = {}
    plans = db.scalars(
        select(CreativePlan)
        .where(CreativePlan.workspace_id == workspace_id, CreativePlan.song_id.isnot(None))
        .order_by(CreativePlan.created_at.desc())
        .limit(200)
    ).all()
    for cp in plans:
        if cp.song_id and cp.song_id not in plan_text_by_song:
            sel = cp.selection or {}
            gen = cp.generated or {}
            parts = [
                str(sel.get("deity_name") or ""),
                str(sel.get("custom_theme") or ""),
                str(sel.get("story_prompt") or ""),
                str(sel.get("style_preset") or ""),
                str(sel.get("format_key") or ""),
                str(gen.get("title") or ""),
                str(gen.get("music_brief") or ""),
            ]
            plan_text_by_song[cp.song_id] = " ".join(p for p in parts if p)

    # 1. SongVideoImage generated scenes
    sv_rows = db.execute(
        select(SongVideoImage, SongVideo, Song, Asset)
        .join(SongVideo, SongVideoImage.song_video_id == SongVideo.id)
        .join(Song, SongVideo.song_id == Song.id)
        .join(Asset, SongVideoImage.asset_id == Asset.id)
        .where(SongVideoImage.workspace_id == workspace_id)
        .order_by(SongVideo.created_at.desc(), SongVideoImage.position.asc())
        .limit(400)
    ).all()

    for svi, sv, song, asset in sv_rows:
        if asset.id in seen_assets or not (asset.media_type or "").startswith("image/"):
            continue
        payload = sv.payload or {}
        shot_text = ""
        shots = payload.get("shots") or []
        if isinstance(shots, list) and 0 <= svi.position < len(shots):
            sh = shots[svi.position]
            if isinstance(sh, dict):
                shot_text = " ".join(
                    str(sh.get(k) or "") for k in ("prompt", "subject", "scene", "title", "description")
                )
        haystack = " ".join(
            [
                sv.title or "",
                song.title or "",
                song.music_brief or "",
                str(payload.get("deity_name") or ""),
                str(payload.get("custom_theme") or ""),
                str(payload.get("story_prompt") or ""),
                str(payload.get("brief") or ""),
                plan_text_by_song.get(sv.song_id, ""),
                shot_text,
            ]
        )
        score = _score_text(haystack)
        if score > 0:
            seen_assets.add(asset.id)
            ts = sv.created_at.timestamp() if sv.created_at else 0.0
            candidates.append(
                (
                    score,
                    ts,
                    {
                        "url": f"local://{asset.id}",
                        "asset_id": str(asset.id),
                        "thumbnail_url": f"/api/v1/reference-library/local-asset/{asset.id}",
                        "title": f"{sv.title or song.title or 'Song Scene'} · Scene {svi.position + 1}"[:160],
                        "source": "local_generated",
                    },
                )
            )

    # 2. StudioImage generated / uploaded library images
    si_rows = db.execute(
        select(StudioImage, Asset)
        .join(Asset, StudioImage.asset_id == Asset.id)
        .where(
            StudioImage.workspace_id == workspace_id,
            StudioImage.asset_id.isnot(None),
            StudioImage.status == "ready",
        )
        .order_by(StudioImage.created_at.desc())
        .limit(300)
    ).all()

    for si, asset in si_rows:
        if asset.id in seen_assets or not (asset.media_type or "").startswith("image/"):
            continue
        haystack = " ".join(
            [
                si.title or "",
                si.batch_name or "",
                si.prompt or "",
                si.genre or "",
                si.style or "",
                si.culture or "",
                si.region or "",
            ]
        )
        score = _score_text(haystack)
        if score > 0:
            seen_assets.add(asset.id)
            ts = si.created_at.timestamp() if si.created_at else 0.0
            candidates.append(
                (
                    score,
                    ts,
                    {
                        "url": f"local://{asset.id}",
                        "asset_id": str(asset.id),
                        "thumbnail_url": f"/api/v1/reference-library/local-asset/{asset.id}",
                        "title": (si.title or si.batch_name or "Studio Image").strip()[:160],
                        "source": "local_generated",
                    },
                )
            )

    candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
    return [item for _, _, item in candidates[:limit]]


@router.get("/reference-library/search")
def search_internet_images(
    db: DB,
    access: Tenant,
    q: str = Query(min_length=2, max_length=200),
    page: int = Query(default=1, ge=1, le=20),
    limit: int = Query(default=24, ge=4, le=40),
):
    """Search local studio-generated images (page 1) and public internet images with pagination."""
    access.require()
    query = q.strip()
    local_items = _search_local_generated_images(db, access.workspace_id, query, limit=24) if page == 1 else []
    web_items = _search_bing(query, limit, page=page)
    if len(web_items) < 6:
        seen = {i["url"] for i in web_items}
        for w in _search_wikimedia(query, limit - len(web_items), page=page):
            if w["url"] not in seen:
                web_items.append(w)
    sliced_web = web_items[:limit]
    combined = local_items + sliced_web
    return {
        "query": query,
        "page": page,
        "has_more": len(sliced_web) >= 4 and page < 20,
        "local_count": len(local_items),
        "results": combined,
    }


_SPIRITUAL_KEYWORDS = {
    "sai", "shirdi", "shiva", "siva", "vishnu", "krishna", "rama", "ram", "hanuman",
    "durga", "devi", "lakshmi", "saraswati", "ganesha", "ganesh", "murugan", "venkateswara",
    "balaji", "tirupati", "temple", "murti", "deity", "spiritual", "devotional", "bhajan",
    "mantra", "saint", "swami", "guru", "jesus", "buddha", "allah", "sacred", "god", "goddess",
}

_LANG_MATCH_ALIASES = {
    "te": ("te", "telugu", "andhra", "telangana"),
    "hi": ("hi", "hindi", "north india", "bollywood"),
    "ta": ("ta", "tamil", "kollywood", "chennai", "tamil nadu"),
    "kn": ("kn", "kannada", "karnataka", "bengaluru"),
    "ml": ("ml", "malayalam", "kerala"),
    "sa": ("sa", "sanskrit", "vedic", "stotram"),
    "en": ("en", "english"),
    "pa": ("pa", "punjabi", "punjab", "bhangra"),
    "bn": ("bn", "bengali", "bengal"),
    "mr": ("mr", "marathi", "maharashtra"),
    "es": ("es", "spanish", "latin"),
}


@router.get("/reference-library")
def list_reference_images(
    db: DB,
    access: Tenant,
    tag: str = Query(default="", max_length=120),
    category: str = Query(default="all", max_length=40),
    language: str = Query(default="", max_length=30),
):
    """List saved reference images & saved bands in this workspace, filtered by category, language, and tag."""
    items = load_reference_index(access.workspace_id)
    tfilter = _normalize_tag(tag)
    cat = (category or "all").strip().lower()
    lang_f = (language or "").strip().lower()

    # Load saved bands + members so we can display them with 1-click delete & language matching
    perf_rows = list(
        db.scalars(
            select(Performer)
            .where(Performer.workspace_id == access.workspace_id, Performer.status != "deleted")
            .order_by(Performer.created_at.desc())
        )
    )
    band_langs_by_tag: dict[str, set[str]] = {}
    saved_bands: list[dict] = []
    for p in perf_rows:
        m_rows = list(
            db.scalars(
                select(PerformerMember)
                .where(PerformerMember.performer_id == p.id)
                .order_by(PerformerMember.id)
            )
        )
        b_tag = _normalize_tag(p.name)
        langs_norm = {str(x).split("-")[0].strip().lower() for x in (p.languages or []) if str(x).strip()}
        if p.culture:
            langs_norm.add(p.culture.strip().lower())
        band_langs_by_tag[b_tag] = langs_norm
        ref_cnt = sum(
            1 for it in items if any(_normalize_tag(t) == b_tag for t in (it.get("tags") or []))
        )
        # Apply language filter to saved_bands too
        if lang_f:
            aliases = _LANG_MATCH_ALIASES.get(lang_f, (lang_f,))
            hay_b = " ".join([*langs_norm, p.name.lower(), (p.culture or "").lower(), (p.region or "").lower()])
            if not any(a in hay_b for a in aliases):
                continue
        if tfilter:
            _words_b = [w for w in tfilter.split() if w]
            _hay_search_b = " ".join([
                p.name.lower(),
                (p.culture or "").lower(),
                (p.region or "").lower(),
                " ".join(str(x).lower() for x in (p.languages or [])),
                " ".join(f"{(m.name or '').lower()} {(m.role or '').lower()}" for m in m_rows),
            ])
            if not all(w in _hay_search_b for w in _words_b):
                continue
        saved_bands.append(
            {
                "id": str(p.id),
                "name": p.name,
                "performer_type": p.performer_type,
                "culture": p.culture or "",
                "languages": list(p.languages or []),
                "members": [{"name": m.name, "role": m.role} for m in m_rows],
                "ref_count": ref_cnt,
            }
        )

    out = []
    for item in items:
        tags = item.get("tags") or []
        norm_tags = [_normalize_tag(t) for t in tags]
        title_low = str(item.get("title") or "").lower()
        hay = " ".join([title_low, *norm_tags])

        if tfilter:
            _words_i = [w for w in tfilter.split() if w]
            _hay_search_i = " ".join([
                title_low,
                *norm_tags,
                str(item.get("search_query") or "").lower(),
                str(item.get("image_style") or "").lower(),
            ])
            if not all(w in _hay_search_i for w in _words_i):
                continue

        if cat == "bands":
            if not any(t in norm_tags for t in ("concert", "concert-member", "concert-turnaround", "band-collage")) and not any(
                bt in norm_tags for bt in band_langs_by_tag
            ):
                continue
        elif cat == "characters":
            if "band-collage" in norm_tags:
                continue
            if any(k in hay for k in _SPIRITUAL_KEYWORDS) and "concert-member" not in norm_tags and "studio-portrait" not in norm_tags:
                continue
        elif cat == "spiritual":
            if not any(k in hay for k in _SPIRITUAL_KEYWORDS):
                continue
        elif cat == "turnarounds":
            if not any("turnaround" in nt for nt in norm_tags) and "3-angle" not in title_low:
                continue
        elif cat == "collages":
            if "band-collage" not in norm_tags and "stage hero" not in title_low:
                continue
        elif cat == "male":
            if "male" not in norm_tags:
                continue
        elif cat == "female":
            if "female" not in norm_tags:
                continue
        elif cat == "animal":
            if "animal" not in norm_tags:
                continue
        elif cat == "assets":
            if "asset" not in norm_tags and "location" not in title_low:
                continue

        if lang_f:
            aliases = _LANG_MATCH_ALIASES.get(lang_f, (lang_f,))
            matched_lang = any(a in hay for a in aliases)
            if not matched_lang:
                for bt, blangs in band_langs_by_tag.items():
                    if bt in norm_tags and any(a in " ".join(blangs) for a in aliases):
                        matched_lang = True
                        break
            if not matched_lang:
                continue

        out.append(
            {
                **item,
                "preview_url": f"/api/v1/reference-library/{item['id']}/image",
            }
        )
    all_tags = sorted({t for item in items for t in (item.get("tags") or []) if t.strip()}, key=str.lower)
    return {"items": out, "tags": all_tags, "bands": saved_bands}


@router.get("/reference-library/local-asset/{asset_id}")
def get_local_generated_asset(asset_id: uuid.UUID, db: DB, access: Tenant):
    """Serve a workspace-local generated image for preview in Reference Library search."""
    access.require()
    row = db.get(Asset, asset_id)
    if not row or row.workspace_id != access.workspace_id or not (row.media_type or "").startswith("image/"):
        raise HTTPException(404, "Local image not found")
    return file_response(row)


@router.get("/reference-library/{asset_id}/image")
def get_reference_image(asset_id: uuid.UUID, db: DB, access: Tenant):
    row = db.get(Asset, asset_id)
    if not row or row.workspace_id != access.workspace_id or row.source != "reference-library":
        raise HTTPException(404, "Reference image not found")
    return file_response(row)


class SaveImageItem(BaseModel):
    url: str = Field(min_length=8, max_length=2000)
    title: str = Field(default="", max_length=200)
    asset_id: str | None = Field(default=None, max_length=64)


class SaveReferenceBatch(BaseModel):
    items: list[SaveImageItem] = Field(min_length=1, max_length=20)
    tags: list[str] = Field(default_factory=list, max_length=30)
    search_query: str = Field(default="", max_length=200)


def _clean_tags(tags: list[str], search_query: str) -> list[str]:
    seen: set[str] = set()
    cleaned: list[str] = []
    for raw in ([search_query] if search_query.strip() else []) + list(tags):
        for piece in raw.split(","):
            t = re.sub(r"\s+", " ", piece.strip())
            if not t:
                continue
            low = t.lower()
            if low not in seen:
                seen.add(low)
                cleaned.append(t[:80])
    return cleaned


@router.post("/reference-library/save", status_code=201)
def save_selected_images(data: SaveReferenceBatch, db: DB, access: Tenant):
    """Download one or more selected internet images and save them with tags into the workspace Reference Library."""
    access.require()
    tags = _clean_tags(data.tags, data.search_query)
    if not tags:
        raise HTTPException(422, "Provide at least one tag")

    index = load_reference_index(access.workspace_id)
    saved: list[dict] = []
    failed: list[dict] = []

    with httpx.Client(timeout=20, follow_redirects=True, headers=_SEARCH_HEADERS) as client:
        for entry in data.items:
            try:
                local_id_raw = entry.asset_id or (
                    entry.url.removeprefix("local://") if entry.url.startswith("local://") else None
                )
                if local_id_raw:
                    src_asset = db.get(Asset, uuid.UUID(local_id_raw))
                    if (
                        not src_asset
                        or src_asset.workspace_id != access.workspace_id
                        or not (src_asset.media_type or "").startswith("image/")
                    ):
                        raise ValueError("Local workspace image not found")
                    raw_bytes = storage().get(src_asset.logical_key)
                else:
                    _assert_public_http_url(entry.url)
                    resp = client.get(entry.url)
                    resp.raise_for_status()
                    raw_bytes = resp.content
                if not raw_bytes or len(raw_bytes) > 20 * 1024 * 1024:
                    raise ValueError("Image empty or exceeds 20 MiB")
                img = Image.open(io.BytesIO(raw_bytes))
                img = img.convert("RGB")
                buf = io.BytesIO()
                img.save(buf, format="PNG")
                png_bytes = buf.getvalue()

                asset_id = uuid.uuid4()
                key = f"workspaces/{access.workspace_id}/reference_library/{asset_id}.png"
                digest = storage().put(key, png_bytes)
                row = Asset(
                    id=asset_id,
                    workspace_id=access.workspace_id,
                    created_by_user_id=access.user_id,
                    logical_key=key,
                    checksum=digest,
                    size=len(png_bytes),
                    media_type="image/png",
                    source="reference-library",
                )
                db.add(row)
                rec = {
                    "id": str(asset_id),
                    "title": (entry.title or data.search_query or "Reference image").strip()[:160],
                    "tags": tags,
                    "search_query": data.search_query.strip()[:200],
                    "source_url": entry.url[:1000],
                    "width": img.width,
                    "height": img.height,
                    "created_at": datetime.now(timezone.utc).isoformat(),
                }
                index.insert(0, rec)
                saved.append({**rec, "preview_url": f"/api/v1/reference-library/{asset_id}/image"})
            except Exception as e:
                failed.append({"url": entry.url, "error": str(e)[:200]})

    if not saved:
        raise HTTPException(422, f"Could not download any selected images ({failed[0]['error'] if failed else 'unknown error'})")

    db.commit()
    save_reference_index(access.workspace_id, index)
    return {"saved": saved, "failed": failed}


@router.post("/reference-library/upload", status_code=201)
async def upload_reference_image(
    request: Request,
    db: DB,
    access: Tenant,
    filename: str = Query(default="reference.png", max_length=200),
    tags: str = Query(default="", max_length=500),
):
    """Upload a local image directly into the tagged Reference Library."""
    access.require()
    cleaned_tags = _clean_tags([tags], "")
    if not cleaned_tags:
        stem = re.sub(r"[_\-]+", " ", Path(filename or "reference").stem).strip()
        cleaned_tags = _clean_tags([stem or "uploaded-reference"], "") or ["uploaded-reference"]
    buf = bytearray()
    async for chunk in request.stream():
        if len(buf) + len(chunk) > 20 * 1024 * 1024:
            raise HTTPException(413, "Image upload limit is 20 MiB")
        buf.extend(chunk)
    if not buf:
        raise HTTPException(422, "Uploaded image is empty")
    try:
        img = Image.open(io.BytesIO(bytes(buf))).convert("RGB")
        out_buf = io.BytesIO()
        img.save(out_buf, format="PNG")
        png_bytes = out_buf.getvalue()
    except Exception:
        raise HTTPException(422, "Invalid image file") from None

    asset_id = uuid.uuid4()
    key = f"workspaces/{access.workspace_id}/reference_library/{asset_id}.png"
    digest = storage().put(key, png_bytes)
    db.add(
        Asset(
            id=asset_id,
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
            logical_key=key,
            checksum=digest,
            size=len(png_bytes),
            media_type="image/png",
            source="reference-library",
        )
    )
    db.commit()

    index = load_reference_index(access.workspace_id)
    rec = {
        "id": str(asset_id),
        "title": (filename or "Uploaded reference").strip()[:160],
        "tags": cleaned_tags,
        "search_query": cleaned_tags[0],
        "source_url": "",
        "width": img.width,
        "height": img.height,
        "created_at": datetime.now(timezone.utc).isoformat(),
    }
    index.insert(0, rec)
    save_reference_index(access.workspace_id, index)
    return {**rec, "preview_url": f"/api/v1/reference-library/{asset_id}/image"}


class UpdateTagsInput(BaseModel):
    tags: list[str] = Field(min_length=1, max_length=30)
    title: str | None = Field(default=None, max_length=200)


@router.patch("/reference-library/{asset_id}")
def update_reference_tags(asset_id: uuid.UUID, data: UpdateTagsInput, access: Tenant):
    access.require()
    cleaned = _clean_tags(data.tags, "")
    if not cleaned:
        raise HTTPException(422, "Provide at least one tag")
    index = load_reference_index(access.workspace_id)
    target = str(asset_id)
    updated = None
    for item in index:
        if item.get("id") == target:
            item["tags"] = cleaned
            if data.title is not None and data.title.strip():
                item["title"] = data.title.strip()[:160]
            updated = item
            break
    if not updated:
        raise HTTPException(404, "Reference image not found")
    save_reference_index(access.workspace_id, index)
    return {**updated, "preview_url": f"/api/v1/reference-library/{asset_id}/image"}


@router.post("/reference-library/{asset_id}/extract-portraits", status_code=201)
def extract_reference_studio_portraits(asset_id: uuid.UUID, db: DB, access: Tenant):
    """Extract 2 clean plain-gray studio references (1:1 face portrait + 3:4 full-body standing) from a saved library photo."""
    import base64 as _b64
    from concurrent.futures import ThreadPoolExecutor
    import tempfile as _tempfile
    import time as _time
    from musicstudio.media_providers import download_media, poll_fal, submit_fal
    from musicstudio.providers import provider_config

    access.require()
    index = load_reference_index(access.workspace_id)
    target = str(asset_id)
    src_rec = next((it for it in index if str(it.get("id") or "") == target), None)
    if not src_rec:
        raise HTTPException(404, "Reference image not found")

    src_key = f"workspaces/{access.workspace_id}/reference_library/{asset_id}.png"
    try:
        src_bytes = storage().get(src_key)
    except Exception:
        raise HTTPException(404, "Reference image file not found in storage") from None

    fal_plat = provider_config().platforms.get("fal")
    if not fal_plat or not fal_plat.api_key or not fal_plat.api_key.get_secret_value():
        raise HTTPException(503, "fal.ai provider is not configured")
    fal_key = fal_plat.api_key.get_secret_value()
    media_hosts = fal_plat.media_hosts

    base_tags = [str(t).strip() for t in (src_rec.get("tags") or []) if str(t).strip()]
    char_name = next((t for t in base_tags if not t.lower().startswith(("style:", "pose:"))), "") or str(src_rec.get("title") or "Character")
    data_uri = "data:image/png;base64," + _b64.b64encode(src_bytes).decode("ascii")
    ep = "fal-ai/nano-banana/edit"

    specs = [
        (
            "original_pose",
            "3:4",
            f"{char_name} (clean studio original pose)",
            (
                f"Create a clean isolated studio character reference of this EXACT SAME person ({char_name}) in their "
                f"EXACT ORIGINAL POSE and posture from the reference photo, centered against a completely plain seamless "
                f"uniform neutral mid-gray studio cyclorama backdrop. Preserve 100% of their exact face, eyes, nose, beard, "
                f"serene expression, forehead tilak, headcloth/crown, original posture, body proportions, and full-length "
                f"attire — COMPLETELY REMOVE all background scenery, stone walls, benches, furniture, props, and cups. "
                f"Soft even neutral studio lighting, razor-sharp 85mm studio photograph, natural skin texture, zero background objects."
            ),
        ),
        (
            "closeup",
            "1:1",
            f"{char_name} (clean studio face portrait)",
            (
                f"Create a clean solo head-and-shoulders studio casting portrait of this EXACT SAME person ({char_name}), "
                f"centered facing forward against a completely plain seamless uniform neutral mid-gray studio backdrop. "
                f"Preserve 100% of their exact face, eyes, nose, beard, serene expression, forehead tilak, headcloth/crown, "
                f"and authentic likeness from the reference photo — COMPLETELY REMOVE all background scenery, stone walls, "
                f"benches, furniture, props, and cups. Soft even neutral studio lighting, crisp 85mm portrait lens, "
                f"natural skin texture, zero background objects."
            ),
        ),
        (
            "standing",
            "3:4",
            f"{char_name} (clean studio full-body standing)",
            (
                f"Create a clean FULL-BODY standing studio character reference portrait (head-to-toe, including full garment, "
                f"hands, legs, and bare feet or authentic footwear) of this EXACT SAME person ({char_name}), standing naturally "
                f"facing forward centered against a completely plain seamless uniform neutral mid-gray studio cyclorama backdrop. "
                f"Preserve 100% of their exact face, eyes, nose, beard, serene expression, forehead tilak, headcloth/crown, "
                f"authentic stature, natural head-to-body proportions, and full-length traditional attire from the reference photo — "
                f"COMPLETELY REMOVE all background scenery, stone walls, benches, furniture, props, and cups. "
                f"Soft even neutral studio lighting, razor-sharp 85mm full-length casting photograph, natural skin texture, zero background objects."
            ),
        ),
    ]

    def _run_one(kind: str, aspect: str, title: str, prompt_txt: str) -> tuple[str, str, bytes] | None:
        task = submit_fal(
            fal_key,
            ep,
            {
                "prompt": prompt_txt,
                "image_urls": [data_uri],
                "aspect_ratio": aspect,
                "num_images": 1,
                "output_format": "png",
            },
        )
        res = None
        for _ in range(45):
            res = poll_fal(fal_key, ep, task)
            if res is not None:
                break
            _time.sleep(1.5)
        if not res or not (res.get("images") or []):
            return None
        with _tempfile.TemporaryDirectory(prefix=f"ref-extract-{kind}-") as td:
            out_p = Path(td) / f"{kind}.png"
            download_media(res["images"][0]["url"], media_hosts, out_p, limit=16 * 1024 * 1024)
            return kind, title, out_p.read_bytes()

    with ThreadPoolExecutor(max_workers=3) as pool:
        futs = [pool.submit(_run_one, k, a, t, p) for k, a, t, p in specs]
        extracted = [f.result() for f in futs]

    valid = [x for x in extracted if x is not None]
    if not valid:
        raise HTTPException(502, "Could not extract clean studio portraits; please retry")

    created: list[dict] = []
    for kind, title, png_bytes in valid:
        with Image.open(io.BytesIO(png_bytes)) as im:
            w, h = im.size
        new_id = uuid.uuid4()
        key = f"workspaces/{access.workspace_id}/reference_library/{new_id}.png"
        digest = storage().put(key, png_bytes)
        db.add(
            Asset(
                id=new_id,
                workspace_id=access.workspace_id,
                created_by_user_id=access.user_id,
                logical_key=key,
                checksum=digest,
                size=len(png_bytes),
                media_type="image/png",
                source="reference-library",
            )
        )
        rec = {
            "id": str(new_id),
            "title": title[:160],
            "tags": list(dict.fromkeys([*base_tags, "studio-portrait", f"pose:{kind}"])),
            "image_style": str(src_rec.get("image_style") or ""),
            "search_query": str(src_rec.get("search_query") or char_name),
            "source_url": "",
            "width": w,
            "height": h,
            "created_at": datetime.now(timezone.utc).isoformat(),
        }
        index.insert(0, rec)
        created.append({**rec, "preview_url": f"/api/v1/reference-library/{new_id}/image"})

    db.commit()
    save_reference_index(access.workspace_id, index)
    return {"created": created}


class RecreateRefInput(BaseModel):
    prompt_tweak: str = Field(default="", max_length=600)
    gender: str = Field(default="auto", max_length=20)


def _delete_or_archive_performer(db: DB, band: Performer) -> None:
    """Delete a band's members/LoRAs and hard-delete the Performer row if unreferenced by locked
    historical productions/plans; otherwise mark status='deleted' so it disappears everywhere cleanly."""
    for child_cls in (PerformerMember, PerformerLora):
        for ch in db.scalars(select(child_cls).where(child_cls.performer_id == band.id)).all():
            db.delete(ch)
    db.flush()
    has_locked_refs = any(
        db.scalar(select(cls.id).where(cls.performer_id == band.id).limit(1)) is not None
        for cls in (Production, CreativePlan, Song, Album, LyricsDocument, IdentityVersion, IdentityImagePlan, StudioImage, CreativeInstruction)
    )
    if has_locked_refs:
        band.status = "deleted"
        db.flush()
    else:
        try:
            with db.begin_nested():
                db.delete(band)
                db.flush()
        except Exception:
            band.status = "deleted"
            db.flush()


@router.delete("/reference-library/bands/{band_id}")
def delete_band_and_all_characters(band_id: uuid.UUID, db: DB, access: Tenant):
    """Delete ONE saved band, all its PerformerMembers, AND all its Reference Library character images."""
    access.require()
    band = db.get(Performer, band_id)
    if not band or band.workspace_id != access.workspace_id or band.status == "deleted":
        raise HTTPException(404, "Saved band not found")
    band_name = band.name
    band_tag = _normalize_tag(band_name)

    # 1. Remove all Reference Library images tagged with this band
    index = load_reference_index(access.workspace_id)
    kept: list[dict] = []
    removed_refs = 0
    for it in index:
        tags_n = [_normalize_tag(t) for t in (it.get("tags") or [])]
        if band_tag and band_tag in tags_n:
            removed_refs += 1
            aid = it.get("id")
            if aid:
                try:
                    row = db.get(Asset, uuid.UUID(str(aid)))
                    if row and row.workspace_id == access.workspace_id and row.source == "reference-library":
                        try:
                            storage().delete(row.logical_key)
                        except Exception:
                            pass
                        db.delete(row)
                except Exception:
                    pass
        else:
            kept.append(it)
    save_reference_index(access.workspace_id, kept)

    # 2. Delete members & hard-delete or soft-delete band (respecting immutable production locks)
    _delete_or_archive_performer(db, band)
    db.commit()
    return {"deleted_band": band_name, "deleted_refs": removed_refs}


@router.delete("/reference-library/clear-all")
def clear_all_reference_library(
    db: DB,
    access: Tenant,
    include_bands: bool = Query(default=False),
):
    """Clear all Reference Library characters/images — and optionally all saved Bands & Members."""
    access.require()
    index = load_reference_index(access.workspace_id)
    removed_refs = len(index)
    for item in index:
        aid = item.get("id")
        if not aid:
            continue
        try:
            row = db.get(Asset, uuid.UUID(str(aid)))
            if row and row.workspace_id == access.workspace_id and row.source == "reference-library":
                try:
                    storage().delete(row.logical_key)
                except Exception:
                    pass
                db.delete(row)
        except Exception:
            pass
    save_reference_index(access.workspace_id, [])

    removed_bands = 0
    if include_bands:
        bands_to_del = list(
            db.scalars(
                select(Performer).where(
                    Performer.workspace_id == access.workspace_id,
                    Performer.status != "deleted",
                )
            )
        )
        for b in bands_to_del:
            _delete_or_archive_performer(db, b)
            removed_bands += 1
    db.commit()
    return {"deleted_refs": removed_refs, "deleted_bands": removed_bands}


@router.post("/reference-library/{asset_id}/recreate")
def recreate_reference_image(
    asset_id: uuid.UUID,
    data: RecreateRefInput,
    db: DB,
    access: Tenant,
):
    """Regenerate an individual Reference Library character/portrait in place using Z-Image Turbo."""
    import time as _t_rec
    from musicstudio.media_providers import download_media, poll_fal, submit_fal
    from musicstudio.providers import provider_config

    access.require()
    index = load_reference_index(access.workspace_id)
    target = str(asset_id)
    rec_idx = next((i for i, it in enumerate(index) if str(it.get("id")) == target), None)
    if rec_idx is None:
        raise HTTPException(404, "Reference image not found")
    rec = dict(index[rec_idx])

    cfg = provider_config()
    fal_plat = cfg.platforms.get("fal")
    fal_key = fal_plat.api_key.get_secret_value() if (fal_plat and fal_plat.api_key) else ""
    if not fal_key:
        raise HTTPException(400, "fal.ai API key is required to recreate reference portraits")

    title = str(rec.get("title") or "Character Portrait").strip()
    tags = [str(t) for t in (rec.get("tags") or [])]
    is_turnaround = any("turnaround" in t.lower() for t in tags) or "3-angle" in title.lower()
    g_req = str(data.gender or "auto").strip().lower()
    tweak = str(data.prompt_tweak or "").strip()

    if g_req == "female":
        gender_clause = "STRICTLY FEMALE WOMAN — natural woman's face, feminine styling, strictly womenswear ONLY (ZERO beard, ZERO moustache, ZERO male features). "
    elif g_req == "male":
        gender_clause = "STRICTLY MALE MAN — natural man's face, strictly menswear ONLY (ZERO saree, ZERO lehenga, ZERO women's dress). "
    else:
        gender_clause = "Authentic natural gender-appropriate appearance and styling matching the character's name and role. "

    if is_turnaround:
        prompt = (
            f"Clean 3-panel horizontal studio character turnaround sheet on a plain neutral light-gray seamless studio backdrop for '{title}' "
            f"(tags: {', '.join(tags[:5])}): left=front facing portrait, center=3/4 angled view, right=side profile view of the EXACT SAME person. "
            f"{gender_clause}"
            f"{'DIRECTOR TWEAK: ' + tweak + '. ' if tweak else ''}"
            f"Crisp 85mm studio photography, razor-sharp face, NO text, NO borders."
        )
        img_size = "landscape_16_9"
    else:
        prompt = (
            f"Clean full-body studio character casting portrait on a plain solid neutral light-gray studio backdrop for '{title}' "
            f"(tags: {', '.join(tags[:5])}). "
            f"{gender_clause}"
            f"{'DIRECTOR TWEAK: ' + tweak + '. ' if tweak else ''}"
            f"Crisp 85mm studio portrait lighting, razor-sharp natural human skin texture, facing camera with natural confident expression, NO text, NO crowd, NO background clutter."
        )
        img_size = "square_hd"

    sub = submit_fal(
        fal_key,
        "fal-ai/z-image/turbo",
        {"prompt": prompt, "image_size": img_size, "num_images": 1, "output_format": "png"},
    )
    img_url = None
    if sub.get("status") == "COMPLETED":
        imgs = (sub.get("response") or {}).get("images") or []
        if imgs and isinstance(imgs[0], dict):
            img_url = imgs[0].get("url")
    elif sub.get("status_url"):
        for _ in range(45):
            _t_rec.sleep(1.5)
            polled = poll_fal(fal_key, sub["status_url"], sub.get("response_url"))
            st_p = str(polled.get("status") or "").upper()
            if st_p == "COMPLETED":
                imgs = (polled.get("response") or {}).get("images") or []
                if imgs and isinstance(imgs[0], dict):
                    img_url = imgs[0].get("url")
                break
            if st_p in {"FAILED", "ERROR"}:
                break
    if not img_url:
        raise HTTPException(502, "Failed to recreate character image; please retry")

    png_bytes = download_media(img_url)
    with Image.open(io.BytesIO(png_bytes)) as im:
        w, h = im.size

    key = f"workspaces/{access.workspace_id}/reference_library/{asset_id}.png"
    try:
        storage().delete(key)
    except Exception:
        pass
    digest = storage().put(key, png_bytes)

    row = db.get(Asset, asset_id)
    if row and row.workspace_id == access.workspace_id:
        row.logical_key = key
        row.checksum = digest
        row.size = len(png_bytes)
        row.media_type = "image/png"
    else:
        db.add(
            Asset(
                id=asset_id,
                workspace_id=access.workspace_id,
                created_by_user_id=access.user_id,
                logical_key=key,
                checksum=digest,
                size=len(png_bytes),
                media_type="image/png",
                source="reference-library",
            )
        )
    db.commit()

    rec["width"] = w
    rec["height"] = h
    rec["updated_at"] = datetime.now(timezone.utc).isoformat()
    index[rec_idx] = rec
    save_reference_index(access.workspace_id, index)
    ts_v = int(_t_rec.time())
    return {
        "recreated": True,
        "item": {**rec, "preview_url": f"/api/v1/reference-library/{asset_id}/image?v={ts_v}"},
    }


@router.delete("/reference-library/{asset_id}")
def delete_reference_image(asset_id: uuid.UUID, db: DB, access: Tenant):
    access.require()
    index = load_reference_index(access.workspace_id)
    target = str(asset_id)
    new_index = [i for i in index if i.get("id") != target]
    if len(new_index) == len(index):
        raise HTTPException(404, "Reference image not found")
    save_reference_index(access.workspace_id, new_index)
    row = db.get(Asset, asset_id)
    if row and row.workspace_id == access.workspace_id and row.source == "reference-library":
        try:
            storage().delete(row.logical_key)
        except Exception:
            pass
        db.delete(row)
        db.commit()
    return {"deleted": True, "id": target}
@router.get("/reference-library/proxy")
def proxy_search_thumbnail(
    url: str = Query(min_length=8, max_length=2000),
):
    """Same-origin thumbnail proxy for search results so strict CSP (img-src self) never blocks previews."""
    try:
        _assert_public_http_url(url)
        with httpx.Client(timeout=12, follow_redirects=True, headers=_SEARCH_HEADERS) as client:
            r = client.get(url)
            r.raise_for_status()
            ct = (r.headers.get("content-type") or "image/jpeg").split(";")[0].strip().lower()
            if not ct.startswith("image/"):
                raise ValueError("Not an image")
            if len(r.content) > 10 * 1024 * 1024:
                raise ValueError("Image too large")
            return Response(
                content=r.content,
                media_type=ct,
                headers={"Cache-Control": "public, max-age=3600"},
            )
    except Exception:
        raise HTTPException(404, "Preview unavailable") from None
