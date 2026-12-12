"""Type-first productions with optional artists for still and narrative music videos."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import UUID

revision = "0015"
down_revision = "0014"
branch_labels = None
depends_on = None


def upgrade():
    op.alter_column("productions", "performer_id", existing_type=UUID(as_uuid=True), nullable=True)
    op.alter_column("productions", "identity_version_id", existing_type=UUID(as_uuid=True), nullable=True)
    op.add_column("productions", sa.Column("song_id", UUID(as_uuid=True), nullable=True))
    op.create_foreign_key("fk_production_song", "productions", "songs", ["song_id"], ["id"])
    op.create_index("ix_productions_song_id", "productions", ["song_id"])
    op.add_column("creative_plans", sa.Column("production_id", UUID(as_uuid=True), nullable=True))
    op.create_foreign_key(
        "fk_creative_production", "creative_plans", "productions", ["production_id"], ["id"]
    )
    op.create_index("ix_creative_plans_production_id", "creative_plans", ["production_id"])
    definition = (
        op.get_bind()
        .execute(sa.text("SELECT pg_get_functiondef('studio_production_lock()'::regprocedure)"))
        .scalar()
    )
    for field in ["performer_id", "identity_version_id", "workspace_id"]:
        definition = definition.replace(
            f"NEW.{field}<>OLD.{field}", f"NEW.{field} IS DISTINCT FROM OLD.{field}"
        )
    op.execute(sa.text(definition))


def downgrade():
    if (
        op.get_bind()
        .execute(
            sa.text(
                "SELECT EXISTS(SELECT 1 FROM productions WHERE performer_id IS NULL OR identity_version_id IS NULL)"
            )
        )
        .scalar()
    ):
        raise RuntimeError(
            "Standalone productions exist; migrate or remove them explicitly before downgrading"
        )
    op.drop_column("creative_plans", "production_id")
    op.drop_column("productions", "song_id")
    op.alter_column("productions", "identity_version_id", existing_type=UUID(as_uuid=True), nullable=False)
    op.alter_column("productions", "performer_id", existing_type=UUID(as_uuid=True), nullable=False)
