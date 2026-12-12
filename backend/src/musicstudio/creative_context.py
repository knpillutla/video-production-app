"""Snapshot cultural and musical creative context without inferring ethnicity."""

import random

from sqlalchemy import select

from musicstudio.language_catalog import LANGUAGE_NAMES
from musicstudio.models import CreativeInstruction, Performer, Song, SongVersion

STYLES = {
    "concert": "Concert energy, purposeful stage lighting, readable ensemble hierarchy and audience-facing performance.",
    "casual": "Relaxed jam-session energy, natural light, conversational spacing and comfortable practical seating.",
    "soulful": "Intimate expressive mood, soft warm light, restrained background detail and close musical interaction.",
    "romantic": "Tender lyrical mood, gentle palette, soft light and expressive performance without invented narrative facts.",
    "melody": "Lyrical flowing mood, balanced composition and attentive ensemble interaction.",
    "folk": "Grounded communal musical mood; use only the selected cultural references and approved instruments.",
    "devotional": "Reflective, respectful mood; religious symbols or ritual attire only when explicitly requested.",
    "energetic": "Vibrant rhythmic energy and dynamic framing while preserving approved stage positions.",
}


def artist_context(db, production):
    artist = db.get(Performer, production.performer_id) if production.performer_id else None
    instruction = (
        db.scalar(
            select(CreativeInstruction)
            .where(
                CreativeInstruction.performer_id == artist.id,
                CreativeInstruction.workspace_id == production.workspace_id,
            )
            .order_by(CreativeInstruction.version.desc())
            .limit(1)
        )
        if artist
        else None
    )
    song_record = None
    if production.song_version_id:
        version = db.get(SongVersion, production.song_version_id)
        if version and version.status == "approved" and version.workspace_id == production.workspace_id:
            song_record = db.get(Song, version.song_id)
    elif getattr(production, "song_id", None):
        song_record = db.get(Song, production.song_id)
    song = (
        {"title": song_record.title, "language": song_record.language, "music_brief": song_record.music_brief}
        if song_record and song_record.workspace_id == production.workspace_id
        else None
    )
    languages = artist.languages if artist else ([song["language"]] if song else [])
    return {
        "languages": languages,
        "language_names": [LANGUAGE_NAMES.get(code.split("-")[0], code) for code in languages],
        "culture": artist.culture if artist else "",
        "region": artist.region if artist else "",
        "artist_instructions": instruction.instruction_text if instruction else "",
        "artist_instruction_version": instruction.version if instruction else None,
        "production_instructions": production.instructions,
        "production_format": production.format_key,
        "song": song,
        "interpretation": "Language is linguistic context, not a fixed wardrobe or ethnicity. Explicit user directions refine aesthetics. Preserve any approved identities and otherwise use original scene subjects without inventing a recurring performer identity.",
    }


def visual_direction(context, seed, requested_style="auto"):
    rng = random.Random(str(seed))
    brief = " ".join(
        [
            context.get("generation_instructions", ""),
            context.get("artist_instructions", ""),
            context.get("production_instructions", ""),
            (context.get("song") or {}).get("music_brief", ""),
        ]
    ).casefold()
    style = requested_style
    if style == "auto":
        style = next(
            (name for name in STYLES if name in brief),
            "concert" if "concert" in context.get("production_format", "") else "casual",
        )
    return {
        "style": style,
        "mood_direction": STYLES[style],
        "variation_id": str(seed),
        "framing_preference": rng.choice(
            [
                "ensemble interaction with a foreground instrument",
                "balanced wide composition with expressive faces",
                "off-center intimate ensemble framing",
                "layered perspective with clear performer sightlines",
            ]
        ),
        "arrangement_preference": rng.choice(
            [
                "shallow arc",
                "intimate semicircle",
                "staggered ensemble grouping",
                "balanced small-group arrangement",
            ]
        ),
        "wardrobe_background_seating": "Interpret wardrobe, background and comfortable instrument-appropriate seating using the selected culture, region and song style. Apply arrangement preferences only where the approved plan permits them. Preserve explicit clothing, environment and seating instructions; no random changes to locked identity or stage continuity.",
        "priority": "Explicit user instructions and approved production constraints take precedence over these creative defaults.",
    }
