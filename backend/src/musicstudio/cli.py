import json
import time
import uuid
from typing import Annotated

import httpx
import typer

from musicstudio.config import settings

app = typer.Typer(help="AI Music Video Studio — same API as the production dashboard", no_args_is_help=True)
performers = typer.Typer(no_args_is_help=True)
jobs = typer.Typer(no_args_is_help=True)
storage_app = typer.Typer(no_args_is_help=True)
app.add_typer(performers, name="performers")
app.add_typer(jobs, name="jobs")
app.add_typer(storage_app, name="storage")


def request(method, path, **kwargs):
    response_format = kwargs.pop("_format", "json")
    timeout = kwargs.pop("_timeout", 15)
    destination = kwargs.pop("_destination", None)
    config = settings()
    credential = config.service_token
    if not credential:
        try:
            import keyring

            credential = keyring.get_password("musicstudio", config.api_url) or ""
        except Exception:
            credential = ""
    if not credential and config.environment == "local" and config.auth_mode == "local":
        credential = config.api_token
    headers = {"Authorization": f"Bearer {credential}", **kwargs.pop("headers", {})}
    selected = config.workspace_id
    if not selected:
        try:
            import keyring

            selected = keyring.get_password("musicstudio", config.api_url + ":workspace") or ""
        except Exception:
            selected = ""
    if selected:
        headers["X-Workspace-ID"] = selected
    try:
        if destination:
            from pathlib import Path

            with httpx.stream(
                method, config.api_url + "/api/v1" + path, headers=headers, timeout=timeout, **kwargs
            ) as response:
                response.raise_for_status()
                with Path(destination).open("wb") as output_file:
                    for chunk in response.iter_bytes():
                        output_file.write(chunk)
            return {"path": str(destination)}
        response = httpx.request(
            method, config.api_url + "/api/v1" + path, headers=headers, timeout=timeout, **kwargs
        )
        response.raise_for_status()
        return (
            response.content
            if response_format == "bytes"
            else response.text
            if response_format == "text"
            else response.json()
        )
    except (httpx.HTTPError, ValueError) as error:
        detail = (
            (
                f"HTTP {error.response.status_code}"
                if error.response.is_closed and not error.response.is_stream_consumed
                else error.response.text
            )
            if isinstance(error, httpx.HTTPStatusError)
            else str(error)
        )
        typer.echo(json.dumps({"error": detail}), err=True)
        raise typer.Exit(1) from error


def output(value, as_json):
    typer.echo(json.dumps(value, ensure_ascii=False, indent=None if as_json else 2))


@app.command()
def doctor(as_json: bool = typer.Option(False, "--json")):
    output(request("GET", "/health/ready"), as_json)


@performers.command("create")
def performer_create(
    name: Annotated[str, typer.Option()],
    performer_type: str = typer.Option("solo", "--type"),
    language: list[str] = typer.Option(["te"], "--language"),
    members: int = typer.Option(0, min=0, max=200),
    culture: str = "",
    region: str = "",
    as_json: bool = typer.Option(False, "--json"),
):
    data = {
        "name": name,
        "performer_type": performer_type,
        "languages": language,
        "culture": culture,
        "region": region,
        "members": [{"name": f"Member {i + 1}", "role": "performer"} for i in range(members)],
    }
    output(request("POST", "/performers", json=data), as_json)


@performers.command("list")
def performer_list(
    search: str = "", offset: int = 0, limit: int = 24, as_json: bool = typer.Option(False, "--json")
):
    output(request("GET", "/performers", params={"q": search, "offset": offset, "limit": limit}), as_json)


@storage_app.command("verify")
def storage_verify(queue: str = "generation", as_json: bool = typer.Option(False, "--json")):
    output(
        request(
            "POST",
            "/jobs",
            json={"kind": "storage_verify", "queue": queue},
            headers={"Idempotency-Key": str(uuid.uuid4())},
        ),
        as_json,
    )


@jobs.command("watch")
def job_watch(
    job_id: uuid.UUID,
    timeout: int = typer.Option(120, min=1, max=3600),
    as_json: bool = typer.Option(False, "--json"),
):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        result = request("GET", f"/jobs/{job_id}")
        if not as_json:
            typer.echo(result["status"])
        if result["status"] in {"succeeded", "failed", "cancelled"}:
            output(result, as_json)
            raise typer.Exit(0 if result["status"] == "succeeded" else 1)
        time.sleep(2)
    typer.echo(json.dumps({"error": "Timed out waiting for job"}), err=True)
    raise typer.Exit(2)


@jobs.command("retry")
def job_retry(job_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("POST", f"/jobs/{job_id}/retry"), as_json)


auth_app = typer.Typer(no_args_is_help=True)
workspaces_app = typer.Typer(no_args_is_help=True)
users_app = typer.Typer(no_args_is_help=True)
app.add_typer(auth_app, name="auth")
app.add_typer(workspaces_app, name="workspaces")
app.add_typer(users_app, name="users")


@auth_app.command("login")
def auth_login():
    import webbrowser

    import keyring

    config = settings()
    # Verify a secure credential store is available before approving a session.
    if keyring.get_keyring().priority <= 0:
        typer.echo(
            "No OS keyring available. Use a host CLI with an OS credential store or an explicitly provisioned MUSICSTUDIO_SERVICE_TOKEN.",
            err=True,
        )
        raise typer.Exit(1)
    grant = request("POST", "/auth/cli/start")
    typer.echo(
        "Open " + grant["verification_uri"] + " and explicitly approve CLI code: " + grant["user_code"]
    )
    webbrowser.open(grant["verification_uri"])
    deadline = time.monotonic() + grant["expires_in"]
    while time.monotonic() < deadline:
        result = request("POST", "/auth/cli/poll", json={"device_code": grant["device_code"]})
        if result["status"] == "approved":
            keyring.set_password("musicstudio", config.api_url, result["token"])
            typer.echo("Signed in. Credential saved in your OS keyring.")
            return
        time.sleep(grant["interval"])
    raise typer.Exit(2)


@auth_app.command("status")
@users_app.command("me")
def auth_status(as_json: bool = typer.Option(False, "--json")):
    output(request("GET", "/auth/me"), as_json)


@auth_app.command("logout")
def auth_logout():
    request("POST", "/auth/logout")
    try:
        import keyring

        keyring.delete_password("musicstudio", settings().api_url)
    except Exception:
        pass
    typer.echo("Signed out; remove MUSICSTUDIO_SERVICE_TOKEN from your environment if set.")


@workspaces_app.command("list")
def workspace_list(as_json: bool = typer.Option(False, "--json")):
    output(request("GET", "/workspaces"), as_json)


@workspaces_app.command("use")
def workspace_use(workspace_id: uuid.UUID):
    available = request("GET", "/workspaces")
    if not any(row["id"] == str(workspace_id) for row in available):
        typer.echo("Workspace not authorized", err=True)
        raise typer.Exit(1)
    try:
        import keyring

        keyring.set_password("musicstudio", settings().api_url + ":workspace", str(workspace_id))
    except Exception as error:
        typer.echo(
            f"No OS preference store. Set MUSICSTUDIO_WORKSPACE_ID={workspace_id} in your shell.", err=True
        )
        raise typer.Exit(1) from error
    typer.echo("Workspace selected.")


admin_app = typer.Typer(
    help="Offline administrative commands; requires direct database credentials.", no_args_is_help=True
)
app.add_typer(admin_app, name="admin")


@admin_app.command("provision-service")
def provision_service(
    user_id: uuid.UUID,
    hours: int = typer.Option(12, min=1, max=24),
    confirm: bool = typer.Option(False, "--confirm"),
):
    if not confirm:
        typer.echo(
            "Explicit --confirm is required. This grants an existing user a service credential.", err=True
        )
        raise typer.Exit(2)
    import secrets
    from datetime import datetime, timedelta, timezone

    from sqlalchemy.orm import Session

    from musicstudio.db import engine
    from musicstudio.models import AuditLog, LoginSession, User
    from musicstudio.security import digest

    with Session(engine()) as db:
        user = db.get(User, user_id)
        if not user or user.status != "active":
            typer.echo("Active user not found", err=True)
            raise typer.Exit(1)
        raw = secrets.token_urlsafe(48)
        db.add(
            LoginSession(
                user_id=user.id,
                token_hash=digest(raw),
                is_service=True,
                expires_at=datetime.now(timezone.utc) + timedelta(hours=hours),
            )
        )
        db.add(
            AuditLog(
                action="service.provisioned.offline_admin", entity_id=user.id, created_by_user_id=user.id
            )
        )
        db.commit()
    typer.echo(raw)


@admin_app.command("assign-legacy")
def assign_legacy(
    workspace_id: uuid.UUID, user_id: uuid.UUID, confirm: bool = typer.Option(False, "--confirm")
):
    if not confirm:
        typer.echo(
            "Inspect unassigned records and identify the authorized owner first. Explicit --confirm is required.",
            err=True,
        )
        raise typer.Exit(2)
    from sqlalchemy import select, update
    from sqlalchemy.orm import Session

    from musicstudio.db import engine
    from musicstudio.models import Asset, AuditLog, Job, Performer, Workspace
    from musicstudio.storage import checksum, storage

    with Session(engine()) as db:
        workspace = db.scalar(
            select(Workspace)
            .where(Workspace.id == workspace_id, Workspace.owner_user_id == user_id)
            .with_for_update()
        )
        if not workspace:
            typer.echo("Workspace owner does not match the explicitly supplied user", err=True)
            raise typer.Exit(1)
        assets = db.scalars(
            select(Asset)
            .where(Asset.workspace_id.is_(None), Asset.created_by_user_id.is_(None))
            .with_for_update()
        ).all()
        adapter = storage()
        for asset in assets:
            payload = adapter.get(asset.logical_key)
            if checksum(payload) != asset.checksum:
                raise ValueError("Legacy asset integrity failure; ownership transaction rolled back")
            key = f"workspaces/{workspace_id}/legacy/{asset.id}.txt"
            adapter.put(key, payload)
            if checksum(adapter.get(key)) != asset.checksum:
                raise ValueError("Migrated asset integrity failure")
            asset.logical_key = key
            job = db.get(Job, asset.id)
            if job and job.result:
                job.result = {**job.result, "logical_key": key}
        for model in (Performer, Asset, Job, AuditLog):
            db.execute(
                update(model)
                .where(model.workspace_id.is_(None), model.created_by_user_id.is_(None))
                .values(workspace_id=workspace_id, created_by_user_id=user_id)
            )
        db.add(
            AuditLog(
                action="legacy.assigned.offline_admin",
                entity_id=workspace_id,
                workspace_id=workspace_id,
                created_by_user_id=user_id,
            )
        )
        db.commit()
    typer.echo("Assigned unowned records and verified media copies. Original media bytes were preserved.")


identities_app = typer.Typer(no_args_is_help=True)
references_app = typer.Typer(no_args_is_help=True)
productions_app = typer.Typer(no_args_is_help=True)
formats_app = typer.Typer(no_args_is_help=True)
look_app = typer.Typer(no_args_is_help=True)
performers.add_typer(identities_app, name="identities")
performers.add_typer(references_app, name="references")
app.add_typer(productions_app, name="productions")
productions_app.add_typer(formats_app, name="formats")
productions_app.add_typer(look_app, name="look")


@identities_app.command("create")
def identity_create(performer_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("POST", f"/performers/{performer_id}/identities"), as_json)


@identities_app.command("list")
def identity_list(
    performer_id: uuid.UUID,
    offset: int = typer.Option(0, min=0),
    as_json: bool = typer.Option(False, "--json"),
):
    output(request("GET", f"/performers/{performer_id}/identities", params={"offset": offset}), as_json)


@identities_app.command("approve")
def identity_approve(identity_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("POST", f"/identities/{identity_id}/approve"), as_json)


@references_app.command("add")
def reference_add(
    identity_id: uuid.UUID,
    member: Annotated[uuid.UUID, typer.Option()],
    file: Annotated[str, typer.Option()],
    permission: Annotated[str, typer.Option()],
    view: str = "master_portrait",
    as_json: bool = typer.Option(False, "--json"),
):
    import base64
    from pathlib import Path

    try:
        path = Path(file)
        if path.stat().st_size > 1024 * 1024:
            raise ValueError("Reference limit is 1 MiB")
        encoded = base64.b64encode(path.read_bytes()).decode()
    except (OSError, ValueError) as error:
        typer.echo(str(error), err=True)
        raise typer.Exit(1) from error
    output(
        request(
            "POST",
            f"/identities/{identity_id}/references",
            json={
                "member_id": str(member),
                "view": view,
                "image_base64": encoded,
                "permission_evidence": permission,
            },
        ),
        as_json,
    )


@references_app.command("approve")
def references_approve(performer_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    versions = request("GET", f"/performers/{performer_id}/identities")
    if not versions:
        typer.echo("No identity versions exist", err=True)
        raise typer.Exit(1)
    output(request("POST", f"/identities/{versions[0]['id']}/approve"), as_json)


@performers.command("member-update")
def member_update(
    performer_id: uuid.UUID,
    member_id: uuid.UUID,
    name: Annotated[str, typer.Option()],
    role: Annotated[str, typer.Option()],
    instrument: list[str] = typer.Option([], "--instrument"),
    as_json: bool = typer.Option(False, "--json"),
):
    output(
        request(
            "PATCH",
            f"/performers/{performer_id}/members/{member_id}",
            json={"name": name, "role": role, "instruments": instrument},
        ),
        as_json,
    )


@formats_app.command("list")
def production_formats(as_json: bool = typer.Option(False, "--json")):
    output(request("GET", "/productions/formats"), as_json)


def read_json(path):
    from pathlib import Path

    try:
        return json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as error:
        typer.echo("Cannot read JSON: " + str(error), err=True)
        raise typer.Exit(1) from error


@productions_app.command("create")
def production_create(
    performer: Annotated[uuid.UUID, typer.Option()],
    identity: Annotated[uuid.UUID, typer.Option()],
    title: Annotated[str, typer.Option()],
    format_key: str = typer.Option("studio_session", "--format"),
    mode: str = "proposal",
    instructions: str = "",
    manual_look: str = "",
    as_json: bool = typer.Option(False, "--json"),
):
    output(
        request(
            "POST",
            "/productions",
            json={
                "performer_id": str(performer),
                "identity_version_id": str(identity),
                "title": title,
                "format_key": format_key,
                "creative_mode": mode,
                "instructions": instructions,
                "manual_look": read_json(manual_look) if manual_look else None,
            },
        ),
        as_json,
    )


@productions_app.command("list")
def production_list(offset: int = typer.Option(0, min=0), as_json: bool = typer.Option(False, "--json")):
    output(request("GET", "/productions", params={"offset": offset}), as_json)


@look_app.command("generate")
def look_generate(project_id: uuid.UUID, file: str = "", as_json: bool = typer.Option(False, "--json")):
    output(
        request("POST", f"/productions/{project_id}/looks", json=read_json(file) if file else None), as_json
    )


@look_app.command("approve")
def look_approve(project_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    versions = request("GET", f"/productions/{project_id}/looks")
    if not versions:
        typer.echo("No Look Bible exists", err=True)
        raise typer.Exit(1)
    output(request("POST", f"/looks/{versions[0]['id']}/approve"), as_json)


@productions_app.command("continuity-check")
def continuity_check(
    project_id: uuid.UUID, file: Annotated[str, typer.Option()], as_json: bool = typer.Option(False, "--json")
):
    result = request("POST", f"/productions/{project_id}/continuity", json=read_json(file))
    output(result, as_json)
    if result["status"] == "failed":
        raise typer.Exit(1)


direction_app = typer.Typer(help="Versioned storyboards, stages and concert direction", no_args_is_help=True)
app.add_typer(direction_app, name="direction")


@direction_app.command("generate")
def direction_generate(
    project_id: uuid.UUID, file: Annotated[str, typer.Option()], as_json: bool = typer.Option(False, "--json")
):
    output(request("POST", f"/productions/{project_id}/direction/generate", json=read_json(file)), as_json)


@direction_app.command("revise")
def direction_revise(
    project_id: uuid.UUID, file: Annotated[str, typer.Option()], as_json: bool = typer.Option(False, "--json")
):
    output(request("POST", f"/productions/{project_id}/direction", json=read_json(file)), as_json)


@direction_app.command("list")
def direction_list(
    project_id: uuid.UUID, offset: int = typer.Option(0, min=0), as_json: bool = typer.Option(False, "--json")
):
    output(request("GET", f"/productions/{project_id}/direction", params={"offset": offset}), as_json)


@direction_app.command("approve")
def direction_approve(plan_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("POST", f"/direction/{plan_id}/approve"), as_json)


@direction_app.command("export")
def direction_export(plan_id: uuid.UUID):
    output(request("GET", f"/direction/{plan_id}/export"), True)


@direction_app.command("stage-save")
def stage_save(file: Annotated[str, typer.Option()], as_json: bool = typer.Option(False, "--json")):
    output(request("POST", "/stages", json=read_json(file)), as_json)


@direction_app.command("stages")
def stage_list(offset: int = typer.Option(0, min=0), as_json: bool = typer.Option(False, "--json")):
    output(request("GET", "/stages", params={"offset": offset}), as_json)


@direction_app.command("stage-approve")
def stage_approve(stage_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("POST", f"/stages/{stage_id}/approve"), as_json)


lyrics_app = typer.Typer(no_args_is_help=True)
songs_app = typer.Typer(no_args_is_help=True)
app.add_typer(lyrics_app, name="lyrics")
app.add_typer(songs_app, name="songs")


@lyrics_app.command("create")
def lyrics_create(file: Annotated[str, typer.Option()], as_json: bool = typer.Option(False, "--json")):
    output(request("POST", "/lyrics", json=read_json(file)), as_json)


@lyrics_app.command("list")
def lyrics_list(offset: int = typer.Option(0, min=0), as_json: bool = typer.Option(False, "--json")):
    output(request("GET", "/lyrics", params={"offset": offset}), as_json)


@lyrics_app.command("versions")
def lyrics_versions(
    document_id: uuid.UUID,
    offset: int = typer.Option(0, min=0),
    as_json: bool = typer.Option(False, "--json"),
):
    output(request("GET", f"/lyrics/{document_id}/versions", params={"offset": offset}), as_json)


@lyrics_app.command("revise")
def lyrics_revise(
    document_id: uuid.UUID,
    file: Annotated[str, typer.Option()],
    as_json: bool = typer.Option(False, "--json"),
):
    output(request("POST", f"/lyrics/{document_id}/versions", json=read_json(file)), as_json)


@lyrics_app.command("approve")
def lyrics_approve(version_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("POST", f"/lyrics-versions/{version_id}/approve"), as_json)


@lyrics_app.command("propose")
def lyrics_propose(
    document_id: uuid.UUID,
    file: Annotated[str, typer.Option()],
    key: Annotated[str, typer.Option()],
    as_json: bool = typer.Option(False, "--json"),
):
    output(
        request(
            "POST",
            f"/lyrics/{document_id}/generation-requests",
            json=read_json(file),
            headers={"Idempotency-Key": key},
        ),
        as_json,
    )


@lyrics_app.command("approve-generation")
def lyrics_approve_generation(
    request_id: uuid.UUID,
    acknowledge_paid_operation: bool = typer.Option(False, "--acknowledge-paid-operation"),
    as_json: bool = typer.Option(False, "--json"),
):
    if not acknowledge_paid_operation:
        typer.echo("Paid approval requires --acknowledge-paid-operation", err=True)
        raise typer.Exit(1)
    output(
        request(
            "POST", f"/lyrics-generation/{request_id}/approve", json={"acknowledge_paid_operation": True}
        ),
        as_json,
    )


@lyrics_app.command("generations")
def lyrics_generations(document_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("GET", f"/lyrics/{document_id}/generation-requests"), as_json)


@lyrics_app.command("budget")
def lyrics_budget(
    limit_microusd: int = typer.Option(-1, min=-1), as_json: bool = typer.Option(False, "--json")
):
    output(
        request("GET", "/budget")
        if limit_microusd < 0
        else request("PUT", "/budget", json={"limit_microusd": limit_microusd}),
        as_json,
    )


@songs_app.command("create")
def song_create(file: Annotated[str, typer.Option()], as_json: bool = typer.Option(False, "--json")):
    output(request("POST", "/songs", json=read_json(file)), as_json)


@songs_app.command("list")
def song_list(offset: int = typer.Option(0, min=0), as_json: bool = typer.Option(False, "--json")):
    output(request("GET", "/songs", params={"offset": offset}), as_json)


@songs_app.command("versions")
def song_versions(song_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("GET", f"/songs/{song_id}/versions"), as_json)


@songs_app.command("import-audio")
def song_import(
    song_id: uuid.UUID,
    file: Annotated[str, typer.Option()],
    metadata: Annotated[str, typer.Option()],
    as_json: bool = typer.Option(False, "--json"),
):
    from pathlib import Path

    path = Path(file)
    if not path.is_file() or not 0 < path.stat().st_size <= 64 * 1024 * 1024:
        typer.echo("Select an audio file between 1 byte and 64 MiB", err=True)
        raise typer.Exit(1)
    row = request("POST", f"/songs/{song_id}/imports", json={**read_json(metadata), "filename": path.name})
    output(
        request(
            "PUT",
            f"/song-versions/{row['id']}/audio",
            content=path.read_bytes(),
            headers={"Content-Type": "application/octet-stream"},
        ),
        as_json,
    )


@songs_app.command("analysis")
def song_analysis(version_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("GET", f"/song-versions/{version_id}/analysis"), as_json)


@songs_app.command("correct")
def song_correct(
    version_id: uuid.UUID, file: Annotated[str, typer.Option()], as_json: bool = typer.Option(False, "--json")
):
    output(request("POST", f"/song-versions/{version_id}/analysis", json=read_json(file)), as_json)


@songs_app.command("approve")
def song_approve(version_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("POST", f"/song-versions/{version_id}/approve"), as_json)


@songs_app.command("attach")
def song_attach(
    version_id: uuid.UUID, production_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")
):
    output(
        request("POST", f"/productions/{production_id}/audio", json={"song_version_id": str(version_id)}),
        as_json,
    )


@lyrics_app.command("export")
def lyrics_export(version_id: uuid.UUID):
    typer.echo(request("GET", f"/lyrics-versions/{version_id}/export", _format="text"))


@lyrics_app.command("reconcile")
def lyrics_reconcile(
    request_id: uuid.UUID, file: Annotated[str, typer.Option()], as_json: bool = typer.Option(False, "--json")
):
    output(request("POST", f"/lyrics-generation/{request_id}/reconcile", json=read_json(file)), as_json)


@songs_app.command("propose")
def music_propose(
    song_id: uuid.UUID,
    file: Annotated[str, typer.Option()],
    key: Annotated[str, typer.Option()],
    as_json: bool = typer.Option(False, "--json"),
):
    output(
        request(
            "POST",
            f"/songs/{song_id}/generation-requests",
            json=read_json(file),
            headers={"Idempotency-Key": key},
        ),
        as_json,
    )


@songs_app.command("approve-generation")
def music_approve_generation(
    request_id: uuid.UUID,
    acknowledge_paid_operation: bool = typer.Option(False, "--acknowledge-paid-operation"),
    as_json: bool = typer.Option(False, "--json"),
):
    if not acknowledge_paid_operation:
        typer.echo("Paid approval requires --acknowledge-paid-operation", err=True)
        raise typer.Exit(1)
    output(
        request("POST", f"/music-generation/{request_id}/approve", json={"acknowledge_paid_operation": True}),
        as_json,
    )


@songs_app.command("generations")
def music_generations(song_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("GET", f"/songs/{song_id}/generation-requests"), as_json)


@songs_app.command("resume-generation")
def music_resume(request_id: uuid.UUID, as_json: bool = typer.Option(False, "--json")):
    output(request("POST", f"/music-generation/{request_id}/resume"), as_json)


@songs_app.command("reconcile")
def music_reconcile(
    request_id: uuid.UUID, file: Annotated[str, typer.Option()], as_json: bool = typer.Option(False, "--json")
):
    output(request("POST", f"/music-generation/{request_id}/reconcile", json=read_json(file)), as_json)


@songs_app.command("download")
def song_download(asset_id: uuid.UUID, out: Annotated[str, typer.Option()]):
    from pathlib import Path

    Path(out).write_bytes(request("GET", f"/assets/{asset_id}/download", _format="bytes"))
    typer.echo("Saved original audio asset")


media_app = typer.Typer(no_args_is_help=True)
edits_app = typer.Typer(no_args_is_help=True)
app.add_typer(media_app, name="media")
app.add_typer(edits_app, name="edits")


@media_app.command("list")
def media_list(production_id: uuid.UUID, offset: int = 0):
    output(request("GET", f"/productions/{production_id}/media", params={"offset": offset}), True)


@media_app.command("import")
def media_import(production_id: uuid.UUID, file: str, metadata: Annotated[str, typer.Option()]):
    from pathlib import Path

    source = Path(file)
    body = read_json(metadata)
    body["filename"] = source.name
    clip = request("POST", f"/productions/{production_id}/media/imports", json=body)
    with source.open("rb") as stream:
        output(
            request(
                "PUT",
                f"/media/{clip['id']}/original",
                content=iter(lambda: stream.read(1024 * 1024), b""),
                headers={"Content-Type": "application/octet-stream"},
                _timeout=300,
            ),
            True,
        )


@media_app.command("approve")
def media_approve(clip_id: uuid.UUID, review: Annotated[str, typer.Option()]):
    output(request("POST", f"/media/{clip_id}/approve", json=read_json(review)), True)


@media_app.command("generate")
def media_generate(
    production_id: uuid.UUID, file: Annotated[str, typer.Option()], key: Annotated[str, typer.Option()]
):
    output(
        request(
            "POST",
            f"/productions/{production_id}/media/generation-requests",
            json=read_json(file),
            headers={"Idempotency-Key": key},
        ),
        True,
    )


@media_app.command("approve-generation")
def media_paid(
    request_id: uuid.UUID,
    acknowledge_paid_operation: bool = typer.Option(False, "--acknowledge-paid-operation"),
    acknowledge_external_transfer: bool = typer.Option(False, "--acknowledge-external-transfer"),
):
    if not acknowledge_paid_operation or not acknowledge_external_transfer:
        typer.echo("Both paid-operation and external-transfer acknowledgements are required", err=True)
        raise typer.Exit(1)
    output(
        request(
            "POST",
            f"/media-generation/{request_id}/approve",
            json={"acknowledge_paid_operation": True, "acknowledge_external_transfer": True},
        ),
        True,
    )


@media_app.command("resume-generation")
def media_resume(request_id: uuid.UUID):
    output(request("POST", f"/media-generation/{request_id}/resume"), True)


@media_app.command("reconcile")
def media_reconcile(request_id: uuid.UUID, file: Annotated[str, typer.Option()]):
    output(request("POST", f"/media-generation/{request_id}/reconcile", json=read_json(file)), True)


@edits_app.command("list")
def edits_list(production_id: uuid.UUID, offset: int = 0):
    output(request("GET", f"/productions/{production_id}/edits", params={"offset": offset}), True)


@edits_app.command("save")
def edits_save(production_id: uuid.UUID, file: Annotated[str, typer.Option()]):
    output(request("POST", f"/productions/{production_id}/edits", json={"recipe": read_json(file)}), True)


@edits_app.command("approve")
def edits_approve(edit_id: uuid.UUID):
    output(request("POST", f"/edits/{edit_id}/approve"), True)


@edits_app.command("preview")
def edits_preview(edit_id: uuid.UUID, start: float = 0, duration: float = 30):
    output(
        request(
            "POST", f"/edits/{edit_id}/preview", json={"start_seconds": start, "duration_seconds": duration}
        ),
        True,
    )


@edits_app.command("comment")
def edits_comment(edit_id: uuid.UUID, seconds: float, text: str):
    output(request("POST", f"/edits/{edit_id}/comments", json={"seconds": seconds, "text": text}), True)


@edits_app.command("compare")
def edits_compare(edit_id: uuid.UUID, other_id: uuid.UUID):
    output(request("GET", f"/edits/{edit_id}/compare/{other_id}"), True)


@edits_app.command("export")
def edits_export(edit_id: uuid.UUID, out: Annotated[str, typer.Option()]):
    from pathlib import Path

    Path(out).write_text(request("GET", f"/edits/{edit_id}/export", _format="text"), encoding="utf-8")
    typer.echo("Saved edit recipe")


@media_app.command("get")
def media_get(clip_id: uuid.UUID):
    output(request("GET", f"/media/{clip_id}"), True)


@media_app.command("download")
def media_download(clip_id: uuid.UUID, out: Annotated[str, typer.Option()]):
    clip = request("GET", f"/media/{clip_id}")
    if not clip.get("asset_id"):
        raise typer.BadParameter("Original has not been uploaded")
    output(request("GET", f"/assets/{clip['asset_id']}/download", _destination=out, _timeout=300), True)


@media_app.command("link-audio")
def media_audio(production_id: uuid.UUID, song_version_id: uuid.UUID):
    output(
        request(
            "POST",
            f"/productions/{production_id}/media/audio-source",
            json={"song_version_id": str(song_version_id)},
        ),
        True,
    )


@media_app.command("sync")
def media_sync(production_id: uuid.UUID, reference_id: uuid.UUID, target_id: uuid.UUID):
    output(
        request(
            "POST",
            f"/productions/{production_id}/media/sync",
            json={"reference_clip_id": str(reference_id), "target_clip_id": str(target_id)},
        ),
        True,
    )


@media_app.command("generations")
def media_generations(production_id: uuid.UUID, offset: int = 0):
    output(
        request("GET", f"/productions/{production_id}/media/generation-requests", params={"offset": offset}),
        True,
    )


@edits_app.command("get")
def edits_get(edit_id: uuid.UUID):
    output(request("GET", f"/edits/{edit_id}"), True)


@edits_app.command("from-direction")
def edits_direction(production_id: uuid.UUID, direction_id: uuid.UUID):
    output(
        request(
            "POST",
            f"/productions/{production_id}/edits/from-direction",
            json={"direction_id": str(direction_id)},
        ),
        True,
    )


@edits_app.command("comments")
def edits_comments(edit_id: uuid.UUID, offset: int = 0):
    output(request("GET", f"/edits/{edit_id}/comments", params={"offset": offset}), True)


@edits_app.command("resolve-comment")
def edits_resolve(comment_id: uuid.UUID):
    output(request("POST", f"/edit-comments/{comment_id}/resolve"), True)


finishing_app = typer.Typer(no_args_is_help=True)
app.add_typer(finishing_app, name="finishing")


@finishing_app.command("preflight")
def finish_preflight(edit_id: uuid.UUID, file: Annotated[str, typer.Option()]):
    output(request("POST", f"/edits/{edit_id}/finishing/preflight", json=read_json(file)), True)


@finishing_app.command("render")
def finish_render(edit_id: uuid.UUID, file: Annotated[str, typer.Option()]):
    output(request("POST", f"/edits/{edit_id}/exports", json=read_json(file)), True)


@finishing_app.command("list")
def finish_list(production_id: uuid.UUID, offset: int = 0):
    output(request("GET", f"/productions/{production_id}/exports", params={"offset": offset}), True)


@finishing_app.command("get")
def finish_get(export_id: uuid.UUID):
    output(request("GET", f"/exports/{export_id}"), True)


@finishing_app.command("approve")
def finish_approve(export_id: uuid.UUID, review: Annotated[str, typer.Option()]):
    output(request("POST", f"/exports/{export_id}/approve", json=read_json(review)), True)


@finishing_app.command("cancel")
def finish_cancel(export_id: uuid.UUID):
    output(request("POST", f"/exports/{export_id}/cancel"), True)


@finishing_app.command("resume")
def finish_resume(export_id: uuid.UUID):
    output(request("POST", f"/exports/{export_id}/resume"), True)


@finishing_app.command("report")
def finish_report(export_id: uuid.UUID, out: Annotated[str, typer.Option()]):
    from pathlib import Path

    Path(out).write_text(request("GET", f"/exports/{export_id}/report", _format="text"), encoding="utf-8")
    typer.echo("Saved final quality report")


@finishing_app.command("download")
def finish_download(export_id: uuid.UUID, out: Annotated[str, typer.Option()], kind: str = "video"):
    if kind not in {"video", "audio", "report"}:
        raise typer.BadParameter("kind must be video, audio or report")
    row = request("GET", f"/exports/{export_id}")
    asset = row.get(kind + "_asset_id")
    if not asset:
        raise typer.BadParameter("Deliverable is not ready")
    output(request("GET", f"/assets/{asset}/download", _destination=out, _timeout=300), True)


youtube_app = typer.Typer(no_args_is_help=True)
youtube_channels = typer.Typer(no_args_is_help=True)
youtube_packages = typer.Typer(no_args_is_help=True)
youtube_clips = typer.Typer(no_args_is_help=True)
youtube_releases = typer.Typer(no_args_is_help=True)
youtube_analytics = typer.Typer(no_args_is_help=True)
app.add_typer(youtube_app, name="youtube")
for group, name in [
    (youtube_channels, "channels"),
    (youtube_packages, "packages"),
    (youtube_clips, "clips"),
    (youtube_releases, "releases"),
    (youtube_analytics, "analytics"),
]:
    youtube_app.add_typer(group, name=name)


@youtube_channels.command("list")
def youtube_channel_list(offset: int = 0):
    output(request("GET", "/youtube/channels", params={"offset": offset}), True)


@youtube_channels.command("connect")
def youtube_channel_connect(
    accept_data_policy: Annotated[
        bool, typer.Option(help="Accept the YouTube data policy in docs/phase7.md and YouTube Terms")
    ] = False,
):
    if not accept_data_policy:
        raise typer.BadParameter("Read docs/phase7.md and pass --accept-data-policy before connecting")
    output(request("POST", "/youtube/connect", params={"privacy_accepted": True}), True)
    typer.echo("Open the authorization URL in a browser signed in to the same studio account.", err=True)


@youtube_channels.command("disconnect")
def youtube_channel_disconnect(channel_id: uuid.UUID):
    output(request("POST", f"/youtube/channels/{channel_id}/disconnect"), True)


@youtube_channels.command("playlists")
def youtube_channel_playlists(channel_id: uuid.UUID, page_token: str = ""):
    output(
        request("GET", f"/youtube/channels/{channel_id}/playlists", params={"page_token": page_token}), True
    )


@youtube_packages.command("create")
def youtube_package_create(production_id: uuid.UUID, file: Annotated[str, typer.Option()]):
    output(request("POST", f"/productions/{production_id}/youtube/packages", json=read_json(file)), True)


@youtube_packages.command("list")
def youtube_package_list(production_id: uuid.UUID, offset: int = 0):
    output(request("GET", f"/productions/{production_id}/youtube/packages", params={"offset": offset}), True)


@youtube_packages.command("get")
def youtube_package_get(package_id: uuid.UUID):
    output(request("GET", f"/youtube/packages/{package_id}"), True)


@youtube_packages.command("revise")
def youtube_package_revise(package_id: uuid.UUID, file: Annotated[str, typer.Option()]):
    output(request("POST", f"/youtube/packages/{package_id}/versions", json=read_json(file)), True)


@youtube_packages.command("approve")
def youtube_package_approve(package_id: uuid.UUID, review: Annotated[str, typer.Option()]):
    output(request("POST", f"/youtube/packages/{package_id}/approve", json=read_json(review)), True)


@youtube_packages.command("download")
def youtube_package_download(package_id: uuid.UUID, out: Annotated[str, typer.Option()]):
    output(request("GET", f"/youtube/packages/{package_id}/download", _destination=out, _timeout=120), True)


@youtube_clips.command("create")
def youtube_clip_create(export_id: uuid.UUID, file: Annotated[str, typer.Option()]):
    output(request("POST", f"/exports/{export_id}/youtube/clips", json=read_json(file)), True)


@youtube_clips.command("list")
def youtube_clip_list(production_id: uuid.UUID, offset: int = 0):
    output(request("GET", f"/productions/{production_id}/youtube/clips", params={"offset": offset}), True)


@youtube_clips.command("approve")
def youtube_clip_approve(clip_id: uuid.UUID, review: Annotated[str, typer.Option()]):
    output(request("POST", f"/youtube/clips/{clip_id}/approve", json=read_json(review)), True)


@youtube_clips.command("download")
def youtube_clip_download(clip_id: uuid.UUID, out: Annotated[str, typer.Option()]):
    clip = request("GET", f"/youtube/clips/{clip_id}")
    if not clip.get("asset_id"):
        raise typer.BadParameter("Clip is not ready")
    output(request("GET", f"/assets/{clip['asset_id']}/download", _destination=out, _timeout=300), True)


@youtube_releases.command("create")
def youtube_release_create(file: Annotated[str, typer.Option()]):
    output(request("POST", "/youtube/releases", json=read_json(file)), True)


@youtube_releases.command("list")
def youtube_release_list(offset: int = 0, month: str = "", channel_id: str = ""):
    output(
        request(
            "GET",
            "/youtube/releases",
            params={"offset": offset, "month": month, **({"channel_id": channel_id} if channel_id else {})},
        ),
        True,
    )


@youtube_releases.command("get")
def youtube_release_get(release_id: uuid.UUID):
    output(request("GET", f"/youtube/releases/{release_id}"), True)


@youtube_releases.command("approve")
def youtube_release_approve(release_id: uuid.UUID, review: Annotated[str, typer.Option()]):
    output(request("POST", f"/youtube/releases/{release_id}/approve", json=read_json(review)), True)


@youtube_releases.command("resume")
def youtube_release_resume(release_id: uuid.UUID):
    output(request("POST", f"/youtube/releases/{release_id}/resume"), True)


@youtube_releases.command("cancel")
def youtube_release_cancel(release_id: uuid.UUID):
    output(request("POST", f"/youtube/releases/{release_id}/cancel"), True)


@youtube_releases.command("reconcile")
def youtube_release_reconcile(release_id: uuid.UUID, file: Annotated[str, typer.Option()]):
    output(request("POST", f"/youtube/releases/{release_id}/reconcile", json=read_json(file)), True)


@youtube_releases.command("sync")
def youtube_release_sync(release_id: uuid.UUID):
    output(request("POST", f"/youtube/releases/{release_id}/sync"), True)


@youtube_analytics.command("fetch")
def youtube_analytics_fetch(channel_id: uuid.UUID, file: Annotated[str, typer.Option()]):
    output(request("POST", f"/youtube/channels/{channel_id}/analytics", json=read_json(file)), True)


@youtube_analytics.command("reports")
def youtube_analytics_reports(channel_id: uuid.UUID, offset: int = 0):
    output(request("GET", f"/youtube/channels/{channel_id}/analytics", params={"offset": offset}), True)
