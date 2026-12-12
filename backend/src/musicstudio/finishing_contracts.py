"""Final export contracts and metadata quality gates."""

import math
import uuid
from typing import Literal

from pydantic import Field

from musicstudio.music import Input


class FinishSettings(Input):
    resolution: Literal["1080p", "2160p"] = "2160p"
    target_lufs: float = Field(default=-14, ge=-24, le=-9)
    true_peak_dbtp: float = Field(default=-1, ge=-3, le=-1)
    loudness_range_lu: float = Field(default=11, ge=5, le=20)
    highpass_hz: int = Field(default=20, ge=20, le=80)
    compressor: bool = False
    credits_entry_id: uuid.UUID
    source_color_reviewed: Literal[True]
    notes: str = Field(default="", max_length=4000)


class FinalReview(Input):
    identity_continuity: Literal[True]
    costumes_instruments_stage: Literal[True]
    lip_sync_av_sync: Literal[True]
    vocals_and_mix: Literal[True]
    crowd_motion_frames: Literal[True]
    subtitles_credits_rights: Literal[True]
    warnings_reviewed: Literal[True]
    note: str = Field(min_length=10, max_length=4000)


def dimensions(recipe, settings):
    w, h = (3840, 2160) if settings.resolution == "2160p" else (1920, 1080)
    return (w, h) if recipe.aspect == "16:9" else (h, w)


def windows(recipe):
    # All boundaries use frame numbers so concatenation never accumulates duration drift.
    total = math.ceil(recipe.duration_seconds * recipe.fps - 1e-8)
    boundaries = {0, total, *range(30 * recipe.fps, total, 30 * recipe.fps)}
    for e in recipe.entries:
        boundaries.update(
            [
                max(0, min(total, round(e.start * recipe.fps))),
                max(0, min(total, round((e.start + e.duration) * recipe.fps))),
            ]
        )
    points = sorted(boundaries)
    return [(a / recipe.fps, (b - a) / recipe.fps) for a, b in zip(points, points[1:], strict=False) if b > a]


def preflight(recipe, clips, settings, production):
    findings = []

    def add(code, severity, message):
        findings.append({"code": code, "severity": severity, "message": message})

    tracks = {t.id: t for t in recipe.tracks}
    active = [e for e in recipe.entries if not tracks[e.track_id].muted]
    credit = next((e for e in active if e.id == settings.credits_entry_id), None)
    if (
        not credit
        or tracks[credit.track_id].kind not in {"text", "subtitle"}
        or not credit.text.strip()
        or credit.opacity <= 0
    ):
        add(
            "missing_credits",
            "error",
            "Choose a visible text/subtitle entry containing the production credits.",
        )
    if not any(
        e.clip_id and clips[str(e.clip_id)].details["report"].get("has_audio") and e.gain_db > -60
        for e in active
    ):
        add("missing_audio", "error", "The active timeline has no audible source track.")
    intervals = sorted(
        (e.start, min(recipe.duration_seconds, e.start + e.duration))
        for e in active
        if tracks[e.track_id].kind in {"video", "overlay", "text", "subtitle"} and e.opacity > 0
    )
    end = 0
    for start, stop in intervals:
        if start > end + 1 / recipe.fps:
            add(
                "picture_gap",
                "review",
                f"Picture gap from {end:.3f}s to {start:.3f}s; confirm intentional black.",
            )
        end = max(end, stop)
    if end < recipe.duration_seconds - 1 / recipe.fps:
        add("picture_gap", "review", f"Picture ends at {end:.3f}s before the timeline ends.")
    w, h = dimensions(recipe, settings)
    upscale = []
    unknown = []
    source_ids = []
    for e in active:
        if not e.clip_id:
            continue
        c = clips[str(e.clip_id)]
        source_ids.append(str(c.id))
        r = c.details["report"]
        if c.details.get("identity_version_id") and c.details["identity_version_id"] != str(
            production.identity_version_id
        ):
            add(
                "identity_version_mismatch",
                "error",
                "Source identity differs from the locked production identity.",
            )
        if c.kind in {"video", "image"}:
            if (
                r.get("width", 0) < w * e.width
                or r.get("height", 0) < h * e.height
                or c.details.get("resolution_origin") == "upscaled"
            ):
                upscale.append(str(c.id))
            if c.details.get("resolution_origin") != "native":
                unknown.append(str(c.id))
        if e.start + e.duration > recipe.duration_seconds + 1e-4:
            add("trim_outside_edit", "error", "A source trim extends beyond the edit.")
    looks = {c.details.get("look_bible_id") for c in clips.values() if c.details.get("look_bible_id")}
    if len(looks) > 1:
        add(
            "mixed_looks",
            "review",
            "Sources reference multiple approved Look Bible versions; inspect intentional costume/stage changes.",
        )
    if upscale:
        add(
            "upscaled_sources",
            "review",
            "Some sources require scaling or are declared upscaled; UHD output dimensions do not prove native 4K capture.",
        )
    if unknown:
        add("capture_unverified", "review", "Native capture provenance is not independently verified.")
    for e in active:
        if tracks[e.track_id].kind == "subtitle" and (
            e.duration < 0.5 or e.duration > 12 or len(e.text) > 160
        ):
            add("subtitle_readability", "review", f"Review subtitle timing/readability at {e.start:.3f}s.")
    for start, length in windows(recipe):
        if sum(e.start < start + length and e.start + e.duration > start for e in active) > 24:
            add(
                "layer_limit",
                "error",
                "A render segment exceeds 24 intersecting entries; simplify overlapping layers.",
            )
    if any(
        sum(
            e.start < start + length and e.start + e.duration > start and tracks[e.track_id].kind != "audio"
            for e in active
        )
        > 8
        for start, length in windows(recipe)
    ):
        add(
            "visual_layer_limit",
            "error",
            "Finishing supports at most eight simultaneous visual layers; reduce overlaps.",
        )
    add(
        "perceptual_review",
        "review",
        "Actual identity, costumes, instruments, stage, crowd repetition, flicker, singing lip-sync, vocal clarity and perceptual A/V sync require human review; no visual recognition model ran.",
    )
    return {
        "findings": findings[:300],
        "upscaled_source_ids": sorted(set(upscale)),
        "unverified_capture_ids": sorted(set(unknown)),
        "source_clip_ids": sorted(set(source_ids)),
        "resolution_classification": "contains_upscaled_sources"
        if upscale
        else "dimensions_sufficient_capture_unverified",
        "native_4k_certified": False,
        "color_pipeline": "SDR BT.709; HDR is unsupported",
        "expected_dimensions": [w, h],
    }
