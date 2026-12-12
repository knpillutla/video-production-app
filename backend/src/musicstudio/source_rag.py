"""Lightweight Primary-Source RAG & Anti-Template Narrative Rotation for YPP-safe editorial depth.

Fetches curated factual extracts from Wikipedia / Wikimedia public APIs (zero API key, $0 cost)
to ground documentaries & historical productions in real dates, architects, inscriptions, and
lesser-known turning points — and rotates consecutive uploads across 5 distinct editorial structures
so a dedicated Documentary or Music Video channel never looks repetitious or templated.
"""

from __future__ import annotations

import re
from typing import Any

import httpx

DOCUMENTARY_STRUCTURES: list[dict[str, str]] = [
    {
        "id": "mystery_turning_point",
        "name": "Mystery & Turning-Point Investigation",
        "opening_hook": "Cold-open on a puzzling physical clue, forgotten inscription, or paradoxical historical question before revealing the full story.",
        "pacing_guide": "Investigative 4-act arc: (1) The Enigma/Clue -> (2) Uncovering the Hidden Mechanism -> (3) The Pivotal Turning Point -> (4) Why It Still Matters Today.",
    },
    {
        "id": "engineering_architecture_deep_dive",
        "name": "Engineering & Architecture Deep-Dive",
        "opening_hook": "Open with an astonishing structural, acoustic, hydraulic, or astronomical feat that still challenges modern engineers.",
        "pacing_guide": "Technical-wonder arc: (1) The Impossible Blueprint -> (2) Materials, Artisans & Craft -> (3) Stress-Test of Centuries -> (4) Living Architectural Legacy.",
    },
    {
        "id": "day_in_the_life_across_centuries",
        "name": "A Day in the Life Across Centuries",
        "opening_hook": "Begin at dawn through the sensory eyes of an ordinary resident (artisan, merchant, musician, or traveler) and cross-cut the same street across eras.",
        "pacing_guide": "Dawn-to-dusk sensory arc: (1) First Light & Morning Rituals -> (2) Noon Trade & Bustle -> (3) Dusk Gathering & Crisis/Change -> (4) Night Reflections & Modern Echo.",
    },
    {
        "id": "unsung_human_biography",
        "name": "Unsung Human Perspective & Craft",
        "opening_hook": "Spotlight a lesser-known builder, patron, chronicler, or community whose decisions shaped the landmark or city from behind the scenes.",
        "pacing_guide": "Human-first arc: (1) The Forgotten Name -> (2) Personal Stakes & Rivalry -> (3) Defining Sacrifice or Breakthrough -> (4) Enduring Imprint on Culture.",
    },
    {
        "id": "chronological_rise_and_legacy",
        "name": "Chronological Rise, Crisis & Rebirth",
        "opening_hook": "Establish the geographic destiny of the place (river, trade pass, coast, or mountain) and trace how geography forged its rise.",
        "pacing_guide": "Sweeping historical arc: (1) Geographic Genesis -> (2) Golden-Age Peak -> (3) Shock/Decline & Survival -> (4) Modern Reinvention.",
    },
    {
        "id": "single_artifact_biography",
        "name": "Biography of a Single Artifact or Inscription",
        "opening_hook": "Zoom in on one surviving physical object, copper-plate grant, coin, or carved stone pillar and unpack an entire empire from that single clue.",
        "pacing_guide": "Micro-to-macro arc: (1) The Surviving Object -> (2) Who Made It & Why -> (3) The World Around It -> (4) What It Proves Today.",
    },
    {
        "id": "one_fateful_day",
        "name": "One Fateful Day That Changed Everything",
        "opening_hook": "Drop straight into a single decisive historical date (a coronation, treaty, siege, discovery, or inauguration) and trace its ripples forward and backward.",
        "pacing_guide": "Flashpoint arc: (1) The Morning of the Event -> (2) Forces Colliding -> (3) The Decisive Hour -> (4) Centuries of Aftermath.",
    },
    {
        "id": "myth_vs_archaeology",
        "name": "Legend vs. Archaeological Evidence",
        "opening_hook": "Open with a famous local legend or popular misconception, then compare it directly against excavations, carbon dating, and primary records.",
        "pacing_guide": "Contrast arc: (1) The Popular Story -> (2) What Excavations Actually Found -> (3) Where Myth Meets Truth -> (4) The Richer Real History.",
    },
    {
        "id": "trade_route_economic_web",
        "name": "Trade Routes, Markets & Global Connections",
        "opening_hook": "Follow a prized commodity (spices, silk, gemstones, steel, horses, or manuscripts) traveling into or out of this place across continents.",
        "pacing_guide": "Network arc: (1) The Prized Good -> (2) Caravans, Ports & Guilds -> (3) Cultural Exchange & Wealth -> (4) How Global Trade Shifted.",
    },
    {
        "id": "water_and_climate_mastery",
        "name": "Water, Monsoon & Environmental Ingenuity",
        "opening_hook": "Reveal how ancient planners tamed extreme heat, monsoon floods, or arid plateaus through stepwells, canals, tanks, and passive cooling.",
        "pacing_guide": "Ecological-engineering arc: (1) The Harsh Landscape -> (2) Ingenious Water/Climate Design -> (3) Sustaining a Metropolis -> (4) Lessons for Today.",
    },
    {
        "id": "art_and_symbolism_decoded",
        "name": "Art, Sculpture & Symbolism Decoded",
        "opening_hook": "Read a famous frieze, mural, musical pillar, or architectural motif like a visual manuscript revealing hidden social and spiritual codes.",
        "pacing_guide": "Visual-decoding arc: (1) The Striking Motif -> (2) Hidden Grammar of the Art -> (3) Master Guilds & Techniques -> (4) Cultural Meaning Preserved.",
    },
    {
        "id": "eyewitness_traveler_chronicle",
        "name": "Through the Eyes of Historical Travelers",
        "opening_hook": "Open with a verified observation from a historical chronicler, ambassador, or traveler who walked these streets centuries ago.",
        "pacing_guide": "Chronicle arc: (1) The Outsider's First Impression -> (2) Courts, Bazaars & Festivals Witnessed -> (3) Hidden Warnings in Their Notes -> (4) Comparing Then vs. Now.",
    },
    {
        "id": "catastrophe_and_resilience",
        "name": "Catastrophe, Abandonment & Resilience",
        "opening_hook": "Contrast the silence of ruins or rebuilt quarters with the dramatic crisis (invasion, flood, earthquake, or shifting river) that tested the community.",
        "pacing_guide": "Survival arc: (1) Signs of the Rupture -> (2) The Crisis Unfolds -> (3) How People Adapted or Rebuilt -> (4) Living Memory & Revival.",
    },
    {
        "id": "soundscape_and_sensory_history",
        "name": "Soundscape, Music & Sensory World",
        "opening_hook": "Immerse the viewer in the acoustics, bells, chants, workshops, and festival rhythms that once defined the atmosphere of this place.",
        "pacing_guide": "Sensory-immersion arc: (1) Acoustic Signature -> (2) Sacred & Civic Spaces -> (3) Festival & Court Culture -> (4) Echoes Still Heard Today.",
    },
    {
        "id": "ancient_meets_modern_living_heritage",
        "name": "Living Heritage: Ancient Blueprint in a Modern City",
        "opening_hook": "Start in the buzzing present-day neighborhood and peel back the layers beneath modern roads, markets, and festivals to expose the ancient foundation.",
        "pacing_guide": "Reverse-archaeology arc: (1) Modern Pulse -> (2) Peeling Back the Layers -> (3) The Ancient Core Revealed -> (4) Guardians Keeping It Alive.",
    },
]

CONCERT_STRUCTURES: list[dict[str, str]] = [
    {
        "id": "backstage_to_encore_doc",
        "name": "Backstage-to-Encore Live Film",
        "opening_hook": "Open with raw backstage soundcheck/instrument tuning tension before walking out into blinding stadium spotlights.",
        "pacing_guide": "Documentary-concert arc: Backstage prep -> Walkout roar -> Tight musician interplay -> Massive full-band encore.",
    },
    {
        "id": "rhythmic_fusion_showcase",
        "name": "Rhythmic Fusion & Solo Showcase",
        "opening_hook": "Cold-open straight on a tight close-up of the lead percussion/signature instrument establishing the groove before revealing the full stage.",
        "pacing_guide": "Musician-spotlight arc: Solo groove intro -> Vocal hook reveal -> Back-and-forth instrument duels -> Explosive unison finale.",
    },
    {
        "id": "crowd_pov_festival_night",
        "name": "Festival Crowd-to-Stage Immersion",
        "opening_hook": "Open from the roaring front-row crowd energy and sweep smoothly onto the elevated stage as the lead singer commands the arena.",
        "pacing_guide": "Anthem-immersion arc: Sea of lights -> Stage command -> Call-and-response chorus -> Confetti & phone-flashlight climax.",
    },
    {
        "id": "intimate_build_to_arena_drop",
        "name": "Intimate Spotlight Build to Arena Drop",
        "opening_hook": "Begin in moody single-spotlight intimacy on the lead vocalist/melodic instrument, then detonate into full-spectrum arena lasers on the beat drop.",
        "pacing_guide": "Dynamic-contrast arc: Minimal spotlight intro -> Layered band entry -> High-voltage drop -> Triumphant full-stage celebration.",
    },
    {
        "id": "kinetic_stage_cinema",
        "name": "Kinetic Multi-Angle Stage Cinema",
        "opening_hook": "Open with a sweeping elevated crane/wide-stage reveal of the entire band in full motion under vibrant geometric neon LEDs.",
        "pacing_guide": "Cinematic-concert arc: Grand establishing reveal -> Rapid beat-synced close-ups -> Mid-song instrumental breakdown -> Sweeping finale bow.",
    },
    {
        "id": "silhouette_to_full_spectrum",
        "name": "Backlit Silhouette to Full-Spectrum Explosion",
        "opening_hook": "Start with dramatic hazy backlit silhouettes of the band against glowing LED beams before front spotlights ignite on the first vocal line.",
        "pacing_guide": "Light-reveal arc: Hazy silhouettes -> Front-light ignition -> High-contrast solo spotlights -> Full-arena strobe climax.",
    },
    {
        "id": "percussion_duel_centerpiece",
        "name": "Percussion-Driven Rhythm Centerpiece",
        "opening_hook": "Anchor the visual rhythm around the drummer/percussionist's hands and rim-lit cymbals, cutting outward to every band member locking into the beat.",
        "pacing_guide": "Pulse-centric arc: Tight drum-kit focus -> Band lock-in -> Mid-track percussion breakdown -> Full-band rhythmic explosion.",
    },
    {
        "id": "front_row_raw_handheld",
        "name": "Front-Row Handheld Raw Concert Energy",
        "opening_hook": "Open with visceral, slightly low-angle on-stage handheld framing right beside the lead singer's microphone as steam/haze drifts through spotlights.",
        "pacing_guide": "Raw-live arc: Up-close mic energy -> Shoulder-level band tracking -> Crowd hands silhouette -> Sweeping stage-edge bow.",
    },
    {
        "id": "vocal_and_band_dialogue",
        "name": "Lead Vocal & Instrumentalist Call-and-Response",
        "opening_hook": "Frame the lead singer turning toward the guitarist/keyboardist in a musical call-and-response interplay across the glowing stage.",
        "pacing_guide": "Interplay arc: Vocal-instrument exchange -> Tight two-shots -> Solo spotlight -> Unified full-band chorus.",
    },
    {
        "id": "twilight_to_neon_night",
        "name": "Open-Air Twilight to Neon Laser Night",
        "opening_hook": "Establish a grand open-air festival stage under deep twilight haze that intensifies into electric magenta/cyan laser beams as the chorus hits.",
        "pacing_guide": "Atmospheric-build arc: Open-air dusk wide -> Warm amber stage glow -> Electric neon chorus -> Fireworks/confetti finale.",
    },
    {
        "id": "unplugged_bridge_contrast",
        "name": "High-Voltage Hook with Intimate Bridge Contrast",
        "opening_hook": "Hit hard with full-band energy right out of the gate, then strip the stage down to one warm spotlight during the bridge before the final explosion.",
        "pacing_guide": "Loud-quiet-loud arc: Explosive opening -> Tight rhythmic verses -> Intimate single-spot bridge -> Stadium-wide final drop.",
    },
    {
        "id": "stage_wing_side_perspective",
        "name": "Stage-Wing Musician's-Eye Perspective",
        "opening_hook": "Shoot from the side wing of the elevated stage looking across the band toward the glowing sea of audience lights stretching into the distance.",
        "pacing_guide": "Side-stage arc: Wing perspective -> Cross-stage profiles -> Lead vocalist command -> Wide crowd-and-band panorama.",
    },
    {
        "id": "anthem_crowd_chorus_build",
        "name": "Anthem Sing-Along & Phone-Lights Crescendo",
        "opening_hook": "Focus on the emotional connection between the lead singer holding the mic out toward the audience and thousands of glowing phone lights rising.",
        "pacing_guide": "Anthem arc: Emotional vocal close-up -> Audience sea of lights -> Band rallying together -> Joyful finale celebration.",
    },
    {
        "id": "cultural_instrument_spotlight",
        "name": "Regional Instrument & Modern Fusion Spotlight",
        "opening_hook": "Highlight the tactile craftsmanship and kinetic energy of the band's signature regional/fusion instrument paired with modern neon stage production.",
        "pacing_guide": "Fusion-craft arc: Instrument macro detail -> Modern stage wide -> Vocal & instrument harmony -> High-energy fusion climax.",
    },
    {
        "id": "grand_finale_celebration",
        "name": "Festival Headliner Grand Celebration",
        "opening_hook": "Open like a headline arena broadcast with sweeping stage lights, rhythmic crowd claps, and every band member locked into a celebratory groove.",
        "pacing_guide": "Headliner arc: Broadcast wide -> Rapid solo highlights -> Peak chorus confetti burst -> Triumphant band wave.",
    },
]

SHORT_FILM_STRUCTURES: list[dict[str, str]] = [
    {
        "id": "ticking_clock_dilemma",
        "name": "Ticking-Clock Dilemma",
        "opening_hook": "Open in medias res with an urgent deadline minutes away and a small obstacle rapidly snowballing into a crisis.",
        "pacing_guide": "Countdown arc: Urgent deadline -> First failed fix -> Escalating complication -> Split-second clever resolution.",
    },
    {
        "id": "comedy_of_misunderstandings",
        "name": "Escalating Comedy of Misunderstandings",
        "opening_hook": "Start with one innocent overheard phrase or wrong assumption that two characters interpret in completely opposite ways.",
        "pacing_guide": "Farce arc: Innocent mix-up -> Double-down lie -> Absurd peak collision -> Hilarious truth reveal.",
    },
    {
        "id": "bottle_episode_tension",
        "name": "Bottle-Episode Single-Room Standoff",
        "opening_hook": "Trap two contrasting personalities in one confined everyday space (elevator, tea stall, waiting room, or office cabin) with an unspoken secret.",
        "pacing_guide": "Pressure-cooker arc: Polite friction -> Accidental slip -> Verbal sparring -> Unexpected truce or twist.",
    },
    {
        "id": "role_reversal_day",
        "name": "Role Reversal & Fish-Out-of-Water",
        "opening_hook": "Force a confident character into someone else's shoes or world where their usual playbook backfires immediately.",
        "pacing_guide": "Reversal arc: Overconfident entry -> Humbling failure -> Improvised adaptation -> Earned humility & humor.",
    },
    {
        "id": "rivals_forced_to_cooperate",
        "name": "Rivals Forced to Cooperate",
        "opening_hook": "Pair two stubborn rivals who must jointly pull off a task before an outside authority catches them both.",
        "pacing_guide": "Reluctant-ally arc: Mutual sabotage -> Common external threat -> Chaotic teamwork -> Grudging respect.",
    },
    {
        "id": "unreliable_braggart_twist",
        "name": "Unreliable Narrator / Braggart Exposed",
        "opening_hook": "Open with a character boastfully narrating their heroic version of events while the visuals quietly show the hilariously awkward truth.",
        "pacing_guide": "Irony arc: Grand boast -> Visual contradiction -> Caught red-handed -> Self-deprecating punchline.",
    },
    {
        "id": "clever_outsmarting_plan",
        "name": "Underdog's Clever Outsmarting Plan",
        "opening_hook": "Establish an unfair bully, pompous boss, or impossible rule, then watch the quiet underdog execute a subtle, multi-step counter-move.",
        "pacing_guide": "Sting arc: Unfair squeeze -> Quiet setup -> Misdirection -> Satisfying tables-turned payoff.",
    },
    {
        "id": "generational_clash_warmth",
        "name": "Generational Clash & Unexpected Common Ground",
        "opening_hook": "Pit old-school wisdom against modern hustle over a concrete everyday decision (a family shop, recipe, gadget, or wedding prep).",
        "pacing_guide": "Heartfelt arc: Stubborn clash -> Both methods tested -> Shared vulnerability -> Modern-meets-traditional bridge.",
    },
    {
        "id": "butterfly_effect_chain",
        "name": "Butterfly-Effect Chain Reaction",
        "opening_hook": "Start with one tiny misplaced object (a key, lunchbox, phone, or envelope) that triggers a domino chain across 3 characters.",
        "pacing_guide": "Domino arc: Tiny slip -> Unintended consequence #1 -> Chaos multiplies -> Full-circle ironic landing.",
    },
    {
        "id": "reverse_chronology_reveal",
        "name": "Reverse-Chronology Mystery ('How Did We Get Here?')",
        "opening_hook": "Open on an outrageous aftermath freeze-frame, then rewind in crisp chapters to reveal the bizarrely logical chain that caused it.",
        "pacing_guide": "Rewind arc: Outrageous aftermath -> 2 hours earlier -> The fateful decision -> Final punchline back in the present.",
    },
    {
        "id": "quiet_slice_of_life_shift",
        "name": "Quiet Slice-of-Life Emotional Turn",
        "opening_hook": "Begin with an ordinary, relatable daily routine that subtly cracks open into an unexpected moment of kindness, courage, or realization.",
        "pacing_guide": "Humanist arc: Relatable routine -> Small disruption -> Unspoken emotional weight -> Warm, resonant closing beat.",
    },
    {
        "id": "accidental_secret_keeper",
        "name": "The Accidental Secret Keeper",
        "opening_hook": "A character accidentally learns a juicy or delicate secret and must act completely normal while everyone around them nearly triggers it.",
        "pacing_guide": "Suspense-comedy arc: Accidental discovery -> Awkward cover-up -> Close call -> Unexpectedly graceful outcome.",
    },
    {
        "id": "dual_perspective_rashomon",
        "name": "Two Sides of the Same 5 Minutes",
        "opening_hook": "Show a tense argument or awkward encounter from Character A's point of view, then replay the key beat revealing Character B's hidden motive.",
        "pacing_guide": "Perspective arc: Side A frustration -> Snap judgment -> Side B hidden context -> Empathy & twist resolution.",
    },
    {
        "id": "moral_bargain_test",
        "name": "The Tempting Shortcut & Moral Test",
        "opening_hook": "Offer the protagonist an easy, seemingly victimless shortcut to solve a real problem — with one hidden ethical catch.",
        "pacing_guide": "Character-test arc: Pressing need -> Tempting shortcut -> Hidden cost surfaces -> Defining choice & payoff.",
    },
    {
        "id": "hidden_talent_under_pressure",
        "name": "Hidden Talent Revealed Under Pressure",
        "opening_hook": "Introduce an overlooked or underestimated character who is forced to step in when the supposed expert freezes or disappears.",
        "pacing_guide": "Breakout arc: Dismissed outsider -> Expert fails -> Reluctant step-up -> Show-stopping competence & stunned room.",
    },
]


def pick_next_narrative_structure(
    production_format: str,
    recent_structure_ids: list[str],
) -> dict[str, str]:
    """Choose a fresh editorial structure not used in recent uploads on this channel."""
    pf = (production_format or "").strip().lower()
    if pf == "concert":
        pool = CONCERT_STRUCTURES
    elif pf.startswith(("movie_", "webseries_", "story_", "comedy_", "skit_")):
        pool = SHORT_FILM_STRUCTURES
    else:
        pool = DOCUMENTARY_STRUCTURES
    recent_set = {str(x).strip() for x in (recent_structure_ids or []) if str(x).strip()}
    for item in pool:
        if item["id"] not in recent_set:
            return item
    # If all 15 were recently used, pick the one used longest ago (least recent)
    for item in pool:
        if not recent_structure_ids or item["id"] != recent_structure_ids[0]:
            return item
    return pool[0]


def fetch_primary_source_dossier(
    topic: str,
    region_or_culture: str = "",
    user_reference_notes: str = "",
    max_chars: int = 4500,
    gemini_api_key: str = "",
) -> dict[str, Any]:
    """Fetch curated factual primary-source research (STRICTLY NO Wikipedia — avoids YPP reused-content flags!).

    Uses user-provided primary notes plus Gemini Google-Search-grounded archival/museum/UNESCO/academic
    research (explicitly excluding wikipedia.org) to supply verified dates, architects, inscriptions,
    and historical context. Returns {"dossier": str, "sources": list[str]}.
    """
    clean_topic = re.sub(r"\s+", " ", str(topic or "")).strip()
    clean_region = re.sub(r"\s+", " ", str(region_or_culture or "")).strip()
    user_notes = str(user_reference_notes or "").strip()

    parts: list[str] = []
    sources: list[str] = []

    if user_notes:
        parts.append(f"USER-CURATED PRIMARY SOURCE NOTES:\n{user_notes[:2200]}")
        sources.append("User-provided primary notes")

    if clean_topic:
        g_key = str(gemini_api_key or "").strip()
        if not g_key:
            try:
                from musicstudio.providers import provider_config

                g_pl = provider_config().platforms.get("gemini")
                g_key = g_pl.api_key.get_secret_value() if (g_pl and g_pl.api_key) else ""
            except Exception:
                g_key = ""
        if g_key:
            query_subject = (
                f"{clean_topic} ({clean_region})"
                if (clean_region and clean_region.lower() not in clean_topic.lower())
                else clean_topic
            )
            research_prompt = (
                f"You are an archival documentary researcher preparing primary-source notes on: {query_subject}.\n"
                f"Use Google Search to gather verified historical, architectural, archaeological, cultural, or economic facts "
                f"from authoritative primary & institutional sources ONLY (UNESCO World Heritage records, museum archives, "
                f"Archaeological Survey / national heritage records, university journals, Britannica, travel chronicles, official archives).\n"
                f"STRICTLY DO NOT use or copy from Wikipedia.\n"
                f"Provide concise bulleted research notes (<= 2200 chars) covering:\n"
                f"1. Verified dates, eras, dynasties/builders, and exact measurements or architectural/engineering details.\n"
                f"2. Lesser-known historical turning points, eyewitness accounts, or cultural origin stories.\n"
                f"3. WHY these facts matter — cause-and-effect impact and living relevance today.\n"
                f"Never fabricate unverified claims; note uncertainty where historians debate."
            )
            body = {
                "contents": [{"parts": [{"text": research_prompt}]}],
                "tools": [{"google_search": {}}],
                "generationConfig": {"temperature": 0.2},
            }
            for _m_id in ("gemini-2.5-flash", "gemini-3.5-flash-lite"):
                try:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{_m_id}:generateContent"
                    with httpx.Client(timeout=25.0) as client:
                        resp = client.post(url, params={"key": g_key}, json=body)
                        if not resp.is_success:
                            continue
                        data = resp.json()
                        cand = (data.get("candidates") or [{}])[0]
                        text_chunks = [
                            str(pt.get("text") or "").strip()
                            for pt in ((cand.get("content") or {}).get("parts") or [])
                            if isinstance(pt, dict) and pt.get("text")
                        ]
                        dossier_txt = "\n".join(text_chunks).strip()
                        if len(dossier_txt) >= 120:
                            parts.append(
                                f"ARCHIVAL & INSTITUTIONAL RESEARCH NOTES ({query_subject}):\n{dossier_txt[:2400]}"
                            )
                            gm = cand.get("groundingMetadata") or {}
                            for ch in (gm.get("groundingChunks") or [])[:5]:
                                web = (ch or {}).get("web") or {}
                                uri = str(web.get("uri") or "").strip()
                                title = str(web.get("title") or "").strip()
                                if uri and "wikipedia.org" not in uri.lower():
                                    sources.append(f"{title} ({uri})" if title else uri)
                            break
                except Exception:
                    continue

    dossier = "\n\n".join(parts)[:max_chars].strip()
    return {"dossier": dossier, "sources": sources}


CONCERT_VENUE_THEMES: list[dict[str, str]] = [
    {
        "id": "beach_sunset",
        "name": "Golden-Hour Coastal Beachfront Stage at Sunset",
        "time_of_day": "Golden Hour / Sunset",
        "visual_setting": (
            "Open-air wooden beachfront concert stage right on golden sand with rolling ocean waves, palm silhouettes, "
            "warm amber-gold sunset sun flare, string fairy lights, and a joyful barefoot beach crowd cheering beneath a glowing coral-gold sky."
        ),
        "lighting_and_atmosphere": "Natural warm golden-hour rim sunlight, lens flare, sea breeze mist, glowing festoon bulbs, zero indoor walls or neon LED screens.",
        "wardrobe_direction": "Breezy coastal sunset festival fashion — relaxed open-collar linen shirts, airy modern resort jackets, flowy contemporary beach-chic silhouettes in sunlit neutrals, coral, and turquoise (no heavy indoor leather or formal wedding attire).",
    },
    {
        "id": "street_daytime",
        "name": "Sunlit Street Festival & Town Square (Daytime)",
        "time_of_day": "Bright Daytime / Late Afternoon Sun",
        "visual_setting": (
            "Open-air raised street-festival stage in a vibrant historic town square during bright afternoon sunlight, "
            "surrounded by colorful fabric buntings, colonial/heritage balconies packed with cheering onlookers, and an energetic daytime street crowd."
        ),
        "lighting_and_atmosphere": "Crisp natural daylight, warm sunbeams, colorful pennant shadows, authentic outdoor acoustic street-party vibrancy, zero dark indoor arena lighting.",
        "wardrobe_direction": "Vibrant contemporary daytime street-festival fashion — crisp casual denim/cotton jackets, trendy modern graphic-free streetwear, sunlit vibrant indie-pop silhouettes.",
    },
    {
        "id": "street_night",
        "name": "Electric Night Street Block Party & Urban Avenue",
        "time_of_day": "Vibrant Nighttime",
        "visual_setting": (
            "Raised open-air street-concert platform along a bustling urban night avenue with rain-slicked asphalt reflections, "
            "warm glowing streetlamps, overhead string lights spanning between historic buildings, and an electric street crowd dancing right up to the stage."
        ),
        "lighting_and_atmosphere": "Warm amber streetlamps, reflections on wet pavement, crisp practical stage spots, urban night bokeh (strictly NO readable text/signage on shops or banners).",
        "wardrobe_direction": "Edgy modern urban night streetwear — structured bomber/leather jackets, sleek dark cargos/trousers, modern metallic accents, high-energy hip-hop/rock/pop night-party fashion.",
    },
    {
        "id": "heritage_fort_dusk",
        "name": "Ancient Heritage Fort & Stone Courtyard at Dusk",
        "time_of_day": "Twilight / Magic Hour",
        "visual_setting": (
            "Grand open-air concert stage nestled inside a centuries-old carved stone fort courtyard with towering sandstone arches, "
            "hundreds of warm flickering oil lamps and golden uplights washing the ancient walls under a deep indigo twilight sky."
        ),
        "lighting_and_atmosphere": "Warm golden architectural uplighting on carved stone, twilight cobalt sky, lantern glow, majestic open-air heritage grandeur.",
        "wardrobe_direction": "Regal contemporary ethnic-fusion concert attire — tailored embroidered bandhgalas/Nehru jackets for men and modern couture silk-fusion concert ensembles for women matching the grand heritage fort atmosphere.",
    },
    {
        "id": "rooftop_skyline",
        "name": "High-Rise Rooftop Skyline Stage at Blue Hour",
        "time_of_day": "Blue Hour / Early Night",
        "visual_setting": (
            "Sleek open-air concert stage atop a panoramic city skyscraper rooftop during blue hour, with glittering metropolitan towers "
            "stretching to the horizon, warm tungsten stage wash lights, and an intimate VIP rooftop crowd."
        ),
        "lighting_and_atmosphere": "Deep sapphire twilight sky, glittering city skyline bokeh, crisp warm-white & amber stage beams, wind-swept rooftop cinema.",
        "wardrobe_direction": "Sleek metropolitan rooftop concert fashion — tailored modern blazers, chic monochrome & metallic evening stagewear, upscale modern club/pop aesthetic.",
    },
    {
        "id": "mountain_sunrise",
        "name": "Misty Mountain Valley Amphitheatre at Sunrise",
        "time_of_day": "Golden Sunrise / Morning Mist",
        "visual_setting": (
            "Open-air terraced amphitheatre carved into a lush green mountain ridge at sunrise, with rolling valleys, drifting morning clouds, "
            "golden sunrays breaking over distant peaks, and an exuberant outdoor festival crowd."
        ),
        "lighting_and_atmosphere": "Ethereal golden sunrise beams cutting through mountain mist, crisp natural morning light, breathtaking panoramic valley backdrop.",
        "wardrobe_direction": "Layered indie-folk outdoor festival fashion — textured overshirts, stylish corduroy/suede jackets, earthy mountain-morning modern layers.",
    },
    {
        "id": "waterfront_pier",
        "name": "Lakeside Waterfront Pier Stage at Sunset",
        "time_of_day": "Sunset / Early Dusk",
        "visual_setting": (
            "Floating wooden concert stage built over a shimmering calm lake beside a lantern-lit waterfront promenade, "
            "reflecting magenta-gold sunset clouds and warm stage lights across the water as crowds cheer along the pier."
        ),
        "lighting_and_atmosphere": "Mirror-like water reflections, glowing paper lanterns, warm sunset horizon, open-air lakeside breeze.",
        "wardrobe_direction": "Chic twilight waterfront festival fashion — airy modern linen/silk-blend shirts, relaxed tailored jackets, elegant breezy contemporary evening silhouettes.",
    },
    {
        "id": "desert_canyon_dusk",
        "name": "Desert Dunes & Red-Rock Canyon Festival at Dusk",
        "time_of_day": "Magic Hour / Starry Dusk",
        "visual_setting": (
            "Open-air desert festival stage framed by dramatic sculpted red-rock canyon cliffs and wind-rippled sand dunes, "
            "warm bonfires glowing in the perimeter, and a starry indigo dusk sky above a mesmerized festival crowd."
        ),
        "lighting_and_atmosphere": "Fiery warm canyon uplights, campfire embers, deep twilight sky, sweeping cinematic desert scale.",
        "wardrobe_direction": "Bold desert-festival boho-rock fashion — structured suede/denim jackets, desert-earth tones with subtle metallic hardware, Coachella-style modern stage attire.",
    },
    {
        "id": "rain_outdoor_festival",
        "name": "Rain-Drenched Open-Air Stadium Festival at Night",
        "time_of_day": "Dramatic Nighttime",
        "visual_setting": (
            "Massive open-air stadium festival stage in a light electric night rain, with dramatic backlit raindrops sparkling like diamonds "
            "in soaring white and gold volumetric spotlight beams above a euphoric crowd with raised hands."
        ),
        "lighting_and_atmosphere": "Backlit shimmering rain streaks, powerful volumetric stadium beams, wet stage reflections, raw cinematic energy.",
        "wardrobe_direction": "High-impact modern stadium rock/EDM festival fashion — sleek dark leather/techwear jackets, bold contemporary stage silhouettes that shine under volumetric stadium lights.",
    },
    {
        "id": "heritage_mill_loft",
        "name": "Converted Heritage Brick Mill & Acoustic Loft",
        "time_of_day": "Warm Evening",
        "visual_setting": (
            "Intimate, high-ceilinged converted 19th-century brick mill loft with towering arched industrial windows, exposed timber beams, "
            "cascades of warm tungsten Edison bulbs, and a passionate close-up live audience."
        ),
        "lighting_and_atmosphere": "Rich warm tungsten glow, cinematic haze, brick & wood textures, authentic Tiny-Desk / Abbey-Road acoustic warmth.",
        "wardrobe_direction": "Smart-casual intimate acoustic loft fashion — relaxed tailored overshirts, vintage-modern denim, warm textured knitwear/jackets.",
    },
    {
        "id": "botanical_glasshouse",
        "name": "Botanical Glasshouse & Garden Pavilion at Golden Hour",
        "time_of_day": "Late Afternoon Golden Hour",
        "visual_setting": (
            "Sun-drenched Victorian botanical conservatory & lush open garden pavilion filled with tropical palms, hanging vines, "
            "warm sunbeams streaming through ornate glass arches, and an enchanted garden-party crowd."
        ),
        "lighting_and_atmosphere": "Dappled golden sunlight through foliage and glass, warm fairy lights, lush emerald and gold natural palette.",
        "wardrobe_direction": "Fresh contemporary garden-party concert fashion — modern botanical-inspired pastels, crisp tailored linen/cotton ensembles, effortlessly stylish daytime-golden-hour look.",
    },
    {
        "id": "cliffside_amphitheatre",
        "name": "Dramatic Coastal Cliffside Amphitheatre at Sunset",
        "time_of_day": "Sunset / Golden Hour",
        "visual_setting": (
            "Stone terraced amphitheatre perched high on a dramatic ocean cliff overlooking crashing surf and an endless golden horizon, "
            "with warm coastal winds and sweeping panoramic views behind the band."
        ),
        "lighting_and_atmosphere": "Epic golden-hour ocean backlight, crisp coastal sky, ancient amphitheatre geometry, soaring live-film look.",
        "wardrobe_direction": "Refined open-air coastal concert fashion — crisp modern flowing jackets, stylish sunset-toned contemporary ensembles.",
    },
    {
        "id": "riverfront_ghat_dusk",
        "name": "Riverfront Steps & Cultural Promenade at Dusk",
        "time_of_day": "Warm Dusk / Early Night",
        "visual_setting": (
            "Open-air cultural concert stage set beside historic stone riverfront steps lined with glowing earthen lamps, "
            "hundreds of floating lights drifting on the dark river, and festive crowds seated along the steps."
        ),
        "lighting_and_atmosphere": "Warm golden diya & lantern reflections on water, festive twilight sky, deeply rooted cultural authenticity.",
        "wardrobe_direction": "Graceful contemporary cultural-fusion concert attire — modern festive kurta-jackets for men and elegant contemporary ethnic-fusion stagewear for women.",
    },
    {
        "id": "drive_in_twilight",
        "name": "Retro Open-Air Highway & Twilight Horizon Stage",
        "time_of_day": "Magenta Twilight",
        "visual_setting": (
            "Open-air desert-highway dusk stage surrounded by vintage classic cars parked in a semicircle with warm glowing headlights, "
            "festoon light poles, and a vivid magenta-violet twilight sky."
        ),
        "lighting_and_atmosphere": "Warm vintage headlight beams, magenta-purple dusk horizon, nostalgic cinema lens flare.",
        "wardrobe_direction": "Retro-modern synthwave concert fashion — sleek leather/varsity jackets, 80s-inspired modern silhouettes, bold twilight-pop accents.",
    },
    {
        "id": "mega_arena_night",
        "name": "Complete Indoor Arena with Neon Lights & Eccentric Atmosphere",
        "time_of_day": "Indoor Night Arena",
        "visual_setting": (
            "Massive complete indoor concert arena with towering overhead lighting trusses, electric neon magenta/cyan/gold volumetric laser beams, "
            "pure abstract geometric neon equalizer & starburst LED stage walls (strictly NO text/letters), dramatic atmospheric stage haze, "
            "spark fountains, confetti cannons, and a roaring packed indoor stadium crowd with raised hands and swaying phone lights."
        ),
        "lighting_and_atmosphere": "High-voltage eccentric neon indoor arena atmosphere, crisp stage rim lights, laser arrays, dramatic volumetric haze, electric live spectacle.",
        "wardrobe_direction": "Bold, sleek MODERN indoor-arena pop/rock/EDM concert fashion — tailored leather/metallic/sequin/structured stage jackets, contemporary designer streetwear & edgy Indo-western silhouettes that pop under neon lasers (strictly modern concert fashion — NO heavy traditional wedding silk sarees or plain white dhotis!).",
    },
]


def pick_concert_venue_theme(db: Any, workspace_id: Any, requested_venue_id: str | None = None) -> dict[str, str]:
    """Select an innovative concert venue/environment, auto-rotating across 15 diverse outdoor/day/sunset/night
    settings so consecutive concert uploads are visually distinct and YPP-safe."""
    req = str(requested_venue_id or "").strip().lower()
    if req and req != "auto":
        for v in CONCERT_VENUE_THEMES:
            if v["id"] == req:
                return v

    used_ids: list[str] = []
    try:
        from sqlalchemy import select as _sq_sel
        from musicstudio.models import CreativePlan

        recent = list(
            db.scalars(
                _sq_sel(CreativePlan)
                .where(CreativePlan.workspace_id == workspace_id)
                .order_by(CreativePlan.created_at.desc())
                .limit(25)
            )
        )
        for p in recent:
            sel = p.selection or {}
            if str(sel.get("production_format") or "").strip().lower() != "concert":
                continue
            vid = str((p.checkpoint or {}).get("concert_venue_id") or sel.get("concert_venue") or "").strip().lower()
            if vid and vid != "auto":
                used_ids.append(vid)
    except Exception:
        pass

    recent_used = set(used_ids[: len(CONCERT_VENUE_THEMES) - 1])
    for v in CONCERT_VENUE_THEMES:
        if v["id"] not in recent_used:
            return v
    return CONCERT_VENUE_THEMES[len(used_ids) % len(CONCERT_VENUE_THEMES)]
