import uuid

from sqlalchemy import func, or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from musicstudio.models import Asset, AuditLog, CharacterReference, CreativeInstruction, IdentityImagePlan, IdentityVersion, Job, Performer, PerformerMember
from musicstudio.schemas import MemberView, PerformerInput, PerformerView
from musicstudio.security import Access
from musicstudio.storage import checksum, storage


def _generate_unique_artist_name(data: PerformerInput, existing_lower: set[str]) -> str:
    """Generate a culturally fitting unique artist/band name via LLM with guaranteed fallback."""
    import random
    import re
    import httpx
    from musicstudio.providers import provider_config

    gender = data.members[0].gender if data.members else "unspecified"
    mode = data.members[0].performance_mode if data.members else "vocal"
    is_solo = data.performer_type == "solo"
    avoid = sorted(existing_lower)[:80]
    prompt = (
        f"Generate ONE original, memorable, attractive stage name for a fictional "
        f"{'solo ' + gender + ' ' if is_solo and gender != 'unspecified' else ('solo ' if is_solo else data.performer_type + ' ')}"
        f"{mode} {'artist' if is_solo else 'band'}. "
        f"Languages: {', '.join(data.languages)}. "
        f"Culture: {data.culture or 'modern international'}. "
        f"Country/Region: {', '.join(x for x in [data.region, data.country] if x) or 'any'}. "
        f"Ethnicity: {data.ethnicity or 'any'}. "
        f"Do NOT reuse any of these existing names: {', '.join(avoid) or 'none'}. "
        f"Return ONLY the name (1 to 3 words, no quotes, no punctuation, no explanation)."
    )

    def _clean(raw: str) -> str:
        line = raw.strip().splitlines()[0].strip() if raw else ""
        line = line.strip(" \"'*-0123456789.)\t")
        return line[:120]

    try:
        cfg = provider_config()
        gemini_key = cfg.platforms.get("gemini").api_key if "gemini" in cfg.platforms else ""
        if gemini_key:
            with httpx.Client(timeout=12, follow_redirects=False) as client:
                r = client.post(
                    "https://generativelanguage.googleapis.com/v1beta/models/gemini-2.5-flash:generateContent",
                    headers={"x-goog-api-key": gemini_key},
                    json={
                        "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                        "generationConfig": {"maxOutputTokens": 60, "temperature": 1.0},
                    },
                )
                if r.status_code == 200:
                    parts = (
                        ((r.json().get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
                    )
                    text_out = "".join(part.get("text", "") for part in parts if not part.get("thought"))
                    candidate = _clean(text_out)
                    if candidate and candidate.lower() not in existing_lower:
                        return candidate
        openai_key = cfg.platforms.get("openai").api_key if "openai" in cfg.platforms else ""
        if openai_key:
            with httpx.Client(timeout=12, follow_redirects=False) as client:
                r = client.post(
                    "https://api.openai.com/v1/responses",
                    headers={"Authorization": f"Bearer {openai_key}"},
                    json={"model": "gpt-4.1-mini", "input": prompt, "max_output_tokens": 40},
                )
                if r.status_code == 200:
                    d = r.json()
                    text_out = d.get("output_text") or ""
                    candidate = _clean(text_out)
                    if candidate and candidate.lower() not in existing_lower:
                        return candidate
    except Exception:
        pass

    if is_solo:
        pool = (
            ["Aanya", "Kavya", "Meera", "Niharika", "Saanvi", "Tanya", "Diya", "Rhea", "Ananya", "Isha", "Naina", "Tara", "Zoya", "Priya", "Sia", "Vanya", "Myra", "Aria", "Elena", "Maya"]
            if gender == "female"
            else ["Aarav", "Vivaan", "Rohan", "Kabir", "Arjun", "Dev", "Ishaan", "Karthik", "Nikhil", "Siddharth", "Vikram", "Reyansh", "Varun", "Adi", "Liam", "Noah", "Zayn", "Rishi", "Kiran", "Pranav"]
            if gender == "male"
            else ["Kiran", "Surya", "Aria", "Noor", "Rumi", "Vayu", "Neel", "Tara", "Sora", "Ziya"]
        )
    else:
        pool = ["Velvet Raga", "Midnight Sitar", "Monsoon Pulse", "Golden Horizon", "Luminous Echo", "Saffron Strings", "Deccan Waves", "Silver Raaga", "Aurora Beats", "Starlight Collective"]
    random.shuffle(pool)
    for name in pool:
        if name.lower() not in existing_lower:
            return name
    base = pool[0]
    n = 2
    while f"{base} {n}".lower() in existing_lower:
        n += 1
    return f"{base} {n}"


def create_performer(db: Session, data: PerformerInput, access: Access) -> PerformerView:
    access.require()
    resolved_name = data.name.strip()
    if not resolved_name:
        existing_lower = {
            n.strip().lower()
            for n in db.scalars(
                select(Performer.name).where(Performer.workspace_id == access.workspace_id)
            ).all()
            if n
        }
        resolved_name = _generate_unique_artist_name(data, existing_lower)
    payload = data.model_dump(exclude={"members", "creative_instructions"})
    payload["name"] = resolved_name
    performer = Performer(
        **payload,
        workspace_id=access.workspace_id,
        created_by_user_id=access.user_id,
    )
    db.add(performer)
    db.flush()
    members = list(data.members)
    if not members and data.performer_type == "solo":
        from musicstudio.schemas import MemberInput

        members = [MemberInput(name=resolved_name, role="lead vocal")]
    rows = []
    for idx, member in enumerate(members):
        m_data = member.model_dump()
        if not m_data["name"].strip():
            m_data["name"] = resolved_name if data.performer_type == "solo" else f"Member {idx + 1}"
        rows.append(PerformerMember(performer_id=performer.id, **m_data))
    db.add_all(rows)
    if data.creative_instructions:
        db.add(
            CreativeInstruction(
                workspace_id=access.workspace_id,
                created_by_user_id=access.user_id,
                performer_id=performer.id,
                version=1,
                instruction_text=data.creative_instructions,
            )
        )
    db.add(
        AuditLog(
            action="performer.created",
            entity_id=performer.id,
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
        )
    )
    db.commit()
    result = PerformerView.model_validate(performer)
    result.members = [MemberView.model_validate(row) for row in rows]
    return result


def list_performers(db: Session, q: str, offset: int, limit: int, access: Access):
    query = select(Performer).where(
        Performer.workspace_id == access.workspace_id,
        Performer.status != "deleted",
    )
    if q:
        escaped = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
        query = query.where(Performer.name.ilike(f"%{escaped}%", escape="\\"))
    total = db.scalar(select(func.count()).select_from(query.subquery()))
    rows = db.scalars(
        query.order_by(Performer.created_at.desc(), Performer.id).offset(offset).limit(limit)
    ).all()
    ids = [row.id for row in rows]
    members = (
        db.scalars(select(PerformerMember).where(PerformerMember.performer_id.in_(ids))).all() if ids else []
    )
    previews: dict[uuid.UUID, str] = {}
    if ids:
        for plan in db.scalars(
            select(IdentityImagePlan)
            .where(
                IdentityImagePlan.performer_id.in_(ids),
                IdentityImagePlan.workspace_id == access.workspace_id,
                IdentityImagePlan.group_asset_id.is_not(None),
            )
            .order_by(IdentityImagePlan.created_at.desc())
        ).all():
            previews.setdefault(plan.performer_id, f"/api/v1/identity-image-plans/{plan.id}/group-image")
        ref_previews: dict[uuid.UUID, str] = {}
        for ref_id, perf_id in db.execute(
            select(CharacterReference.id, IdentityVersion.performer_id)
            .join(IdentityVersion, CharacterReference.identity_version_id == IdentityVersion.id)
            .where(
                IdentityVersion.performer_id.in_(ids),
                IdentityVersion.workspace_id == access.workspace_id,
            )
            .order_by(
                (IdentityVersion.status == "approved").desc(),
                IdentityVersion.version.desc(),
                CharacterReference.created_at.desc(),
            )
        ).all():
            ref_previews.setdefault(perf_id, f"/api/v1/references/{ref_id}/preview")
        previews.update(ref_previews)
    items = []
    for row in rows:
        view = PerformerView.model_validate(row)
        view.preview_url = previews.get(row.id)
        view.members = [MemberView.model_validate(m) for m in members if m.performer_id == row.id]
        items.append(view)
    return {"items": items, "total": total, "offset": offset, "limit": limit}


def enqueue(db: Session, key: str, kind: str, queue: str, access: Access) -> Job:
    access.require()
    key = checksum((str(access.workspace_id) + ":" + key).encode())
    job_id = uuid.uuid4()
    db.execute(
        insert(Job)
        .values(
            id=job_id,
            idempotency_key=key,
            kind=kind,
            queue=queue,
            workspace_id=access.workspace_id,
            created_by_user_id=access.user_id,
        )
        .on_conflict_do_nothing(index_elements=[Job.idempotency_key])
    )
    db.commit()
    job = db.scalar(select(Job).where(Job.idempotency_key == key))
    if job.kind != kind or job.queue != queue:
        raise ValueError("Idempotency key already used for a different request")
    return job


def verify_storage(job_id: uuid.UUID, workspace_id: uuid.UUID) -> dict:
    key = f"workspaces/{workspace_id}/checks/{job_id}.txt"
    data = f"Musicstudio storage verification\njob={job_id}\n".encode()
    adapter = storage()
    digest = adapter.put(key, data)
    if checksum(adapter.get(key)) != digest:
        raise ValueError("Storage checksum mismatch")
    return {"logical_key": key, "checksum": digest, "size": len(data), "media_type": "text/plain"}


def job_candidates(now):
    return or_(
        (Job.status == "queued") & (Job.next_dispatch_at <= now),
        (Job.status == "running") & (Job.lease_until < now),
    )


def record_asset(db: Session, job_id: uuid.UUID, result: dict):
    job = db.get(Job, job_id)
    db.execute(
        insert(Asset)
        .values(
            id=job_id,
            **result,
            source="storage-verification",
            workspace_id=job.workspace_id,
            created_by_user_id=job.created_by_user_id,
        )
        .on_conflict_do_nothing(index_elements=[Asset.id])
    )
