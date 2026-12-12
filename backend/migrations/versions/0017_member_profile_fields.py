"""Add gender and performance_mode to performer_members."""

import sqlalchemy as sa
from alembic import op

revision = "0017"
down_revision = "0016"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "performer_members",
        sa.Column("gender", sa.String(30), nullable=False, server_default="unspecified"),
    )
    op.add_column(
        "performer_members",
        sa.Column("performance_mode", sa.String(30), nullable=False, server_default="vocal"),
    )


def downgrade():
    op.drop_column("performer_members", "performance_mode")
    op.drop_column("performer_members", "gender")

