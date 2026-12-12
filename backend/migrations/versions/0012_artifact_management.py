"""Request history, albums and explicit artifact purge."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0012"
down_revision = "0011"
branch_labels = None
depends_on = None
GUARD = "IF TG_OP='DELETE' AND current_setting('musicstudio.authorized_purge', true)='on' THEN RETURN OLD; END IF;"


def upgrade():
    def common():
        return [
            sa.Column("id", UUID(as_uuid=True), primary_key=True),
            sa.Column("workspace_id", UUID(as_uuid=True), sa.ForeignKey("workspaces.id"), nullable=False),
            sa.Column("created_by_user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        ]

    def timestamp():
        return sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        )

    op.create_table(
        "albums",
        *common(),
        sa.Column("performer_id", UUID(as_uuid=True), sa.ForeignKey("performers.id")),
        sa.Column("title", sa.String(160), nullable=False),
        timestamp(),
    )
    op.create_index("ix_albums_workspace_id", "albums", ["workspace_id"])
    op.add_column("songs", sa.Column("album_id", UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_songs_album", "songs", "albums", ["album_id"], ["id"])
    op.create_index("ix_songs_album_id", "songs", ["album_id"])
    op.create_table(
        "model_calls",
        *common(),
        sa.Column("job_id", UUID(as_uuid=True), sa.ForeignKey("production_jobs.id"), nullable=False),
        sa.Column("platform", sa.String(50), nullable=False),
        sa.Column("endpoint", sa.String(500), nullable=False),
        sa.Column("content_type", sa.String(200), nullable=False),
        sa.Column("logical_key", sa.String(500), nullable=False),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("size", sa.BigInteger(), nullable=False),
        sa.Column("summary", JSONB(), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("http_status", sa.Integer()),
        timestamp(),
    )
    op.create_index("ix_model_calls_workspace_id", "model_calls", ["workspace_id"])
    op.create_index("ix_model_calls_job_id", "model_calls", ["job_id"])
    op.create_table(
        "artifact_deletions",
        *common(),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("error", sa.Text()),
        timestamp(),
    )
    op.create_index("ix_artifact_deletions_workspace_id", "artifact_deletions", ["workspace_id"])
    connection = op.get_bind()
    for (definition,) in connection.execute(
        sa.text(
            "SELECT pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname LIKE 'studio_%' AND p.prorettype='trigger'::regtype"
        )
    ):
        if "BEGIN" in definition:
            op.execute(sa.text(definition.replace("BEGIN", "BEGIN " + GUARD, 1)))


def downgrade():
    connection = op.get_bind()
    for (definition,) in connection.execute(
        sa.text(
            "SELECT pg_get_functiondef(p.oid) FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace WHERE n.nspname='public' AND p.proname LIKE 'studio_%' AND p.prorettype='trigger'::regtype"
        )
    ):
        op.execute(sa.text(definition.replace(GUARD, "")))
    op.drop_table("artifact_deletions")
    op.drop_table("model_calls")
    op.drop_column("songs", "album_id")
    op.drop_table("albums")
