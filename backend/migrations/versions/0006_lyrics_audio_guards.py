"""Protect approved lyrics, audio masters and analysis history."""

from alembic import op

revision = "0006"
down_revision = "0005"
branch_labels = None
depends_on = None


def upgrade():
    for table in ("lyrics_versions", "song_versions"):
        op.execute(
            f"CREATE TRIGGER freeze_approved BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION studio_frozen_approval()"
        )
    op.execute("""
    CREATE FUNCTION studio_analysis_lock() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN RAISE EXCEPTION 'Analysis revisions are append only' USING ERRCODE='23514'; END $$;
    CREATE TRIGGER freeze_analysis BEFORE UPDATE OR DELETE ON audio_analyses FOR EACH ROW EXECUTE FUNCTION studio_analysis_lock();
    CREATE FUNCTION studio_audio_asset_lock() RETURNS trigger LANGUAGE plpgsql AS $$
    BEGIN
      IF EXISTS(SELECT 1 FROM song_versions WHERE asset_id=OLD.id AND status='approved') THEN
        RAISE EXCEPTION 'Approved audio assets are immutable' USING ERRCODE='23514';
      END IF;
      IF TG_OP='DELETE' THEN RETURN OLD; END IF;
      RETURN NEW;
    END $$;
    CREATE TRIGGER freeze_approved_audio_asset BEFORE UPDATE OR DELETE ON media_assets FOR EACH ROW EXECUTE FUNCTION studio_audio_asset_lock();
    """)


def downgrade():
    op.execute(
        "DROP TRIGGER freeze_approved_audio_asset ON media_assets; DROP FUNCTION studio_audio_asset_lock(); DROP FUNCTION studio_analysis_lock() CASCADE;"
    )
    for table in ("lyrics_versions", "song_versions"):
        op.execute(f"DROP TRIGGER freeze_approved ON {table}")
