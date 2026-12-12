"""Validated nondestructive edit recipes."""

import uuid
from typing import Literal

from pydantic import Field, model_validator

from musicstudio.music import Input


class Track(Input):
    id: uuid.UUID
    name: str = Field(min_length=1, max_length=100)
    kind: Literal["video", "audio", "overlay", "text", "subtitle"]
    muted: bool = False


class Entry(Input):
    id: uuid.UUID
    track_id: uuid.UUID
    clip_id: uuid.UUID | None = None
    start: float = Field(ge=0, le=28800)
    source_in: float = Field(default=0, ge=0, le=28800)
    source_out: float = Field(gt=0, le=28800)
    speed: float = Field(default=1, ge=0.25, le=4)
    gain_db: float = Field(default=0, ge=-60, le=12)
    opacity: float = Field(default=1, ge=0, le=1)
    x: float = Field(default=0, ge=0, le=1)
    y: float = Field(default=0, ge=0, le=1)
    width: float = Field(default=1, gt=0, le=1)
    height: float = Field(default=1, gt=0, le=1)
    brightness: float = Field(default=0, ge=-1, le=1)
    contrast: float = Field(default=1, ge=0, le=2)
    saturation: float = Field(default=1, ge=0, le=3)
    transition: Literal["cut", "fade", "dissolve"] = "cut"
    transition_seconds: float = Field(default=0, ge=0, le=5)
    text: str = Field(default="", max_length=4000)
    color: str = Field(default="#ffffff", pattern=r"^#[0-9a-fA-F]{6}$")
    font_size: int = Field(default=48, ge=12, le=160)

    @property
    def duration(self):
        return (self.source_out - self.source_in) / self.speed


class EditMarker(Input):
    seconds: float = Field(ge=0, le=28800)
    kind: Literal["scene", "song", "chapter"] = "scene"
    label: str = Field(min_length=1, max_length=200)


class Recipe(Input):
    duration_seconds: float = Field(default=180, ge=0.1, le=28800)
    fps: Literal[24, 25, 30] = 25
    aspect: Literal["16:9", "9:16"] = "16:9"
    target_resolution: Literal["1080p", "2160p"] = "1080p"
    tracks: list[Track] = Field(min_length=1, max_length=20)
    entries: list[Entry] = Field(default_factory=list, max_length=1000)
    markers: list[EditMarker] = Field(default_factory=list, max_length=2000)
    notes: str = Field(default="", max_length=8000)

    @model_validator(mode="after")
    def validate_timeline(self):
        ids = {t.id for t in self.tracks}
        if len(ids) != len(self.tracks) or len({e.id for e in self.entries}) != len(self.entries):
            raise ValueError("Track and entry IDs must be unique")
        for e in self.entries:
            if (
                e.track_id not in ids
                or e.duration <= 0
                or e.start + e.duration > self.duration_seconds + 0.0001
            ):
                raise ValueError("Entry must fit its track and the timeline")
            if e.x + e.width > 1.00001 or e.y + e.height > 1.00001:
                raise ValueError("Overlay geometry must fit the canvas")
            if e.transition_seconds > e.duration / 2:
                raise ValueError("Transitions cannot exceed half the clip duration")
            track = next(t for t in self.tracks if t.id == e.track_id)
            if track.kind in {"text", "subtitle"}:
                if e.clip_id or not e.text.strip():
                    raise ValueError("Text/subtitle entries need text and no media source")
            elif not e.clip_id:
                raise ValueError("Media entries need a source clip")
        if any(m.seconds > self.duration_seconds for m in self.markers):
            raise ValueError("Markers must fit the timeline")
        return self
