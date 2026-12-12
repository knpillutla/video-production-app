"""Bounded low-resolution review rendering. This is not a final 4K export."""

import tempfile
import uuid
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.editing import Recipe
from musicstudio.media_jobs import materialize, save_asset
from musicstudio.media_processing import run
from musicstudio.models import Asset, EditVersion, Job, MediaClip
from musicstudio.music_jobs import TerminalJobError
from musicstudio.security import authorized_job


def atempo(speed):
    parts = []
    while speed < 0.5:
        parts.append("atempo=0.5")
        speed /= 0.5
    while speed > 2:
        parts.append("atempo=2")
        speed /= 2
    parts.append(f"atempo={speed:.8f}")
    return ",".join(parts)


def text_image(entry, path, w, h, canvas_height=None):
    # Render each script with its own Unicode font, including mixed-language titles.
    size = max(8, round(entry.font_size * (canvas_height or h) / 1080))
    default = ImageFont.truetype("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", size)
    fonts = {}

    def font_for(word):
        for low, high, name in [
            (0x0C00, 0x0C7F, "Telugu"),
            (0x0B80, 0x0BFF, "Tamil"),
            (0x0C80, 0x0CFF, "Kannada"),
            (0x0D00, 0x0D7F, "Malayalam"),
            (0x0900, 0x097F, "Devanagari"),
        ]:
            if any(low <= ord(c) <= high for c in word):
                if name not in fonts:
                    candidate = Path("/usr/share/fonts/truetype/noto") / f"NotoSans{name}-Regular.ttf"
                    fonts[name] = ImageFont.truetype(str(candidate), size) if candidate.is_file() else default
                return fonts[name]
        return default

    image = Image.new("RGBA", (w, h))
    draw = ImageDraw.Draw(image)
    lines = []
    line = []
    length = 0
    space = draw.textlength(" ", font=default)
    for paragraph in entry.text.splitlines() or [""]:
        for word in paragraph.split():
            font = font_for(word)
            width = draw.textlength(word, font=font)
            if line and length + space + width > w * 0.94:
                lines.append((line, length))
                line = []
                length = 0
            line.append((word, font, width))
            length += width + (space if len(line) > 1 else 0)
        lines.append((line, length))
        line = []
        length = 0
    line_height = size * 1.65
    y = max(size, (h - len(lines) * line_height) / 2 + size)
    for words, length in lines:
        x = max(0, (w - length) / 2)
        for word, font, width in words:
            draw.text((x, y), word, font=font, fill=entry.color, anchor="ls")
            x += width + space
        y += line_height
    image.save(path)


def render_recipe(recipe, clips, paths, root, start, duration, dimensions=None, final=False, runner=None):
    w, h = dimensions or ((640, 360) if recipe.aspect == "16:9" else (360, 640))
    duration = min(duration, recipe.duration_seconds - start)
    selected = [e for e in recipe.entries if e.start < start + duration and e.start + e.duration > start]
    if len(selected) > 24:
        raise ValueError("Select a shorter preview range (at most 24 intersecting entries)")
    args = [
        "ffmpeg",
        "-nostdin",
        "-hide_banner",
        "-loglevel",
        "error",
        "-filter_complex_threads",
        "1",
        "-threads",
        "2",
        "-f",
        "lavfi",
        "-i",
        f"color=c=black:s={w}x{h}:r={recipe.fps}:d={duration}",
        "-f",
        "lavfi",
        "-i",
        "anullsrc=r=48000:cl=stereo",
    ]
    filters = [f"[1:a]atrim=duration={duration}[silence]"]
    base = "0:v"
    audios = ["silence"]
    index = 2
    ordered = sorted(
        selected,
        key=lambda e: (
            next(i for i, t in enumerate(recipe.tracks) if t.id == e.track_id),
            e.start,
            str(e.id),
        ),
    )
    for entry in ordered:
        track = next(t for t in recipe.tracks if t.id == entry.track_id)
        if track.muted:
            continue
        begin = max(start, entry.start)
        end = min(start + duration, entry.start + entry.duration)
        relative = begin - start
        length = end - begin
        source_in = entry.source_in + (begin - entry.start) * entry.speed
        source_duration = length * entry.speed
        elapsed = begin - entry.start
        is_text = track.kind in {"text", "subtitle"}
        clip = clips.get(str(entry.clip_id)) if entry.clip_id else None
        ew = max(2, int(w * entry.width) // 2 * 2)
        eh = max(2, int(h * entry.height) // 2 * 2)
        if is_text:
            path = root / (str(entry.id) + ".png")
            text_image(entry, path, ew, eh, h)
            args += ["-loop", "1", "-t", str(source_duration), "-i", str(path)]
        elif clip.kind == "image":
            args += ["-loop", "1", "-t", str(source_duration), "-i", str(paths[str(clip.id)])]
        else:
            args += ["-ss", str(source_in), "-t", str(source_duration), "-i", str(paths[str(clip.id)])]
        current = index
        index += 1
        if track.kind != "audio":
            label = "v" + str(current)
            chain = f"[{current}:v]setpts=(PTS-STARTPTS)/{entry.speed}+{elapsed}/TB,fps={recipe.fps},scale={ew}:{eh}:flags={'lanczos' if final else 'bicubic'}:force_original_aspect_ratio=decrease,pad={ew}:{eh}:(ow-iw)/2:(oh-ih)/2:color=black@0,setsar=1,eq=brightness={entry.brightness}:contrast={entry.contrast}:saturation={entry.saturation},format=rgba,colorchannelmixer=aa={entry.opacity}"
            if entry.transition != "cut" and entry.transition_seconds:
                fade = entry.transition_seconds
                chain += f",fade=t=in:st=0:d={fade}:alpha=1,fade=t=out:st={max(0, entry.duration - fade)}:d={fade}:alpha=1"
            chain += f",setpts=PTS-STARTPTS+{relative}/TB[{label}]"
            filters.append(chain)
            target = "base" + str(current)
            filters.append(
                f"[{base}][{label}]overlay=x={int(entry.x * w)}:y={int(entry.y * h)}:enable='between(t,{relative},{relative + length})':eof_action=pass:shortest=0[{target}]"
            )
            base = target
        if clip and clip.details["report"].get("has_audio") and entry.gain_db > -60:
            label = "a" + str(current)
            chain = f"[{current}:a]asetpts=PTS-STARTPTS,{atempo(entry.speed)},aformat=sample_rates=48000:channel_layouts=stereo,volume={10 ** (entry.gain_db / 20):.8f},asetpts=PTS+{elapsed}/TB"
            if entry.transition != "cut" and entry.transition_seconds:
                fade = entry.transition_seconds
                chain += f",afade=t=in:st=0:d={fade},afade=t=out:st={max(0, entry.duration - fade)}:d={fade}"
            filters.append(chain + f",asetpts=PTS-STARTPTS,adelay={round(relative * 1000)}:all=1[{label}]")
            audios.append(label)
    filters.append(
        "".join("[" + a + "]" for a in audios)
        + f"amix=inputs={len(audios)}:normalize=0:duration=longest"
        + ("[audio]" if final else ",alimiter=limit=0.95[audio]")
    )
    output = root / ("segment.mov" if final else "review.mp4")
    args += [
        "-filter_complex",
        ";".join(filters),
        "-map",
        f"[{base}]" if base != "0:v" else "0:v",
        "-map",
        "[audio]",
        "-t",
        str(duration),
        "-r",
        str(recipe.fps),
        "-c:v",
        "libx264",
        "-threads",
        "2",
        "-preset",
        "veryfast",
        "-crf",
        "18" if final else "25",
        "-pix_fmt",
        "yuv420p",
        "-c:a",
        "pcm_f32le" if final else "aac",
        "-ar",
        "48000",
        "-b:a",
        "128k",
        "-movflags",
        "+faststart",
        "-y",
        str(output),
    ]
    if final:
        args = (
            args[:-1]
            + ["-color_primaries", "bt709", "-color_trc", "bt709", "-colorspace", "bt709"]
            + args[-1:]
        )
    (runner or run)(args, 1800 if final else 780)
    return output


def preview_job(identifier):
    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-review-") as directory:
        root = Path(directory)
        job = db.get(Job, identifier)
        edit = db.get(EditVersion, uuid.UUID(job.payload["edit_id"]))
        if not edit or edit.workspace_id != job.workspace_id or not authorized_job(db, job):
            raise TerminalJobError("Edit preview authorization failed")
        if db.get(Asset, identifier):
            return {
                "asset_id": str(identifier),
                "edit_id": str(edit.id),
                "start_seconds": job.payload["start_seconds"],
                "duration_seconds": min(
                    job.payload["duration_seconds"],
                    edit.content["duration_seconds"] - job.payload["start_seconds"],
                ),
                "final_export": False,
            }
        recipe = Recipe.model_validate(edit.content)
        clips = {}
        paths = {}
        active = [
            e
            for e in recipe.entries
            if e.start < job.payload["start_seconds"] + job.payload["duration_seconds"]
            and e.start + e.duration > job.payload["start_seconds"]
        ]
        if len(active) > 24:
            raise TerminalJobError("Review segments support at most 24 active entries")
        for e in active:
            if e.clip_id and str(e.clip_id) not in clips:
                clip = db.get(MediaClip, e.clip_id)
                if (
                    not clip
                    or clip.workspace_id != job.workspace_id
                    or clip.production_id != edit.production_id
                    or not clip.proxy_asset_id
                ):
                    raise TerminalJobError("Edit source is not available")
                clips[str(clip.id)] = clip
                paths[str(clip.id)] = materialize(
                    db, clip.proxy_asset_id, job.workspace_id, root, str(clip.id)
                )
        try:
            output = render_recipe(
                recipe, clips, paths, root, job.payload["start_seconds"], job.payload["duration_seconds"]
            )
        except ValueError as error:
            raise TerminalJobError(str(error)) from None
        if not authorized_job(db, job):
            raise TerminalJobError("Authorization revoked during review rendering")
        asset = save_asset(
            db,
            job,
            output,
            f"workspaces/{job.workspace_id}/reviews/{job.id}.mp4",
            job.id,
            "video/mp4",
            "timeline-review-proxy",
        )
        db.commit()
        return {
            "asset_id": str(asset.id),
            "edit_id": str(edit.id),
            "start_seconds": job.payload["start_seconds"],
            "duration_seconds": min(
                job.payload["duration_seconds"], recipe.duration_seconds - job.payload["start_seconds"]
            ),
            "resolution": "640x360" if recipe.aspect == "16:9" else "360x640",
            "final_export": False,
            "audio_processing": "Review mix only; source masters unchanged",
        }
