"""Durable, workspace-scoped copies of actual outgoing model requests; no auth headers."""

import json
import uuid
from contextlib import contextmanager
from contextvars import ContextVar
from urllib.parse import urlsplit

from fastapi import APIRouter, Query
from fastapi.responses import Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.models import Job, ModelCall
from musicstudio.security import DB, Tenant
from musicstudio.storage import checksum, storage

model_job = ContextVar("model_job", default=None)
router = APIRouter(prefix="/api/v1")


def summarize(value):
    if isinstance(value, dict):
        return {k: summarize(v) for k, v in value.items()}
    if isinstance(value, list):
        return [summarize(v) for v in value]
    if isinstance(value, str) and (value.startswith("data:") or len(value) > 32000):
        return {"stored_in_request_body": True, "characters": len(value), "sha256": checksum(value.encode())}
    return value


def send_model(client, url, *, stream=False, **kwargs):
    request = client.build_request("POST", url, **kwargs)
    body = request.read()
    identifier = None
    job_id = model_job.get()
    if job_id:
        with Session(engine()) as db:
            job = db.get(Job, job_id)
            identifier = uuid.uuid4()
            logical = f"workspaces/{job.workspace_id}/model-inputs/{identifier}.bin"
            digest = storage().put(logical, body)
            try:
                summary = summarize(json.loads(body))
            except (ValueError, UnicodeDecodeError):
                summary = {
                    "format": "multipart",
                    "fields": summarize(kwargs.get("data", {})),
                    "files": multipart_files(kwargs.get("files", [])),
                    "note": "Full text fields and reference-image bytes are saved in the request body download.",
                }
            host = urlsplit(url).hostname
            platform = {
                "api.openai.com": "openai",
                "generativelanguage.googleapis.com": "gemini",
                "queue.fal.run": "fal",
                "api.musicapi.ai": "musicapi",
                "api.elevenlabs.io": "elevenlabs",
                "api.stability.ai": "stability",
            }.get(host, host)
            db.add(
                ModelCall(
                    id=identifier,
                    workspace_id=job.workspace_id,
                    created_by_user_id=job.created_by_user_id,
                    job_id=job.id,
                    platform=platform,
                    endpoint=url,
                    content_type=request.headers.get("content-type", ""),
                    logical_key=logical,
                    checksum=digest,
                    size=len(body),
                    summary=summary,
                    status="prepared",
                )
            )
            db.commit()
    try:
        response = client.send(request, stream=stream)
    except Exception:
        if identifier:
            finish(identifier, "uncertain", None)
        raise
    if identifier:
        finish(identifier, "responded", response.status_code)
    return response


def finish(identifier, status, http_status):
    with Session(engine()) as db:
        row = db.get(ModelCall, identifier)
        if row:
            row.status = status
            row.http_status = http_status
            db.commit()


def model_post(client, url, **kwargs):
    return send_model(client, url, **kwargs)


@contextmanager
def model_stream(client, method, url, **kwargs):
    assert method == "POST"
    response = send_model(client, url, stream=True, **kwargs)
    try:
        yield response
    finally:
        response.close()


@router.get("/model-inputs")
def history(db: DB, access: Tenant, job_id: uuid.UUID | None = None, offset: int = Query(0, ge=0)):
    query = select(ModelCall).where(ModelCall.workspace_id == access.workspace_id)
    if job_id:
        query = query.where(ModelCall.job_id == job_id)
    return [
        {c.name: getattr(r, c.name) for c in r.__table__.columns}
        for r in db.scalars(query.order_by(ModelCall.created_at.desc()).offset(offset).limit(50))
    ]


@router.get("/model-inputs/{identifier}/body")
def body(identifier: uuid.UUID, db: DB, access: Tenant):
    from musicstudio.production import scoped

    row = scoped(db, ModelCall, identifier, access)
    raw = storage().get(row.logical_key)
    if checksum(raw) != row.checksum:
        from fastapi import HTTPException

        raise HTTPException(409, "Saved request failed its integrity check")
    return Response(
        raw,
        media_type="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="model-input-{row.id}.bin"',
            "Cache-Control": "private, no-store",
        },
    )


def multipart_files(files):
    result = []
    for name, value in files.items() if isinstance(files, dict) else files:
        filename, content, *mime = value
        result.append(
            {
                "field": name,
                "filename": filename,
                "content_type": mime[0] if mime else None,
                **(
                    {"bytes": len(content), "sha256": checksum(content)}
                    if isinstance(content, bytes)
                    else {"text": summarize(content)}
                ),
            }
        )
    return result
