"""Add age to performer_members."""

import sqlalchemy as sa
from alembic import op

revision = "0019"
down_revision = "0018"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column("performer_members", sa.Column("age", sa.Integer(), nullable=True))


def downgrade():
    op.drop_column("performer_members", "age")

