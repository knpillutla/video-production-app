"""Phase 5 media, generation checkpoints and nondestructive edits."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0008"
down_revision = "0007"
branch_labels = None
depends_on = None


def common():
    return [
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("workspace_id", sa.UUID(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("created_by_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    ]


def approval():
    return [
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
    ]


def upgrade():
    op.create_table(
        "media_clips",
        *common(),
        *approval(),
        sa.Column("production_id", sa.UUID(), sa.ForeignKey("productions.id"), nullable=False),
        sa.Column("kind", sa.String(20), nullable=False),
        sa.Column("origin", sa.String(30), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("asset_id", sa.UUID(), sa.ForeignKey("media_assets.id"), nullable=True),
        sa.Column("proxy_asset_id", sa.UUID(), sa.ForeignKey("media_assets.id"), nullable=True),
        sa.Column("poster_asset_id", sa.UUID(), sa.ForeignKey("media_assets.id"), nullable=True),
        sa.Column("details", postgresql.JSONB(), nullable=False),
        sa.CheckConstraint("status IN ('uploading','processing','draft','approved','rejected')"),
    )
    op.create_table(
        "media_generation_requests",
        *common(),
        sa.Column("production_id", sa.UUID(), sa.ForeignKey("productions.id"), nullable=False),
        sa.Column("role", sa.String(20), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False, unique=True),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("provider", postgresql.JSONB(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("payload", postgresql.JSONB(), nullable=False),
        sa.Column("estimate_microusd", sa.BigInteger(), nullable=False),
        sa.Column("actual_microusd", sa.BigInteger(), nullable=True),
        sa.Column("provider_job_id", sa.String(200), nullable=True),
        sa.Column("response_data", postgresql.JSONB(), nullable=False),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("approved_by_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
    )
    op.create_table(
        "edit_versions",
        *common(),
        *approval(),
        sa.Column("production_id", sa.UUID(), sa.ForeignKey("productions.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        sa.Column("content", postgresql.JSONB(), nullable=False),
        sa.UniqueConstraint("production_id", "version"),
        sa.CheckConstraint("status IN ('draft','approved')"),
    )
    op.create_table(
        "edit_comments",
        *common(),
        sa.Column("edit_id", sa.UUID(), sa.ForeignKey("edit_versions.id"), nullable=False),
        sa.Column("seconds", sa.Float(), nullable=False),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("resolved", sa.Boolean(), nullable=False),
    )
    for table in ("media_clips", "media_generation_requests", "edit_versions", "edit_comments"):
        op.create_index("ix_" + table + "_workspace_id", table, ["workspace_id"])
        key = "edit_id" if table == "edit_comments" else "production_id"
        op.create_index("ix_" + table + "_" + key, table, [key])
    for table in ("media_clips", "edit_versions"):
        op.execute(
            f"CREATE TRIGGER freeze_approved BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION studio_frozen_approval()"
        )
    op.execute("""CREATE FUNCTION studio_media_asset_lock() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF EXISTS(SELECT 1 FROM media_clips WHERE status='approved' AND (asset_id=OLD.id OR proxy_asset_id=OLD.id OR poster_asset_id=OLD.id)) THEN
        RAISE EXCEPTION 'Approved media assets are immutable' USING ERRCODE='23514';
      END IF;
      IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW;
    END $$;
    CREATE TRIGGER freeze_media_asset BEFORE UPDATE OR DELETE ON media_assets FOR EACH ROW EXECUTE FUNCTION studio_media_asset_lock();""")


def downgrade():
    op.execute("DROP TRIGGER freeze_media_asset ON media_assets; DROP FUNCTION studio_media_asset_lock();")
    for table in ("edit_comments", "edit_versions", "media_generation_requests", "media_clips"):
        op.drop_table(table)
