"""Finishing exports, large deliverable sizes and immutable final approvals."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0009"
down_revision = "0008"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("media_assets", "size", type_=sa.BigInteger(), existing_type=sa.Integer())
    op.create_table(
        "final_exports",
        sa.Column("id", sa.UUID(), primary_key=True),
        sa.Column("production_id", sa.UUID(), sa.ForeignKey("productions.id"), nullable=False),
        sa.Column("edit_id", sa.UUID(), sa.ForeignKey("edit_versions.id"), nullable=False),
        sa.Column("workspace_id", sa.UUID(), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("created_by_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("version", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(20), nullable=False),
        *[
            sa.Column(name, postgresql.JSONB(), nullable=False)
            for name in ["settings", "report", "checkpoint", "review"]
        ],
        *[
            sa.Column(name, sa.UUID(), sa.ForeignKey("media_assets.id"), nullable=True)
            for name in ["video_asset_id", "audio_asset_id", "report_asset_id"]
        ],
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("approved_by_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.UniqueConstraint("production_id", "version"),
        sa.CheckConstraint("status IN ('queued','rendering','needs_review','failed','approved','cancelled')"),
    )
    for key in ["production_id", "edit_id", "workspace_id"]:
        op.create_index("ix_final_exports_" + key, "final_exports", [key])
    op.execute(
        "CREATE TRIGGER freeze_approved BEFORE UPDATE OR DELETE ON final_exports FOR EACH ROW EXECUTE FUNCTION studio_frozen_approval()"
    )
    op.execute("""CREATE FUNCTION studio_final_asset_lock() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF EXISTS(SELECT 1 FROM final_exports WHERE status='approved' AND (video_asset_id=OLD.id OR audio_asset_id=OLD.id OR report_asset_id=OLD.id)) THEN RAISE EXCEPTION 'Approved final assets are immutable' USING ERRCODE='23514'; END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW; END $$;
    CREATE TRIGGER freeze_final_asset BEFORE UPDATE OR DELETE ON media_assets FOR EACH ROW EXECUTE FUNCTION studio_final_asset_lock();""")


def downgrade():
    op.execute("DROP TRIGGER freeze_final_asset ON media_assets; DROP FUNCTION studio_final_asset_lock();")
    op.drop_table("final_exports")
    op.alter_column("media_assets", "size", type_=sa.Integer(), existing_type=sa.BigInteger())
