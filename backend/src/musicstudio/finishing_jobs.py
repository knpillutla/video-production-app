"""Checkpointed original-source rendering, mastering and final quality gates."""

import json
import shutil
import subprocess
import tempfile
import time
import uuid
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.edit_preview import render_recipe
from musicstudio.editing import Recipe
from musicstudio.finishing_contracts import FinishSettings, dimensions, windows
from musicstudio.finishing_qc import loudness, probe, quality
from musicstudio.media_jobs import materialize, save_asset
from musicstudio.models import Asset, EditVersion, FinalExport, Job, MediaClip
from musicstudio.music_generation_jobs import JobPending
from musicstudio.music_jobs import TerminalJobError
from musicstudio.security import authorized_job
from musicstudio.storage import discard_finish_checkpoint, file_checksum, get_file, put_file


class FinishPending(JobPending):
    delay = 2


def active(db, identifier, attempt=None):
    db.expire_all()
    row = db.scalar(select(FinalExport).where(FinalExport.id == identifier).with_for_update())
    job = db.get(Job, identifier)
    if (
        row.status == "cancelled"
        or (attempt is not None and (job.status != "running" or job.attempts != attempt))
        or not authorized_job(db, job)
    ):
        raise TerminalJobError("Final render cancelled or authorization revoked")
    return row, job


def checkpoint_file(row, path, name):
    key = f"workspaces/{row.workspace_id}/finishing/{row.id}/checkpoints/{name}{path.suffix}"
    return {"key": key, "checksum": put_file(key, path)}


def restore(value, path):
    get_file(value["key"], path)
    if file_checksum(path) != value["checksum"]:
        raise TerminalJobError("Finishing checkpoint checksum failed")
    return path


def preprocessing(settings):
    result = f"highpass=f={settings.highpass_hz},"
    if settings.compressor:
        result += "acompressor=threshold=0.125:ratio=2:attack=20:release=250:makeup=1,"
    return result


def guarded_run(args, timeout, identifier, attempt):
    started = time.monotonic()
    process = subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    try:
        while True:
            try:
                stdout, stderr = process.communicate(timeout=2)
                if process.returncode:
                    raise ValueError(
                        "Finishing media processing failed; inspect the source format and render resources"
                    )
                return subprocess.CompletedProcess(args, process.returncode, stdout, stderr)
            except subprocess.TimeoutExpired:
                if time.monotonic() - started > timeout:
                    raise TerminalJobError(
                        "Render stage timed out; resume after checking worker resources"
                    ) from None
                with Session(engine()) as guard:
                    job = guard.get(Job, identifier)
                    if (
                        not job
                        or job.status != "running"
                        or job.attempts != attempt
                        or not authorized_job(guard, job)
                    ):
                        raise TerminalJobError(
                            "Render cancelled, superseded or authorization revoked"
                        ) from None
    finally:
        if process.poll() is None:
            process.kill()
            process.communicate()


def finish_job(identifier, attempt=None):
    def run(args, timeout=780):
        return guarded_run(args, timeout, identifier, attempt)

    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-finish-") as directory:
        root = Path(directory)
        row, job = active(db, identifier, attempt)
        if row.status in {"needs_review", "approved"}:
            return {"export_id": str(row.id), "asset_id": str(row.video_asset_id)}
        edit = db.get(EditVersion, row.edit_id)
        if edit.status != "approved" or edit.workspace_id != row.workspace_id:
            raise TerminalJobError("Final edit approval is unavailable")
        recipe = Recipe.model_validate(edit.content)
        settings = FinishSettings.model_validate(row.settings)
        plan = windows(recipe)
        cp = dict(row.checkpoint)
        stage = cp["stage"]
        row.status = "rendering"
        db.commit()
        if shutil.disk_usage(root).free < 512 * 1024 * 1024:
            raise TerminalJobError(
                "At least 512 MiB scratch space is required; free render storage and resume"
            )
        if stage == "render":
            chunks = list(cp.get("chunks", []))
            index = len(chunks)
            if index < len(plan):
                start, length = plan[index]
                clips = {}
                paths = {}
                for e in recipe.entries:
                    if not e.clip_id or e.start >= start + length or e.start + e.duration <= start:
                        continue
                    key = str(e.clip_id)
                    if key in clips:
                        continue
                    clip = db.get(MediaClip, e.clip_id)
                    if (
                        clip.workspace_id != row.workspace_id
                        or clip.production_id != row.production_id
                        or clip.status != "approved"
                    ):
                        raise TerminalJobError("Approved original source unavailable")
                    clips[key] = clip
                    paths[key] = materialize(db, clip.asset_id, row.workspace_id, root, key)
                    if clip.kind == "video":
                        for stream in probe(paths[key], runner=run)["streams"]:
                            if stream.get("color_transfer") in {"smpte2084", "arib-std-b67"}:
                                raise TerminalJobError(
                                    "HDR source requires a managed tone-map pipeline; supply an approved SDR source"
                                )
                rendered = render_recipe(
                    recipe, clips, paths, root, start, length, dimensions(recipe, settings), True, runner=run
                )
                saved = checkpoint_file(row, rendered, f"chunk-{index:05d}")
                row, job = active(db, identifier, attempt)
                chunks.append(saved)
                row.checkpoint = {
                    **cp,
                    "chunks": chunks,
                    "stage": "assemble" if len(chunks) == len(plan) else "render",
                }
                row.report = {
                    **row.report,
                    "progress": {
                        "stage": "render",
                        "completed_segments": len(chunks),
                        "total_segments": len(plan),
                    },
                }
                db.commit()
                raise FinishPending()
        if stage == "assemble":
            files = []
            for i, c in enumerate(cp["chunks"]):
                files.append(restore(c, root / f"chunk-{i:05d}.mov"))
            listing = root / "concat.txt"
            listing.write_text("".join(f"file '{p.name}'\n" for p in files))
            output = root / "joined.mov"
            run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-f",
                    "concat",
                    "-safe",
                    "1",
                    "-i",
                    str(listing),
                    "-map",
                    "0:v:0",
                    "-map",
                    "0:a:0",
                    "-c",
                    "copy",
                    "-y",
                    str(output),
                ],
                21600,
            )
            saved = checkpoint_file(row, output, "joined")
            row, job = active(db, identifier, attempt)
            row.checkpoint = {**cp, "joined": saved, "stage": "master"}
            row.report = {**row.report, "progress": {"stage": "master"}}
            db.commit()
            raise FinishPending()
        if stage == "master":
            joined = restore(cp["joined"], root / "joined.mov")
            before = loudness(joined, settings, preprocessing(settings), runner=run)
            required = ["input_i", "input_tp", "input_lra", "input_thresh", "target_offset"]
            if any(before.get(key) is None for key in required):
                raise TerminalJobError(
                    "Mix is silent or loudness cannot be measured; repair the audio timeline"
                )
            filtering = (
                preprocessing(settings)
                + f"loudnorm=I={settings.target_lufs}:TP={settings.true_peak_dbtp - 0.5}:LRA={settings.loudness_range_lu}:measured_I={before['input_i']}:measured_TP={before['input_tp']}:measured_LRA={before['input_lra']}:measured_thresh={before['input_thresh']}:offset={before['target_offset']}:linear=true:print_format=json"
            )
            output = root / "master.wav"
            run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-i",
                    str(joined),
                    "-vn",
                    "-af",
                    filtering,
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-c:a",
                    "pcm_s24le",
                    "-rf64",
                    "auto",
                    "-map_metadata",
                    "-1",
                    "-y",
                    str(output),
                ],
                21600,
            )
            saved = checkpoint_file(row, output, "master")
            row, job = active(db, identifier, attempt)
            row.checkpoint = {**cp, "master": saved, "stage": "mux"}
            row.report = {
                **row.report,
                "mastering": {
                    "method": "Two-pass FFmpeg loudnorm with prefilter measurement",
                    "measured_mix": before,
                    "target_lufs": settings.target_lufs,
                    "true_peak_ceiling_dbtp": settings.true_peak_dbtp,
                    "encoding_headroom_db": 0.5,
                    "original_masters_modified": False,
                    "output_format": "48 kHz stereo 24-bit PCM WAV/RF64",
                },
                "progress": {"stage": "mux"},
            }
            db.commit()
            raise FinishPending()
        if stage == "mux":
            joined = restore(cp["joined"], root / "joined.mov")
            master = restore(cp["master"], root / "master.wav")
            output = root / "final.mp4"
            meta = root / "chapters.txt"
            markers = sorted(
                [
                    m
                    for m in recipe.markers
                    if m.kind in {"chapter", "song"} and m.seconds < recipe.duration_seconds
                ],
                key=lambda m: m.seconds,
            )

            def escape(value):
                return (
                    value.replace("\\", "\\\\")
                    .replace("\n", " ")
                    .replace("=", "\\=")
                    .replace(";", "\\;")
                    .replace("#", "\\#")
                )

            lines = [";FFMETADATA1"]
            for i, m in enumerate(markers):
                end = markers[i + 1].seconds if i + 1 < len(markers) else recipe.duration_seconds
                if end > m.seconds:
                    lines.extend(
                        [
                            "[CHAPTER]",
                            "TIMEBASE=1/1000",
                            f"START={round(m.seconds * 1000)}",
                            f"END={round(end * 1000)}",
                            "title=" + escape(m.label),
                        ]
                    )
            meta.write_text("\n".join(lines), encoding="utf-8")
            run(
                [
                    "ffmpeg",
                    "-nostdin",
                    "-v",
                    "error",
                    "-i",
                    str(joined),
                    "-i",
                    str(master),
                    "-f",
                    "ffmetadata",
                    "-i",
                    str(meta),
                    "-map",
                    "0:v:0",
                    "-map",
                    "1:a:0",
                    "-map_metadata",
                    "2",
                    "-map_chapters",
                    "2",
                    "-c:v",
                    "copy",
                    "-c:a",
                    "aac",
                    "-b:a",
                    "320k",
                    "-ar",
                    "48000",
                    "-ac",
                    "2",
                    "-movflags",
                    "+faststart",
                    "-y",
                    str(output),
                ],
                21600,
            )
            saved = checkpoint_file(row, output, "final")
            row, job = active(db, identifier, attempt)
            row.checkpoint = {**cp, "final": saved, "stage": "qc"}
            row.report = {**row.report, "progress": {"stage": "qc"}}
            db.commit()
            raise FinishPending()
        if stage == "qc":
            final = restore(cp["final"], root / "final.mp4")
            master = restore(cp["master"], root / "master.wav")
            report = quality(final, recipe, settings, runner=run)
            row, job = active(db, identifier, attempt)
            row.report = {
                **row.report,
                **report,
                "export_id": str(row.id),
                "edit_id": str(row.edit_id),
                "version": row.version,
                "progress": {"stage": "completed"},
                "source_integrity": "All rendered originals were checksum verified; no proxy used for finishing.",
            }
            reportfile = root / "quality.json"
            reportfile.write_text(
                json.dumps(row.report, ensure_ascii=False, indent=2, allow_nan=False), encoding="utf-8"
            )
            for kind, path, media_type in [
                ("video", final, "video/mp4"),
                ("audio", master, "audio/wav"),
                ("report", reportfile, "application/json"),
            ]:
                asset_id = uuid.uuid5(row.id, kind)
                if not db.get(Asset, asset_id):
                    save_asset(
                        db,
                        job,
                        path,
                        f"workspaces/{row.workspace_id}/finishing/{row.id}/{kind}{path.suffix}",
                        asset_id,
                        media_type,
                        "final-" + kind,
                    )
                setattr(row, kind + "_asset_id", asset_id)
            row.status = "needs_review"
            row.error = None
            row.checkpoint = {**cp, "stage": "completed"}
            db.commit()
            for scratch in [
                *cp.get("chunks", []),
                *[cp[k] for k in ("joined", "master", "final") if k in cp],
            ]:
                try:
                    discard_finish_checkpoint(scratch["key"], row.workspace_id, row.id)
                except Exception:
                    # Cleanup never invalidates committed deliverables; interrupted cleanup is an admin retention task.
                    pass
            return {
                "export_id": str(row.id),
                "asset_id": str(row.video_asset_id),
                "technical_status": row.report["technical_status"],
                "final_export": True,
            }
        raise TerminalJobError("Unknown finishing checkpoint stage")
