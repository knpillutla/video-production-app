"""Costed, explicitly approved image bootstrap for fictional artist identities."""

import io
import json
import uuid
from decimal import ROUND_CEILING, Decimal
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, Query
from fastapi.responses import Response
from PIL import Image
from sqlalchemy import delete, func, select

from musicstudio.creative_context import visual_direction
from musicstudio.language_catalog import LANGUAGE_NAMES
from musicstudio.media import new_job
from musicstudio.models import (
    Asset,
    CreativeInstruction,
    IdentityImagePlan,
    IdentityVersion,
    Job,
    Performer,
    CharacterReference,
    PerformerMember,
    Production,
)
from musicstudio.music import Input, Reconcile, budget, view
from musicstudio.production import audit, scoped
from musicstudio.providers import media_configuration
from musicstudio.security import ADMIN_ROLES, DB, Tenant
from musicstudio.storage import checksum, storage

router = APIRouter(prefix="/api/v1")


class PlanImages(Input):
    performance_style: Literal[
        "auto", "casual", "concert", "soulful", "romantic", "melody", "folk", "devotional", "energetic"
    ] = "auto"
    outfit_style: Literal[
        "auto", "modern", "concert", "traditional", "casual", "jam_session", "festive"
    ] = "auto"
    instructions: str = ""


class ApproveImages(Input):
    acknowledge_paid_operation: Literal[True]
    acknowledge_external_transfer: Literal[True]
    fictional_character_rights_reviewed: Literal[True]


def _default_wardrobe(
    gender: str,
    culture: str,
    region: str,
    country: str,
    seed: int,
    outfit_style: str = "auto",
) -> str:
    geo = f"{culture} {region} {country}".lower()
    is_south_asian = any(
        k in geo
        for k in (
            "india", "telugu", "tamil", "hindi", "kannada", "malayalam",
            "punjab", "bengal", "marathi", "gujarat", "south asian", "pakist", "sri lank",
        )
    )
    is_east_asian = any(
        k in geo for k in ("korea", "japan", "china", "chinese", "taiwan", "east asian")
    )
    style = outfit_style if outfit_style != "auto" else "modern"

    if style == "concert":
        if gender == "female":
            options = [
                "wearing a grand modest shimmering concert-stage embroidered evening gown with long sheer sleeves and full coverage, styled with luminous drop earrings, a delicate necklace, dainty bracelets, and a sparkling hair clip",
                "wearing a dramatic modest tailored velvet stage blazer with subtle metallic embroidery over a high-neck silk top, styled with delicate statement earrings, fine wrist bracelets, and sleek styled hair",
                "wearing a glamorous modest floor-length jewel-toned stage cape-gown with full shoulder coverage, styled with dainty pearl and gold jewelry and a tasteful hair accessory",
            ]
        elif gender == "male":
            options = [
                "wearing a grand tailored velvet concert-stage jacket with subtle embroidered lapels over a crisp black high-neck shirt, with a sleek metallic watch",
                "wearing a sharp modern sequined-trim stage blazer over a refined turtleneck, with a classic wristwatch",
            ]
        else:
            options = [
                "wearing a dramatic modest tailored stage blazer with subtle metallic accents over a high-neck silk top, with refined minimal jewelry",
            ]
    elif style == "traditional":
        if gender == "female":
            if is_south_asian:
                options = [
                    "wearing a grand traditional handwoven silk saree in rich festive tones with a modest high-neck elbow-sleeve embroidered blouse, styled with traditional gold jhumkas, delicate necklace, bangles, and flowers in the hair",
                    "wearing a royal modest traditional embroidered silk half-saree or lehenga with a full-sleeve blouse and neatly draped dupatta over both shoulders, styled with classic gold jewelry and a hair ornament",
                    "wearing a dignified traditional richly embroidered silk Anarkali suit with full sleeves and matching woven dupatta, styled with delicate gold earrings, necklace, and bangles",
                ]
            elif is_east_asian:
                options = [
                    "wearing an elegant traditional silk formal ensemble with refined floral embroidery and modest high collar, styled with delicate hair pins and pearl earrings",
                ]
            else:
                options = [
                    "wearing a dignified classic heritage formal gown with modest high neckline, refined embroidery, and timeless delicate jewelry",
                ]
        elif gender == "male":
            if is_south_asian:
                options = [
                    "wearing a regal traditional embroidered silk kurta with a tailored brocade Nehru vest and neatly draped stole, with a classic wristwatch",
                    "wearing a refined traditional ivory and gold silk sherwani with clean embroidery and a classic watch",
                ]
            else:
                options = [
                    "wearing classic formal heritage attire with a tailored waistcoat, crisp collared shirt, and classic wristwatch",
                ]
        else:
            options = [
                "wearing dignified traditional embroidered formal attire with modest full coverage and refined accessories",
            ]
    elif style == "casual":
        if gender == "female":
            options = [
                "wearing a stylish modest smart-casual light denim or linen jacket over a soft high-neck cotton top, styled with a dainty chain necklace, subtle bracelets, and a cute hair clip",
                "wearing a cozy modest pastel knit cardigan over a crisp collared blouse, styled with tiny stud earrings, a delicate bracelet, and soft natural waves",
                "wearing a chic relaxed modern printed tunic with three-quarter sleeves, styled with a delicate pendant, fine wrist bracelets, and a minimal hair pin",
            ]
        elif gender == "male":
            options = [
                "wearing a clean smart-casual structured linen overshirt over a fitted crew-neck tee, with a casual leather-strap watch",
                "wearing a relaxed modern knit pullover over a crisp collared shirt, with a sleek wristwatch",
            ]
        else:
            options = [
                "wearing a stylish modest casual overshirt over a soft high-neck knit top, with minimal accessories",
            ]
    elif style == "jam_session":
        if gender == "female":
            options = [
                "wearing a relaxed studio jam-session boho-chic embroidered cotton tunic with full sleeves, styled with dainty layered bracelets, a delicate pendant necklace, and a cute hair clip",
                "wearing a cozy artistic textured knit sweater in warm earthy tones with rolled three-quarter sleeves, styled with delicate hoop earrings, fine wrist bracelets, and soft styled hair",
                "wearing a relaxed linen button-up shirt layered over a modest high-neck top, styled with subtle gold jewelry and a tasteful hair accessory",
            ]
        elif gender == "male":
            options = [
                "wearing a relaxed studio acoustic-session soft flannel or textured linen overshirt over a clean crew-neck tee, with a classic leather-strap watch",
                "wearing a comfortable fine-knit crew-neck sweater in warm studio tones with sleeves neatly pushed to forearms, with a sleek wristwatch",
            ]
        else:
            options = [
                "wearing a relaxed artistic studio-session textured linen jacket over a modest knit top, with minimal jewelry",
            ]
    elif style == "festive":
        if gender == "female":
            options = [
                "wearing a luminous festive modest embroidered silk Indo-western cape-gown with full sleeves, styled with delicate gold jhumkas, a fine necklace, dainty bangles, and a festive hair clip",
                "wearing a grand festive pastel embroidered Anarkali gown with three-quarter sleeves and shimmering border, styled with pearl and gold jewelry and a cute hair ornament",
            ]
        elif gender == "male":
            options = [
                "wearing a grand festive embroidered bandhgala jacket in rich jewel tones with a sleek watch",
                "wearing a festive tailored silk Nehru jacket over a crisp embroidered kurta, with a classic wristwatch",
            ]
        else:
            options = [
                "wearing a luminous festive embroidered tailored jacket over a modest silk top, with refined jewelry",
            ]
    else:  # modern (default)
        if gender == "female":
            if is_south_asian:
                options = [
                    "wearing a refined contemporary Indo-western embroidered long jacket over a high-neck silk tunic, styled with delicate gold earrings, dainty bangles, and a sleek hair pin",
                    "wearing a grand modest floor-length pastel designer Anarkali gown with delicate zari embroidery and three-quarter sleeves, styled with a dainty pearl necklace, delicate bracelets, and a cute hair clip",
                    "wearing a chic modern tailored cream blazer over a high-neck satin blouse, styled with a delicate pendant necklace, fine gold bracelets, and subtle pearl studs",
                    "wearing a stylish contemporary embroidered silk kurta with full sleeves and a neatly draped sheer dupatta over both shoulders, styled with a delicate gold necklace, cute bangles, and a minimal hair accessory",
                    "wearing an elegant modest modern pleated midi dress in rich jewel tones with three-quarter sleeves, styled with a fine chain necklace, dainty wrist bracelet, and a tasteful hair clip",
                ]
            elif is_east_asian:
                options = [
                    "wearing a chic modern Seoul-style tailored tweed jacket over a high-neck silk blouse, styled with delicate pearl earrings, a dainty bracelet, and a cute hair clip",
                    "wearing an elegant modest contemporary pastel midi dress with three-quarter sleeves, styled with a dainty pendant necklace, fine wrist bracelet, and soft styled hair",
                    "wearing a refined modern belted designer coat over a fine knit turtleneck, styled with subtle gold jewelry and a sleek hair pin",
                ]
            else:
                options = [
                    "wearing a chic modern tailored designer blazer over a refined high-neck silk blouse, styled with a delicate pendant necklace, dainty bracelets, and a cute hair clip",
                    "wearing a grand modest contemporary evening midi dress with three-quarter sleeves and subtle shimmer, styled with delicate drop earrings, a fine chain necklace, and a tasteful hair accessory",
                    "wearing an elegant modern fine-knit cashmere sweater paired with a tailored high-waisted skirt, styled with a delicate layered necklace, dainty wrist bracelet, and a cute hair pin",
                    "wearing a stylish contemporary structured coat-dress with a modest collar and refined belt, styled with delicate jewelry and a subtle hair clip",
                ]
        elif gender == "male":
            if is_south_asian:
                options = [
                    "wearing a sharp modern tailored Nehru jacket over a crisp long-sleeve linen shirt, with a sleek wristwatch",
                    "wearing a stylish contemporary slim-fit blazer over a refined fine-knit turtleneck, with a classic watch",
                    "wearing an elegant modern minimalist bandhgala jacket with clean tailoring and a sleek wristwatch",
                    "wearing a refined casual-luxe button-down shirt under a structured modern jacket, with a sleek watch",
                ]
            else:
                options = [
                    "wearing a sharp modern tailored blazer over a crisp collared shirt, with a sleek wristwatch",
                    "wearing a stylish contemporary structured jacket over a refined knit turtleneck, with a classic watch",
                    "wearing a refined modern tailored suit jacket with a crisp button-down shirt, with a sleek wristwatch",
                    "wearing a polished contemporary cashmere sweater over a crisp collared shirt, with a classic watch",
                ]
        else:
            options = [
                "wearing a modest, tailored modern contemporary designer jacket over a high-neck top, with tasteful minimal jewelry",
                "wearing a refined contemporary structured blazer over a fine knit turtleneck, with a sleek watch",
            ]
    return options[seed % len(options)]


def members_for(db, artist):
    return [
        {
            "member_id": str(member.id),
            "name": member.name,
            "role": member.role,
            "gender": member.gender,
            "age": member.age or (25 if member.gender == "female" else 27 if member.gender == "male" else 26),
            "performance_mode": member.performance_mode,
            "instruments": member.instruments,
        }
        for member in db.scalars(
            select(PerformerMember)
            .where(PerformerMember.performer_id == artist.id)
            .order_by(PerformerMember.id)
        )
    ]


def inspect_members(artist, members):
    if artist.status == "identity_approved":
        raise HTTPException(
            409, "Identity is already approved; use production image generation to preserve its references"
        )
    if not 1 <= len(members) <= 16:
        raise HTTPException(422, "Bootstrap image plans support one to sixteen characters")


@router.post("/performers/{performer_id}/image-plans", status_code=201)
def plan(
    performer_id: uuid.UUID,
    data: PlanImages,
    db: DB,
    access: Tenant,
    idempotency_key: Annotated[str, Header(min_length=8, max_length=100)],
):
    access.require()
    artist = scoped(db, Performer, performer_id, access, True)
    members = members_for(db, artist)
    inspect_members(artist, members)
    if len(data.instructions) > 6000:
        raise HTTPException(422, "Additional instructions must fit 6000 characters")
    try:
        route, _, provider, fingerprint = media_configuration("image")
    except (ValueError, RuntimeError) as error:
        raise HTTPException(503, str(error)) from None
    if route.platform != "openai" and not (route.platform == "fal" and route.model == "fal-ai/z-image/turbo"):
        raise HTTPException(
            422,
            "New identities need OpenAI or fal-ai/z-image/turbo text-to-image",
        )
    key = checksum((str(access.workspace_id) + ":identity-images:" + idempotency_key).encode())
    existing = db.scalar(select(IdentityImagePlan).where(IdentityImagePlan.idempotency_key == key))
    if existing:
        if (
            str(existing.performer_id) != str(performer_id)
            or existing.payload["request"] != data.model_dump()
        ):
            raise HTTPException(409, "Idempotency key already used for another image plan")
        return view(existing)
    instruction = db.scalar(
        select(CreativeInstruction)
        .where(CreativeInstruction.performer_id == artist.id)
        .order_by(CreativeInstruction.version.desc())
        .limit(1)
    )
    is_solo = len(members) == 1
    context = {
        "name": artist.name,
        "languages": artist.languages,
        "language_names": [LANGUAGE_NAMES.get(code.split("-")[0], code) for code in artist.languages],
        "culture": artist.culture,
        "region": artist.region,
        "country": getattr(artist, "country", ""),
        "ethnicity": getattr(artist, "ethnicity", ""),
        "artist_instructions": instruction.instruction_text if instruction else "",
        "production_instructions": data.instructions,
        "production_format": "solo_portrait" if is_solo else "jam_session",
    }
    identifier = uuid.uuid4()
    wardrobe_index = (
        db.scalar(
            select(func.count())
            .select_from(IdentityImagePlan)
            .where(IdentityImagePlan.workspace_id == access.workspace_id)
        )
        or 0
    )
    direction = visual_direction(context, identifier, data.performance_style)
    task = (
        "Create one clear, high-resolution master character portrait of this original fictional adult artist. "
        "Show a clear front or three-quarter face and upper body, flattering luminous lighting, a refined uncluttered "
        "background matching the artist's culture, gender, role and style, and authentic wardrobe/details. "
        "No captions, watermarks, celebrity likenesses or copied branding."
        if is_solo
        else "Create one cinematic wide master jam-session image of original fictional adult musicians. Spread the cast across a spacious setting with generous visible gaps between every artist, their seating and instruments. Move the camera back to fit everyone comfortably with room around the group. Never crowd, tightly cluster, overlap, obscure, crop out or squeeze artists together. Show every listed member exactly once with clearly visible distinct charming cute attractive photogenic faces and slim, slender builds (unless specified otherwise in instructions), in left-to-right cast order. This spacious layout is required in studios, concerts, casual sessions and every other setting. No captions, watermarks, celebrity likenesses or copied branding."
    )
    scene = {
        "task": task,
        "cast": [{**member, "position_from_left": index + 1} for index, member in enumerate(members)],
        "context": context,
        "visual_direction": direction,
        "wardrobe_setting_seating": "Use the selected culture, region, gender, role, musical style and explicit creative instructions to choose modest, fully covered modern contemporary designer clothing (such as tailored blazers, chic blouses, modest contemporary dresses, crisp shirts, and sweaters, with delicate neck, wrist, and hair accessories) by default, along with a fitting backdrop, seating and instruments. Only show instruments if the artist plays them. This is a draft requiring human review.",
        "background_aesthetic": "Elegant, artistic, beautiful, bright, aesthetic and thoughtfully luxurious surroundings: refined materials, curated decor, a spacious uncluttered backdrop, luminous flattering lighting and clearly visible faces. Adapt to the selected culture, song style and setting; preserve musical mood through lighting color and expression without making the scene dark or cramped. User creative instructions refine these defaults.",
    }
    if len(json.dumps(scene, ensure_ascii=False)) > 24000:
        raise HTTPException(422, "Reduce the cast or creative instructions to fit the image prompt limit")
    unit = int(
        (Decimal(provider["usd_per_generation"]) * 1000000).to_integral_value(
            rounding=ROUND_CEILING
        )
    )
    is_zimage = route.platform == "fal"
    if is_solo:
        image_costs = [unit]
        image_sizes = [{"width": 768, "height": 1024}] if is_zimage else []
        quality = "768x1024 portrait · 8 steps" if is_zimage else "high"
        cost_note = (
            "fal Z-Image Turbo: $0.005 per megapixel. Reserve covers one megapixel for the solo character portrait. Prompt expansion disabled. Reconcile actual provider billing."
            if is_zimage
            else "Budget reserve uses the configured per-image estimate with no markup or multiplier. Actual token-based provider charges vary; reconcile provider usage after generation."
        )
    else:
        image_costs = [unit * (2 if is_zimage else 1), *([unit] * len(members))]
        image_sizes = (
            [{"width": 1920, "height": 1024}, *([{"width": 768, "height": 1024}] * len(members))]
            if is_zimage
            else []
        )
        quality = "1920x1024 wide master · 768x1024 portraits · 8 steps" if is_zimage else "high"
        cost_note = (
            "fal Z-Image Turbo: $0.005 per megapixel. Reserve covers two megapixels for the wide master and one megapixel per portrait. Prompt expansion disabled. Reconcile actual provider billing."
            if is_zimage
            else "Budget reserve uses the configured per-image estimate with no markup or multiplier. Actual token-based provider charges vary; reconcile provider usage after generation."
        )
    payload = {
        "request": data.model_dump(),
        "members": members,
        "context": context,
        "group_prompt": (
            (
                f"Editorial portrait photograph of a single original fictional"
                f"{' ' + artist.culture if artist.culture else ''}"
                f" {members[0].get('age') or (25 if members[0].get('gender') == 'female' else 27 if members[0].get('gender') == 'male' else 26)}-year-old{' ' + getattr(artist, 'ethnicity', '') if getattr(artist, 'ethnicity', '') else ''}{' (' + ', '.join(x for x in [artist.region, getattr(artist, 'country', '')] if x) + ')' if (artist.region or getattr(artist, 'country', '')) else ''} "
                f"{ {'female': 'woman', 'male': 'man', 'non_binary': 'non-binary person'}.get(members[0].get('gender', 'unspecified'), 'person') } "
                f"{ {'vocal': 'singer', 'instrumental': 'musician', 'both': 'singer and musician', 'character': 'film character artist'}.get(members[0].get('performance_mode', 'vocal'), members[0].get('role', 'artist')) }"
                f"{', with ' + ', '.join(members[0]['instruments']) if members[0].get('instruments') and members[0].get('performance_mode') in {'instrumental', 'both'} else ''}. "
                f"Strictly one person in frame, centered, charming cute attractive photogenic face with warm natural expression and a slim, slender build (unless specified otherwise in instructions), clear front or three-quarter face and upper body, "
                f"{_default_wardrobe(members[0].get('gender', 'unspecified'), artist.culture, artist.region, getattr(artist, 'country', ''), wardrobe_index, data.outfit_style)}, matching the {direction['style']} mood, fully modest and dignified with complete coverage, "
                f"luminous flattering studio lighting, clean uncluttered background, shallow depth of field, "
                f"photorealistic high-resolution portrait. No other people, no crowd, no text, no letters, no logos, no watermarks."
                f"{' ' + ' '.join(x.strip() for x in [context['artist_instructions'], context['production_instructions']] if x and x.strip()) if (context['artist_instructions'] or context['production_instructions']) else ''}"
            )
            if is_solo
            else json.dumps(scene, ensure_ascii=False)
        ),
        "solo_portrait_only": is_solo,
        "quality": quality,
        "image_sizes": image_sizes,
        "image_estimates_microusd": image_costs,
        "resolved_style": direction["style"],
        "character_count": len(members),
        "image_count": len(image_costs),
        "unit_estimate_microusd": unit,
        "cost_note": cost_note,
    }
    row = IdentityImagePlan(
        id=identifier,
        performer_id=artist.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        idempotency_key=key,
        provider=provider,
        fingerprint=fingerprint,
        payload=payload,
        estimate_microusd=sum(image_costs),
    )
    db.add(row)
    db.flush()
    audit(db, access, "identity.images_planned", row.id)
    db.commit()
    return view(row)


@router.get("/performers/{performer_id}/image-plans")
def plans(performer_id: uuid.UUID, db: DB, access: Tenant, offset: int = Query(0, ge=0)):
    scoped(db, Performer, performer_id, access)
    return [
        view(row)
        for row in db.scalars(
            select(IdentityImagePlan)
            .where(
                IdentityImagePlan.performer_id == performer_id,
                IdentityImagePlan.workspace_id == access.workspace_id,
            )
            .order_by(IdentityImagePlan.created_at.desc())
            .offset(offset)
            .limit(12)
        )
    ]


@router.post("/identity-image-plans/{plan_id}/approve")
def approve(plan_id: uuid.UUID, data: ApproveImages, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    initial = scoped(db, IdentityImagePlan, plan_id, access)
    artist = scoped(db, Performer, initial.performer_id, access, True)
    row = scoped(db, IdentityImagePlan, plan_id, access, True)
    if row.status != "proposed":
        return view(row)
    current = members_for(db, artist)
    inspect_members(artist, current)
    if current != row.payload["members"]:
        raise HTTPException(409, "Member details changed; create a fresh image plan")
    busy = db.scalar(
        select(IdentityImagePlan.id).where(
            IdentityImagePlan.performer_id == artist.id,
            IdentityImagePlan.status.in_(["approved", "running", "needs_reconciliation"]),
        )
    )
    if busy:
        raise HTTPException(409, "Finish or reconcile the existing band-image plan first")
    try:
        _, _, current_provider, fingerprint = media_configuration("image")
    except (ValueError, RuntimeError) as error:
        raise HTTPException(503, str(error)) from None
    if row.fingerprint != fingerprint:
        raise HTTPException(409, "Image provider settings changed; create a fresh image plan")
    configured_unit = int(
        (Decimal(current_provider["usd_per_generation"]) * 1000000).to_integral_value(rounding=ROUND_CEILING)
    )
    if row.payload["unit_estimate_microusd"] != configured_unit:
        raise HTTPException(409, "Image estimate changed; create a fresh image plan before approving")
    funds = budget(db, access.workspace_id)
    if funds.spent_microusd + funds.reserved_microusd + row.estimate_microusd > funds.limit_microusd:
        raise HTTPException(
            409, "Insufficient workspace budget; increase the spending limit before approving"
        )
    # Remove previous unapproved image plans and draft identity versions when regenerating.
    prior_plans = db.scalars(
        select(IdentityImagePlan).where(
            IdentityImagePlan.performer_id == artist.id,
            IdentityImagePlan.workspace_id == access.workspace_id,
            IdentityImagePlan.id != row.id,
        )
    ).all()
    for prior in prior_plans:
        prior_identity = db.get(IdentityVersion, prior.identity_id) if prior.identity_id else None
        if prior_identity and prior_identity.status == "approved":
            continue
        if prior_identity and db.scalar(
            select(Production.id).where(Production.identity_version_id == prior_identity.id).limit(1)
        ):
            continue
        remaining = int((prior.checkpoint or {}).get("reserved_remaining") or 0)
        if remaining > 0:
            funds.reserved_microusd = max(0, funds.reserved_microusd - remaining)
        db.delete(prior)
        db.flush()
        if prior_identity:
            db.execute(
                delete(CharacterReference).where(
                    CharacterReference.identity_version_id == prior_identity.id
                )
            )
            db.delete(prior_identity)
            db.flush()
    funds.reserved_microusd += row.estimate_microusd
    version = (
        db.scalar(select(func.max(IdentityVersion.version)).where(IdentityVersion.performer_id == artist.id))
        or 0
    ) + 1
    identity = IdentityVersion(
        performer_id=artist.id,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
        version=version,
        members=current,
    )
    db.add(identity)
    db.flush()
    row.identity_id = identity.id
    row.approved_by_user_id = access.user_id
    row.status = "approved"
    row.checkpoint = {
        "completed": [],
        "reserved_remaining": row.estimate_microusd,
        "approval": data.model_dump(),
    }
    new_job(db, access, "identity_images", {"plan_id": str(row.id)}, row.id)
    audit(db, access, "identity.images_approved", row.id)
    db.commit()
    return view(row)


def stop_plan(db, row, message):
    if row.status not in {"approved", "running"}:
        return
    if row.checkpoint.get("sent_index") is not None:
        row.status = "needs_reconciliation"
    else:
        funds = budget(db, row.workspace_id)
        funds.reserved_microusd -= row.checkpoint.get("reserved_remaining", 0)
        row.checkpoint = {**row.checkpoint, "reserved_remaining": 0}
        row.status = "failed"
    row.error = message


@router.post("/identity-image-plans/{plan_id}/reconcile")
def reconcile(plan_id: uuid.UUID, data: Reconcile, db: DB, access: Tenant):
    access.require(ADMIN_ROLES)
    row = scoped(db, IdentityImagePlan, plan_id, access, True)
    job = scoped(db, Job, row.id, access, True)
    if row.status not in {"needs_reconciliation", "needs_review"} or job.status == "running":
        raise HTTPException(409, "Only stopped or completed plans can be reconciled")
    funds = budget(db, access.workspace_id)
    previous = (
        row.actual_microusd
        if row.actual_microusd is not None
        else sum(row.payload.get("image_estimates_microusd", [row.payload["unit_estimate_microusd"]] * row.payload["image_count"])[:len(row.checkpoint.get("completed", []))])
    )
    funds.spent_microusd += data.actual_microusd - previous
    funds.reserved_microusd -= row.checkpoint.get("reserved_remaining", 0)
    row.actual_microusd = data.actual_microusd
    row.checkpoint = {**row.checkpoint, "reserved_remaining": 0, "billing_evidence": data.evidence}
    if row.status == "needs_reconciliation":
        row.status = "reconciled"
    audit(db, access, "identity.images_reconciled", row.id)
    db.commit()
    return view(row)


@router.get("/identity-image-plans/{plan_id}/preview")
def preview(plan_id: uuid.UUID, db: DB, access: Tenant):
    row = scoped(db, IdentityImagePlan, plan_id, access)
    if not row.group_asset_id:
        raise HTTPException(409, "Main image is not ready yet")
    asset = scoped(db, Asset, row.group_asset_id, access)
    data = storage().get(asset.logical_key)
    if checksum(data) != asset.checksum:
        raise HTTPException(409, "Main image failed integrity verification")
    with Image.open(io.BytesIO(data)) as image:
        image.thumbnail((1200, 800))
        output = io.BytesIO()
        image.convert("RGB").save(output, format="JPEG", quality=88)
    return Response(
        output.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "private, no-store"}
    )


@router.post("/identity-image-plans/{plan_id}/resume")
def resume(plan_id: uuid.UUID, db: DB, access: Tenant):
    from azure.core.exceptions import ResourceNotFoundError

    access.require(ADMIN_ROLES)
    row = scoped(db, IdentityImagePlan, plan_id, access, True)
    job = scoped(db, Job, plan_id, access, True)
    index = row.checkpoint.get("sent_index")
    if row.status != "needs_reconciliation" or job.status == "running" or index is None:
        raise HTTPException(409, "Only a stopped plan with a saved response can resume")
    try:
        result = storage().get(f"workspaces/{row.workspace_id}/identity-images/{row.id}/{index}.png")
    except (FileNotFoundError, ResourceNotFoundError):
        raise HTTPException(
            409, "No saved image response exists; inspect billing and reconcile before another paid plan"
        ) from None
    with Image.open(io.BytesIO(result)) as image:
        image.verify()
    try:
        _, _, _, fingerprint = media_configuration("image")
    except (ValueError, RuntimeError) as error:
        raise HTTPException(503, str(error)) from None
    if fingerprint != row.fingerprint:
        raise HTTPException(409, "Original image configuration must be restored before resuming")
    row.status = "running"
    row.error = None
    job.status = "queued"
    job.created_by_user_id = access.user_id
    job.attempts = 0
    job.error = None
    job.lease_until = None
    job.next_dispatch_at = func.now()
    audit(db, access, "identity.images_resumed_saved_result", row.id)
    db.commit()
    return view(row)
