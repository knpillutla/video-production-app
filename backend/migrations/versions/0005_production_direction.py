"""Production direction and reusable stage profiles."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision = "0005"
down_revision = "0004"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("direction_plans", "stage_profiles"):
        columns = [
            sa.Column("id", sa.UUID(), primary_key=True),
            sa.Column("workspace_id", sa.UUID(), sa.ForeignKey("workspaces.id"), nullable=False),
            sa.Column("created_by_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=False),
            sa.Column("version", sa.Integer(), nullable=False),
            sa.Column("status", sa.String(20), nullable=False),
            sa.Column("content", postgresql.JSONB(), nullable=False),
            sa.Column("approved_by_user_id", sa.UUID(), sa.ForeignKey("users.id"), nullable=True),
            sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
            sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
            sa.CheckConstraint("status IN ('draft','approved')"),
        ]
        if table == "direction_plans":
            columns += [
                sa.Column("production_id", sa.UUID(), sa.ForeignKey("productions.id"), nullable=False),
                sa.Column(
                    "look_bible_id", sa.UUID(), sa.ForeignKey("production_look_bibles.id"), nullable=False
                ),
                sa.UniqueConstraint("production_id", "version"),
            ]
        else:
            columns += [
                sa.Column("name", sa.String(160), nullable=False),
                sa.UniqueConstraint("workspace_id", "name", "version"),
            ]
        op.create_table(table, *columns)
        op.create_index(f"ix_{table}_workspace_id", table, ["workspace_id"])
        op.execute(
            f"CREATE TRIGGER freeze_approved BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION studio_frozen_approval()"
        )
    op.create_index("ix_direction_plans_production_id", "direction_plans", ["production_id"])


def downgrade():
    op.drop_table("direction_plans")
    op.drop_table("stage_profiles")
