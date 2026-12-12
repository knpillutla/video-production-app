"""Add reusable studio_images library table."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0020"
down_revision = "0019"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "studio_images",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", UUID(as_uuid=True), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("created_by_user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("style", sa.String(40), nullable=False, server_default="realistic"),
        sa.Column("genre", sa.String(60), nullable=False, server_default="romance"),
        sa.Column("source", sa.String(20), nullable=False, server_default="generated"),
        sa.Column("status", sa.String(30), nullable=False, server_default="ready"),
        sa.Column("prompt", sa.Text(), nullable=False, server_default=""),
        sa.Column("asset_id", UUID(as_uuid=True), sa.ForeignKey("media_assets.id"), nullable=True),
        sa.Column("performer_id", UUID(as_uuid=True), sa.ForeignKey("performers.id"), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("estimate_microusd", sa.BigInteger(), nullable=False, server_default="0"),
        sa.Column("actual_microusd", sa.BigInteger(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )
    op.create_index("ix_studio_images_workspace_id", "studio_images", ["workspace_id"])


def downgrade():
    op.drop_index("ix_studio_images_workspace_id", table_name="studio_images")
    op.drop_table("studio_images")

