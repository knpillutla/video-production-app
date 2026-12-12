"""Bounded local VFX recipes. Free text never becomes an FFmpeg expression."""

import re
from typing import Literal

from musicstudio.music import Input

VFXPreset = Literal[
    "auto",
    "none",
    "cinematic",
    "warm_glow",
    "golden_light",
    "sacred_embers",
    "cosmic_stardust",
    "divine_petals",
    "fantasy",
    "rain",
    "snow",
    "petals",
    "visualizer",
]


class VFXOptions(Input):
    vfx_preset: VFXPreset = "auto"
    vfx_intensity: Literal["low", "medium", "high"] = "high"
    camera_motion: Literal["none", "slow_zoom"] = "none"
    image_transition: Literal["cut", "crossfade"] = "crossfade"


def resolve_vfx(options, context):
    requested = options.get("vfx_preset", "none")
    selected = requested
    reason = "Selected by you."
    if requested == "auto":
        # Honor the LLM Director's environment-matched VFX preset first (zero hardcoded deity-to-VFX lock!)
        llm_vfx = str(context.get("recommended_vfx_preset") or "").strip().lower()
        valid_llm_vfx = {
            "sacred_embers", "cosmic_stardust", "divine_petals", "golden_light",
            "warm_glow", "rain", "snow", "petals", "cinematic", "none",
        }
        if llm_vfx in valid_llm_vfx:
            return {
                **VFXOptions.model_validate(
                    {k: v for k, v in options.items() if k in VFXOptions.model_fields}
                ).model_dump(),
                "requested_preset": requested,
                "vfx_preset": llm_vfx,
                "reason": "LLM Director matched VFX dynamically to the story's environment and atmosphere.",
                "renderer_version": 1,
                "cost_note": "Local rendering only; no additional external model charge. Local encoding uses compute time.",
            }
        theme = context.get("theme", "").casefold()
        mood = context.get("mood", "").casefold()
        world = context.get("world", "").casefold()
        subject = context.get("subject", "").casefold()
        text = " ".join(
            str(context.get(k, ""))
            for k in [
                "instructions",
                "brief_override",
                "music_brief",
                "lyrics_production_brief",
            ]
        ).casefold()
        text = re.sub(r"\b(?:no|without|avoid)\s+(?:rain|snow|petals|blossoms)\b", "", text)
        pf = str(context.get("production_format", "") or options.get("production_format", "")).casefold()
        deity = str(context.get("deity_name", "") or options.get("deity_name", "")).casefold()
        is_sp = (
            theme in {"spiritual_devotional", "spiritual_mantra"}
            or mood == "devotional"
            or pf.startswith("spiritual_")
            or bool(deity.strip())
            or "sai baba" in subject
        )
        if is_sp:
            is_high_sp = (
                pf in {"spiritual_energetic_song", "spiritual_energetic_mantra", "spiritual_progressive_mantra"}
                or mood == "energetic"
                or any(k in deity for k in ("durga", "kali", "shakti", "hanuman", "anjaneya"))
            )
            is_cosmic_sp = any(
                k in deity for k in ("shiva", "siva", "mahadev", "vishnu", "venkateswara", "narayana", "muhammad", "mohammed", "islam")
            )
            if is_high_sp and not is_cosmic_sp:
                selected, reason = (
                    "sacred_embers",
                    "High-energy spiritual context: rising glowing sacred embers and rhythmic golden aura pulse.",
                )
            elif is_cosmic_sp:
                selected, reason = (
                    "cosmic_stardust",
                    "Cosmic spiritual context: shimmering sapphire-silver stardust and celestial aura glow.",
                )
            else:
                selected, reason = (
                    "divine_petals",
                    "Devotional context: floating golden light motes, drifting petals, and warm aura glow.",
                )
        elif re.search(r"\b(?:snow|snowy|snowfall|winter)\b", text):
            selected, reason = "snow", "The brief requests snow or a winter setting."
        elif re.search(r"\b(?:rain|rainy|rainfall|monsoon)\b", text):
            selected, reason = "rain", "The brief requests rain or a monsoon setting."
        elif world in {"fantasy", "fairy_tale", "mythological", "cosmic"}:
            selected, reason = "fantasy", "Imagined world: soft luminous sparkles."
        elif mood in {"concert", "energetic"}:
            selected, reason = (
                "visualizer",
                "Performance energy: an audio-reactive waveform along the lower edge.",
            )
        elif theme == "romance" or mood == "romantic" or "romantic" in text:
            selected, reason = "warm_glow", "Romantic context: warm color and soft drifting lights."
        elif re.search(r"\b(?:petals?|blossoms?)\b", text):
            selected, reason = "petals", "The brief requests petals or blossoms."
        else:
            selected, reason = "cinematic", "A restrained cinematic grade suits this song context."
    return {
        **VFXOptions.model_validate(
            {k: v for k, v in options.items() if k in VFXOptions.model_fields}
        ).model_dump(),
        "requested_preset": requested,
        "vfx_preset": selected,
        "reason": reason,
        "renderer_version": 1,
        "cost_note": "Local rendering only; no additional external model charge. Local encoding uses compute time.",
    }


def effect_filters(recipe, width, height):
    """Return trusted video filters; scale particle size and density with output."""
    preset = recipe.get("vfx_preset", "none")
    strength = {"low": 0.35, "medium": 0.65, "high": 1.0}[recipe.get("vfx_intensity", "low")]
    filters = []
    if preset == "cinematic":
        filters += [
            f"eq=contrast={1 + 0.05 * strength}:saturation={1 + 0.08 * strength}",
            f"noise=alls={strength * 2}:allf=t+u:all_seed=17",
        ]
    if preset in {"warm_glow", "golden_light"}:
        filters += [
            f"colorbalance=rs={0.06 * strength}:gs={0.025 * strength}:bs={-0.035 * strength}",
            f"eq=brightness={0.025 * strength}:saturation={1 + 0.08 * strength}",
        ]
    if preset == "sacred_embers":
        # Molten-gold & saffron sacred fire embers rising gracefully in hypnotic slow-motion (zero eye fatigue)
        filters += [
            f"colorbalance=rs={0.075 * strength}:gs={0.03 * strength}:bs={-0.045 * strength}",
            f"eq=brightness='0.012+0.018*{strength}*sin(2*PI*t/4.5)':saturation={1 + 0.14 * strength}:contrast={1 + 0.05 * strength}",
        ]
        count = round(16 + 22 * strength)
        for i in range(count):
            c_hex = ("0xffb833", "0xff6e24", "0xffe082")[i % 3]
            glyph = ("•", "✦", "•")[i % 3]
            size = round(height * (0.007 + (i % 4) * 0.0032))
            speed = (15 + (i % 5) * 7) * (height / 1080)
            x = f"mod({(i * 137 + 41) % 997 / 997:.5f}*w+{18 + (i % 3) * 8}*sin(t/{3.8 + (i % 4) * 0.7:.1f}+{i}),w)"
            y = f"mod(mod({(i * 223 + 71) % 991 / 991:.5f}*h-{speed:.3f}*t,h)+h,h)"
            alpha = 0.28 + 0.42 * strength if i % 2 == 0 else 0.20 + 0.32 * strength
            filters.append(
                f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:text='{glyph}':fontsize={size}:fontcolor={c_hex}@{alpha:.3f}:x='{x}':y='{y}'"
            )
        return filters

    if preset == "cosmic_stardust":
        # Shimmering sapphire-silver & pearl stardust with calm celestial nebula pulse (zero eye fatigue)
        filters += [
            f"colorbalance=rs={-0.015 * strength}:gs={0.01 * strength}:bs={0.055 * strength}",
            f"eq=brightness='0.010+0.016*{strength}*sin(2*PI*t/5.2)':saturation={1 + 0.10 * strength}:contrast={1 + 0.04 * strength}",
        ]
        count = round(16 + 22 * strength)
        for i in range(count):
            c_hex = ("0xe6f2ff", "0x9ecaff", "0xffe6a3")[i % 3]
            glyph = ("✦", "•", "✧")[i % 3]
            size = round(height * (0.006 + (i % 4) * 0.0028))
            speed = (8 + (i % 4) * 4) * (height / 1080)
            x = f"mod({(i * 151 + 29) % 997 / 997:.5f}*w+{12 + (i % 3) * 6}*sin(t/{4.4 + (i % 3) * 0.8:.1f}+{i}),w)"
            y = f"mod(mod({(i * 211 + 61) % 991 / 991:.5f}*h-{speed:.3f}*t,h)+h,h)"
            alpha = 0.25 + 0.40 * strength
            filters.append(
                f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:text='{glyph}':fontsize={size}:fontcolor={c_hex}@{alpha:.3f}:x='{x}':y='{y}'"
            )
        return filters

    if preset == "divine_petals":
        # Warm golden aura motes + gently drifting jasmine & rose petals (silky-slow, zero eye fatigue)
        filters += [
            f"colorbalance=rs={0.055 * strength}:gs={0.025 * strength}:bs={-0.03 * strength}",
            f"eq=brightness='0.010+0.014*{strength}*sin(2*PI*t/5.5)':saturation={1 + 0.10 * strength}",
        ]
        count = round(14 + 18 * strength)
        for i in range(count):
            is_petal = i % 2 == 0
            c_hex = ("0xffc2d8", "0xffe08a", "0xfff4d6")[i % 3]
            glyph = "❧" if is_petal else "•"
            size = round(height * (0.010 + (i % 3) * 0.003))
            speed = (10 + (i % 4) * 4) * (height / 1080)
            direction = 1 if is_petal else -1
            x = f"mod({(i * 139 + 53) % 997 / 997:.5f}*w+{14 + (i % 3) * 7}*sin(t/{4.2 + (i % 4) * 0.7:.1f}+{i}),w)"
            y = f"mod(mod({(i * 227 + 89) % 991 / 991:.5f}*h+{direction * speed:.3f}*t,h)+h,h)"
            alpha = 0.24 + 0.34 * strength
            filters.append(
                f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:text='{glyph}':fontsize={size}:fontcolor={c_hex}@{alpha:.3f}:x='{x}':y='{y}'"
            )
        return filters

    if preset in {"warm_glow", "golden_light", "fantasy", "rain", "snow", "petals"}:
        color = {
            "warm_glow": "0xffd8a0",
            "golden_light": "0xffd270",
            "fantasy": "0xd9c5ff",
            "rain": "0xc4dbea",
            "snow": "white",
            "petals": "0xffc2d8",
        }[preset]
        glyph = (
            "|"
            if preset == "rain"
            else ("*" if preset == "fantasy" else ("❧" if preset == "petals" else "•"))
        )
        count = round(10 + 16 * strength)
        size = round(height * (0.014 if preset == "rain" else 0.009))
        for i in range(count):
            speed = (120 if preset == "rain" else 20) * (height / 1080) * (1 + i % 4 * 0.25)
            direction = -1 if preset in {"warm_glow", "golden_light", "fantasy"} else 1
            # Negative mod is normalized so particles exist throughout the frame.
            x = f"mod({(i * 137 + 51) % 997 / 997:.5f}*w+{i % 3 + 1}*t+20*sin(t/3+{i}),w)"
            y = f"mod(mod({(i * 223 + 83) % 991 / 991:.5f}*h+{direction * speed:.3f}*t,h)+h,h)"
            filters.append(
                f"drawtext=fontfile=/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf:text='{glyph}':fontsize={size}:fontcolor={color}@{0.22 + 0.3 * strength:.3f}:x='{x}':y='{y}'"
            )
    return filters
