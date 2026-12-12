"""Reviewed storyboards, locked cast and motion clip artifacts."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0016"
down_revision = "0015"
branch_labels = None
depends_on = None


def upgrade():
    for role in ["male", "female"]:
        op.add_column(
            "song_videos",
            sa.Column(
                role + "_identity_id",
                UUID(as_uuid=True),
                sa.ForeignKey("performer_versions.id"),
                nullable=True,
            ),
        )
    op.add_column("song_videos", sa.Column("motion", JSONB(), nullable=False, server_default="{}"))
    op.create_table(
        "song_video_clips",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", UUID(as_uuid=True), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("song_video_id", UUID(as_uuid=True), sa.ForeignKey("song_videos.id"), nullable=False),
        sa.Column("asset_id", UUID(as_uuid=True), sa.ForeignKey("media_assets.id"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.UniqueConstraint("song_video_id", "position"),
    )
    for column in ["workspace_id", "song_video_id"]:
        op.create_index("ix_song_video_clips_" + column, "song_video_clips", [column])
    op.execute("""CREATE FUNCTION studio_motion_lock() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF OLD.status <> 'proposed' AND (NEW.male_identity_id IS DISTINCT FROM OLD.male_identity_id OR NEW.female_identity_id IS DISTINCT FROM OLD.female_identity_id) THEN RAISE EXCEPTION 'Approved scene cast is immutable' USING ERRCODE='23514'; END IF;
    IF OLD.motion->>'approved' = 'true' AND NEW.motion IS DISTINCT FROM OLD.motion THEN RAISE EXCEPTION 'Approved motion plan is immutable' USING ERRCODE='23514'; END IF;
    RETURN NEW; END $$;
    CREATE TRIGGER freeze_song_motion BEFORE UPDATE ON song_videos FOR EACH ROW EXECUTE FUNCTION studio_motion_lock();""")


def downgrade():
    op.execute("DROP FUNCTION studio_motion_lock() CASCADE")
    op.drop_table("song_video_clips")
    for column in ["motion", "female_identity_id", "male_identity_id"]:
        op.drop_column("song_videos", column)

