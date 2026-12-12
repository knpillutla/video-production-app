"""Standalone still-image song videos."""

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import JSONB, UUID

revision = "0013"
down_revision = "0012"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "song_videos",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", UUID(as_uuid=True), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("created_by_user_id", UUID(as_uuid=True), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("song_id", UUID(as_uuid=True), sa.ForeignKey("songs.id"), nullable=False),
        sa.Column("song_version_id", UUID(as_uuid=True), sa.ForeignKey("song_versions.id"), nullable=False),
        sa.Column("video_asset_id", UUID(as_uuid=True), sa.ForeignKey("media_assets.id")),
        sa.Column("title", sa.String(160), nullable=False),
        sa.Column("status", sa.String(30), nullable=False),
        sa.Column("idempotency_key", sa.String(64), nullable=False, unique=True),
        sa.Column("provider", JSONB(), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("payload", JSONB(), nullable=False),
        sa.Column("checkpoint", JSONB(), nullable=False),
        sa.Column("estimate_microusd", sa.BigInteger(), nullable=False),
        sa.Column("actual_microusd", sa.BigInteger()),
        sa.Column("error", sa.Text()),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
    )
    op.create_index("ix_song_videos_workspace_id", "song_videos", ["workspace_id"])
    op.create_index("ix_song_videos_song_id", "song_videos", ["song_id"])
    op.create_table(
        "song_video_images",
        sa.Column("id", UUID(as_uuid=True), primary_key=True),
        sa.Column("workspace_id", UUID(as_uuid=True), sa.ForeignKey("workspaces.id"), nullable=False),
        sa.Column("song_video_id", UUID(as_uuid=True), sa.ForeignKey("song_videos.id"), nullable=False),
        sa.Column("asset_id", UUID(as_uuid=True), sa.ForeignKey("media_assets.id"), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.UniqueConstraint("song_video_id", "position"),
    )
    op.create_index("ix_song_video_images_workspace_id", "song_video_images", ["workspace_id"])
    op.create_index("ix_song_video_images_song_video_id", "song_video_images", ["song_video_id"])
    op.execute("""CREATE FUNCTION studio_song_video_lock() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF OLD.status <> 'proposed' AND (NEW.payload IS DISTINCT FROM OLD.payload OR NEW.provider IS DISTINCT FROM OLD.provider OR NEW.fingerprint <> OLD.fingerprint OR NEW.estimate_microusd <> OLD.estimate_microusd OR NEW.song_version_id <> OLD.song_version_id OR NEW.song_id <> OLD.song_id OR NEW.workspace_id <> OLD.workspace_id) THEN RAISE EXCEPTION 'Approved song-video inputs are immutable' USING ERRCODE='23514'; END IF; RETURN NEW; END $$;
    CREATE TRIGGER freeze_song_video_plan BEFORE UPDATE ON song_videos FOR EACH ROW EXECUTE FUNCTION studio_song_video_lock();""")


def downgrade():
    op.execute("DROP FUNCTION studio_song_video_lock() CASCADE")
    op.drop_table("song_video_images")
    op.drop_table("song_videos")
