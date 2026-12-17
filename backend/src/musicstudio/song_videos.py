"""One approval generates a song's artwork and a full-length still/slideshow video."""

import json
import re
from datetime import UTC, datetime
import uuid
from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Literal

from azure.core.exceptions import ResourceNotFoundError
from fastapi import APIRouter, Header, HTTPException, Query
from pydantic import Field
from sqlalchemy import select

from musicstudio.language_catalog import LANGUAGE_NAMES
from musicstudio.media import file_response, new_job
from musicstudio.models import (
    Asset,
    AudioAnalysis,
    CreativePlan,
    Job,
    LyricsVersion,
    Performer,
    Production,
    Song,
    SongVersion,
    SongVideo,
    SongVideoClip,
    SongVideoImage,
    StudioImage,
)
from musicstudio.music import Input, Reconcile, budget, view
from musicstudio.production import audit, scoped
from musicstudio.providers import media_configuration
from musicstudio.scene_options import SceneOptions, cast_snapshot, scene_timeline
from musicstudio.studio_images import (
    FEMALE_ROMANTIC_LOOKS,
    GOLDEN_BACKLIT_LIGHTING,
    MALE_ROMANTIC_LOOKS,
    NEUTRAL_ROMANTIC_LOOKS,
)
from musicstudio.security import ADMIN_ROLES, DB, Tenant
from musicstudio.song_video_vfx import VFXOptions, resolve_vfx
from musicstudio.storage import checksum
from musicstudio.style_direction import resolve_visual_direction

router = APIRouter(prefix="/api/v1")


class SongVideoInput(SceneOptions):
    song_version_id: uuid.UUID
    image_count: int = Field(default=1, ge=1, le=180)
    image_style: Literal[
        "auto", "realistic", "realistic_grandeur", "mythological_vfx", "animated", "anime", "3d", "watercolor", "oil_painting", "digital_art", "custom"
    ] = "realistic"
    theme: str = Field(default="", max_length=300)
    subject: str = Field(default="", max_length=300)
    world: str = Field(default="realistic", max_length=100)
    visual_grandeur: Literal["intimate", "cinematic", "grand", "epic"] = "epic"
    lighting_style: str = Field(default="auto", max_length=60)
    brief_override: str = Field(default="", max_length=6000)
    style_notes: str = Field(default="", max_length=1500)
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
    similar_to: str = Field(default="", max_length=500)
    similar_visual_style: str = Field(default="", max_length=1500)
    deity_name: str = Field(default="", max_length=400)
    mantra_text: str = Field(default="", max_length=600)
    spiritual_image_engine: Literal["z_image", "gemini", "imagen4", "openai", "flux_ultra"] = "gemini"
    spiritual_visual_mode: Literal["multi_scene", "single_image_motion", "single_image_360", "single_image_3d_orbit", "single_image_local_vfx"] = "multi_scene"
    deity_reference_asset_id: uuid.UUID | None = None
    culture: str = Field(default="", max_length=100)
    production_format: str = Field(default="", max_length=60)
    concert_edit_mode: Literal["standard", "multicam_broadcast"] = "standard"
    genre: str = Field(default="", max_length=300)
    dance_style: str = Field(default="auto", max_length=200)
    enable_lip_sync: bool = True
    dialogue_audio_mode: Literal["native_omni", "locked_tts_lipsync"] = "native_omni"
    aesthetics: str = Field(
        default="Elegant, artistic, beautiful, bright, cinematic and refined", max_length=1500
    )
    instructions: str = Field(default="", max_length=6000)
    resolution: Literal["1080p", "4k"] = "4k"
    studio_image_id: uuid.UUID | None = None
    studio_image_ids: list[uuid.UUID] = Field(default_factory=list, max_length=12)
    title_overlay_text: str = Field(default="", max_length=200)
    title_overlay_subtitle: str = Field(default="", max_length=200)
    title_overlay_position: Literal[
        "bottom_right", "bottom_left", "bottom_center", "top_right", "top_left"
    ] = "bottom_right"
    title_overlay_style: Literal["clean_modern", "cinematic_gold", "soft_glow"] = "clean_modern"


class SongVideoApproval(Input):
    acknowledge_paid_operation: Literal[True]
    acknowledge_external_transfer: Literal[True]
    rights_reviewed: Literal[True]


@router.post("/songs/{song_id}/videos", status_code=201)
def propose(
    song_id: uuid.UUID,
    data: SongVideoInput,
    db: DB,
    access: Tenant,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=100)],
):
    access.require()
    song = scoped(db, Song, song_id, access, True)
    creative = db.scalar(
        select(CreativePlan)
        .where(CreativePlan.song_id == song.id, CreativePlan.workspace_id == access.workspace_id)
        .order_by(CreativePlan.created_at.desc())
    )
    if creative:
        defaults = {
            key: creative.selection[key]
            for key in [
                "theme",
                "custom_theme",
                "subject",
                "world",
                "mood",
                "dance_style",
                "culture",
                "image_count",
                "image_style",
                "visual_grandeur",
                "vfx_preset",
                "vfx_intensity",
                "camera_motion",
                "image_transition",
                "resolution",
                "studio_image_id",
                "studio_image_ids",
                "title_overlay_text",
                "title_overlay_subtitle",
                "title_overlay_position",
                "title_overlay_style",
                *SceneOptions.model_fields,
            ]
            if key in creative.selection
        }
        data = SongVideoInput.model_validate({**defaults, **data.model_dump(mode="json", exclude_unset=True)})
        if not data.brief_override.strip():
            data = data.model_copy(update={"brief_override": creative.effective["image_brief"]})
    version = scoped(db, SongVersion, data.song_version_id, access)
    if (
        version.song_id != song.id
        or version.status != "approved"
        or version.role != "master"
        or not version.asset_id
    ):
        raise HTTPException(409, "Choose an approved master audio version of this song")
    analysis = db.scalar(
        select(AudioAnalysis)
        .where(AudioAnalysis.song_version_id == version.id)
        .order_by(AudioAnalysis.revision.desc())
    )
    if not analysis or not 0.1 <= analysis.report.get("duration_seconds", 0) <= 900:
        raise HTTPException(409, "Approved audio needs a valid duration analysis")
    if creative and creative.production_id:
        project = scoped(db, Production, creative.production_id, access, True)
        if not project.song_version_id:
            project.song_version_id = version.id
    duration = analysis.report["duration_seconds"]
    max_still_scenes = 120 if data.production_format == "concert" else 12
    if data.video_type != "motion_cinematic" and data.image_count > max_still_scenes:
        raise HTTPException(422, f"Still and visualizer videos support up to {max_still_scenes} scenes")
    timeline = scene_timeline(duration, data)
    choreo_plan = (creative.effective.get("choreography_plan") or []) if creative and isinstance(creative.effective, dict) else []
    # Multi-Cam Broadcast Concerts use a Fixed Master Camera Pool (7-8 for <=1m, 10 for 1-3m, 12 for >3m)
    # stored in `creative.checkpoint["concert_instrument_timeline"]` — NEVER inflate to duration/5s (e.g. 36)!
    _ci_tl_sv = (
        (creative.checkpoint or {}).get("concert_instrument_timeline")
        if (creative and isinstance(creative.checkpoint, dict))
        else None
    )
    if (
        data.production_format == "concert"
        and isinstance(_ci_tl_sv, list)
        and len(_ci_tl_sv) >= 4
        and any(isinstance(x, dict) and x.get("camera_type") for x in _ci_tl_sv)
    ):
        while len(timeline) < len(_ci_tl_sv):
            timeline.append(dict(timeline[-1]) if timeline else {"index": len(timeline), "duration_seconds": 8.0})
        timeline = timeline[: len(_ci_tl_sv)]
        if not choreo_plan:
            choreo_plan = _ci_tl_sv
    if (
        choreo_plan
        and data.video_type == "motion_cinematic"
        and len(choreo_plan) < len(timeline)
        and (
            data.production_format in {
                "spiritual_storyboard",
                "spiritual_storytelling",
                "spiritual_places_by_religion",
                "spiritual_places_by_country",
                "spiritual_miracles",
            }
            or (data.production_format or "").startswith(("doc_", "story_", "movie_", "webseries_", "tour_", "relax_", "retreat_"))
            or data.theme in {"spiritual_devotional", "spiritual_mantra"}
            or bool((data.deity_name or "").strip())
            or (data.production_format or "").startswith("spiritual_")
            or data.spiritual_visual_mode in {"single_image_motion", "single_image_3d_orbit", "single_image_local_vfx"}
            or data.image_count <= len(choreo_plan)
        )
    ):
        timeline = timeline[: len(choreo_plan)]
    if choreo_plan:
        for idx_t, shot_t in enumerate(timeline):
            plan_item = choreo_plan[idx_t % len(choreo_plan)]
            if isinstance(plan_item, dict):
                _is_spiritual_shot = (
                    data.theme in {"spiritual_devotional", "spiritual_mantra"}
                    or data.mood == "devotional"
                    or bool((data.deity_name or "").strip())
                )
                _raw_vm = (plan_item.get("video_model") or plan_item.get("fal_model") or "").strip()
                if data.spiritual_visual_mode == "single_image_local_vfx":
                    _raw_vm = "local-perspective-drone"
                elif data.spiritual_visual_mode == "single_image_3d_orbit":
                    _raw_vm = "fal-ai/kling-video/v2.5-turbo/pro/image-to-video"
                elif _raw_vm == "local-perspective-drone":
                    # Honor Balanced Smart Director's $0 local 3D perspective drone choice!
                    _raw_vm = "local-perspective-drone"
                elif _is_spiritual_shot and data.image_style in {"realistic_grandeur", "mythological_vfx"}:
                    _raw_vm = "fal-ai/kling-video/v2.5-turbo/pro/image-to-video"
                elif _is_spiritual_shot and not _raw_vm:
                    _raw_vm = "fal-ai/kling-video/v2.1/standard/image-to-video"
                shot_t["fal_model"] = _raw_vm
                shot_t["image_model"] = plan_item.get("image_model") or ""
                shot_t["llm_image_prompt"] = plan_item.get("image_prompt") or ""
                shot_t["choreography"] = plan_item.get("choreography") or ""
                shot_t["shot_type"] = plan_item.get("shot_type") or ""
                shot_t["shot_scale"] = str(plan_item.get("shot_scale") or "").strip().lower()
                shot_t["pacing_zone"] = str(plan_item.get("pacing_zone") or "").strip().lower()
                shot_t["sfx_cue"] = str(plan_item.get("sfx_cue") or "none").strip().lower()
                shot_t["vfx_elements"] = str(plan_item.get("vfx_elements") or "").strip()[:280]
                shot_t["chapter_label"] = str(plan_item.get("chapter_label") or "").strip()[:90]
                shot_t["lip_sync"] = bool(plan_item.get("lip_sync", False)) if data.enable_lip_sync else False
                shot_t["singer"] = str(plan_item.get("singer") or "none") if data.enable_lip_sync else "none"
                shot_t["camera_movements"] = list(plan_item.get("camera_movements") or [])
                pm = str(plan_item.get("playback_mode") or "").strip().lower()
                if pm in {"normal", "pingpong", "slowmo", "reverse"}:
                    shot_t["playback_mode"] = pm
                rfs = plan_item.get("reverse_from_shot")
                if isinstance(rfs, int) and 1 <= rfs <= len(timeline):
                    shot_t["reverse_from_shot"] = rfs
                cds = plan_item.get("clip_duration_seconds")
                if isinstance(cds, (int, float)) and 3 <= int(round(cds)) <= 15:
                    shot_t["clip_duration_seconds"] = int(round(cds))
                    shot_t["duration_seconds"] = float(int(round(cds)))
                shot_t["chain_to_next"] = bool(plan_item.get("chain_to_next"))
                sr = str(plan_item.get("speed_ramp") or "none").strip().lower()
                shot_t["speed_ramp"] = sr if sr in {"none", "impact_slowmo"} else "none"
                shot_t["foley_audio_prompt"] = str(plan_item.get("foley_audio_prompt") or "").strip()[:220]
                shot_t["fact_callout"] = str(plan_item.get("fact_callout") or "").strip()[:160]
                shot_t["dialogue_speaker"] = str(plan_item.get("dialogue_speaker") or "").strip()[:80]
                shot_t["dialogue_line"] = str(plan_item.get("dialogue_line") or "").strip()[:260]
                hlf = plan_item.get("hold_last_frame_seconds")
                if isinstance(hlf, (int, float)) and 0 <= hlf <= 20:
                    shot_t["hold_last_frame_seconds"] = int(round(hlf))
                vp = (plan_item.get("video_prompt") or shot_t["choreography"] or "").strip()
                vfx_el = shot_t.get("vfx_elements") or ""
                if vp:
                    vfx_motion_note = f" Dynamic cinema VFX in living motion: {vfx_el}." if vfx_el else ""
                    _is_doc_or_story = (
                        (getattr(data, "format_category", None) or "") in {"documentary", "storytelling", "movies", "webseries", "tours"}
                        or (data.production_format or "").startswith(("doc_", "story_", "movie_", "webseries_", "tour_"))
                        or (data.production_format or "") in {"spiritual_storytelling", "spiritual_places_by_religion", "spiritual_places_by_country", "spiritual_miracles"}
                    )
                    if _is_doc_or_story:
                        shot_t["motion_prompt"] = (
                            f"{vp}{vfx_motion_note} Natural 1x real-time speed (NOT slow motion), authentic everyday human gait, "
                            "hands, posture, and realistic physical motion, consistent faces and wardrobe, no extra people, "
                            "no unintended jump cuts inside this shot."
                        )
                    else:
                        shot_t["motion_prompt"] = (
                            f"{vp}{vfx_motion_note} Natural 1x real-time cinematic movement matching the scene's energy and aesthetic, "
                            "realistic human posture and consistent faces/wardrobe, no extra people, no cuts inside this shot. "
                            "Original song audio is added separately."
                        )
    data = data.model_copy(update={"image_count": len(timeline)})
    if duration * 24 < data.image_count:
        raise HTTPException(422, "Each image needs at least one video frame; reduce the image count")
    key = checksum((str(access.workspace_id) + ":song-video:" + idempotency_key).encode())
    existing = db.scalar(select(SongVideo).where(SongVideo.idempotency_key == key))
    if existing:
        if existing.song_id != song.id or existing.payload["options"] != data.model_dump(mode="json"):
            raise HTTPException(409, "Idempotency key used for different options")
        return details(db, existing)
    selected_lib_ids = list(dict.fromkeys(data.studio_image_ids or ([data.studio_image_id] if data.studio_image_id else [])))
    saved_studio_images = []
    if selected_lib_ids:
        for lib_id in selected_lib_ids[:12]:
            s_img = scoped(db, StudioImage, lib_id, access)
            if s_img.status != "ready" or not s_img.asset_id:
                raise HTTPException(409, "Selected library image is not ready yet")
            saved_studio_images.append(s_img)
        data = data.model_copy(update={"image_count": len(saved_studio_images), "video_type": "still"})
        timeline = scene_timeline(duration, data)
    cast = cast_snapshot(db, data, access)
    image_role = "character_image" if cast else "image"
    if saved_studio_images:
        route = None
        provider = {"platform": "library", "model": "saved-image", "usd_per_generation": 0}
        fingerprint = "library-image"
    else:
        try:
            route, _, provider, fingerprint = media_configuration(image_role)
        except (ValueError, RuntimeError) as e:
            raise HTTPException(503, str(e)) from None
        if route.platform != "openai" and not (
            route.platform == "fal" and route.model in {"fal-ai/z-image/turbo", "fal-ai/flux-2/edit"}
        ):
            raise HTTPException(422, "Song artwork needs OpenAI text-to-image or fal-ai/z-image/turbo")
    artist = db.get(Performer, song.performer_id) if song.performer_id else None
    lyrics = (
        scoped(db, LyricsVersion, version.lyrics_version_id, access) if version.lyrics_version_id else None
    )
    identifier = uuid.uuid4()
    context = {
        "title": song.title,
        "language": song.language,
        "language_name": LANGUAGE_NAMES.get(song.language.split("-")[0].lower(), song.language),
        "culture": data.culture or (artist.culture if artist else ""),
        "region": artist.region if artist else "",
        "music_brief": song.music_brief,
        "lyrics_hook": lyrics.content.get("hook", "") if lyrics else "",
        "lyrics_production_brief": lyrics.content.get("production_brief", "") if lyrics else "",
        "protagonist_visual_bible": str((creative.effective or {}).get("protagonist_visual_bible") or "").strip() if creative and isinstance(creative.effective, dict) else "",
        "recommended_vfx_preset": str((creative.effective or {}).get("recommended_vfx_preset") or "").strip() if creative and isinstance(creative.effective, dict) else "",
        "series_parent_plan_id": str((creative.selection or {}).get("series_parent_plan_id") or "").strip() if creative and isinstance(creative.selection, dict) else "",
        "creative_plan_id": str(creative.id) if creative else "",
        **data.model_dump(mode="json"),
        "cast": cast,
    }
    context["culture"] = data.culture or (artist.culture if artist else "")
    effects = resolve_vfx(data.model_dump(), context)
    style_directions = {
        "realistic": "Photorealistic cinematic photography, natural textures, physically plausible lighting and detailed realistic environments.",
        "realistic_grandeur": "Authentic live-action 70mm IMAX film still photographed on ARRI Alexa 65 with Panavision anamorphic lens, subtle natural film grain, shallow optical depth of field, monumental real-world physical location and bright, crisp, story-derived natural cinema lighting (big-budget historical epic cinema look). Natural human skin texture, pores, authentic tactile handwoven fabrics and architecture, sweeping foreground-to-horizon depth, and clear spatial separation between every person. Pure live-action film photography only — no digital painting, no illustration, no airbrushed calendar art, no cartoon halo, no CGI render look.",
        "mythological_vfx": "Ultra-photorealistic Live-Action Epic Mythological Realism film still photographed on ARRI Alexa 65 70mm IMAX anamorphic lens — indistinguishable from a real live-action photograph captured in that exact ancient era. Lifelike human characters, anatomically accurate faces, natural skin pores, realistic hair and muscle tension, physically convincing creatures and supernatural phenomena, authentic era costumes and ornaments, colossal architectural and natural environments, realistic environmental physics, vivid story-derived volumetric lighting and atmospheric depth, seamless photorealistic VFX, 8K HDR cinema clarity. Divine yet believable, supernatural yet physically convincing, majestic yet emotionally authentic — strictly NO cartoon, NO illustration, NO 2D digital calendar art, NO plastic skin, NO artificial CGI or video game aesthetics.",
        "animated": "Animated-film and cartoon illustration aesthetic, expressive stylized forms and polished hand-drawn animation look; create a still frame, not moving animation.",
        "anime": "Anime illustration, expressive linework, detailed atmospheric backgrounds and cinematic cel shading; one still frame.",
        "3d": "Polished 3D-rendered artwork, sculpted forms, refined materials and cinematic lighting.",
        "watercolor": "Fine-art watercolor illustration, luminous pigment washes and delicate paper texture.",
        "oil_painting": (
            "Classical Indian devotional oil painting on canvas inspired by Raja Ravi Varma and traditional Tanjore gold-leaf sacred temple art, thick visible impasto oil brushstrokes, rich layered warm pigments, glowing ceremonial gold-leaf halo, museum-grade painted sacred masterpiece."
            if data.theme in {"spiritual_devotional", "spiritual_mantra"}
            else "Fine-art oil painting on canvas, visible expressive impasto brushstrokes, rich layered pigments and painterly light."
        ),
        "digital_art": (
            "Authentic reverent Indian devotional digital painting, luminous golden divine aura, rich refined temple colors, serene lifelike sacred face and eyes with dignified museum-grade devotional artistry."
            if data.theme in {"spiritual_devotional", "spiritual_mantra"}
            else "Stylized 2D cinematic digital art illustration, vivid painterly brushwork, rich illustrated concept-art color design and artistic atmosphere."
        ),
        "custom": "Follow the user style notes for the artwork medium and visual treatment.",
    }
    resolved_img_style = data.image_style
    if resolved_img_style == "auto":
        _rec = str((creative.effective or {}).get("recommended_image_style") or "").strip() if creative and isinstance(creative.effective, dict) else ""
        resolved_img_style = _rec if _rec in style_directions else "realistic_grandeur"
        data = data.model_copy(update={"image_style": resolved_img_style})
    context["image_style_direction"] = style_directions[resolved_img_style]
    context["grandeur_direction"] = {
        "intimate": "Restrained intimate beauty, expressive light and uncluttered composition.",
        "cinematic": "Cinematic depth, composed dramatic light and elegant storytelling.",
        "grand": "Grand, magnificent, audience-attractive artwork with majestic spacious settings, rich refined details, luminous elegant lighting and a strong readable focal point; no cramped crowds or visual clutter.",
        "epic": "Epic majestic scale, awe-inspiring environments, spectacular luminous depth and rich details, with a strong emotional focal point, spacious composition and no visual clutter.",
    }[data.visual_grandeur]
    context["creative_priority"] = (
        "The final user-reviewed brief_override takes priority over automatic creative defaults and suggested aesthetic choices; preserve technical output and rights constraints."
    )
    vis_dir = resolve_visual_direction(
        production_format=data.production_format,
        dance_style=data.dance_style,
        genre=data.genre,
        mood=data.mood,
        theme=data.theme,
        culture=context.get("culture", ""),
        custom_theme=data.custom_theme,
        lighting_style=data.lighting_style,
        seed=str(identifier),
        deity_name=data.deity_name,
    )
    single_lora = cast[0] if len(cast) == 1 and cast[0].get("lora_url") else None
    prompts = []
    for i in range(data.image_count):
        shot = timeline[i]
        loc = shot.get("location") or {}
        loc_parts = [
            x.strip()
            for x in [loc.get("background", ""), loc.get("city", ""), loc.get("region", ""), loc.get("country", "")]
            if x and x.strip()
        ]
        loc_str = (
            vis_dir["environment"]
            if (not loc_parts or (len(loc_parts) == 1 and loc_parts[0].lower() == "scenic landscape")) and vis_dir["category"] != "romantic_outdoor"
            else (", ".join(loc_parts) if loc_parts else vis_dir["environment"])
        )
        loc_details = (loc.get("details") or "").strip()
        _scale_map = {
            "extreme_wide": "Extreme wide IMAX epic establishing shot",
            "wide": "Wide cinematic master shot",
            "medium": "Medium dramatic character shot",
            "close_up": "Tight emotional cinematic close-up",
            "extreme_close_up": "Extreme close-up expressive detail shot",
        }
        _sc_label = _scale_map.get(str(shot.get("shot_scale") or "").strip().lower(), "")
        camera_dir = f"{_sc_label}, {shot.get('camera') or 'cinematic framing'}" if _sc_label else (shot.get("camera") or "Cinematic medium-wide framing")

        shot_llm_img = (shot.get("llm_image_prompt") or "").strip()[:1200]
        # Cast clause: honor user custom wardrobe, or let LLM's scene-harmonized colorful wardrobe lead without conflicting hardcoded colors
        cast_clause = ""
        if cast:
            positions = ["on the left", "on the right"]
            c_parts = []
            for idx_c, c in enumerate(cast):
                person = "man" if c.get("gender") == "male" else "woman" if c.get("gender") == "female" else "person"
                age = c.get("age") or (27 if person == "man" else 25)
                cult = f"{c.get('culture').strip()} " if c.get("culture") else ""
                custom_wardrobe = (c.get("wardrobe") or "").strip()
                loc_count = max(1, len(data.scene_locations))
                song_color_offset = song.id.int % len(FEMALE_ROMANTIC_LOOKS)
                look_idx = song_color_offset if loc_count == 1 else (song_color_offset + (i % loc_count))
                if custom_wardrobe and "Keep the same scene-appropriate wardrobe" not in custom_wardrobe:
                    look = custom_wardrobe
                elif shot_llm_img:
                    look = (
                        "wearing vibrant, elegant, color-harmonized attire tailored to the scene, culture, and lighting, styled attractively with cute hair accessories (floral/pearl pin or clip), delicate necklace, earrings, dainty hand bangles/bracelet, and delicate anklets when visible"
                        if person == "woman"
                        else (
                            "wearing clean, sharply tailored vibrant menswear (crisp fitted shirt, jacket, or clean mandarin-collar kurta with tailored trousers and clean unadorned shoulders, strictly masculine attire)"
                            if person == "man"
                            else "wearing vibrant, elegant, color-harmonized attire tailored to the scene, culture, and lighting"
                        )
                    )
                elif person == "woman":
                    look = vis_dir["female_wardrobe"] or FEMALE_ROMANTIC_LOOKS[look_idx % len(FEMALE_ROMANTIC_LOOKS)]
                elif person == "man":
                    look = vis_dir["male_wardrobe"] or MALE_ROMANTIC_LOOKS[look_idx % len(MALE_ROMANTIC_LOOKS)]
                else:
                    look = vis_dir["neutral_wardrobe"] or NEUTRAL_ROMANTIC_LOOKS[look_idx % len(NEUTRAL_ROMANTIC_LOOKS)]
                pos = f" {positions[idx_c]}" if len(cast) > 1 and idx_c < len(positions) else ""
                if single_lora and idx_c == 0:
                    c_parts.append(f"{single_lora['trigger_word']}, a charming slim {age}-year-old {cult}{person} ({look})")
                elif c.get("reference_input_numbers"):
                    ref_num = c["reference_input_numbers"][0]
                    c_parts.append(
                        f"the {age}-year-old {cult}{person} from reference image {ref_num}{pos}, {look}"
                    )
                else:
                    c_parts.append(f"a charming slim {age}-year-old {cult}{person}{pos}, {look}")
            if len(cast) >= 2:
                cast_clause = (
                    f"Featuring two people clearly visible together: {' and '.join(c_parts)}, "
                    f"faithfully preserving both faces and likenesses from the reference images. "
                )
            elif single_lora:
                cast_clause = f"Featuring {c_parts[0]}, clearly visible in frame. "
            else:
                cast_clause = (
                    f"Featuring {c_parts[0]}, faithfully preserving the exact face and likeness from the reference image. "
                )

        lighting = vis_dir["lighting"]
        theme_note = " ".join(
            x.strip()
            for x in [data.custom_theme, data.theme.replace("_", " "), data.subject, data.mood.replace("_", " ") if data.mood != "auto" else ""]
            if x and x.strip()
        )
        culture_note = f" Authentic {context['culture']} cultural aesthetics and palette." if context.get("culture") else ""
        brief_note = f" {data.brief_override.strip()[:400]}" if data.brief_override.strip() else ""
        extra_note = f" {data.instructions.strip()[:300]}" if data.instructions.strip() else ""
        _sim_vis = (data.similar_visual_style or "").strip()
        if not _sim_vis and (data.similar_to or "").strip():
            _sim_raw = data.similar_to.strip()
            if any(tok in _sim_raw.lower() for tok in ("tandava", "thandava", "stotram")):
                if data.image_style == "mythological_vfx":
                    _sim_vis = (
                        "IMAX 70mm Indian epic blockbuster live-action VFX cinematography — deep storm-slate blue skies clashing against blazing molten-gold sunlight and volumetric god-rays, "
                        "photorealistic natural human skin and authentic humble/sacred fabrics matching the deity's true context, glowing embers, and sweeping theatrical scale"
                    )
                elif data.image_style == "realistic_grandeur":
                    _sim_vis = (
                        "epic big-budget live-action historical cinema grandeur — massive real weathered sandstone temple and natural mountain/courtyard depth, "
                        "real blazing fire pits and glowing embers, real dramatic volumetric shafts of warm firelight and natural twilight mist, "
                        "moody cinema film color grading, real 70mm optical lens depth of field, zero painted halo and zero CGI"
                    )
                else:
                    _sim_vis = (
                        "epic 3D cosmic sacred grandeur inspired by classical Tandava visuals — towering spacious 3D architectural and celestial depth, "
                        "dramatic volumetric golden-amber and deep indigo lighting, glowing sacred firelight, swirling embers, radiant divine halo, and awe-inspiring atmospheric scale"
                    )
            elif not _sim_raw.lower().startswith(("http://", "https://")):
                _sim_vis = f"visual grandeur, lighting, color palette, and 3D environmental atmosphere inspired by {_sim_raw[:160]}"
        similar_visual_note = f" Reference visual grandeur & 3D environment direction: {_sim_vis[:420]}." if _sim_vis else ""
        detail_note = f" {loc_details}." if loc_details else ""

        shot_action_pose = ""
        is_locked_env_mode = data.spiritual_visual_mode in {
            "single_image_360",
            "single_image_3d_orbit",
            "single_image_motion",
            "single_image_local_vfx",
        }
        is_devotional = (
            data.theme in {"spiritual_devotional", "spiritual_mantra"}
            or data.mood == "devotional"
            or bool((data.deity_name or "").strip())
        )
        if is_devotional:
            deities = [d.strip() for d in (data.deity_name or "").split(",") if d.strip()]
            deity = deities[i % len(deities)] if deities else ""
            blessing_themes = [
                "in serene compassionate blessing form (raised blessing hand / Abhaya Mudra), welcoming devotees with radiant divine light",
                "representing PRITHVI (Sacred Earth Element): surrounded by natural sacred stone, blooming lotuses, lush sacred foliage, and fresh flower garlands, radiating grounding strength and abundance",
                "representing JALA (Sacred Water Element): framed beside shimmering sacred river ripples, tranquil glowing lotus-pond water reflections, and pure cascading mist, radiating serene healing peace",
                "representing AGNI (Sacred Fire Element): illuminated by glowing sacred flames, flickering diyas, and warm radiant firelight dispelling all darkness and obstacles",
                "representing VAYU (Sacred Air & Wind Element): surrounded by graceful swirling incense smoke ribbons and luminous petals drifting gently on a divine breeze",
                "representing AKASHA (Sacred Space & Sky Element): framed beneath a vast serene luminous cosmic/celestial sky with sweeping sunbeams or starlight and an ethereal divine halo, radiating cosmic peace",
                "in a GRAND PANCHA BHOOTA UNION depicting ALL FIVE SACRED ELEMENTS TOGETHER in harmonious balance: sacred earth and blooming lotuses (Earth), shimmering sacred water reflections (Water), glowing fire lamps and sacred flame (Fire), swirling incense and drifting petals in the breeze (Air), and a vast luminous celestial/cosmic sky (Space/Sky)",
                "in radiant obstacle-removing blessing posture, dispelling shadows with warm divine radiance and tranquil grace",
                "in deeply peaceful spiritual protection posture, radiating inner calm, clarity, and sacred harmony",
                "in joyful abundant closing blessing form, bestowing health, prosperity, and eternal grace in luminous serenity",
            ]
            energy_clause = (
                f" Signature deity aesthetic & spiritual energy: {vis_dir['spiritual_energy']}."
                if vis_dir.get("spiritual_energy")
                else ""
            )
            is_storyboard_mode = (data.production_format or "") in {
                "spiritual_storyboard",
                "spiritual_storytelling",
                "spiritual_places_by_religion",
                "spiritual_places_by_country",
                "spiritual_miracles",
            }
            is_locked_env_mode = data.spiritual_visual_mode in {
                "single_image_360",
                "single_image_3d_orbit",
                "single_image_motion",
                "single_image_local_vfx",
            }
            sai_iconography = (
                (
                    " Depict Shri Shirdi Sai Baba with his authentic recognizable facial likeness: wrapped cloth headcloth (pheta) tied on the side (NOT a royal turban), short trimmed white beard, small forehead tilak, and OPEN deeply compassionate eyes — faithfully following the LLM Director's exact chosen action, posture, robe/shawl color palette, and setting for this specific scene (do NOT force a seated pose, fixed garland, or repeated courtyard!)."
                )
                if ("sai" in deity.lower() or "shirdi" in deity.lower())
                else (
                    " STRICT ISLAMIC REVERENCE RULE: NEVER depict any human figure, face, silhouette, or portrait of Prophet Muhammad (PBUH). Depict ONLY breathtaking symbolic sacred light (Nur), starlit desert skies, radiant crescent moon, lantern-lit serene courtyards, olive/date-palm oases, and peaceful nature."
                    if any(tok in deity.lower() for tok in ("muhammad", "mohammed", "mohammad", "prophet", "islam", "allah"))
                    else f" Depict {deity} with authentic respectful traditional facial likeness and OPEN warm eyes, faithfully following the LLM Director's exact chosen pose, wardrobe palette, and setting for this specific scene."
                )
            ) if deity else ""
            ref_lock = (
                " FAITHFULLY PRESERVE the EXACT face, eyes, expression, headcloth/crown, robe, and sacred likeness of the deity from the attached reference image — do NOT alter, age, or substitute the face."
                if data.deity_reference_asset_id
                else ""
            )
            is_mythological_vfx_style = data.image_style == "mythological_vfx"
            is_realistic_grandeur_style = data.image_style in {"realistic_grandeur", "mythological_vfx"}
            if shot_llm_img and not is_locked_env_mode:
                # 100% LLM-Directed Cinema across ALL image styles: trust the LLM Director's storyboard scene!
                # Never force hardcoded centered blessing poses or repeat the deity in every shot; only include deity
                # likeness guidance on shots where the LLM storyboard itself features the deity.
                _deity_tokens = [t.lower() for t in re.findall(r"[A-Za-z]+", deity or "") if len(t) >= 3 and t.lower() not in {"shri", "sri", "lord", "goddess", "saint", "baba"}]
                _shot_mentions_deity = bool(deity) and (
                    any(tok in shot_llm_img.lower() for tok in _deity_tokens)
                    or (deity.lower() in shot_llm_img.lower())
                )
                _likeness_note = f"{ref_lock}{sai_iconography}" if _shot_mentions_deity else ""
                if is_mythological_vfx_style:
                    shot_action_pose = (
                        f" Ultra-photorealistic Live-Action Epic Mythological Realism 70mm IMAX still following the director's exact storyboard scene.{_likeness_note} "
                        "Divine yet believable, supernatural yet physically convincing, majestic yet emotionally authentic — lifelike natural skin pores, "
                        "authentic era costumes/ornaments, monumental scale, vivid story-derived volumetric lighting and atmospheric depth, realistic environmental physics, "
                        "and seamless photorealistic VFX — strictly NO cartoon, NO illustration, NO plastic skin, NO video game aesthetics."
                    )
                elif is_realistic_grandeur_style:
                    shot_action_pose = (
                        f" Authentic 70mm IMAX live-action cinema still following the director's exact storyboard scene.{_likeness_note} "
                        "Natural photorealistic skin texture, authentic tactile garments and real-world architecture matching the story, "
                        "vivid natural story-derived lighting and sweeping anamorphic depth — pure live-action photography, zero digital painting or calendar art."
                    )
                else:
                    shot_action_pose = (
                        f" Grand, awe-inspiring devotional cinema frame following the director's exact storyboard scene.{_likeness_note} "
                        "Preserve authentic natural human proportions, dignified culturally authentic traditional attire appropriate for each character, and clear spatial separation between people."
                    )
            else:
                deity_clause = (
                    (
                        f" SACRED STORYBOARD SCENE featuring {deity}.{energy_clause}{ref_lock}{sai_iconography}"
                        if is_storyboard_mode and shot_llm_img
                        else (
                            f" Live-action cinema portrait featuring {deity} seated naturally in serene compassionate blessing posture (raised right hand in Abhaya Mudra) in a real physical location.{ref_lock}{sai_iconography}"
                            if is_realistic_grandeur_style
                            else (
                                f" Featuring {deity} prominently centered in serene compassionate blessing form (Abhaya Mudra), radiating gentle luminous divine grace in a strictly consistent sacred setting.{energy_clause}{ref_lock}{sai_iconography}"
                                if is_locked_env_mode
                                else f" Featuring {deity} prominently centered {blessing_themes[i % len(blessing_themes)]}.{energy_clause}{ref_lock}{sai_iconography}"
                            )
                        )
                    )
                    if deity
                    else f"{energy_clause}{ref_lock}"
                )
                ambient_env_line = (
                    "Physically real cinema lighting with a subtle, majestic golden-amber divine aura and natural backlit volumetric god-rays surrounding the saint, real flickering wood-fire embers, real curling incense smoke, and authentic stone/foliage textures — pure live-action 70mm cinema photography, never 2D digital illustration or calendar art."
                    if is_realistic_grandeur_style
                    else (
                        "Radiant divine aura, warm consistent ambient light rays, and gentle incense atmosphere matching the exact same locked environment (NEVER add water pools, rivers, bonfires, or new background elements)."
                        if is_locked_env_mode
                        else "Radiant divine aura, flowing natural elemental energy (light rays, sacred fire/diyas, mist, water, wind, or cosmic sky), and serene grace."
                    )
                )
                shot_action_pose = (
                    (
                        f" Authentic live-action 70mm cinema still.{deity_clause} "
                        if is_realistic_grandeur_style
                        else f" Majestic, dignified, awe-inspiring sacred devotional composition.{deity_clause} "
                    )
                    + "Preserve authentic, natural human body proportions, natural stature, shoulder width, and realistic anatomy — NEVER exaggerate body bulk or distort limbs. "
                    + "Dignified, culturally and scripture-authentic traditional attire appropriate for each specific character (full-length modest robes/kafni/silk sarees for saints and devotees, or authentic traditional iconography for ascetic deities and sadhus). "
                    + f"{ambient_env_line}"
                )
        elif data.video_type == "motion_cinematic":
            if shot.get("lip_sync"):
                shot_action_pose = (
                    " Medium close-up framing of the solo singer facing near the camera with expressive singing emotion and clear face."
                )
            elif (shot.get("fal_model") or "") != "local-perspective-drone":
                ds_clean = (data.dance_style or "").strip().lower()
                no_dance = not cast or ds_clean in {"none", "off", "no", "no dance"}
                if not no_dance:
                    ds_label = (
                        data.dance_style
                        if data.dance_style and data.dance_style != "auto"
                        else f"{context.get('culture') or 'cinematic'} movie-song walking and light dancing"
                    )
                    is_hook = "hook step" in ds_clean
                    shot_action_pose = (
                        f" Iconic high-energy viral HOOK STEP pose ({ds_label}): captured mid-beat in a bold, synchronized, instantly recognizable signature hook-step dance stance with dynamic stepped feet, sharp expressive arm/shoulder choreography, and joyful energy — never a stiff standing pose."
                        if is_hook
                        else (
                            f" Dynamic starting action pose ({ds_label}): captured mid-motion in an active dance step, "
                            "graceful walking stride, or joyful twirl with stepped feet, expressive arms, and softly flowing clothing/fabric — "
                            "never a stiff static standing pose."
                        )
                    )
        shot_vfx_el = str(shot.get("vfx_elements") or "").strip()
        vfx_scene_note = f" Bespoke cinema VFX: {shot_vfx_el}." if shot_vfx_el else ""
        llm_scene_note = (f" Scene direction: {shot_llm_img}" if shot_llm_img else "") + vfx_scene_note
        pose_prefix = (shot_action_pose.strip() + " ") if shot_action_pose else ""
        # When the LLM Director wrote a bespoke storyboard scene (shot_llm_img), let its invented setting lead
        # instead of prepending a hardcoded template environment (e.g. Dwarkamai neem courtyard)!
        set_in_clause = (
            f"Set in {loc_str}.{detail_note}"
            if not shot_llm_img
            else (f"{loc_details}. " if loc_details else "")
        )
        lighting_clause = f"Lighting: {lighting}. " if not shot_llm_img else ""
        if shot_llm_img and not is_locked_env_mode:
            # SCENE-FIRST CLEAN CINEMA PROMPTING (65-95 word theatrical discipline):
            # Keep the LLM Director's exact visual film frame front-and-center with a crisp,
            # strictly POSITIVE photographic lens tail — zero negative trigger words or VFX soup!
            concise_medium = (
                "Photographed on ARRI Alexa 65 70mm anamorphic lens, natural skin pores and authentic fabric texture, physically real directional light and atmospheric depth, sharp 4K film grain."
                if data.image_style in {"mythological_vfx", "realistic_grandeur"}
                else f"{context['image_style_direction'][:180]}"
            )
            _clean_vfx = f" {shot_vfx_el}." if (shot_vfx_el and shot_vfx_el.lower() not in shot_llm_img.lower()) else ""
            prompts.append(
                f"{shot_llm_img}{_clean_vfx} {concise_medium}"
            )
        else:
            prompts.append(
                f"{context['image_style_direction']} {camera_dir}. "
                f"{pose_prefix}"
                f"{cast_clause}"
                f"{set_in_clause}{llm_scene_note} "
                f"Atmosphere & theme: {theme_note or 'cinematic music video scene'}. "
                + (
                    f"{lighting_clause}Monumental IMAX 70mm blockbuster VFX color grade (vivid, bright, crystal-clear high-dynamic-range lighting derived from the scene's time of day and weather, rich natural color contrast, never muddy or dark gloom) with sweeping theatrical anamorphic lens depth — strictly NO 2D digital calendar art, NO cartoon style.{similar_visual_note}{culture_note}{brief_note}{extra_note} "
                    if data.image_style == "mythological_vfx"
                    else (
                        f"{lighting_clause}Authentic big-budget 70mm live-action cinema color grading, vivid natural lighting derived from the scene, natural film grain, and real optical lens bokeh — strictly NO digital painting, NO illustration, NO airbrushed calendar art, NO cartoon halo.{similar_visual_note}{culture_note}{brief_note}{extra_note} "
                        if data.image_style == "realistic_grandeur"
                        else f"{lighting_clause}Vibrant, colorful, harmonious palette with romantic beauty, refined elegance, and cinematic grandeur tailored to the song and environment.{similar_visual_note}{culture_note}{brief_note}{extra_note} "
                    )
                )
                + (
                    "Clean, hallucination-free natural human anatomy with exact realistic two-armed, two-legged proportions, natural shoulders, hips, and five-fingered hands, at most one natural wristwatch per person, "
                    if data.image_style in {"realistic", "realistic_grandeur", "mythological_vfx"}
                    else "Clean, graceful, well-proportioned illustrated anatomy with two natural arms and five-fingered hands, "
                )
                + f"spacious uncluttered composition, strictly no text, no letters, no words, no captions, no logos, no watermarks."
            )
    unit = (
        0
        if saved_studio_images
        else int(
            (
                Decimal(provider["usd_per_generation"])
                * 1000000
                * (
                    (2 + sum(len(c["reference_asset_ids"]) for c in cast))
                    if route.model == "fal-ai/flux-2/edit"
                    else (2 if route.platform == "fal" else 1)
                )
            ).to_integral_value(rounding=ROUND_CEILING)
        )
    )
    row = SongVideo(
        id=identifier,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        song_id=song.id,
        song_version_id=version.id,
        title=song.title,
        status="proposed",
        idempotency_key=key,
        provider=provider,
        fingerprint=fingerprint,
        male_identity_id=(
            uuid.UUID(next((c["identity_version_id"] for c in cast if c["role"] == "male_artist" and c.get("identity_version_id")), ""))
            if any(c["role"] == "male_artist" and c.get("identity_version_id") for c in cast)
            else None
        ),
        female_identity_id=(
            uuid.UUID(next((c["identity_version_id"] for c in cast if c["role"] == "female_artist" and c.get("identity_version_id")), ""))
            if any(c["role"] == "female_artist" and c.get("identity_version_id") for c in cast)
            else None
        ),
        payload={
            "vfx": effects,
            "options": data.model_dump(mode="json"),
            "context": context,
            "image_role": image_role,
            "timeline": timeline,
            "prompts": prompts,
            "duration_seconds": duration,
            "seconds_per_image": duration / data.image_count,
            "unit_estimate_microusd": unit,
            "cost_note": "Storyboard images only. Motion is quoted and approved separately after visual review. Local encoding has no provider charge. fal reserves two output megapixels plus one per FLUX reference. OpenAI uses its configured per-image reserve. Actual billing may differ.",
        },
        checkpoint={},
        estimate_microusd=unit * data.image_count,
    )
    db.add(row)
    db.flush()
    if saved_studio_images:
        row.checkpoint = {"local_only": True}
        for pos_idx, s_img in enumerate(saved_studio_images):
            db.add(
                SongVideoImage(
                    workspace_id=access.workspace_id,
                    song_video_id=row.id,
                    asset_id=s_img.asset_id,
                    position=pos_idx,
                )
            )
    db.commit()
    return details(db, row)


@router.post("/song-videos/{identifier}/effects", status_code=201)
def render_saved_effects(
    identifier: uuid.UUID,
    data: VFXOptions,
    db: DB,
    access: Tenant,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=100)],
):
    """Create a new rendition from saved artwork. No image provider is called."""
    access.require(ADMIN_ROLES)
    source = scoped(db, SongVideo, identifier, access, True)
    version = scoped(db, SongVersion, source.song_version_id, access)
    if version.status != "approved":
        raise HTTPException(409, "The song master must remain approved")
    pictures = list(
        db.scalars(
            select(SongVideoImage)
            .where(
                SongVideoImage.song_video_id == source.id,
                SongVideoImage.workspace_id == access.workspace_id,
            )
            .order_by(SongVideoImage.position)
        )
    )
    if source.status not in {"ready", "failed"} or len(pictures) != source.payload["options"]["image_count"]:
        raise HTTPException(409, "Wait until all artwork is saved and rendering has stopped")
    key = checksum((str(access.workspace_id) + ":song-video-effects:" + idempotency_key).encode())
    previous = db.scalar(select(SongVideo).where(SongVideo.idempotency_key == key))
    options = {**source.payload["options"], **data.model_dump()}
    if previous:
        if previous.payload["options"] != options or previous.payload.get("source_video_id") != str(
            source.id
        ):
            raise HTTPException(409, "Request key used for different VFX")
        return details(db, previous)
    row = SongVideo(
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        song_id=source.song_id,
        song_version_id=source.song_version_id,
        title=source.title,
        status="approved",
        idempotency_key=key,
        provider=source.provider,
        fingerprint=source.fingerprint,
        male_identity_id=source.male_identity_id,
        female_identity_id=source.female_identity_id,
        motion=source.motion,
        payload={
            **source.payload,
            "options": options,
            "vfx": resolve_vfx(options, source.payload.get("context", {})),
            "source_video_id": str(source.id),
            "unit_estimate_microusd": 0,
            "cost_note": "Reuses saved artwork and audio. Local rendering; no external model charge.",
        },
        checkpoint={"remaining": 0, "local_only": True},
        estimate_microusd=0,
        actual_microusd=0,
    )
    db.add(row)
    db.flush()
    for picture in pictures:
        db.add(
            SongVideoImage(
                workspace_id=access.workspace_id,
                song_video_id=row.id,
                asset_id=picture.asset_id,
                position=picture.position,
            )
        )
    source_clips = list(db.scalars(select(SongVideoClip).where(SongVideoClip.song_video_id == source.id)))
    if source.payload["options"].get("video_type", "still") != "still" and len(source_clips) != len(pictures):
        raise HTTPException(409, "Finish generating motion clips before applying local VFX")
    for clip in source_clips:
        db.add(
            SongVideoClip(
                workspace_id=access.workspace_id,
                song_video_id=row.id,
                asset_id=clip.asset_id,
                position=clip.position,
            )
        )
    queued = new_job(db, access, "song_video", {"song_video_id": str(row.id)}, row.id)
    queued.queue = "render"
    audit(db, access, "song_video.local_vfx_approved", row.id)
    db.commit()
    return details(db, row)


def details(db, row):
    return {
        **view(row),
        "motion": {k: v for k, v in row.motion.items() if k != "fingerprint"},
        "clips": [
            view(c)
            for c in db.scalars(
                select(SongVideoClip)
                .where(SongVideoClip.song_video_id == row.id)
                .order_by(SongVideoClip.position)
            )
        ],
        "images": [
            view(i)
            for i in db.scalars(
                select(SongVideoImage)
                .where(SongVideoImage.song_video_id == row.id)
                .order_by(SongVideoImage.position)
            )
        ],
    }


@router.get("/songs/{song_id}/videos")
def history(song_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Song, song_id, access)
    return [
        details(db, r)
        for r in db.scalars(
            select(SongVideo)
            .where(SongVideo.song_id == song_id, SongVideo.workspace_id == access.workspace_id)
            .order_by(SongVideo.created_at.desc())
            .offset(offset)
            .limit(12)
        )
    ]


@router.post("/song-videos/{identifier}/approve")
def approve(identifier: uuid.UUID, data: SongVideoApproval, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, SongVideo, identifier, access, True)
    if row.status != "proposed":
        return details(db, row)
    version = scoped(db, SongVersion, row.song_version_id, access)
    if version.status != "approved":
        raise HTTPException(409, "The song master must remain approved")
    if row.fingerprint != "library-image":
        try:
            _, _, _, fingerprint = media_configuration(row.payload.get("image_role", "image"))
        except (ValueError, RuntimeError) as e:
            raise HTTPException(503, str(e)) from None
        if fingerprint != row.fingerprint:
            raise HTTPException(409, "Image provider changed; propose a new video")
    funds = budget(db, access.workspace_id)
    if funds.spent_microusd + funds.reserved_microusd + row.estimate_microusd > funds.limit_microusd:
        raise HTTPException(409, "Insufficient workspace budget")
    funds.reserved_microusd += row.estimate_microusd
    row.status = "approved"
    row.checkpoint = {**(row.checkpoint or {}), "remaining": row.estimate_microusd, "approval": data.model_dump()}
    queued = new_job(db, access, "song_video", {"song_video_id": str(row.id)}, row.id)
    queued.queue = "render"
    audit(db, access, "song_video.approved", row.id)
    db.commit()
    return details(db, row)


def stop(db, row, message):
    if not row or row.status not in {"approved", "generating", "rendering"}:
        return
    if row.checkpoint.get("sent"):
        row.status = "needs_reconciliation"
    else:
        funds = budget(db, row.workspace_id)
        funds.reserved_microusd -= row.checkpoint.get("remaining", 0)
        row.checkpoint = {**row.checkpoint, "remaining": 0}
        row.status = "failed"
    row.error = message


@router.post("/song-videos/{identifier}/resume")
def resume(identifier: uuid.UUID, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, SongVideo, identifier, access, True)
    job = scoped(db, Job, identifier, access, True)
    if job.status == "running" or row.status not in {"failed", "needs_reconciliation"}:
        raise HTTPException(409, "Only a stopped video may resume")
    images = list(db.scalars(select(SongVideoImage).where(SongVideoImage.song_video_id == row.id)))
    complete = len(images) == row.payload["options"]["image_count"]
    if row.motion.get("approved"):
        clips = list(db.scalars(select(SongVideoClip).where(SongVideoClip.song_video_id == row.id)))
        known_requests = any(t.get("request_id") for t in row.checkpoint.get("motion_tasks", {}).values())
        if len(clips) < len(images) and not row.checkpoint.get("fal_task") and not known_requests:
            from musicstudio.storage import storage

            try:
                missing = next(i for i in range(len(images)) if i not in {c.position for c in clips})
                storage().get(f"workspaces/{row.workspace_id}/song-videos/{row.id}/motion-{missing}.mp4")
            except (FileNotFoundError, ResourceNotFoundError):
                raise HTTPException(
                    409,
                    "No saved motion output or known queued task; reconcile uncertain billing before a new plan",
                ) from None
    saved = False
    if not complete:
        from musicstudio.storage import storage

        try:
            storage().get(f"workspaces/{row.workspace_id}/song-videos/{row.id}/image-{len(images)}.png")
            saved = True
        except (FileNotFoundError, ResourceNotFoundError):
            pass
    if not complete and not saved and not row.checkpoint.get("fal_task"):
        raise HTTPException(
            409, "No known queued image task to resume; reconcile uncertain billing before making a new plan"
        )
    row.status = "rendering" if complete else "generating"
    row.error = None
    job.created_by_user_id = access.user_id
    job.status = "queued"
    job.attempts = 0
    job.lease_until = None
    db.commit()
    return details(db, row)


@router.post("/song-videos/{identifier}/reconcile")
def reconcile(identifier: uuid.UUID, data: Reconcile, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, SongVideo, identifier, access, True)
    job = scoped(db, Job, identifier, access, True)
    if row.status not in {"needs_reconciliation", "ready", "failed"} or job.status == "running":
        raise HTTPException(409, "Stop the job before reconciling")
    images = list(db.scalars(select(SongVideoImage).where(SongVideoImage.song_video_id == row.id)))
    prior = (
        row.actual_microusd
        if row.actual_microusd is not None
        else len(images) * row.payload["unit_estimate_microusd"] + row.checkpoint.get("motion_spent", 0)
    )
    funds = budget(db, row.workspace_id)
    funds.spent_microusd += data.actual_microusd - prior
    funds.reserved_microusd -= row.checkpoint.get("remaining", 0)
    row.actual_microusd = data.actual_microusd
    row.checkpoint = {**row.checkpoint, "remaining": 0, "billing_evidence": data.evidence}
    if row.status == "needs_reconciliation":
        row.status = "reconciled"
    db.commit()
    return details(db, row)


@router.get("/song-videos/{identifier}/media")
def media(
    identifier: uuid.UUID,
    db: DB,
    access: Tenant,
    image: int | None = Query(None, ge=0, le=179),
    clip: int | None = Query(None, ge=0, le=179),
    download: bool = False,
):
    row = scoped(db, SongVideo, identifier, access)
    asset_id = row.video_asset_id
    if clip is not None:
        entry = db.scalar(
            select(SongVideoClip).where(SongVideoClip.song_video_id == row.id, SongVideoClip.position == clip)
        )
        asset_id = entry.asset_id if entry else None
    if image is not None:
        entry = db.scalar(
            select(SongVideoImage).where(
                SongVideoImage.song_video_id == row.id, SongVideoImage.position == image
            )
        )
        asset_id = entry.asset_id if entry else None
    if not asset_id:
        raise HTTPException(409, "This media is not ready yet")
    return file_response(scoped(db, Asset, asset_id, access), download=download)


@router.post("/song-videos/{identifier}/resume")
def resume_song_video(identifier: uuid.UUID, db: DB, access: Tenant):
    """Idempotently resume a failed/stopped song video, generating only missing images, clips, or final stitch."""
    access.require(ADMIN_ROLES)
    row = scoped(db, SongVideo, identifier, access, True)
    if row.status not in {"failed", "needs_reconciliation", "reconciled"}:
        raise HTTPException(409, "Only failed or stopped song videos can be resumed")
    total_images = int(row.payload["options"]["image_count"])
    done_images = len(
        list(db.scalars(select(SongVideoImage).where(SongVideoImage.song_video_id == row.id)))
    )
    missing_images = max(0, total_images - done_images)
    unit = int(row.payload.get("unit_estimate_microusd", 0))
    need_reserve = 0

    if missing_images > 0:
        target_remaining = missing_images * unit
        current_remaining = int((row.checkpoint or {}).get("remaining", 0))
        need_reserve = max(0, target_remaining - current_remaining)
        new_remaining = max(current_remaining, target_remaining)
        next_status = "generating"
    elif (row.payload["options"].get("video_type", "still") != "still" or bool((row.checkpoint or {}).get("upgraded_to_motion"))) and (row.motion or {}).get("approved"):
        done_clips = len(
            list(db.scalars(select(SongVideoClip).where(SongVideoClip.song_video_id == row.id)))
        )
        missing_clips = max(0, total_images - done_clips)
        if missing_clips > 0:
            from musicstudio.cinematic_motion import quote_motion

            saved_positions = set(
                db.scalars(select(SongVideoClip.position).where(SongVideoClip.song_video_id == row.id))
            )
            missing_shots = [
                shot for i, shot in enumerate(row.payload.get("timeline", [])) if i not in saved_positions
            ]
            target_remaining, _ = quote_motion(missing_shots, row.motion["provider"], 0)
            current_remaining = int((row.checkpoint or {}).get("remaining", 0))
            need_reserve = max(0, target_remaining - current_remaining)
            new_remaining = max(current_remaining, target_remaining)
            next_status = "generating"
        else:
            new_remaining = int((row.checkpoint or {}).get("remaining", 0))
            next_status = "rendering"
    else:
        new_remaining = int((row.checkpoint or {}).get("remaining", 0))
        next_status = "rendering"

    if need_reserve > 0:
        funds = budget(db, access.workspace_id)
        if funds.spent_microusd + funds.reserved_microusd + need_reserve > funds.limit_microusd:
            raise HTTPException(409, "Insufficient workspace budget; increase the spending limit first")
        funds.reserved_microusd += need_reserve

    row.status = next_status
    row.error = None
    existing_cp = dict(row.checkpoint or {})
    existing_cp["remaining"] = new_remaining
    if not existing_cp.get("fal_task"):
        existing_cp["sent"] = False
        existing_cp["fal_task"] = None
    row.checkpoint = existing_cp
    job = db.get(Job, row.id)
    if job:
        job.status = "queued"
        job.attempts = 0
        job.error = None
        job.lease_until = None
        job.next_dispatch_at = datetime.now(UTC)
    else:
        new_job(db, access, "song_video", {"song_video_id": str(row.id)}, row.id)
    audit(db, access, "song_video.resumed", row.id)
    db.commit()
    return details(db, row)


@router.delete("/song-videos/{identifier}")
def delete_song_video(identifier: uuid.UUID, db: DB, access: Tenant):
    """Delete a SongVideo (all images, clips, and renders) while keeping the Song, Lyrics, and Suno MP3 intact."""
    from musicstudio.storage import storage as _storage

    access.require()
    row = scoped(db, SongVideo, identifier, access, True)
    pics = list(db.scalars(select(SongVideoImage).where(SongVideoImage.song_video_id == row.id)))
    clips = list(db.scalars(select(SongVideoClip).where(SongVideoClip.song_video_id == row.id)))
    store = _storage()
    for p in pics:
        try:
            store.delete(f"workspaces/{row.workspace_id}/song-videos/{row.id}/image-{p.position}.png")
        except Exception:
            pass
        db.delete(p)
    for c in clips:
        for suffix in ("", "-raw", "-lipsync"):
            try:
                store.delete(f"workspaces/{row.workspace_id}/song-videos/{row.id}/motion-{c.position}{suffix}.mp4")
            except Exception:
                pass
        db.delete(c)
    try:
        store.delete(f"workspaces/{row.workspace_id}/song-videos/{row.id}/video.mp4")
    except Exception:
        pass
    cp = row.checkpoint or {}
    rem = int(cp.get("remaining") or 0)
    if rem > 0:
        funds = budget(db, row.workspace_id)
        funds.reserved_microusd = max(0, funds.reserved_microusd - rem)
    job = db.get(Job, row.id)
    if job and job.workspace_id == access.workspace_id:
        job.status = "cancelled"
        job.error = "Deleted for regeneration"
        job.lease_until = None
    db.delete(row)
    audit(db, access, "song_video.deleted", identifier)
    db.commit()
    return {"deleted": True, "song_video_id": str(identifier)}


@router.delete("/song-videos/{identifier}/images/{position}")
def delete_song_video_image(
    identifier: uuid.UUID,
    position: int,
    db: DB,
    access: Tenant,
    tweak: str = Query(default=""),
    image_model: str = Query(default="", max_length=40),
    auto_resume: bool = Query(default=False),
):
    """Delete a single storyboard image (and its dependent clip at that position) so Resume recreates only that shot.
    Optionally accepts a director prompt `tweak` and `auto_resume=true` to regenerate this single shot immediately."""
    from datetime import datetime, timezone
    from musicstudio.storage import storage as _storage

    access.require(ADMIN_ROLES)
    row = scoped(db, SongVideo, identifier, access, True)
    img = db.scalar(
        select(SongVideoImage).where(
            SongVideoImage.song_video_id == row.id,
            SongVideoImage.position == position,
        )
    )
    if not img:
        raise HTTPException(404, "Storyboard image not found at that position")
    db.delete(img)
    try:
        _storage().delete(f"workspaces/{row.workspace_id}/song-videos/{row.id}/image-{position}.png")
    except Exception:
        pass
    clip = db.scalar(
        select(SongVideoClip).where(
            SongVideoClip.song_video_id == row.id,
            SongVideoClip.position == position,
        )
    )
    if clip:
        db.delete(clip)
        try:
            _storage().delete(f"workspaces/{row.workspace_id}/song-videos/{row.id}/motion-{position}.mp4")
        except Exception:
            pass
    cp = dict(row.checkpoint or {})
    cp["fal_task"] = None
    cp["sent"] = False
    qa_r = dict(cp.get("qa_retries") or {})
    qa_r.pop(str(position), None)
    cp["qa_retries"] = qa_r
    qa_retried = [int(x) for x in (cp.get("qa_retried_positions") or []) if int(x) != position]
    cp["qa_retried_positions"] = qa_retried
    qa_fixes = dict(cp.get("qa_fixes") or {})
    qa_fixes.pop(str(position), None)
    cp["qa_fixes"] = qa_fixes
    clean_tweak = tweak.strip()
    if clean_tweak:
        pt = dict(cp.get("prompt_tweaks") or {})
        pt[str(position)] = clean_tweak[:500]
        cp["prompt_tweaks"] = pt
    clean_im = (image_model or "").strip().lower()
    if clean_im in {"imagen4", "gemini", "flux", "z_image"}:
        im_ov = dict(cp.get("image_model_overrides") or {})
        im_ov[str(position)] = clean_im
        cp["image_model_overrides"] = im_ov
    row.checkpoint = cp
    if auto_resume:
        row.status = "generating"
        row.error = None
        job = db.get(Job, row.id)
        if job:
            job.status = "queued"
            job.attempts = 0
            job.error = None
            job.lease_until = None
            job.next_dispatch_at = datetime.now(timezone.utc)
    elif row.status in {"ready", "storyboard_review", "clips_review"}:
        row.status = "failed"
        row.error = f"Shot {position + 1} removed for regeneration. Click Fix & resume images to recreate only this shot."
    audit(db, access, "song_video.image_deleted", row.id)
    db.commit()
    return {"deleted_position": position, "song_video_id": str(row.id), "auto_resumed": bool(auto_resume)}


@router.delete("/song-videos/{identifier}/choreo-cuts/{cut_index}")
def delete_song_video_choreo_cut(
    identifier: uuid.UUID,
    cut_index: int,
    db: DB,
    access: Tenant,
):
    """Delete a single Post-Processing broadcast cut so Re-run Post-Processing recreates ONLY that 1 cut idempotently."""
    from pathlib import Path as _Path

    access.require(ADMIN_ROLES)
    row = scoped(db, SongVideo, identifier, access, True)
    cp = dict(row.checkpoint or {})
    existing = list(cp.get("choreographed_cuts") or [])
    remaining = [c for c in existing if not (isinstance(c, dict) and int(c.get("cut_index", -1)) == cut_index)]
    cp["choreographed_cuts"] = remaining
    cp.pop("choreographed_master_sig", None)
    row.checkpoint = cp
    # Also clear any disk lip-sync cache files for this song's cut_index if present so a fresh retake runs cleanly
    try:
        cache_dir = _Path("/media/_studio_cache") / str(row.id)
        if cache_dir.exists():
            for _cf in cache_dir.glob("edl-lipsync-*.reqid"):
                _cf.unlink(missing_ok=True)
    except Exception:
        pass
    db.commit()
    return {"deleted": True, "cut_index": cut_index, "remaining_cuts": len(remaining)}


@router.delete("/song-videos/{identifier}/clips/{position}")
def delete_song_video_clip(
    identifier: uuid.UUID,
    position: int,
    db: DB,
    access: Tenant,
    tweak: str = Query(default="", max_length=600),
    video_model: str = Query(default="", max_length=40),
    chain_to_next: bool | None = Query(default=None),
    auto_resume: bool = Query(default=False),
):
    """Delete a single motion clip (optionally saving a Director Retake prompt/model/chain override) and optionally auto-resume."""
    from musicstudio.storage import storage as _storage

    access.require(ADMIN_ROLES)
    row = scoped(db, SongVideo, identifier, access, True)
    clip = db.scalar(
        select(SongVideoClip).where(
            SongVideoClip.song_video_id == row.id,
            SongVideoClip.position == position,
        )
    )
    if clip:
        db.delete(clip)
    try:
        _storage().delete(f"workspaces/{row.workspace_id}/song-videos/{row.id}/motion-{position}.mp4")
    except Exception:
        pass
    for suffix in ("-raw.mp4", "-lipsync.mp4"):
        try:
            _storage().delete(f"workspaces/{row.workspace_id}/song-videos/{row.id}/motion-{position}{suffix}")
        except Exception:
            pass
    cp = dict(row.checkpoint or {})
    for key in ("motion_tasks", "lipsync_tasks", "lipsync_done", "clip_qa"):
        m = dict(cp.get(key) or {})
        m.pop(str(position), None)
        cp[key] = m
    clean_tweak = (tweak or "").strip()
    clean_vm = (video_model or "").strip().lower()
    if clean_tweak or clean_vm or chain_to_next is not None:
        ov_map = dict(cp.get("clip_overrides") or {})
        cur_ov = dict(ov_map.get(str(position)) or {})
        if clean_tweak:
            cur_ov["tweak"] = clean_tweak
        if clean_vm in {"auto", "local_vastai", "ltx25", "omni12", "kling25", "veo31", "local"}:
            cur_ov["video_model"] = clean_vm
        if chain_to_next is not None:
            cur_ov["chain_to_next"] = bool(chain_to_next)
        ov_map[str(position)] = cur_ov
        cp["clip_overrides"] = ov_map
    cp["sent"] = False
    row.checkpoint = cp
    if row.status in {"ready", "clips_review"}:
        row.status = "failed"
        row.error = f"Motion clip {position + 1} removed for retake. Click Restart / resume video clips to recreate only this clip."
    audit(db, access, "song_video.clip_deleted", row.id)
    db.commit()
    resumed = False
    if auto_resume:
        try:
            resume_song_video(row.id, db, access)
            resumed = True
        except Exception:
            resumed = False
    return {
        "deleted_position": position,
        "song_video_id": str(row.id),
        "resumed": resumed,
        "override": (row.checkpoint or {}).get("clip_overrides", {}).get(str(position)),
    }
@router.delete("/song-videos/{identifier}/renders/{asset_id}")
def delete_song_video_render(identifier: uuid.UUID, asset_id: uuid.UUID, db: DB, access: Tenant):
    """Delete a specific rendered 4K Master, Extended Broadcast, or YouTube Short asset."""
    from musicstudio.models import Asset
    from musicstudio.storage import storage as _storage

    access.require(ADMIN_ROLES)
    row = scoped(db, SongVideo, identifier, access, True)
    asset = db.scalar(
        select(Asset).where(Asset.id == asset_id, Asset.workspace_id == access.workspace_id)
    )
    if not asset:
        raise HTTPException(404, "Rendered video asset not found")

    # Point row.video_asset_id to the next remaining 4K render (or None) before deleting Asset
    if row.video_asset_id == asset.id:
        fallback_4k = db.scalar(
            select(Asset)
            .where(
                Asset.workspace_id == access.workspace_id,
                Asset.source == "song-video-render",
                Asset.id != asset.id,
                Asset.logical_key.like(f"workspaces/{row.workspace_id}/song-videos/{row.id}/video%"),
            )
            .order_by(Asset.created_at.desc())
        )
        row.video_asset_id = fallback_4k.id if fallback_4k else None
        if not fallback_4k and row.status == "ready":
            row.status = "clips_review"

    cp = dict(row.checkpoint or {})
    ext = cp.get("extended_broadcast") or {}
    if str(ext.get("asset_id") or "") == str(asset.id):
        cp.pop("extended_broadcast", None)
    sh = cp.get("youtube_short") or {}
    if str(sh.get("asset_id") or "") == str(asset.id):
        cp.pop("youtube_short", None)
    row.checkpoint = cp
    db.flush()

    try:
        _storage().delete(asset.logical_key)
    except Exception:
        pass
    db.delete(asset)
    audit(db, access, "song_video.render_deleted", row.id)
    db.commit()
    return {"deleted_asset_id": str(asset_id), "song_video_id": str(row.id)}
