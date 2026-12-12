"""Add base_model column to performer_loras to support Z-Image Turbo LoRA and Flux Dev LoRA."""

from alembic import op
import sqlalchemy as sa

revision = "0024"
down_revision = "0023"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "performer_loras",
        sa.Column("base_model", sa.String(40), nullable=False, server_default="flux-dev"),
    )


def downgrade():
    op.drop_column("performer_loras", "base_model")

