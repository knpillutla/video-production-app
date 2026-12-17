"""High-CTR YouTube packaging (title, description, tags, pinned comment, thumbnail hooks) and 9:16 YouTube Shorts renderer."""

from __future__ import annotations

import json
import subprocess
import tempfile
import uuid
from datetime import datetime, timezone
from pathlib import Path

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.media_jobs import materialize, save_asset
from musicstudio.models import Asset, AudioAnalysis, CreativePlan, Job, LyricsVersion, Song, SongVideo
from musicstudio.providers import text_configuration
from musicstudio.storage import storage

LANG_NAMES = {"te": "Telugu", "ta": "Tamil", "hi": "Hindi", "en": "English"}


def find_peak_hook_start(analysis_report: dict, clip_duration: float, total_duration: float) -> float:
    """Find the highest-energy musical hook window of length `clip_duration` using AudioAnalysis waveform."""
    if total_duration <= clip_duration + 1.0:
        return 0.0
    waveform = [float(v) for v in (analysis_report.get("waveform") or [])]
    if not waveform or len(waveform) < 8:
        # Default to ~25% into the track (usually the first chorus / main mantra peak)
        return round(min(max(0.0, total_duration * 0.22), max(0.0, total_duration - clip_duration)), 2)
    n = len(waveform)
    win_bins = max(1, int(round((clip_duration / total_duration) * n)))
    if win_bins >= n:
        return 0.0
    # Avoid the very first 2 seconds (quiet intro) and very last 2 seconds (fade-out) when possible
    min_bin = min(n - win_bins, max(0, int((2.0 / total_duration) * n)))
    max_bin = max(min_bin, n - win_bins - max(0, int((2.0 / total_duration) * n)))
    best_idx = min_bin
    best_score = -1.0
    for i in range(min_bin, max_bin + 1):
        seg = waveform[i : i + win_bins]
        score = (sum(seg) / len(seg)) * 0.75 + max(seg) * 0.25
        if score > best_score:
            best_score = score
            best_idx = i
    start_sec = (best_idx / n) * total_duration
    return round(min(max(0.0, start_sec), max(0.0, total_duration - clip_duration)), 2)


def _trim_tags_budget(tags: list[str], max_chars: int = 470, max_count: int = 28) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    total = 0
    for raw in tags:
        t = str(raw or "").strip().lstrip("#")
        if not t or "<" in t or ">" in t:
            continue
        k = t.casefold()
        if k in seen:
            continue
        cost = len(t) + (2 if cleaned else 0)
        if total + cost > max_chars or len(cleaned) >= max_count:
            break
        seen.add(k)
        cleaned.append(t)
        total += cost
    return cleaned


def _fallback_package(ctx: dict) -> dict:
    pkg_lang = ctx.get("package_language") or "en"
    raw_title = ctx["title"]
    deity = ctx["deity_name"] or ""
    is_spiritual = ctx["is_spiritual"]
    ext_mins = ctx["extended_minutes"]
    reps = ctx["mantra_repetitions"]
    # When Pan-India English is selected, avoid non-ASCII native script in title/tags
    if pkg_lang == "en":
        title = raw_title if raw_title.isascii() else (f"{deity} Sacred Chant" if deity else "Divine Sacred Chant")
        lang_name = "Indian"
    else:
        title = raw_title
        lang_name = LANG_NAMES.get(ctx["language"], "Telugu")

    if is_spiritual:
        deity_label = deity or "Divine"
        dur_badge = f"{ext_mins} Min" if ext_mins else (f"{reps} Times" if reps else "4K Live Darshan")
        if pkg_lang == "en":
            primary = f"{deity_label} Powerful Morning Mantra | {title} | Live Temple Darshan 4K"[:100]
            candidates = [
                primary,
                f"Listen Daily for Peace & Miracles | {deity_label} Sacred Chant | {dur_badge} 4K"[:100],
                f"{deity_label} Live Temple Darshan 4K | {title} | Morning Prayer & Healing"[:100],
                f"Powerful {deity_label} Bhakti Mantra ({dur_badge}) | Positive Energy & Protection 4K"[:100],
                f"{title} | {deity_label} Divine Aarti & Peaceful Meditation | 4K Ultra HD"[:100],
            ]
            hashtags = [
                f"#{deity_label.replace(' ', '')}" if deity else "#Devotional",
                "#IndianDevotional",
                "#BhaktiSong",
                "#LiveDarshan",
                "#MorningPrayer",
                "#4KDevotional",
                "#PeacefulMantra",
            ]
            tags = _trim_tags_budget(
                [
                    f"{deity_label} song",
                    f"{deity_label} mantra",
                    f"{deity_label} morning prayer",
                    f"{deity_label} live darshan 4k",
                    f"{deity_label} bhakti song",
                    f"{deity_label} aarti",
                    "indian devotional songs",
                    "hindi devotional songs",
                    "telugu devotional songs",
                    "tamil devotional songs",
                    "kannada devotional songs",
                    "marathi bhakti songs",
                    "malayalam devotional songs",
                    "gujarati bhakti songs",
                    "morning devotional songs",
                    "powerful mantra for peace",
                    "peaceful meditation music 4k",
                    "spiritual worship music",
                    "temple darshan 4k",
                    "positive energy mantra",
                    "bhakti songs india",
                    "healing devotional music",
                ]
            )
        else:
            primary = f"{title} | {deity_label} Powerful {lang_name} Devotional Song | {dur_badge} 4K"[:100]
            candidates = [
                primary,
                f"{title} — {deity_label} Morning Prayer & Live Temple Darshan (4K Ultra HD)"[:100],
                f"Listen Daily for Peace & Blessings | {title} | {deity_label} {lang_name} Bhakti"[:100],
                f"{deity_label} Divine Chant | {title} | {dur_badge} Peaceful Meditation 4K"[:100],
                f"{title} ({lang_name}) | {deity_label} Sacred Mantra & Aarti | 4K"[:100],
            ]
            hashtags = [
                f"#{deity_label.replace(' ', '')}" if deity else "#Devotional",
                f"#{lang_name}Devotional",
                "#BhaktiSong",
                "#LiveDarshan",
                "#MorningPrayer",
                "#4KDevotional",
                "#PeacefulMantra",
            ]
            tags = _trim_tags_budget(
                [
                    title,
                    f"{deity_label} song",
                    f"{deity_label} {lang_name} song",
                    f"{deity_label} morning prayer",
                    f"{deity_label} live darshan 4k",
                    f"{deity_label} mantra",
                    f"{lang_name} devotional songs",
                    f"{lang_name} bhakti songs",
                    "morning devotional songs",
                    "peaceful meditation music 4k",
                    "spiritual worship music",
                    "temple darshan 4k",
                    "positive energy mantra",
                    f"{lang_name} song",
                    f"{lang_name} music video",
                ]
            )
        pinned_comment = (
            f"🙏 Comment 'Om {deity_label} Namah' or your prayer below to receive divine blessings today. "
            f"Listen with headphones during morning or evening prayer for deep peace & positive energy. ✨"
        )
        thumb_concepts = [
            f"LIVE DARSHAN 4K" if not ext_mins else f"{ext_mins} MIN NON-STOP",
            "MORNING BLESSINGS",
            f"{deity_label.upper()} GRACE"[:26],
        ]
        _sh_base = f"🙏 {title} | {deity_label} 4K Darshan"[:71].rstrip(" |-")
        shorts_title = f"{_sh_base} #Shorts"
        shorts_desc = (
            f"Experience serene live temple darshan with {title}. ✨\n"
            f"Watch the full 4K devotional video on our channel for complete peace & blessings.\n\n"
            f"#Shorts {' '.join(hashtags[:5])}"
        )
    else:
        primary = f"{title} (Official 4K Music Video) | Latest {lang_name} Song"[:100]
        candidates = [
            primary,
            f"{title} | Official 4K Cinematic Music Video | {lang_name} Original"[:100],
            f"{title} — Full Song 4K | {lang_name} Music Video"[:100],
            f"Feel the Vibe: {title} | {lang_name} 4K Music Video"[:100],
            f"{title} | New {lang_name} Song 4K Ultra HD"[:100],
        ]
        hashtags = [f"#{lang_name}Song", "#OfficialMusicVideo", "#4KMusicVideo", "#NewSong", "#OriginalMusic"]
        tags = _trim_tags_budget(
            [
                title,
                f"{lang_name} song",
                f"{lang_name} music video",
                f"new {lang_name} song",
                "official music video 4k",
                "cinematic music video",
                "soulful song",
                f"{lang_name} music song",
            ]
        )
        pinned_comment = f"🎵 Which scene in '{title}' was your favorite? Drop the timestamp below! ❤️"
        thumb_concepts = ["OFFICIAL 4K VIDEO", "OUT NOW", title[:22]]
        shorts_title = f"🔥 {title} — Best Hook Clip (4K) #Shorts"[:80]
        shorts_desc = f"Listen to the hook of {title}! Full 4K official music video is live on our channel.\n\n#Shorts {' '.join(hashtags[:4])}"

    lyrics_excerpt = (ctx.get("lyrics") or "").strip()
    if len(lyrics_excerpt) > 650:
        lyrics_excerpt = lyrics_excerpt[:650].rsplit("\n", 1)[0] + "\n..."

    desc_lines = [
        f"✨ Experience {title} in breathtaking 4K Ultra HD."
        + (f" Immerse yourself in serene live temple darshan of {deity}." if deity else ""),
        (
            "🎧 Ideal for morning prayer, meditation, stress relief, and peaceful home atmosphere."
            if is_spiritual
            else "🎧 Turn up the volume and watch in 4K for the full cinematic experience."
        ),
        "",
        "⏱️ Chapters:",
        "00:00 Sacred Opening & Invocation" if is_spiritual else "00:00 Intro",
        "00:30 Main Chorus & Visual Journey",
    ]
    if ext_mins:
        desc_lines.append(f"01:30 Seamless {ext_mins}-Minute Continuous Meditation Flow")
    if lyrics_excerpt:
        desc_lines.extend(["", "📜 Lyrics / Chant:", lyrics_excerpt])
    desc_lines.extend(
        [
            "",
            "🔔 Subscribe and tap the bell icon for more 4K productions.",
            " ".join(hashtags),
        ]
    )
    return {
        "primary_title": primary,
        "title_candidates": candidates,
        "description": "\n".join(desc_lines)[:4900],
        "tags": tags,
        "hashtags": hashtags,
        "pinned_comment": pinned_comment,
        "thumbnail_concepts": thumb_concepts,
        "shorts_title": shorts_title,
        "shorts_description": shorts_desc,
        "shorts_tags": _trim_tags_budget(["shorts", "youtube shorts", *tags[:12]], max_chars=300, max_count=15),
    }


def generate_youtube_package(db: Session, song: Song, row: SongVideo, plan_selection: dict | None = None, package_language: str = "en", channel_name: str = "") -> dict:
    """Generate a high-CTR, high-retention YouTube packaging bundle and save it on SongVideo.checkpoint."""
    opts = dict((row.payload or {}).get("options") or {})
    sel = dict(plan_selection or {})
    theme = str(opts.get("theme") or sel.get("theme") or "")
    mood = str(opts.get("mood") or sel.get("mood") or "")
    deity = str(opts.get("deity_name") or sel.get("deity_name") or "").strip()
    is_spiritual = (
        theme in {"spiritual_devotional", "spiritual_mantra"}
        or mood == "devotional"
        or bool(deity)
    )
    lang = str(opts.get("language") or sel.get("language") or song.language or "te")
    if lang not in LANG_NAMES:
        lang = "te"

    lyrics_text = ""
    doc_id = getattr(song, "lyrics_document_id", None)
    if not doc_id:
        plan_row = db.scalar(
            select(CreativePlan)
            .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == song.workspace_id)
            .order_by(CreativePlan.created_at.desc())
        )
        if plan_row:
            doc_id = plan_row.lyrics_document_id
            if isinstance(plan_row.effective, dict):
                lyrics_text = str(plan_row.effective.get("song_lyrics") or "")
    if doc_id:
        lv = db.scalar(
            select(LyricsVersion)
            .where(LyricsVersion.document_id == doc_id, LyricsVersion.workspace_id == song.workspace_id)
            .order_by(LyricsVersion.version.desc())
        )
        if lv and isinstance(lv.content, dict):
            secs = lv.content.get("sections") or []
            if isinstance(secs, list) and secs:
                lyrics_text = "\n".join(str(s.get("text") or "") for s in secs if isinstance(s, dict) and s.get("text"))
            else:
                lyrics_text = str(lv.content.get("text") or lv.content.get("lyrics") or lyrics_text)

    analysis = db.scalar(
        select(AudioAnalysis)
        .where(AudioAnalysis.song_version_id == row.song_version_id)
        .order_by(AudioAnalysis.revision.desc())
    )
    report = (analysis.report or {}) if analysis else {}
    duration_sec = float(report.get("duration_seconds") or 0.0)
    ext_meta = (row.checkpoint or {}).get("extended_broadcast") or {}
    ext_mins = int(ext_meta.get("target_minutes") or 0) if ext_meta.get("asset_id") else 0
    reps = int(opts.get("mantra_repetitions") or sel.get("mantra_repetitions") or 0)

    _plan_cp = (plan.checkpoint or {}) if (plan and isinstance(plan.checkpoint, dict)) else {}
    _plan_eff = (plan.effective or {}) if (plan and isinstance(plan.effective, dict)) else {}
    _disc_b = _plan_cp.get("discovery_brief") if isinstance(_plan_cp.get("discovery_brief"), dict) else {}
    _cp_shots = _plan_eff.get("choreography_plan") if isinstance(_plan_eff.get("choreography_plan"), list) else []
    _shot1 = _cp_shots[0] if _cp_shots and isinstance(_cp_shots[0], dict) else {}
    ctx = {
        "title": song.title,
        "language": lang,
        "language_name": LANG_NAMES[lang],
        "package_language": package_language,
        "channel_name": channel_name.strip(),
        "production_format": str(opts.get("production_format") or sel.get("production_format") or ""),
        "culture": str(sel.get("culture") or sel.get("country") or ""),
        "theme": theme,
        "mood": mood,
        "deity_name": deity,
        "is_spiritual": is_spiritual,
        "mantra_repetitions": reps,
        "duration_seconds": round(duration_sec, 1),
        "extended_minutes": ext_mins,
        "opening_hook": str(_disc_b.get("opening_hook") or "")[:300],
        "untold_detail": str(_disc_b.get("untold_detail") or "")[:300],
        "core_moral_or_takeaway": str(_disc_b.get("core_moral_or_takeaway") or "")[:240],
        "story_summary": str(_plan_eff.get("story_summary") or "")[:900],
        "shot_1_opening": str(_shot1.get("dialogue_line") or _shot1.get("choreography") or _shot1.get("image_prompt") or "")[:280],
        "lyrics": lyrics_text[:1500],
    }

    pkg = None
    try:
        role, platform_obj, _, _ = text_configuration()
        api_key = (
            platform_obj.api_key.get_secret_value()
            if hasattr(platform_obj, "api_key") and getattr(platform_obj, "api_key", None)
            else (platform_obj if isinstance(platform_obj, str) else "")
        )
        if role.platform == "openai" and api_key:
            lang_rule = (
                "LANGUAGE RULE: Output 100% CLEAN ENGLISH ONLY for a PAN-INDIA & GLOBAL YouTube audience! "
                "Transliterate any native-script song title into clear English (e.g. 'Sai Nadajyothi') — DO NOT include "
                "Telugu/Tamil/Hindi script characters anywhere in primary_title, title_candidates, description, tags, "
                "hashtags, pinned_comment, or shorts metadata, and DO NOT restrict spiritual/devotional titles to a single "
                "regional language (make them appeal to devotees across all of India & worldwide). "
                "In the tags array (keeping within 470 chars total), INCLUDE English search tags covering major Indian "
                "languages so devotees across India discover it (e.g. hindi devotional, telugu devotional, tamil devotional, "
                "kannada devotional, marathi bhakti, malayalam devotional, gujarati bhakti, indian devotional songs). "
                if package_language == "en"
                else "LANGUAGE RULE: Blend the song's native script title with high-search English & regional keywords. "
            )
            system_prompt = (
                "You are a top YouTube Growth & CTR Packaging Strategist specializing in 4K short films, web series, documentaries, "
                "historical/cultural deep-dives, and cinematic devotional/music channels. " + lang_rule + "Return ONLY valid JSON with keys: "
                "primary_title (string, <=70 chars ideal / <=95 max: UNAMBIGUOUS, high-CTR title aligned with `opening_hook` & `story_summary` — always include the specific landmark/city/country qualifier if a name could be confused with another famous place, use active visceral verbs, emotional intrigue, or a curiosity gap, and NEVER use flat/passive words like 'Removed', 'Overview', or 'Analysis'), "
                "title_candidates (array of 5 distinct unambiguous high-CTR title strings <=95 chars), "
                "description (string, 900-2200 chars: 2-line above-the-fold emotional hook matching `opening_hook` & `shot_1_opening`, timestamps starting 00:00, "
                "brief story/cultural/musical context, English translation/meaning of the chant if spiritual, call-to-action, and 6-8 hashtags at bottom), "
                "tags (array of 20-26 high-search YouTube tags; no # symbols), "
                "hashtags (array of 6-8 #Hashtags), "
                "pinned_comment (string, warm engagement/retention comment to pin under the video), "
                "thumbnail_concepts (array of 3 short 2-4 word high-contrast thumbnail text overlay ideas tightly aligned with `opening_hook` and `primary_title` so Thumbnail + Title + Shot 1 form one irresistible curiosity magnet), "
                "shorts_title (string, <=75 chars, high-CTR vertical YouTube Short title ending with #Shorts), "
                "shorts_description (string, 2-3 punchy lines pointing viewers to the full 4K video + #Shorts hashtags), "
                "shorts_tags (array of 12-15 YouTube Shorts tags). "
                "Never use angle brackets < or >. Maximize authentic curiosity, cultural appeal, search discovery, and watch-time retention."
            )
            resp = httpx.post(
                "https://api.openai.com/v1/chat/completions",
                headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
                json={
                    "model": "gpt-4o-mini",
                    "response_format": {"type": "json_object"},
                    "messages": [
                        {"role": "system", "content": system_prompt},
                        {"role": "user", "content": json.dumps(ctx, ensure_ascii=False)},
                    ],
                    "temperature": 0.7,
                },
                timeout=45,
            )
            resp.raise_for_status()
            parsed = json.loads(resp.json()["choices"][0]["message"]["content"])
            if isinstance(parsed, dict) and parsed.get("primary_title") and parsed.get("description"):
                pkg = {
                    "primary_title": str(parsed["primary_title"])[:100].replace("<", "").replace(">", ""),
                    "title_candidates": [
                        str(t)[:100].replace("<", "").replace(">", "")
                        for t in (parsed.get("title_candidates") or [parsed["primary_title"]])[:5]
                        if str(t).strip()
                    ],
                    "description": str(parsed["description"])[:4900].replace("<", "").replace(">", ""),
                    "tags": _trim_tags_budget(parsed.get("tags") or []),
                    "hashtags": [str(h).strip() for h in (parsed.get("hashtags") or [])[:8] if str(h).strip()],
                    "pinned_comment": str(parsed.get("pinned_comment") or "")[:600],
                    "thumbnail_concepts": [str(c).strip() for c in (parsed.get("thumbnail_concepts") or [])[:4] if str(c).strip()],
                    "shorts_title": str(parsed.get("shorts_title") or "")[:80].replace("<", "").replace(">", ""),
                    "shorts_description": str(parsed.get("shorts_description") or "")[:1000].replace("<", "").replace(">", ""),
                    "shorts_tags": _trim_tags_budget(parsed.get("shorts_tags") or [], max_chars=300, max_count=15),
                }
    except Exception:
        pkg = None

    if not pkg:
        pkg = _fallback_package(ctx)

    best_start = find_peak_hook_start(report, 28.0, duration_sec or 60.0)
    pkg["best_hook_start_seconds"] = best_start
    pkg["generated_at"] = datetime.now(timezone.utc).isoformat()
    pkg["song_video_id"] = str(row.id)
    pkg["package_language"] = package_language
    if channel_name.strip():
        pkg["channel_name"] = channel_name.strip()

    row.checkpoint = {
        **(row.checkpoint or {}),
        "youtube_package": pkg,
    }
    db.commit()
    return pkg


def render_youtube_short_sync(
    db: Session,
    row: SongVideo,
    job: Job,
    duration_seconds: int = 28,
) -> Asset:
    """Render a crisp 1080x1920 (9:16) high-retention vertical YouTube Short from the 4K master MP4."""
    if not row.video_asset_id:
        raise ValueError("Assemble 4K master video must finish before creating a YouTube Short")

    analysis = db.scalar(
        select(AudioAnalysis)
        .where(AudioAnalysis.song_version_id == row.song_version_id)
        .order_by(AudioAnalysis.revision.desc())
    )
    report = (analysis.report or {}) if analysis else {}

    with tempfile.TemporaryDirectory(prefix="musicstudio-short-") as tmp:
        root = Path(tmp)
        src_mp4 = materialize(db, row.video_asset_id, row.workspace_id, root, "master-4k")

        # Probe exact source duration
        probe = json.loads(
            subprocess.check_output(
                [
                    "ffprobe",
                    "-v",
                    "error",
                    "-show_entries",
                    "format=duration",
                    "-of",
                    "json",
                    str(src_mp4),
                ],
                timeout=30,
            ).decode()
        )
        src_dur = float((probe.get("format") or {}).get("duration") or report.get("duration_seconds") or 30.0)
        clip_dur = min(float(duration_seconds), max(5.0, src_dur))
        start_sec = find_peak_hook_start(report, clip_dur, src_dur)

        fade_out_start = max(0.5, clip_dur - 1.0)
        vf = (
            f"crop=ih*9/16:ih:(iw-ih*9/16)/2:0,"
            f"scale=1080:1920:flags=lanczos,"
            f"fade=t=in:st=0:d=0.4,"
            f"fade=t=out:st={fade_out_start:.3f}:d=1.0,"
            f"format=yuv420p"
        )
        af = (
            f"afade=t=in:st=0:d=0.4,"
            f"afade=t=out:st={fade_out_start:.3f}:d=1.0"
        )
        out_mp4 = root / f"youtube-short-{int(clip_dur)}s.mp4"
        cmd = [
            "ffmpeg",
            "-y",
            "-ss",
            f"{start_sec:.3f}",
            "-i",
            str(src_mp4),
            "-t",
            f"{clip_dur:.3f}",
            "-vf",
            vf,
            "-af",
            af,
            "-c:v",
            "libx264",
            "-crf",
            "17",
            "-preset",
            "fast",
            "-r",
            "24",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            "-movflags",
            "+faststart",
            str(out_mp4),
        ]
        completed = subprocess.run(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=600, check=False)
        if completed.returncode != 0 or not out_mp4.exists():
            raise RuntimeError(f"FFmpeg YouTube Short render failed: {completed.stderr.decode(errors='replace')[-400:]}")

        short_asset_id = uuid.uuid4()
        logical = f"workspaces/{row.workspace_id}/song-videos/{row.id}/youtube-short-{int(clip_dur)}s-{short_asset_id.hex[:8]}.mp4"
        asset = save_asset(
            db,
            job,
            out_mp4,
            logical,
            short_asset_id,
            "video/mp4",
            "youtube-short",
        )
        prev_short = dict((row.checkpoint or {}).get("youtube_short") or {})
        row.checkpoint = {
            **(row.checkpoint or {}),
            "youtube_short": {
                **prev_short,
                "status": "ready",
                "asset_id": str(asset.id),
                "duration_seconds": int(round(clip_dur)),
                "start_seconds": round(start_sec, 2),
                "finished_at": datetime.now(timezone.utc).isoformat(),
                "error": None,
            },
        }
        db.commit()
        return asset


def youtube_short_job(job_id: uuid.UUID, attempt: int = 1):
    """Celery worker entry point for rendering a 9:16 vertical YouTube Short."""
    with Session(engine()) as db:
        job = db.get(Job, job_id)
        if not job or job.status != "running":
            return {"skipped": True}
        sv_id = uuid.UUID(str((job.payload or {}).get("song_video_id")))
        duration_seconds = int((job.payload or {}).get("duration_seconds") or 28)
        row = db.get(SongVideo, sv_id)
        if not row:
            raise ValueError("SongVideo not found")
        try:
            asset = render_youtube_short_sync(db, row, job, duration_seconds=duration_seconds)
            return {"asset_id": str(asset.id), "duration_seconds": duration_seconds}
        except Exception as exc:
            prev = dict((row.checkpoint or {}).get("youtube_short") or {})
            row.checkpoint = {
                **(row.checkpoint or {}),
                "youtube_short": {
                    **prev,
                    "status": "failed",
                    "error": str(exc)[:500],
                    "finished_at": datetime.now(timezone.utc).isoformat(),
                },
            }
            db.commit()
            raise
def youtube_workflow_upload_job(job_id: uuid.UUID, attempt: int = 1):
    """Celery worker job: resumable upload of Long (4K Master / Broadcast) or 9:16 Short directly to a connected YouTubeChannel."""
    from musicstudio import youtube_client as yt
    from musicstudio.models import YouTubeChannel

    with Session(engine()) as db:
        job = db.get(Job, job_id)
        if not job or job.status != "running":
            return {"skipped": True}
        payload = job.payload or {}
        sv_id = uuid.UUID(str(payload["song_video_id"]))
        ch_id = uuid.UUID(str(payload["channel_id"]))
        video_kind = str(payload.get("video_kind") or "long")
        privacy = str(payload.get("privacy") or "private")
        upload_key = str(payload.get("upload_key") or f"{video_kind}:{ch_id}")

        row = db.get(SongVideo, sv_id)
        channel = db.get(YouTubeChannel, ch_id)
        if not row or not channel or channel.status == "disconnected":
            raise ValueError("Connected YouTube channel or video production not found")

        cp = dict(row.checkpoint or {})
        pkg = cp.get("youtube_package") or {}
        _is_native_short = str(cp.get("delivery_format") or "").strip().lower() == "short" or bool(
            (cp.get("youtube_short") or {}).get("is_native_short")
        )
        if _is_native_short and video_kind == "long":
            video_kind = "short"
        if video_kind == "short":
            sh = cp.get("youtube_short") or {}
            asset_id_str = sh.get("asset_id") or (str(row.video_asset_id) if (_is_native_short and row.video_asset_id) else None)
            _raw_sh_title = str(pkg.get("shorts_title") or pkg.get("primary_title") or row.title or "").strip()
            if "#shorts" not in _raw_sh_title.lower():
                _raw_sh_title = f"{_raw_sh_title[:92].rstrip()} #Shorts"
            title = _raw_sh_title[:100]
            _raw_sh_desc = str(pkg.get("shorts_description") or pkg.get("description") or row.title or "").strip()
            if "#shorts" not in _raw_sh_desc.lower():
                _raw_sh_desc = f"{_raw_sh_desc}\n\n#Shorts"
            description = _raw_sh_desc[:4900]
            tags = list(pkg.get("shorts_tags") or pkg.get("tags") or ["Shorts", "YouTubeShorts"])[:25]
        elif video_kind == "broadcast":
            ext = cp.get("extended_broadcast") or {}
            asset_id_str = ext.get("asset_id")
            title = (pkg.get("primary_title") or row.title)[:100]
            description = (pkg.get("description") or row.title)[:4900]
            tags = list(pkg.get("tags") or [])[:28]
        elif video_kind.startswith("lang_"):
            lang_code = video_kind[5:].strip().lower()
            ed = (cp.get("language_editions") or {}).get(lang_code) or {}
            asset_id_str = ed.get("asset_id")
            title = (ed.get("youtube_title") or pkg.get("primary_title") or row.title)[:100]
            description = (ed.get("youtube_description") or pkg.get("description") or row.title)[:4900]
            tags = list(pkg.get("tags") or [])[:28]
        else:
            asset_id_str = str(row.video_asset_id) if row.video_asset_id else None
            title = (pkg.get("primary_title") or row.title)[:100]
            description = (pkg.get("description") or row.title)[:4900]
            tags = list(pkg.get("tags") or [])[:28]

        if not asset_id_str:
            raise ValueError(f"No rendered MP4 found for video_kind={video_kind}")

        asset = db.get(Asset, uuid.UUID(str(asset_id_str)))
        if not asset:
            raise ValueError("Video asset record not found")

        def _update_upload_state(**fields):
            cur_cp = dict(row.checkpoint or {})
            ups = dict(cur_cp.get("youtube_uploads") or {})
            entry = dict(ups.get(upload_key) or {})
            entry.update(fields)
            ups[upload_key] = entry
            cur_cp["youtube_uploads"] = ups
            row.checkpoint = cur_cp
            db.commit()

        try:
            file_path = storage().path(asset.logical_key)
            if not file_path.exists():
                raise ValueError(f"Video file missing on disk: {asset.logical_key}")
            size = file_path.stat().st_size
            token = yt.access_token(db, channel)

            body = {
                "snippet": {
                    "title": title,
                    "description": description,
                    "tags": tags,
                    "categoryId": "10",
                },
                "status": {
                    "privacyStatus": privacy,
                    "selfDeclaredMadeForKids": False,
                    "containsSyntheticMedia": True,
                },
            }
            _update_upload_state(status="uploading", progress_pct=1, error=None)
            session_url = yt.upload_start(token, body, size)

            chunk_size = 16 * 1024 * 1024  # 16 MB chunks
            offset = 0
            remote_video_id = None
            with file_path.open("rb") as fh:
                while offset < size:
                    fh.seek(offset)
                    chunk = fh.read(chunk_size)
                    if not chunk:
                        break
                    res = yt.upload_put(token, session_url, size, chunk, offset=offset)
                    if res.get("video_id"):
                        remote_video_id = str(res["video_id"])
                        break
                    offset = int(res.get("offset", offset + len(chunk)))
                    pct = min(99, max(1, int((offset / max(1, size)) * 100)))
                    _update_upload_state(status="uploading", progress_pct=pct)

            if not remote_video_id:
                raise ValueError("YouTube upload finished without returning a video ID")

            yt_url = (
                f"https://www.youtube.com/shorts/{remote_video_id}"
                if video_kind == "short"
                else f"https://www.youtube.com/watch?v={remote_video_id}"
            )
            _update_upload_state(
                status="published",
                progress_pct=100,
                youtube_id=remote_video_id,
                youtube_url=yt_url,
                finished_at=datetime.now(timezone.utc).isoformat(),
                error=None,
            )
            return {"youtube_id": remote_video_id, "youtube_url": yt_url, "channel": channel.title}
        except Exception as exc:
            _update_upload_state(
                status="failed",
                error=str(exc)[:500],
                finished_at=datetime.now(timezone.utc).isoformat(),
            )
            raise
