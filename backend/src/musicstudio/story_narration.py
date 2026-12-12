"""Free Microsoft Azure Neural TTS (via edge-tts) + meditative devotional BGM narration synthesizer."""

from __future__ import annotations

import asyncio
import re
import subprocess
import tempfile
import uuid
from pathlib import Path

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.models import Asset, CreativePlan, Job, LyricsVersion, Song, SongVersion
from musicstudio.music_jobs import TerminalJobError
from musicstudio.storage import checksum, storage


VOICE_MAP: dict[str, dict[str, str]] = {
    # Indian languages
    "te": {"male": "te-IN-MohanNeural", "female": "te-IN-ShrutiNeural"},
    "hi": {"male": "hi-IN-MadhurNeural", "female": "hi-IN-SwaraNeural"},
    "sa": {"male": "hi-IN-MadhurNeural", "female": "hi-IN-SwaraNeural"},
    "ta": {"male": "ta-IN-ValluvarNeural", "female": "ta-IN-PallaviNeural"},
    "kn": {"male": "kn-IN-GaganNeural", "female": "kn-IN-SapnaNeural"},
    "ml": {"male": "ml-IN-MidhunNeural", "female": "ml-IN-SobhanaNeural"},
    "mr": {"male": "mr-IN-ManoharNeural", "female": "mr-IN-AarohiNeural"},
    "bn": {"male": "bn-IN-BashkarNeural", "female": "bn-IN-TanishaaNeural"},
    "gu": {"male": "gu-IN-NiranjanNeural", "female": "gu-IN-DhwaniNeural"},
    "pa": {"male": "pa-IN-OjasNeural", "female": "pa-IN-VaaniNeural"},
    "ur": {"male": "ur-PK-AsadNeural", "female": "ur-PK-UzmaNeural"},
    "ne": {"male": "ne-NP-SagarNeural", "female": "ne-NP-HemkalaNeural"},
    "si": {"male": "si-LK-SameeraNeural", "female": "si-LK-ThiliniNeural"},
    # Global languages
    "en": {"male": "en-IN-PrabhatNeural", "female": "en-IN-NeerjaNeural"},
    "ar": {"male": "ar-SA-HamedNeural", "female": "ar-SA-ZariyahNeural"},
    "es": {"male": "es-MX-JorgeNeural", "female": "es-MX-DaliaNeural"},
    "fr": {"male": "fr-FR-HenriNeural", "female": "fr-FR-DeniseNeural"},
    "pt": {"male": "pt-BR-AntonioNeural", "female": "pt-BR-FranciscaNeural"},
    "de": {"male": "de-DE-ConradNeural", "female": "de-DE-KatjaNeural"},
    "it": {"male": "it-IT-DiegoNeural", "female": "it-IT-ElsaNeural"},
    "he": {"male": "he-IL-AvriNeural", "female": "he-IL-HilaNeural"},
    "tr": {"male": "tr-TR-AhmetNeural", "female": "tr-TR-EmelNeural"},
    "fa": {"male": "fa-IR-FaridNeural", "female": "fa-IR-DilaraNeural"},
    "id": {"male": "id-ID-ArdiNeural", "female": "id-ID-GadisNeural"},
    "ms": {"male": "ms-MY-OsmanNeural", "female": "ms-MY-YasminNeural"},
    "ja": {"male": "ja-JP-KeitaNeural", "female": "ja-JP-NanamiNeural"},
    "ko": {"male": "ko-KR-InJoonNeural", "female": "ko-KR-SunHiNeural"},
    "zh": {"male": "zh-CN-YunxiNeural", "female": "zh-CN-XiaoxiaoNeural"},
    "ru": {"male": "ru-RU-DmitryNeural", "female": "ru-RU-SvetlanaNeural"},
    "th": {"male": "th-TH-NiwatNeural", "female": "th-TH-PremwadeeNeural"},
    "vi": {"male": "vi-VN-NamMinhNeural", "female": "vi-VN-HoaiMyNeural"},
    "pl": {"male": "pl-PL-MarekNeural", "female": "pl-PL-ZofiaNeural"},
    "nl": {"male": "nl-NL-MaartenNeural", "female": "nl-NL-ColetteNeural"},
    "el": {"male": "el-GR-NestorasNeural", "female": "el-GR-AthinaNeural"},
    "sw": {"male": "sw-KE-RafikiNeural", "female": "sw-KE-ZuriNeural"},
}


def pick_neural_voice(language: str, gender: str = "male") -> str:
    code = (language or "en").split("-")[0].lower().strip()
    g = "female" if (gender or "").strip().lower() == "female" else "male"
    entry = VOICE_MAP.get(code) or VOICE_MAP["en"]
    return entry[g]


def _split_narration_chapters(raw_text: str) -> list[str]:
    """Split script into clean spoken chapters, stripping bracketed section headers."""
    lines = (raw_text or "").splitlines()
    chapters: list[str] = []
    buf: list[str] = []
    for ln in lines:
        s = ln.strip()
        if not s:
            if buf:
                chapters.append(" ".join(buf).strip())
                buf = []
            continue
        if re.fullmatch(r"\[[^\]]+\]", s):
            if buf:
                chapters.append(" ".join(buf).strip())
                buf = []
            continue
        # Remove inline bracket cues like [pause] or [soft flute]
        cleaned = re.sub(r"\[[^\]]+\]", "", s).strip()
        if cleaned:
            buf.append(cleaned)
    if buf:
        chapters.append(" ".join(buf).strip())
    return [c for c in chapters if c] or ["Om Shanti."]


def _probe_duration(path: Path, fallback: float = 0.0) -> float:
    try:
        out = subprocess.check_output(
            [
                "ffprobe",
                "-v",
                "error",
                "-show_entries",
                "format=duration",
                "-of",
                "default=noprint_wrappers=1:nokey=1",
                str(path),
            ],
            text=True,
            timeout=30,
        ).strip()
        val = float(out)
        if val > 0.1:
            return val
    except Exception:
        pass
    return fallback


async def _tts_chapter_async(text: str, voice: str, out_mp3: Path, rate: str = "-6%", pitch: str = "+0Hz") -> None:
    import edge_tts

    attempts = [
        (rate, pitch),
        ("-4%", "+0Hz"),
        ("+0%", "+0Hz"),
    ]
    last_err: Exception | None = None
    for idx_a, (r_try, p_try) in enumerate(attempts):
        try:
            comm = edge_tts.Communicate(text=text, voice=voice, rate=r_try, pitch=p_try)
            await asyncio.wait_for(comm.save(str(out_mp3)), timeout=45.0)
            if out_mp3.exists() and out_mp3.stat().st_size > 256:
                return
        except Exception as e:
            last_err = e
            await asyncio.sleep(0.8 * (idx_a + 1))
    if last_err:
        raise last_err
    raise RuntimeError(f"Edge-TTS produced empty audio for voice={voice}")


async def _tts_all_chapters_async(chapters: list[str], voice: str, work_dir: Path) -> list[Path]:
    sem = asyncio.Semaphore(4)
    paths = [work_dir / f"ch_{idx:02d}.mp3" for idx in range(len(chapters))]

    async def _one(idx: int, ch_text: str) -> None:
        async with sem:
            await _tts_chapter_async(ch_text, voice, paths[idx])

    await asyncio.gather(*(_one(i, txt) for i, txt in enumerate(chapters)))
    return paths


def synthesize_story_narration_mp3(
    narration_text: str,
    language: str,
    voice_gender: str,
    work_dir: Path,
    bgm_audio_path: Path | None = None,
) -> tuple[Path, list[dict]]:
    """Synthesize chapter-by-chapter Azure Neural TTS + auto-ducked BGM (real Suno instrumental score if present, else meditative drone)."""
    voice = pick_neural_voice(language, voice_gender)
    chapters = _split_narration_chapters(narration_text)
    wav_parts: list[Path] = []
    chapter_timings: list[dict] = []

    def _make_silence(sec: float, out_wav: Path) -> Path:
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-f", "lavfi", "-i", f"anullsrc=r=48000:cl=stereo",
                "-t", f"{sec:.3f}", "-c:a", "pcm_s16le", str(out_wav),
            ],
            check=True,
            capture_output=True,
            timeout=60,
        )
        return out_wav

    intro_sil = _make_silence(2.2, work_dir / "sil_intro.wav")
    gap_sil = _make_silence(1.8, work_dir / "sil_gap.wav")
    outro_sil = _make_silence(3.2, work_dir / "sil_outro.wav")

    wav_parts.append(intro_sil)
    cursor = 2.2

    raw_mp3_paths = asyncio.run(_tts_all_chapters_async(chapters, voice, work_dir))
    for idx, raw_mp3 in enumerate(raw_mp3_paths):
        ch_wav = work_dir / f"ch_{idx:02d}.wav"
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-i", str(raw_mp3),
                "-af", "aresample=48000,aformat=channel_layouts=stereo,highpass=f=75,acompressor=threshold=-20dB:ratio=2.5:attack=15:release=180",
                "-c:a", "pcm_s16le", str(ch_wav),
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
        dur = _probe_duration(ch_wav, 6.0)
        chapter_timings.append({"chapter": idx + 1, "start_seconds": round(cursor, 2), "duration_seconds": round(dur, 2)})
        wav_parts.append(ch_wav)
        cursor += dur
        if idx < len(chapters) - 1:
            wav_parts.append(gap_sil)
            cursor += 1.8

    wav_parts.append(outro_sil)
    cursor += 3.2

    concat_txt = work_dir / "voice_concat.txt"
    concat_txt.write_text("\n".join(f"file '{p.as_posix()}'" for p in wav_parts) + "\n", encoding="utf-8")
    voice_full = work_dir / "voice_full.wav"
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-f", "concat", "-safe", "0", "-i", str(concat_txt),
            "-c:a", "pcm_s16le", str(voice_full),
        ],
        check=True,
        capture_output=True,
        timeout=300,
    )
    total_dur = _probe_duration(voice_full, max(10.0, cursor))

    # Synthesize warm meditative 136.1 Hz Om tanpura + gentle 432 Hz singing-bowl chimes every ~18s
    drone_l = (
        "0.048*(sin(2*PI*136.10*t)+0.55*sin(2*PI*204.15*t)+0.35*sin(2*PI*272.20*t)+0.18*sin(2*PI*408.30*t))"
        "*(0.88+0.12*sin(2*PI*0.22*t))"
    )
    drone_r = (
        "0.048*(sin(2*PI*136.55*t)+0.55*sin(2*PI*204.60*t)+0.35*sin(2*PI*272.65*t)+0.18*sin(2*PI*408.75*t))"
        "*(0.88+0.12*cos(2*PI*0.22*t))"
    )
    bowl = (
        "0.055*exp(-1.1*mod(t,18.0))*min(1,mod(t,18.0)/0.08)"
        "*(sin(2*PI*432.0*mod(t,18.0))+0.32*sin(2*PI*864.0*mod(t,18.0)))"
    )
    bgm_wav = work_dir / "bgm.wav"
    fade_out_st = max(1.0, total_dur - 3.0)
    using_suno_bgm = bool(bgm_audio_path and bgm_audio_path.exists())
    if using_suno_bgm:
        # Loop/trim the real Suno epic instrumental score seamlessly under the narration!
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-stream_loop", "-1", "-i", str(bgm_audio_path),
                "-t", f"{total_dur:.3f}",
                "-af", f"afade=t=in:st=0:d=1.8,afade=t=out:st={fade_out_st:.3f}:d=3.0",
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(bgm_wav),
            ],
            check=True,
            capture_output=True,
            timeout=300,
        )
    else:
        bgm_expr = f"({drone_l})+({bowl})|({drone_r})+({bowl})"
        bgm_tile = work_dir / "bgm_tile.wav"
        tile_dur = min(18.0, max(6.0, total_dur))
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-f", "lavfi", "-i", f"aevalsrc='{bgm_expr}':s=48000:d={tile_dur:.3f}",
                "-af", "lowpass=f=1700,aecho=0.8:0.88:60|120:0.35|0.22",
                "-c:a", "pcm_s16le", str(bgm_tile),
            ],
            check=True,
            capture_output=True,
            timeout=120,
        )
        subprocess.run(
            [
                "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
                "-stream_loop", "-1", "-i", str(bgm_tile),
                "-t", f"{total_dur:.3f}",
                "-af", f"afade=t=in:st=0:d=2.0,afade=t=out:st={fade_out_st:.3f}:d=3.0",
                "-ar", "48000", "-ac", "2", "-c:a", "pcm_s16le", str(bgm_wav),
            ],
            check=True,
            capture_output=True,
            timeout=180,
        )

    # Mix narrator voice + auto-ducked BGM (sidechaincompress) into broadcast-ready 320k MP3
    final_mp3 = work_dir / "story_narration_master.mp3"
    bgm_vol = "0.62" if using_suno_bgm else "0.85"
    fc_mix = (
        "[0:a]asplit=2[v_main][v_sc];"
        "[1:a][v_sc]sidechaincompress=threshold=0.018:ratio=6:attack=35:release=500:makeup=1[bgm_duck];"
        "[v_main]volume=1.22[v_boost];"
        f"[bgm_duck]volume={bgm_vol}[bgm_lvl];"
        "[v_boost][bgm_lvl]amix=inputs=2:duration=first:dropout_transition=2,alimiter=limit=0.95[out]"
    )
    subprocess.run(
        [
            "ffmpeg", "-hide_banner", "-loglevel", "error", "-nostdin", "-y",
            "-i", str(voice_full),
            "-i", str(bgm_wav),
            "-filter_complex", fc_mix,
            "-map", "[out]",
            "-c:a", "libmp3lame", "-b:a", "320k", "-ar", "48000", "-ac", "2",
            str(final_mp3),
        ],
        check=True,
        capture_output=True,
        timeout=300,
    )
    return final_mp3, chapter_timings


def story_narration_job(identifier: uuid.UUID) -> dict:
    """Celery job: synthesize free Azure Neural TTS narration + meditative BGM and register as SongVersion master."""
    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-story-tts-") as directory:
        root = Path(directory)
        job = db.get(Job, identifier)
        if not job:
            raise TerminalJobError("Story narration job not found")
        payload = job.payload or {}
        song_id = uuid.UUID(str(payload["song_id"]))
        song = db.get(Song, song_id)
        if not song:
            raise TerminalJobError("Song not found")
        plan = db.scalar(
            select(CreativePlan)
            .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == song.workspace_id)
            .order_by(CreativePlan.created_at.desc())
        )
        narration_text = ""
        if plan and plan.lyrics_document_id:
            lv = db.scalar(
                select(LyricsVersion)
                .where(LyricsVersion.document_id == plan.lyrics_document_id, LyricsVersion.workspace_id == song.workspace_id)
                .order_by((LyricsVersion.status == "approved").desc(), LyricsVersion.version.desc())
            )
            if lv and isinstance(lv.content, dict):
                parts = [str(sec.get("text") or "").strip() for sec in (lv.content.get("sections") or []) if isinstance(sec, dict)]
                narration_text = "\n\n".join(p for p in parts if p)
        if not narration_text and plan and isinstance(plan.effective, dict):
            narration_text = str(plan.effective.get("song_lyrics") or "").strip()
        if not narration_text:
            raise TerminalJobError("No story narration script found; complete the Song stage first")

        sel = (plan.selection or {}) if plan and isinstance(plan.selection, dict) else {}
        voice_gender = str(payload.get("voice_gender") or sel.get("storytelling_voice_gender") or "male")
        # If a Suno instrumental BGM track already exists on this song, auto-duck it under the narrator!
        bgm_path: Path | None = None
        existing_bgm = db.scalar(
            select(SongVersion)
            .where(
                SongVersion.song_id == song.id,
                SongVersion.workspace_id == song.workspace_id,
                SongVersion.source != "story_narration_tts",
                SongVersion.asset_id.isnot(None),
                SongVersion.status.in_(["draft", "approved"]),
            )
            .order_by((SongVersion.status == "approved").desc(), SongVersion.version.desc())
        )
        if existing_bgm and existing_bgm.asset_id:
            bgm_asset = db.get(Asset, existing_bgm.asset_id)
            if bgm_asset and bgm_asset.logical_key:
                try:
                    raw_bgm = storage().get(bgm_asset.logical_key)
                    bgm_path = root / "suno_bgm.mp3"
                    bgm_path.write_bytes(raw_bgm)
                except Exception:
                    bgm_path = None
        mp3_path, chapters = synthesize_story_narration_mp3(
            narration_text=narration_text,
            language=song.language or "en",
            voice_gender=voice_gender,
            work_dir=root,
            bgm_audio_path=bgm_path,
        )
        mp3_bytes = mp3_path.read_bytes()
        next_ver = (
            db.scalar(
                select(func.coalesce(func.max(SongVersion.version), 0)).where(SongVersion.song_id == song.id)
            )
            or 0
        ) + 1
        sv = SongVersion(
            workspace_id=song.workspace_id,
            created_by_user_id=job.created_by_user_id,
            song_id=song.id,
            version=next_ver,
            role="master",
            source="story_narration_tts",
            filename="story-narration-tts.mp3",
            license_evidence=f"Generated via free Azure Neural TTS ({pick_neural_voice(song.language or 'en', voice_gender)}) + original meditative BGM",
            status="processing",
        )
        db.add(sv)
        db.flush()
        asset_id = uuid.uuid4()
        key = f"workspaces/{song.workspace_id}/songs/{song.id}/versions/{sv.id}/narration.mp3"
        digest = storage().put(key, mp3_bytes)
        asset = Asset(
            id=asset_id,
            workspace_id=song.workspace_id,
            created_by_user_id=job.created_by_user_id,
            logical_key=key,
            checksum=digest,
            size=len(mp3_bytes),
            media_type="audio/mpeg",
            source="story-narration-tts",
        )
        db.add(asset)
        db.flush()
        sv.asset_id = asset.id
        if plan is not None and chapters:
            plan.checkpoint = {**(plan.checkpoint or {}), "tts_chapter_timings": chapters}
        analyze_job = Job(
            workspace_id=song.workspace_id,
            created_by_user_id=job.created_by_user_id,
            idempotency_key=checksum(("story-tts-analyze:" + str(sv.id)).encode()),
            kind="audio_analyze",
            queue="generation",
            payload={"version_id": str(sv.id), "auto_approve": True},
        )
        db.add(analyze_job)
        db.commit()
        return {
            "version_id": str(sv.id),
            "asset_id": str(asset.id),
            "voice": pick_neural_voice(song.language or "en", voice_gender),
            "chapters": len(chapters),
        }
