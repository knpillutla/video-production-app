"""Tenant ownership, sessions and creative instructions. Legacy rows remain quarantined."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0002"
down_revision = "0001"
branch_labels = None
depends_on = None


def upgrade():
    uid = pg.UUID(as_uuid=True)
    date = sa.DateTime(timezone=True)
    op.create_table(
        "users",
        sa.Column("id", uid, primary_key=True),
        sa.Column("provider", sa.String(30), nullable=False),
        sa.Column("provider_subject", sa.String(255), unique=True, nullable=False),
        sa.Column("email", sa.String(255), nullable=False),
        sa.Column("email_verified", sa.Boolean, nullable=False),
        sa.Column("display_name", sa.String(160), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("platform_admin", sa.Boolean, nullable=False),
        sa.Column("created_at", date, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "workspaces",
        sa.Column("id", uid, primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("workspace_type", sa.String(20), nullable=False),
        sa.Column("owner_user_id", uid, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", date, nullable=False, server_default=sa.func.now()),
    )
    op.create_table(
        "workspace_members",
        sa.Column("id", uid, primary_key=True),
        sa.Column("workspace_id", uid, sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("user_id", uid, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("role", sa.String(30), nullable=False),
        sa.UniqueConstraint("workspace_id", "user_id"),
    )
    op.create_index("ix_workspace_members_workspace_id", "workspace_members", ["workspace_id"])
    op.create_index("ix_workspace_members_user_id", "workspace_members", ["user_id"])
    op.create_table(
        "sessions",
        sa.Column("id", uid, primary_key=True),
        sa.Column("user_id", uid, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("token_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("is_service", sa.Boolean, nullable=False),
        sa.Column("created_at", date, nullable=False, server_default=sa.func.now()),
        sa.Column("expires_at", date, nullable=False),
        sa.Column("revoked_at", date, nullable=True),
    )
    op.create_index("ix_sessions_user_id", "sessions", ["user_id"])
    op.create_table(
        "workspace_invitations",
        sa.Column("id", uid, primary_key=True),
        sa.Column("workspace_id", uid, sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("invited_email", sa.String(255), nullable=False),
        sa.Column("role", sa.String(30), nullable=False),
        sa.Column("token_hash", sa.String(64), unique=True, nullable=False),
        sa.Column("expires_at", date, nullable=False),
        sa.Column("accepted_at", date, nullable=True),
    )
    op.create_index("ix_workspace_invitations_workspace_id", "workspace_invitations", ["workspace_id"])
    for table in ("performers", "media_assets", "production_jobs", "audit_logs"):
        op.add_column(table, sa.Column("workspace_id", uid, sa.ForeignKey("workspaces.id"), nullable=True))
        op.add_column(table, sa.Column("created_by_user_id", uid, sa.ForeignKey("users.id"), nullable=True))
        op.create_index("ix_" + table + "_workspace_id", table, ["workspace_id"])
    op.create_table(
        "prompt_presets",
        sa.Column("id", uid, primary_key=True),
        sa.Column("workspace_id", uid, sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("created_by_user_id", uid, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("category", sa.String(50), nullable=False),
        sa.Column("content", sa.Text, nullable=False),
        sa.Column("created_at", date, nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_prompt_presets_workspace_id", "prompt_presets", ["workspace_id"])
    op.create_table(
        "creative_instruction_versions",
        sa.Column("id", uid, primary_key=True),
        sa.Column("workspace_id", uid, sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("created_by_user_id", uid, sa.ForeignKey("users.id"), nullable=False),
        sa.Column("performer_id", uid, sa.ForeignKey("performers.id"), nullable=False),
        sa.Column("version", sa.Integer, nullable=False),
        sa.Column("stage", sa.String(50), nullable=False),
        sa.Column("instruction_text", sa.Text, nullable=False),
        sa.Column("created_at", date, nullable=False, server_default=sa.func.now()),
        sa.UniqueConstraint("performer_id", "version"),
    )
    op.create_index(
        "ix_creative_instruction_versions_workspace_id", "creative_instruction_versions", ["workspace_id"]
    )
    op.create_index(
        "ix_creative_instruction_versions_performer_id", "creative_instruction_versions", ["performer_id"]
    )


def downgrade():
    for table in ("creative_instruction_versions", "prompt_presets"):
        op.drop_table(table)
    for table in ("audit_logs", "production_jobs", "media_assets", "performers"):
        op.drop_index("ix_" + table + "_workspace_id", table_name=table)
        op.drop_column(table, "created_by_user_id")
        op.drop_column(table, "workspace_id")
    for table in ("workspace_invitations", "sessions", "workspace_members", "workspaces", "users"):
        op.drop_table(table)
