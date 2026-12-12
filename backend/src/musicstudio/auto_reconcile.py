"""Automatic API-driven billing reconciliation and provider balance lookup."""

from __future__ import annotations

import httpx
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.media_providers import poll_fal
from musicstudio.models import (
    CreativePlan,
    IdentityImagePlan,
    Job,
    LyricsGeneration,
    MediaGeneration,
    MusicGeneration,
    SongVideo,
)
from musicstudio.providers import provider_config
from musicstudio.songwriting import charge


def _openai_response_usage(api_key: str, response_id: str) -> tuple[int, int] | None:
    if not api_key or not response_id:
        return None
    try:
        with httpx.Client(timeout=10, follow_redirects=False) as client:
            r = client.get(
                f"https://api.openai.com/v1/responses/{response_id}",
                headers={"Authorization": f"Bearer {api_key}"},
            )
            if r.status_code != 200:
                return None
            data = r.json()
            if data.get("status") != "completed":
                return None
            usage = data.get("usage") or {}
            return int(usage.get("input_tokens") or 0), int(usage.get("output_tokens") or 0)
    except Exception:
        return None


def fetch_provider_balances() -> dict[str, dict]:
    """Best-effort live credit/balance check for providers whose API keys expose balances."""
    balances: dict[str, dict] = {}
    try:
        cfg = provider_config()
    except Exception:
        return balances

    musicapi_key = cfg.platforms.get("musicapi").api_key if "musicapi" in cfg.platforms else ""
    if musicapi_key:
        try:
            with httpx.Client(timeout=8, follow_redirects=False) as client:
                r = client.get(
                    "https://api.musicapi.ai/api/v1/get-credits",
                    headers={"Authorization": f"Bearer {musicapi_key}"},
                )
                if r.status_code == 200:
                    data = r.json()
                    credits = data.get("credits")
                    extra = data.get("extra_credits")
                    if credits is not None or extra is not None:
                        balances["musicapi"] = {
                            "credits": credits,
                            "extra_credits": extra,
                        }
        except Exception:
            pass

    eleven_key = cfg.platforms.get("elevenlabs").api_key if "elevenlabs" in cfg.platforms else ""
    if eleven_key:
        try:
            with httpx.Client(timeout=8, follow_redirects=False) as client:
                r = client.get(
                    "https://api.elevenlabs.io/v1/user/subscription",
                    headers={"xi-api-key": eleven_key},
                )
                if r.status_code == 200:
                    data = r.json()
                    if "character_limit" in data:
                        balances["elevenlabs"] = {
                            "character_count": data.get("character_count"),
                            "character_limit": data.get("character_limit"),
                        }
        except Exception:
            pass

    return balances


def _estimate_actual_via_api(row, cp: dict) -> tuple[int, str]:
    """Query provider API when a remote task/response ID exists; otherwise $0 for uncompleted calls."""
    try:
        cfg = provider_config()
    except Exception:
        cfg = None

    response_id = cp.get("response_id")
    if response_id and cfg and "openai" in cfg.platforms and cfg.platforms["openai"].api_key:
        usage = _openai_response_usage(cfg.platforms["openai"].api_key, str(response_id))
        if usage is not None and getattr(row, "provider", None):
            actual = charge(usage[0], usage[1], row.provider)
            return actual, f"Auto-reconciled from OpenAI response {response_id} ({usage[0]} in / {usage[1]} out tokens)"

    fal_task = cp.get("fal_task")
    fal_endpoint = cp.get("fal_endpoint")
    if fal_task and fal_endpoint and cfg and "fal" in cfg.platforms and cfg.platforms["fal"].api_key:
        try:
            res = poll_fal(cfg.platforms["fal"].api_key, str(fal_endpoint), str(fal_task))
            if res is not None:
                unit = 0
                payload = getattr(row, "payload", None) or {}
                if "unit_estimate_microusd" in payload:
                    unit = int(payload["unit_estimate_microusd"])
                elif hasattr(row, "estimate_microusd"):
                    unit = int(row.estimate_microusd or 0)
                return unit, f"Auto-reconciled completed fal task {fal_task}"
        except Exception:
            return 0, f"Auto-reconciled failed fal task {fal_task} ($0)"

    return 0, "Auto-reconciled uncompleted provider request ($0)"


def reconcile_workspace(db: Session, workspace_id, include_balances: bool = False) -> dict:
    """Automatically reconcile all stopped needs_reconciliation records for a workspace."""
    from musicstudio.music import budget, view

    funds = budget(db, workspace_id)
    models = [
        CreativePlan,
        IdentityImagePlan,
        LyricsGeneration,
        MusicGeneration,
        MediaGeneration,
        SongVideo,
    ]
    reconciled_count = 0

    for model in models:
        rows = db.scalars(
            select(model)
            .where(model.workspace_id == workspace_id, model.status == "needs_reconciliation")
            .with_for_update()
        ).all()
        for row in rows:
            job = db.get(Job, row.id)
            if job and job.status == "running":
                continue
            cp = dict(getattr(row, "checkpoint", None) or {})
            remaining = int(cp.get("reserved_remaining") or cp.get("remaining") or 0)
            actual, evidence = _estimate_actual_via_api(row, cp)

            if remaining > 0:
                funds.reserved_microusd = max(0, funds.reserved_microusd - remaining)
            if actual > 0:
                funds.spent_microusd += actual

            if hasattr(row, "actual_microusd"):
                row.actual_microusd = (int(row.actual_microusd or 0) + actual) if model is IdentityImagePlan else actual
            row.status = "reconciled"
            if "reserved_remaining" in cp:
                cp["reserved_remaining"] = 0
            if "remaining" in cp:
                cp["remaining"] = 0
            cp["sent"] = False
            cp["sent_index"] = None
            cp["auto_reconciled"] = True
            cp["billing_evidence"] = evidence
            row.checkpoint = cp
            reconciled_count += 1

    if reconciled_count > 0:
        db.commit()

    result = {
        "reconciled_count": reconciled_count,
        "budget": view(funds),
    }
    if include_balances:
        result["provider_balances"] = fetch_provider_balances()
    return result

