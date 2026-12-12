"""Add language, culture, country, and region to studio_images."""

import sqlalchemy as sa
from alembic import op

revision = "0021"
down_revision = "0020"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "studio_images",
        sa.Column("language", sa.String(20), nullable=False, server_default="te"),
    )
    op.add_column(
        "studio_images",
        sa.Column("culture", sa.String(100), nullable=False, server_default=""),
    )
    op.add_column(
        "studio_images",
        sa.Column("country", sa.String(100), nullable=False, server_default=""),
    )
    op.add_column(
        "studio_images",
        sa.Column("region", sa.String(100), nullable=False, server_default=""),
    )


def downgrade():
    op.drop_column("studio_images", "region")
    op.drop_column("studio_images", "country")
    op.drop_column("studio_images", "culture")
    op.drop_column("studio_images", "language")

