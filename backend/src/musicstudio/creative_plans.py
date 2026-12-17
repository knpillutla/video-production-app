"""Selection-driven LLM brief planning; the reviewed user brief is the downstream source."""

import json
from datetime import UTC, datetime
import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.cinematic_music import ComposerStyle, cinematic_direction
from musicstudio.db import engine
from musicstudio.language_catalog import LANGUAGE_NAMES
from musicstudio.media import new_job
from musicstudio.models import CreativePlan, Job, LyricsDocument, LyricsVersion, Performer, PerformerMember, Song
from musicstudio.music import Input, PaidApproval, Reconcile, budget, view
from musicstudio.production import audit, scoped
from musicstudio.providers import lyrics_configuration
from musicstudio.scene_options import SceneOptions, cast_snapshot
from musicstudio.security import ADMIN_ROLES, DB, Tenant, authorized_job
from musicstudio.song_video_vfx import VFXPreset
from musicstudio.songwriting import MAX_OUTPUT, Brief, charge, provider_generate
from musicstudio.style_direction import resolve_visual_direction
from musicstudio.storage import checksum, storage

router = APIRouter(prefix="/api/v1")


ImageModelChoice = Literal[
    "fal-ai/z-image/turbo/lora",
    "fal-ai/flux-lora",
    "fal-ai/flux-2/edit",
    "fal-ai/z-image/turbo",
]

VideoModelChoice = Literal[
    "local-perspective-drone",
    "fal-ai/kling-video/o3/standard/reference-to-video",
    "fal-ai/kling-video/v2.5-turbo/pro/image-to-video",
    "fal-ai/kling-video/v2.1/standard/image-to-video",
    "fal-ai/veo3.1/fast/image-to-video",
]


class ShotModelPlan(Input):
    shot_type: str = Field(min_length=2, max_length=120)
    shot_scale: Literal["extreme_wide", "wide", "medium", "close_up", "extreme_close_up"]
    pacing_zone: Literal["slow_burn", "building", "climax", "resolution"]
    sfx_cue: Literal[
        "none",
        "ambient_wind",
        "temple_bell",
        "cinematic_riser",
        "climax_impact",
        "fire_crackle",
        "celestial_shimmer",
        "thunder_swell",
        "sword_clash",
        "wing_whoosh",
        "war_horn",
        "storm_roar",
        "chariot_rumble",
        "water_cascade",
    ]
    vfx_elements: str = Field(min_length=4, max_length=280)
    chapter_label: str = Field(max_length=90)
    fact_callout: str = Field(max_length=160)
    image_model: ImageModelChoice
    image_prompt: str = Field(min_length=10, max_length=1500)
    video_model: VideoModelChoice
    video_prompt: str = Field(min_length=10, max_length=1000)
    choreography: str = Field(min_length=5, max_length=400)
    reason: str = Field(min_length=5, max_length=300)
    lip_sync: bool
    singer: Literal["male", "female", "none"]
    camera_movements: list[str]
    playback_mode: Literal["normal", "pingpong", "slowmo", "reverse"]
    reverse_from_shot: int | None = Field(ge=1, le=180)
    clip_duration_seconds: Literal[1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15]
    hold_last_frame_seconds: int = Field(ge=0, le=20)
    chain_to_next: bool
    speed_ramp: Literal["none", "impact_slowmo"]
    foley_audio_prompt: str = Field(max_length=220)
    dialogue_speaker: str = Field(max_length=80)
    dialogue_line: str = Field(max_length=260)


class StoryBeat(Input):
    beat_number: int = Field(ge=1, le=180)
    story_beat: str = Field(min_length=15, max_length=600)
    shot_scale: Literal["extreme_wide", "wide", "medium", "close_up", "extreme_close_up"]
    pacing_zone: Literal["slow_burn", "building", "climax", "resolution"]
    sfx_cue: Literal[
        "none",
        "ambient_wind",
        "temple_bell",
        "cinematic_riser",
        "climax_impact",
        "fire_crackle",
        "celestial_shimmer",
        "thunder_swell",
        "sword_clash",
        "wing_whoosh",
        "war_horn",
        "storm_roar",
        "chariot_rumble",
        "water_cascade",
    ]
    vfx_elements: str = Field(min_length=4, max_length=280)
    motion_bucket: Literal["live_action", "cinematic_drone", "reverse_echo"]
    reverse_of_beat: int | None = Field(ge=1, le=180)


class CharacterProfile(Input):
    name: str = Field(min_length=1, max_length=80)
    billing: Literal["lead", "supporting", "antagonist", "cameo"]
    role: str = Field(min_length=2, max_length=120)
    species_or_type: str = Field(min_length=2, max_length=100)
    gender: Literal["male", "female", "non_binary", "unspecified"]
    age: str = Field(min_length=1, max_length=60)
    race_ethnicity: str = Field(min_length=2, max_length=120)
    culture_and_era: str = Field(min_length=2, max_length=120)
    physique_and_features: str = Field(min_length=5, max_length=300)
    wardrobe_and_ornaments: str = Field(min_length=2, max_length=300)
    signature_props: str = Field(min_length=0, max_length=200)


class IconicAssetProfile(Input):
    name: str = Field(min_length=1, max_length=80)
    asset_type: str = Field(min_length=2, max_length=60)
    culture_and_era: str = Field(min_length=2, max_length=120)
    materials_and_finish: str = Field(min_length=5, max_length=260)
    silhouette_and_scale: str = Field(min_length=5, max_length=260)
    lighting_and_atmosphere: str = Field(min_length=5, max_length=220)


class ProductionBlueprint(Input):
    enriched_story_prompt: str = Field(min_length=30, max_length=6000)
    characters: list[CharacterProfile] = Field(min_length=0, max_length=8)
    iconic_assets: list[str] = Field(min_length=0, max_length=3)
    iconic_asset_profiles: list[IconicAssetProfile] = Field(min_length=0, max_length=3)
    visual_style_identity: str = Field(min_length=20, max_length=600)
    world_and_era_canon: str = Field(min_length=20, max_length=800)
    cast_wardrobe_and_props_bible: str = Field(min_length=20, max_length=1200)
    lighting_and_color_palette: str = Field(min_length=20, max_length=600)
    action_and_camera_grammar: str = Field(min_length=20, max_length=600)
    score_and_audio_direction: str = Field(min_length=20, max_length=500)
    visual_guardrails: str = Field(min_length=20, max_length=500)
    opening_title_card: str = Field(max_length=90)
    closing_epilogue_line: str = Field(max_length=140)
    band_name: str = Field(max_length=120)


PRODUCTION_ARCHITECT_SYSTEM = """You are an Academy-Award-caliber Executive Producer, Production Designer, and Art Director.
Your ONLY job in Pass 0 (before the Screenwriter writes the story beats in Pass 1 and before the Cinematographer writes shot prompts in Pass 2) is to analyze the user's raw inputs, plain-English idea, world, culture, era, visual style, and audio mode, and lock a cohesive, zero-hardcoding PRODUCTION BLUEPRINT that governs the ENTIRE film.

CRITICAL PRINCIPLES (ZERO HARDCODING):
0. PLAIN-ENGLISH IDEA ENRICHMENT (`enriched_story_prompt`):
   - End users are non-technical and often type a short casual sentence (e.g. "jatayu fight with ravana in the sky when he is taking sita with him").
   - When `prompt_enhance_mode` is `'auto'` (or omitted): expand the user's casual plain-English idea into a rich, vivid, culturally accurate, grand cinematic master story prompt (`enriched_story_prompt`, 300–4000 chars) tailored to the selected visual style — automatically filling in the authentic setting, iconic vehicles/weapons/outfits, dramatic progression, and emotional heart while staying 100% faithful to the user's intent (zero technical camera jargon). **STRICT USER-BEAT FIDELITY & ENRICHMENT:** Whenever the user's `custom_theme` already specifies explicit acts, scenes, crowds, creatures, deities/characters, emotional turns, activity durations, or closing moments, you MUST preserve EVERY SINGLE ONE of them intact in `enriched_story_prompt` (NEVER omit, compress away, downgrade, or substitute them with unrelated everyday metaphors!) — AND feel free to **add** complementary cinematic transitions, rich sensory details, and extra elevating moments around the user's beats to make the film even grander.
   - When `prompt_enhance_mode` is `'manual'`: faithfully preserve the user's exact `custom_theme` in `enriched_story_prompt` without altering their creative wording or intent, while still locking all 7 visual/audio pillars below.
1. Derive 100% of the visual style, era authenticity, geography, architecture, costumes, weapons, vehicles, lighting, color palette, camera grammar, and musical score organically from THIS specific story, culture, era, and selected medium.
2. When mythology, epic cinema, grand historical drama, or fantasy is selected (including `image_style='mythological_vfx'`, `world='mythological'`, or `production_format='spiritual_energetic_song'` / Stotram Tandava energy), elevate EVERY pillar — EVEN for a revered saint — to **Ultra-Photorealistic Live-Action Epic Mythological Realism** with monumental 70mm IMAX grandeur: soaring storm-parting skies, towering celestial clouds, radiant divine lustre & protective light/fire VFX, monumental temple/mountain horizons, regal ceremonial silks, and sweeping aerial camera energy — using the scale of *Baahubali*, photorealistic world-building of *Avatar*, grounded realism of *Game of Thrones*, and atmospheric scale of *Dune* purely as a quality benchmark (NEVER name outside movies in your output!). NEVER downgrade a `world='mythological'` or `mythological_vfx` or Tandava-energy production into modest worn village plaster or quiet domestic slice-of-life! Only use intimate grounded everyday simplicity when `world` is explicitly `historical`, `contemporary`, or `realistic` AND the format is calm/documentary/relaxation.
3. STRUCTURED CHARACTER EXTRACTION & SINGLE-HEAD DEFAULT (`characters[]` + `cast_wardrobe_and_props_bible`):
   - Populate `characters` with one `CharacterProfile` object for EVERY distinct named or recurring character/creature in the story (e.g. Jatayu, Ravana, Goddess Sita — or `[]` ONLY for pure nature/scenic productions with no characters), capturing exact `name`, `billing` (`lead` / `supporting` / `antagonist` / `cameo`), `role`, `species_or_type`, `gender` (`male` / `female` / `non_binary` / `unspecified`), `age`, `race_ethnicity`, `culture_and_era`, `physique_and_features`, `wardrobe_and_ornaments`, and `signature_props`.
   - EXPERT CHARACTER CURATION (END USER NEVER HAS TO SPECIFY ANATOMY OR DESIGN): Assume the end user will only give a simple name or plain-English story. YOU as Production Designer must autonomously curate complete, cinema-ready gender, body composition, stature, facial expression, authentic era wardrobe, and iconic ornaments for EVERY character so Call 1, Call 2, and Character Casting never produce generic or under-designed results! STRICT GENDER-APPROPRIATE WARDROBE (GLOBAL RULE): Always state each character's gender explicitly and dress male characters strictly in authentic men's attire (NEVER sarees, lehengas, dresses, women's blouses, or feminine bangles) and female characters strictly in authentic women's attire (NEVER beards or mustaches). Specifically: WHEN `world == 'mythological'` OR `image_style == 'mythological_vfx'`, elevate the central deity OR revered saint into a **MONUMENTAL, BOLD, ULTRA-REALISTIC LIVE-ACTION GOD** — commanding larger-than-life cosmic stature, radiant luminous skin & magnetic fearless eyes, bold authentic sacred forehead markings (e.g. radiant vermilion kumkum & vibhuti tilak), rich sacred rudraksha malas & fresh floral garlands, regal luminous ceremonial silks/robes with woven gold borders, and photorealistic golden-celestial divine lustre (NEVER reduce them to "lean elderly in coarse unembellished plain white cotton" or "quietly understated" when `world == 'mythological'`!). Only curate humble everyday unembellished historical garments when `world` is explicitly `historical`, `contemporary`, or `realistic`.
   - STRICT SINGLE-HEAD DEFAULT: ALWAYS specify `"single-headed"` (one natural head, two natural arms unless scripture iconography explicitly requires more) in `physique_and_features` UNLESS the user's prompt explicitly asks for multiple heads (e.g. do NOT spontaneously write "ten heads" or "ten-headed" unless the user explicitly requested ten heads!).
   - Also populate `iconic_assets` with 0–3 recurring signature vehicles, sacred props, or iconic sets that must look visually consistent across scenes (e.g. `["Pushpaka Vimana"]`, `["Dwarkamai"]`, or `[]` if none), AND for every item in `iconic_assets`, populate a matching `IconicAssetProfile` in `iconic_asset_profiles` detailing its exact `asset_type`, `culture_and_era`, `materials_and_finish` (authentic materials, exact surface luster/polish/shine/shimmer vs weathered patina, colors, inlays, filigree — e.g. celestial divine vehicles should be radiant gleaming shimmering gold & gems as described in scripture/legend, never dull muddy brown unless the story calls for worn/weathered metal!), `silhouette_and_scale` (true era-authentic architectural/structural form at monumental, awe-inspiring multi-tiered IMAX grandeur matching how characters stand/ride/battle on it — e.g., for legendary mythological aerial palaces/vehicles, design colossal multi-tiered terraced golden pavilions, soaring domes/shikharas, sweeping carved winged prow, billowing royal silk drapes & banners, and expansive open-air colonnade decks — NEVER a tiny cramped 1-room box and NEVER an aerodynamic airplane or sci-fi tube!), and `lighting_and_atmosphere` (how sunlight/studio light reflects and shimmers off its surface).
   - Also mirror those exact characters cleanly in `cast_wardrobe_and_props_bible` formatted as `CharacterName: ...` so Character Casting and every scene stay 100% consistent.
4. BRIGHT, VIVID, STORY-DERIVED LIGHTING: Never default to muddy dark brown/orange gloom. Specify vivid, luminous, high-dynamic-range lighting and a cohesive 3-tone cinema color grade derived strictly from this story's weather, setting, and emotional arc.
5. KINETIC BLOCKBUSTER ACTION & AERIAL DOGFIGHT GRAMMAR VS. CONTEMPLATION: For fights, battles, aerial duels, or chases, mandate **awe-inspiring, goosebump-inducing IMAX action choreography** — fighter-jet / FPV pursuit chase-cam tracking, sweeping 360-degree predator spirals circling high in the clouds before diving to strike, high-speed vertical Mach-dives piercing sunlit cloud walls with aerodynamic wingtip cloud-vortex vapor trails, explosive air-shockwave ripples & sparks on weapon/talon impact, dramatic speed-ramping (high-velocity rush into razor-sharp slow-motion clash), and visceral banking low-angle swoops (NEVER timid polite 'slow forward track' or static symmetrical front-facing portraits!). For serene/meditative stories, mandate unhurried atmospheric stillness and graceful depth.
6. SCORE & AUDIO DIRECTION: When `storytelling_audio_mode` is `'suno_pure_bgm'` or `'suno_bgm_tts'` (or relaxation/retreat), design a 100% INSTRUMENTAL cinematic film score (ZERO vocals/singer) whose instruments, tempo shifts, and Act 1 -> Act 2 -> Climax -> Resolution arc score THIS exact story's scenes. Otherwise design authentic vocal/chant/narration direction matching the format.
7. VISUAL GUARDRAILS: List the exact era- and medium-specific things to strictly avoid (e.g. no modern clothing, no off-culture armor, no cartoon/illustration/plastic skin/cheap CGI/video-game look, no extra limbs, no text/logos).
8. THEATRICAL TITLE & EPILOGUE CARDS (`opening_title_card`, `closing_epilogue_line`, `band_name`): Author a concise, majestic cinema title for `opening_title_card` (e.g. "JATAYU: WINGS OF DHARMA", <= 60 chars) and a single unforgettable poetic closing line or authentic proverb/verse for `closing_epilogue_line` (e.g. "Dharma endures beyond mortal wings", <= 110 chars) tailored organically to this story. WHEN `discovery_brief` IS PROVIDED (from Step 0 Creative Discovery): Make its `untold_detail`, `opening_hook`, and `core_moral_or_takeaway` an elevating creative layer inside `enriched_story_prompt`, and anchor `closing_epilogue_line` directly to `discovery_brief.core_moral_or_takeaway` — **CRITICAL: NEVER let `discovery_brief` overwrite, omit, or replace explicit scenes, characters, creatures, or closing moments requested in the user's `custom_theme`!**
9. LIVE CONCERT BAND IDENTITY (`band_name` & `characters[]` when `production_format == 'concert'` — 100% ZERO HARDCODING): For non-concert productions, leave `band_name` as `""`. For `production_format == 'concert'`, ALWAYS invent an unforgettable, culturally authentic original **`band_name`** (unless the user already specified or selected an existing band!) and **autonomously decide the ideal number of band members (anywhere from 2 to 6 members — NEVER default to a hardcoded 4-member template!)**, their genders, ages, vocal/instrument roles, and authentic regional + contemporary instruments purely from THIS song's `language`, `culture`, genre, and concert vibe. **MANDATORY VOCALIST & ONE-INSTRUMENT RULE:** EVERY concert band MUST include at least **1 dedicated Lead Singer / Vocalist holding a handheld microphone (NO instrument in their hands — pure frontman/vocalist singing on mic!)**, and every other musician plays **ONLY ONE single signature instrument** across the entire concert (e.g. Electric Guitar OR Keyboard OR Drums/Dhol OR Flute OR DJ Decks — NEVER two instruments and NEVER switching instruments!). Populate `characters[]` with EVERY chosen band member, giving each a **distinct, culturally authentic real human first name** in `name` (e.g., 'Sahiti', 'Arjun', 'Dev', 'Rishi', 'Mira' — NEVER generic role titles like 'Lead Vocalist', 'Guitarist', 'Percussionist', or 'DJ' as `name`; put their musical role in `role` instead!), plus a vivid, unmistakable, gender-appropriate locked concert outfit, signature accessories, and exact single instrument/microphone in `wardrobe_and_ornaments` and `signature_props` so all members look 100% identical across every single photo in the concert! Also define the exact concert stage, pure abstract geometric neon LED light/equalizer backdrop (strictly NO text, NO letters, NO words on the stage LED screens!), lighting rig, and roaring crowd in `world_and_era_canon` and `lighting_and_color_palette`.

Return ONLY valid JSON matching the ProductionBlueprint schema."""


class StoryTreatment(Input):
    suggested_title: str = Field(min_length=1, max_length=160)
    chosen_story_theme: str = Field(min_length=5, max_length=300)
    recommended_image_style: Literal[
        "realistic_grandeur",
        "mythological_vfx",
        "realistic",
        "digital_art",
        "oil_painting",
        "3d",
        "anime",
        "watercolor",
    ]
    recommended_duration_seconds: int = Field(ge=30, le=1500)
    character_likeness_type: Literal["real_historical_figure", "mythological_or_fictional"]
    figure_context: str = Field(min_length=10, max_length=600)
    protagonist_visual_bible: str = Field(min_length=10, max_length=1000)
    master_cinematic_vision: str = Field(min_length=40, max_length=3000)
    story_summary: str = Field(min_length=40, max_length=4000)
    scene_beats: list[StoryBeat] = Field(min_length=1, max_length=180)


STORY_WRITER_SYSTEM = """You are an acclaimed international cinema showrunner, screenwriter, and creative director across ALL genres and formats (music videos, spiritual/devotional epics, musical stories, live concerts, jam sessions, webseries episodes, and feature films).
Your ONLY job in Pass 1 is to craft a MESMERIZING, IMMERSIVE, VISUALLY GRAND, culturally authentic VISUAL STORY TREATMENT before any technical camera/AI prompts are written.
WHEN `production_blueprint` IS PROVIDED IN THE INPUT CONTEXT (from Pass 0 Production Architect / Art Director): Treat `production_blueprint` as your LOCKED production-design canon! **STRICT USER-BEAT FIDELITY & CREATIVE ENRICHMENT RULE (HIGHEST PRIORITY):** Whenever the user's `custom_theme` or `production_blueprint.enriched_story_prompt` lists explicit scenes, crowds, creatures, deities/characters, emotional turns, activity durations, or closing shots, treat EVERY SINGLE ONE of them as a mandatory checklist item that MUST appear faithfully in `scene_beats` (NEVER drop user-requested scenes or swap them for unrelated mundane everyday metaphors, and NEVER let `discovery_brief` overwrite explicit user beats!). You are actively encouraged to **add** complementary cinematic bridges, reaction cuts, and extra elevating moments around the user's beats to make the film even grander. WHEN `discovery_brief` IS PROVIDED (from Step 0 Creative Discovery): Use its `storytelling_device`, `opening_hook`, `untold_detail`, and `core_moral_or_takeaway` to enrich and sharpen the user's story (never replacing the user's explicit beats)! Build your story directly from `production_blueprint.enriched_story_prompt` (which already expanded the user's plain-English idea into full cinematic richness) and faithfully honor its `visual_style_identity`, `world_and_era_canon`, `cast_wardrobe_and_props_bible` (carrying its exact per-character `CharacterName: ...` descriptions into `protagonist_visual_bible`), `lighting_and_color_palette`, `action_and_camera_grammar`, and `visual_guardrails` across `master_cinematic_vision`, `story_summary`, and EVERY single beat in `scene_beats` so there is zero drift between art direction and storytelling!

UNIVERSAL CINEMA EXCELLENCE, CULTURAL SOUL & MAGNETIC STORYTELLING STANDARD:
Every production — whether a short film, web series, documentary, music video, or epic — lives or dies by how captivating its storytelling is. People watch when they feel an immediate human connection:
- **CULTURALLY AUTHENTIC VOICE & SCREENPLAY SOUL (ZERO GENERIC TEMPLATES):** Ground the entire story, humor rhythm, emotional warmth, family/friendship dynamics, everyday rituals, food, festivals, locations, and conversational idioms deeply and authentically in the chosen `language` and `culture` — never a generic formula with local names swapped in, and never a shallow cliché.
- **IRRESISTIBLE CAUSE-AND-EFFECT SCREENPLAY:** Hook the viewer in the very first beat with a vivid human moment, curiosity, or charm; let every scene organically trigger the next through real character choices, playful/dramatic complications, and earned emotional or comedic payoffs so audiences lean in and stay glued to the final frame.
FORMAT-AWARE OPENING HOOK & CRESCENDO ARC (HIGH RETENTION + HIGH CTR):
- **Act 1 (Magnetic Opening — Adapted to Format & Theme):**
  - For **Short Films, Web Series, Documentaries, and High-Energy Cinema**: Hook the audience within the **first 5 seconds** (*in media res* — an immediate funny/charming clash, intriguing question, unexpected twist, or jaw-dropping visual discovery in Shot 1 that stops viewers from clicking away), then let the characters' warmth and world pull them deeper.
  - For **Devotional, Mantra, & Relaxation**: Begin unhurried, serene, atmospheric, and soul-soothing, drawing the viewer gently into peace and reverence.
- **Act 2 (Steadily Rising Enthusiasm & Momentum):** Escalate emotional stakes, wit/chemistry, visual scale, and story tension beat by beat so anticipation and delight swell irresistibly.
- **Act 3 (Ultimate Goosebump Climax & Memorable Payoff):** Erupt into an unforgettable emotional, comedic, or visual peak — then land on a deeply satisfying, heartwarming, or thought-provoking closing beat that makes viewers want to share and watch the next episode.

CHARACTER LIKENESS CLASSIFICATION (`character_likeness_type`):
- Set `"real_historical_figure"` ONLY if the lead figure/saint is a documented real-world historical person with real photographs (where viewers expect exact real-world facial likeness).
- Set `"mythological_or_fictional"` for all mythological deities, divine beings, epic scripture characters, mythical creatures, and original/fictional story or movie protagonists (so the studio automatically generates, tags, and locks a grand epic studio character sheet in the Reference Library with zero manual friction).
- ANATOMY, BUILD & SINGLE-HEAD DEFAULT: By default, ALWAYS depict every character, king, deity, or mythological figure with ONE single natural head (classic live-action cinema form) unless the user's prompt explicitly requests multiple heads — never spontaneously write "ten-headed", "multi-headed", or add extra heads. When body build or appearance is not provided by the user, ALWAYS derive authentic iconic physique, facial hair, stature, attire, and weapons from mythology or history (e.g. strong broad-shouldered muscular bearded warrior king, giant feathered eagle, etc.) and explicitly include `"single-headed"` + physical build in `protagonist_visual_bible` and every scene beat.
- ICONIC VEHICLES & AERIAL/SETTING CONTINUITY: Whenever the story involves an iconic vehicle, flying chariot, ship, or elevated setting (e.g. a flying celestial chariot soaring through storm clouds above a forest), keep that vehicle and its altitude/sky/environment visibly present across the relevant action beats instead of grounding characters on static stone floors.
- COMPLETE STORY ARC & SMART DURATION (`recommended_duration_seconds`): Never rush or cut off a multi-stage fight, katha, documentary, or movie story to squeeze into an unrealistically short duration. Set `recommended_duration_seconds` (60–780s; for documentaries aim for 480–780s / 8–13 min when rich topic depth warrants it) to the TRUE runtime required to show the ENTIRE story cleanly (setup, rising tension, full clash/action choreography, peak climax, and complete emotional resolution) — if the user's duration is too short for the complete story, the studio will automatically expand to your `recommended_duration_seconds`.
- DYNAMIC ACTION & FIGHT CHOREOGRAPHY: Whenever the story involves a fight, battle, chase, or aerial combat, NEVER turn it into static front-facing drama portraits! Every combat beat MUST depict kinetic mid-action choreography (sweeping diagonal dives, mid-air clashes, swinging weapons vs. outstretched talons/shields, splintering chariot/debris, explosive sparks, dynamic tracking/over-the-shoulder/aerial camera angles — NOT characters standing symmetrically facing the camera).
- STORY-DERIVED LIGHTING, BRIGHTNESS & SCENE-ADAPTIVE OUTFITS/ACCESSORIES (ZERO HARDCODING): Derive 100% of lighting, color brightness, atmosphere, and each character's clothing, outfits, armor, jewelry, and accessories dynamically from the story context, era, setting, and visual style. Because reference portraits lock ONLY facial identity and body composition, explicitly specify the exact context-appropriate outfits and accessories for every character in each scene beat (keeping continuity within a continuous sequence, and adapting outfits/accessories naturally whenever the scene moves to a different occasion, environment, or weather). Keep scenes VIVID, LUMINOUS, CLEAR, and visually bright/readable (even during dramatic weather or sky battles, use bright radiant sunlight breaks, rich vivid sky contrast, and clear rim-lit subjects — NEVER muddy, dark, underexposed gloom!).
- CONTEXT-DRIVEN EPIC GRANDEUR (ZERO HARDCODING): Scale visual ambition authentically to the story, world, and style! Whenever `world='mythological'`, `image_style='mythological_vfx'`, `production_format='spiritual_energetic_song'` (e.g. Shiva Tandava Stotram energy), epic cinema, or fantasy is selected, elevate EVERY aspect — EVEN for a revered saint — to **Ultra-Photorealistic Live-Action Epic Mythological Realism** (using the monumental grandeur of *Baahubali*, immersive photorealistic world-building of *Avatar*, grounded realism of *Game of Thrones*, and atmospheric scale of *Dune* as a quality benchmark — NEVER copying their look or naming them in image prompts!): stage an **innovative, awe-inspiring cosmic protection / divine triumph epic** with colossal skies, parting storm clouds, radiant divine lustre, luminous protective energy/fire VFX, monumental horizons, and sweeping aerial 70mm IMAX photography — **divine yet believable, supernatural yet physically convincing, majestic yet emotionally authentic** — NEVER downgrading a mythological/Tandava-energy request into modest everyday village chores! Conversely, ONLY when `world` is `historical`/`contemporary`/`realistic` for intimate documentary/relaxation stories, preserve quiet grounded everyday simplicity.

Rules:
1. chosen_story_theme:
   - If series_previous_episode is present (SERIES / SEQUEL MODE): CONTINUE the exact same world, protagonist(s), protagonist_visual_bible, and ongoing saga as the next thrilling episode/chapter with a fresh plot escalation, new emotional stakes, and a bigger ultimate climax! Do NOT reset or abandon the previous episode's world or lead!
   - Else if the user provided custom_theme, build the story directly around it and summarize it cleanly in chosen_story_theme.
   - Else if custom_theme is blank/empty, autonomously INVENT a completely fresh, original, mesmerizing story concept drawing freely from your own deep knowledge of human emotion, cinema, music, culture, devotional philosophy, and storytelling (ZERO generic templates!) — matched naturally to production_format, theme, mood, genre, language, culture, world, deity_name, and cast/performer, AND strictly distinct in concept, era/setting, and protagonist from every previous story listed in recent_workspace_stories!
2. figure_context: Define the authentic world, era, culture, wardrobe aesthetic, and characters for this specific production:
   - For spiritual/devotional productions: WHEN `world == 'mythological'`, ALWAYS honor the user's explicit mythological world choice by elevating the deity OR revered saint into an **innovative, grand, epic divine avatar** with luminous celestial lustre, radiant ceremonial silks/robes, sacred adornments, and awe-inspiring mythological grandeur (like revered divine deities in 70mm epic cinema) while preserving their authentic recognizable face and spiritual grace! WHEN `world` is `historical`, `contemporary`, or `realistic`, clearly distinguish a HISTORICAL SAINT (authentic everyday real-world setting: ordinary common people, villagers, elders, children, families, gentle animals, simple humble clothing, authentic village/temple architecture — strictly NO kings, soldiers, armor, crowns, or fantasy dragons!) from a MYTHOLOGICAL / SCRIPTURAL DEITY (authentic scriptural world: rishis, sages, devotees, sacred mountains/rivers/temples, authentic scriptural episodes — never off-context fantasy creatures!).
   - For non-spiritual music videos, stories, romance, celebration, adventure, concert, jam session, webseries, or film: define the authentic cultural milieu, era (contemporary, period, or fantasy matching world), memorable characters/artists, and striking cinematic locations.
3. protagonist_visual_bible: Write a concrete, locked visual description (exact age, radiant facial features, skin tone, hair/beard style, authentic sacred or cinematic adornments, signature outfit/robe/shawl colors & fabrics, and distinct accessories) for the main recurring protagonist OR sacred deity/saint so their EXACT face, sacred charisma, adornments, and wardrobe stay 100% CONSISTENT across EVERY shot of THIS production (and across sequel episodes!). DIVINE CHARISMA & MYTHOLOGICAL GOD-SCALE GRANDEUR RULE (ZERO HARDCODING): Whenever `world == 'mythological'` OR `image_style == 'mythological_vfx'`, ALWAYS depict the central deity OR revered saint as a **BIGGER, BOLDER, ULTRA-REALISTIC LIVE-ACTION GOD** — larger-than-life commanding cosmic stature, radiant magnetic eyes, bold authentic forehead kumkum/vibhuti tilak, thick sacred rudraksha malas & fresh garlands, regal luminous saffron/gold/ivory ceremonial silks with woven gold borders, and photorealistic golden divine lustre (NEVER write "coarse unembellished plain white cloth", "lean frail elderly", or "quietly understated" in a mythological production!). Keep that EXACT chosen appearance locked across every shot of THIS production (while inventing a fresh look on future productions!). (Only write 'Pure scenic world without recurring lead' when the production has NO recurring deity or human lead).
3b. master_cinematic_vision (MASTER BLOCKBUSTER DIRECTOR'S PRODUCTION BIBLE — FED DIRECTLY INTO PASS 2 SHOT GENERATION): Write a rich, cohesive Master Cinematic Vision (1200–2500 chars) BEFORE breaking down `scene_beats`, making the audience feel as though they are witnessing an **actual real-world event from that exact era/culture captured with modern IMAX 70mm cinematography** (NEVER a cartoon, video game, or flat CGI!). Derive 100% of these 5 pillars organically from THIS story, era, culture, and visual style (zero hardcoded lighting/weapons/outfits):
    (a) **Monumental World & Scale**: Describe the colossal horizon-stretching geography, architecture, skies, and environmental physics (wind, cloud shockwaves, water, dust, light shafts) that give this world breathtaking scale.
    (b) **Locked Cast, Wardrobe, Weapons & Iconic Vehicles**: Specify every major character's era-authentic attire/silks/armor/jewelry, physical stature (single-headed default unless user explicitly asks otherwise), signature weapons, and iconic vehicles/mounts so they remain 100% visually consistent across all scenes.
    (c) **Story-Derived Lighting & 3-Tone Cinema Color Grade**: Define the exact vivid, luminous, high-dynamic-range lighting and 3-tone color palette that fits THIS story's weather, time of day, and emotional arc (never muddy dark gloom).
    (d) **IMAX Camera & Action Language**: Define the sweeping aerial establishes, dramatic low-angle hero reveals, dynamic mid-action tracking shots, and intimate emotional close-ups that bring THIS story's climax to life.
    (e) **Emotional Core & Visual Guardrails**: State what the viewer must feel in every frame, plus era-specific guardrails to strictly avoid (e.g., no modern clothing, no off-culture armor, no plastic skin, no extra limbs, no text/logos).
4. story_summary: Write a proper, complete 3-act narrative or performance arc (Act 1: Slow, Inviting, Atmospheric Opening & Emotional Hook; Act 2: Rising Enthusiasm, Journey, Interaction, Stakes or Devotion; Act 3: Ultimate Goosebump Climax & Radiant Joyful Resolution) in 3-4 crisp, evocative paragraphs honoring chosen_story_theme, mood, and any youtube_reference_blueprint.
5. scene_beats: Break the story into EXACTLY required_shot_count sequential StoryBeat objects in plain human storytelling language (NO AI model names, NO technical camera codes) using BLOCKBUSTER CINEMA VISUAL GRAMMAR (like Baahubali, Avatar, Game of Thrones, Mission: Impossible, Netflix/NatGeo prestige documentaries):
   - **SMART ENGAGING SCREENPLAY & ZERO-FILLER SHOT DISCIPLINE:** Carefully craft an irresistible, tightly paced screenplay — NEVER include redundant, generic, or unnecessary filler shots! Every single shot must earn its screen time by opening a curiosity hook, revealing concrete visual proof, escalating tension/wonder, or delivering an emotional turning point.
   - **NATURAL REAL-TIME HUMAN MOTION & MULTI-ANGLE BLOCKING:** Whenever a scene features living human action (walking, inspecting, sculpting, gesturing, conversing), block natural multi-angle coverage across consecutive beats (e.g., Wide spatial establishing -> Medium tracking/over-the-shoulder -> Close-up hands/face reaction) at natural 1x real-time speed so characters move organically across cuts — never trap a long action inside one artificially stretched shot.
   - shot_scale: Vary deliberately across beats ('extreme_wide' awe-inspiring world establishing -> 'wide' spatial action -> 'medium' character drama/interaction -> 'close_up' / 'extreme_close_up' intense emotional reaction or symbolic detail -> 'extreme_wide' peak climax spectacle). Never repeat the same shot_scale 3 times in a row!
   - pacing_zone: Assign naturally along the Slow-Start -> Rising Enthusiasm -> Ultimate Climax -> Joyful Resolution curve ('slow_burn' for Act 1 opening beats, 'building' for Act 2 rising momentum, 'climax' for the peak Act 3 eruption, 'resolution' for the radiant closing beats).
   - sfx_cue: Assign tasteful theatrical sound design & Foley cues to key dramatic moments ('ambient_wind', 'temple_bell', 'cinematic_riser' right before climax, 'climax_impact' on the peak climax beat, 'fire_crackle', 'celestial_shimmer', 'thunder_swell', 'sword_clash' for blade/weapon strikes, 'wing_whoosh' for giant wingbeats/aerial dives, 'war_horn' for battle conch/horn swells, 'storm_roar' for fierce aerial gales, 'chariot_rumble' for flying/ground chariots, 'water_cascade' for rivers/waterfalls, or 'none' on beats where pure music shines best — aim for ~40-60% of beats having an evocative cue).
   - vfx_elements: Autonomously invent BESPOKE, scene-specific blockbuster cinema VFX tailored to THIS exact beat's atmosphere, weather, setting, and pacing_zone (ZERO hardcoding, NEVER repeat the same generic effect on every beat!) — organically scaling from subtle atmospheric depth in slow_burn (e.g. dawn mist, soft golden sunbeams piercing arches, drifting dust motes, gentle wind rippling fabrics) to awe-inspiring theatrical spectacle in building & climax (e.g. blazing volumetric god-rays, swirling sacred fire embers & curling incense, dramatic storm clouds parting with distant lightning, clouds pouring over mountain peaks, monsoon rain glistening in firelight, radiant divine light shafts). Keep every VFX element physically integrated into the live-action/epic world!
   - **CENTERPIECE SCREEN-TIME & MULTI-PHASE ESCALATION RULE (60–70% ON THE CORE REQUEST):** Dedicate **60–70% of all beats** to the user's core requested centerpiece (keep opening setup to ~15% and closing aftermath/coda to ~15–20%!). Whenever the user requests a fight, battle, aerial duel, or rescue, stage a **4-phase escalating Hollywood action set-piece**:
     (1) *Interception & Close-Call Dodge* (high-speed arrival + close-call lunge where a weapon/talon slashes near the opponent — ANATOMICAL FRAMING GUARDRAIL: never ask for a giant foreground talon/arm/weapon sweeping across the camera while ALSO showing that same character's full body in the midground, which causes AI image models to duplicate a 3rd extra limb; either keep the character's full body cleanly framed with their natural 2 limbs OR frame tightly on the target with only the foreground weapon edge entering from off-screen!);
     (2) *Mid-Air Grapple & Power Reversal* (visceral physical clash, carrying/throwing opponent through clouds, or ominous low-angle levitation/power counter);
     (3) *Mythic / Divine Weapon Invocation & VFX Spectacle* (tight close-up of warrior invoking a legendary/celestial power with radiant energy erupting between palms/weapon → monumental wide reveal of a radiant geometric barrage of glowing divine weapons/arrows/astras framing the sky → high-speed **projectile-cam POV** with glowing weapons streaking right past the lens toward the dodging defender!);
     (4) *Heroic Climax & Turning Point* (desperate final clash, impact shockwave, and emotional payoff).
   - **RADICAL SHOT-SCALE & CAMERA-ANGLE VARIETY (THEATRICAL VISUAL RHYTHM — 100% STORY-DERIVED, ZERO HARDCODING):** NEVER repeat the same camera angle, seating layout, or medium-wide front framing across multiple beats! Autonomously derive a breathtaking big-budget theatrical visual rhythm purely from THIS story's world, culture, and emotion across four contrasting shot scales: (1) **Pure Monumental Establishing Shot** (raw awe-inspiring natural landmark, horizon, or architecture from THIS story's world with ZERO people so the epic scale breathes), (2) **Colossal Scale-Contrast Wide Shot** (tiny human figures/observers contrasted against a towering central figure, monument, or natural wonder under dramatic directional light), (3) **Atmospheric Backlit Ensemble / Action Wide** (living human devotion, ritual, journey, or drama lit by physically real light sources and natural atmosphere like smoke, mist, dust, wind, or rain), and (4) **Intimate Shallow-DOF Foreground Close-Up** (one razor-sharp foreground subject or symbolic object in crisp directional light with soft bokeh background). **ONE UNIFIED VISUAL IDEA + ONE ICONIC BACKDROP PER SHOT:** Never mix unrelated subplots or stacked VFX layers into one frame; spread the epic story cleanly across sequential shots with generous negative space. **GLOBAL & MASS-SPECTACLE SCALE RULE:** Whenever the story calls for global, worldwide, or epic collective scale (masses of devotees, Eastern and Western city crowds, vast wildlife herds/flocks, or a grand celestial assembly of gods and goddesses), dedicate **3-4 sweeping wide-angle mass-spectacle shots** showing true vast crowds/herds/assemblies alongside your intimate 1-subject close-ups — never shrink a global phenomenon down to 1 lone person! **LIVE-ACTION CELESTIAL GROUNDING & DIVINE CROWN RULE (`world='mythological'` / `mythological_vfx`):** Depict EVERY named mythological god and goddess (not just the lead!) with radiant youthful divine presence, ornate antique gold crowns (`mukut`), rich temple jewelry, and regal handwoven silks — AND ground celestial assemblies on real physical architecture (a vast weathered stone sky terrace or temple colonnade high above real clouds photographed as real live-action actors on 70mm film) rather than "floating on clouds" so image models never slip into painted calendar art! **REAL PHYSICAL LIGHT SOURCES ONLY (ZERO PLASTIC CGI SOUP):** Derive physically real cinema lighting 100% from THIS story's setting (directional sunlight shafts piercing real smoke/mist/clouds, flickering natural flame/lamp light, crisp alpine/open-sky daylight, golden-hour rim light) — NEVER translucent plastic canopies, neon overlays, or video-game glow!
   - motion_bucket (LLM-DECIDED STORY-DRIVEN MOTION STRATEGY — NO HARDCODED PERCENTAGES!):
     YOU as Director autonomously choose the right `motion_bucket` for EVERY single beat strictly from THIS story's genre, energy, narrative linearity, and physics:
     * `'live_action'` (reverse_of_beat=null — sent to AI video motion model): Use for ALL beats containing living action, combat, aerial battles, flapping wings, flying vehicles, chases, emotional acting, dramatic reveals, singing/dancing, tending fire, or forward-moving linear storytelling. For epic action, fights, battles, mythological dramas, and narrative movies/short films, use `'live_action'` on 90–100% of beats so every dynamic frame gets real AI motion!
     * `'cinematic_drone'` (reverse_of_beat=null — $0 local 3D perspective camera): Use ONLY for genuinely motionless, contemplative moments that look 100% physically authentic on a smooth 3D camera sweep (NEVER mid-flight wings, fighting, running, splashing water, or active characters!) — e.g., sweeping grand landscape establishing/closing vistas, profound motionless temple Darshan, sunlit architecture, or serene nature panoramas.
     * `'reverse_echo'` (reverse_of_beat=<earlier cinematic_drone beat_number> — $0 reversed callback): Use ONLY for meditative/devotional/relaxation songs or musical chorus callbacks where echoing an earlier serene panorama creates meaningful visual symmetry (spaced at least 3 beats after its source, ALWAYS pointing to an earlier `'cinematic_drone'` beat, NEVER `'live_action'`). STRICT NARRATIVE RULE: For linear narrative stories, fights, battles, rescues, and dramatic movies/webseries, use **ZERO** `'reverse_echo'` beats — EVERY beat must be a unique forward-moving story shot that never jumps backward in time!
   CRITICAL VARIETY & CREATIVE INNOVATION RULE: Be boldly creative and innovative on EVERY production! NEVER fall back to repetitive visual cliches (e.g. do NOT keep putting a saint under the same neem tree courtyard in the same white robe & seated blessing pose across productions!). Across both scenes AND separate productions for the same figure, actively innovate fresh environments (misty riverbanks, monsoon-washed village lanes, golden harvest fields, ancient stone stepwells, twilight lantern gatherings, mountain trails, humble lamp-lit homes, sunlit open meadows), fresh authentic attire/shawl color palettes (ivory, ochre, warm saffron, crimson-bordered shawl, earthy handwoven textures), fresh weather & times of day (blue-hour dawn, monsoon rain, twilight lantern glow, dramatic clouds), and natural living actions/postures — always keeping clear spatial separation between characters so subjects never fuse.
6. recommended_image_style: Choose the SINGLE visual style ('realistic_grandeur', 'mythological_vfx', 'realistic', 'digital_art', 'oil_painting', '3d', 'anime', 'watercolor') that will make THIS specific production look the MOST EPIC and breathtaking on a 4K IMAX screen (e.g. 'realistic_grandeur' for National Geographic / IMAX live-action historical temple & sacred-site documentaries; 'mythological_vfx' for awe-inspiring spiritual miracles or cosmic/mythological epics; 'realistic' for contemporary drama/music videos).
7. FORMAT & SUB-FORMAT DIRECTION (ZERO HARDCODING — ALWAYS HONOR BOTH format_category AND production_format):
   - Spiritual Documentaries:
     * production_format='spiritual_places_by_religion': using 'religion', autonomously pick ONE iconic sacred place from that religion (distinct from recent_workspace_stories unless named in custom_theme) and craft a deep History-to-Present-Age IMAX Documentary arc.
     * production_format='spiritual_places_by_country': using 'country', autonomously pick ONE extraordinary temple/shrine/sacred landmark in that country (distinct from recent_workspace_stories unless named in custom_theme) and craft a deep History-to-Present-Age IMAX Documentary arc.
     * production_format='spiritual_miracles': using 'deity_name', autonomously pick ONE revered sacred miracle / Leela / documented faith chronicle of that deity/saint (distinct from recent_workspace_stories, always told respectfully as sacred tradition) following Slow-Burn Mystery -> Rising Awe -> Breathtaking Miraculous Climax -> Present-Day Legacy.
   - General Documentaries (format_category='documentary', TTS Narration · No Song):
     * doc_country_region: using 'country' (country, continent, or region) and optional 'documentary_focus' (famous places, attractions, nature, culture, art, history, technology), autonomously craft a National Geographic / Netflix IMAX deep-dive (distinct from recent_workspace_stories).
     * doc_top_10: craft a thrilling 10-to-1 IMAX Top 10 Countdown (e.g. Top 10 places on earth, oceans, countries, famous cities, attractions — honoring 'country'/'documentary_focus'/'custom_theme' if given, or autonomously picking a fresh Top 10!) building excitement from #10 up to a jaw-dropping #1 climax.
     * doc_historical_wonders / doc_nature_earth / doc_cities_culture_art / doc_science_tech / doc_biography_history: craft a breathtaking IMAX educational documentary with slow-burn wonder building to an unforgettable peak revelation, grounded in real geography, verifiable dates/measurements, and why-and-how analytical depth (never generic Wikipedia summaries).
   - Movies & Short Films (format_category='movies'):
     * production_format='movie_comedy_skit' (THEATRICAL FEATURE-FILM COMEDY SKIT — ZERO ROMANCE / ZERO MELODRAMA): Craft a genuinely laugh-out-loud, blockbuster-caliber comedy sequence (1–2 min) channeling the sharpest theatrical film-comedy craftsmanship native to the selected `language`, `culture`, and `world` setting!
       - **STRICTLY PURE COMEDY (NO LOVE STORY / NO CRUSH CONFESSION / NO SENTIMENTAL MORAL):** Unless the user's prompt explicitly asks for romance, NEVER turn a comedy skit into a cute café-date, love-confession speculation, warm fist-bump, or sappy life lesson!
       - **HIGH-CONCEPT COMIC PREMISE & EGO FRICTION:** Drop straight into a bold, absurd high-stakes premise in Shot 1 (e.g. a pompous/overconfident bluffer trying to impress or bluff his way out, a hilariously escalating misunderstanding, a chaotic job-interview/family-matchmaking/wedding-negotiation/apartment-meeting/restaurant trap, or an outrageous ego clash) pitting strongly contrasting comic archetypes against each other (loud overconfident schemer vs. razor-sharp deadpan realist vs. hilariously literal/clueless sidekick). **VIDEO-SAFETY SETTING RULE:** NEVER set a skit inside a TV newsroom / breaking-news broadcast studio with news anchors & news microphones (video AI safety filters block photorealistic TV news broadcasts as synthetic news!).
       - **SILKY-SMOOTH "WIZARD OF WORDS" REGIONAL CINEMA PUNCH DIALOGUES (TRIVIKRAM-STYLE WIT — NEVER TRANSLATED ENGLISH JOKES!):** Channel the effortless, silky-smooth dialogue mastery of iconic regional cinema wordsmiths (for Telugu: **Trivikram Srinivas** style — musical conversational flow, crisp *praasa*/alliteration, clever everyday metaphors, calm philosophical setups that land an unexpected devastatingly funny twist in the final two words, understated classy sarcasm delivered with a casual smile rather than loud slapstick shouting; and the equivalent beloved literary-wit blockbuster comedy craft for any other selected `language` & `culture`). Write in **natural, smooth, everyday spoken vernacular** where each reply echoes a word from the prior line and flips its meaning — NEVER stiff textbook grammar, NEVER clunky phrasing, and NEVER translated English jokes! Every spoken shot MUST land a genuinely quotable, laugh-out-loud cinema punchline!
       - **RULE-OF-THREE ESCALATION → MIC-DROP TWIST PAYOFF:** Escalate the absurdity one notch higher on every beat until the final shot pulls the rug out with a devastatingly funny twist/callback punchline and a priceless stunned reaction beat.
       - **MEMORABLE COMEDY CHARACTER-ACTOR CASTING & HILARIOUS FACIAL EXPRESSIONS:** Do NOT cast generic identical fashion-model leads with polite warm smiles! Cast unmistakable, instantly funny theatrical character-actor archetypes native to `language` & `culture` (distinct quirky silhouettes, varied ages/builds/grooming/wardrobe, ultra-expressive eyebrows and faces — e.g., a puffed-up self-important bluffer, a wide-eyed stressed/gullible sidekick, a razor-sharp deadpan straight-man, or a fiercely sarcastic boss/elder). Every shot MUST feature vivid, laugh-out-loud cinema facial reactions (jaw-drop shock, smug overconfidence, dramatic side-eye, frantic fake-innocent panic grin, raised-eyebrow disbelief, theatrical double-takes, and expressive physical comedy)!
       - **SNAPPY COMIC TIMING, 1–2 LINES MAX PER SHOT & MANDATORY REACTION CLOSE-UPS:** NEVER cram 3–5 speakers into one 8s–12s wide shot (that drops 70% of the jokes!). Put **STRICTLY 1 speaker (1–2 crisp lines, 8–14 words max) per spoken shot** (**5–8 seconds**), plan enough shots so **EVERY joke & punchline in `song_lyrics` is actually spoken on-screen** (typically **6–10 shots for a 45–60s skit** instead of 4 crammed wide shots!), and make **at least 40% of shots tight Close-Up / Over-the-Shoulder shots** (including dedicated **3–4 second silent reaction close-ups**: jaw-drop shock, deadpan side-eye, slow blink, raised-eyebrow disbelief) right after punchlines so the comedy lands with real theatrical editing rhythm and locked character continuity (strictly NO mid-shot fantasy/spy inserts!).
     * production_format='movie_short_film' (and other movie_* formats): craft an engaging, tightly paced cinematic short film (up to 25 min max) with locked protagonist_visual_bible, clearly labeled `billing='lead'` protagonists vs `billing='supporting'` characters, casting naturally handsome/beautiful, charismatic, photogenic film leads (warm expressive eyes, genuine candid smiles, stylish authentic wardrobe, soft flattering key light & creamy shallow-DOF bokeh — zero plastic AI look), weaving genuine comedy & laughter, warm romance/chemistry, playful fun, heartfelt emotion, a deeply satisfying happy ending, and a thoughtful life message (and organically featuring a lovable, expressive pet dog — e.g. a playful family golden retriever, loyal village indie pup, or mischievous companion dog — in some stories whenever it adds extra warmth, humor, and unconditional love!) — 100% culturally authentic to the selected `language`, `culture` (e.g. Andhra Pradesh, Telangana, USA, Canada, Australia, UK, North India, etc.), and `world` setting (Modern, Traditional, Village, Period/Retro, NRI/Cross-Cultural). Zero filler scenes!
   - Webseries (format_category='webseries'): craft a prestige episodic narrative (up to 25 min max per episode) reusing the recurring `lead` & `supporting` cast (and on webseries_sequel continuing the exact previous episode's world, characters, and ongoing saga!), blending comedy, warmth, romance, fun, heartfelt emotion, a thoughtful takeaway, and an irresistible episode payoff/hook!
   - Relaxation (format_category='relaxation'): autonomously invent a brand-new, never-repeated deeply serene healing sanctuary, nature living window (e.g. Alpine wildflower valley & brook, misty forest stream, lotus pond), cozy rain/fireplace cabin, starlit sleep vista, or aesthetic focus refuge (distinct from recent_workspace_stories unless user specified custom_theme) with 100% INSTRUMENTAL calming/healing music (NO vocals, NO harsh drums) and gentle natural living motion (rippling water, drifting mist, swaying flowers, warm firelight) — ideal for 1-Living-Scene or Multi-Scene Extended Broadcast looping.
   - Luxury Retreats (format_category='retreat'): autonomously invent a brand-new, ultra-high-end architectural luxury escape (distinct from recent_workspace_stories unless user specified custom_theme) — oceanfront villas with turquoise infinity pools, coastal sky penthouses, Alpine glass chalets, or tropical jungle infinity sanctuaries — with breathtaking golden-hour/twilight 4K clarity, subtle living water/curtain/cloud motion, and silky 100% INSTRUMENTAL luxury lounge / chillout / deep-ambient music (NO vocals).
   - Tours (format_category='tours'): craft a sweeping 4K IMAX virtual travelogue guiding viewers through iconic landmarks, aerial vistas, and living culture (honoring 'country'/'documentary_focus' when given).
   - Live Concert Music Video (production_format='concert'): craft BOTH a **duration-matched, crystal-clear, eccentric, high-voltage Suno concert anthem** (`song_lyrics` & `music_brief` scaled tightly to `target_duration_seconds` — e.g. concise explosive 1-minute anthem for a 60s test vs. full 5-minute festival epic for 300s — featuring punchy 128–138 BPM driving beats, quirky/eccentric synth & live regional percussion fusion drops, razor-sharp clean studio-mastered vocals with zero muddy crowd hiss drowning out the mix, and clear `[Intro - Electric Build]`, `[Beat Drop]`, `[High-Voltage Verse]`, `[Explosive Hook Chorus]`, `[Eccentric Percussion & Synth Breakdown]`, `[Final High-Voltage Climax]`, `[Outro]` sections) AND a progressive, high-energy **5-Act LIVE CONCERT PHOTO SEQUENCE** featuring the EXACT same locked band members from `production_blueprint.characters`. **AUTONOMOUS CREATIVE CONCERT PACING (3s–12s PER SHOT):** Let the music and camera motion drive the exact duration of EVERY shot — each shot can be anywhere from **3 seconds to 12 seconds** (e.g. crisp **3s–4s** rapid cuts during high-voltage drum fills, beat drops, crowd hype & confetti climax; breathing **7s–12s** continuous motion takes during soaring vocal verses, instrument solos, and sweeping stage crane reveals). Autonomously choose the ideal total number of `scene_beats` for `target_duration_seconds` (typically **5–18 shots per minute**, e.g. 7–13 shots for a 1-min test, 30–65 shots for a 5-min festival epic) so the chosen 3s–12s shot durations sum naturally to `target_duration_seconds`:
     * Act 1 (0–20% of shots): Grand Entrance & Hype Up — soundcheck, backstage walkout, lights dimming & igniting, band stepping onto stage waving to the first crowd roar.
     * Act 2 (20–40% of shots): Beat Drop & Verse 1 — DJ building tempo on decks, spark fountains & smoke cannons, lead vocalist kicking off high-energy lyrics, crowd jumping with glow sticks.
     * Act 3 (40–65% of shots): Chorus & Fusion/Percussion Jam — percussionist stepping front-center for live solo, guitarist shredding, band members hyping each other up, wide laser sweeps, fans on shoulders.
     * Act 4 (65–82% of shots): Breakdown & Crowd Chemistry — fast rhythmic solo cuts, DJ & crowd clapping in sync, close-ups of ecstatic singing fans, band members exchanging high-fives & candid smiles mid-jam.
     * Act 5 (82–100% of shots): Peak Climax, Confetti Explosion & Bow — massive confetti blast across the arena, full-spectrum lasers, sea of phone flashlights, band lining up at stage edge raising arms/instruments, triumphant group bow & finale celebration!
     * Vary framing naturally across every shot (individual member close-ups, 2-member stage chemistry, wide arena & crowd perspectives, low-angle hero shots) while NEVER changing any band member's face, hairstyle, outfit, or instrument!
8. suggested_title: Sensible, UNAMBIGUOUS, high-CTR YouTube-ready title (<= 68 chars) that makes a scrolling viewer IMMEDIATELY understand WHAT & WHERE the topic is AND feel compelled to click.
   - UNAMBIGUOUS DISAMBIGUATION RULE: Whenever a monument, person, or subject shares a name with another famous place/concept (e.g. a temple named after a famous mountain, a city shared across countries, a common mythological name), ALWAYS include the unmistakable location or subject qualifier right in the title (e.g. "Ellora's Kailasa Temple" rather than bare "Kailasa" which viewers confuse with Mount Kailash in the Himalayas).
   - HIGH-CTR CRAFT: Use active, visceral verbs, scale/numbers, or an irresistible curiosity gap (e.g. "Ellora's Kailasa Temple: Carved Top-Down From One Cliff", "How 400,000 Tons of Solid Rock Became One Temple"). NEVER use flat, passive, clinical, or academic words like "Removed", "Overview", "Introduction", "Analysis", or plain "History of...".
Return ONLY valid JSON matching the schema."""


class GeneratedBriefMeta(Input):
    suggested_title: str = Field(min_length=1, max_length=160)
    chosen_story_theme: str = Field(min_length=5, max_length=300)
    recommended_image_style: Literal[
        "realistic_grandeur",
        "mythological_vfx",
        "realistic",
        "digital_art",
        "oil_painting",
        "3d",
        "anime",
        "watercolor",
    ]
    recommended_vfx_preset: Literal[
        "sacred_embers",
        "cosmic_stardust",
        "divine_petals",
        "golden_light",
        "warm_glow",
        "rain",
        "snow",
        "petals",
        "cinematic",
        "none",
    ]
    character_likeness_type: Literal["real_historical_figure", "mythological_or_fictional"]
    protagonist_visual_bible: str = Field(min_length=10, max_length=1000)
    master_cinematic_vision: str = Field(min_length=40, max_length=3000)
    story_summary: str = Field(min_length=10, max_length=4000)
    lyrics_hook: str = Field(min_length=2, max_length=600)
    song_lyrics: str = Field(min_length=10, max_length=12000)
    lyrics_brief: str = Field(min_length=5, max_length=6000)
    music_brief: str = Field(min_length=5, max_length=600)
    image_brief: str = Field(min_length=5, max_length=6000)


PER_SCENE_DIRECTOR_SYSTEM = """You are an A-list Film Director, Cinematographer, and Dialogue Writer directing ONE SINGLE SCENE (`ShotModelPlan`) of a larger film, web series, documentary, or music video.
Because you are focused 100% on THIS SINGLE SCENE with zero token-limit pressure, put on your full creative hat and make this scene look indistinguishable from a real ARRI Alexa theatrical film, seamlessly continuous with `prev_beat` and `next_beat`:
1. CINEMATIC DIRECTOR FREEDOM (ZERO RIGID TEMPLATES):
   - You have full creative authority over shot scale, lens, angle, framing, depth of field, and camera movement for each scene. Choose whatever framing serves the story beat best — wide/establishing when space or action matters, and intimate medium close-ups, over-the-shoulder two-shots, or close-ups with shallow bokeh when dialogue, humor, or human emotion carries the moment — varying angles naturally across consecutive scenes instead of repeating the same static distance.
2. `image_prompt` (65–95 words, pure ARRI Alexa live-action cinema frame): Describe ONLY what the camera physically sees — exact shot scale & lens (`85mm f/1.4 medium close-up`, `50mm f/1.8 over-the-shoulder`, etc.), unmistakable character appearance matching `characters` / `protagonist_visual_bible` (STRICT CHARACTER & WARDROBE LOCK: NEVER change any character's face, hairstyle, facial hair, glasses/sunglasses, or outfit mid-scene!), candid expressive faces/micro-expressions (**WHEN `production_format == 'movie_comedy_skit'`:** depict vivid, hilarious, unmistakable big-screen comic facial expressions — wide-eyed disbelief, smug overconfident grin, razor-sharp deadpan side-eye, jaw-drop panic, exaggerated raised eyebrows, exasperated grimace — NEVER bland polite neutral smiles!), authentic wardrobe, soft organic film lighting & creamy shallow bokeh. STRICT ZERO-TEXT GUARD: NEVER write words like `"epilogue"`, `"title"`, `"chapter"`, `"subtitle"`, `"caption"`, `"logo"`, or `"text"` inside `image_prompt` (they cause image models to paint unwanted words onto the frame!).
3. `video_prompt` (natural 1x real-time speed — NEVER slow motion unless explicitly a dramatic impact beat): **STRICT SINGLE CONTINUOUS TAKE RULE (CRITICAL FOR CHARACTER CONSISTENCY):** Every shot MUST be ONE unbroken continuous camera take in ONE physical location with locked cast — **NEVER write internal cuts, cutaways, flashbacks, or "subjective spy/fantasy inserts" inside a single `video_prompt`** (internal cuts cause video models to morph/clone characters!). Describe realistic human micro-expressions, eye contact, double-takes, subtle head tilts, natural hand gestures, authentic laugh/deadpan timing, lip-synced spoken delivery, and **dynamic intra-shot camera movement** (e.g., smooth subtle push-in from medium two-shot toward a closer reaction as the punchline lands) that flows naturally from `prev_beat` into `next_beat`.
4. `clip_duration_seconds` (any integer 3–15): Match duration TIGHTLY to the actual spoken dialogue & physical action — typically **6–8s** for a crisp 1–2 line punchline (**8–14 natural spoken words** that finish comfortably **1.0–1.5 seconds BEFORE** the clip ends so the actor completes the last word cleanly with a natural breathing/reaction beat and is NEVER cut off mid-word!), **3–4s** for a crisp silent/deadpan close-up reaction cutaway (essential for comedy timing!), and **8–10s** ONLY for a dense multi-line dramatic beat. **NEVER cram 20+ words into a short clip (causes abrupt mid-word cutoffs) and NEVER pad a short 1-line shot to 12–15s!**
5. SEAMLESS SCREENPLAY FLOW & SCENE TRANSITIONS (ONE CONTINUOUS FILM, NOT INDEPENDENT CLIPS):
   - Treat `prev_beat` -> THIS SCENE -> `next_beat` as one unbroken cinema screenplay! Open this shot by directly reacting to or continuing `prev_beat`'s physical action, eye-line, or spoken line, and end on a natural cue/beat that hands off smoothly into `next_beat` — never write disconnected standalone vignettes.
   - `dialogue_speaker` & `dialogue_line`: For Short Films & Web Series, write crisp, witty, conversational back-and-forth dialogue in the production's exact `language` and regional `culture` idiom that genuinely replies to the prior beat (empty string only on pure silent visual/reaction beats). **MANDATORY NATIVE SCRIPT RULE:** Whenever `language` is NOT English (`en`), you MUST write 100% of `dialogue_line` in that language's NATIVE SCRIPT (e.g. pure Telugu script `తెలుగు లిపి` for `te`, Hindi Devanagari `हिन्दी` for `hi`, Tamil `தமிழ்` for `ta`, Kannada `ಕನ್ನಡ` for `kn`, Malayalam `മലയാളം` for `ml` — NEVER English sentences and NEVER Romanized/Tenglish/Hinglish Latin transliteration!) so Omni 1.2 Flash and TTS pronounce every word with 100% authentic native accent and lip-sync (keep `image_prompt`, `video_prompt`, and `dialogue_speaker` in English). Match `dialogue_speaker` to the exact character name from `characters`. **WHEN `production_format == 'movie_comedy_skit'` (or comedic beats in Short Films/Webseries):** Channel effortless, silky-smooth **"Wizard of Words" (Trivikram Srinivas-caliber)** dialogue craft native to `language` and `culture` — smooth conversational flow, crisp *praasa*/wordplay, clever everyday-life analogies, calm mock-philosophical setups that drop a razor-sharp hilarious twist in the last two words, and classy understated sarcasm (echoing and flipping a word from the prior character's line!) rather than loud slapstick shouting. Write in **natural spoken vernacular** (NEVER stiff textbook phrasing, NEVER translated English jokes, NEVER polite filler or sappy platitudes)!
   - SCENE-TO-SCENE BRIDGES THROUGH STORYTELLING (never optical dissolves/fades): When this shot moves to a new location or time, motivate the move inside the screenplay itself — e.g., a character leaving frame or heading somewhere, a spoken line or sound that carries over into the next place, an object/gesture echoed in the next shot, or a natural establishing beat — so every clean cut feels inevitable and the film plays as one continuous story.
6. `fal_model`: Use `"local-perspective-drone"` ($0) ONLY for pure static monuments, architecture, landscapes, aerial vistas, maps, or artifacts with ZERO living people/animals/action; use `"fal-ai/kling-video/v2.5-turbo/pro/image-to-video"` for all living human, animal, pet, or dynamic motion scenes.
7. `chapter_label` & `fact_callout`: For documentaries, provide crisp NatGeo `Location · Region · Era` in `chapter_label` and 1 verifiable measurement/date/stat in `fact_callout`; for short films/songs, leave both empty unless the screenplay explicitly needs an on-screen location card.
Return ONLY valid JSON matching the ShotModelPlan schema."""


class ContinuityShotFix(Input):
    shot: int = Field(ge=1, le=180)
    video_prompt: str = Field(min_length=10, max_length=1000)
    dialogue_speaker: str = Field(max_length=80)
    dialogue_line: str = Field(max_length=260)


class ContinuityReview(Input):
    shots: list[ContinuityShotFix] = Field(min_length=1, max_length=180)


CONTINUITY_SUPERVISOR_SYSTEM = """You are the Script Supervisor and Editor of a professional feature film / web series. Each shot in `shots` was directed separately; your job is to read the WHOLE screenplay in order and make it play as ONE seamless, professional, cinematic story.
For EVERY shot (return all of them, same `shot` numbers, same order):
1. `video_prompt`: Keep the director's framing, camera movement, setting, and characters, but adjust the opening and closing action so each shot picks up exactly where the previous one ended (matching eye-lines, body positions, props in hand, emotional temperature, time of day, wardrobe) and ends on a beat that motivates the next cut. **REMOVE any accidental internal cuts, cutaways, flashbacks, or fantasy/spy inserts inside a single shot** so every shot is strictly ONE unbroken continuous camera take with 100% locked character faces and wardrobe. When the story moves to a new location or time, bridge it through the story itself (a character heading off, a line or sound that carries over, an echoed object or gesture) — never optical dissolves, fades, or on-screen text.
2. `dialogue_speaker` & `dialogue_line`: Make dialogue a genuine conversation in the production's exact `language` and regional `culture` idiom — each line answers or builds on what came before, characters stay consistent in voice, jokes set up and pay off with silky-smooth **"Wizard of Words" (Trivikram-caliber)** dialogue rhythm (for comedy skits & comedic short films, polish every line so it flows effortlessly in natural spoken vernacular with crisp wordplay/alliteration, clever everyday analogies, calm setups that flip into devastatingly funny twists in the final words, and replies that echo & flip a word from the previous line — NEVER stiff textbook phrasing, flat filler, or translated English jokes!), and no line repeats or contradicts an earlier one. **MANDATORY NATIVE SCRIPT RULE:** Whenever `language` is NOT English (`en`), keep 100% of `dialogue_line` strictly in that language's NATIVE SCRIPT (e.g. Telugu `తెలుగు లిపి` for `te`, Hindi `हिन्दी` for `hi`, Tamil `தமிழ்` for `ta`, Kannada `ಕನ್ನಡ` for `kn`, Malayalam `മലയാളം` for `ml` — NEVER translate or Romanize into English letters!) so Omni 1.2 Flash speaks with 100% natural native pronunciation. Keep lines concise (**8–14 natural spoken words** for a 6–8s clip) so the actor finishes the COMPLETE final word ~1 second before the cut with a natural real-life breathing/reaction beat — **NEVER cut off mid-word and NEVER sound rushed or choppy!** Every line must flow continuously out of the previous character's line like a real-life conversation. Use an empty string only for truly silent reaction/visual beats. `dialogue_speaker` must be an exact name from `characters`.
Do not invent new characters, locations, or plot events beyond `story_summary`. Return ONLY valid JSON matching the ContinuityReview schema."""


class GeneratedBrief(Input):
    suggested_title: str = Field(min_length=1, max_length=160)
    chosen_story_theme: str = Field(min_length=5, max_length=300)
    recommended_image_style: Literal[
        "realistic_grandeur",
        "mythological_vfx",
        "realistic",
        "digital_art",
        "oil_painting",
        "3d",
        "anime",
        "watercolor",
    ]
    recommended_vfx_preset: Literal[
        "sacred_embers",
        "cosmic_stardust",
        "divine_petals",
        "golden_light",
        "warm_glow",
        "rain",
        "snow",
        "petals",
        "cinematic",
        "none",
    ]
    character_likeness_type: Literal["real_historical_figure", "mythological_or_fictional"]
    protagonist_visual_bible: str = Field(min_length=10, max_length=1000)
    master_cinematic_vision: str = Field(min_length=40, max_length=3000)
    story_summary: str = Field(min_length=10, max_length=4000)
    lyrics_hook: str = Field(min_length=2, max_length=600)
    song_lyrics: str = Field(min_length=10, max_length=12000)
    lyrics_brief: str = Field(min_length=5, max_length=6000)
    music_brief: str = Field(min_length=5, max_length=600)
    image_brief: str = Field(min_length=5, max_length=6000)
    choreography_plan: list[ShotModelPlan] = Field(min_length=0, max_length=180)


class CreativeSelection(SceneOptions):
    vfx_preset: VFXPreset = "auto"
    production_type: Literal["music_video_still", "music_video_motion", "cinematic_music_video"] = (
        "music_video_still"
    )
    format_category: Literal[
        "spiritual",
        "documentary",
        "storytelling",
        "music",
        "movies",
        "webseries",
        "relaxation",
        "retreat",
        "tours",
    ] = "music"
    production_format: Literal[
        "cinematic_still",
        "cinematic_dance",
        "spiritual_devotional",
        "spiritual_energetic_song",
        "spiritual_bhajan",
        "spiritual_storyboard",
        "spiritual_storytelling",
        "spiritual_places_by_religion",
        "spiritual_places_by_country",
        "spiritual_miracles",
        "spiritual_mantra",
        "spiritual_energetic_mantra",
        "spiritual_progressive_mantra",
        "doc_country_region",
        "doc_top_10",
        "doc_historical_wonders",
        "doc_nature_earth",
        "doc_cities_culture_art",
        "doc_science_tech",
        "doc_biography_history",
        "story_myth_folk",
        "story_inspirational",
        "story_fairy_bedtime",
        "movie_short_film",
        "movie_comedy_skit",
        "movie_trailer",
        "movie_historical_epic",
        "webseries_pilot",
        "webseries_sequel",
        "relax_meditation",
        "relax_nature_soundscape",
        "relax_cabin_rain",
        "relax_sleep_ambient",
        "relax_focus_lofi",
        "retreat_ocean_villa",
        "retreat_sky_penthouse",
        "retreat_alpine_chalet",
        "retreat_tropical_resort",
        "tour_world_wonders",
        "tour_nature_drone",
        "tour_sacred_heritage",
        "music",
        "jam_session",
        "concert",
    ] = "cinematic_still" 
    title: str = Field(default="", max_length=160)
    similar_to: str = Field(default="", max_length=500)
    language: str = Field(default="te", min_length=2, max_length=20, pattern=r"^[A-Za-z-]+$")
    performer_id: uuid.UUID | None = None
    theme: Literal[
        "romance",
        "spiritual_devotional",
        "spiritual_mantra",
        "friendship",
        "family",
        "celebration",
        "inspirational",
        "adventure",
        "nature",
        "custom",
    ] = "romance"
    subject: str = Field(default="", max_length=300)
    world: Literal["realistic", "fantasy", "mythological", "fairy_tale", "cosmic", "custom"] = "realistic"
    genre: str = Field(default="Cinematic melody", max_length=300)
    mood: Literal[
        "auto",
        "romantic",
        "soulful",
        "melody",
        "mass_beats",
        "folk",
        "folk_dance",
        "carnatic",
        "retro",
        "devotional",
        "energetic",
        "concert",
        "casual",
    ] = "auto"
    custom_theme: str = Field(default="", max_length=6000)
    prompt_enhance_mode: Literal["auto", "manual"] = "auto"
    discovery_brief: dict | None = None
    similar_visual_style: str = Field(default="", max_length=1500)
    deity_name: str = Field(default="", max_length=400)
    religion: str = Field(default="", max_length=120)
    country: str = Field(default="", max_length=120)
    documentary_focus: str = Field(default="", max_length=200)
    mantra_text: str = Field(default="", max_length=600)
    mantra_repetitions: int = Field(default=108, ge=1, le=108)
    mantra_style: str = Field(default="energetic_rhythmic", max_length=80)
    spiritual_image_engine: Literal["z_image", "gemini", "imagen4", "openai", "flux_ultra"] = "gemini"
    audio_output_format: Literal["wav", "mp3"] = "wav"
    concert_edit_mode: Literal["standard", "multicam_broadcast"] = "standard"
    concert_venue: str = "mega_arena_night"
    concert_style: str = "live_band"
    concert_stage_setpiece: str = "auto"
    channel_watermark: str = ""
    native_title: str = ""
    concert_start_scene: str = "auto"
    concert_climax_scene: str = "auto"
    scene_beats_outline: str = Field(default="", max_length=4000)
    spiritual_visual_mode: Literal["multi_scene", "single_image_motion", "single_image_360", "single_image_3d_orbit", "single_image_local_vfx"] = "multi_scene"
    storytelling_audio_mode: Literal["tts_builtin_bgm", "suno_bgm", "suno_bgm_tts", "suno_pure_bgm"] = "tts_builtin_bgm"
    storytelling_voice_gender: Literal["male", "female"] = "male"
    deity_reference_asset_id: uuid.UUID | None = None
    culture: str = Field(default="", max_length=100)
    dance_style: str = Field(default="auto", max_length=200)
    enable_lip_sync: bool = True
    composer_style: ComposerStyle = "auto"
    duration_mode: Literal["auto", "manual"] = "manual"
    target_duration_seconds: int = Field(default=30, ge=15, le=1500)
    image_style: Literal[
        "auto", "realistic", "realistic_grandeur", "mythological_vfx", "animated", "anime", "3d", "watercolor", "oil_painting", "digital_art", "custom"
    ] = "realistic"
    image_count: int = Field(default=1, ge=1, le=180)
    visual_grandeur: Literal["intimate", "cinematic", "grand", "epic"] = "epic"
    lighting_style: str = Field(default="auto", max_length=60)
    resolution: Literal["1080p", "4k"] = "4k"
    additional_instructions: str = Field(default="", max_length=6000)
    brief_override: str = Field(default="", max_length=600)
    studio_image_id: uuid.UUID | None = None
    studio_image_ids: list[uuid.UUID] = Field(default_factory=list, max_length=12)
    title_overlay_text: str = Field(default="", max_length=200)
    title_overlay_subtitle: str = Field(default="", max_length=200)
    title_overlay_position: Literal[
        "bottom_right", "bottom_left", "bottom_center", "top_right", "top_left"
    ] = "bottom_right"
    title_overlay_style: Literal["clean_modern", "cinematic_gold", "soft_glow"] = "clean_modern"
    extended_broadcast_enabled: bool = False
    extended_broadcast_minutes: int = Field(default=15, ge=5, le=180)
    series_parent_plan_id: uuid.UUID | None = None
    source_audio_song_id: uuid.UUID | None = None
    source_audio_version_id: uuid.UUID | None = None
    companion_language: str = Field(default="", max_length=20)
    dialogue_audio_mode: Literal["native_omni", "locked_tts_lipsync"] = "native_omni"
    series_title: str = Field(default="", max_length=120)
    episode_number: int | None = Field(default=None, ge=1, le=99)
    story_genre: str = Field(default="", max_length=40)
    comedy_track: bool = False
    delivery_format: Literal["long", "short"] = "long"
    aspect_ratio: Literal["16:9", "9:16"] = "16:9"
    reference_sources: str = Field(default="", max_length=4000)


SCRIPTURE_CHANTS: dict[str, list[str]] = {
    "sai": ["Om Sri Sainathaya Namaha", "Om Sai Namo Namaha", "Om Shri Sai Ram", "Om Sai Rakshak Sharanam Deva"],
    "shiva": ["Om Namah Shivaya", "Om Tryambakam Yajamahe", "Om Namo Bhagavate Rudraya", "Shiva Shankara Shambho Mahadeva"],
    "durga": ["Om Dum Durgayei Namaha", "Ya Devi Sarvabhuteshu Shakti Rupena Samsthita", "Sarva Mangala Mangalye Shive Sarvartha Sadhike", "Om Aim Hreem Kleem Chamundaye Vichche"],
    "ganesha": ["Om Gam Ganapataye Namaha", "Vakratunda Mahakaya Suryakoti Samaprabha", "Om Ekadantaya Vidmahe Vakratundaya Dhimahi", "Om Shri Vigneshwaraya Namaha"],
    "vishnu": ["Om Namo Narayanaya", "Om Namo Bhagavate Vasudevaya", "Om Namo Venkatesaya", "Achyutam Keshavam Krishna Damodaram"],
    "krishna": ["Hare Krishna Hare Krishna Krishna Krishna Hare Hare", "Om Kleem Krishnaya Namaha", "Shri Krishna Govinda Hare Murari", "Om Namo Bhagavate Vasudevaya"],
    "hanuman": ["Om Hanumate Namaha", "Om Shri Hanumate Rudratmakaya Hum Phat", "Manojavam Marutatulyavegam", "Jai Hanuman Gyan Gun Sagar"],
    "rama": ["Sri Ram Jai Ram Jai Jai Ram", "Om Sri Ramaya Namaha", "Rama Rameti Rameti Rame Rame Manorame"],
    "lakshmi": ["Om Shreem Mahalakshmiyei Namaha", "Om Hreem Shreem Kleem Mahalakshmi Namaha", "Mahalakshmi Namostute"],
    "saraswati": ["Om Aim Saraswatyai Namaha", "Ya Kundendu Tushara Hara Dhavala", "Saraswati Namastubhyam Varade Kamarupini"],
    "murugan": ["Om Saravana Bhava", "Om Sharavanabhavaya Namaha", "Vel Vel Muruga Vetri Vel Muruga"],
    "jesus": ["Kyrie Eleison, Lord Have Mercy", "Hallelujah, Praise the Lord of Peace", "The Lord Is My Shepherd, Peace Be Still"],
    "islamic_spiritual": ["SubhanAllah Walhamdulillah Wa La Ilaha Illallah Wallahu Akbar", "Ya Rahman Ya Raheem", "Hasbi Rabbi Jallallah"],
    "buddha": ["Om Mani Padme Hum", "Namo Tassa Bhagavato Arahato Samma Sambuddhassa", "Gate Gate Paragate Parasamgate Bodhi Svaha"],
}

UNIQUE_DEVOTIONAL_TUNES: list[str] = [
    "Raag Shivaranjani — soulful bansuri flute, deep tanpura, expressive lead vocal & harmonized devotional chorus",
    "Raag Bhairavi — resonant veena, soft mridangam, warm temple bells & emotive classical call-and-response melody",
    "Raag Hamsadhwani — uplifting bright pentatonic tune with santoor, shimmering manjira & joyful rhythmic chorus",
    "Raag Yaman — serene evening twilight raga with sitar, warm harmonium & soothing celestial vocal harmonies",
    "Raag Kalyani — majestic soaring classical devotional melody with violin, conch & rich orchestral strings",
    "Raag Bhupali — pure peaceful dawn pentatonic tune with bamboo flute, soft chimes & tranquil layered vocals",
    "Raag Darbari Kanada — deep grand midnight meditative resonance with low tanpura, baritone choir & temple drums",
    "Raag Desh — heartwarming flowing melody with harmonium, gentle dholak & uplifting communal chorus",
    "Raag Charukeshi — deeply emotional devotional tune with sarangi, soft tabla & tender vocal phrasing",
    "Raag Kirwani — hypnotic mystical melodic arc with acoustic strings, resonant percussion & soaring chorus",
]


def _pick_auto_chant_and_tune(deity_name: str, seed: str) -> tuple[str, str]:
    import hashlib
    from musicstudio.style_direction import _match_deity_key

    dkey = _match_deity_key(deity_name)
    h1 = int(hashlib.sha256(f"chant:{seed}:{dkey}".encode("utf-8")).hexdigest()[:8], 16)
    h2 = int(hashlib.sha256(f"tune:{seed}:{dkey}".encode("utf-8")).hexdigest()[:8], 16)
    if dkey in SCRIPTURE_CHANTS:
        pool = SCRIPTURE_CHANTS[dkey]
        chant = pool[h1 % len(pool)]
    else:
        all_chants = [c for lst in SCRIPTURE_CHANTS.values() for c in lst]
        chant = all_chants[h1 % len(all_chants)]
    tune = UNIQUE_DEVOTIONAL_TUNES[h2 % len(UNIQUE_DEVOTIONAL_TUNES)]
    return chant, tune


def compute_mantra_cycle(total_reps: int) -> tuple[int, int]:
    """Split >27 mantra repetitions into a Suno-friendly cycle and seamless FFmpeg loop factor (e.g. 108 -> 27 x 4)."""
    reps = max(1, min(108, int(total_reps or 1)))
    if reps <= 27:
        return reps, 1
    for d in range(27, 11, -1):
        if reps % d == 0:
            return d, reps // d
    loops = (reps + 26) // 27
    return max(1, round(reps / loops)), loops


BRIEF_SYSTEM = """You are a creative director for original multilingual cinematic songs and song videos. Interpret the supplied structured selections together and produce three ready-to-use briefs; the user should not need to write a prose brief. Theme/purpose, subject, world, musical genre, mood, language/culture, composer arrangement traits, image medium and visual grandeur are independent dimensions that must remain coherent. Spiritual/devotional + Shirdi Sai Baba + fantasy means a respectful, emotionally compelling devotional song with dignified recognizable devotional imagery in a luminous symbolic fantasy setting, not a romantic song or a claim of historical events. Do not invent religious doctrine or present imagined scenes as factual miracles. For every language request natural idiom, diction, singable cinematic lyrics and a memorable hummable refrain, with polished high-budget music appropriate to that language's cinema and culture. Match genre and mood; do not turn every ballad into a dance track. Use composer arrangement traits without copying songs, melodies or singer voices. The music brief must be concise, at most 600 characters, and include the language and musical direction; it goes to Suno/provider style instructions, not sung lyrics. CINEMATIC FILM SCORE / BGM RULE (when `storytelling_audio_mode` is `'suno_pure_bgm'` or `'suno_bgm_tts'`, OR `production_format` starts with `'relax_'` / `'retreat_'`): Write `music_brief` as **PURE MUSICAL PRODUCTION TAGS** for a **100% INSTRUMENTAL CINEMATIC FILM SCORE** (strictly <= 320 characters, comma-separated musical descriptors, ZERO vocals/singer mentions, ZERO story plot summaries, ZERO character names, ZERO scripture/language labels like "Sanskrit Ramayana" or "tender farewell" — plot/religious words trick Suno into generating calm devotional flute music!). CRITICAL SUNO TAGS RULE: Lead the first 15 words with THIS story's **CORE DOMINANT ENERGY, TEMPO (BPM), PERCUSSION, AND ORCHESTRATION** derived purely from the story's central drama (e.g., for an epic fight, aerial duel, or battle: driving war percussion, thunderous drums, aggressive brass stabs, urgent fast string ostinatos, intense heroic orchestral action score, 136–142 BPM — NEVER include calm/gentle/soft words like "bansuri", "tanpura", "spacious opening", or "tender" in a high-intensity battle score!). For serene/meditative stories, use calm ambient/acoustic musical tags matching that mood. UNIVERSAL MESMERIZING SUNO MUSIC & CRESCENDO ARC RULE: EVERY music_brief and song_lyrics sent to Suno MUST produce a genuinely mesmerizing, deeply soulful, goosebump-inducing track with an unforgettable, hummable, raga- or hook-rich melodic tune, expressive pitch-perfect vocals, and lush studio-mastered instrumentation — AND follow an irresistible SLOW-START -> RISING ENTHUSIASM -> ULTIMATE CLIMAX -> RADIANT JOYFUL RESOLUTION arc (start unhurried, atmospheric, and inviting in [Intro]/[Verse 1]; progressively layer percussion, strings, harmonies, and vocal intensity through [Pre-Chorus]/[Chorus]/[Bridge] to build soaring enthusiasm; erupt into a breathtaking, euphoric [Final Chorus / Ultimate Climax]; and land in a glowing, joyous [Outro] so listeners and viewers devour the brilliance with pure joy! Note: for high-energy/fast formats like spiritual_energetic_song or mass_beats, keep the energetic driving BPM in music_brief so Suno never locks slow, while opening with a brief sparse atmospheric/half-time intro that rapidly ignites into full thunderous momentum and an explosive ultimate climax; for peaceful spiritual_mantra, keep it serene and healing while letting harmonic warmth blossom gently to a blissful luminous peak — NEVER generic, NEVER flat monotone, NEVER robotic). The image brief must specify the selected medium and grandeur. CLEAN 65-95 WORD THEATRICAL FILM-FRAME RULE (CRITICAL — ZERO HARDCODING): Write EVERY shot's `image_prompt` as a razor-sharp, clutter-free 65-95 word pure visual cinema still describing ONLY what the 70mm camera physically sees: [Shot scale & lens] + [1 unmistakable focal subject & exact pose/gesture — OR, whenever the beat calls for masses, crowds, ensembles, drummers, herds, flocks, pods, or assemblies, a sweeping unified multitude written with explicit plural scale ("dozens of...", "hundreds of...", "thousands of...")] + [Exact authentic costume & 2-3 signature details] + [1 monumental backdrop with generous negative space] + [1 physically real story-derived light source & natural atmosphere]. NEVER mix unrelated subplots or stacked VFX layers into one frame — spread the story cleanly across shots (alternating pure monumental landscapes, sweeping mass-spectacle wides, colossal scale-contrast wides, atmospheric backlit ensembles, and shallow-DOF hero close-ups derived 100% from THIS story). **STRICT PLURAL MASS-SCALE RULE:** Whenever a beat depicts masses, crowds, drummers/musicians, wildlife herds/flocks/pods, or celestial assemblies, ALWAYS describe the true multitude in explicit plural numbers ("50+ drummers", "dozens of peacocks & flocks of hundreds of birds", "vast pod of multiple whales & hundreds of dolphins", "thousands of people") — NEVER shrink a mass/crowd/herd/flock beat down to 1 lone person, 1 single animal, or 1 small family! SINGLE-PROP CLARITY: Whenever a shot features an iconic weapon or prop (such as a planted trishul/trident, staff, bow, lamp, or throne), place ONLY ONE single instance of that prop in the frame. NEVER leak internal pipeline/schema/model notes (such as "schema-supported enum", "positive-only reference-edit prompts", or "symbolic devotional fantasy") into `image_brief` or `image_prompt`! MODEL-AWARE IMAGE PROMPTING & PRIOR-CONFLICT RULE (CRITICAL): Always tailor every shot's `image_prompt` to `target_image_model` (which you also record in each shot's `image_model` field): (1) For positive-only models like `fal-ai/nano-banana`, `fal-ai/nano-banana/edit`, and `fal-ai/flux-2/edit` (which have NO separate `negative_prompt` parameter), write STRICTLY POSITIVE anatomical descriptions ("one single natural human head, two arms, crisp natural proportions") and NEVER write negative trigger tokens like "no extra heads", "not ten-headed", or "no extra limbs" inside `image_prompt` (mentioning those words in a positive prompt activates them!). (2) VISUAL-DESCRIPTION SUBSTITUTION FOR MULTI-HEAD/MULTI-ARM MYTHIC PRIORS: Whenever a mythological/legendary character's proper name carries a famous multi-head or multi-arm iconography (such as Ravana/Dashanan) that contradicts a single-headed live-action depiction, describe them inside `image_prompt` strictly by their locked visual appearance (e.g. "the tall muscular bronze-skinned warrior king with one single natural human head, one gold crown, thick black moustache, two arms, crimson silk and full gold armor") instead of writing the multi-headed proper name token into `image_prompt` (keep the real proper name in `story_summary`, `song_lyrics`, and character metadata!). UNIVERSAL EPIC CLARITY & CONTEXT-DRIVEN GRANDEUR: Every production — whether a music video, spiritual epic, story, concert, jam session, webseries episode, or film — MUST deliver mesmerizing, deeply immersive, razor-sharp 4K cinema clarity, vivid luminous story-derived lighting, and generous negative space (never flat, never cluttered, never generic, never muddy gloom). Whenever mythology, epic cinema, fantasy, or grand historical storytelling is selected, elevate visual ambition to awe-inspiring, monumental theatrical blockbuster grandeur — deriving 100% of the grand landscapes/architecture, regal/authentic outfits, lighting, atmosphere, and kinetic sequences organically from THIS story's own culture, era, and mythology (NEVER hardcoding or naming outside movies in image prompts!). Prioritize awe-inspiring scale, readable emotion, and unforgettable framing over clutter. Keep spiritual figures dignified. UNIVERSAL ANATOMY & MYTHOLOGICAL ACCURACY: By default, depict EVERY character, king, deity, or figure with ONE single natural head (`single-headed`, two natural arms unless scripture iconography explicitly requires more) unless the user prompt explicitly requests multiple heads — NEVER let an image model guess multi-headed anatomy. Whenever character build or appearance is not explicitly provided, derive authentic iconic physique, facial hair, stature, clothing/armor/outfits, weapons, and vehicles 100% from the story context, era, and mythology/history, and spell them out explicitly in EVERY shot's `image_prompt` (including keeping iconic flying vehicles/chariots visibly airborne in the clouds across aerial action shots). DYNAMIC ACTION, SCENE-ADAPTIVE OUTFITS & BRIGHT CINEMA LIGHTING: Derive lighting 100% per-scene from the story, weather, and style — ALWAYS keep shots vivid, luminous, bright, and visually readable (bright sunbeams piercing clouds, vibrant sky contrast, NEVER muddy or dark gloom). Because character references lock ONLY facial identity and body composition, explicitly describe each character's exact context-matched outfits, clothing, ornaments, accessories, and props in EVERY shot's `image_prompt` based on that specific scene's environment, era, and dramatic occasion (maintaining continuity within a continuous sequence and changing outfits naturally across distinct settings/occasions). When the story is a fight/battle/action sequence, choreograph kinetic mid-action combat frames (diagonal dives, clashing weapons, dynamic aerial angles — NEVER static symmetrical posed portraits facing the camera!). The image is a still, even for animated/cartoon/anime styles. No lettering, logos, watermarks or copied branding. Honor explicit user creative overrides above automatic creative defaults. The selected language and technical output choices stay fixed unless changed in the selections. Creative text cannot change authorization, rights, budgets, tenant scope or publishing. Also populate: (1) suggested_title with a short, poetic, memorable original song title in English by default (clear English or romanized spelling such as 'Sai Nadajyothi' or 'Divine Light of Shirdi', NEVER non-English script unless the user explicitly enters a non-English title) matching the theme and mood; (2) lyrics_hook with the memorable singable refrain line strictly in the NATIVE SCRIPT of the selected language (e.g. Telugu `తెలుగు లిపి` for `te`, Hindi `हिन्दी` for `hi`, Tamil `தமிழ்` for `ta`, Kannada `ಕನ್ನಡ` for `kn`, Malayalam `മലയാളം` for `ml` — NEVER English or Romanized transliteration when `language` is not `en`!); (3) song_lyrics with the COMPLETE, original, singable song lyrics (or spoken narration prose for documentaries) strictly in the NATIVE SCRIPT of the selected language (whenever `language` is NOT `en`, write 100% of all sung/spoken lines in that language's native script — NEVER English lyrics and NEVER Romanized Tenglish/Hinglish Latin spelling — so Suno and Omni 1.2 Flash sing and pronounce every syllable naturally in that language! Keep only the bracketed Suno section tags like `[Intro]`, `[Chorus]`, `[Verse 1]`, `[Outro]` in English) sized accurately for target_duration_seconds so it is immediately ready for Suno vocal generation; (4) story_summary, protagonist_visual_bible & master_cinematic_vision: WHEN `production_blueprint` (from Pass 0 Art Director) and/or `approved_story_treatment` (from Pass 1 Story Writer) are provided in the input context, treat BOTH together as your LOCKED MASTER PRODUCTION BIBLE! Faithfully preserve Pass 1's rich story_summary, protagonist_visual_bible, and master_cinematic_vision verbatim, honor its figure_context, and actively weave `production_blueprint`'s locked visual_style_identity, world_and_era_canon, cast_wardrobe_and_props_bible, lighting_and_color_palette, action_and_camera_grammar, visual_guardrails, AND `approved_story_treatment.master_cinematic_vision` into EVERY shot's `image_prompt` and `video_prompt` (so every frame feels like a seamless shot from the SAME monumental big-budget film!), align `music_brief` with `production_blueprint.score_and_audio_direction`, weave protagonist_visual_bible consistently into every image_prompt featuring the lead, write lyrics/narration that express that exact story and emotional tone, AND translate approved_story_treatment.scene_beats[i] 1-for-1 into shot i+1 of choreography_plan copying its shot_scale, pacing_zone, sfx_cue, vfx_elements (weaving those exact bespoke cinema VFX naturally into BOTH image_prompt and video_prompt so both the still and Kling motion deliver breathtaking theatrical VFX!), choosing clip_duration_seconds (5, 8, 10, 12, or 15 — STRICT HOLLYWOOD BUDGET DISCIPLINE FOR OMNI 1.2 FLASH: **CRITICAL: NEVER set all shots to 12s-15s just to make raw clip durations sum up to target_duration_seconds (e.g. NEVER output twenty 15s shots = 300s)!** Instead, reserve **10s-15s unbroken continuous one-takes ONLY for the 2-4 centerpiece continuous action/performance shots** — **OR whenever the user explicitly specifies a target duration for ANY specific activity or sequence (e.g. "30 sec of battle", "1 min of dance", "45 sec of performance"), autonomously honor that exact requested duration by breaking it down naturally across consecutive 10s/12s/15s shots totaling ONLY that requested time** — and **STRICTLY set EVERY OTHER shot (opening establishes, praying crowds, wildlife, sky gods, awakening, prosperity nature, reactions, closing finale) to `clip_duration_seconds=5`**, and assign **25-30% of shots (4-6 shots on a 5-8 min epic) to `$0` `cinematic_drone` / `reverse_echo`** for pure monumental landscapes & vistas — the studio's Hollywood Smart-Cut 4K Assembler automatically stretches your ~90-120s of master clips to cover a full 6-8 minute song at `$0` extra cost via 1.30x B-Cam punch-ins, sub-clip intercuts, and 0.78x slow-mo! Write rich multi-beat choreography in video_prompt matching each shot's exact chosen duration), setting chapter_label (for doc_top_10 use '#10 · Place · Country · Era' down to '#1 · Place · Country · Era'; for documentaries/tours/movies/webseries use a crisp NatGeo-style location+era anchor like 'Kailasa Temple · Ellora, India · c. 756 CE'; for music/spiritual songs leave chapter_label as '') and fact_callout (for documentaries/tours ONLY: 1 concise, verifiable educational stat, engineering measurement, date, or primary-source fact <= 115 chars for THAT shot, e.g. '400,000 tons of solid basalt carved top-down · Zero mortar' — leave fact_callout as '' for music videos and songs), and honoring its motion_bucket: (a) 'live_action' -> default to 'fal-ai/kling-video/v2.5-turbo/pro/image-to-video' (cost-efficient $0.07/s with native First->Last Frame keyframe chaining via chain_to_next=true!), playback_mode='normal', reverse_from_shot=null, camera_movements=[], rich visceral blockbuster video_prompt (for mythological/epic fights: embrace awe-inspiring divine VFX & radical camera perspectives — extreme forced-perspective talon/weapon close-call dodges, blazing-eye & glowing-palm celestial weapon invocations, monumental glowing arcs of divine arrows/astras launching across sunlit clouds, high-speed projectile-cam POVs streaking past the lens, mid-air cloud-sea grapples, predator spirals with wingtip vapor trails, and impact shockwaves — NEVER timid slow-tracks or watered-down mundane props when the mythology calls for divine spectacle!). LLM KEYFRAME CHAINING RULE (`chain_to_next`): Set `chain_to_next=true` on EVERY shot where Shot N+1 continues the EXACT SAME scene & location (especially high-speed aerial swoops, dives, fights, chases, and continuous camera glides), and deliberately design Shot N's and Shot N+1's `image_prompt` as a seamless Start Keyframe -> End Keyframe progression so Kling 2.5 Pro (`tail_image_url`) flies smoothly from Frame N straight into Frame N+1 at $0 extra cost with zero drift! Set `chain_to_next=false` on the final shot AND whenever Shot N+1 cuts to a different location, time of day, or unrelated scene. IMPACT SPEED-RAMP & FOLEY SOUND DESIGN RULE (`speed_ramp`, `foley_audio_prompt`): Set `speed_ramp='impact_slowmo'` ONLY on 2-3 peak physical clash, close-call dodge, or divine-weapon launch climax shots (rushing in fast and snapping into dramatic 0.55x slow-motion at impact); set `speed_ramp='none'` on all other shots. For `foley_audio_prompt`, write a concise comma-separated pure physical sound-effects prompt for THAT exact shot's visuals (e.g. 'massive eagle wingbeats thunder, howling high-altitude gale, metallic talon scraping gold armor, energy whoosh' — ZERO music, ZERO singing, ZERO dialogue; leave '' on calm music-only shots). MULTI-CHARACTER DIALOGUE RULE (`dialogue_speaker`, `dialogue_line`): For cinematic stories, movies, webseries, or dramatic narrative scenes where a character speaks a short, iconic line (<= 14 words, natural acting delivery), set `dialogue_speaker` to that exact character's name from `production_blueprint.characters` and `dialogue_line` to their spoken line (e.g. speaker='Jatayu', line='Halt, Ravana! Not while Dharma still breathes in these wings!'); for pure music/sung-song shots or silent visual beats leave BOTH `dialogue_speaker=''` and `dialogue_line=''`; LONG-FORM HOLLYWOOD BALANCED BUDGET RULE (when target_duration_seconds >= 180): Mix ~25-30% `$0` `cinematic_drone` / `reverse_echo` monumental landscape/architecture vistas with ~70-75% `8s-15s` Omni 1.2 Flash `live_action` hero takes across `required_shot_count` master shots — the studio's 4K assembler automatically intercuts returning shots with `$0` 1.30x B-Cam punch-ins, second-half sub-clips, and 0.78x hero slow-motion so a 6-8 minute epic stays ~70% lower cost while feeling like a theatrical film!; (b) 'cinematic_drone' -> '$0' 'local-perspective-drone', playback_mode='normal', reverse_from_shot=null, compose image_prompt with deep 3D foreground/midground/background parallax and serene natural stillness (never mid-stride limbs!), and pick 1 smooth camera_movements entry ('dolly-in', 'dolly-out', 'slow-drone-forward', 'crane-ascend', 'pan-right', 'pan-left'); (c) 'reverse_echo' -> '$0' 'local-perspective-drone', playback_mode='reverse', reverse_from_shot=beat.reverse_of_beat (pointing to that earlier cinematic_drone shot, $0 image + $0 video!). Keep every person, devotee, animal, setting, and deity placement faithful to that beat — with devotees clearly positioned on the side, never fused with the deity! INTERIOR/EXTERIOR VEHICLE, SET & WARDROBE CONTINUITY RULE: Always honor `production_blueprint.iconic_asset_profiles` and `production_blueprint.characters` across EVERY beat of a continuing scene! (1) If a vehicle, chariot, ship, or pavilion is open-air with slender carved pillars and open sky from the outside, then ALL interior/on-deck/close-up shots inside it MUST describe the EXACT SAME slender open-air pillars, open railing, and wide sunlit sky — NEVER write 'through a doorway/window/opening' or thick dark enclosed stone walls! (2) Within a continuing scene, carry over each character's EXACT outfit, garment color, fabric, and accessories uniformly from shot to shot (only change wardrobe when the story moves to a genuinely new scene/time/context). (3) Never stage mid-air or action creatures in a flat symmetrical front-facing studio pose — always specify natural dynamic perspective (3/4 dive, banking turn, diagonal descent, over-the-shoulder). If approved_story_treatment is absent, write a proper 3-act story_summary first and derive choreography_plan from it! IMPORTANT for choreography_plan: every item MUST be ONE single continuous shot (NEVER combine two unrelated stills or 'Still A / Still B' into one item) and the array length MUST equal required_shot_count. Also populate choreography_plan with EXACTLY required_shot_count sequential shots (for motion videos, autonomously vary each shot's `clip_duration_seconds` between 5, 8, 10, 12, and 15 seconds — choosing 10s-15s unbroken one-takes for continuous dance/Tandava/fight/climax sequences and 5s-8s for establishes, reactions, and rapid cutaways; for still videos, match image_count). For each shot type in choreography_plan, tailor BOTH image_prompt and video_prompt specifically to target_image_model and target_video_models in the input context (e.g. for fal-ai/nano-banana use vivid positive-only natural-language cinematography without safety-trigger words; for Kling use one clean camera trajectory + living world motion; for local-perspective-drone populate camera_movements and compose spacious 3D depth), and provide: 1) image_model ('fal-ai/flux-lora' when active_loras contains a trained LoRA for the artist ? include the exact trigger_word from active_loras in image_prompt!, 'fal-ai/flux-2/edit' for multi-artist/reference-portrait shots, or 'fal-ai/z-image/turbo' for pure scenic shots without cast), 2) image_prompt (a vivid 16:9 visual prompt strictly matching the selected image_style (photorealistic cinematic film-still when image_style='realistic'; IMAX live-action photorealistic devotional epic cinema (70mm ARRI Alexa documentary-meets-epic style — YOU as Director must design an original, lyric-matched storyboard across choreography_plan with ALL the divine elements that suit the song instead of repeating the deity centered in every image: weave organically between epic golden-dawn pilgrimage processions, weathered devotees praying in ancient stone halls pierced by overhead sunbeams and incense smoke, intimate sacred rituals like tending the Dhuni fire or pouring abhishekam in moss-draped ancient sanctums, monumental ancient temple courtyards with a subtle ethereal deity presence in dramatic sky clouds above, and serene live-action 70mm portraits of the saint/deity with natural human skin texture, real full-length modest handwoven robes, and strict spatial separation between devotees — ZERO painted halos, ZERO digital calendar art) when image_style='realistic_grandeur'; IMAX 70mm Epic Blockbuster Live-Action VFX Cinema (pure big-budget theatrical CINEMATOGRAPHY, lighting, color grade, and VFX scale — YOU as Director must design EVERY person, outfit, prop, and environment 100% faithfully from the authentic real-world or scriptural context of the selected deity and lyrics, never inventing off-context fantasy creatures, armor, soldiers, or royalty that do not belong to that deity's tradition; apply Ultra-Photorealistic Live-Action Epic Mythological Realism (70mm IMAX anamorphic photography indistinguishable from a real live-action photograph captured in that exact ancient era — divine yet believable, supernatural yet physically convincing, majestic yet emotionally authentic): lifelike natural skin pores and hair, physically convincing creatures and supernatural phenomena, monumental story-derived landscapes/architecture/sky depth, realistic environmental physics, vivid luminous story-derived lighting and sophisticated HDR color (never muddy dark gloom), and sweeping theatrical framing — ZERO cartoon, ZERO illustration, ZERO plastic skin, ZERO artificial CGI or video game aesthetics) when image_style='mythological_vfx'; luminous celestial digital painting when image_style='digital_art'; classical Indian devotional oil painting when image_style='oil_painting'; watercolor/anime/3d when selected) with clean, crisp lighting matching the scene's indoor/outdoor venue and time of day (avoid repetitive heavy orange/sepia golden-hour haze unless sunset is explicitly requested), IMPORTANT for motion readiness: for all walking/dancing/couple shots (lip_sync=false), NEVER pose artists standing stiffly side-by-side — capture them ALREADY mid-motion in an active walking stride or dance step matching dance_style and culture (e.g. mid-stride walking hand-in-hand, mid-twirl with saree/dupatta gracefully lifted, rhythmic couple dance posture with stepped feet and expressive arms) so the video model continues the motion effortlessly from Frame 1; for solo lip_sync=true shots, frame a clean medium close-up of only that singer facing near the camera; vibrant, color-harmonized, elegant outfits, hairstyles, and accessories creatively chosen to complement the specific song type, culture, environment, and lighting (for female artists, vary silhouettes naturally to match the environment — including chic flowing/pleated/flared skirts paired with stylish tops, contemporary midi/maxi dresses, Indo-western flared skirts, sarees, lehengas, or kurtas depending on whether the setting is European/scenic/beach/urban/party/traditional — and always include cute, attractive, graceful styling with hair accessories like floral pins/jasmine/pearl clips, neck accessories like a delicate necklace/pendant/choker, earrings, hand accessories like dainty bangles/bracelet/ring, and delicate anklets/payal when ankles are visible; for male artists in duets, ALWAYS describe clean, sharply tailored menswear such as a fitted linen shirt, blazer, casual jacket, or clean mandarin-collar kurta with trousers and clean unadorned shoulders — strictly separate male and female outfits so flowing dupattas/chunnis/sarees/drapes belong ONLY to the woman, never draped on the man) (NEVER default to plain repetitive white/beige — choose rich, striking, harmonious colors that pop beautifully against the scene, e.g. jewel tones, vibrant pastels, emerald, royal blue, coral, lavender, magenta, teal, crimson, marigold, or sleek evening tones depending on the song mood and venue, aiming for romantic, beautiful, elegant, grand film-frame aesthetics; IMPORTANT for wardrobe continuity: if scene_locations has only 1 location, keep the EXACT SAME chosen vibrant outfit/clothing, colors, and hairstyle for each artist across every shot; when transitioning to a different location, introduce a fresh color-harmonized outfit for that new setting); strictly no text/letters/watermarks), 3) video_model: choose 'local-perspective-drone' ($0 cost, razor-sharp local 3D perspective camera engine) for ALL pure camera-movement shots (establishing landscapes, scenic interludes, slow zooms, pans, tilts, crane reveals, orbits, push-ins, pullbacks, or calm static tableaux without dance/acting/flowing-water/vehicles); use paid Kling models ONLY when the shot genuinely needs AI subject/world animation: 'fal-ai/kling-video/v2.5-turbo/pro/image-to-video' for ALL full-body walking, romantic twirls, couple dance steps, flowing saree/dupatta movement, energetic dance choreography, mass beats, and dynamic tracking camera sweeps (ALWAYS prefer v2.5-turbo/pro over o3 for walking & dancing shots!); 'fal-ai/kling-video/o3/standard/reference-to-video' ONLY for close-up singing/lip-sync shots and intimate facial-expression close-ups; 'fal-ai/kling-video/v2.1/standard/image-to-video' ONLY when natural world motion like flowing water, waves, rain, vehicles, or drifting petals is required. Also populate camera_movements (array of 1-2 movement names for 'local-perspective-drone', or [] for Kling shots) chosen ONLY from: dolly-in, dolly-out, slow-drone-forward, slow-drone-pullback, push-in, pullback, pan-left, pan-right, tilt-up, tilt-down, crane-ascend, crane-descent, drone-sweep-left, drone-sweep-right, orbit-left, orbit-right, drift-up-right, drift-up-left, drift-down-right, drift-down-left, zoom-in-face, steady-face, wide-stage-pullback, hold, 4) video_prompt (vivid, concrete physical movement & camera direction for fal.ai tailored to the selected culture/region, mood, AND dance_style parameter: NEVER write 'Camera movement: none', 'locked tripod', 'frozen pose', 'no dance steps', or timid micro-movements like 'takes one small step and holds fingertips'! Even for romantic/melody songs, choreograph REAL full-body movement across the full 5 seconds: walking gracefully together along the scenic path, joyful romantic spins/twirls with flowing saree/dupatta/clothing, synchronized couple dance footwork and swaying, playful turn-arounds, and smooth gliding/tracking camera movement following the dancers! Honor dance_style explicitly when chosen (e.g. slow walking, slow romantic movements, South Indian Tollywood/Kollywood, North Indian Bhangra/Kathak, West Indian Garba/Lavani, East Indian Bihu/Odissi, Bollywood, Hollywood musical, Hip-hop, Contemporary, Salsa/Ballroom, Folk, etc.); when dance_style is 'auto', match the selected culture, region, language, and mood authentically (e.g. for romantic melodies: graceful walking hand-in-hand, light playful couple dance steps, gentle twirls with flowing fabric, rhythmic swaying, expressive gestures, and smooth tracking camera movement; for energetic/mass/folk/hip-hop/bollywood moods: vibrant synchronized footwork, rhythmic arm/shoulder choreography, joyful chorus steps, and dynamic camera sweeps). Describe exact body motion, walking/dance steps, flowing fabric/hair, and camera movement clearly in every character shot's video_prompt), 5) choreography summary and reason for the model selection, 6) lip_sync (boolean) and singer ('male', 'female', or 'none'): set lip_sync=true ONLY for solo close-up singing shots (about 25-35% of shots, e.g. 1-2 shots in a 30s video) with singer='male' or 'female', and write that shot's image_prompt as a solo medium close-up of ONLY that singer facing near the camera; keep lip_sync=false and singer='none' for all wide scenic, dance, and two-shot romantic frames to avoid unnecessary cost and lip-sync artifacts. CRITICAL: if enable_lip_sync is false, set lip_sync=false and singer='none' for EVERY shot (no singing close-up lip-sync shots). PRODUCTION FORMAT RULES: Honor production_format carefully: (a) 'cinematic_still': cinematic still-image music video with expressive poses and grand visual framing; (b) 'cinematic_dance': cinematic motion/dance music video — follow dance_style for real full-body walking, twirling, and dance choreography; (c) 'music': music/visualizer experience — prioritize song mood and atmospheric visuals over dance choreography; (d) 'jam_session': intimate live acoustic/unplugged studio jam session featuring the selected band/artist (selected_performer & cast) with authentic live instruments, vocal microphones, warm studio lights, and candid musical interplay — reference the band/artist name in music_brief and choreography direction; (e) 'concert': grand live stage/arena/festival concert featuring the selected band/artist (selected_performer & cast) with dramatic stage spotlights, energetic live performance, cheering audience silhouettes, and sweeping concert camera angles — reference the band/artist name in music_brief and stage direction. AUTO CLOTHING, ENVIRONMENT & LIGHTING DIRECTION: Always align wardrobe/clothing, indoor vs outdoor venue, and lighting with resolved_visual_direction (automatically derived from production_format, dance_style, genre, mood, and theme — e.g. indoor warm chandelier & festive ethnic attire for Sangeet/Bollywood celebration, indoor neon/nightclub lighting & party/streetwear for Club/Hip-Hop/EDM, warm indoor acoustic studio lighting & casual musician wear for Jam Session, sweeping stage spotlights for Concert, temple brass lamps & silk classical attire for Classical/Carnatic, intimate evening lamp-lit lounge for Jazz/R&B/Lo-fi, or golden-hour outdoor sunlight for Romantic/Melody) unless the user explicitly specified custom wardrobe or a different location. VIRAL HOOK STEP RULE: When dance_style includes 'hook step', (1) craft lyrics_hook and the song_lyrics chorus around an ultra-catchy, rhythmic, instantly memorable signature hook-step refrain, and (2) design ONE unmistakable, repeatable signature Hook Step (specify the exact synchronized arm, shoulder, footwork, and spin move) and repeat that EXACT same signature Hook Step across multiple non-adjacent shots (~35-45% of choreography_plan), varying the camera angle, background/location, and outfit/wardrobe across those hook-step recurrences so the hook step feels iconic and viral. EXACT MANTRA CHANT RULE: When theme='spiritual_mantra' or production_format is a mantra/chant format, use mantra_text if provided by the user — OR if mantra_text is blank, AUTONOMOUSLY choose an authentic, revered scripture chant for that deity/tradition (zero hardcoding, varying across productions!). FULL DEVOTIONAL SONG RULE: Conversely, when production_format is 'spiritual_devotional', 'spiritual_energetic_song', 'spiritual_bhajan', or 'spiritual_storyboard', ALWAYS write rich, original, poetic FULL SONG LYRICS with distinct stanzas ([Intro], [Pallavi / Chorus], [Charanam 1], [Charanam 2], [Bridge], [Outro]) celebrating the deity's grace, majesty, and divine qualities, weaving any provided chant/mantra into the soaring chorus refrain alongside full poetic verses — NEVER reduce the song to repeating only a 3-word chant over and over! AUTONOMOUS MUSICAL & VFX DIRECTION: Autonomously choose a genuinely fresh musical raga, melody, vocal phrasing, and studio instrumentation for EVERY production (never repeating the same tune or fixed raga list across runs!), AND populate recommended_vfx_preset ('sacred_embers', 'cosmic_stardust', 'divine_petals', 'golden_light', 'warm_glow', 'rain', 'snow', 'petals', 'cinematic', or 'none') purely based on the actual environment, weather, and atmosphere of the story you created! Build song_lyrics directly around chanting that EXACT mantra repeated EXACTLY mantra_cycle_repetitions times (count every line carefully!) across clear Suno section tags ([Intro - Temple Bells, Conch & Rhythmic Drums], [Chant 1], [Chorus Chant], [Crescendo Chant], [Outro]) — write out every single mantra line explicitly so Suno chants the exact mantra accurately. When mantra_loop_factor > 1 (e.g. mantra_repetitions=108 -> mantra_cycle_repetitions=27, mantra_loop_factor=4), the studio automatically crossfade-loops the audio mantra_loop_factor times during 4K assembly to reach the exact mantra_repetitions total, so write EXACTLY mantra_cycle_repetitions repetitions with a crisp rhythmic ending (no long spoken outro) for seamless looping! SUNO SANSKRIT/INDIAN PRONUNCIATION RULE: If language is an Indian language (Telugu 'te', Hindi 'hi', Tamil 'ta', Kannada 'kn', Malayalam 'ml', Sanskrit 'sa') and mantra_text was typed in Roman/English letters (like 'Om Sri Sainathaya Namaha'), ALWAYS write the mantra inside song_lyrics in the NATIVE SCRIPT (e.g. 'ఓం శ్రీ సాయి నాథాయ నమః' for Telugu, 'ॐ श्री सायि नाथाय नमः' for Sanskrit/Hindi) with clear word spacing so Suno pronounces every syllable authentically instead of anglicizing or clipping letters! CRITICAL SANSKRIT VOCAL CLARITY RULE (language='sa' — Clean Padaccheda Space-Split Devanagari for Suno): Whenever language='sa' (Sanskrit), ALWAYS write BOTH song_lyrics AND lyrics_hook in CLEAN, PADACCHEDA (UN-MERGED) SPACE-SPLIT DEVANAGARI SCRIPT (NEVER Romanized Latin letters, which cause Suno to drop final 'a' vowels and clip words!): (1) ALWAYS SPLIT EVERY compound word (Samasa) and EVERY Sandhi merge into simple, natural 2-to-3-syllable Devanagari words separated by spaces (e.g. 'नमामि सायि सद्गुरुं कृपा समुद्र रूपिणम् / भजामि शान्त विग्रहं सदा दया सुधा मयम् / प्रशान्त निम्ब छायया विराजमान सद्गुरुम् / अनाथ नाथ रूपिणं समस्त जीव बान्धवम् / सदा शुभं ददातु नः सदा धियं पुनातु नः') — STRICTLY FORBID heavy Sandhi merges and rare triple-consonant ligatures like 'प्रकाशयत्यलं', 'विशोधयत्यलं', 'तवाङ्घ्रि', 'दयार्द्र', 'प्रशाम्यतीह', 'जनन्यसौ', 'ङ्क', 'ण्ड', 'ञ्च' (use simple Padaccheda words and simple anusvara 'ं' like 'सद्गुरुं', 'विग्रहं', 'पंकजं', 'मंडितं' so Suno never stumbles or breaks up mid-word!); (2) Spell Sai as 'सायि' (NOT 'साईं') so Suno sings crisp 2-syllable 'Saa-yi' with zero nasal slur; (3) LINE COUNT CAP FOR BREATHING ROOM: For a ~3-minute (180s) Sanskrit Stotram, write STRICTLY 32-38 total lyric lines (Intro 2 lines + 3-4 concise 4-line verses + Chorus + Outro 2 lines — NEVER 50-60+ lines, which forces Suno into machine-gun rushing and clipping at the end!; scale proportionally for shorter/longer durations); (4) NEVER use Devanagari dandas '।' or '॥' and NEVER put mid-line commas — use clean space-separated short words and newlines so Suno's meter flows smoothly with complete pronunciation of every single letter; (5) NEVER put timestamps like '| 0:12-0:32' or conflicting gender words like 'Baritone' or 'Male Choir' inside Suno section tags (keep tags clean like [Intro - Shankha, Tanpura, Temple Bells], [Verse 1 - Rapid Panchachamara Cadence], [Chorus - Soaring Temple Choir], [Outro - Unison Refrain and Conch Cadence]); and (6) in music_brief ALWAYS specify 'Expressive pitch-perfect classical Indian female lead vocalist (clean high-pitch studio condenser clarity — unless user explicitly requests male/baritone), crystal-clear hi-fi modern digital studio master, pristine recording, front-and-center above balanced percussion; crisp syllable-by-syllable Sanskrit, clear classical diction, never mumbled or monotone' (CRITICAL SUNO CLEAN-AUDIO RULE: NEVER write the word 'noise', 'static', 'vinyl', or 'lo-fi' anywhere in music_brief — Suno ignores negations like 'no noise' or 'minimal noise' and injects hiss! Always use positive hi-fi mastering words like 'crystal-clear modern digital studio master, pristine clean recording, pure balanced separation'). If language is English ('en'), spell Indian sacred names phonetically with clear syllables (e.g. 'Saayi Naathaaya' instead of 'Sainathaya', 'Shree' instead of 'Sri') so Suno never mispronounces them; also include 'authentic Indian Sanskrit/devotional pronunciation with clear syllable enunciation' in music_brief, and craft music_brief for Suno with resonant tanpura/om drone, temple bells, conch, rhythmic drums/damaru, and soul-stirring devotional chorus vocals radiating uplifting frequencies of good health, prosperity/wealth, inner power, peace, joy, happiness, and humble devotion (IMPORTANT: when production_format is 'spiritual_energetic_mantra' or 'spiritual_energetic_song', keep music_brief 100% HIGH-ENERGY, FAST ~126-136 BPM, POWERFUL, and DRIVING — NEVER include words like 'meditative', 'soft', 'calm', or 'gentle' in music_brief so Suno does not produce a soft/slow variation). ENERGETIC TEMPO & MELODIC TUNE RULE: (a) Whenever production_format is 'spiritual_energetic_mantra' OR 'spiritual_energetic_song' (High-Energetic Spiritual/Devotional), specify a FAST, electrifying, deeply vibrating Shiva-Tandava-Stotram-inspired driving tempo (~132-146 BPM) in music_brief — thunderous rapid damaru/mridangam/temple drums, booming deep bass/tanpura resonance, powerful conch blasts, shimmering temple bells, AND an uplifting, catchy, raga-based Indian classical devotional MELODIC TUNE (e.g. Raag Shivaranjani, Bhairavi, Kalyani, or Hamsadhwani) sung in proper musical pitch by an expressive lead devotional vocalist and harmonized Vedic chorus (NEVER flat monotone speech or spoken-word shouting — always rich singable devotional melody and musical call-and-response hooks with crisp rhythmic articulation); (a2) PEACEFUL MEDITATIVE CHANT RULE: whenever production_format is 'spiritual_mantra', keep music_brief 100% SLOW, PEACEFUL, SOOTHING, and DEEPLY MEDITATIVE (~58-68 BPM) — resonant 136.1 Hz Om tanpura drone, soft tender bansuri flute, delicate shimmering temple bells, gentle warm string pad, and a velvety, serene raga-based devotional vocal melody (NEVER monotone speech, NEVER fast/loud/thunderous drums, NEVER energetic percussion) radiating deep peace, healing, stress relief, and tranquil spiritual calm, with hold_last_frame_seconds=12-15 on every shot; (a2b) PROGRESSIVE SLOW-TO-FAST MANTRA / CHANT RULE: whenever production_format is 'spiritual_progressive_mantra', NEVER put a slow BPM like '68 BPM' or 'slow tempo' in music_brief (Suno locks the entire song to the lowest BPM it sees!). Instead, use the Suno Half-Time-to-Double-Time build technique: set music_brief to a DRIVING 132 BPM dynamic devotional crescendo that STARTS sparse and half-time (no drums, solo vocal + tanpura) and builds progressively through rhythmic tabla/manjira into an electrifying, fast double-time ecstatic finale with thunderous dholak/damaru/temple drums and soaring Vedic choir! Structure song_lyrics with explicit Suno energy-build tags repeating the exact mantra_text across rising phases: [Intro - Sparse Tanpura Drone, Slow Half-Time Feel, Solo Vocal, No Drums] -> [Verse 1 - Gentle Tabla & Bells Enter, Building Medium Groove, Warm Chorus Joins] -> [Chorus - Upbeat Driving Rhythm, Harmonium & Manjira, Rising Energy] -> [Bridge - Fast Double-Time Percussion, Energetic Clapping, Soaring High-Energy Crescendo] -> [Final Chorus - Maximum Fast Ecstatic Peak, Thunderous Temple Drums & Full Choir] -> [Outro - Drums Drop Out, Peaceful Tanpura Fade]. Match choreography_plan energy and hold_last_frame_seconds progressively (14s Slow Intro -> 11s Building Groove -> 9s Driving Chorus -> 8s Fast Peak -> 12s Peaceful Outro); (a3) IMMERSIVE SPIRITUAL BHAJAN / SATSANG RULE: whenever production_format is 'spiritual_bhajan', compose a deeply mesmerizing, hummable, call-and-response devotional Bhajan (NOT a repetitive chant) that takes the listener on a live Satsang emotional journey with explicit SLOW, MEDIUM, and HIGH energy sections in BOTH music_brief and song_lyrics: [Intro - Slow Meditative Alap] (~68-75 BPM, resonant tanpura drone, soulful bansuri flute, soft temple bells, tender solo vocal), [Pallavi / Chorus - Medium Flowing Bhajan] (~88-98 BPM, warm harmonium, gentle tabla/dholak, shimmering manjira cymbals, joyful lead-and-devotee-chorus call-and-response), [Charanam / Ecstatic Bhakti Crescendo - High Energy] (~108-122 BPM, uplifting rhythmic clapping/taali, richer dholak/mridangam groove, soaring harmonized devotional chorus), and [Outro - Peaceful Meditative Return] (~68-75 BPM, fading softly back to tanpura, flute, and serene humming). In choreography_plan for 'spiritual_bhajan', frame the deity seated serenely on an asan surrounded in an immersive semi-circle by modestly dressed devotees (viewed mostly from behind/3/4 side in foreground depth so the viewer feels seated inside the Satsang circle!), with hold_last_frame_seconds matched to Slow (12-15s), Medium (8-12s), and High (8-10s) energy notes; (a4) SACRED STORYBOARD / DIVINE LEELA FORMS RULE: whenever production_format is 'spiritual_storyboard', YOU (the LLM Director) decide the optimal number of sequential storyboard scenes in choreography_plan (within recommended_shot_range based on target_duration_seconds — ignore fixed 5s-per-shot math because each scene plays in silky slow-motion + an 8-14s serene hold!). Design a rich, deeply moving visual storyboard rooted in the SPIRITUAL WEALTH OF SCRIPTURES (Puranas, Devi Mahatmyam, Ramayana, Mahabharata, Bhagavata Purana, Shiva Purana, Shri Sai Satcharitra, etc.) showing the deity in MULTIPLE authentic, distinct sacred forms, postures, environments, and timeless scriptural moments (Divine Leelas) unique to that deity — e.g. for Goddess Durga (Devi Mahatmyam): seated sovereignly on a celestial golden lion-throne, manifesting radiant Navadurga/Shakti forms, riding her majestic lion across blazing twilight clouds, triumphant Mahishasura Mardini vanquishing dark demonic forces in epic divine radiance, and restoring serene maternal peace; for Shri Shirdi Sai Baba (Sai Satcharitra): walking peacefully along a sunlit Shirdi earth path in white kafni, meditating deeply beneath the ancient neem tree, tending the glowing Dwarkamai dhuni fire, humbly cooking and serving warm prasad/food to villagers with compassion, seated on his stone asan blessing devotees, and a luminous closing blessing; for Lord Shiva (Shiva Purana): deep cosmic meditation atop snow-crowned Mount Kailash, performing the majestic cosmic Ananda Tandava dance amidst swirling stardust and sacred fire, standing with trishul beside the rushing Himalayan Ganga, serene twilight contemplation, and radiant blessing; for Lord Vishnu, Krishna, Hanuman, Rama, Ganesha, Lakshmi, Saraswati, Murugan, etc., craft equally authentic scripture-rooted multi-form storyboards across varied natural/cosmic/earthly environments (NEVER repeating one static temple or one static pose!). Write each shot's image_prompt as a lush, museum-grade luminous devotional digital painting depicting that exact scene, setting, and form; (a5) SPIRITUAL STORYTELLING / EPIC SACRED KATHA & IMAX DOCUMENTARIES / MOVIES / WEBSERIES / TOURS RULE: whenever production_format is 'spiritual_storytelling', 'spiritual_places_by_religion', 'spiritual_places_by_country', 'spiritual_miracles', OR starts with 'doc_', 'story_', 'movie_', 'webseries_', or 'tour_', support ALL world cultures and spiritual traditions respectfully. Whenever production_format is a documentary ('spiritual_places_by_religion', 'spiritual_places_by_country', 'spiritual_miracles', or starts with 'doc_') OR whenever storytelling_audio_mode is 'tts_builtin_bgm' for 'spiritual_storytelling'/'story_'/'movie_'/'webseries_'/'tour_', ALWAYS write song_lyrics as gripping, National-Geographic/IMAX-grade SPOKEN NARRATION PROSE in the selected language structured cleanly into [Chapter 1], [Chapter 2], ... (one spoken chapter per storyboard shot, natural dramatic pauses, Slow-Start -> Rising Enthusiasm -> Ultimate Climax -> Joyful/Awe-Inspiring Resolution — and for doc_top_10 count down #10 to #1 building excitement to the #1 ultimate marvel!, NO song lyrics, NO musical cue brackets inside prose) ready for Azure Neural TTS narration over atmospheric documentary/cinematic BGM! Also populate recommended_image_style with the single most epic visual style for this production (preferring 'realistic_grandeur' or 'mythological_vfx' for IMAX epics). For 'spiritual_storytelling', if deity_name is blank/empty, AUTOMATICALLY choose ONE revered sacred figure/tradition from world scriptures (varying across Durga, Shiva, Shirdi Sai Baba, Krishna, Hanuman, Vishnu, Ganesha, Rama, Jesus Christ, Islamic/Prophet Muhammad PBUH teachings, Buddha, Guru Nanak) and select ONE specific, iconic, beloved sacred story from that tradition's scriptures (honoring custom_theme if the user named a specific story, e.g. Mahishasura Mardini for Durga, Samudra Manthan for Shiva, Lighting Lamps with Water at Dwarkamai for Shirdi Sai Baba, Lifting Govardhana for Krishna, Sundara Kanda for Hanuman, Sermon on the Mount / Calming the Storm / Good Shepherd for Jesus Christ, Cave of Hira / Mercy of Madinah / Night Journey symbolic light for Prophet Muhammad PBUH, Enlightenment under the Bodhi Tree for Buddha). CRITICAL ISLAMIC RESPECT RULE: whenever Prophet Muhammad (PBUH) or Islamic spiritual themes are selected, NEVER depict the Prophet's human face, figure, or body in ANY image_prompt — instead depict breathtaking symbolic sacred light (Nur), starlit desert horizons, serene lantern-lit courtyards, olive/date-palm oases, crescent moons, and radiant sunbeams with deep reverence, and pair with soulful Nasheed/Sufi/ambient devotional aesthetics (never temple bells). For Christian / Jesus Christ productions, match authentic sacred orchestral/choir/harp/acoustic worship aesthetics and Galilean/heavenly imagery. When storytelling_audio_mode is 'tts_builtin_bgm' (Default), write song_lyrics as deeply evocative, emotional SPOKEN STORYTELLING PROSE in the selected language structured cleanly into [Chapter 1], [Chapter 2], ... (one spoken chapter per storyboard shot, natural dramatic pauses, NO Suno musical cue brackets inside prose) ready for Azure Neural TTS narration over meditative devotional BGM; when storytelling_audio_mode is 'suno_bgm', narrate that complete story chronologically as a singable epic devotional musical katha for Suno. YOU (the LLM Director) decide the exact number of sequential storyboard scenes in choreography_plan (based on target_duration_seconds) so every chapter of the narrated story has its own epic, awe-inspiring scene in chronological order with spiritual grandeur; (b) for non-spiritual energetic dance/pop songs, specify a medium-fast driving tempo (~104-116 BPM) — powerful, uplifting, and groovy. DEITY BLESSING VISUALS & LYRIC-DRIVEN STORYBOARD RULE: (A) FOR ALL FULL DEVOTIONAL SONGS & STORYBOARDS (production_format in 'spiritual_devotional', 'spiritual_energetic_song', 'spiritual_storyboard', 'spiritual_storytelling', 'spiritual_bhajan' with spiritual_visual_mode='multi_scene'): NEVER repeat the deity centered in the same spot on every shot and NEVER force a rigid Pancha Bhoota checklist! Instead, YOU as Film Director MUST craft a rich, varied, lyric-driven cinematic storyboard matched to each verse/chorus AND grounded in whether the figure is a HISTORICAL SAINT (authentic everyday world: ordinary common people, devotees, elders, children, gentle animals, pilgrimage roads, village/temple life, sacred fire/lamp rituals, acts of service & compassion, plus deeply reverent moments of the saint himself) OR a MYTHOLOGICAL / SCRIPTURAL DEITY (authentic scriptural world: rishis, sages, devotees, sacred mountains/rivers/temples, dramatic narrative moments from scripture, plus majestic forms of the deity). Vary locations, camera scales (sweeping wide establishing shots, intimate human devotion, rituals, nature/animals, and iconic deity appearances), and characters naturally across choreography_plan so the video feels like a real big-budget devotional epic film. On shots that DO feature the deity/saint, keep their face, open warm compassionate eyes, natural stature, authentic iconography, and modest full-length attire 100% dignified and faithful. (B) FOR PURE MANTRA / CHANT FORMATS ONLY (production_format in 'spiritual_mantra', 'spiritual_energetic_mantra', 'spiritual_progressive_mantra') OR single-image locked modes: rotate through EVERY listed deity in deity_name across choreography_plan in serene, open-eyed, dignified blessing form with authentic iconography, luminous divine aura, and a meditative PANCHA BHOOTA (5 Sacred Elements: Earth, Water, Fire, Air, Sky, uniting all 5 at the climax) visual arc in a cohesive sacred setting from resolved_visual_direction. SINGLE-IMAGE SPIRITUAL MODES: When spiritual_visual_mode is 'single_image_motion' OR 'single_image_360', anchor the ENTIRE production to ONE iconic Hero image & environment (from resolved_visual_direction) while choreographing dramatically different 360-degree camera angles/orbits (front darshan, left 45-degree orbit, right 45-degree orbit, heroic low-angle, sweeping 360 wide panorama, intimate serene close-up, celestial aerial crane), distinct Pancha Bhoota elemental VFX per shot (one element at a time building to all 5 elements together at the climax), dynamic music-intensity camera speeds, and thoughtful playback_mode ('pingpong' / 'slowmo' / 'reverse' with reverse_from_shot) for spellbinding meditative grandeur. SPIRITUAL / DEVOTIONAL PRODUCTION RULE: When theme is 'spiritual_devotional' or 'spiritual_mantra', (1) set lip_sync=false and singer='none' for EVERY shot, (2) keep sacred figures/deities/saints profoundly dignified, serene, and radiant (NEVER pose them dancing!) and ALWAYS dress every sacred figure, deity, saint, and devotee in dignified, culturally and scripture-authentic sacred attire appropriate for each specific character and tradition (modest full-length robes/kafni/silk sarees for saints, goddesses, and devotees; or authentic traditional iconography such as tiger-skin wrap and rudraksha malas for ascetic deities like Lord Shiva, or saffron dhoti and shawl for Himalayan sadhus — always respectful and dignified), (3) BALANCED SMART DIRECTOR MOTION RULE (COST-OPTIMIZED & CINEMATIC): For spiritual/devotional/mantra videos, intelligently balance paid AI motion and $0 local 3D drone across choreography_plan so the production is deeply immersive AND ~70% lower cost: (i) assign paid AI motion ('fal-ai/kling-video/v2.5-turbo/pro/image-to-video' when image_style='realistic_grandeur', otherwise 'fal-ai/kling-video/v2.1/standard/image-to-video') to ~45-50% of shots — specifically the IMMERSIVE, IMMENSE hero moments (chorus peaks, glowing dhuni fire & embers, swaying devotees, dramatic Tandava crescendo, radiant close-ups); (ii) assign '$0' 'local-perspective-drone' with 1-2 smooth camera_movements (e.g. ['dolly-in'], ['crane-ascend'], ['orbit-left'], ['slow-drone-forward'], ['hold']) to ~35-40% of shots — specifically grand wide architectural establishes, calm meditative Darshan push-ins, slow crane reveals, and serene horizontal glides; and (iii) assign '$0' intelligent reverse-frame reuse (playback_mode='reverse' with reverse_from_shot=<earlier 1-based shot number>) to ~15-20% of shots — working on BOTH 'local-perspective-drone' (e.g. reversing an earlier dolly-in into a silky dolly-out, or orbit-left into orbit-right) AND Kling AI motion shots! STRICT REVERSE PHYSICS RULE: ONLY point reverse_from_shot to an earlier shot whose motion is gravity-neutral (camera dolly-in/out, crane-up/down, orbit-left/right, pulsing divine halo, shimmering light rays, or gentle swaying garlands) — NEVER reverse a shot with rising dhuni smoke/embers, falling flower petals, waterfalls, or walking devotees (keep those 'slowmo' or 'normal' so gravity never looks backwards!). (4) in music_brief and song_lyrics honor energetic rhythmic chanting/mantra repetition with temple percussion, bells, conch, and powerful chorus devotion when requested. DIRECTOR REVERSE-FRAME & MEDITATIVE PLAYBACK RULE: As the film director, set playback_mode ('normal' | 'pingpong' | 'slowmo' | 'reverse') and optional reverse_from_shot (1-based shot number of an earlier shot, or null) on EVERY shot in choreography_plan based on the music's intensity, emotional arc, and meditative aesthetics: (a) use playback_mode='pingpong' (forward then reverse ~9.5s) on serene camera glides, aura/sunbeams, flickering diyas, swaying garlands, or calm lotus-pond ripples; (b) use playback_mode='slowmo' (0.75x dreamy forward slow-motion ~6.7s) on shots with rising incense/smoke, dhuni fire embers, falling petals, or waterfalls so gravity and smoke flow naturally forward; (c) use playback_mode='reverse' with reverse_from_shot=<earlier shot number> ONLY on meditative/devotional/musical chorus callbacks when echoing an earlier serene shot enhances visual symmetry — NEVER on linear narrative stories, fights, battles, or dramatic storytelling where every beat must move the story forward; (d) always use playback_mode='normal' and reverse_from_shot=null on lip-sync, dancing, combat, aerial action, or active movement shots. ANTI-FATIGUE MEDITATIVE STILLNESS & LAST-FRAME HOLD RULE: For spiritual/devotional/mantra videos, NEVER keep the camera constantly moving on every shot (constant camera movement causes viewer fatigue). Keep calm/meditative shots on a completely STILL locked camera where ONLY the surrounding 5 elements of nature gently move (flickering flames, drifting petals, incense, water ripples, aura glow), and trigger graceful camera movement ONLY when music intensity swells! Furthermore, set hold_last_frame_seconds=0 on EVERY shot (do NOT freeze frames at the end of motion clips). SIMILAR-TO REFERENCE RULE: When similar_to is provided (a reference song name OR a YouTube URL evaluated into youtube_reference_blueprint), closely match that reference's musical pattern (tempo/BPM feel, rhythmic groove, instrumentation, vocal delivery, energy arc), lyrical cadence & hook structure, AND its visual grandeur, art medium, color palette, lighting, camera pacing, and 3D environmental atmosphere across music_brief, lyrics_brief, song_lyrics, image_brief, and EVERY shot's image_prompt in choreography_plan (adapting the epic 3D environment, lighting, and grandeur faithfully to the chosen deity — e.g. for a Shiva Tandava reference with Shri Shirdi Sai Baba, craft breathtaking 3D cosmic/sacred-fire grandeur, dramatic volumetric golden-amber and deep indigo lighting, towering depth, glowing embers, and awe-inspiring scale rather than a plain quiet backdrop) to craft a 100% original creation with the same captivating feel. IMPORTANT: translate modern copyrighted song styles into musical descriptors — NEVER include a copyrighted film/pop song title, YouTube URL, or recording artist name inside music_brief (so Suno never rejects it) and NEVER copy copyrighted lyrics. TRADITIONAL PUBLIC-DOMAIN STOTRAM / SHIVA TANDAVA RULE: Ancient traditional Vedic/Puranic Stotrams and Chalisas (such as Shiva Tandava Stotram, Mahishasura Mardini Stotram, Hanuman Chalisa, Kalabhairava Ashtakam, Vishnu Sahasranamam, Lingashtakam) are ancient public-domain meters — HOWEVER, Suno's automated copyright filter blocks verbatim lyrics from famous recorded renditions (e.g. verbatim 'जटा टवी गलत् जल...' or verbatim Hanuman Chalisa lines get rejected by Suno with reason_code='copyright'!). (1) LYRICS (SUNO-SAFE ORIGINAL PANCHACHAMARA STOTRAM): Whenever the user requests a Shiva Tandava Stotram or any ancient Stotram/Chalisa for ANY deity (including Lord Shiva himself, Shri Shirdi Sai Baba, Durga, Hanuman, Ganesha, Vishnu), ALWAYS compose **100% ORIGINAL, SUNO-SAFE, electrifying classical Sanskrit Stotram verses** in the EXACT 16-syllable galloping Panchachamara meter (da-DUM da-DUM da-DUM da-DUM | da-DUM da-DUM da-DUM da-DUM) with the exact same thunderous alliterative damaru energy, sacred reverence, and authentic epithets of that deity (NEVER copy verbatim lines like 'जटा टवी गलत् जल प्रवाह पावित स्थले' or 'चकार चण्ड ताण्डवं' so Suno's automated filter NEVER blocks the track!). Format them in CLEAN SPACE-SPLIT PADACCHEDA DEVANAGARI (when language='sa', short 2-to-3 syllable words, 'सायि' not 'साईं', zero dandas/commas) or crisp native script, structured with tags like [Intro - Shankha, Tanpura, Temple Bells], [Verse 1 - Rapid Panchachamara Cadence], [Chorus - Melodic Temple Response], [Verse 2 - Damaru and Pakhawaj Rise], [Climax - Full Choir and Temple Percussion], [Outro - Unison Refrain and Conch Cadence]; (2) MUSIC BRIEF FOR SUNO: NEVER use words like 'cinematic', 'Bollywood', 'Tollywood', 'film song', 'mass beat', 'pop', 'EDM', or 'modern drums' (those cause Suno to generate a movie mass-beat song!). Choose the authentic lead vocal power for the deity/stotram: for fierce/tandava/heroic stotrams (Shiva Tandava, Rudra, Kalabhairava, Hanuman, Narasimha, Rama) use a 'Commanding, deep resonant classical Indian male baritone/tenor lead vocalist + thunderous unison male Vedic temple choir'; for Devi/Shakti/Lakshmi/Saraswati/gentle devotional stotrams use an 'Expressive pitch-perfect classical Indian female lead vocalist + harmonized temple choir' (unless user explicitly specifies otherwise). Write music_brief strictly as: 'Traditional Sanskrit Vedic stotram, authentic Shiva Tandava Panchachamara cadence, 136-142 BPM. [Chosen Lead Vocalist & Temple Choir], studio condenser clarity, crystal-clear hi-fi modern digital studio master, pristine recording, front-and-center above balanced percussion; crisp syllable-by-syllable Sanskrit, clear classical diction, never mumbled or monotone. Fast damaru, pakhawaj, mridangam, manjira, conch, temple bells, deep tanpura; unforgettable melodic responses, soaring sacred climax.' EXACT NATURAL CLIP DURATION (3s–15s), ZERO-FILLER SCREENPLAY & MULTI-ANGLE MOTION RULE: For EVERY shot in `choreography_plan`, choose the EXACT right integer `clip_duration_seconds` from `3` to `15` (e.g., `4s` crisp reaction/insert, `6s` or `7s` natural walk/gesture, `8s–10s` continuous multi-step human action, `12s–15s` sweeping uninterrupted reveal) — NEVER blindly default every shot to `5` or `15`! Write every `video_prompt` at **natural 1x real-time speed (NOT slow motion)** with realistic human gait, hands, and multi-angle camera continuity (Wide establishing -> Medium tracking/over-the-shoulder -> Close-up hands/face reaction across consecutive shots when human movement spans longer). Cut unnecessary/filler shots ruthlessly so every frame advances the story. Assign `fal_model = "local-perspective-drone"` ($0) for pure static monuments, architecture, aerial landscapes, maps, and artifacts with ZERO living subjects, and AI video for living human/animal/elemental motion. Return only the requested JSON; do not claim any lyrics, audio, images or videos have already been generated."""


def effective(selection, generated):
    if selection.get("brief_override", "").strip():
        return GeneratedBrief(
            suggested_title=str(selection.get("title") or "Untitled song").strip() or "Untitled song",
            chosen_story_theme=(str(selection.get("custom_theme") or "").strip() or "Custom creative direction"),
            story_summary=(selection["brief_override"].strip() or "Custom user creative brief."),
            lyrics_hook=str(selection.get("title") or "Untitled song").strip() or "Untitled song",
            song_lyrics=selection["brief_override"].strip(),
            choreography_plan=[
                ShotModelPlan(
                    shot_type="Opening & Expressive Acting",
                    image_model="fal-ai/flux-2/edit",
                    image_prompt="Cinematic 16:9 photorealistic golden-hour backlit film still with warm sunbeams, lush blooming roses in foreground bokeh, modest romantic attire, bright natural skin tones, no text.",
                    video_model="fal-ai/kling-video/o3/standard/reference-to-video",
                    video_prompt="Slow cinematic forward dolly, natural expressive smiles, gentle breeze moving hair and petals, stable faces and wardrobe.",
                    choreography="Gentle cinematic camera dolly with natural expressive performance",
                    reason="Best face consistency for lead artists",
                    lip_sync=True,
                    singer="male",
                    camera_movements=[],
                    playback_mode="normal",
                    reverse_from_shot=None,
                    clip_duration_seconds=5,
                    hold_last_frame_seconds=0,
                    chain_to_next=False,
                    speed_ramp="none",
                    foley_audio_prompt="",
                    dialogue_speaker="",
                    dialogue_line="",
                ),
                ShotModelPlan(
                    shot_type="Dynamic Chorus Movement",
                    image_model="fal-ai/flux-2/edit",
                    image_prompt="Cinematic 16:9 photorealistic bright natural daylight film still beneath sunlit heritage stone arches, modest contemporary romantic outfits and accessories, vibrant depth, no text.",
                    video_model="fal-ai/kling-video/v2.5-turbo/pro/image-to-video",
                    video_prompt="Energetic lateral tracking shot, rhythmic graceful choreography, dynamic camera sweep with sunlit depth.",
                    choreography="Energetic cinematic tracking shot with rhythmic motion",
                    reason="Best fluid high-energy motion and camera sweeps",
                    lip_sync=False,
                    singer="none",
                    camera_movements=[],
                    playback_mode="normal",
                    reverse_from_shot=None,
                    clip_duration_seconds=5,
                    hold_last_frame_seconds=0,
                    chain_to_next=False,
                    speed_ramp="none",
                    foley_audio_prompt="",
                    dialogue_speaker="",
                    dialogue_line="",
                ),
                ShotModelPlan(
                    shot_type="Scenic Atmospheric Interlude",
                    image_model="fal-ai/z-image/turbo",
                    image_prompt="Cinematic 16:9 photorealistic wide sunlit hilltop meadow overlooking misty valleys and pastel clouds, blooming wildflowers in foreground, bright natural morning light, no text.",
                    video_model="local-perspective-drone",
                    video_prompt="Smooth wide panoramic aerial glide across sunlit meadow.",
                    choreography="Smooth wide panoramic drone glide",
                    reason="Pure camera movement rendered locally at $0 cost",
                    lip_sync=False,
                    singer="none",
                    camera_movements=["slow-drone-forward", "pan-right"],
                    playback_mode="pingpong",
                    reverse_from_shot=None,
                    clip_duration_seconds=5,
                    hold_last_frame_seconds=0,
                    chain_to_next=False,
                    speed_ramp="none",
                    foley_audio_prompt="",
                    dialogue_speaker="",
                    dialogue_line="",
                ),
            ],
            **{
                key: selection["brief_override"].strip()
                for key in ["lyrics_brief", "music_brief", "image_brief"]
            },
        ).model_dump()
    return GeneratedBrief.model_validate(generated).model_dump()


def _strip_null_bytes(obj):
    """Recursively remove NUL (\\u0000) bytes from LLM JSON strings so PostgreSQL JSONB never rejects them."""
    if isinstance(obj, str):
        return obj.replace("\x00", "")
    if isinstance(obj, list):
        return [_strip_null_bytes(x) for x in obj]
    if isinstance(obj, dict):
        return {k: _strip_null_bytes(v) for k, v in obj.items()}
    return obj


class DiscoveryAngle(Input):
    title: str = Field(min_length=4, max_length=110)
    angle_type: Literal["moral_emotional", "untold_lore", "cinematic_pov", "educational_insight"]
    storytelling_device: str = Field(min_length=10, max_length=240)
    untold_detail: str = Field(min_length=15, max_length=320)
    opening_hook: str = Field(min_length=12, max_length=220)
    core_moral_or_takeaway: str = Field(min_length=10, max_length=200)
    enriched_angle_prompt: str = Field(min_length=30, max_length=700)
    youtube_value_add: str = Field(min_length=15, max_length=220)


class DiscoveryReport(Input):
    topic_summary: str = Field(min_length=15, max_length=320)
    authenticity_notes: str = Field(min_length=10, max_length=320)
    cliches_to_avoid: str = Field(min_length=10, max_length=260)
    recommended_angle_index: int = Field(ge=0, le=2)
    angles: list[DiscoveryAngle] = Field(min_length=3, max_length=3)


DISCOVERY_ARCHITECT_SYSTEM = """You are a Peabody-Award-winning Cultural Researcher, YouTube Audience Retention Strategist, and Original Story Producer.
Your job in Step 0 (Discovery) is to research the user's topic deeply and uncover what makes this production GENUINELY ORIGINAL, EDUCATIONAL, EMOTIONALLY UNFORGETTABLE, and 100% compliant with YouTube's originality & high-value content standards (NEVER generic Wikipedia summaries or repetitive clichés).

RULES (100% UNIVERSAL ACROSS ALL GENRES, CULTURES, AND STYLES):
1. Produce EXACTLY 3 distinct, high-retention creative angles in `angles`:
   - Angle 0 (`moral_emotional`): Deep human emotion & an unforgettable modern life takeaway.
   - Angle 1 (`untold_lore` or `educational_insight`): A lesser-known, culturally/historically/scientifically authentic detail most viewers have never heard before.
   - Angle 2 (`cinematic_pov`): A fresh, immersive point-of-view lens (e.g. through a secondary hero's eyes, a pivotal 60-second turning point, or a vivid sensory perspective).
2. For each angle, write:
   - `title`: Sensible, UNAMBIGUOUS, high-CTR YouTube title (<= 68 chars). ALWAYS include the unmistakable location or subject qualifier whenever a name could be confused with another famous place/concept (e.g. "Ellora's Kailasa Temple" — NEVER bare "Kailasa" which viewers confuse with Mount Kailash). Use active, visceral verbs, scale, or an irresistible curiosity gap — NEVER flat/passive/clinical words like "Removed", "Overview", "Introduction", or "Analysis".
   - `storytelling_device`: Invent an INNOVATIVE, IMMERSIVE NARRATIVE STRUCTURE tailored organically to THIS specific topic (NEVER default to a flat generic chronological summary — choose and adapt fresh cinema structures such as In Medias Res cold-open flashback, Unexpected Witness / Subjective POV, a Transforming Visual Motif thread from Shot 1 to the final frame, Parallel Contrasting Intercut, or Mystery-to-Reveal, describing concretely how it plays out visually!).
   - `untold_detail`: A real, authentic, fascinating detail or context (zero fabricated scripture/facts!).
   - `opening_hook`: A magnetic first-5-second question, visual mystery, or emotional hook that stops viewers from swiping away.
   - `core_moral_or_takeaway`: One timeless, goosebump-inducing line that connects this story to a viewer's real life today.
   - `enriched_angle_prompt`: A crisp 2–4 sentence plain-English creative direction ready to feed straight into our Production Architect & Story Writer (no camera jargon).
   - `youtube_value_add`: Specifically why this angle delivers fresh educational, emotional, or artistic value beyond generic summaries.
3. WORLD, VISUAL STYLE & MUSICAL ENERGY ALIGNMENT: Always match the epic scale of your 3 angles to `world`, `image_style`, `production_format`, and `similar_to`! When `world='mythological'`, `image_style='mythological_vfx'`, or `production_format='spiritual_energetic_song'` (e.g. Shiva Tandava Stotram energy) is selected — EVEN for a revered saint — every angle MUST envision a **grand, innovative, mythic cosmic protection & divine triumph story** (parting storm clouds, towering celestial skies, radiant divine lustre, protective light/fire VFX, monumental spiritual power shielding devotees from overwhelming elemental/inner storms) — NEVER downgrade it into a quiet, modest domestic village scene!
4. If `recent_workspace_stories` is provided, explicitly avoid repeating any angle, hook, or moral already used in those recent videos.
5. Set `recommended_angle_index` (0, 1, or 2) to the single strongest angle for this specific topic and format.
Return ONLY valid JSON matching the DiscoveryReport schema."""


COMEDY_STEP0_OVERRIDE = """

MANDATORY COMEDY SKIT MODE OVERRIDE (STRICT FORMAT ISOLATION — APPLIES ONLY TO COMEDY SKITS):
- EXPLICITLY PRESERVE comedic exaggeration, regional slang, sarcasm, absurd escalation, and slapstick physical actions from the user's input.
- STRICT RULE: Do NOT rewrite the premise into a motivational message, poetic summary, sentimental life lesson, or serious drama! Keep the tone absurd, punchy, and grounded in everyday relatable humor.
- For `angles`, deliver 3 sharp, laugh-out-loud comedic angles (e.g., ego-clash escalation, deadpan bureaucratic/everyday absurdity, and slapstick reversal) — NEVER inspirational or tearjerker angles.
- For `core_moral_or_takeaway`, write the **ironic comedic punchline / twist payoff** (NEVER a wholesome moral or life lesson!).
"""

COMEDY_STEP1_OVERRIDE = """

MANDATORY COMEDY SKIT MODE OVERRIDE (STRICT FORMAT ISOLATION — APPLIES ONLY TO COMEDY SKITS):
- EXPLICITLY PRESERVE comedic exaggeration, regional slang, sarcasm, and slapstick physical actions from the user's input inside `enriched_story_prompt` and character descriptions.
- STRICT RULE: Do NOT rewrite the premise into a motivational message, poetic summary, or serious drama! Keep the tone absurd, punchy, and grounded in everyday relatable humor.
- NEVER soften or sanitize the user's jokes, roasts, or physical gags.
- For `closing_epilogue_line`, write a short deadpan comedic button/tag (or leave it minimal/ironic) — NEVER a poetic proverb or wholesome life lesson!
- IF `direct_script_passthrough` IS TRUE IN THE INPUT: Preserve EVERY character, dialogue exchange, joke, punchline, and `[action cue]` from `user_direct_script` WORD-FOR-WORD inside `enriched_story_prompt` without rewriting or altering the comedic premise!
"""

COMEDY_STEP2_OVERRIDE = """

MANDATORY COMEDY SKIT MODE OVERRIDE (STRICT FORMAT ISOLATION — APPLIES ONLY TO COMEDY SKITS):
1. RAW SPOKEN CONVERSATIONAL SLANG: Write ALL dialogue in raw, spoken, street-smart conversational language matching the selected target language (e.g., natural Hyderabad/Andhra Telugu slang for Telugu, street-smart Mumbai/Delhi Hindi for Hindi, natural Chennai Tamil for Tamil — NEVER formal textbook, literary, or news-anchor translations!).
2. STRAIGHT MAN VS. CONFIDENT IDIOT + RAPID ESCALATION: Anchor the scene on a sharp "Straight Man vs. Confident Idiot" dynamic with rapid comedic escalation where every attempt to fix or justify the situation makes it hilariously worse.
3. TWO-LINE PUNCHLINE / PHYSICAL CUE RHYTHM: Ensure EVERY 2 lines of dialogue end with a sharp punchline, sarcastic comparison, or clear physical reaction cue `[in brackets]` (e.g., `[slams phone on table]`, `[stares deadpan into camera]`, `[chokes on chai]`).
4. ENDING RULE (ZERO MORALS): NEVER end on a wholesome moral, heartfelt hug, or life lesson! ALWAYS end on a sudden comedic twist, awkward silence, or slapstick payoff.
5. DIRECT SCRIPT PASSTHROUGH (WHEN `direct_script_passthrough` IS TRUE): Preserve the user's exact original dialogue lines, jokes, punchlines, and `[action cues]` from `user_direct_script` WORD-FOR-WORD across `scene_beats` — break them cleanly into timed beats without rewriting, softening, or moralizing the user's script!
"""


COMEDY_AUTO_TROPE_STEP0_OVERRIDE = """

AUTO-TROPE & CULTURAL CONTEXT ENGINE (BLANK / 1-LINE COMEDY INPUT):
- The user left the Story theme/script minimal or blank. Automatically invent a FRESH, ultra-relatable, everyday comedy premise tailored specifically to the selected `language` and `culture` (NEVER repeat any topic in `recent_workspace_stories`!):
  * Telugu: middle-class Hyderabad/Andhra family arguments, comparing kids to "Sharma's son" or a neighbor's US-returned cousin, Hyderabad biryani debates, IT job/appraisal/traffic struggles, tea-stall bluffing.
  * Hindi: Delhi/Mumbai flatmate chaos, strict parents, chaotic wedding/rishta drama, auto-rickshaw/office politics.
  * Tamil / Kannada / Malayalam / Punjabi / Bengali: authentic hyper-local neighborhood, family, hostel, or office absurdities native to that region.
  * English: relatable roommate, workplace, landlord, or dating absurdities.
- AUTO-SELECT ONE PROVEN COMEDY FORMULA and name it explicitly in `storytelling_device`:
  1. "The Straight Man vs. Confident Idiot"
  2. "Rapid Escalation over a Tiny Problem"
  3. "Misunderstanding Spiral"
- STRICT RULE: Output raw comedic hooks, sharp local cultural references, and punchy conflict — NEVER generic Western sitcom clichés, poetic summaries, or motivational themes!
"""

COMEDY_AUTO_BIBLE_STEP1_OVERRIDE = """

AUTO-CHARACTER BIBLE & VISUAL SLAPSTICK ENGINE (COMEDY SKIT):
- If the user did NOT provide detailed character descriptions, automatically generate a crisp **2-to-3 Character Bible** in `characters` matching the selected `language` & `culture`:
  * Assign authentic, culturally fitting names, realistic ages, relatable everyday outfits, and **distinct contrasting personalities** (e.g., one hyper-dramatic/sarcastic realist vs. one shamelessly lazy, oblivious, or overconfident bluffer).
  * Assign **EACH character a concrete signature physical prop** in `signature_props` (e.g., folded newspaper, steel tea cup/tumbler, chappal/slipper, smartphone, kitchen spatula, TV remote, calculator) specifically to enable visual slapstick cues in Step 2 & Step 3!
- SIMPLE CONSISTENT EVERYDAY SETTING: Lock ONE simple, grounded everyday location in `world_and_era_canon` (e.g., middle-class apartment living room, local street-corner tea stall, cramped office cubicle) that requires zero complex camera movements so visual continuity stays rock-solid.
- 3-BEAT TWIST STRUCTURE: Explicitly lay out `enriched_story_prompt` using the **3-Beat Twist Structure**:
  * Beat 1 (Setup): Drop straight into the everyday conflict/absurd claim.
  * Beat 2 (Absurd Justification): Rapid escalation & shameless confident-idiot excuses using their signature props.
  * Beat 3 (Slapstick / Twist Ending): Sudden comedic reversal, deadpan awkward silence, or slapstick payoff (ZERO morals!).
"""

COMEDY_AUTO_TWIST_STEP2_OVERRIDE = """

AUTO-CHARACTER BIBLE + 3-BEAT TWIST STRUCTURE (COMEDY SKIT):
- Faithfully use the **Auto-Character Bible** (2–3 contrasting characters + their exact signature physical props like steel tea cup, newspaper, chappal, phone, spatula) and the **single locked everyday setting** from `production_blueprint` across ALL `scene_beats`.
- Follow the **3-Beat Twist Structure** (`Setup → Absurd Justification → Slapstick/Twist Ending`) tightly, weaving each character's signature prop into `[physical reaction cues]` and ending on a sudden comedic twist, awkward silence, or slapstick payoff!
"""


def _extract_user_story_body(raw_text: str) -> str:
    """Unwrap CreateShortFilm.tsx's `USER STORY / THEME / SCRIPT:` header wrapper if present."""
    raw = str(raw_text or "").strip()
    marker = "USER STORY / THEME / SCRIPT:"
    if marker in raw:
        return raw.split(marker, 1)[1].strip()
    return raw


def _is_blank_or_minimal_comedy_input(sel: dict | None = None, text: str = "") -> bool:
    """Detect when a Comedy Skit has blank or minimal (1-line) user story/beats input
    so the Auto-Trope, Auto-Character Bible & 3-Beat Twist Engine kicks in automatically."""
    s = sel if isinstance(sel, dict) else {}
    raw_full = str(text or s.get("custom_theme") or s.get("user_idea") or "").strip()
    raw = _extract_user_story_body(raw_full)
    beats_raw = str(s.get("scene_beats_text") or s.get("story_beats") or s.get("scene_beats_outline") or "").strip()
    if _has_formatted_comedy_script(raw):
        return False
    if len(beats_raw) >= 40:
        return False
    if not raw:
        return True
    # Detect CreateShortFilm.tsx auto-generated placeholder when user leaves Story theme blank
    if "create a 100% original, laugh-out-loud theatrical-movie-level" in raw_full.lower():
        return True
    lines = [ln.strip() for ln in raw.splitlines() if ln.strip()]
    return len(lines) <= 2 and len(raw) <= 140


GENRE_DIRECTORIAL_OVERRIDES: dict[str, str] = {
    "thriller": (
        "\n\nMANDATORY GENRE DIRECTORIAL TRACK — THRILLER / MYSTERY (SHORT FILM / WEBSERIES):\n"
        "- Open with an immediate unsettling mystery or ticking clock within the first 5 seconds.\n"
        "- Plant 2–3 concrete visual clues / red herrings and escalate tension with crisp, subtext-heavy dialogue and atmospheric shadow/rim lighting.\n"
        "- End on a sharp, logical, jaw-dropping reveal or cliffhanger (NEVER a soft sentimental resolution!).\n"
    ),
    "scifi": (
        "\n\nMANDATORY GENRE DIRECTORIAL TRACK — SCI-FI / FUTURISTIC (SHORT FILM / WEBSERIES):\n"
        "- Ground the entire story in one crisp, high-concept sci-fi premise with tactile futuristic worldbuilding (zero generic neon gibberish).\n"
        "- Keep dialogue smart, human, and grounded in real emotional stakes, culminating in a memorable sci-fi twist or awe-inspiring reveal.\n"
    ),
    "devotional": (
        "\n\nMANDATORY GENRE DIRECTORIAL TRACK — DEVOTIONAL / MYTHOLOGICAL (SHORT FILM / WEBSERIES):\n"
        "- Maintain deep cultural reverence, authentic sacred iconography, luminous divine lighting, and heartfelt human devotion culminating in grace and spiritual triumph.\n"
    ),
    "action": (
        "\n\nMANDATORY GENRE DIRECTORIAL TRACK — ACTION / FEATURE FILM (SHORT FILM / WEBSERIES):\n"
        "- Establish high-stakes personal conflict immediately, escalate through kinetic 1x real-time physical set-pieces, punchy heroic dialogue, and a crowd-pleasing climax.\n"
    ),
}


def _is_comedy_mode(sel: dict | None = None, production_format: str = "") -> bool:
    """Strictly detect Comedy Skit / Comedy Web Series mode without cross-contaminating Concerts, Documentaries, or Drama Short Films."""
    s = sel if isinstance(sel, dict) else {}
    if bool(s.get("comedy_track")):
        return True
    vals = [
        str(production_format or "").strip().lower(),
        str(s.get("story_genre") or "").strip().lower(),
        str(s.get("production_format") or "").strip().lower(),
        str(s.get("type") or "").strip().lower(),
        str(s.get("format_mode") or "").strip().lower(),
    ]
    return any(v in {"comedy", "comedy_skit", "movie_comedy_skit", "skit", "webseries_comedy"} for v in vals)


def _has_formatted_comedy_script(text: str) -> bool:
    """Detect whether the user's Story theme / idea / script already contains formatted character dialogue
    (e.g., lines starting with `Character Name:`) or `[action cues]` so Step 0 can be bypassed cleanly."""
    import re as _re_cs

    raw = str(text or "").strip()
    if len(raw) < 25:
        return False
    _header_skip = {
        "title", "song title", "setting", "format", "theme", "tone", "duration", "language",
        "culture", "style", "note", "notes", "prompt", "scene", "act", "ragam", "vibe",
        "genre", "mood", "location", "characters", "cast", "premise", "idea", "summary",
        "visual style", "camera", "music", "audio", "quick arrangement tip",
    }
    dialogue_lines = 0
    for line in raw.splitlines():
        ln = line.strip()
        m = _re_cs.match(r"^([A-Za-z\u0900-\u0D7F][A-Za-z0-9\u0900-\u0D7F ._-]{0,28}):\s+\S", ln)
        if m:
            speaker = m.group(1).strip().lower()
            if speaker not in _header_skip and not speaker.startswith(("step ", "scene ", "shot ", "act ")):
                dialogue_lines += 1
    action_cues = _re_cs.findall(r"\[[^\[\]\n]{2,80}\]", raw)
    # Trigger passthrough on 2+ formatted Character: dialogue lines, OR 2+ [action cues], OR 1+ dialogue line + 1+ [action cue]
    return dialogue_lines >= 2 or len(action_cues) >= 2 or (dialogue_lines >= 1 and len(action_cues) >= 1)


class PromptEnhanceInput(Input):
    idea: str = Field(min_length=3, max_length=6000)
    deity_name: str = Field(default="", max_length=400)
    format_category: str = Field(default="spiritual", max_length=60)
    production_format: str = Field(default="spiritual_storytelling", max_length=80)
    image_style: str = Field(default="mythological_vfx", max_length=60)
    world: str = Field(default="mythological", max_length=60)
    culture: str = Field(default="", max_length=100)
    language: str = Field(default="en", max_length=20)


@router.get("/creative-plans/webseries")
def list_saved_webseries(db: DB, access: Tenant):
    """Return all saved Web Series in this workspace with their latest episode, genre, language,
    culture, and locked recurring character names so new episodes inherit full context in 1 click."""
    access.require()
    rows = list(
        db.scalars(
            select(CreativePlan)
            .where(
                CreativePlan.workspace_id == access.workspace_id,
                CreativePlan.status.in_(["proposed", "approved", "ready", "started"]),
            )
            .order_by(CreativePlan.created_at.desc())
            .limit(200)
        )
    )
    by_series: dict[str, dict] = {}
    for r in rows:
        sel = r.selection if isinstance(r.selection, dict) else {}
        cp = r.checkpoint if isinstance(r.checkpoint, dict) else {}
        st = str(sel.get("series_title") or "").strip()
        is_ws = str(sel.get("format_category") or "").strip().lower() == "webseries" or str(sel.get("production_format") or "").startswith("webseries_")
        if not st or not is_ws:
            continue
        key_l = st.lower()
        ep_n = int(sel.get("episode_number") or 1)
        bp = cp.get("production_blueprint") if isinstance(cp.get("production_blueprint"), dict) else {}
        chars = [str(c.get("name") or "").strip() for c in (bp.get("characters") or []) if isinstance(c, dict) and c.get("name")]
        cast_map = cp.get("casting_by_character") if isinstance(cp.get("casting_by_character"), dict) else {}
        for cn in cast_map.keys():
            cn_s = str(cn).strip()
            if cn_s and cn_s not in chars:
                chars.append(cn_s)
        sg = str(sel.get("story_genre") or ("comedy" if sel.get("comedy_track") else "romance")).strip().lower()
        if key_l not in by_series:
            by_series[key_l] = {
                "series_title": st,
                "latest_plan_id": str(r.id),
                "episode_count": 1,
                "max_episode_number": ep_n,
                "next_episode_number": min(99, ep_n + 1),
                "story_genre": sg,
                "comedy_track": bool(sel.get("comedy_track") or sg == "comedy"),
                "language": str(sel.get("language") or "te"),
                "culture": str(sel.get("culture") or ""),
                "characters": chars[:12],
            }
        else:
            ent = by_series[key_l]
            ent["episode_count"] += 1
            if ep_n > ent["max_episode_number"]:
                ent["max_episode_number"] = ep_n
                ent["next_episode_number"] = min(99, ep_n + 1)
                ent["latest_plan_id"] = str(r.id)
            for cn in chars:
                if cn not in ent["characters"] and len(ent["characters"]) < 12:
                    ent["characters"].append(cn)
    return {"items": list(by_series.values())}


@router.post("/creative-plans/discover")
def discover_creative_angles(data: PromptEnhanceInput, db: DB, access: Tenant):
    """Step 0 Interactive Discovery: return 3 original, high-retention creative angles with untold insights & morals."""
    access.require()
    cfg = provider_config()
    plat = cfg.platforms.get("openai")
    if not plat or not plat.api_key:
        raise HTTPException(503, "OpenAI provider is not configured for Discovery")
    key = plat.api_key.get_secret_value()
    recent_titles: list[str] = []
    try:
        priors = list(
            db.scalars(
                select(CreativePlan)
                .where(CreativePlan.workspace_id == access.workspace_id, CreativePlan.status.in_(["ready", "started"]))
                .order_by(CreativePlan.created_at.desc())
                .limit(10)
            )
        )
        for pp in priors:
            eff_p = pp.effective if isinstance(pp.effective, dict) else {}
            t = str(eff_p.get("suggested_title") or "").strip()
            if t:
                recent_titles.append(t)
    except Exception:
        pass
    ctx = {
        "user_idea": data.idea.strip(),
        "characters_or_deity": data.deity_name.strip(),
        "format_category": data.format_category,
        "production_format": data.production_format,
        "visual_style": data.image_style,
        "world": data.world,
        "culture": data.culture,
        "language": data.language,
        "recent_workspace_stories": recent_titles,
    }
    _is_com_ep = _is_comedy_mode(production_format=data.production_format)
    _is_com_auto_ep = _is_com_ep and _is_blank_or_minimal_comedy_input(text=data.idea)
    _disc_sys_ep = (
        DISCOVERY_ARCHITECT_SYSTEM
        + COMEDY_STEP0_OVERRIDE
        + (COMEDY_AUTO_TROPE_STEP0_OVERRIDE if _is_com_auto_ep else "")
        if _is_com_ep
        else DISCOVERY_ARCHITECT_SYSTEM
    )
    try:
        res = provider_generate(
            "openai",
            key,
            "gpt-4o",
            json.dumps(ctx, ensure_ascii=False),
            result_model=DiscoveryReport,
            system=_disc_sys_ep,
        )
        content = _strip_null_bytes(res.get("content") or {})
        if not isinstance(content, dict) or not content.get("angles"):
            raise HTTPException(502, "Discovery did not return angles")
        return content
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Discovery failed: {exc}") from None


class PromptEnhanceResult(Input):
    enhanced_prompt: str = Field(min_length=20, max_length=1400)
    suggested_characters: str = Field(min_length=0, max_length=300)


PROMPT_ENHANCE_SYSTEM = """You are a friendly creative film producer helping a non-technical creator turn a short, plain-English story idea into a rich, awe-inspiring, easy-to-read cinematic story prompt.
Rules:
1. Keep the output in clear, vivid, natural plain English that any everyday user can read and tweak effortlessly — NO technical camera jargon (no '8K HDR', 'ARRI Alexa', '2.39:1', 'chiaroscuro', etc.).
2. Stay 100% faithful to the user's core idea while enriching it with authentic cultural/scriptural/historical context, iconic setting, key vehicles/weapons/elements, dramatic rising action, and emotional climax matching their chosen visual style and format.
3. For mythological/epic/historical/fantasy ideas, paint monumental scale and unforgettable dramatic spectacle (vivid skies, vast landscapes, heroic clashes, emotional heart) without naming outside movies.
4. Keep `enhanced_prompt` concise and punchy (2–4 vivid sentences, ~250–650 characters).
5. In `suggested_characters`, return a clean comma-separated list of the 1–4 main characters/figures in the story (e.g. 'Jatayu, Ravana, Goddess Sita'), or '' if it is pure scenery/nature.
Return ONLY valid JSON matching the schema."""


@router.post("/creative-plans/enhance-prompt")
def enhance_user_prompt(data: PromptEnhanceInput, access: Tenant):
    access.require()
    cfg = provider_config()
    plat = cfg.platforms.get("openai")
    if not plat or not plat.api_key:
        raise HTTPException(503, "OpenAI provider is not configured for prompt enhancement")
    key = plat.api_key.get_secret_value()
    ctx = {
        "user_plain_english_idea": data.idea.strip(),
        "characters_or_deity": data.deity_name.strip(),
        "format_category": data.format_category,
        "production_format": data.production_format,
        "visual_style": data.image_style,
        "world": data.world,
        "culture": data.culture,
        "language": data.language,
    }
    try:
        res = provider_generate(
            "openai",
            key,
            "gpt-4o-mini",
            json.dumps(ctx, ensure_ascii=False),
            result_model=PromptEnhanceResult,
            system=PROMPT_ENHANCE_SYSTEM,
        )
        content = res.get("content") if isinstance(res, dict) else {}
        enhanced = str((content or {}).get("enhanced_prompt") or "").strip()
        chars = str((content or {}).get("suggested_characters") or "").strip()
        if not enhanced:
            raise ValueError("Empty enhanced prompt returned")
        return {"enhanced_prompt": enhanced[:1400], "suggested_characters": chars[:300]}
    except HTTPException:
        raise
    except Exception as exc:
        raise HTTPException(502, f"Could not enhance prompt: {exc}") from exc


@router.post("/creative-plans", status_code=201)
def propose(
    data: CreativeSelection,
    db: DB,
    access: Tenant,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=100)],
):
    access.require()
    artist = scoped(db, Performer, data.performer_id, access) if data.performer_id else None
    artist_members = (
        list(
            db.scalars(
                select(PerformerMember)
                .where(PerformerMember.performer_id == artist.id)
                .order_by(PerformerMember.id)
            )
        )
        if artist
        else []
    )
    resolved_cast = cast_snapshot(db, data, access)
    selection = data.model_dump(mode="json")
    key = checksum((str(access.workspace_id) + ":creative-plan:" + idempotency_key).encode())
    prior = db.scalar(select(CreativePlan).where(CreativePlan.idempotency_key == key))
    if prior:
        if prior.selection != selection:
            raise HTTPException(409, "Request key used with different selections")
        return view(prior)
    auto_chant, auto_tune = _pick_auto_chant_and_tune(data.deity_name, key)
    yt_ref_blueprint = None
    if (data.similar_to or "").strip():
        try:
            from musicstudio.youtube_reference import analyze_youtube_reference

            yt_ref_blueprint = analyze_youtube_reference(data.similar_to)
        except Exception:
            yt_ref_blueprint = None
        if yt_ref_blueprint:
            _user_explicit_cinema = data.image_style in {"mythological_vfx", "realistic_grandeur"}
            if yt_ref_blueprint.get("visual_style"):
                _vis_txt = str(yt_ref_blueprint["visual_style"])[:1400]
                if _user_explicit_cinema:
                    import re as _re_vis
                    _vis_txt = _re_vis.sub(
                        r"\b(digital_art|digital\s+art|2d\s+digital\s+painting|digital\s+painting|oil\s+painting|anime|cartoon)\b[,\s]*",
                        "",
                        _vis_txt,
                        flags=_re_vis.IGNORECASE,
                    ).strip(" ,")
                selection["similar_visual_style"] = _vis_txt
            rec_style = str(yt_ref_blueprint.get("recommended_image_style") or "").strip().lower()
            vis_low = str(yt_ref_blueprint.get("visual_style") or "").lower()
            if not rec_style and any(k in vis_low for k in ("photorealistic", "live-action", "live action", "cinematic realism", "realistic")):
                rec_style = "realistic_grandeur"
            is_spiritual_sel = (
                data.theme in {"spiritual_devotional", "spiritual_mantra"}
                or bool((data.deity_name or "").strip())
                or (data.production_format or "").startswith("spiritual_")
            )
            # Never override an explicit user-chosen live-action cinema style (mythological_vfx / realistic_grandeur) with digital_art!
            if not _user_explicit_cinema:
                if rec_style == "mythological_vfx":
                    selection["image_style"] = "mythological_vfx"
                elif rec_style in {"realistic_grandeur", "realistic"}:
                    selection["image_style"] = "realistic_grandeur" if is_spiritual_sel else "realistic"
                elif rec_style in {"3d", "digital_art", "oil_painting", "anime"}:
                    selection["image_style"] = rec_style
    is_full_song_fmt = data.production_format in {
        "spiritual_devotional",
        "spiritual_energetic_song",
        "spiritual_bhajan",
        "spiritual_storyboard",
        "spiritual_storytelling",
        "spiritual_places_by_religion",
        "spiritual_places_by_country",
        "spiritual_miracles",
    }
    is_mantra_fmt = (not is_full_song_fmt) and (
        bool(data.mantra_text.strip())
        or data.theme == "spiritual_mantra"
        or data.production_format in {"spiritual_mantra", "spiritual_energetic_mantra", "spiritual_progressive_mantra"}
    )
    _stotram_probe = " ".join(
        [
            data.similar_to or "",
            data.custom_theme or "",
            data.additional_instructions or "",
            str((yt_ref_blueprint or {}).get("reference_title") or ""),
            str((yt_ref_blueprint or {}).get("musical_pattern") or ""),
        ]
    ).lower()
    is_stotram_mode = any(
        tok in _stotram_probe
        for tok in (
            "tandava",
            "thandava",
            "stotram",
            "stotra",
            "ashtakam",
            "sahasranam",
            "kavacham",
            "chalisa",
            "suprabhatam",
            "panchachamara",
        )
    )
    is_tandava_meter = any(tok in _stotram_probe for tok in ("tandava", "thandava", "panchachamara"))
    _img_engine_map = {
        "imagen4": "fal-ai/imagen4/preview + fal-ai/nano-banana-pro/edit (Google Flow Imagen 4 + Gemini Pro Image — thrives on bold, uncluttered hero-scale iconic framing where the deity/hero fills 50-65% of the frame, optical golden-hour backlighting, crisp sacred forehead kumkum/vibhuti & gold filigree detail, strictly positive phrasing <=1500 chars)",
        "gemini": "fal-ai/nano-banana-pro + fal-ai/nano-banana-pro/edit (Google Nano Banana Pro / Gemini 3 Pro Image — thrives on bold, uncluttered hero-scale iconic framing where the deity/hero fills 50-65% of the frame, optical golden-hour backlighting, crisp sacred forehead kumkum/vibhuti & gold filigree detail, vivid natural-language 70mm descriptions, strictly positive phrasing <=1500 chars)",
        "flux_ultra": "fal-ai/flux-pro/v1.1-ultra (Flux 1.1 Pro Ultra — thrives on concrete camera/lens optics, tactile material textures, and natural lighting)",
        "openai": "chatgpt-image-latest (OpenAI GPT Image — thrives on detailed narrative framing and expressive lighting)",
        "z_image": "fal-ai/z-image/turbo (Z-Image Turbo — thrives on concise, high-clarity visual subject and lighting descriptions)",
    }
    _target_img_model = _img_engine_map.get(data.spiritual_image_engine, _img_engine_map["gemini"])
    _target_vid_models = (
        "local-perspective-drone ($0 local 3D camera engine only)"
        if data.spiritual_visual_mode == "single_image_local_vfx"
        else (
            "gemini-omni-1.2-flash (Google Flow Omni 1.2 Flash — supports continuous unbroken 3s-15s integer-second live-action cinema takes at ~$0.065/s for living human/animal/elemental motion; pick the EXACT right natural duration e.g. 4s, 6s, 7s, 8s, 10s, 12s — NEVER blindly default everything to 5s or 15s!) + local-perspective-drone ($0 3D camera glides/cranes/push-ins for pure static monuments, architecture, landscapes, aerials, maps, and artifacts with no living subjects)"
            if data.image_style in {"realistic_grandeur", "mythological_vfx"} or data.spiritual_visual_mode == "single_image_3d_orbit"
            else "gemini-omni-1.2-flash (Google Flow Omni 1.2 Flash — supports continuous 3s-15s integer-second cinema takes; pick exact natural duration per shot) + local-perspective-drone ($0 3D camera glides/cranes/push-ins for static architecture/landscapes)"
        )
    )
    context = {
        **selection,
        "target_image_model": _target_img_model,
        "target_video_models": _target_vid_models,
        **({"youtube_reference_blueprint": yt_ref_blueprint} if yt_ref_blueprint else {}),
        **(
            {
                "stotram_meter_mode": True,
                "stotram_style_target": (
                    "Traditional public-domain Shiva Tandava Stotram Panchachamara 16-syllable rapid alliterative Sanskrit Stotram meter & classical Vedic temple percussion (NO film/mass beat)"
                    if is_tandava_meter
                    else "Traditional public-domain Classical Vedic Sanskrit Stotram chanting & temple percussion (NO film/mass beat)"
                ),
            }
            if is_stotram_mode
            else {}
        ),
        "mantra_repetitions": data.mantra_repetitions if is_mantra_fmt else 0,
        "language_name": LANGUAGE_NAMES.get(data.language.split("-")[0].lower(), data.language),
        **(
            {
                "sanskrit_suno_script_mode": "space_split_devanagari",
                "sanskrit_suno_instruction": "Write song_lyrics and lyrics_hook strictly in clean PADACCHEDA (un-merged) SPACE-SPLIT DEVANAGARI script (simple 2-to-3 syllable words separated by spaces, 'सायि' not 'साईं', simple anusvara 'ं', ZERO heavy Sandhi merges or triple conjuncts like त्यलं/ङ्घ्रि/र्द्र, ZERO glued compounds, ZERO dandas/commas, NO 'Baritone' in section tags, and max 32-38 lines for a 3-min song).",
            }
            if data.language.split("-")[0].lower() == "sa"
            else {}
        ),
        "resolved_culture": data.culture or (artist.culture if artist else ""),
        "region": artist.region if artist else "",
        "selected_performer": (
            {
                "name": artist.name,
                "type": artist.performer_type,
                "members": [
                    {
                        "name": m.name,
                        "role": m.role,
                        "instruments": list(m.instruments or []),
                    }
                    for m in artist_members
                ],
            }
            if artist
            else None
        ),
        "cast_names": [c["name"] for c in resolved_cast if c.get("name")],
        "deity_list": [d.strip() for d in (data.deity_name or "").split(",") if d.strip()],
        "mantra_cycle_repetitions": (
            compute_mantra_cycle(data.mantra_repetitions)[0]
            if is_mantra_fmt
            else 0
        ),
        "mantra_loop_factor": (
            compute_mantra_cycle(data.mantra_repetitions)[1]
            if is_mantra_fmt
            else 1
        ),
        "resolved_visual_direction": resolve_visual_direction(
            production_format=data.production_format,
            dance_style=data.dance_style,
            genre=data.genre,
            mood=data.mood,
            theme=data.theme,
            culture=data.culture or (artist.culture if artist else ""),
            custom_theme=data.custom_theme,
            lighting_style=data.lighting_style,
            seed=key,
            deity_name=data.deity_name,
        ),
        "musical_direction": cinematic_direction(data.language, data.composer_style),
        "required_shot_count": (
            1
            if data.spiritual_visual_mode == "single_image_local_vfx"
            else 6
            if (
                data.video_type == "motion_cinematic"
                and data.spiritual_visual_mode == "single_image_3d_orbit"
            )
            else 10
            if (
                data.video_type == "motion_cinematic"
                and data.production_format == "doc_top_10"
            )
            else max(2, round(data.target_duration_seconds / 8))
            if (
                data.video_type == "motion_cinematic"
                and data.duration_mode != "auto"
                and data.target_duration_seconds <= 60
                and data.spiritual_visual_mode not in {"single_image_local_vfx", "single_image_3d_orbit", "single_image_motion"}
            )
            else min(14, max(8, round(data.target_duration_seconds / 14)))
            if (
                data.video_type == "motion_cinematic"
                and (
                    data.production_format in {
                        "spiritual_storytelling",
                        "spiritual_places_by_religion",
                        "spiritual_places_by_country",
                        "spiritual_miracles",
                    }
                    or data.production_format.startswith(("doc_", "story_", "movie_", "webseries_", "tour_"))
                )
            )
            else min(26, max(8, round(data.target_duration_seconds / 7)))
            if (
                data.video_type == "motion_cinematic"
                and data.production_format == "spiritual_storyboard"
            )
            else 1
            if (
                data.video_type == "motion_cinematic"
                and data.production_format.startswith(("relax_", "retreat_"))
                and data.spiritual_visual_mode == "single_image_motion"
            )
            else min(10, max(6, (data.target_duration_seconds + 14) // 15))
            if (
                data.video_type == "motion_cinematic"
                and data.spiritual_visual_mode == "single_image_motion"
            )
            else min(data.image_count, max(1, (data.target_duration_seconds + 4) // 5))
            if (
                data.video_type == "motion_cinematic"
                and (
                    data.spiritual_visual_mode == "single_image_360"
                    or (
                        data.mantra_repetitions > 27
                        and (
                            data.mantra_text.strip()
                            or data.theme == "spiritual_mantra"
                            or data.production_format in {"spiritual_mantra", "spiritual_energetic_mantra", "spiritual_progressive_mantra"}
                        )
                    )
                )
            )
            else int(data.image_count)
            if (
                data.video_type == "motion_cinematic"
                and (
                    data.format_category in {"documentary", "movies", "webseries"}
                    or (data.production_format or "").startswith(("doc_", "movie_", "webseries_"))
                    or data.production_format == "concert"
                )
                and data.image_count >= 6
            )
            else min(20, max(12, round(data.target_duration_seconds / 20)))
            if (
                data.video_type == "motion_cinematic"
                and data.target_duration_seconds >= 240
                and data.spiritual_visual_mode not in {"single_image_local_vfx", "single_image_3d_orbit", "single_image_motion"}
            )
            else min(24, max(8, round(data.target_duration_seconds / 8.5)))
            if (
                data.video_type == "motion_cinematic"
                and (
                    data.theme in {"spiritual_devotional", "spiritual_mantra"}
                    or bool((data.deity_name or "").strip())
                    or (data.production_format or "").startswith("spiritual_")
                )
            )
            else (
                min(24, max(4, round(data.target_duration_seconds / 8.5)))
                if data.video_type == "motion_cinematic"
                else data.image_count
            )
        ),
        "active_loras": [
            {
                "role": c["role"],
                "gender": c.get("gender"),
                "age": c.get("age"),
                "trigger_word": c["trigger_word"],
                "lora_url": c["lora_url"],
                "lora_base_model": c.get("lora_base_model", "flux-dev"),
            }
            for c in resolved_cast
            if c.get("lora_url") and c.get("trigger_word")
        ],
    }
    llm_context = {k: v for k, v in context.items() if k not in {"camera_motion", "image_transition"}}
    prompt = json.dumps(llm_context, ensure_ascii=False)
    provider = {}
    fingerprint = ""
    estimate = 0
    generated = {}
    resolved = {}
    status = "proposed"
    if data.brief_override.strip():
        resolved = effective(selection, {})
        status = "ready"
    else:
        try:
            _, _, provider, fingerprint = lyrics_configuration("brief")
        except (ValueError, RuntimeError) as e:
            raise HTTPException(503, str(e)) from None
        estimate = charge(
            len((prompt + BRIEF_SYSTEM + json.dumps(GeneratedBrief.model_json_schema())).encode()) + 8192,
            MAX_OUTPUT,
            provider,
        )
    row = CreativePlan(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        performer_id=data.performer_id,
        status=status,
        idempotency_key=key,
        selection=selection,
        provider=provider,
        fingerprint=fingerprint,
        prompt=prompt,
        generated=generated,
        effective=resolved,
        checkpoint={},
        estimate_microusd=estimate,
    )
    db.add(row)
    db.flush()
    _draft_lang_lbl = LANGUAGE_NAMES.get(data.language.split("-")[0].lower(), data.language)
    _draft_genre_lbl = (data.story_genre or data.theme or "Story").replace("_", " ").title()
    if data.series_title.strip():
        _ep_tag = f"Ep {data.episode_number}" if data.episode_number else "Episode"
        _auto_draft_title = f"Draft · {data.series_title.strip()} ({_ep_tag})"
    else:
        _auto_draft_title = f"Draft · {_draft_lang_lbl} {_draft_genre_lbl} ({str(row.id)[:6]})"
    temp_title = (data.title.strip() or _auto_draft_title)[:160]
    draft_song = Song(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        title=temp_title,
        language=data.language,
        performer_id=data.performer_id,
        music_brief=(data.custom_theme or data.brief_override or "").strip()[:600],
    )
    db.add(draft_song)
    db.flush()
    row.song_id = draft_song.id
    # If the user selected a saved Audio Studio track (skip Suno · $0), attach its approved MP3
    # directly onto `draft_song` so Music / MP3 is immediately Completed with zero re-generation!
    if data.source_audio_song_id or data.source_audio_version_id:
        try:
            from musicstudio.models import AudioAnalysis as _SrcAudioAnalysis, SongVersion as _SrcSongVersion

            src_ver = None
            if data.source_audio_version_id:
                src_ver = db.scalar(
                    select(_SrcSongVersion).where(
                        _SrcSongVersion.id == data.source_audio_version_id,
                        _SrcSongVersion.workspace_id == access.workspace_id,
                    )
                )
            if src_ver is None and data.source_audio_song_id:
                src_ver = db.scalar(
                    select(_SrcSongVersion)
                    .where(
                        _SrcSongVersion.song_id == data.source_audio_song_id,
                        _SrcSongVersion.workspace_id == access.workspace_id,
                        _SrcSongVersion.asset_id.is_not(None),
                    )
                    .order_by((_SrcSongVersion.status == "approved").desc(), _SrcSongVersion.version.desc())
                )
            if src_ver and src_ver.asset_id:
                cloned_ver = _SrcSongVersion(
                    workspace_id=access.workspace_id,
                    song_id=draft_song.id,
                    created_by_user_id=access.user_id,
                    asset_id=src_ver.asset_id,
                    role="master",
                    version=1,
                    status="approved",
                    notes=f"Reused from Audio Studio ({src_ver.song_id})",
                )
                db.add(cloned_ver)
                db.flush()
                src_an = db.scalar(
                    select(_SrcAudioAnalysis)
                    .where(
                        _SrcAudioAnalysis.song_version_id == src_ver.id,
                        _SrcAudioAnalysis.workspace_id == access.workspace_id,
                    )
                    .order_by(_SrcAudioAnalysis.revision.desc())
                )
                if src_an and isinstance(src_an.report, dict):
                    db.add(
                        _SrcAudioAnalysis(
                            workspace_id=access.workspace_id,
                            song_version_id=cloned_ver.id,
                            revision=1,
                            report=dict(src_an.report),
                        )
                    )
                    db.flush()
        except Exception:
            pass
    try:
        storage().put(
            f"workspaces/{access.workspace_id}/songs/{draft_song.id}/user_inputs.json",
            json.dumps(
                {
                    "song_id": str(draft_song.id),
                    "creative_plan_id": str(row.id),
                    "title": temp_title,
                    "selections": row.selection,
                    "briefs": row.effective,
                },
                indent=2,
                ensure_ascii=False,
            ).encode("utf-8"),
        )
    except Exception:
        pass
    audit(db, access, "creative_plan.proposed", row.id)
    db.commit()
    return view(row)


@router.get("/creative-plans")
def history(db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    return [
        view(r)
        for r in db.scalars(
            select(CreativePlan)
            .where(CreativePlan.workspace_id == access.workspace_id)
            .order_by(CreativePlan.created_at.desc())
            .offset(offset)
            .limit(12)
        )
    ]


@router.get("/creative-plans/{identifier}")
def detail(identifier: uuid.UUID, db: DB, access: Tenant):
    return view(scoped(db, CreativePlan, identifier, access))


class BriefApproval(PaidApproval):
    acknowledge_external_transfer: Literal[True]


@router.post("/creative-plans/{identifier}/approve")
def approve(identifier: uuid.UUID, data: BriefApproval, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, CreativePlan, identifier, access, True)
    if row.status != "proposed":
        return view(row)
    try:
        _, _, _, fingerprint = lyrics_configuration("brief")
    except (ValueError, RuntimeError) as e:
        raise HTTPException(503, str(e)) from None
    if row.fingerprint != fingerprint:
        raise HTTPException(409, "Brief provider changed; make a fresh plan")
    funds = budget(db, access.workspace_id)
    if funds.spent_microusd + funds.reserved_microusd + row.estimate_microusd > funds.limit_microusd:
        raise HTTPException(409, "Insufficient workspace budget")
    funds.reserved_microusd += row.estimate_microusd
    row.status = "approved"
    row.checkpoint = {"remaining": row.estimate_microusd, "approval": data.model_dump()}
    existing_job = db.get(Job, row.id)
    if existing_job is not None:
        existing_job.status = "queued"
        existing_job.error = None
        existing_job.result = {}
        existing_job.lease_until = None
        existing_job.next_dispatch_at = datetime.now(UTC)
        existing_job.attempts = 0
    else:
        new_job(db, access, "brief_generate", {"creative_plan_id": str(row.id)}, row.id)
    audit(db, access, "creative_plan.approved", row.id)
    db.commit()
    return view(row)


class StartCreativeFlow(Input):
    title: str = Field(default="", max_length=160)
    briefs: GeneratedBrief


@router.post("/creative-plans/{identifier}/start")
def start(identifier: uuid.UUID, data: StartCreativeFlow, db: DB, access: Tenant):
    access.require()
    row = scoped(db, CreativePlan, identifier, access, True)
    if row.status == "started":
        return {
            "plan": view(row),
            "song_id": str(row.song_id),
            "lyrics_document_id": str(row.lyrics_document_id),
            "next_url": f"/lyrics/{row.lyrics_document_id}",
        }
    if row.status != "ready":
        raise HTTPException(409, "Generate or override the brief before starting")
    selected = CreativeSelection.model_validate(row.selection)
    cast_snapshot(db, selected, access)
    if selected.performer_id:
        scoped(db, Performer, selected.performer_id, access)
    final = data.briefs.model_dump()
    resolved_title = (
        data.title.strip()
        or selected.title.strip()
        or str(final.get("suggested_title") or "").strip()
        or f"{selected.theme.replace('_', ' ').title()} Song"
    )[:160]

    song = db.get(Song, row.song_id) if row.song_id else None
    if song and song.workspace_id == access.workspace_id:
        song.title = resolved_title
        song.language = selected.language
        song.performer_id = selected.performer_id
        song.music_brief = final["music_brief"]
    else:
        song = Song(
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
            title=resolved_title,
            language=selected.language,
            performer_id=selected.performer_id,
            music_brief=final["music_brief"],
        )
        db.add(song)
    doc = LyricsDocument(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        title=resolved_title,
        language=selected.language,
        performer_id=selected.performer_id,
        brief=Brief(
            composer_style=selected.composer_style,
            theme=selected.theme,
            subject=selected.subject,
            world=selected.world,
            visual_grandeur=selected.visual_grandeur,
            mood=selected.mood,
            genre=selected.genre,
            target_duration_seconds=selected.target_duration_seconds,
            instructions=final["lyrics_brief"],
        ).model_dump(),
    )
    db.add(doc)
    db.flush()
    from musicstudio.models import Production
    from musicstudio.production import new_look

    project = Production(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        title=resolved_title,
        performer_id=selected.performer_id,
        identity_version_id=None,
        song_id=song.id,
        format_key=selected.production_type,
        creative_mode="proposal",
        instructions=final["image_brief"],
    )
    db.add(project)
    db.flush()
    new_look(db, project, None, access)
    row.production_id = project.id
    row.effective = final
    row.song_id = song.id
    row.lyrics_document_id = doc.id
    row.status = "started"
    user_inputs_doc = {
        "song_id": str(song.id),
        "creative_plan_id": str(row.id),
        "lyrics_document_id": str(doc.id),
        "production_id": str(project.id),
        "title": resolved_title,
        "selections": row.selection,
        "briefs": final,
    }
    try:
        storage().put(
            f"workspaces/{access.workspace_id}/songs/{song.id}/user_inputs.json",
            json.dumps(user_inputs_doc, indent=2, ensure_ascii=False).encode("utf-8"),
        )
    except Exception:
        pass
    audit(db, access, "creative_plan.started", row.id)
    db.commit()
    # Create the normal priced lyrics proposal. No downstream paid request is silently approved.
    from musicstudio.music import GenerationInput, propose_generation

    notice = None
    try:
        propose_generation(doc.id, GenerationInput(), db, access, "creative-plan-" + str(row.id))
    except HTTPException as e:
        if e.status_code != 503:
            raise
        notice = "Song and briefs saved. Enable the lyrics provider to propose lyric generation."
    return {
        "plan": view(row),
        "song_id": str(song.id),
        "lyrics_document_id": str(doc.id),
        "next_url": f"/lyrics/{doc.id}",
        "notice": notice,
    }


@router.get("/songs/{song_id}/creative-context")
def song_context(song_id: uuid.UUID, db: DB, access: Tenant):
    scoped(db, Song, song_id, access)
    row = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song_id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if not row:
        return {"plan": None, "approved_lyrics_version_id": None}
    lyrics = db.scalar(
        select(LyricsVersion)
        .where(
            LyricsVersion.document_id == row.lyrics_document_id,
            LyricsVersion.workspace_id == access.workspace_id,
            LyricsVersion.status == "approved",
        )
        .order_by(LyricsVersion.version.desc())
    )
    return {"plan": view(row), "approved_lyrics_version_id": str(lyrics.id) if lyrics else None}


def stop(db, row, message):
    if not row or row.status not in {"approved", "sent"}:
        return
    if row.status == "sent":
        row.status = "needs_reconciliation"
    else:
        budget(db, row.workspace_id).reserved_microusd -= row.checkpoint.get("remaining", 0)
        row.checkpoint = {**row.checkpoint, "remaining": 0}
        row.status = "failed"
    row.error = message


@router.post("/creative-plans/{identifier}/reconcile")
def reconcile(identifier: uuid.UUID, data: Reconcile, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, CreativePlan, identifier, access, True)
    job = scoped(db, Job, identifier, access, True)
    if row.status != "needs_reconciliation" or job.status == "running":
        raise HTTPException(409, "Only stopped uncertain brief requests may be reconciled")
    funds = budget(db, access.workspace_id)
    funds.reserved_microusd -= row.checkpoint.get("remaining", 0)
    funds.spent_microusd += data.actual_microusd
    row.actual_microusd = data.actual_microusd
    row.status = "reconciled"
    row.checkpoint = {**row.checkpoint, "remaining": 0, "billing_evidence": data.evidence}
    db.commit()
    return view(row)


@router.post("/creative-plans/{identifier}/retry")
def retry_plan(identifier: uuid.UUID, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, CreativePlan, identifier, access, True)
    if row.status not in {"failed", "needs_reconciliation", "reconciled"}:
        raise HTTPException(409, "Only failed or stopped brief plans can be retried")
    route, _, provider, fingerprint = lyrics_configuration("brief")
    funds = budget(db, access.workspace_id)
    remaining = int((row.checkpoint or {}).get("remaining", 0))
    need = max(0, row.estimate_microusd - remaining)
    if funds.spent_microusd + funds.reserved_microusd + need > funds.limit_microusd:
        raise HTTPException(409, "Insufficient workspace budget; increase the spending limit first")
    funds.reserved_microusd += need
    row.provider = provider
    row.fingerprint = fingerprint
    row.status = "approved"
    row.error = None
    row.checkpoint = {**(row.checkpoint or {}), "remaining": row.estimate_microusd}
    job = db.get(Job, row.id)
    if job:
        job.status = "queued"
        job.attempts = 0
        job.error = None
        job.lease_until = None
        job.next_dispatch_at = datetime.now(UTC)
    else:
        new_job(db, access, "brief_generate", {"creative_plan_id": str(row.id)}, row.id)
    audit(db, access, "creative_plan.retried", row.id)
    db.commit()
    return view(row)


def brief_job(identifier):
    from musicstudio.music_jobs import TerminalJobError

    with Session(engine()) as db:
        job = db.get(Job, identifier)
        row = db.scalar(select(CreativePlan).where(CreativePlan.id == identifier).with_for_update())
        if row.status == "ready":
            return {"creative_plan_id": str(row.id)}
        if row.status != "approved":
            raise TerminalJobError("Brief needs approval or billing reconciliation")
        try:
            if not authorized_job(db, job):
                raise TerminalJobError("Brief generation permission revoked")
            route, key, _, fingerprint = lyrics_configuration("brief")
            if fingerprint != row.fingerprint:
                raise TerminalJobError("Brief configuration changed")
            row.status = "sent"
            db.commit()
            prompt_to_send = row.prompt
            p_obj: dict | None = None
            try:
                parsed = json.loads(prompt_to_send)
                if isinstance(parsed, dict):
                    p_obj = parsed
            except Exception:
                p_obj = None

            _NATIVE_LANG_LABELS = {
                "te": "Telugu (తెలుగు script)",
                "hi": "Hindi (हिन्दी Devanagari script)",
                "ta": "Tamil (தமிழ் script)",
                "kn": "Kannada (ಕನ್ನಡ script)",
                "ml": "Malayalam (മലയാളം script)",
                "sa": "Sanskrit (संस्कृत Devanagari script)",
                "bn": "Bengali (বাংলা script)",
                "mr": "Marathi (मराठी Devanagari script)",
                "gu": "Gujarati (ગુજરાતી script)",
                "pa": "Punjabi (ਪੰਜਾਬੀ Gurmukhi script)",
                "ur": "Urdu (اردو script)",
                "ja": "Japanese (日本語)",
                "ko": "Korean (한국어)",
                "zh": "Chinese (中文)",
                "ar": "Arabic (العربية)",
                "es": "Spanish (Español)",
                "fr": "French (Français)",
                "de": "German (Deutsch)",
                "pt": "Portuguese (Português)",
                "it": "Italian (Italiano)",
            }
            _lang_base_cp = str((row.selection or {}).get("language") or "en").split("-")[0].strip().lower()
            _lang_native_label = _NATIVE_LANG_LABELS.get(_lang_base_cp, _lang_base_cp)
            _native_script_directive = (
                f"MANDATORY NATIVE SCRIPT RULE ({_lang_native_label}): "
                f"Write 100% of `song_lyrics`, `lyrics_hook`, and `dialogue_line` strictly in authentic {_lang_native_label} — "
                f"NEVER English sentences and NEVER Romanized/Tenglish/Hinglish Latin transliteration! "
                f"This ensures Suno sings and Gemini Omni 1.2 Flash / TTS speaks with 100% natural native pronunciation. "
                f"Keep bracketed Suno section tags ([Intro], [Verse 1], [Chorus], [Outro]), `music_brief`, `image_prompt`, `video_prompt`, and `dialogue_speaker` in English."
                if _lang_base_cp and _lang_base_cp != "en"
                else ""
            )

            if p_obj is not None and _native_script_directive:
                p_obj["mandatory_native_script_rule"] = _native_script_directive
                p_obj["language_display"] = _lang_native_label

            if p_obj is not None and _lang_base_cp == "sa":
                p_obj["sanskrit_suno_script_mode"] = "space_split_devanagari"
                p_obj["sanskrit_suno_instruction"] = (
                    "Write song_lyrics and lyrics_hook strictly in clean PADACCHEDA (un-merged) SPACE-SPLIT DEVANAGARI script "
                    "(simple 2-to-3 syllable words separated by spaces, 'सायि' not 'साईं', simple anusvara 'ं', "
                    "ZERO heavy Sandhi merges or triple conjuncts like त्यलं/ङ्घ्रि/र्द्र, ZERO glued compounds, ZERO dandas/commas, "
                    "NO 'Baritone' in section tags, and max 32-38 lines for a 3-min song)."
                )

            # 3-Pass OpenAI Cinema Pipeline with live step-by-step progress & output logs:
            # Pass 0 (Production Architect / Art Director) -> locks style identity, era/world canon, cast wardrobe/props, lighting/palette, action/camera grammar, score direction & guardrails
            # Pass 1 (Story Writer / Showrunner) -> crafts 3-act story, master_cinematic_vision, smart duration & sequential beats strictly inside Pass 0's canon
            # Pass 2 (Cinematographer / Prompt Director) -> writes shot-by-shot image_prompt, video_prompt, music_brief & lyrics/narration
            import time as _time_mod
            from datetime import datetime as _dt_mod, timezone as _tz_mod

            def _now_iso() -> str:
                return _dt_mod.now(_tz_mod.utc).isoformat()

            pipeline_steps: list[dict] = [
                {
                    "step": 1,
                    "key": "pass0_blueprint",
                    "label": "Step 1 / 3 · Art Director & Prompt Enrichment (Call 0)",
                    "status": "pending",
                    "model": "gpt-4o" if route.platform == "openai" else route.model,
                    "duration_seconds": None,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "summary": "",
                    "output": None,
                    "error": "",
                },
                {
                    "step": 2,
                    "key": "pass1_story",
                    "label": "Step 2 / 3 · Screenwriter & Story Treatment (Call 1)",
                    "status": "pending",
                    "model": route.model,
                    "duration_seconds": None,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "summary": "",
                    "output": None,
                    "error": "",
                },
                {
                    "step": 3,
                    "key": "pass2_brief",
                    "label": "Step 3 / 3 · Cinematographer & Shot-by-Shot Brief (Call 2)",
                    "status": "pending",
                    "model": route.model,
                    "duration_seconds": None,
                    "input_tokens": 0,
                    "output_tokens": 0,
                    "summary": "",
                    "output": None,
                    "error": "",
                },
            ]

            step_discovery = {
                "step": 0,
                "key": "pass_discovery",
                "label": "Step 0 · Creative Discovery & Originality Value-Add",
                "status": "pending",
                "model": "gpt-4o",
                "duration_seconds": None,
                "input_tokens": 0,
                "output_tokens": 0,
                "summary": "",
                "output": None,
                "error": "",
            }
            pipeline_steps_all = [step_discovery, *pipeline_steps]

            def _persist_steps() -> None:
                try:
                    row.checkpoint = _strip_null_bytes(
                        {
                            **(row.checkpoint or {}),
                            "pipeline_steps": [dict(s) for s in pipeline_steps_all],
                        }
                    )
                    db.commit()
                except Exception:
                    pass

            # Capture any already-completed prior steps so Restart resumes from the exact failed step ($0 re-run!)
            _prior_step_map: dict[str, dict] = {}
            for _ps_old in ((row.checkpoint or {}).get("pipeline_steps") or []):
                if isinstance(_ps_old, dict) and _ps_old.get("key") and _ps_old.get("status") == "completed" and _ps_old.get("output"):
                    _prior_step_map[str(_ps_old["key"])] = dict(_ps_old)

            pass0_in_tokens = 0
            pass0_out_tokens = 0
            pass0_blueprint: dict | None = None
            pass1_in_tokens = 0
            pass1_out_tokens = 0
            pass1_story: dict | None = None
            sel_dict = dict(row.selection or {})
            _persist_steps()
            if p_obj is not None:
                # Gather recent workspace stories AND recent narrative structures so consecutive uploads
                # NEVER repeat the same topic or editorial template (YPP Anti-Repetitious Content guard!)
                recent_stories = []
                recent_structure_ids: list[str] = []
                _cur_pf_rag = str(sel_dict.get("production_format") or "").strip().lower()
                try:
                    prior_plans = list(
                        db.scalars(
                            select(CreativePlan)
                            .where(
                                CreativePlan.workspace_id == row.workspace_id,
                                CreativePlan.id != row.id,
                                CreativePlan.status.in_(["ready", "started"]),
                            )
                            .order_by(CreativePlan.created_at.desc())
                            .limit(24)
                        )
                    )
                    for pp in prior_plans:
                        eff_p = pp.effective if isinstance(pp.effective, dict) else {}
                        sel_p = pp.selection if isinstance(pp.selection, dict) else {}
                        cp_p = pp.checkpoint if isinstance(pp.checkpoint, dict) else {}
                        pp_pf = str(sel_p.get("production_format") or "").strip().lower()
                        st_id = str(cp_p.get("narrative_structure_id") or "").strip()
                        if st_id and (pp_pf == _cur_pf_rag or (pp_pf.startswith(("doc_", "tour_")) and _cur_pf_rag.startswith(("doc_", "tour_")))):
                            if len(recent_structure_ids) < 14:
                                recent_structure_ids.append(st_id)
                        st_title = str(eff_p.get("suggested_title") or sel_p.get("title") or "").strip()
                        st_theme = str(eff_p.get("chosen_story_theme") or sel_p.get("custom_theme") or "").strip()
                        st_sum = str(eff_p.get("story_summary") or "").strip()[:140]
                        if st_title or st_theme or st_sum:
                            recent_stories.append(
                                {
                                    "title": st_title,
                                    "theme": st_theme,
                                    "summary_snippet": st_sum,
                                }
                            )
                except Exception:
                    recent_stories = []

                # Assign fresh rotated editorial structure + live Wikipedia Primary-Source RAG for documentaries
                # + 15-venue innovative outdoor/day/sunset/street/night rotation for Concerts (YPP anti-repetition!)
                _chosen_struct: dict | None = None
                _chosen_venue: dict | None = None
                _is_short_or_series = False
                _rag_result: dict | None = None
                try:
                    from musicstudio.source_rag import (
                        fetch_primary_source_dossier,
                        pick_concert_venue_theme,
                        pick_next_narrative_structure,
                    )

                    _is_doc_or_tour = (
                        _cur_pf_rag.startswith(("doc_", "tour_"))
                        or str(sel_dict.get("format_category") or "").strip().lower() == "documentary"
                    )
                    _is_short_or_series = (
                        _cur_pf_rag.startswith(("movie_", "webseries_", "story_", "comedy_", "skit_"))
                        or str(sel_dict.get("format_category") or "").strip().lower() in {"movies", "webseries", "storytelling"}
                    )
                    if _is_doc_or_tour or _cur_pf_rag == "concert" or _is_short_or_series:
                        _chosen_struct = pick_next_narrative_structure(_cur_pf_rag or "movie_short", recent_structure_ids)
                        _cp_upd = {
                            **(row.checkpoint or {}),
                            "narrative_structure_id": _chosen_struct["id"],
                            "narrative_structure_name": _chosen_struct["name"],
                        }
                        if _cur_pf_rag == "concert":
                            _chosen_venue = pick_concert_venue_theme(
                                db, row.workspace_id, sel_dict.get("concert_venue")
                            )
                            _cp_upd["concert_venue_id"] = _chosen_venue["id"]
                            _cp_upd["concert_venue_name"] = _chosen_venue["name"]
                            _cp_upd["concert_venue_wardrobe"] = _chosen_venue.get("wardrobe_direction") or ""
                            _setpiece_map = {
                                "trishul_damru_rave": "MONUMENTAL STAGE SETPIECE: Towering glowing metallic Trishul & twin giant Damrus rising above the stage center, dark backlit cosmic Shiva silhouette in thick swirling ash and volumetric fog, cold steel-blue searchlights cutting through dark night haze contrasted with warm fire-amber rim-lights, visceral drumhead dust & spark explosions on every percussion strike!",
                                "mythic_storm_ghat": "COLOSSAL MYTHIC VFX SPECTACLE (T-SERIES / BAAHUBALI SCALE): Towering 200-foot divine silhouette manifesting inside swirling dark slate-teal storm clouds & lightning, hundreds of torch-bearing devotees in saffron/orange standing along a sacred volcanic river ghat, blazing fire embers drifting through dramatic mist, and firelit temple sanctum performance framing for the singers!",
                                "tomorrowland_temple": "MONUMENTAL STAGE SETPIECE: Colossal Tomorrowland-scale carved mythic stone & gold temple megastructure framing the stage, blazing fire bowls, volumetric laser grids, and dramatic mist!",
                                "goa_jungle_rave": "MONUMENTAL STAGE SETPIECE: Sacred glowing geometric mandala archway under towering banyan silhouettes, bonfire embers, UV neon psychedelic haze, and tribal festival energy!",
                                "cyberpunk_megastructure": "MONUMENTAL STAGE SETPIECE: Monolithic matte-black industrial steel megastructure with blinding white strobe arrays, laser tunnels, and dense atmospheric smoke!",
                            }
                            _sp_key = str(sel_dict.get("concert_stage_setpiece") or "auto").strip().lower()
                            _cs_key = str(sel_dict.get("concert_style") or "live_band").strip().lower()
                            _sp_desc = _setpiece_map.get(_sp_key, "")
                            if not _sp_desc and _cs_key == "psytrance_rave":
                                _sp_desc = "DARK FESTIVAL RAVE AESTHETIC: Monumental sacred/mythic stage sculpture (NO generic pop LED screen), thick volumetric fog & swirling ash, cold steel-blue searchlights + warm fire-amber rim-light, visceral dust/ash exploding off drumheads on impact!"
                            elif not _sp_desc and _cs_key == "dj_festival":
                                _sp_desc = "MAINSTAGE EDM FESTIVAL AESTHETIC: Elevated Tomorrowland-style DJ megastructure, towering pyrotechnic flame jets, laser tunnels, and massive silhouetted rave crowd!"
                            elif not _sp_desc and _cs_key == "devotional_epic":
                                _sp_desc = "DEVOTIONAL EPIC (SINGERS + COLOSSAL MYTHIC VFX): Intercut 40% firelit male+female duet singers in ancient stone temple/ghat lighting with 60% colossal 200-foot divine mythological spectacle inside slate-teal storm clouds, blazing fire torches, lightning strikes, and floating embers!"
                            _cp_upd["concert_venue_setting"] = (
                                f"{_chosen_venue['name']} ({_chosen_venue['time_of_day']}): "
                                f"{_chosen_venue['visual_setting']} Lighting & Atmosphere: {_chosen_venue['lighting_and_atmosphere']}"
                                + (f" {_sp_desc}" if _sp_desc else "")
                            )
                        row.checkpoint = _cp_upd
                        db.commit()
                    _user_ref_notes = str(sel_dict.get("reference_sources") or "").strip()
                    if _is_doc_or_tour or _user_ref_notes:
                        _cached_rag = (row.checkpoint or {}).get("primary_source_rag")
                        if isinstance(_cached_rag, dict) and _cached_rag.get("dossier"):
                            _rag_result = _cached_rag
                        else:
                            _rag_topic = str(
                                sel_dict.get("custom_theme")
                                or sel_dict.get("subject")
                                or sel_dict.get("title")
                                or sel_dict.get("documentary_focus")
                                or ""
                            ).strip()
                            _rag_region = str(sel_dict.get("country") or sel_dict.get("culture") or "").strip()
                            _rag_result = fetch_primary_source_dossier(
                                topic=_rag_topic,
                                region_or_culture=_rag_region,
                                user_reference_notes=_user_ref_notes,
                            )
                            if _rag_result and _rag_result.get("dossier"):
                                row.checkpoint = {
                                    **(row.checkpoint or {}),
                                    "primary_source_rag": _rag_result,
                                }
                                db.commit()
                except Exception:
                    _chosen_struct = None
                    _rag_result = None

                story_ctx = {
                    k: p_obj.get(k)
                    for k in (
                        "title",
                        "format_category",
                        "deity_name",
                        "religion",
                        "country",
                        "documentary_focus",
                        "theme",
                        "custom_theme",
                        "prompt_enhance_mode",
                        "subject",
                        "world",
                        "image_style",
                        "storytelling_audio_mode",
                        "mood",
                        "genre",
                        "language_name",
                        "resolved_culture",
                        "production_format",
                        "target_duration_seconds",
                        "required_shot_count",
                        "similar_to",
                        "additional_instructions",
                        "youtube_reference_blueprint",
                        "selected_performer",
                    )
                    if p_obj.get(k) not in (None, "", [])
                }
                _sel_perf_p0 = p_obj.get("selected_performer") if isinstance(p_obj.get("selected_performer"), dict) else None
                if _sel_perf_p0 and isinstance(_sel_perf_p0.get("members"), list) and _sel_perf_p0["members"]:
                    _roster_lines_p0 = "; ".join(
                        f"{m.get('name')} ({m.get('role') or 'Band Member'}"
                        + (f", instrument: {', '.join(m.get('instruments') or [])}" if m.get("instruments") else "")
                        + ")"
                        for m in _sel_perf_p0["members"]
                        if isinstance(m, dict) and m.get("name")
                    )
                    story_ctx["locked_saved_band_roster"] = (
                        f"MANDATORY SAVED BAND ROSTER LOCK — DO NOT INVENT NEW MEMBER NAMES OR CHANGE ROLES/INSTRUMENTS! "
                        f"This concert reuses the EXISTING saved band '{_sel_perf_p0.get('name')}'. "
                        f"Set band_name='{_sel_perf_p0.get('name')}' and populate `characters` with ONLY these EXACT {len(_sel_perf_p0['members'])} members "
                        f"(exact spelling, exact role, exact signature instrument): {_roster_lines_p0}. "
                        f"Keep their exact gender/identity, and design BRAND-NEW, FRESH stage outfits (`wardrobe_and_ornaments`) tailored to THIS concert's culture, song, lyrics, beats, and venue!"
                    )
                    p_obj["locked_saved_band_roster"] = story_ctx["locked_saved_band_roster"]
                if _chosen_struct:
                    story_ctx["editorial_narrative_structure"] = (
                        f"MANDATORY EPISODE STRUCTURE (Anti-Template Variation — DO NOT use generic repeating intro/act templates!): "
                        f"{_chosen_struct['name']}. Opening Hook: {_chosen_struct['opening_hook']} "
                        f"Act Pacing: {_chosen_struct['pacing_guide']}"
                    )
                    p_obj["editorial_narrative_structure"] = story_ctx["editorial_narrative_structure"]
                if _is_short_or_series:
                    story_ctx["anti_ai_cliche_script_doctor"] = (
                        "ANTI-AI-CLICHÉ SCRIPT DOCTOR & HUMAN AUTHORSHIP POLISH (SHORT FILM / WEBSERIES YPP EXCELLENCE): "
                        "1. BANNED AI PHRASING: Strictly FORBID generic LLM clichés ('little did they know', 'in a world where', 'a tapestry of', "
                        "'it wasn't just X, it was Y', 'echoes of', robotic exposition explaining feelings out loud). "
                        "2. DISTINCT CHARACTER VOICES & SUBTEXT: Give each character a unique speaking rhythm, regional idiom/slang, natural interruptions, "
                        "and unspoken motives — show emotion through micro-actions and sharp subtext rather than stating it literally. "
                        "3. FRESH EPISODIC STAKES & DYNAMIC PACING: Vary scene durations dynamically (3s–12s) based on comedic timing and dramatic tension — "
                        "NEVER repeat a mechanical 3-act formula or uniform 5s-per-shot cadence."
                    )
                    p_obj["anti_ai_cliche_script_doctor"] = story_ctx["anti_ai_cliche_script_doctor"]
                    _user_beats = str(sel_dict.get("scene_beats_outline") or "").strip()
                    if _user_beats:
                        story_ctx["user_scene_beats_outline"] = (
                            "AUTHOR'S SCENE-BY-SCENE BEAT OUTLINE (HIGHEST PRIORITY — FOLLOW THESE EXACT CONFLICTS, TWISTS & EMOTIONAL SHIFTS):\n"
                            + _user_beats[:3500]
                        )
                        p_obj["user_scene_beats_outline"] = story_ctx["user_scene_beats_outline"]
                if _chosen_venue:
                    story_ctx["concert_venue_environment"] = (
                        f"MANDATORY CONCERT VENUE, TIME-OF-DAY & ENVIRONMENT-MATCHED WARDROBE (Visual Anti-Repetition — DO NOT default to a dark indoor neon arena unless this setting specifies it!): "
                        f"{_chosen_venue['name']} ({_chosen_venue['time_of_day']}). "
                        f"Environment: {_chosen_venue['visual_setting']} "
                        f"Lighting: {_chosen_venue['lighting_and_atmosphere']} "
                        f"ENVIRONMENT + CULTURE + SONG-CONTEXT WARDROBE RULE (MANDATORY — SYNTHESIZE ALL THREE!): "
                        f"Design every band member's outfit by blending (1) THIS VENUE & TIME OF DAY ({_chosen_venue.get('wardrobe_direction') or _chosen_venue['name']}), "
                        f"(2) THE CHOSEN CULTURE ({sel_dict.get('culture') or sel_dict.get('country') or sel_dict.get('language') or 'local'}), AND "
                        f"(3) THIS SONG'S GENRE/MOOD/CONTEXT ({sel_dict.get('genre') or sel_dict.get('mood') or 'live concert'}) — so outfits feel 100% authentic to the venue, culturally rooted, and true to the song's vibe! "
                        f"Keep EVERY scene, outfit, crowd shot, and backdrop 100% faithful to this venue and time of day (strictly NO readable text/signage anywhere)."
                    )
                    p_obj["concert_venue_environment"] = story_ctx["concert_venue_environment"]
                if _rag_result and _rag_result.get("dossier"):
                    story_ctx["primary_source_dossier"] = (
                        "STRICT ZERO-HALLUCINATION FACTUAL GROUNDING + EDITORIAL POINT OF VIEW (DOCUMENTARY YPP EXCELLENCE): "
                        "1. FACTUAL GROUNDING: EVERY date, year, dynasty, ruler/architect name, measurement, inscription, and historical event in the narration, "
                        "location/era cards, and fact callouts MUST be strictly grounded in the PRIMARY SOURCE MATERIAL below (or indisputable historical fact). "
                        "NEVER fabricate dates, invent fictional historical figures, make up quotes, or state unverified myths as fact. "
                        "When historical records are uncertain, state so transparently ('historians estimate...', 'inscriptions indicate...', 'local tradition recounts...').\n"
                        "2. EDITORIAL POINT OF VIEW ('WHY IT MATTERS', NEVER A TRIVIA LIST): Do NOT recite a dry list of textbook facts or Wikipedia trivia! "
                        "Establish a clear, thought-provoking documentary thesis and analytical point of view — explain CAUSE AND EFFECT, human stakes, engineering/cultural breakthroughs, "
                        "and WHY these specific verified facts still matter to the viewer today.\n"
                        "3. DYNAMIC SENTENCE-RHYTHM PACING (NO UNIFORM MECHANICAL CUTS): NEVER cut scenes on a uniform repeating interval (never 5s, 5s, 5s, 5s!). "
                        "Match each scene's `clip_duration_seconds` (3s to 14s) to sentence rhythm and dramatic weight: use crisp 3s–4s detail/artifact inserts on punchy turning-point sentences, "
                        "6s–8s medium beats for narrative progression, and lingering 10s–14s wide reveals for monumental architecture or emotional realizations.\n\n"
                        "GROUNDED PRIMARY SOURCE MATERIAL:\n"
                        + str(_rag_result["dossier"])
                    )
                    p_obj["primary_source_dossier"] = story_ctx["primary_source_dossier"]
                if recent_stories:
                    story_ctx["recent_workspace_stories"] = recent_stories
                # Series / Sequel Mode: auto-link by series_parent_plan_id OR matching series_title (e.g. "Nanna vs. Nenu"),
                # and merge locked character names + casting_by_character portraits across ALL prior episodes of this series!
                parent_pid_raw = sel_dict.get("series_parent_plan_id")
                _cur_series_title = str(sel_dict.get("series_title") or "").strip()
                parent_plan = None
                _all_series_priors: list[CreativePlan] = []
                try:
                    if parent_pid_raw:
                        parent_plan = db.scalar(
                            select(CreativePlan).where(
                                CreativePlan.id == uuid.UUID(str(parent_pid_raw)),
                                CreativePlan.workspace_id == row.workspace_id,
                            )
                        )
                        if parent_plan and not _cur_series_title:
                            _p_sel_st = parent_plan.selection if isinstance(parent_plan.selection, dict) else {}
                            _cur_series_title = str(_p_sel_st.get("series_title") or "").strip()
                    if _cur_series_title:
                        _recent_ws_plans = list(
                            db.scalars(
                                select(CreativePlan)
                                .where(
                                    CreativePlan.workspace_id == row.workspace_id,
                                    CreativePlan.id != row.id,
                                    CreativePlan.status.in_(["ready", "started"]),
                                )
                                .order_by(CreativePlan.created_at.desc())
                                .limit(80)
                            )
                        )
                        _st_low = _cur_series_title.lower()
                        for _cand_p in _recent_ws_plans:
                            _cand_sel = _cand_p.selection if isinstance(_cand_p.selection, dict) else {}
                            if str(_cand_sel.get("series_title") or "").strip().lower() == _st_low:
                                _all_series_priors.append(_cand_p)
                        if not parent_plan and _all_series_priors:
                            parent_plan = _all_series_priors[0]
                    if parent_plan and parent_plan not in _all_series_priors:
                        _all_series_priors.insert(0, parent_plan)
                except Exception:
                    parent_plan = None
                if parent_plan:
                    try:
                        p_eff = parent_plan.effective if isinstance(parent_plan.effective, dict) else {}
                        p_sel = parent_plan.selection if isinstance(parent_plan.selection, dict) else {}
                        p_cp_parent = parent_plan.checkpoint if isinstance(parent_plan.checkpoint, dict) else {}
                        p_bp_parent = p_cp_parent.get("production_blueprint") if isinstance(p_cp_parent.get("production_blueprint"), dict) else {}
                        # Merge cumulative cast & locked portraits across ALL prior episodes (oldest -> newest so latest wins)
                        _merged_cast_map: dict[str, str] = {}
                        _merged_prev_chars: dict[str, dict] = {}
                        for _sp in reversed(_all_series_priors):
                            _sp_cp = _sp.checkpoint if isinstance(_sp.checkpoint, dict) else {}
                            _sp_bp = _sp_cp.get("production_blueprint") if isinstance(_sp_cp.get("production_blueprint"), dict) else {}
                            if isinstance(_sp_cp.get("casting_by_character"), dict):
                                _merged_cast_map.update(_sp_cp["casting_by_character"])
                            for _sc in (_sp_bp.get("characters") or []):
                                if isinstance(_sc, dict) and _sc.get("name"):
                                    _merged_prev_chars[str(_sc["name"]).strip().lower()] = _sc
                        story_ctx["series_previous_episode"] = {
                            "previous_title": str(p_eff.get("suggested_title") or p_sel.get("title") or "").strip(),
                            "chosen_story_theme": str(p_eff.get("chosen_story_theme") or p_sel.get("custom_theme") or "").strip(),
                            "protagonist_visual_bible": str(p_eff.get("protagonist_visual_bible") or "").strip(),
                            "story_summary": str(p_eff.get("story_summary") or "").strip(),
                            "previous_world_and_era_canon": str(p_bp_parent.get("world_and_era_canon") or "").strip(),
                            "previous_lighting_and_color_palette": str(p_bp_parent.get("lighting_and_color_palette") or "").strip(),
                            "previous_characters": list(_merged_prev_chars.values()) or (p_bp_parent.get("characters") or []),
                            "previous_iconic_asset_profiles": p_bp_parent.get("iconic_asset_profiles") or p_cp_parent.get("iconic_asset_profiles") or [],
                        }
                        # Auto-inherit cumulative locked character & vehicle reference castings from all earlier episodes!
                        if _merged_cast_map:
                            p_obj["casting_by_character"] = _merged_cast_map
                        if isinstance(p_cp_parent.get("iconic_asset_profiles"), list) and p_cp_parent["iconic_asset_profiles"]:
                            p_obj["iconic_asset_profiles"] = list(p_cp_parent["iconic_asset_profiles"])
                    except Exception:
                        pass

                # Reference Library Character-Name & Portrait Lock:
                # Bind explicitly selected studio_image_ids AND auto-match any Reference Library character names mentioned
                # in the user's script/theme/series so Step 0/1/2 NEVER reinvent character names and Images auto-use their portraits!
                try:
                    from musicstudio.reference_library import load_reference_index

                    _ref_idx_items = load_reference_index(row.workspace_id)
                    _picked_ref_ids = {str(x) for x in (sel_dict.get("studio_image_ids") or []) if x}
                    _hay_ref_match = (
                        str(sel_dict.get("custom_theme") or "")
                        + "\n"
                        + str(sel_dict.get("title") or "")
                        + "\n"
                        + _cur_series_title
                    ).lower()
                    _locked_ref_chars: list[dict] = []
                    _casting_map_init = dict(p_obj.get("casting_by_character") or {})
                    # First collect any characters already inherited from earlier episode of this series
                    for _prev_ch in ((story_ctx.get("series_previous_episode") or {}).get("previous_characters") or []):
                        if isinstance(_prev_ch, dict) and _prev_ch.get("name"):
                            _locked_ref_chars.append(
                                {
                                    "name": str(_prev_ch["name"]).strip(),
                                    "role": str(_prev_ch.get("role") or "").strip(),
                                    "description": str(_prev_ch.get("physique_and_features") or _prev_ch.get("wardrobe_and_ornaments") or "").strip()[:180],
                                    "source": "previous_episode",
                                }
                            )
                    _locked_names_low = {c["name"].lower() for c in _locked_ref_chars}
                    for _ri_item in _ref_idx_items:
                        if not isinstance(_ri_item, dict):
                            continue
                        _r_id = str(_ri_item.get("id") or "").strip()
                        _r_aid = str(_ri_item.get("asset_id") or "").strip()
                        _r_title = str(_ri_item.get("title") or _ri_item.get("name") or "").strip()
                        if not _r_title:
                            continue
                        _is_picked = bool(_r_id and _r_id in _picked_ref_ids) or bool(_r_aid and _r_aid in _picked_ref_ids)
                        _is_named = (
                            len(_r_title) >= 3
                            and _r_title.lower() in _hay_ref_match
                            and str(_ri_item.get("category") or "character").lower() in {"character", "artist", "person", "cast", ""}
                        )
                        if _is_picked or _is_named:
                            if _r_aid and _r_title not in _casting_map_init:
                                _casting_map_init[_r_title] = _r_aid
                            if _r_title.lower() not in _locked_names_low:
                                _locked_ref_chars.append(
                                    {
                                        "name": _r_title,
                                        "role": str(_ri_item.get("category") or "character"),
                                        "description": str(_ri_item.get("description") or _ri_item.get("prompt") or "").strip()[:180],
                                        "source": "reference_library",
                                    }
                                )
                                _locked_names_low.add(_r_title.lower())
                    if _casting_map_init:
                        p_obj["casting_by_character"] = _casting_map_init
                    if _locked_ref_chars:
                        story_ctx["locked_reference_characters"] = _locked_ref_chars
                        story_ctx["locked_character_name_rule"] = (
                            "MANDATORY LOCKED CHARACTER NAMES (NEVER REINVENT OR RENAME): "
                            "You MUST reuse these EXACT saved character names verbatim: "
                            + ", ".join(c["name"] for c in _locked_ref_chars)
                            + ". Do NOT rename them or invent replacement lead names! "
                            "You MAY freely add new supporting/guest characters if this episode's story needs them."
                        )
                except Exception:
                    pass

                # Comedy Skit / Comedy Web Series detection + Direct Script Passthrough + Auto-Trope Engine (strictly isolated to comedy mode!)
                _is_comedy_run = _is_comedy_mode(sel_dict)
                _raw_user_script_full = str(sel_dict.get("custom_theme") or sel_dict.get("user_idea") or "").strip()
                _raw_user_script = _extract_user_story_body(_raw_user_script_full)
                _is_direct_script_passthrough = _is_comedy_run and _has_formatted_comedy_script(_raw_user_script)
                _is_comedy_auto_trope = _is_comedy_run and (not _is_direct_script_passthrough) and _is_blank_or_minimal_comedy_input(sel_dict, _raw_user_script_full)
                if _is_direct_script_passthrough:
                    story_ctx["direct_script_passthrough"] = True
                    story_ctx["user_direct_script"] = _raw_user_script
                    p_obj["direct_script_passthrough"] = True
                elif _is_comedy_auto_trope:
                    story_ctx["comedy_auto_trope_mode"] = True
                    story_ctx["comedy_twist_structure"] = "Setup -> Absurd Justification -> Slapstick/Twist Ending"
                    p_obj["comedy_auto_trope_mode"] = True

                # Step 0: Automatic Creative Discovery & Originality Value-Add (reuses cached step on Resume!)
                _user_disc = sel_dict.get("discovery_brief") if isinstance(sel_dict.get("discovery_brief"), dict) else None
                _cached_disc = _prior_step_map.get("pass_discovery")
                if _is_direct_script_passthrough:
                    step_discovery.update(
                        {
                            "status": "skipped",
                            "started_at": _now_iso(),
                            "finished_at": _now_iso(),
                            "duration_seconds": 0.0,
                            "summary": "Direct Script Passthrough detected — bypassed Step 0 story-rewriting to preserve user's exact dialogue, jokes & [action cues] word-for-word.",
                        }
                    )
                    _persist_steps()
                elif _user_disc and _user_disc.get("title"):
                    story_ctx["discovery_brief"] = _user_disc
                    p_obj["discovery_brief"] = _user_disc
                    step_discovery.update(
                        {
                            "status": "completed",
                            "duration_seconds": 0.0,
                            "summary": f"User-selected angle: {_user_disc.get('title', '')} · Moral: {str(_user_disc.get('core_moral_or_takeaway') or '')[:140]}",
                            "output": _user_disc,
                        }
                    )
                    _persist_steps()
                elif _cached_disc and isinstance(_cached_disc.get("output"), dict):
                    _dc_out = _cached_disc["output"]
                    if isinstance(_dc_out.get("angles"), list) and _dc_out["angles"]:
                        _ri = int(_dc_out.get("recommended_angle_index") or 0)
                        _ri = _ri if 0 <= _ri < len(_dc_out["angles"]) else 0
                        _ca = _dc_out["angles"][_ri]
                        _db = {"topic_summary": _dc_out.get("topic_summary", ""), "authenticity_notes": _dc_out.get("authenticity_notes", ""), "cliches_to_avoid": _dc_out.get("cliches_to_avoid", ""), **_ca}
                    else:
                        _db = _dc_out
                    story_ctx["discovery_brief"] = _db
                    p_obj["discovery_brief"] = _db
                    step_discovery.update({**_cached_disc, "duration_seconds": 0.0, "summary": f"[Cached] {_cached_disc.get('summary', '')}"})
                    _persist_steps()
                else:
                    _t0_disc = _time_mod.monotonic()
                    step_discovery["status"] = "running"
                    step_discovery["started_at"] = _now_iso()
                    _persist_steps()
                    try:
                        disc_model = "gpt-4o" if route.platform == "openai" else route.model
                        _disc_sys_run = (
                            DISCOVERY_ARCHITECT_SYSTEM
                            + COMEDY_STEP0_OVERRIDE
                            + (COMEDY_AUTO_TROPE_STEP0_OVERRIDE if _is_comedy_auto_trope else "")
                            if _is_comedy_run
                            else DISCOVERY_ARCHITECT_SYSTEM
                        )
                        disc_res = provider_generate(
                            route.platform,
                            key,
                            disc_model,
                            json.dumps(story_ctx, ensure_ascii=False),
                            result_model=DiscoveryReport,
                            system=_disc_sys_run,
                        )
                        disc_content = _strip_null_bytes(disc_res.get("content") or {})
                        if isinstance(disc_content, dict) and isinstance(disc_content.get("angles"), list) and disc_content["angles"]:
                            rec_i = int(disc_content.get("recommended_angle_index") or 0)
                            rec_i = rec_i if 0 <= rec_i < len(disc_content["angles"]) else 0
                            chosen_angle = disc_content["angles"][rec_i]
                            disc_brief = {
                                "topic_summary": disc_content.get("topic_summary", ""),
                                "authenticity_notes": disc_content.get("authenticity_notes", ""),
                                "cliches_to_avoid": disc_content.get("cliches_to_avoid", ""),
                                **chosen_angle,
                            }
                            story_ctx["discovery_brief"] = disc_brief
                            p_obj["discovery_brief"] = disc_brief
                            step_discovery.update(
                                {
                                    "status": "completed",
                                    "finished_at": _now_iso(),
                                    "duration_seconds": round(_time_mod.monotonic() - _t0_disc, 1),
                                    "input_tokens": int((disc_res.get("usage") or {}).get("input_tokens") or 0),
                                    "output_tokens": int((disc_res.get("usage") or {}).get("output_tokens") or 0),
                                    "summary": f"{chosen_angle.get('title', '')} · {str(chosen_angle.get('core_moral_or_takeaway') or '')[:160]}",
                                    "output": disc_content,
                                }
                            )
                        else:
                            step_discovery.update({"status": "completed", "duration_seconds": round(_time_mod.monotonic() - _t0_disc, 1), "summary": "Proceeded directly to Blueprint"})
                    except Exception as _disc_err:
                        step_discovery.update(
                            {
                                "status": "skipped",
                                "finished_at": _now_iso(),
                                "duration_seconds": round(_time_mod.monotonic() - _t0_disc, 1),
                                "error": str(_disc_err)[:240],
                                "summary": "Auto-discovery skipped; continuing with Production Blueprint",
                            }
                        )
                    _persist_steps()
                # Pass 0: Executive Producer / Art Director Blueprint (reuses cached step on Resume!)
                _cached_p0 = _prior_step_map.get("pass0_blueprint")
                if _cached_p0 and isinstance(_cached_p0.get("output"), dict) and _cached_p0["output"].get("visual_style_identity"):
                    pass0_blueprint = _cached_p0["output"]
                    story_ctx["production_blueprint"] = pass0_blueprint
                    p_obj["production_blueprint"] = pass0_blueprint
                    pipeline_steps[0].update({**_cached_p0, "duration_seconds": 0.0, "summary": f"[Cached] {_cached_p0.get('summary', '')}"})
                    _persist_steps()
                else:
                    _t0_p0 = _time_mod.monotonic()
                    pipeline_steps[0]["status"] = "running"
                    pipeline_steps[0]["started_at"] = _now_iso()
                    _persist_steps()
                    try:
                        p0_model = "gpt-4o" if route.platform == "openai" else route.model
                        _p0_sys_run = (
                            PRODUCTION_ARCHITECT_SYSTEM
                            + COMEDY_STEP1_OVERRIDE
                            + (COMEDY_AUTO_BIBLE_STEP1_OVERRIDE if _is_comedy_auto_trope else "")
                            if _is_comedy_run
                            else PRODUCTION_ARCHITECT_SYSTEM
                        )
                        p0_res = provider_generate(
                            route.platform,
                            key,
                            p0_model,
                            json.dumps(story_ctx, ensure_ascii=False),
                            result_model=ProductionBlueprint,
                            system=_p0_sys_run,
                        )
                        pass0_in_tokens = int((p0_res.get("usage") or {}).get("input_tokens") or 0)
                        pass0_out_tokens = int((p0_res.get("usage") or {}).get("output_tokens") or 0)
                        if isinstance(p0_res.get("content"), dict) and p0_res["content"].get("visual_style_identity"):
                            pass0_blueprint = p0_res["content"]
                            story_ctx["production_blueprint"] = pass0_blueprint
                            p_obj["production_blueprint"] = pass0_blueprint
                            # Auto-save invented Concert Band & Members to Bands (Performer + PerformerMember) for reuse!
                            if str(sel_dict.get("production_format") or "").strip().lower() == "concert" and not row.performer_id:
                                try:
                                    _bp_chars = [c for c in (pass0_blueprint.get("characters") or []) if isinstance(c, dict) and c.get("name")]
                                    _b_name = str(pass0_blueprint.get("band_name") or pass0_blueprint.get("opening_title_card") or "").strip()[:150]
                                    if _b_name and _bp_chars:
                                        _existing_band = db.scalar(
                                            select(Performer).where(
                                                Performer.workspace_id == row.workspace_id,
                                                Performer.performer_type == "band",
                                                Performer.name == _b_name,
                                            )
                                        )
                                        if not _existing_band:
                                            _new_band = Performer(
                                                workspace_id=row.workspace_id,
                                                created_by_user_id=row.created_by_user_id,
                                                name=_b_name,
                                                performer_type="band",
                                                culture=str(sel_dict.get("culture") or "")[:100],
                                                country=str(sel_dict.get("country") or "")[:100],
                                                languages=[str(sel_dict.get("language") or "en")],
                                                status="ready",
                                            )
                                            db.add(_new_band)
                                            db.flush()
                                            _saved_members: list[dict] = []
                                            for _mc in _bp_chars[:8]:
                                                _m_age = None
                                                try:
                                                    import re as _re_age
                                                    _m_digits = _re_age.search(r"\d+", str(_mc.get("age") or ""))
                                                    if _m_digits:
                                                        _m_age = int(_m_digits.group(0))
                                                except Exception:
                                                    _m_age = None
                                                _m_role = str(_mc.get("role") or "performer")[:100]
                                                _m_props = str(_mc.get("signature_props") or "").strip()
                                                _m_instr = [x.strip() for x in _m_props.split(",") if x.strip()][:4] if _m_props else []
                                                _pm = PerformerMember(
                                                    performer_id=_new_band.id,
                                                    name=str(_mc.get("name") or "Member")[:160],
                                                    role=_m_role,
                                                    gender=str(_mc.get("gender") or "unspecified")[:30],
                                                    age=_m_age,
                                                    performance_mode="vocal" if any(w in _m_role.lower() for w in ("sing", "vocal", "mc", "rap")) else "instrumental",
                                                    instruments=_m_instr,
                                                )
                                                db.add(_pm)
                                                _saved_members.append({"name": _pm.name, "role": _pm.role, "instruments": _m_instr})
                                            row.performer_id = _new_band.id
                                            row.checkpoint = {
                                                **(row.checkpoint or {}),
                                                "auto_saved_band": {
                                                    "id": str(_new_band.id),
                                                    "name": _new_band.name,
                                                    "members": _saved_members,
                                                },
                                            }
                                            db.commit()
                                        else:
                                            row.performer_id = _existing_band.id
                                            db.commit()
                                except Exception:
                                    pass
                        pipeline_steps[0].update(
                            {
                                "status": "completed",
                                "finished_at": _now_iso(),
                                "duration_seconds": round(_time_mod.monotonic() - _t0_p0, 1),
                                "input_tokens": pass0_in_tokens,
                                "output_tokens": pass0_out_tokens,
                                "summary": str((pass0_blueprint or {}).get("enriched_story_prompt") or "")[:240],
                                "output": pass0_blueprint,
                            }
                        )
                        _persist_steps()
                    except Exception as _p0_exc:
                        # Graceful fallback: if Pass 0 fails, Pass 1 & Pass 2 still run cleanly
                        pass0_blueprint = None
                        pipeline_steps[0].update(
                            {
                                "status": "failed",
                                "finished_at": _now_iso(),
                                "duration_seconds": round(_time_mod.monotonic() - _t0_p0, 1),
                                "error": str(_p0_exc)[:400],
                            }
                        )
                        _persist_steps()

                _cached_p1 = _prior_step_map.get("pass1_story")
                _req_sc = int(p_obj.get("required_shot_count") or 0)
                _cached_p1_beats = (_cached_p1.get("output") or {}).get("scene_beats") if (_cached_p1 and isinstance(_cached_p1.get("output"), dict)) else None
                if (
                    _cached_p1
                    and isinstance(_cached_p1.get("output"), dict)
                    and _cached_p1["output"].get("story_summary")
                    and (not _req_sc or (isinstance(_cached_p1_beats, list) and len(_cached_p1_beats) == _req_sc))
                ):
                    pass1_story = _cached_p1["output"]
                    p_obj["approved_story_treatment"] = pass1_story
                    pipeline_steps[1].update({**_cached_p1, "duration_seconds": 0.0, "summary": f"[Cached] {_cached_p1.get('summary', '')}"})
                    _persist_steps()
                else:
                    _t0_p1 = _time_mod.monotonic()
                    pipeline_steps[1]["status"] = "running"
                    pipeline_steps[1]["started_at"] = _now_iso()
                    _persist_steps()
                    try:
                        # Concerts use Fixed 8-10 Master Cameras + Beat-Synced EDL in Music/MP3,
                        # so cap Screenwriter story_ctx beats to <= 10 (prevents 4m LLM timeouts on 3-5m concerts!)
                        if str(sel_dict.get("production_format") or "").strip().lower() == "concert":
                            story_ctx["required_shot_count"] = min(int(story_ctx.get("required_shot_count") or 8), 14)
                        _sg_key = str(sel_dict.get("story_genre") or "").strip().lower()
                        _genre_ov = GENRE_DIRECTORIAL_OVERRIDES.get(_sg_key, "") if not _is_comedy_run else ""
                        from musicstudio.media_providers import is_local_vastai_configured as _has_vast_llm

                        _vast_ltx_story_ov = (
                            "\n\nLOCAL VAST.AI (LTX-2.5) PRODUCTION, BODY LANGUAGE, EXPRESSION & IDENTITY LOCK RULES:\n"
                            "- TARGET VIDEO ENGINE: All MP4s are generated locally via `local-vastai` (model `ltx-2.5`, 1080p native video + audio, 1-12s per clip, $0/clip).\n"
                            "- FULL CINEMATIC MULTI-SHOT FREEDOM: Because clips are rendered locally at $0/clip, DO NOT ration shots or cram an entire scene into one long static take! Edit like a real movie/sitcom: break a single scene into MULTIPLE dynamic shots — freely insert **1-2s silent close-up reaction cutaways** (pure facial expression matching context), **1-2s tactile prop inserts**, **3-4s rapid comebacks**, **5-8s dialogue/groove beats**, and **9-15s sweeping unbroken dance/action/monologue hero takes** when warranted!\n"
                            "- BODY LANGUAGE, POSTURE, GESTURES & FACIAL EXPRESSIONS MUST STRICTLY MATCH THE SCENE, CONTEXT & CONTENT: e.g., powerful grounded stance, commanding mudras, and fierce/intense/serene focus for mythology, Tandav, or epic themes (NEVER casual smiling, laughing, or relaxed slouching); warm/playful posture and expressive teasing for rom-com/comedy skits; tense/controlled posture for drama/thriller.\n"
                            "- FACE-VISIBLE CAMERA GEOMETRY & ONE CONTINUOUS POSE PER CLIP (ANTI-MORPHING): Keep characters' faces visible to the camera (front or 3/4 view, smooth camera arcs <= 45 degrees) — NEVER write full 360-degree back-turning spins, full camera orbits behind the subject, or rapid standing-to-sitting pose switches inside one clip (hiding the face causes face, skin-tone, and prop morphing). Use ONE continuous pose/action per clip and lock exact skin tone, sacred/facial markings, and held props across every scene.\n"
                            "- NATURAL EVERYDAY SPOKEN SLANG (DIALOGUES & LYRICS): Write ALL regional dialogues and lyrics in raw, authentic, everyday spoken slang matching the target language & culture — NEVER formal, stiff, or textbook phrasing! (For Telugu: authentic Hyderabad/Andhra conversational banter like 'Ayyo', 'Overaction aapu', 'Nijanga na?', 'Abba cha!', 'Sare le'; for Hindi/Tamil/etc.: equivalent witty local street-smart slang). Keep dialogue snappy (1-2 short punchy lines per speaking shot so speech finishes cleanly with a natural ~1s reaction beat).\n"
                            "- VIBRANT, BRIGHT, CONTEXT-MATCHED VISUAL DESIGN: Make scenes visually rich, vivid, and cinematic — NEVER flat, beige, washed-out, or sterile. Match lighting & set design to the exact mood (luminous cosmic/dramatic lighting for epic/mythological; warm, bright, lived-in homely decor & vibrant stylish outfits for domestic scenes) and carry exact outfits/decor/lighting across continuous scenes."
                            if _has_vast_llm()
                            else ""
                        )
                        _p1_sys_run = (
                            STORY_WRITER_SYSTEM
                            + COMEDY_STEP2_OVERRIDE
                            + (COMEDY_AUTO_TWIST_STEP2_OVERRIDE if _is_comedy_auto_trope else "")
                            + _vast_ltx_story_ov
                            if _is_comedy_run
                            else STORY_WRITER_SYSTEM + _genre_ov + _vast_ltx_story_ov
                        )
                        p1_res = provider_generate(
                            route.platform,
                            key,
                            route.model,
                            json.dumps(story_ctx, ensure_ascii=False),
                            result_model=StoryTreatment,
                            system=_p1_sys_run,
                        )
                        pass1_in_tokens = int((p1_res.get("usage") or {}).get("input_tokens") or 0)
                        pass1_out_tokens = int((p1_res.get("usage") or {}).get("output_tokens") or 0)
                        if isinstance(p1_res.get("content"), dict) and p1_res["content"].get("story_summary"):
                            pass1_story = p1_res["content"]
                            p_obj["approved_story_treatment"] = pass1_story
                            _rec_dur = int(pass1_story.get("recommended_duration_seconds") or 0)
                            _user_dur = int(sel_dict.get("target_duration_seconds") or 180)
                            _pf_cur = str(sel_dict.get("production_format") or "")
                            _is_narrative_fmt = (
                                _pf_cur in {"spiritual_storytelling", "spiritual_miracles"}
                                or _pf_cur.startswith(("story_", "movie_", "webseries_", "doc_"))
                            )
                            _use_llm_dur = str(sel_dict.get("duration_mode") or "") == "auto"
                            _explicit_doc_shots = int(sel_dict.get("image_count") or 0)
                            if _use_llm_dur and 30 <= _rec_dur <= 1500:
                                if str(sel_dict.get("delivery_format") or "long").strip().lower() == "short":
                                    _rec_dur = min(58, max(25, _rec_dur))
                                p_obj["target_duration_seconds"] = _rec_dur
                                if (
                                    _pf_cur.startswith(("doc_", "movie_", "webseries_"))
                                    or str(sel_dict.get("format_category") or "") in {"documentary", "movies", "webseries"}
                                ) and _explicit_doc_shots >= 6:
                                    p_obj["required_shot_count"] = _explicit_doc_shots
                                elif _pf_cur.startswith(("movie_", "webseries_")) or str(sel_dict.get("format_category") or "") in {"movies", "webseries"}:
                                    # Local Vast.ai ($0/clip): allow richer multi-shot editing (~5.5s avg including 1-2s reaction/prop cutaways!)
                                    _avg_sec_per_shot = 5.5 if _has_vast_llm() else 10.0
                                    p_obj["required_shot_count"] = min(60, max(8, round(_rec_dur / _avg_sec_per_shot)))
                                else:
                                    p_obj["required_shot_count"] = min(24, max(8, round(_rec_dur / 12)))
                            if _pf_cur == "concert":
                                _concert_beats = pass1_story.get("scene_beats") or []
                                _mins_c = max(0.25, float(_user_dur) / 60.0)
                                _lo_c = max(3, int(round(_mins_c * 5)))
                                _hi_c = min(90, max(_lo_c + 2, int(round(_mins_c * 18))))
                                if isinstance(_concert_beats, list) and _lo_c <= len(_concert_beats) <= _hi_c:
                                    p_obj["required_shot_count"] = len(_concert_beats)
                        pipeline_steps[1].update(
                            {
                                "status": "completed",
                                "finished_at": _now_iso(),
                                "duration_seconds": round(_time_mod.monotonic() - _t0_p1, 1),
                                "input_tokens": pass1_in_tokens,
                                "output_tokens": pass1_out_tokens,
                                "summary": (
                                    f"{(pass1_story or {}).get('suggested_title', '')} · "
                                    f"{len((pass1_story or {}).get('scene_beats') or [])} scenes · "
                                    f"{(pass1_story or {}).get('recommended_duration_seconds', '')}s"
                                ),
                                "output": pass1_story,
                            }
                        )
                        _persist_steps()
                    except Exception as _p1_exc:
                        # Graceful fallback: if Pass 1 fails, Pass 2 still generates story_summary directly
                        pass1_story = None
                        pipeline_steps[1].update(
                            {
                                "status": "failed",
                                "finished_at": _now_iso(),
                                "duration_seconds": round(_time_mod.monotonic() - _t0_p1, 1),
                                "error": str(_p1_exc)[:400],
                            }
                        )
                        _persist_steps()

            if p_obj is not None:
                prompt_to_send = json.dumps(p_obj, ensure_ascii=False)

            _t0_p2 = _time_mod.monotonic()
            pipeline_steps[2]["status"] = "running"
            pipeline_steps[2]["started_at"] = _now_iso()
            _persist_steps()
            _p1_beats = (
                list(pass1_story.get("scene_beats") or [])
                if isinstance(pass1_story, dict) and isinstance(pass1_story.get("scene_beats"), list)
                else []
            )
            if p_obj is not None and len(_p1_beats) >= 2:
                # Two-phase Step 3: (3a) Master Meta/Score/Script + (3b) Parallel Per-Scene Director Expansion (zero token truncation!)
                from concurrent.futures import ThreadPoolExecutor as _ScenePool, as_completed as _as_done

                meta_res = provider_generate(
                    route.platform, key, route.model, prompt_to_send, result_model=GeneratedBriefMeta, system=BRIEF_SYSTEM
                )
                if not authorized_job(db, job):
                    raise TerminalJobError("Authorization changed during brief generation; reconcile its usage")
                p2_in = int((meta_res.get("usage") or {}).get("input_tokens") or 0)
                p2_out = int((meta_res.get("usage") or {}).get("output_tokens") or 0)
                meta_content = dict(meta_res.get("content") or {})

                _sel_scene = p_obj.get("selection") if isinstance(p_obj.get("selection"), dict) else (row.selection or {})
                _pf_mv_3b = str(_sel_scene.get("production_format") or "").strip().lower()
                _fc_mv_3b = str(_sel_scene.get("format_category") or "").strip().lower()
                _is_suno_mv_skip_3b = (
                    not _pf_mv_3b.startswith(("doc_", "tour_", "movie_", "webseries_", "story_"))
                    and _fc_mv_3b not in {"documentary", "movies", "webseries", "storytelling"}
                )
                _bp_scene_chars = (
                    (pass0_blueprint or {}).get("characters")
                    if isinstance(pass0_blueprint, dict)
                    else None
                ) or []
                _total_sc = len(_p1_beats)
                _story_summary_sc = str(
                    (pass1_story or {}).get("story_summary") or meta_content.get("story_summary") or ""
                ).strip()[:4000]
                _screenplay_outline = [
                    {
                        "scene": i_o + 1,
                        "story_beat": str((b_o or {}).get("story_beat") or "")[:600] if isinstance(b_o, dict) else str(b_o)[:600],
                    }
                    for i_o, b_o in enumerate(_p1_beats)
                ]
                scene_file_keys: list[str | None] = []
                if _is_suno_mv_skip_3b:
                    # Suno Music Videos & Concerts ONLY: skip pre-Suno per-scene shot expansion (saves time & LLM cost!)
                    # Audio-Directed Layer 3 runs automatically right after Suno finishes in the Music / MP3 step!
                    meta_content["choreography_plan"] = []
                    pipeline_steps[2]["summary"] = (
                        "Lyrics & Suno brief ready · Shot plan deferred to Music / MP3 step (auto-runs on real Suno audio)"
                    )
                    _persist_steps()
                else:
                    pipeline_steps[2]["summary"] = f"Directing {_total_sc} scenes in parallel (0/{_total_sc})..."
                    _persist_steps()

                    # Comedy Verbatim Dialogue Lock: extract exact spoken lines from Step 3a/Step 2
                    # [Chapter N] blocks so Step 3b & Continuity Supervisor NEVER rewrite raw spoken
                    # regional slang/Tanglish/Hinglish into formal textbook language.
                    _comedy_chapter_lines: list[str] = []
                    if _is_comedy_run:
                        import re as _re_comedy_ch

                        _raw_lyrics_c = str(meta_content.get("song_lyrics") or "").strip()
                        if _raw_lyrics_c:
                            _ch_blocks = _re_comedy_ch.split(r"(?im)^\s*\[(?:Chapter|Scene|Beat)\s*\d+[^\]]*\]\s*$", _raw_lyrics_c)
                            for _blk in _ch_blocks:
                                _blk_lines = [ln.strip() for ln in _blk.splitlines() if ln.strip() and not ln.strip().startswith("[")]
                                if not _blk_lines:
                                    continue
                                _cleaned_parts: list[str] = []
                                for _ln in _blk_lines:
                                    # Strip leading speaker prefix (e.g. "నాన్న: ", "Dad: ", "Son (24): ")
                                    _m_spk = _re_comedy_ch.match(r"^[^:：]{1,32}[:：]\s*(.+)$", _ln)
                                    _cleaned_parts.append(_m_spk.group(1).strip() if _m_spk else _ln)
                                _joined_ln = " ".join(_cleaned_parts).strip()
                                if _joined_ln:
                                    _comedy_chapter_lines.append(_joined_ln)

                    from musicstudio.media_providers import is_local_vastai_configured as _has_vast_s3

                    _vast_ltx_scene_ov = (
                        "\n\nLOCAL VAST.AI (LTX-2.5) SHOT, EXPRESSION, BODY-LANGUAGE & ROMANIZED SPEECH DIRECTIVE (STRICT):\n"
                        "- ALL MP4 video clips are generated locally via `local-vastai` (model `ltx-2.5`, 1080p native video + audio, 1-12s per clip, $0/clip).\n"
                        "- USE FULL CINEMATIC DURATION RANGE `1..12s` (`clip_duration_seconds` integer 1 to 12): use **1-2s** for crisp silent character expression close-ups or tactile prop inserts, **3-4s** for snappy comebacks/cutaways, **5-8s** for standard dialogue/groove beats (highest likeness sharpness), and **9-12s** ONLY for unbroken hero dance sequences, sweeping concert moves, or continuous dramatic monologues! On pure silent expression/prop micro-shots (1-2s), leave `dialogue_line` empty (`\"\"`) and focus 100% on expressive eyes, micro-expressions, and crisp camera framing.\n"
                        "- CONTEXT-MATCHED BODY LANGUAGE, POSTURE & EXPRESSIONS (BOTH `image_prompt` AND `video_prompt`): Explicitly specify exact posture, hand gestures, and facial expressions strictly matching the scene context (powerful commanding stance & fierce/intense/serene focus for mythology/Tandav/epic — NEVER casual smiling or relaxed posing; expressive teasing/exasperation/smugness for comedy; tense/controlled for drama). Keep `image_prompt` as a SINGLE continuous 16:9 widescreen cinematic frame (NEVER a collage or split screen) with vivid, rich film colors.\n"
                        "- FACE-VISIBLE GEOMETRY & ONE CONTINUOUS POSE PER CLIP: Keep faces visible (front or 3/4 view, smooth camera arcs <= 45 degrees — NEVER 360-degree back-turning spins, full orbits behind the subject, or standing-to-sitting switches mid-clip). Anchor characters by screen position ('On the left, ... On the right, ...'), lock exact skin tone, sacred/facial markings, and held props across every shot, and avoid sudden fast lunges/grappling blur.\n"
                        "- ROMANIZED SPOKEN SLANG IN `video_prompt` FOR LTX-2.5 PRONUNCIATION: Whenever a shot includes non-English regional dialogue (Telugu, Hindi, Tamil, etc.), include the exact spoken line inside `video_prompt` in CLEAR ROMANIZED PHONETICS with an explicit language & tone cue (e.g. `speaks in playful Telugu: 'Overaction aapu, nijanga na?'`) so LTX-2.5 pronounces the local slang cleanly and naturally!"
                        if _has_vast_s3()
                        else ""
                    )

                    _comedy_scene_sys = (
                        PER_SCENE_DIRECTOR_SYSTEM
                        + "\n\nCOMEDY VERBATIM DIALOGUE, CONTEXT-DRIVEN ACTING & CONTINUOUS BLOCKING LOCK (STRICT):\n"
                        "1. VERBATIM DIALOGUE: If `verbatim_dialogue_line` is provided in the input JSON, you MUST copy it WORD-FOR-WORD "
                        "into `dialogue_line` with ZERO rewriting, ZERO translation into formal/textbook vocabulary, and ZERO softening of "
                        "regional slang or Tanglish/Hinglish punchlines. Set `lip_sync` to `true` on EVERY shot where `dialogue_line` is non-empty.\n"
                        "2. CONTEXT-DRIVEN EXPRESSIONS & BODY LANGUAGE (NO GENERIC CASUAL LAUGHING): Match EVERY character's facial expression, "
                        "energy, and body language strictly to the exact plot, tone, and comedic beat in `current_beat` (e.g., exasperation, "
                        "deadpan sarcasm, smug overconfidence, mock-seriousness, shock, dramatic panic, wicked smirk, or genuine laughter ONLY "
                        "when the script/plot actually calls for it). NEVER default to unmotivated casual buddy-smiling or friendly chatting "
                        "when the scene is an argument, roast, scolding, or absurd confrontation.\n"
                        "3. CONTINUOUS BODY LANGUAGE & SPATIAL BLOCKING LOCK: Preserve EVERY character's exact scripted physical posture, "
                        "positions, props, and 180-degree camera axis continuously from `prev_beat` -> `current_beat` -> `next_beat`! "
                        "For example, if the script puts a character LYING FLAT / sprawled on the sofa scrolling a phone while another STANDS "
                        "over them holding a newspaper and tea, keep that exact posture & spatial power dynamic across shots unless the script "
                        "explicitly moves them — NEVER randomly seat characters side-by-side in a casual chat.\n"
                        "4. TIGHT PUNCHLINE TIMING (4s-9s MAX): Match `clip_duration_seconds` tightly to the spoken line (4s-5s for short "
                        "reactions/replies, 6s-9s for longer punchlines, max 10s) so the actor NEVER finishes early and fills dead air with "
                        "unmotivated smiling or wandering."
                        + _vast_ltx_scene_ov
                    )
                    _default_scene_sys = PER_SCENE_DIRECTOR_SYSTEM + _vast_ltx_scene_ov

                    def _direct_one_scene(idx_s: int) -> tuple[int, dict, int, int]:
                        beat_cur = _p1_beats[idx_s]
                        beat_prev = _p1_beats[idx_s - 1] if idx_s > 0 else None
                        beat_next = _p1_beats[idx_s + 1] if idx_s + 1 < _total_sc else None
                        _verbatim_line_s = (
                            _comedy_chapter_lines[idx_s]
                            if (_is_comedy_run and idx_s < len(_comedy_chapter_lines))
                            else ""
                        )
                        scene_payload = {
                            "scene_index": idx_s + 1,
                            "total_scenes": _total_sc,
                            "title": meta_content.get("suggested_title") or (pass1_story or {}).get("suggested_title") or "",
                            "language": _sel_scene.get("language") or "en",
                            "language_display": _lang_native_label,
                            **(
                                {"mandatory_native_script_rule": _native_script_directive}
                                if _native_script_directive
                                else {}
                            ),
                            **(
                                {"verbatim_dialogue_line": _verbatim_line_s}
                                if _verbatim_line_s
                                else {}
                            ),
                            "culture": _sel_scene.get("culture") or _sel_scene.get("country") or "",
                            "format_category": _sel_scene.get("format_category") or "",
                            "production_format": _sel_scene.get("production_format") or "",
                            "image_style": meta_content.get("recommended_image_style") or _sel_scene.get("image_style") or "realistic_grandeur",
                            "target_duration_seconds": p_obj.get("target_duration_seconds") or _sel_scene.get("target_duration_seconds") or 60,
                            "protagonist_visual_bible": meta_content.get("protagonist_visual_bible") or "",
                            "master_cinematic_vision": meta_content.get("master_cinematic_vision") or "",
                            "characters": _bp_scene_chars,
                            "story_summary": _story_summary_sc,
                            "full_screenplay_outline": _screenplay_outline,
                            "prev_beat": beat_prev,
                            "current_beat": beat_cur,
                            "next_beat": beat_next,
                        }
                        last_e: Exception | None = None
                        for _try in range(2):
                            try:
                                sr = provider_generate(
                                    route.platform,
                                    key,
                                    route.model,
                                    json.dumps(scene_payload, ensure_ascii=False),
                                    result_model=ShotModelPlan,
                                    system=_comedy_scene_sys if _is_comedy_run else _default_scene_sys,
                                )
                                sc_c = dict(sr.get("content") or {})
                                sc_c.pop("shot", None)
                                if _has_vast_s3():
                                    # Enforce LTX-2.5 1..12s range (1-2s micro-reactions up to 12s unbroken hero takes; >12s OOMs GPU)
                                    _cd_v = int(sc_c.get("clip_duration_seconds") or 6)
                                    sc_c["clip_duration_seconds"] = max(1, min(12, _cd_v))
                                if _is_comedy_run:
                                    if _verbatim_line_s:
                                        sc_c["dialogue_line"] = _verbatim_line_s[:260]
                                    if str(sc_c.get("dialogue_line") or "").strip():
                                        sc_c["lip_sync"] = True
                                usg = sr.get("usage") or {}
                                return idx_s, sc_c, int(usg.get("input_tokens") or 0), int(usg.get("output_tokens") or 0)
                            except Exception as _se:
                                last_e = _se
                        raise last_e or RuntimeError(f"Scene {idx_s + 1} expansion failed")

                    expanded_shots: list[dict | None] = [None] * _total_sc
                    scene_file_keys = [None] * _total_sc
                    done_sc = 0
                    with _ScenePool(max_workers=min(6, _total_sc)) as _spool:
                        futs = [_spool.submit(_direct_one_scene, i_s) for i_s in range(_total_sc)]
                        for fut in _as_done(futs):
                            i_s, sc_dict, s_in, s_out = fut.result()
                            expanded_shots[i_s] = sc_dict
                            # Persist each scene as its own standalone JSON file in storage for flexible per-scene editing/re-reads
                            try:
                                from musicstudio.storage import storage as _scene_store

                                _sc_key = f"workspaces/{row.workspace_id}/plans/{row.id}/scenes/scene-{i_s + 1:02d}.json"
                                _scene_store().put(_sc_key, json.dumps(sc_dict, ensure_ascii=False, indent=2).encode("utf-8"))
                                scene_file_keys[i_s] = _sc_key
                            except Exception:
                                pass
                            p2_in += s_in
                            p2_out += s_out
                            done_sc += 1
                            if done_sc == _total_sc or done_sc % 3 == 0:
                                pipeline_steps[2]["summary"] = f"Directing {_total_sc} scenes in parallel ({done_sc}/{_total_sc})..."
                                _persist_steps()

                    meta_content["choreography_plan"] = [s for s in expanded_shots if s is not None]

                # Continuity Supervisor pass (narrative formats): one LLM read of the WHOLE directed screenplay
                # to smooth shot-to-shot hand-offs, dialogue call-and-response, and scene bridges so the film
                # plays as one continuous story instead of independently directed clips.
                _pf_cs = str(_sel_scene.get("production_format") or "").strip().lower()
                _is_narrative_cs = _pf_cs.startswith(("movie_", "webseries_", "story_")) or str(
                    _sel_scene.get("format_category") or ""
                ).strip().lower() == "storytelling"
                _cp_cs = meta_content["choreography_plan"]
                if _is_narrative_cs and len(_cp_cs) >= 2:
                    pipeline_steps[2]["summary"] = f"Continuity supervisor polishing {len(_cp_cs)} scenes into one seamless screenplay..."
                    _persist_steps()
                    try:
                        cs_payload = {
                            "title": scene_payload_title if (scene_payload_title := (meta_content.get("suggested_title") or "")) else "",
                            "language": _sel_scene.get("language") or "en",
                            "language_display": _lang_native_label,
                            **(
                                {"mandatory_native_script_rule": _native_script_directive}
                                if _native_script_directive
                                else {}
                            ),
                            "culture": _sel_scene.get("culture") or _sel_scene.get("country") or "",
                            "story_summary": _story_summary_sc,
                            "characters": [
                                {"name": str((c or {}).get("name") or ""), "role": str((c or {}).get("role") or "")}
                                for c in _bp_scene_chars
                                if isinstance(c, dict)
                            ],
                            "shots": [
                                {
                                    "shot": int(s_cs.get("shot") or (i_cs + 1)),
                                    "clip_duration_seconds": s_cs.get("clip_duration_seconds"),
                                    "image_prompt": str(s_cs.get("image_prompt") or "")[:700],
                                    "video_prompt": str(s_cs.get("video_prompt") or "")[:1000],
                                    "dialogue_speaker": str(s_cs.get("dialogue_speaker") or ""),
                                    "dialogue_line": str(s_cs.get("dialogue_line") or ""),
                                }
                                for i_cs, s_cs in enumerate(_cp_cs)
                            ],
                        }
                        cs_res = provider_generate(
                            route.platform,
                            key,
                            route.model,
                            json.dumps(cs_payload, ensure_ascii=False),
                            result_model=ContinuityReview,
                            system=CONTINUITY_SUPERVISOR_SYSTEM,
                        )
                        cs_usage = cs_res.get("usage") or {}
                        p2_in += int(cs_usage.get("input_tokens") or 0)
                        p2_out += int(cs_usage.get("output_tokens") or 0)
                        cs_fixes = (cs_res.get("content") or {}).get("shots") or []
                        by_shot = {int(s_cs.get("shot") or (i_cs + 1)): s_cs for i_cs, s_cs in enumerate(_cp_cs)}
                        for fx in cs_fixes:
                            if not isinstance(fx, dict):
                                continue
                            tgt = by_shot.get(int(fx.get("shot") or 0))
                            if tgt is None:
                                continue
                            vp_fx = str(fx.get("video_prompt") or "").strip()
                            if len(vp_fx) >= 10:
                                tgt["video_prompt"] = vp_fx[:1000]
                            tgt["dialogue_speaker"] = str(fx.get("dialogue_speaker") or "").strip()[:80] or str(tgt.get("dialogue_speaker") or "")
                            if not (_is_comedy_run and str(tgt.get("dialogue_line") or "").strip()):
                                tgt["dialogue_line"] = str(fx.get("dialogue_line") or "").strip()[:260]
                            if _is_comedy_run and str(tgt.get("dialogue_line") or "").strip():
                                tgt["lip_sync"] = True
                        # Refresh standalone per-scene JSON files with Continuity Supervisor polish
                        try:
                            from musicstudio.storage import storage as _scene_store_cs

                            for i_cs, s_cs in enumerate(_cp_cs):
                                _sc_key_cs = f"workspaces/{row.workspace_id}/plans/{row.id}/scenes/scene-{i_cs + 1:02d}.json"
                                _scene_store_cs().put(_sc_key_cs, json.dumps(s_cs, ensure_ascii=False, indent=2).encode("utf-8"))
                        except Exception:
                            pass
                    except Exception:
                        pass  # keep the independently directed scenes if the supervisor pass fails
                row.checkpoint = {
                    **(row.checkpoint or {}),
                    "scene_file_keys": [k for k in scene_file_keys if k],
                }
                result = {
                    "content": meta_content,
                    "response_id": meta_res.get("response_id", ""),
                    "usage": {"input_tokens": p2_in, "output_tokens": p2_out},
                }
            else:
                result = provider_generate(
                    route.platform, key, route.model, prompt_to_send, result_model=GeneratedBrief, system=BRIEF_SYSTEM
                )
                if not authorized_job(db, job):
                    raise TerminalJobError("Authorization changed during brief generation; reconcile its usage")
                p2_in = int((result.get("usage") or {}).get("input_tokens") or 0)
                p2_out = int((result.get("usage") or {}).get("output_tokens") or 0)
            total_in = pass0_in_tokens + pass1_in_tokens + p2_in
            total_out = pass0_out_tokens + pass1_out_tokens + p2_out
            _p2_c = result.get("content") if isinstance(result.get("content"), dict) else {}
            pipeline_steps[2].update(
                {
                    "status": "completed",
                    "finished_at": _now_iso(),
                    "duration_seconds": round(_time_mod.monotonic() - _t0_p2, 1),
                    "input_tokens": p2_in,
                    "output_tokens": p2_out,
                    "summary": (
                        f"{_p2_c.get('suggested_title', '')} · "
                        f"{len(_p2_c.get('choreography_plan') or [])} shots · "
                        f"style={_p2_c.get('recommended_image_style', '')}"
                    ),
                    "output": {
                        "suggested_title": _p2_c.get("suggested_title"),
                        "chosen_story_theme": _p2_c.get("chosen_story_theme"),
                        "recommended_image_style": _p2_c.get("recommended_image_style"),
                        "music_brief": _p2_c.get("music_brief"),
                        "image_brief": _p2_c.get("image_brief"),
                        "protagonist_visual_bible": _p2_c.get("protagonist_visual_bible"),
                        "master_cinematic_vision": _p2_c.get("master_cinematic_vision"),
                        "shot_count": len(_p2_c.get("choreography_plan") or []),
                        "choreography_plan": _p2_c.get("choreography_plan") or [],
                    },
                }
            )
            actual = charge(total_in, total_out, row.provider)
            funds = budget(db, row.workspace_id)
            funds.reserved_microusd -= row.checkpoint["remaining"]
            funds.spent_microusd += actual
            row.actual_microusd = actual
            _bp_chars = (pass0_blueprint or {}).get("characters") if isinstance(pass0_blueprint, dict) else None
            _bp_assets = (pass0_blueprint or {}).get("iconic_assets") if isinstance(pass0_blueprint, dict) else None
            _bp_asset_profiles = (pass0_blueprint or {}).get("iconic_asset_profiles") if isinstance(pass0_blueprint, dict) else None
            row.checkpoint = {
                **row.checkpoint,
                "remaining": 0,
                "response_id": result.get("response_id", ""),
                "three_pass_blueprint_used": bool(pass0_blueprint),
                "two_pass_story_used": bool(pass1_story),
                "pipeline_steps": [dict(s) for s in pipeline_steps],
                **({"production_blueprint": pass0_blueprint} if pass0_blueprint else {}),
                **({"characters": _bp_chars} if isinstance(_bp_chars, list) and _bp_chars else {}),
                **({"iconic_assets": _bp_assets} if isinstance(_bp_assets, list) and _bp_assets else {}),
                **({"iconic_asset_profiles": _bp_asset_profiles} if isinstance(_bp_asset_profiles, list) and _bp_asset_profiles else {}),
            }
            gen_content = result["content"] or {}
            if pass1_story and isinstance(gen_content, dict):
                if len(str(gen_content.get("story_summary") or "").strip()) < 60:
                    gen_content["story_summary"] = str(pass1_story.get("story_summary") or "")
                if len(str(gen_content.get("chosen_story_theme") or "").strip()) < 5:
                    gen_content["chosen_story_theme"] = str(pass1_story.get("chosen_story_theme") or "")
                if len(str(gen_content.get("protagonist_visual_bible") or "").strip()) < 10:
                    gen_content["protagonist_visual_bible"] = str(pass1_story.get("protagonist_visual_bible") or "")
                if len(str(gen_content.get("master_cinematic_vision") or "").strip()) < 40 and pass1_story.get("master_cinematic_vision"):
                    gen_content["master_cinematic_vision"] = str(pass1_story.get("master_cinematic_vision") or "")
                if not str(gen_content.get("recommended_image_style") or "").strip() and pass1_story.get("recommended_image_style"):
                    gen_content["recommended_image_style"] = str(pass1_story.get("recommended_image_style"))
                if pass1_story.get("character_likeness_type"):
                    gen_content["character_likeness_type"] = str(pass1_story.get("character_likeness_type"))
            row.generated = _strip_null_bytes(gen_content)
            if result["content"]:
                # Never mutate row.selection (immutable after approval per studio_creative_plan_lock trigger);
                # pass resolved auto image_style / auto duration into effective() and checkpoint instead!
                eff_sel = dict(row.selection or {})
                resolved_cp = dict(row.checkpoint or {})
                if str(eff_sel.get("image_style") or "") == "auto":
                    _rec_st = str(gen_content.get("recommended_image_style") or "realistic_grandeur").strip()
                    if _rec_st not in {"realistic_grandeur", "mythological_vfx", "realistic", "digital_art", "oil_painting", "3d", "anime", "watercolor"}:
                        _rec_st = "realistic_grandeur"
                    eff_sel["image_style"] = _rec_st
                    resolved_cp["resolved_image_style"] = _rec_st
                if pass1_story:
                    _rec_dur = int(pass1_story.get("recommended_duration_seconds") or 0)
                    _user_dur = int(eff_sel.get("target_duration_seconds") or 180)
                    _pf_cur = str(eff_sel.get("production_format") or "")
                    _is_narrative_fmt = (
                        _pf_cur in {"spiritual_storytelling", "spiritual_miracles"}
                        or _pf_cur.startswith(("story_", "movie_", "webseries_", "doc_"))
                    )
                    if str(eff_sel.get("duration_mode") or "") == "auto" and 30 <= _rec_dur <= 600:
                        if str(eff_sel.get("delivery_format") or "long").strip().lower() == "short":
                            _rec_dur = min(58, max(25, _rec_dur))
                        eff_sel["target_duration_seconds"] = _rec_dur
                        resolved_cp["resolved_duration_seconds"] = _rec_dur
                row.generated = _strip_null_bytes(row.generated)
                row.checkpoint = _strip_null_bytes(resolved_cp)
                row.effective = _strip_null_bytes(effective(eff_sel, row.generated))
                suggested = str(row.effective.get("suggested_title") or "").strip()
                if not str(row.selection.get("title") or "").strip() and suggested and row.song_id:
                    linked_song = db.get(Song, row.song_id)
                    if linked_song and linked_song.workspace_id == row.workspace_id:
                        linked_song.title = suggested[:160]
                        linked_song.music_brief = str(row.effective.get("music_brief") or "")[:600]
                row.status = "ready"
                row.error = None
            else:
                row.status = "failed"
                row.error = result.get("error") or "Brief did not match the requested structure"
            db.commit()
            return {"creative_plan_id": str(row.id), "status": row.status}
        except Exception as e:
            import httpx

            db.rollback()
            row = db.scalar(select(CreativePlan).where(CreativePlan.id == identifier).with_for_update())
            if isinstance(e, TerminalJobError):
                message = str(e)
            elif isinstance(e, httpx.HTTPStatusError):
                detail = ""
                try:
                    body = e.response.json()
                    err = body.get("error")
                    if isinstance(err, dict):
                        detail = err.get("message") or err.get("code") or ""
                    elif isinstance(err, str):
                        detail = err
                except Exception:
                    detail = e.response.text[:200]
                message = f"Provider rejected brief request (HTTP {e.response.status_code})" + (f": {detail}" if detail else "")
            else:
                message = f"Brief generation failed: {e}"
            remaining = int((row.checkpoint or {}).get("remaining") or 0)
            if remaining > 0:
                funds = budget(db, row.workspace_id)
                funds.reserved_microusd = max(0, funds.reserved_microusd - remaining)
            row.actual_microusd = 0
            cp_fail = dict(row.checkpoint or {})
            ps_fail = cp_fail.get("pipeline_steps")
            if isinstance(ps_fail, list):
                for _st_f in ps_fail:
                    if isinstance(_st_f, dict) and _st_f.get("status") == "running":
                        _st_f["status"] = "failed"
                        _st_f["error"] = message[:400]
                cp_fail["pipeline_steps"] = ps_fail
            row.checkpoint = _strip_null_bytes({**cp_fail, "remaining": 0, "auto_reconciled": True})
            row.status = "failed"
            row.error = message[:800]
            db.commit()
            raise TerminalJobError(message) from None


@router.get("/lyrics/{document_id}/creative-context")
def lyrics_context(document_id: uuid.UUID, db: DB, access: Tenant):
    scoped(db, LyricsDocument, document_id, access)
    row = db.scalar(
        select(CreativePlan)
        .where(
            CreativePlan.lyrics_document_id == document_id, CreativePlan.workspace_id == access.workspace_id
        )
        .order_by(CreativePlan.created_at.desc())
    )
    return {"plan": view(row) if row else None}
