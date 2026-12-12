"""One paid image per invocation, with durable sent/result checkpoints."""

import io
import tempfile
import uuid
from pathlib import Path

import httpx
from azure.core.exceptions import ResourceNotFoundError
from PIL import Image
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.identity_images import stop_plan
from musicstudio.media_jobs import save_asset
from musicstudio.media_providers import (
    download_media,
    poll_fal,
    submit_fal,
    submit_image_openai,
    zimage_request,
)
from musicstudio.models import Asset, CharacterReference, IdentityImagePlan, Job, Membership
from musicstudio.music import budget
from musicstudio.music_generation_jobs import JobPending
from musicstudio.music_jobs import TerminalJobError
from musicstudio.providers import media_configuration, provider_config
from musicstudio.security import ADMIN_ROLES, authorized_job
from musicstudio.storage import storage


def authorized(db, job, attempt):
    db.refresh(job)
    role = db.scalar(
        select(Membership.role).where(
            Membership.workspace_id == job.workspace_id, Membership.user_id == job.created_by_user_id
        )
    )
    return (
        job.status == "running"
        and job.attempts == attempt
        and authorized_job(db, job)
        and role in ADMIN_ROLES
    )


def identity_images_job(identifier, attempt):
    with Session(engine()) as db, tempfile.TemporaryDirectory(prefix="studio-identity-") as directory:
        job = db.get(Job, identifier)
        row = db.scalar(select(IdentityImagePlan).where(IdentityImagePlan.id == identifier).with_for_update())
        if row.status == "needs_review":
            return {"identity_id": str(row.identity_id), "group_asset_id": str(row.group_asset_id)}
        if row.status not in {"approved", "running"}:
            raise TerminalJobError("Identity image plan is not approved or needs billing reconciliation")
        try:
            if not authorized(db, job, attempt):
                raise TerminalJobError("Image approval authorization revoked")
            route, key, _, fingerprint = media_configuration("image")
            if fingerprint != row.fingerprint:
                raise TerminalJobError("Image settings changed; create a fresh plan")
            completed = row.checkpoint.get("completed", [])
            index = len(completed)
            if index >= row.payload["image_count"]:
                row.status = "needs_review"
                db.commit()
                return {"identity_id": str(row.identity_id)}
            asset_id = uuid.uuid5(row.id, "image-" + str(index))
            logical = f"workspaces/{row.workspace_id}/identity-images/{row.id}/{index}.png"
            try:
                result = storage().get(logical)
            except (FileNotFoundError, ResourceNotFoundError):
                result = None
            if result is None:
                if row.checkpoint.get("sent_index") is not None and not row.checkpoint.get("fal_task"):
                    raise TerminalJobError(
                        "Image response is uncertain; inspect provider billing before another paid request"
                    )
                refs = []
                prompt = row.payload["group_prompt"]
                if index:
                    member = row.payload["members"][index - 1]
                    group = db.get(Asset, row.group_asset_id)
                    refs = [storage().get(group.logical_key)]
                    prompt = (
                        "Using the provided jam-session image, create a single master portrait of precisely the musician "
                        f"at position {index} from the left: {member['name']}, role {member['role']}, "
                        f"instruments {member['instruments']}. Preserve that exact face, age, hairstyle, skin tone, "
                        "body proportions and clothing; do not design a replacement character. Show only this musician, "
                        "clear front/three-quarter face and upper body, neutral unobtrusive background, no text. "
                        "The group image is the identity source. Original fictional performer; human matching review required."
                    )
                if not authorized(db, job, attempt):
                    raise TerminalJobError("Authorization revoked before the image request")
                row.status = "running"
                row.checkpoint = {**row.checkpoint, "sent_index": index}
                db.commit()
                try:
                    if route.platform == "openai":
                        result = submit_image_openai(key, route.model, prompt, refs, quality="high")
                    else:
                        endpoint, body = zimage_request(prompt, refs, row.payload["image_sizes"][index])
                        task_id = row.checkpoint.get("fal_task")
                        if not task_id:
                            task_id = submit_fal(key, endpoint, body)
                            row.checkpoint = {**row.checkpoint, "fal_task": task_id, "fal_endpoint": endpoint}
                            db.commit()
                        response = poll_fal(key, endpoint, task_id)
                        if response is None:
                            raise JobPending("Waiting for approved fal image")
                        output = Path(directory) / "fal-result.png"
                        download_media(response["images"][0]["url"], provider_config().platforms["fal"].media_hosts, output, limit=32 * 1024 * 1024)
                        result = output.read_bytes()
                except httpx.HTTPStatusError as error:
                    if error.response.status_code in {400, 401, 403, 404, 413, 422, 429} and not row.checkpoint.get("fal_task"):
                        row.checkpoint = {**row.checkpoint, "sent_index": None}
                        db.commit()
                        raise TerminalJobError(
                            f"Image provider rejected the request (HTTP {error.response.status_code}); check credentials, model access and account limits"
                        ) from None
                    raise
                # Keep the known result before any further processing. A retry can import
                # this exact object without another paid POST, even after a worker crash.
                storage().put(logical, result)
            with Image.open(io.BytesIO(result)) as image:
                if image.width * image.height > 32_000_000:
                    raise TerminalJobError("Generated image exceeded the safe pixel limit")
                image.verify()
            output = Path(directory) / "image.png"
            output.write_bytes(result)
            if not db.get(Asset, asset_id):
                save_asset(db, job, output, logical, asset_id, "image/png", "identity-image-generation")
            solo_only = bool(row.payload.get("solo_portrait_only"))
            if index == 0:
                row.group_asset_id = asset_id
            if index > 0 or solo_only:
                member = row.payload["members"][0 if solo_only else index - 1]
                existing = db.scalar(
                    select(CharacterReference).where(
                        CharacterReference.identity_version_id == row.identity_id,
                        CharacterReference.member_id == uuid.UUID(member["member_id"]),
                        CharacterReference.view == "master_portrait",
                    )
                )
                if existing and existing.asset_id != asset_id:
                    raise TerminalJobError(
                        "A manually uploaded master already occupies this member; reconcile this known generated result"
                    )
                if not existing:
                    db.add(
                        CharacterReference(
                            id=uuid.uuid5(row.id, "reference-" + str(index)),
                            identity_version_id=row.identity_id,
                            member_id=uuid.UUID(member["member_id"]),
                            asset_id=asset_id,
                            workspace_id=row.workspace_id,
                            created_by_user_id=job.created_by_user_id,
                            view="master_portrait",
                            permission_evidence="Original fictional AI character; externally generated under explicitly approved image plan "
                            + str(row.id)
                            + ". Human group/portrait match review required.",
                        )
                    )
            funds = budget(db, row.workspace_id)
            unit = row.payload.get("image_estimates_microusd", [row.payload["unit_estimate_microusd"]] * row.payload["image_count"])[index]
            funds.reserved_microusd -= unit
            funds.spent_microusd += unit
            row.checkpoint = {
                **row.checkpoint,
                "completed": [*completed, {"index": index, "asset_id": str(asset_id)}],
                "sent_index": None,
                "fal_task": None,
                "fal_endpoint": None,
                "reserved_remaining": row.checkpoint["reserved_remaining"] - unit,
            }
            row.error = None
            row.status = "needs_review" if index + 1 == row.payload["image_count"] else "running"
            db.commit()
            if row.status == "needs_review":
                return {
                    "identity_id": str(row.identity_id),
                    "group_asset_id": str(row.group_asset_id),
                    "image_count": index + 1,
                }
            raise JobPending("Next approved character image")
        except JobPending:
            raise
        except Exception as error:
            db.rollback()
            row = db.scalar(
                select(IdentityImagePlan).where(IdentityImagePlan.id == identifier).with_for_update()
            )
            message = (
                str(error)
                if isinstance(error, TerminalJobError)
                else "Image response or processing interrupted; inspect provider billing and stored results before creating another paid plan"
            )
            stop_plan(db, row, message)
            db.commit()
            raise TerminalJobError(message) from None
