"""Approved bootstrap images for new artist identities."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0011"
down_revision = "0010"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "identity_image_plans",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("performer_id", UUID(as_uuid=True), sa.ForeignKey("performers.id"), nullable=False),
        sa.Column("identity_id", UUID(as_uuid=True), sa.ForeignKey("performer_versions.id")),
        sa.Column("workspace_id", UUID(as_uuid=True), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("created_by_user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False, unique=True),
        sa.Column("provider", JSONB(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("checkpoint", JSONB(), nullable=False),
        sa.Column("estimate_microusd", sa.BigInteger(), nullable=False),
        sa.Column("actual_microusd", sa.BigInteger()),
        sa.Column("approved_by_user_id", UUID(as_uuid=True), sa.ForeignKey("users.id")),
        sa.Column("group_asset_id", UUID(as_uuid=True), sa.ForeignKey("media_assets.id")),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    for column in ["performer_id", "workspace_id"]:
        op.create_index("ix_identity_image_plans_" + column, "identity_image_plans", [column])
    op.execute("""CREATE FUNCTION studio_identity_image_plan_lock() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF OLD.approved_by_user_id IS NOT NULL AND (NEW.payload IS DISTINCT FROM OLD.payload OR NEW.provider IS DISTINCT FROM OLD.provider OR NEW.fingerprint IS DISTINCT FROM OLD.fingerprint OR NEW.estimate_microusd IS DISTINCT FROM OLD.estimate_microusd OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id OR NEW.performer_id IS DISTINCT FROM OLD.performer_id OR NEW.identity_id IS DISTINCT FROM OLD.identity_id OR NEW.approved_by_user_id IS DISTINCT FROM OLD.approved_by_user_id) THEN RAISE EXCEPTION 'Approved identity image plan is immutable' USING ERRCODE='23514'; END IF; RETURN NEW; END $$;
    CREATE TRIGGER freeze_identity_image_plan BEFORE UPDATE ON identity_image_plans FOR EACH ROW EXECUTE FUNCTION studio_identity_image_plan_lock();""")

    op.execute("""CREATE FUNCTION studio_identity_group_asset_lock() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF EXISTS(SELECT 1 FROM identity_image_plans p JOIN performer_versions i ON p.identity_id=i.id WHERE i.status='approved' AND p.group_asset_id=OLD.id) THEN RAISE EXCEPTION 'Approved identity group image is immutable' USING ERRCODE='23514'; END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW; END $$;
    CREATE TRIGGER freeze_identity_group_asset BEFORE UPDATE OR DELETE ON media_assets FOR EACH ROW EXECUTE FUNCTION studio_identity_group_asset_lock();""")


def downgrade():
    op.execute(
        "DROP TRIGGER freeze_identity_group_asset ON media_assets; DROP FUNCTION studio_identity_group_asset_lock();"
    )
    op.execute(
        "DROP TRIGGER freeze_identity_image_plan ON identity_image_plans; DROP FUNCTION studio_identity_image_plan_lock();"
    )
    op.drop_table("identity_image_plans")
