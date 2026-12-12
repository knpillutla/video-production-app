"""Reusable widescreen title & backdrop image library (generated or uploaded)."""

from __future__ import annotations

import base64
import binascii
import io
import tempfile
import uuid
from decimal import ROUND_CEILING, Decimal
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter, HTTPException, Query
from fastapi.responses import Response
from PIL import Image
from pydantic import Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.media import new_job
from musicstudio.media_jobs import save_asset
from musicstudio.media_providers import (
    data_uri,
    download_media,
    poll_fal,
    submit_fal,
    submit_image_openai,
    IMAGE_NEGATIVE_PROMPT,
    zimage_request,
)
from musicstudio.models import Asset, CharacterReference, IdentityImagePlan, IdentityVersion, Job, Performer, PerformerLora, PerformerMember, StudioImage
from musicstudio.music import Input, budget
from musicstudio.music_generation_jobs import JobPending
from musicstudio.music_jobs import TerminalJobError
from musicstudio.production import audit, scoped
from musicstudio.providers import media_configuration, provider_config
from musicstudio.security import ADMIN_ROLES, DB, Tenant, authorized_job
from musicstudio.storage import checksum, storage

router = APIRouter(prefix="/api/v1")

ImageStyle = Literal[
    "realistic", "anime", "cartoon", "artistic", "colorful", "watercolor", "3d", "custom"
]
ImageGenre = Literal[
    "romance",
    "spiritual_devotional",
    "nature",
    "celebration",
    "fantasy",
    "melancholy",
    "inspirational",
    "adventure",
    "family",
    "friendship",
    "custom",
]

STYLE_PROMPTS: dict[str, str] = {
    "realistic": "Cinematic photorealistic 16:9 widescreen film still, rich natural lighting, crisp lens depth of field, ultra-detailed editorial photography",
    "anime": "High-budget Japanese anime feature film 16:9 widescreen key visual, luminous Makoto Shinkai inspired sky and lighting, expressive painterly anime art",
    "cartoon": "Vibrant stylized 2D animated feature film 16:9 widescreen illustration, expressive clean shapes, warm cinematic color palette, charming storybook finish",
    "artistic": "Fine-art painterly 16:9 widescreen illustration, rich brushwork, museum-grade color harmony, atmospheric cinematic lighting",
    "colorful": "Ultra-vibrant kaleidoscopic colorful 16:9 widescreen artwork, jewel-toned luminous lighting, festive radiant colors, crisp modern aesthetic",
    "watercolor": "Delicate luminous 16:9 widescreen watercolor painting on textured paper, dreamy soft washes, poetic glowing highlights",
    "3d": "High-end 3D animated cinema 16:9 widescreen render, Pixar-grade global illumination, tactile materials, lush atmospheric depth",
    "custom": "Cinematic 16:9 widescreen title artwork, refined composition and luminous lighting",
}

GENRE_SCENES: dict[str, list[str]] = {
    "romance": [
        "a cute young woman in a modest pastel floral dress holding a clear transparent umbrella in soft shimmering golden rain amidst a lush blooming pink and white rose garden, positioned gracefully on the left third with warm glowing sunbeams and dreamy soft uncluttered bokeh space on the right",
        "a charming young romantic couple standing close in a sunlit blooming rose garden at golden hour, warm sunbeams filtering through lush foliage, gently drifting rose petals, tender expressive glances, dreamy luminous atmosphere",
        "a cute young romantic couple sitting together under grand sunlit stone arches with books and warm golden afternoon light filtering through leafy trees, soft poetic depth and dreamy campus romance vibe",
        "two majestic jewel-feathered peacocks facing each other in a sunlit lush floral paradise, vibrant blooming orchids and pastel blossoms framing the foreground, radiant golden sunbeams piercing dreamy clouds, distant soaring birds and luminous sparkles",
        "a dreamy young woman with delicate jasmine blossoms in her hair resting her chin on her hand by a glowing pastel sunset ocean horizon, serene golden waves and soft painted clouds in the background",
        "two graceful ornamental lovebirds perched close together beak-to-beak on a blossom-laden branch, dreamy pink and golden flowers in soft-focus foreground bokeh, warm golden-hour sunlight and floating petals",
        "a romantic young couple bathed in warm golden sunset light with drifting red petals and distant heritage arches in soft atmospheric mist, tender cinematic emotion",
    ],
    "spiritual_devotional": [
        "radiant volumetric golden sunbeams piercing dramatic luminous clouds over a serene lotus pond, a majestic peacock resting gracefully beside carved stone temple steps, warm glowing brass diyas, ethereal peaceful mist",
        "blooming pink and golden lotus blossoms on tranquil mirror-like water with gentle ripples, graceful white doves ascending into heavenly golden rays of dawn light, serene divine atmosphere",
        "a luminous sacred temple courtyard bathed in sunrise light, fresh marigold and jasmine garlands, softly glowing oil lamps, soaring birds silhouetted against a glowing amber-gold sky",
    ],
    "nature": [
        "a vibrant peacock with luminous emerald and sapphire feathers beside a sparkling sunlit waterfall, blooming orchids and wildflowers framing the foreground, dramatic golden clouds and soaring birds in the distance",
        "breathtaking sunlit misty mountain valleys with a crystal river winding through blooming meadows, towering dramatic clouds pierced by golden sunbeams, graceful birds gliding across the sky",
        "an enchanted sunlit forest glade at morning light, dew-kissed colorful flowers, fluttering butterflies, glowing volumetric rays through lush foliage, and a tranquil shimmering stream",
    ],
    "celebration": [
        "hundreds of warm glowing golden sky lanterns rising into rich twilight clouds above a grand flower-adorned palace courtyard, marigold garlands, sparkling festive golden bokeh lights and luminous reflections",
        "a vibrant festive garden bursting with colorful blossoms, glowing rows of warm lamps reflecting on serene water, jewel-toned sunset sky with dramatic glowing clouds and celebratory radiance",
    ],
    "fantasy": [
        "an enchanted luminous paradise with two radiant jewel-feathered celestial birds among glowing orchids and lotus blooms, floating starlight sparkles and fireflies, dramatic aurora-lit clouds and shimmering mist",
        "ethereal sunlit sky-garden with cascading crystal waterfalls, floating glowing petals, volumetric golden beams through painted clouds, and majestic birds soaring into a dreamlike horizon",
    ],
    "melancholy": [
        "poetic monsoon twilight clouds over a serene misty lake, glistening raindrops on delicate blossoms in the foreground, warm amber lantern reflections on wet stone and water, a lone graceful bird gliding across the horizon",
        "deeply atmospheric blue-hour misty hills framed by rain-kissed flowering branches, soft glowing mist rising from tranquil water, warm distant twilight glow",
    ],
    "inspirational": [
        "dramatic volumetric golden sunbeams bursting through towering painted clouds over majestic mountain peaks, graceful birds soaring upward into a radiant sunrise sky, blooming alpine wildflowers in the foreground",
        "a luminous sunrise horizon over an endless shimmering ocean and sunlit cliffs, radiant beams of golden light breaking through dramatic clouds, birds in flight symbolizing hope and freedom",
    ],
    "adventure": [
        "epic sweeping horizon of dramatic sunlit mountain ridges, cascading waterfalls, and towering golden-lit clouds, soaring eagles in the distance, vibrant sunlit foreground foliage and breathtaking cinematic depth",
    ],
    "family": [
        "a warm golden-lit blooming garden courtyard with vibrant flowers, delicate butterflies, glowing afternoon sunbeams filtering through lush trees, and peaceful birds perched on a blossom-framed arch",
    ],
    "friendship": [
        "a bright radiant hilltop meadow at golden hour overlooking a scenic valley, colorful wildflowers in the foreground, dramatic sunlit pastel clouds, and cheerful birds soaring together across the open sky",
    ],
    "custom": [
        "luminous atmospheric cinematic scenery with dramatic sunlit clouds, vibrant blooming foreground flowers, graceful birds in flight, and rich layered depth",
    ],
}


GOLDEN_BACKLIT_LIGHTING = (
    "bathed in crisp airy bright natural daylight with balanced true-to-life white balance, "
    "vibrant clear colors, soft pastel sunlit clouds, flattering natural skin tones, "
    "and colorful blooming flowers in creamy shallow-depth-of-field foreground bokeh"
)

COUPLE_SCENES: list[str] = [
    "standing close together under a clear transparent umbrella in soft shimmering golden rain amidst a lush blooming pink and white rose garden, positioned gracefully on the left third, " + GOLDEN_BACKLIT_LIGHTING + ", tender expressive smiles, dreamy luminous atmosphere",
    "walking side by side in bright natural morning sunlight beneath grand sunlit heritage stone arches framed by blooming pink bougainvillea and leafy vines, crisp airy daylight, dappled golden sunbeams, joyful romantic chemistry",
    "standing together on a bright sunlit scenic hilltop meadow overlooking misty green valleys and pastel sunlit clouds, crisp natural golden-hour daylight, fresh breeze, wildflowers in soft-focus foreground",
    "standing together in a bright sunlit lakeside garden promenade framed by blooming pastel flowers and sparkling sunlit water, airy natural daylight, gentle wind and floating petals",
]

SOLO_ARTIST_SCENES: list[str] = [
    "holding a clear transparent umbrella in soft shimmering golden rain amidst a lush blooming pink and white rose garden, positioned gracefully on the left third, " + GOLDEN_BACKLIT_LIGHTING + ", dreamy soft bokeh",
    "standing gracefully in bright natural morning sunlight in a sunlit floral heritage courtyard, crisp airy daylight, blooming jasmine and pastel roses in soft-focus foreground, serene radiant smile",
    "standing by a bright sunlit pastel ocean boardwalk with sparkling turquoise waves, soft airy morning clouds, and radiant natural daylight",
    "standing in a bright sunlit blooming botanical garden arch with crisp natural daylight, warm sunbeams through lush greenery, and soft floral foreground bokeh",
]

FEMALE_ROMANTIC_LOOKS: list[str] = [
    "wearing a vibrant mint-green embroidered ethnic-fusion ankle-length dress with delicate floral embroidery, softly pinned half-up waves with a pearl floral hairpin, delicate pendant necklace, dainty earrings, matching pastel bangles and bracelet, and delicate silver anklets",
    "wearing a rich lavender-purple flowing contemporary midi dress with delicate lace sleeves, side-swept soft curls with a dainty floral hair clip, slender silver necklace, drop earrings, charm bracelet and ring, and dainty ankle chain",
    "wearing a luminous coral-peach embroidered silk-blend kurta with a flowing sheer dupatta, romantic half-up waves adorned with fresh jasmine blossoms and gold hair pin, layered gold necklace, jhumka earrings, delicate gold bangles, and traditional delicate payal anklets",
    "wearing a vibrant royal-teal flowing floral maxi dress with graceful draped sleeves, soft loose wavy hair with a delicate crystal hair clip, dainty gold pendant necklace, earrings, gold bangles and ring, and slender gold anklets",
    "wearing a vibrant rose-pink embroidered anarkali with sheer floral dupatta, softly styled loose curls with a floral pearl hair accessory, elegant pearl-and-gold choker necklace, pearl drop earrings, stacked bangles, and delicate anklets",
    "wearing a luminous sky-blue tailored ethnic-fusion dress with silver thread embroidery, romantic half-up hairstyle with a silver floral hairpin, delicate pendant necklace, dainty silver bangles and ring, and slender silver anklets",
    "wearing a chic vibrant pastel-coral pleated midi skirt paired with a stylish ivory embroidered puff-sleeve blouse, soft wavy hair with a pearl floral clip, delicate gold pendant necklace, dainty earrings, charm bracelet, and slender gold anklets",
    "wearing a flowing royal-blue floral flared maxi skirt with a tailored white-and-gold chic top, romantic half-up curls with a delicate floral hairpin, layered dainty necklace, silver bangles, and delicate anklets",
]

MALE_ROMANTIC_LOOKS: list[str] = [
    "wearing a tailored sage-green mandarin-collar linen kurta shirt with cream tailored chinos, neatly styled modern haircut, sleek steel-band wristwatch",
    "wearing a crisp sky-blue tailored linen jacket over a clean white crew-neck tee with slim navy trousers, relaxed natural hairstyle, minimalist silver wristwatch",
    "wearing a rich warm-terracotta or sand-amber textured overshirt over a crisp ivory tee with dark tailored trousers, clean textured hairstyle, classic leather-strap watch",
    "wearing a vibrant navy-blue embroidered mandarin-collar kurta with light beige chinos, neatly styled natural hair, classic steel wristwatch",
    "wearing a stylish pastel-olive casual blazer over a soft ivory shirt with tailored charcoal trousers, modern layered haircut, minimalist wristwatch",
    "wearing a rich slate-blue textured linen button-down shirt with neatly rolled sleeves and tailored light-grey trousers, neatly styled natural hair, classic wristwatch",
]

NEUTRAL_ROMANTIC_LOOKS: list[str] = [
    "wearing modest pastel contemporary attire, neatly styled natural hair, and a classic minimalist wristwatch",
    "wearing modest light linen casual-romantic attire, softly styled natural hair, and a subtle bracelet",
    "wearing modest soft-toned tailored contemporary attire, fresh natural hairstyle, and delicate wrist accessories",
]


class StudioImageGenerateInput(Input):
    title: str = Field(default="", max_length=160)
    style: ImageStyle = "realistic"
    genre: ImageGenre = "romance"
    count: int = Field(default=3, ge=1, le=3)
    language: str = Field(default="te", max_length=20)
    culture: str = Field(default="", max_length=100)
    country: str = Field(default="", max_length=100)
    region: str = Field(default="", max_length=100)
    instructions: str = Field(default="", max_length=4000)
    performer_id: uuid.UUID | None = None
    performer_ids: list[uuid.UUID] = Field(default_factory=list, max_length=4)


class StudioImageUploadInput(Input):
    title: str = Field(min_length=1, max_length=160)
    style: ImageStyle = "realistic"
    genre: ImageGenre = "romance"
    language: str = Field(default="te", max_length=20)
    culture: str = Field(default="", max_length=100)
    country: str = Field(default="", max_length=100)
    region: str = Field(default="", max_length=100)
    image_base64: str = Field(min_length=1, max_length=14_000_000)


LANGUAGE_LABELS: dict[str, str] = {
    "te": "Telugu",
    "hi": "Hindi",
    "ta": "Tamil",
    "kn": "Kannada",
    "ml": "Malayalam",
    "mr": "Marathi",
    "gu": "Gujarati",
    "bn": "Bengali",
    "pa": "Punjabi",
    "ur": "Urdu",
    "en": "English",
    "es": "Spanish",
    "fr": "French",
    "ko": "Korean",
    "ja": "Japanese",
    "ar": "Arabic",
    "pt": "Portuguese",
    "de": "German",
    "it": "Italian",
}


def _build_unique_batch_name(
    db: Session,
    workspace_id: uuid.UUID,
    data: StudioImageGenerateInput,
    artist_names: list[str],
    chosen_styles: list[str],
) -> str:
    if data.title.strip():
        base = data.title.strip()[:140]
    else:
        parts: list[str] = []
        if artist_names:
            parts.append(" & ".join(artist_names))
        lang_label = LANGUAGE_LABELS.get((data.language or "").strip().lower(), "")
        context_tag = (
            data.culture.strip()
            or data.region.strip()
            or data.country.strip()
            or lang_label
        )
        genre_label = data.genre.replace("_", " ").title()
        if context_tag and genre_label:
            parts.append(f"{context_tag} {genre_label}")
        elif genre_label:
            parts.append(genre_label)
        elif context_tag:
            parts.append(context_tag)
        if not artist_names:
            unique_styles = list(dict.fromkeys(chosen_styles))
            if len(unique_styles) > 1:
                parts.append(f"{len(unique_styles)} Styles")
            elif unique_styles:
                parts.append(unique_styles[0].replace("_", " ").title())
        base = " · ".join(parts)[:140] or "Generated Set"

    existing = set(
        db.scalars(
            select(StudioImage.batch_name).where(
                StudioImage.workspace_id == workspace_id,
                StudioImage.batch_name != "",
            )
        ).all()
    )
    if base not in existing:
        return base
    n = 2
    while f"{base} #{n}" in existing and n < 1000:
        n += 1
    return f"{base} #{n}"[:160]


def _image_view(row: StudioImage) -> dict:
    return {
        "id": str(row.id),
        "title": row.title,
        "batch_id": str(row.batch_id) if getattr(row, "batch_id", None) else None,
        "batch_name": getattr(row, "batch_name", "") or "",
        "style": row.style,
        "genre": row.genre,
        "language": getattr(row, "language", "te"),
        "culture": getattr(row, "culture", ""),
        "country": getattr(row, "country", ""),
        "region": getattr(row, "region", ""),
        "source": row.source,
        "status": row.status,
        "prompt": row.prompt,
        "asset_id": str(row.asset_id) if row.asset_id else None,
        "performer_id": str(row.performer_id) if row.performer_id else None,
        "error": row.error,
        "estimate_microusd": row.estimate_microusd,
        "actual_microusd": row.actual_microusd,
        "preview_url": f"/api/v1/studio-images/{row.id}/preview" if row.asset_id else None,
        "created_at": row.created_at,
    }


@router.get("/studio-images")
def list_studio_images(
    db: DB,
    access: Tenant,
    style: str = Query("", max_length=40),
    genre: str = Query("", max_length=60),
    status: str = Query("", max_length=30),
    q: str = Query("", max_length=160),
):
    query = select(StudioImage).where(StudioImage.workspace_id == access.workspace_id)
    if style:
        query = query.where(StudioImage.style == style)
    if genre:
        query = query.where(StudioImage.genre == genre)
    if status:
        query = query.where(StudioImage.status == status)
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(or_(StudioImage.title.ilike(f"%{escaped}%", escape="\\"), StudioImage.batch_name.ilike(f"%{escaped}%", escape="\\")))
    rows = db.scalars(query.order_by(StudioImage.created_at.desc()).limit(100)).all()
    return [_image_view(r) for r in rows]


@router.post("/studio-images/upload", status_code=201)
def upload_studio_image(data: StudioImageUploadInput, db: DB, access: Tenant):
    access.require()
    try:
        raw = base64.b64decode(data.image_base64, validate=True)
    except (binascii.Error, ValueError):
        raise HTTPException(422, "Invalid base64 image payload") from None
    if len(raw) > 10 * 1024 * 1024:
        raise HTTPException(422, "Image must be 10 MiB or smaller")
    try:
        with Image.open(io.BytesIO(raw)) as img:
            fmt = (img.format or "PNG").upper()
            if fmt not in {"PNG", "JPEG", "WEBP"}:
                raise HTTPException(422, "Use PNG, JPEG, or WebP images")
            img.verify()
    except HTTPException:
        raise
    except Exception:
        raise HTTPException(422, "Invalid image file") from None

    ext = "jpg" if fmt == "JPEG" else fmt.lower()
    media_type = "image/jpeg" if fmt == "JPEG" else f"image/{fmt.lower()}"
    image_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    logical = f"workspaces/{access.workspace_id}/studio-images/{image_id}.{ext}"
    storage().put(logical, raw)
    asset = Asset(
        id=asset_id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        logical_key=logical,
        checksum=checksum(raw),
        size=len(raw),
        media_type=media_type,
        source="studio-image-upload",
    )
    db.add(asset)
    db.flush()
    row = StudioImage(
        id=image_id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        title=data.title.strip(),
        batch_id=image_id,
        batch_name=f"Uploaded · {data.title.strip()}"[:160],
        style=data.style,
        genre=data.genre,
        language=data.language,
        culture=data.culture.strip(),
        country=data.country.strip(),
        region=data.region.strip(),
        source="uploaded",
        status="ready",
        prompt="",
        asset_id=asset_id,
    )
    db.add(row)
    audit(db, access, "studio_image.uploaded", image_id)
    db.commit()
    return _image_view(row)


@router.post("/studio-images/generate", status_code=201)
def generate_studio_image(data: StudioImageGenerateInput, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)

    selected_ids = list(dict.fromkeys([*data.performer_ids, *([data.performer_id] if data.performer_id else [])]))
    artist_infos: list[dict] = []
    ref_asset_ids: list[str] = []
    artist_names: list[str] = []

    for pid in selected_ids:
        artist = scoped(db, Performer, pid, access)
        artist_names.append(artist.name)
        member = db.scalar(
            select(PerformerMember)
            .where(PerformerMember.performer_id == artist.id)
            .order_by(PerformerMember.id)
            .limit(1)
        )
        gender = member.gender if member else "unspecified"
        age = (
            member.age
            if member and member.age
            else (25 if gender == "female" else 27 if gender == "male" else 26)
        )
        person_desc = {"female": "woman", "male": "man"}.get(gender, "person")
        # Find best saved reference portrait for this artist
        ref_asset = db.scalar(
            select(CharacterReference.asset_id)
            .join(IdentityVersion, CharacterReference.identity_version_id == IdentityVersion.id)
            .where(
                IdentityVersion.performer_id == artist.id,
                IdentityVersion.workspace_id == access.workspace_id,
            )
            .order_by(
                (IdentityVersion.status == "approved").desc(),
                IdentityVersion.version.desc(),
                CharacterReference.created_at.desc(),
            )
            .limit(1)
        )
        if not ref_asset:
            ref_asset = db.scalar(
                select(IdentityImagePlan.group_asset_id)
                .where(
                    IdentityImagePlan.performer_id == artist.id,
                    IdentityImagePlan.workspace_id == access.workspace_id,
                    IdentityImagePlan.group_asset_id.is_not(None),
                )
                .order_by(IdentityImagePlan.created_at.desc())
                .limit(1)
            )
        ref_index = None
        if ref_asset:
            ref_asset_ids.append(str(ref_asset))
            ref_index = len(ref_asset_ids)
        artist_infos.append(
            {
                "age": age,
                "culture": artist.culture.strip() if artist.culture else "",
                "person": person_desc,
                "ref_index": ref_index,
            }
        )

    # Check for a trained Character LoRA when generating for a single artist
    active_lora = None
    if len(selected_ids) == 1:
        active_lora = db.scalar(
            select(PerformerLora)
            .where(
                PerformerLora.performer_id == selected_ids[0],
                PerformerLora.workspace_id == access.workspace_id,
                PerformerLora.status == "ready",
                PerformerLora.lora_url != "",
            )
            .order_by(PerformerLora.created_at.desc())
            .limit(1)
        )

    image_role = "image"
    if active_lora:
        try:
            route, _, provider, _ = media_configuration("image")
        except (ValueError, RuntimeError) as error:
            raise HTTPException(503, str(error)) from None
    elif ref_asset_ids:
        try:
            route, _, provider, _ = media_configuration("character_image")
            image_role = "character_image"
        except (ValueError, RuntimeError):
            try:
                route, _, provider, _ = media_configuration("image")
            except (ValueError, RuntimeError) as error:
                raise HTTPException(503, str(error)) from None
    else:
        try:
            route, _, provider, _ = media_configuration("image")
        except (ValueError, RuntimeError) as error:
            raise HTTPException(503, str(error)) from None

    def _build_subject_clause(variant_idx: int) -> str:
        if not artist_infos:
            return ""
        parts = []
        positions = ["on the left", "on the right", "in the center-left", "in the center-right"]
        for i, info in enumerate(artist_infos):
            cult = f"{info['culture']} " if info["culture"] else ""
            if info["person"] == "woman":
                look = FEMALE_ROMANTIC_LOOKS[(existing_count + variant_idx + i) % len(FEMALE_ROMANTIC_LOOKS)]
            elif info["person"] == "man":
                look = MALE_ROMANTIC_LOOKS[(existing_count + variant_idx + i) % len(MALE_ROMANTIC_LOOKS)]
            else:
                look = NEUTRAL_ROMANTIC_LOOKS[(existing_count + variant_idx + i) % len(NEUTRAL_ROMANTIC_LOOKS)]
            base = f"a charming slim {info['age']}-year-old {cult}{info['person']} ({look})"
            if active_lora and i == 0:
                desc = f"{active_lora.trigger_word}, {base}"
            elif info["ref_index"] and image_role == "character_image":
                pos = f" {positions[i]}" if len(artist_infos) > 1 and i < len(positions) else ""
                desc = f"the {info['age']}-year-old {cult}{info['person']} from reference image {info['ref_index']}{pos}, {look}"
            else:
                pos = f" {positions[i]}" if len(artist_infos) > 1 and i < len(positions) else ""
                desc = f"{base}{pos}"
            parts.append(desc)
        if len(artist_infos) >= 2:
            if ref_asset_ids and image_role == "character_image":
                return (
                    f"Two people clearly visible together from the waist up: {' and '.join(parts)}, "
                    f"faithfully preserving both faces and likenesses from the reference images, "
                )
            return f"Two people clearly visible together from the waist up: {' and '.join(parts)}, "
        if active_lora:
            return f"{parts[0]}, clearly visible from the waist up, "
        if ref_asset_ids and image_role == "character_image":
            return (
                f"{parts[0]}, clearly visible from the waist up, "
                f"faithfully preserving the exact face and likeness from the reference image, "
            )
        return f"{parts[0]}, clearly visible from the waist up, "

    culture_parts = [x.strip() for x in [data.culture, data.region, data.country] if x and x.strip()]
    culture_clause = (
        f" Infused with authentic {', '.join(culture_parts)} cultural aesthetics, flora, colors, and artistic heritage."
        if culture_parts
        else ""
    )
    extra = f" {data.instructions.strip()}" if data.instructions.strip() else ""

    # When actual artists are selected, all variations are photorealistic scenes
    if selected_ids:
        chosen_styles = ["realistic"] * data.count
    else:
        style_pool = ["realistic", "anime", "3d", "artistic", "colorful", "cartoon", "watercolor"]
        chosen_styles = [data.style]
        for candidate in style_pool:
            if len(chosen_styles) >= data.count:
                break
            if candidate not in chosen_styles:
                chosen_styles.append(candidate)

    unit = int(
        (Decimal(provider["usd_per_generation"]) * 1_000_000).to_integral_value(rounding=ROUND_CEILING)
    )
    if active_lora:
        is_z_lora = (getattr(active_lora, "base_model", "flux-dev") or "flux-dev") == "z-image-turbo"
        per_image_estimate = 10_000 if is_z_lora else 70_000  # ~$0.01 for Z-Image Turbo LoRA vs ~$0.07 for Flux LoRA
    elif route.model == "fal-ai/flux-2/edit":
        per_image_estimate = unit * (2 + len(ref_asset_ids))
    else:
        per_image_estimate = unit * (2 if route.platform == "fal" else 1)
    total_estimate = per_image_estimate * len(chosen_styles)
    funds = budget(db, access.workspace_id)
    if funds.spent_microusd + funds.reserved_microusd + total_estimate > funds.limit_microusd:
        raise HTTPException(409, "Insufficient workspace budget; increase the spending limit first")
    funds.reserved_microusd += total_estimate

    existing_count = (
        db.scalar(
            select(func.count())
            .select_from(StudioImage)
            .where(StudioImage.workspace_id == access.workspace_id)
        )
        or 0
    )
    if len(selected_ids) >= 2:
        scenes = COUPLE_SCENES
    elif len(selected_ids) == 1:
        scenes = SOLO_ARTIST_SCENES
    else:
        scenes = GENRE_SCENES.get(data.genre, GENRE_SCENES["custom"])

    all_same_style = len(set(chosen_styles)) == 1
    batch_id = uuid.uuid4()
    batch_name = _build_unique_batch_name(db, access.workspace_id, data, artist_names, chosen_styles)
    created: list[StudioImage] = []
    for idx, st in enumerate(chosen_styles):
        if idx == 0 and len(chosen_styles) >= 2:
            if selected_ids:
                scene_desc = scenes[0]
            else:
                base_scene = scenes[existing_count % len(scenes)]
                scene_desc = f"{base_scene}, {GOLDEN_BACKLIT_LIGHTING}"
        else:
            offset = (existing_count + idx) % len(scenes)
            if selected_ids and len(chosen_styles) >= 2 and len(scenes) > 1 and offset == 0:
                offset = idx % len(scenes) or 1
            scene_desc = scenes[offset]
        variant_subject = _build_subject_clause(idx)
        if variant_subject:
            prompt = (
                f"{STYLE_PROMPTS[st]}, featuring {variant_subject}{scene_desc}."
                f"{culture_clause}"
                f" Bright, luminous natural lighting with flattering natural skin tones, three-layer cinematic depth with lush soft-focus foreground framing, "
                f"keeping clean uncluttered background space in the lower-right corner."
                f" Strictly no text, no letters, no words, no captions, no logos, no watermarks.{extra}"
            )
        else:
            prompt = (
                f"{STYLE_PROMPTS[st]}, depicting {scene_desc}."
                f"{culture_clause}"
                f" Three-layer cinematic depth with lush soft-focus foreground framing, luminous focal beauty, and dramatic atmospheric lighting, "
                f"keeping clean uncluttered background space in the lower-right corner."
                f" Strictly no text, no letters, no words, no captions, no logos, no watermarks.{extra}"
            )
        style_title = st.replace("_", " ").title()
        base_title = data.title.strip() or (" & ".join(artist_names) if artist_names else "")
        if base_title and len(chosen_styles) > 1:
            row_title = f"{base_title} (Scene {idx + 1})" if all_same_style else f"{base_title} ({style_title})"
        else:
            row_title = base_title or f"{style_title} · {data.genre.replace('_', ' ').title()}"
        image_id = uuid.uuid4()
        row = StudioImage(
            id=image_id,
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
            title=row_title[:160],
            batch_id=batch_id,
            batch_name=batch_name,
            style=st,
            genre=data.genre,
            language=data.language,
            culture=data.culture.strip(),
            country=data.country.strip(),
            region=data.region.strip(),
            source="generated",
            status="running",
            prompt=prompt,
            performer_id=selected_ids[0] if selected_ids else None,
            estimate_microusd=per_image_estimate,
        )
        db.add(row)
        db.flush()
        new_job(
            db,
            access,
            "studio_image_generate",
            {
                "studio_image_id": str(image_id),
                "image_role": image_role,
                "ref_asset_ids": ref_asset_ids,
                "lora_url": active_lora.lora_url if active_lora else "",
                "lora_base_model": (getattr(active_lora, "base_model", "flux-dev") or "flux-dev") if active_lora else "",
                "trigger_word": active_lora.trigger_word if active_lora else "",
            },
            image_id,
        )
        audit(db, access, "studio_image.generate_started", image_id)
        created.append(row)

    db.commit()
    return [_image_view(r) for r in created]


@router.get("/studio-images/{image_id}/preview")
def preview_studio_image(image_id: uuid.UUID, db: DB, access: Tenant):
    row = scoped(db, StudioImage, image_id, access)
    if not row.asset_id:
        raise HTTPException(404, "Image is not ready yet")
    asset = scoped(db, Asset, row.asset_id, access)
    try:
        data = storage().get(asset.logical_key)
    except Exception:
        raise HTTPException(404, "Image file not found in storage") from None
    return Response(content=data, media_type=asset.media_type)


@router.delete("/studio-images/{image_id}")
def delete_studio_image(image_id: uuid.UUID, db: DB, access: Tenant):
    access.require()
    row = scoped(db, StudioImage, image_id, access, True)
    if row.status == "running" and row.estimate_microusd > 0:
        funds = budget(db, access.workspace_id)
        funds.reserved_microusd = max(0, funds.reserved_microusd - row.estimate_microusd)
    db.delete(row)
    audit(db, access, "studio_image.deleted", image_id)
    db.commit()
    return {"deleted": str(image_id)}


def studio_image_job(identifier: uuid.UUID, attempt: int):
    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-img-") as directory:
        job = db.get(Job, identifier)
        row = db.scalar(select(StudioImage).where(StudioImage.id == identifier).with_for_update())
        if not row or row.status == "ready":
            return {"studio_image_id": str(identifier)}
        try:
            if not authorized_job(db, job):
                raise TerminalJobError("Image generation permission revoked")
            payload_data = job.payload if isinstance(job.payload, dict) else {}
            image_role = payload_data.get("image_role") or "image"
            lora_url = (payload_data.get("lora_url") or "").strip()
            lora_base_model = (payload_data.get("lora_base_model") or "flux-dev").strip()
            ref_ids = payload_data.get("ref_asset_ids") or []
            refs = []
            for aid in ref_ids:
                asset_row = db.get(Asset, uuid.UUID(aid))
                if asset_row and asset_row.workspace_id == row.workspace_id:
                    refs.append(storage().get(asset_row.logical_key))
            route, key, _, _ = media_configuration(image_role)
            logical = f"workspaces/{row.workspace_id}/studio-images/{row.id}.png"
            if lora_url:
                fal_platform = provider_config().platforms.get("fal")
                if not fal_platform or not fal_platform.api_key.get_secret_value():
                    raise TerminalJobError("fal.ai API key is required for Character LoRA generation")
                key = fal_platform.api_key.get_secret_value()
                is_z_lora = lora_base_model == "z-image-turbo"
                endpoint = "fal-ai/z-image/turbo/lora" if is_z_lora else "fal-ai/flux-lora"
                body = (
                    {
                        "prompt": row.prompt,
                        "negative_prompt": IMAGE_NEGATIVE_PROMPT,
                        "loras": [{"path": lora_url, "scale": 1.0}],
                        "image_size": {"width": 1920, "height": 1024},
                        "num_inference_steps": 8,
                        "num_images": 1,
                        "output_format": "png",
                        "enable_safety_checker": True,
                    }
                    if is_z_lora
                    else {
                        "prompt": row.prompt,
                        "loras": [{"path": lora_url, "scale": 0.9}],
                        "image_size": {"width": 1920, "height": 1024},
                        "num_images": 1,
                        "output_format": "png",
                        "enable_safety_checker": True,
                    }
                )
                task_id = (job.result or {}).get("fal_task") if isinstance(job.result, dict) else None
                if not task_id:
                    task_id = submit_fal(key, endpoint, body)
                    job.result = {**(job.result or {}), "fal_task": task_id, "fal_endpoint": endpoint}
                    db.commit()
                response = poll_fal(key, endpoint, task_id)
                if response is None:
                    raise JobPending("Waiting for LoRA image generation")
                out = Path(directory) / "fal.png"
                download_media(
                    response["images"][0]["url"],
                    provider_config().platforms["fal"].media_hosts,
                    out,
                    limit=32 * 1024 * 1024,
                )
                raw = out.read_bytes()
            elif route.platform == "openai":
                raw = submit_image_openai(key, route.model, row.prompt, refs, quality="high")
            else:
                if route.model == "fal-ai/flux-2/edit" and refs:
                    endpoint = route.model
                    body = {
                        "prompt": row.prompt,
                        "image_urls": [data_uri(r, "image/png") for r in refs],
                        "image_size": {"width": 1920, "height": 1024},
                        "num_images": 1,
                        "output_format": "png",
                        "enable_safety_checker": True,
                    }
                else:
                    endpoint, body = zimage_request(row.prompt, [], {"width": 1920, "height": 1024})
                task_id = (job.result or {}).get("fal_task") if isinstance(job.result, dict) else None
                if not task_id:
                    task_id = submit_fal(key, endpoint, body)
                    job.result = {**(job.result or {}), "fal_task": task_id, "fal_endpoint": endpoint}
                    db.commit()
                response = poll_fal(key, endpoint, task_id)
                if response is None:
                    raise JobPending("Waiting for title image generation")
                out = Path(directory) / "fal.png"
                download_media(
                    response["images"][0]["url"],
                    provider_config().platforms["fal"].media_hosts,
                    out,
                    limit=32 * 1024 * 1024,
                )
                raw = out.read_bytes()

            with Image.open(io.BytesIO(raw)) as img:
                img.verify()
            out_file = Path(directory) / "image.png"
            out_file.write_bytes(raw)
            storage().put(logical, raw)
            asset_id = uuid.uuid5(row.id, "studio-image")
            if not db.get(Asset, asset_id):
                save_asset(db, job, out_file, logical, asset_id, "image/png", "studio-image-generation")
            row.asset_id = asset_id
            row.status = "ready"
            row.error = None
            row.actual_microusd = row.estimate_microusd
            funds = budget(db, row.workspace_id)
            funds.reserved_microusd = max(0, funds.reserved_microusd - row.estimate_microusd)
            funds.spent_microusd += row.estimate_microusd
            db.commit()
            return {"studio_image_id": str(row.id), "asset_id": str(asset_id)}
        except JobPending:
            raise
        except Exception as e:
            db.rollback()
            row = db.scalar(select(StudioImage).where(StudioImage.id == identifier).with_for_update())
            if row and row.status != "ready":
                funds = budget(db, row.workspace_id)
                funds.reserved_microusd = max(0, funds.reserved_microusd - row.estimate_microusd)
                row.actual_microusd = 0
                row.status = "failed"
                row.error = (
                    f"Provider rejected image request (HTTP {e.response.status_code})"
                    if isinstance(e, httpx.HTTPStatusError)
                    else str(e)[:400]
                )
                db.commit()
            raise TerminalJobError(str(e)[:400]) from None

