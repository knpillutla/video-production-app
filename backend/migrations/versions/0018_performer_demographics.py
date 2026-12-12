"""Add country and ethnicity to performers."""

import sqlalchemy as sa
from alembic import op

revision = "0018"
down_revision = "0017"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "performers",
        sa.Column("country", sa.String(100), nullable=False, server_default=""),
    )
    op.add_column(
        "performers",
        sa.Column("ethnicity", sa.String(100), nullable=False, server_default=""),
    )


def downgrade():
    op.drop_column("performers", "ethnicity")
    op.drop_column("performers", "country")

