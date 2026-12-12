"""Add batch_id and batch_name to studio_images for grouping generations."""

from alembic import op
import sqlalchemy as sa

revision = "0023"
down_revision = "0022"
branch_labels = None
depends_on = None


def upgrade():
    op.add_column(
        "studio_images",
        sa.Column("batch_id", sa.UUID(as_uuid=True), nullable=True),
    )
    op.add_column(
        "studio_images",
        sa.Column("batch_name", sa.String(160), nullable=False, server_default=""),
    )
    op.create_index("ix_studio_images_batch_id", "studio_images", ["batch_id"])


def downgrade():
    op.drop_index("ix_studio_images_batch_id", table_name="studio_images")
    op.drop_column("studio_images", "batch_name")
    op.drop_column("studio_images", "batch_id")

