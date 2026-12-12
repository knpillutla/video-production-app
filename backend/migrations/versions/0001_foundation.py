"""Foundation schema; deliberately frozen independently of runtime models."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql as pg

revision = "0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "performers",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("performer_type", sa.String(20), nullable=False),
        sa.Column("culture", sa.String(100), nullable=False),
        sa.Column("region", sa.String(100), nullable=False),
        sa.Column("languages", pg.JSONB, nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("performer_type IN ('solo','duo','band','ensemble','choir','orchestra')"),
    )
    op.create_index("ix_performers_name", "performers", ["name"])
    op.create_table(
        "performer_members",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("performer_id", pg.UUID(as_uuid=True), sa.ForeignKey("performers.id"), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("role", sa.String(100), nullable=False),
        sa.Column("instruments", pg.JSONB, nullable=False),
    )
    op.create_index("ix_performer_members_performer_id", "performer_members", ["performer_id"])
    op.create_table(
        "media_assets",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("logical_key", sa.String(500), nullable=False, unique=True),
        sa.Column("checksum", sa.String(64), nullable=False),
        sa.Column("size", sa.Integer, nullable=False),
        sa.Column("media_type", sa.String(100), nullable=False),
        sa.Column("source", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("size >= 0"),
    )
    op.create_table(
        "production_jobs",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("idempotency_key", sa.String(100), nullable=False, unique=True),
        sa.Column("kind", sa.String(50), nullable=False),
        sa.Column("queue", sa.String(30), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("attempts", sa.Integer, nullable=False),
        sa.Column("result", pg.JSONB, nullable=False),
        sa.Column("error", sa.Text, nullable=True),
        sa.Column("lease_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "next_dispatch_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.CheckConstraint("status IN ('queued','running','succeeded','failed','cancelled')"),
    )
    op.create_index("ix_jobs_dispatch", "production_jobs", ["status", "next_dispatch_at"])
    op.create_table(
        "audit_logs",
        sa.Column("id", pg.UUID(as_uuid=True), primary_key=True),
        sa.Column("action", sa.String(100), nullable=False),
        sa.Column("entity_id", pg.UUID(as_uuid=True), nullable=False),
        sa.Column("actor", sa.String(100), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )


def downgrade():
    for name in ["audit_logs", "production_jobs", "media_assets", "performer_members", "performers"]:
        op.drop_table(name)
