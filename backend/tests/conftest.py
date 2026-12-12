import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.orm import Session

from musicstudio.api import app
from musicstudio.config import settings
from musicstudio.db import engine


@pytest.fixture(autouse=True)
def isolated_database(tmp_path, monkeypatch):
    if not engine().url.database.endswith("_test"):
        pytest.fail("Refusing to run destructive fixtures against a non-test database")
    monkeypatch.setattr(settings(), "media_root", tmp_path)
    with engine().begin() as connection:
        connection.execute(
            text(
                "TRUNCATE users, workspaces, workspace_members, sessions, workspace_invitations, prompt_presets, creative_instruction_versions, audit_logs, production_jobs, media_assets, performer_members, performers CASCADE"
            )
        )
    yield


@pytest.fixture
def db():
    with Session(engine()) as value:
        yield value


@pytest.fixture
def client():
    with TestClient(app) as value:
        yield value


@pytest.fixture
def auth():
    return {"Authorization": f"Bearer {settings().api_token}"}


@pytest.fixture
def access(db):
    from sqlalchemy import select

    from musicstudio.models import Membership
    from musicstudio.security import Access, provision

    user = provision(db, "local", "owner", "Studio producer")
    member = db.scalar(select(Membership).where(Membership.user_id == user.id))
    return Access(user.id, member.workspace_id, "owner")
