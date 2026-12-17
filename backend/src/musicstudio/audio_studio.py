"""Standalone Audio Studio router: prompt/lyrics -> LLM -> Suno MP3 generation, Library listing, take selection & deletion."""

from __future__ import annotations

import json
import uuid
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException
from pydantic import BaseModel, Field
from sqlalchemy import delete, select

from musicstudio.models import (
    AudioAnalysis,
    CreativePlan,
    Job,
    LyricsDocument,
    LyricsGeneration,
    LyricsVersion,
    MusicGeneration,
    Song,
    SongVersion,
    SongVideo,
)
from musicstudio.music import PaidApproval, approve_audio as approve_song_version
from musicstudio.music_generation import (
    MusicInput,
    approve as approve_music_gen,
    propose as propose_music_gen,
)
from musicstudio.production import audit, scoped
from musicstudio.providers import provider_config
from musicstudio.security import DB, Tenant

router = APIRouter(prefix="/audio-studio", tags=["audio-studio"])

LANG_DISPLAY: dict[str, str] = {
    "te": "Telugu",
    "hi": "Hindi",
    "ta": "Tamil",
    "kn": "Kannada",
    "ml": "Malayalam",
    "pa": "Punjabi",
    "sa": "Sanskrit",
    "bn": "Bengali",
    "mr": "Marathi",
    "en": "English",
    "es": "Spanish",
}


class AudioStudioGenerateInput(BaseModel):
    title: str = Field(default="", max_length=160)
    theme_prompt: str = Field(default="", max_length=3000)
    lyrics: str = Field(default="", max_length=8000)
    language: str = Field(default="te", max_length=20)
    vocal_gender: Literal["male", "female", "duet", "instrumental"] = "duet"
    genre_hint: str = Field(default="", max_length=200)
    duration_seconds: int = Field(default=180, ge=30, le=360)


class _LlmSongDraft(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    music_brief: str = Field(min_length=10, max_length=390)
    lyrics: str = Field(default="", max_length=6000)


def _generate_audio_brief_with_llm(data: AudioStudioGenerateInput) -> _LlmSongDraft:
    """Fast single LLM call to craft Suno music_brief + title + (optional) natural local spoken-slang lyrics."""
    cfg = provider_config()
    lang_name = LANG_DISPLAY.get(data.language.lower().strip(), data.language or "Telugu")
    is_inst = data.vocal_gender == "instrumental"
    has_user_lyrics = bool(data.lyrics.strip())

    vocal_instruction = (
        "100% INSTRUMENTAL — strictly NO vocals, NO singing, NO humming."
        if is_inst
        else (
            "Energetic Male & Female Duet vocals trading lines and harmonizing in chorus."
            if data.vocal_gender == "duet"
            else f"Expressive, studio-clear {data.vocal_gender.title()} lead vocalist."
        )
    )

    if is_inst:
        lyrics_rule = 'Set "lyrics" to an empty string "".'
    elif has_user_lyrics:
        lyrics_rule = (
            'The user already provided exact lyrics. Copy them VERBATIM into "lyrics" with ZERO rewriting, '
            "and tailor music_brief to match the exact rhythm, emotion, ragam/genre, and vocal cues in those lyrics."
        )
    else:
        lyrics_rule = (
            f"Write original, catchy, singable {lang_name} song lyrics with clean section tags "
            f"([Intro], [Verse 1], [Chorus], [Verse 2], [Bridge], [Final Chorus]). "
            f"CRITICAL SLANG RULE: Write in authentic, natural everyday spoken {lang_name} slang and youthful local idiom "
            f"(e.g., if Telugu: lively Hyderabad/Andhra conversational phrasing, NEVER stiff textbook or news-anchor translations!). "
            f"Match length to ~{data.duration_seconds}s."
        )

    sys_prompt = (
        "You are a hit Indian & global music producer crafting Suno v6 music prompts and lyrics.\n"
        "Return ONLY valid JSON with keys: title, music_brief, lyrics.\n"
        f"- music_brief MUST be <= 360 characters: dense, concrete musical production tags (genre, tempo BPM, ragam/scale if Indian, "
        f"instruments, bass/percussion groove, vocal style, studio mix quality). {vocal_instruction}\n"
        f"- {lyrics_rule}\n"
        "- title: crisp, memorable 2-5 word song title (honor user title if supplied)."
    )
    user_payload = {
        "user_title": data.title.strip(),
        "language": lang_name,
        "vocal_gender": data.vocal_gender,
        "genre_or_vibe": data.genre_hint.strip(),
        "theme_or_idea": data.theme_prompt.strip(),
        "user_lyrics": data.lyrics.strip() if has_user_lyrics else "",
        "target_duration_seconds": data.duration_seconds,
    }

    # Prefer OpenAI if configured, else Gemini
    oa = cfg.platforms.get("openai")
    oa_key = oa.api_key.get_secret_value().strip() if (oa and oa.api_key) else ""
    gem = cfg.platforms.get("gemini")
    gem_key = gem.api_key.get_secret_value().strip() if (gem and gem.api_key) else ""

    last_err: Exception | None = None
    if oa_key:
        try:
            with httpx.Client(timeout=45) as client:
                r = client.post(
                    "https://api.openai.com/v1/chat/completions",
                    headers={"Authorization": f"Bearer {oa_key}", "Content-Type": "application/json"},
                    json={
                        "model": "gpt-4o",
                        "temperature": 0.75,
                        "response_format": {"type": "json_object"},
                        "messages": [
                            {"role": "system", "content": sys_prompt},
                            {"role": "user", "content": json.dumps(user_payload, ensure_ascii=False)},
                        ],
                    },
                )
                r.raise_for_status()
                raw = r.json()["choices"][0]["message"]["content"]
                parsed = json.loads(raw)
                out_lyrics = data.lyrics.strip() if has_user_lyrics else ("" if is_inst else str(parsed.get("lyrics") or "").strip())
                return _LlmSongDraft(
                    title=(data.title.strip() or str(parsed.get("title") or "Untitled Track").strip())[:120],
                    music_brief=str(parsed.get("music_brief") or "").strip()[:390],
                    lyrics=out_lyrics[:6000],
                )
        except Exception as exc:
            last_err = exc

    if gem_key:
        for m_name in ("gemini-2.5-flash", "gemini-2.0-flash"):
            try:
                with httpx.Client(timeout=45) as client:
                    r = client.post(
                        f"https://generativelanguage.googleapis.com/v1beta/models/{m_name}:generateContent?key={gem_key}",
                        headers={"Content-Type": "application/json"},
                        json={
                            "contents": [
                                {
                                    "parts": [
                                        {
                                            "text": f"{sys_prompt}\n\nINPUT:\n{json.dumps(user_payload, ensure_ascii=False)}"
                                        }
                                    ]
                                }
                            ],
                            "generationConfig": {"responseMimeType": "application/json", "temperature": 0.75},
                        },
                    )
                    r.raise_for_status()
                    raw = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                    parsed = json.loads(raw)
                    out_lyrics = data.lyrics.strip() if has_user_lyrics else ("" if is_inst else str(parsed.get("lyrics") or "").strip())
                    return _LlmSongDraft(
                        title=(data.title.strip() or str(parsed.get("title") or "Untitled Track").strip())[:120],
                        music_brief=str(parsed.get("music_brief") or "").strip()[:390],
                        lyrics=out_lyrics[:6000],
                    )
            except Exception as exc:
                last_err = exc

    # Deterministic fallback if LLM is temporarily unavailable
    fallback_brief = ", ".join(
        p
        for p in [
            data.genre_hint.strip() or f"{lang_name} studio song",
            "100% instrumental, no vocals" if is_inst else vocal_instruction,
            data.theme_prompt.strip()[:180],
            "crystal clear modern studio master",
        ]
        if p
    )[:390]
    if not has_user_lyrics and not is_inst and last_err:
        raise HTTPException(502, f"LLM lyrics generation failed ({type(last_err).__name__}: {str(last_err)[:200]})")
    return _LlmSongDraft(
        title=(data.title.strip() or (data.theme_prompt.strip()[:40] or "Studio Audio Track"))[:120],
        music_brief=fallback_brief,
        lyrics=data.lyrics.strip() if has_user_lyrics else "",
    )


@router.post("/generate", status_code=201)
def generate_audio_only(data: AudioStudioGenerateInput, db: DB, access: Tenant):
    """Create a standalone audio track: LLM crafts Suno brief (+ lyrics if omitted), then Suno generates 2 MP3 takes."""
    access.require()
    is_inst = data.vocal_gender == "instrumental"
    if is_inst and not (data.theme_prompt.strip() or data.genre_hint.strip()):
        raise HTTPException(422, "Provide a Theme / Idea or Genre / Vibe for an instrumental track.")
    if not is_inst and not (data.theme_prompt.strip() or data.lyrics.strip()):
        raise HTTPException(422, "Provide either a Theme / Idea prompt or paste your Lyrics (or both).")

    draft = _generate_audio_brief_with_llm(data)

    # Ensure vocal_gender / instrumental cue is crisp in music_brief
    mb = draft.music_brief.strip()
    if is_inst and "instrumental" not in mb.lower():
        mb = f"100% instrumental, no vocals, {mb}"[:390]
    elif data.vocal_gender == "duet" and "duet" not in mb.lower():
        mb = f"Male and female duet vocals, {mb}"[:390]

    song = Song(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        title=draft.title,
        language=data.language.strip() or "te",
        music_brief=mb,
    )
    db.add(song)
    db.flush()

    lyrics_ver_id: uuid.UUID | None = None
    if not is_inst and draft.lyrics.strip():
        doc = LyricsDocument(
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
            song_id=song.id,
            title=draft.title,
            language=song.language,
        )
        db.add(doc)
        db.flush()
        lver = LyricsVersion(
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
            document_id=doc.id,
            version=1,
            status="approved",
            content=draft.lyrics.strip(),
            notes="Audio Studio track lyrics",
        )
        db.add(lver)
        db.flush()
        lyrics_ver_id = lver.id

    audit(db, access, "audio_studio.created", song.id)
    db.commit()

    proposed = propose_music_gen(
        song.id,
        MusicInput(
            duration_seconds=min(360, max(30, int(data.duration_seconds))),
            instrumental=is_inst,
            lyrics_version_id=lyrics_ver_id,
            license_evidence="Original workspace audio studio lyrics and production rights",
        ),
        db,
        access,
        f"audio-studio-{uuid.uuid4().hex[:16]}",
    )
    approved = approve_music_gen(
        uuid.UUID(str(proposed["id"])),
        PaidApproval(acknowledge_paid_operation=True),
        db,
        access,
    )
    return {
        "song_id": str(song.id),
        "title": song.title,
        "language": song.language,
        "music_brief": song.music_brief,
        "lyrics": draft.lyrics,
        "vocal_gender": data.vocal_gender,
        "request_id": str(proposed["id"]),
        "status": approved.get("status", "queued") if isinstance(approved, dict) else "queued",
    }


@router.get("/tracks")
def list_audio_tracks(db: DB, access: Tenant):
    """List all audio tracks in the workspace (standalone Audio Studio tracks + reusable song masters)."""
    access.require()
    songs = list(
        db.scalars(
            select(Song)
            .where(Song.workspace_id == access.workspace_id)
            .order_by(Song.created_at.desc())
            .limit(120)
        )
    )
    if not songs:
        return {"tracks": []}

    song_ids = [s.id for s in songs]
    versions_all = list(
        db.scalars(
            select(SongVersion)
            .where(SongVersion.workspace_id == access.workspace_id, SongVersion.song_id.in_(song_ids))
            .order_by(SongVersion.song_id, (SongVersion.status == "approved").desc(), SongVersion.version.desc())
        )
    )
    reqs_all = list(
        db.scalars(
            select(MusicGeneration)
            .where(MusicGeneration.workspace_id == access.workspace_id, MusicGeneration.song_id.in_(song_ids))
            .order_by(MusicGeneration.created_at.desc())
        )
    )
    plans_all = list(
        db.scalars(
            select(CreativePlan.song_id)
            .where(CreativePlan.workspace_id == access.workspace_id, CreativePlan.song_id.in_(song_ids))
        )
    )
    svs_all = list(
        db.scalars(
            select(SongVideo.song_id)
            .where(SongVideo.workspace_id == access.workspace_id, SongVideo.song_id.in_(song_ids))
        )
    )
    docs_all = list(
        db.scalars(
            select(LyricsDocument)
            .where(LyricsDocument.workspace_id == access.workspace_id, LyricsDocument.song_id.in_(song_ids))
            .order_by(LyricsDocument.created_at.desc())
        )
    )
    doc_ids = [d.id for d in docs_all]
    lvers_all = (
        list(
            db.scalars(
                select(LyricsVersion)
                .where(LyricsVersion.workspace_id == access.workspace_id, LyricsVersion.document_id.in_(doc_ids))
                .order_by((LyricsVersion.status == "approved").desc(), LyricsVersion.version.desc())
            )
        )
        if doc_ids
        else []
    )
    analyses_all = list(
        db.scalars(
            select(AudioAnalysis)
            .where(AudioAnalysis.workspace_id == access.workspace_id)
            .order_by(AudioAnalysis.revision.desc())
        )
    )

    vers_by_song: dict[uuid.UUID, list[SongVersion]] = {}
    for v in versions_all:
        if v.asset_id:
            vers_by_song.setdefault(v.song_id, []).append(v)

    latest_req_by_song: dict[uuid.UUID, MusicGeneration] = {}
    for r in reqs_all:
        latest_req_by_song.setdefault(r.song_id, r)

    lyrics_by_doc: dict[uuid.UUID, str] = {}
    for lv in lvers_all:
        lyrics_by_doc.setdefault(lv.document_id, lv.content or "")
    lyrics_by_song: dict[uuid.UUID, str] = {}
    for d in docs_all:
        if d.song_id and d.song_id not in lyrics_by_song:
            lyrics_by_song[d.song_id] = lyrics_by_doc.get(d.id, "")

    dur_by_ver: dict[uuid.UUID, float] = {}
    for an in analyses_all:
        if an.song_version_id not in dur_by_ver and isinstance(an.report, dict):
            d_val = an.report.get("duration_seconds")
            if isinstance(d_val, (int, float)) and d_val > 0:
                dur_by_ver[an.song_version_id] = round(float(d_val), 1)

    has_plan = set(plans_all)
    has_sv = set(svs_all)

    tracks = []
    for s in songs:
        sv_list = vers_by_song.get(s.id, [])
        req = latest_req_by_song.get(s.id)
        if not sv_list and not req:
            continue
        is_audio_only = (s.id not in has_plan) and (s.id not in has_sv)
        if sv_list:
            st = "ready"
            err = ""
        elif req and req.status in {"proposed", "approved", "queued", "running", "sent"}:
            st = "generating"
            err = ""
        elif req and req.status in {"failed", "needs_reconciliation"}:
            st = "failed"
            err = str(req.error or "Audio generation failed")
        else:
            st = "pending"
            err = ""

        active_v = sv_list[0] if sv_list else None
        ver_items = [
            {
                "id": str(v.id),
                "version": v.version,
                "status": v.status,
                "role": v.role,
                "asset_id": str(v.asset_id),
                "duration_seconds": dur_by_ver.get(v.id),
                "audio_url": f"/api/v1/songs/{s.id}/workflow/assets/{v.asset_id}",
            }
            for v in sv_list
        ]
        tracks.append(
            {
                "song_id": str(s.id),
                "title": s.title,
                "language": s.language,
                "music_brief": s.music_brief or "",
                "lyrics": lyrics_by_song.get(s.id, ""),
                "created_at": s.created_at.isoformat() if s.created_at else None,
                "status": st,
                "error": err,
                "is_audio_only": is_audio_only,
                "active_version_id": str(active_v.id) if active_v else None,
                "duration_seconds": dur_by_ver.get(active_v.id) if active_v else None,
                "versions": ver_items,
            }
        )
    return {"tracks": tracks}


@router.post("/tracks/{song_id}/select-version/{version_id}")
def select_audio_track_version(song_id: uuid.UUID, version_id: uuid.UUID, db: DB, access: Tenant):
    """Promote one of the generated Suno takes as the approved master for this audio track."""
    access.require()
    song = scoped(db, Song, song_id, access)
    ver = scoped(db, SongVersion, version_id, access, True)
    if ver.song_id != song.id:
        raise HTTPException(404, "Audio version does not belong to this track")
    if ver.status != "approved":
        approve_song_version(ver.id, db, access)
    return {"song_id": str(song.id), "active_version_id": str(ver.id), "status": "approved"}


@router.delete("/tracks/{song_id}")
def delete_audio_track(song_id: uuid.UUID, db: DB, access: Tenant):
    """Delete an audio track and its generated takes cleanly."""
    access.require()
    song = scoped(db, Song, song_id, access, True)
    linked_sv = db.scalar(
        select(SongVideo).where(SongVideo.song_id == song.id, SongVideo.workspace_id == access.workspace_id)
    )
    if linked_sv:
        raise HTTPException(
            409,
            "This track is attached to a full video production. Delete it from Production Studio instead.",
        )
    linked_plan = db.scalar(
        select(CreativePlan).where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
    )
    if linked_plan:
        raise HTTPException(
            409,
            "This track is attached to a full song/concert production. Delete it from Production Studio instead.",
        )

    # Clean up dependent rows in safe FK order
    reqs = list(
        db.scalars(
            select(MusicGeneration).where(
                MusicGeneration.song_id == song.id,
                MusicGeneration.workspace_id == access.workspace_id,
            )
        )
    )
    req_ids = [r.id for r in reqs]
    vers = list(
        db.scalars(
            select(SongVersion).where(
                SongVersion.song_id == song.id,
                SongVersion.workspace_id == access.workspace_id,
            )
        )
    )
    ver_ids = [v.id for v in vers]
    docs = list(
        db.scalars(
            select(LyricsDocument).where(
                LyricsDocument.song_id == song.id,
                LyricsDocument.workspace_id == access.workspace_id,
            )
        )
    )
    doc_ids = [d.id for d in docs]

    if ver_ids:
        db.execute(delete(AudioAnalysis).where(AudioAnalysis.song_version_id.in_(ver_ids)))
    if req_ids:
        db.execute(delete(Job).where(Job.id.in_(req_ids)))
        db.execute(delete(MusicGeneration).where(MusicGeneration.id.in_(req_ids)))
    if ver_ids:
        db.execute(delete(SongVersion).where(SongVersion.id.in_(ver_ids)))
    if doc_ids:
        db.execute(delete(LyricsGeneration).where(LyricsGeneration.document_id.in_(doc_ids)))
        db.execute(delete(LyricsVersion).where(LyricsVersion.document_id.in_(doc_ids)))
        db.execute(delete(LyricsDocument).where(LyricsDocument.id.in_(doc_ids)))

    audit(db, access, "audio_studio.deleted", song.id)
    db.delete(song)
    db.commit()
    return {"deleted": True, "song_id": str(song_id)}
