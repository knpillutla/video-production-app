"""Add performer_loras table for character LoRA training."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0022"
down_revision = "0021"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "performer_loras",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", UUID(as_uuid=True), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("performer_id", UUID(as_uuid=True), sa.ForeignKey("performers.id"), nullable=False),
        sa.Column("created_by_user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("status", sa.String(30), nullable=False, server_default="running"),
        sa.Column("trigger_word", sa.String(80), nullable=False),
        sa.Column("lora_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("config_url", sa.Text(), nullable=False, server_default=""),
        sa.Column("fal_task", sa.String(200), nullable=False, server_default=""),
        sa.Column("steps", sa.Integer(), nullable=False, server_default="1000"),
        sa.Column("image_count", sa.Integer(), nullable=False, server_default="0"),
        sa.Column("estimate_microusd", sa.BigInteger(), nullable=False, server_default="2000000"),
        sa.Column("actual_microusd", sa.BigInteger(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_performer_loras_workspace_id", "performer_loras", ["workspace_id"])
    op.create_index("ix_performer_loras_performer_id", "performer_loras", ["performer_id"])


def downgrade():
    op.drop_index("ix_performer_loras_performer_id", table_name="performer_loras")
    op.drop_index("ix_performer_loras_workspace_id", table_name="performer_loras")
    op.drop_table("performer_loras")

