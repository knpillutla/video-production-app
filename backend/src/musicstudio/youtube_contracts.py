"""Editorial contracts and local, grounded YouTube metadata suggestions."""

import re
import uuid
from datetime import date, datetime, timezone
from typing import Literal

from pydantic import Field, model_validator

from musicstudio.music import Input


def video_tags(language: str, tags: list[str] | None = None) -> list[str]:
    """Keep the studio's required language tags alongside editorial keywords."""
    name = {"te": "Telugu", "ta": "Tamil", "hi": "Hindi", "en": "English"}[language]
    required = [
        f"{name} song",
        "soulful song",
        f"{name} music video",
        f"{name} music song",
        f"{name} music concert",
        f"{name} music orchestra",
    ]
    seen = {tag.casefold() for tag in required}
    for tag in tags or []:
        tag = tag.strip()
        if tag and tag.casefold() not in seen:
            required.append(tag)
            seen.add(tag.casefold())
    return required


class PackageRequest(Input):
    final_export_id: uuid.UUID
    language: Literal["te", "ta", "hi", "en"] = "en"
    song_type: str = Field(default="", max_length=60)
    mood: str = Field(default="", max_length=100)
    theme: str = Field(default="", max_length=240)
    audience: str = Field(default="", max_length=160)
    genre: str = Field(default="", max_length=80)
    keywords: list[str] = Field(default_factory=list, max_length=12)
    series: str = Field(default="", max_length=100)
    episode: str = Field(default="", max_length=60)
    thumbnail_times: list[float] = Field(default_factory=list, max_length=5)
    thumbnail_text: str = Field(default="", max_length=120)
    thumbnail_style: Literal["artist", "story", "group", "concert", "festival", "series"] = "artist"

    @model_validator(mode="after")
    def thumbnail_choices(self):
        import math

        if self.thumbnail_times and not 3 <= len(self.thumbnail_times) <= 5:
            raise ValueError("Choose three to five frame times")
        if any(not math.isfinite(t) or t < 0 for t in self.thumbnail_times):
            raise ValueError("Frame times must be finite and nonnegative")
        return self


class Caption(Input):
    start: float = Field(ge=0, le=28800)
    end: float = Field(gt=0, le=28800)
    text: str = Field(min_length=1, max_length=1000)

    @model_validator(mode="after")
    def order(self):
        if self.end <= self.start:
            raise ValueError("Caption end must follow its start")
        return self


class Editorial(Input):
    title_candidates: list[str] = Field(min_length=5, max_length=10)
    title: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=5000)
    credits: str = Field(min_length=5, max_length=3000)
    tags: list[str] = Field(default_factory=list, max_length=30)
    language: Literal["te", "ta", "hi", "en"] = "en"
    thumbnail_asset_ids: list[uuid.UUID] = Field(min_length=3, max_length=5)
    selected_thumbnail_id: uuid.UUID
    captions: list[Caption] = Field(default_factory=list, max_length=2000)
    playlist_recommendation: str = Field(default="", max_length=200)
    series: str = Field(default="", max_length=100)
    episode: str = Field(default="", max_length=60)
    contains_synthetic_media: bool
    made_for_kids: bool
    rights_evidence: str = Field(min_length=10, max_length=4000)
    disclosure_note: str = Field(min_length=5, max_length=4000)

    @model_validator(mode="after")
    def metadata(self):
        self.tags = video_tags(self.language, self.tags)
        if len(self.tags) > 30:
            raise ValueError("Allow at most 30 tags including the six required studio tags")
        if any(not 1 <= len(t) <= 100 or "<" in t or ">" in t for t in [self.title, *self.title_candidates]):
            raise ValueError("YouTube titles must be 1–100 characters without angle brackets")
        if len(self.description.encode()) > 5000 or "<" in self.description or ">" in self.description:
            raise ValueError("Description must fit 5000 UTF-8 bytes without angle brackets")
        if sum(len(t) + 3 for t in self.tags) > 500:
            raise ValueError("Tag list exceeds the supported metadata budget")
        if len(set(self.thumbnail_asset_ids)) != len(self.thumbnail_asset_ids):
            raise ValueError("Thumbnail candidate IDs must be unique")
        if self.selected_thumbnail_id not in self.thumbnail_asset_ids:
            raise ValueError("Selected thumbnail must be one of this package’s candidates")
        previous = 0
        for cue in self.captions:
            if cue.start < previous or "-->" in cue.text:
                raise ValueError("Captions must be ordered, non-overlapping and contain no timing arrows")
            previous = cue.end
        return self


class PackageReview(Input):
    rights_reviewed: Literal[True]
    disclosure_reviewed: Literal[True]
    accurate_metadata_thumbnails: Literal[True]
    captions_credits_reviewed: Literal[True]
    note: str = Field(min_length=10, max_length=4000)


class ClipRequest(Input):
    start: float = Field(ge=0, le=28800)
    duration: float = Field(ge=1, le=1800)
    kind: Literal["short", "teaser", "song", "highlight"] = "short"
    title: str = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def limits(self):
        if "<" in self.title or ">" in self.title:
            raise ValueError("Clip title cannot contain angle brackets")
        if self.kind in {"short", "highlight"} and self.duration > 180:
            raise ValueError("Shorts/highlights are limited to 180 seconds")
        if self.kind == "teaser" and self.duration > 60:
            raise ValueError("Teasers are limited to 60 seconds")
        return self


class ClipReview(Input):
    framing_audio_rights_reviewed: Literal[True]
    note: str = Field(min_length=10, max_length=4000)


class ReleaseRequest(Input):
    package_id: uuid.UUID
    channel_id: uuid.UUID
    clip_id: uuid.UUID | None = None
    action: Literal["upload", "update"] = "upload"
    existing_video_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,100}$")
    privacy: Literal["private", "unlisted", "public"] = "private"
    publish_at: datetime | None = None
    playlist_id: str = Field(default="", max_length=100, pattern=r"^[A-Za-z0-9_-]*$")
    include_captions: bool = True

    @model_validator(mode="after")
    def validate_plan(self):
        if (self.action == "update") != bool(self.existing_video_id):
            raise ValueError("Updates require an existing video ID; uploads do not")
        if self.publish_at:
            if self.publish_at.tzinfo is None or self.publish_at.utcoffset() is None:
                raise ValueError("Schedule must include a timezone")
            self.publish_at = self.publish_at.astimezone(timezone.utc)
            if self.privacy != "private":
                raise ValueError(
                    "Scheduled publication requires private visibility; Google only allows never-published private videos"
                )
        return self


class ReleaseApproval(Input):
    acknowledge_external_write: Literal[True]
    channel_visibility_schedule_reviewed: Literal[True]
    rights_disclosure_reviewed: Literal[True]
    note: str = Field(min_length=10, max_length=4000)


class Reconcile(Input):
    video_id: str = Field(pattern=r"^[A-Za-z0-9_-]{1,100}$")
    verified_approved_export: Literal[True]
    note: str = Field(min_length=10, max_length=4000)


class AnalyticsRequest(Input):
    start_date: date
    end_date: date
    video_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,100}$")
    retention: bool = False

    @model_validator(mode="after")
    def range(self):
        if self.end_date < self.start_date or (self.end_date - self.start_date).days > 366:
            raise ValueError("Choose an ordered date range of at most 366 days")
        if self.end_date > datetime.now(timezone.utc).date():
            raise ValueError("Analytics cannot include future dates")
        if self.retention and not self.video_id:
            raise ValueError("Retention requires a video")
        return self


def clock(seconds, ms=False):
    value = round(seconds * (1000 if ms else 1))
    factor = 1000 if ms else 1
    hours, value = divmod(value, 3600 * factor)
    minutes, value = divmod(value, 60 * factor)
    return f"{hours:02}:{minutes:02}:{value // factor:02}" + (f".{value % 1000:03}" if ms else "")


def vtt(cues, start=0, duration=None):
    lines = ["WEBVTT", ""]
    for c in cues:
        begin = max(start, c["start"])
        end = min(start + duration, c["end"]) if duration is not None else c["end"]
        if end <= begin:
            continue
        text = c["text"].replace("\r", "").replace("\n\n", "\n")
        lines.extend([clock(begin - start, True) + " --> " + clock(end - start, True), text, ""])
    return "\n".join(lines) + "\n"


def title_candidates(title, artist, language):
    prefix = {
        "te": ["మన సంగీతం", "కొత్త స్వరం", "మధుర గీతం", "సంగీత ప్రయాణం", "ఒక పాట", "మా ప్రదర్శన"],
        "ta": ["நம் இசை", "புதிய குரல்", "இனிய பாடல்", "இசைப் பயணம்", "ஒரு பாடல்", "எங்கள் நிகழ்ச்சி"],
        "hi": ["हमारा संगीत", "नई आवाज़", "मधुर गीत", "संगीत का सफर", "एक गीत", "हमारी प्रस्तुति"],
        "en": [
            "Original music",
            "A new performance",
            "Music from",
            "The song session",
            "Artist spotlight",
            "Our music story",
        ],
    }[language]

    def clean(v):
        return re.sub(r"[<>\r\n]", " ", v).strip()

    title, artist = clean(title)[:60], clean(artist)[:35]
    return [f"{title} | {p} · {artist}"[:100] for p in prefix]


def contextual_metadata(title, artist, language, context, format_key):
    """Reviewable suggestions from explicit production facts; no performance claims."""

    def clean(value, limit=120):
        return re.sub(r"[<>\r\n]", " ", str(value)).strip()[:limit]

    name = {"te": "Telugu", "ta": "Tamil", "hi": "Hindi", "en": "English"}[language]
    song_type = clean(context.get("song_type") or format_key.replace("_", " "), 60)
    mood = clean(context.get("mood", ""), 100)
    theme = clean(context.get("theme", ""), 240)
    audience = clean(context.get("audience", ""), 160)
    genre = clean(context.get("genre", ""), 80)
    title, artist = clean(title, 55), clean(artist, 30)
    angles = [
        f"{title} | {name} {song_type}",
        f"{title} · {artist} | {name} Music Video",
        f"{title} | {mood or song_type} · {artist}",
        f"{title} | {theme or name + ' Music'}",
        f"{artist} · {title} | {genre or song_type}",
        f"{title} | {name} Music · {mood or artist}",
    ]
    candidates = list(dict.fromkeys(clean(v, 100) for v in angles))
    for fallback in title_candidates(title, artist, language):
        if len(candidates) >= 6:
            break
        if fallback not in candidates:
            candidates.append(fallback)
    details = [f"{title} — {name} {song_type} featuring {artist}."]
    for label, value in [
        ("Mood", mood),
        ("Theme", theme),
        ("Genre", genre),
        ("For listeners who enjoy", audience),
    ]:
        if value:
            details.append(f"{label}: {value}.")
    tags = video_tags(
        language, [title, artist, f"{name} {song_type}", *[v for v in [mood, genre, theme, audience] if v]]
    )
    for keyword in context.get("keywords", []):
        candidate = video_tags(language, tags + [clean(keyword, 60)])
        if sum(len(t) + 3 for t in candidate) <= 500 and len(candidate) <= 30:
            tags = candidate
    # Required tags always survive; optional context must fit YouTube's budget.
    while sum(len(t) + 3 for t in tags) > 500:
        tags.pop()
    return candidates, "\n".join(details), tags
