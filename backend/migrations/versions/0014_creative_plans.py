"""LLM interpretation of structured creative selections with explicit user overrides."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0014"
down_revision = "0013"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "creative_plans",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", UUID(as_uuid=True), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("created_by_user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("performer_id", UUID(as_uuid=True), sa.ForeignKey("performers.id")),
        sa.Column("song_id", UUID(as_uuid=True), sa.ForeignKey("songs.id")),
        sa.Column("lyrics_document_id", UUID(as_uuid=True), sa.ForeignKey("lyrics_documents.id")),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("idempotency_key", sa.String(64), unique=True, nullable=False),
        sa.Column("selection", JSONB(), nullable=False),
        sa.Column("provider", JSONB(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("prompt", sa.Text(), nullable=False),
        sa.Column("generated", JSONB(), nullable=False),
        sa.Column("effective", JSONB(), nullable=False),
        sa.Column("checkpoint", JSONB(), nullable=False),
        sa.Column("estimate_microusd", sa.BigInteger(), nullable=False),
        sa.Column("actual_microusd", sa.BigInteger()),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_creative_plans_workspace_id", "creative_plans", ["workspace_id"])
    op.create_index("ix_creative_plans_song_id", "creative_plans", ["song_id"])
    op.execute("""CREATE FUNCTION studio_creative_plan_lock() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF OLD.status<>'proposed' AND (NEW.selection IS DISTINCT FROM OLD.selection OR NEW.provider IS DISTINCT FROM OLD.provider OR NEW.prompt<>OLD.prompt OR NEW.fingerprint<>OLD.fingerprint OR NEW.estimate_microusd<>OLD.estimate_microusd) THEN RAISE EXCEPTION 'Approved creative inputs are immutable' USING ERRCODE='23514'; END IF;
    IF OLD.status='started' AND NEW.effective IS DISTINCT FROM OLD.effective THEN RAISE EXCEPTION 'Started creative briefs are immutable' USING ERRCODE='23514'; END IF; RETURN NEW; END $$;
    CREATE TRIGGER freeze_creative_plan BEFORE UPDATE ON creative_plans FOR EACH ROW EXECUTE FUNCTION studio_creative_plan_lock();""")


def downgrade():
    op.execute("DROP FUNCTION studio_creative_plan_lock() CASCADE")
    op.drop_table("creative_plans")
