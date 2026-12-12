"""Shared creative direction for lyrics and every music provider."""

from typing import Literal

from musicstudio.language_catalog import LANGUAGE_NAMES

ComposerStyle = Literal["auto", "ilayaraja", "ar_rahman", "dsp", "thaman"]
COMPOSER_STYLES = {
    "auto": {"label": "Language-native cinematic", "direction": "Distinctive original melody and culturally grounded film-song arrangement"},
    "ilayaraja": {"label": "Ilaiyaraaja-inspired", "direction": "Lyrical folk-classical melody, expressive strings, woodwinds and rich harmonic counterpoint"},
    "ar_rahman": {"label": "A. R. Rahman-inspired", "direction": "Lush cinematic soundscapes, Indian-classical/world fusion, layered percussion and expressive vocals"},
    "dsp": {"label": "DSP-inspired", "direction": "Catchy melodic hooks, lively folk-pop rhythm, punchy dance grooves and playful instrumental responses"},
    "thaman": {"label": "Thaman-inspired", "direction": "Bold cinematic orchestration, punchy percussion, modern synth layers and powerful melodic choruses"},
}


def cinematic_direction(language, composer_style="auto"):
    name = LANGUAGE_NAMES.get(language.split("-")[0].lower(), language)
    return {
        "language": language,
        "language_name": name,
        "quality_target": f"High-budget {name}-language film-song quality; adapt to this language's own cinema and musical culture",
        "lyrics": "Cinematic poetic imagery, emotional storytelling, natural idiom and prosody, clear diction, singable phrases and a memorable recurring hook",
        "music": "Attractive hummable melody, strong hook, emotional dynamics, refined orchestration, expressive vocals and polished cinematic mix; match the song's mood",
        "composer_style": composer_style,
        "arrangement": COMPOSER_STYLES[composer_style]["direction"],
        "originality": "Compose original lyrics and music; use these arrangement traits without copying an existing song, melody, recording or singer's voice",
    }


def music_style_text(direction, compact=False):
    if compact:
        return f"{direction['language_name']} film; cinematic, hummable, polished; {direction['arrangement']}"
    return (
        f"High-budget {direction['language_name']}-language film song; natural language phrasing; "
        "cinematic, hummable hook, emotional melody, refined arrangement, polished mix; "
        + direction["arrangement"]
    )

