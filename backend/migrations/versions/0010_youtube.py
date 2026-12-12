"""YouTube operations and immutable editorial approvals."""

from alembic import op

revision = "0010"
down_revision = "0009"
branch_labels = None
depends_on = None
TABLES = ["youtube_channels", "youtube_packages", "youtube_clips", "youtube_releases", "youtube_analytics"]


def upgrade():
    op.execute(
        "\nCREATE TABLE youtube_channels (\n\tid UUID NOT NULL, \n\tworkspace_id UUID NOT NULL, \n\tcreated_by_user_id UUID NOT NULL, \n\tyoutube_id VARCHAR(100) NOT NULL, \n\ttitle VARCHAR(200) NOT NULL, \n\tstatus VARCHAR(30) NOT NULL, \n\tcredentials TEXT NOT NULL, \n\tscopes JSONB NOT NULL, \n\tdetails JSONB NOT NULL, \n\texpires_at TIMESTAMP WITH TIME ZONE NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (workspace_id, youtube_id), \n\tFOREIGN KEY(workspace_id) REFERENCES workspaces (id), \n\tFOREIGN KEY(created_by_user_id) REFERENCES users (id)\n)\n\n"
    )
    op.execute("CREATE INDEX ix_youtube_channels_workspace_id ON youtube_channels (workspace_id)")
    op.execute(
        "\nCREATE TABLE youtube_packages (\n\tid UUID NOT NULL, \n\tproduction_id UUID NOT NULL, \n\tfinal_export_id UUID NOT NULL, \n\tworkspace_id UUID NOT NULL, \n\tcreated_by_user_id UUID NOT NULL, \n\tversion INTEGER NOT NULL, \n\tstatus VARCHAR(30) NOT NULL, \n\tcontent JSONB NOT NULL, \n\tapproved_at TIMESTAMP WITH TIME ZONE, \n\tapproved_by_user_id UUID, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tUNIQUE (production_id, version), \n\tFOREIGN KEY(production_id) REFERENCES productions (id), \n\tFOREIGN KEY(final_export_id) REFERENCES final_exports (id), \n\tFOREIGN KEY(workspace_id) REFERENCES workspaces (id), \n\tFOREIGN KEY(created_by_user_id) REFERENCES users (id), \n\tFOREIGN KEY(approved_by_user_id) REFERENCES users (id)\n)\n\n"
    )
    op.execute("CREATE INDEX ix_youtube_packages_production_id ON youtube_packages (production_id)")
    op.execute("CREATE INDEX ix_youtube_packages_workspace_id ON youtube_packages (workspace_id)")
    op.execute(
        "\nCREATE TABLE youtube_clips (\n\tid UUID NOT NULL, \n\tfinal_export_id UUID NOT NULL, \n\tproduction_id UUID NOT NULL, \n\tworkspace_id UUID NOT NULL, \n\tcreated_by_user_id UUID NOT NULL, \n\tstatus VARCHAR(30) NOT NULL, \n\tsettings JSONB NOT NULL, \n\treport JSONB NOT NULL, \n\tasset_id UUID, \n\tapproved_at TIMESTAMP WITH TIME ZONE, \n\tapproved_by_user_id UUID, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(final_export_id) REFERENCES final_exports (id), \n\tFOREIGN KEY(production_id) REFERENCES productions (id), \n\tFOREIGN KEY(workspace_id) REFERENCES workspaces (id), \n\tFOREIGN KEY(created_by_user_id) REFERENCES users (id), \n\tFOREIGN KEY(asset_id) REFERENCES media_assets (id), \n\tFOREIGN KEY(approved_by_user_id) REFERENCES users (id)\n)\n\n"
    )
    op.execute("CREATE INDEX ix_youtube_clips_final_export_id ON youtube_clips (final_export_id)")
    op.execute("CREATE INDEX ix_youtube_clips_production_id ON youtube_clips (production_id)")
    op.execute("CREATE INDEX ix_youtube_clips_workspace_id ON youtube_clips (workspace_id)")
    op.execute(
        "\nCREATE TABLE youtube_releases (\n\tid UUID NOT NULL, \n\tpackage_id UUID NOT NULL, \n\tchannel_id UUID NOT NULL, \n\tclip_id UUID, \n\tproduction_id UUID NOT NULL, \n\tworkspace_id UUID NOT NULL, \n\tcreated_by_user_id UUID NOT NULL, \n\tstatus VARCHAR(40) NOT NULL, \n\tplan JSONB NOT NULL, \n\tcheckpoint JSONB NOT NULL, \n\tremote_video_id VARCHAR(100), \n\tremote_status JSONB NOT NULL, \n\terror TEXT, \n\tapproved_at TIMESTAMP WITH TIME ZONE, \n\tapproved_by_user_id UUID, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(package_id) REFERENCES youtube_packages (id), \n\tFOREIGN KEY(channel_id) REFERENCES youtube_channels (id), \n\tFOREIGN KEY(clip_id) REFERENCES youtube_clips (id), \n\tFOREIGN KEY(production_id) REFERENCES productions (id), \n\tFOREIGN KEY(workspace_id) REFERENCES workspaces (id), \n\tFOREIGN KEY(created_by_user_id) REFERENCES users (id), \n\tFOREIGN KEY(approved_by_user_id) REFERENCES users (id)\n)\n\n"
    )
    op.execute("CREATE INDEX ix_youtube_releases_channel_id ON youtube_releases (channel_id)")
    op.execute("CREATE INDEX ix_youtube_releases_package_id ON youtube_releases (package_id)")
    op.execute("CREATE INDEX ix_youtube_releases_production_id ON youtube_releases (production_id)")
    op.execute("CREATE INDEX ix_youtube_releases_workspace_id ON youtube_releases (workspace_id)")
    op.execute(
        "\nCREATE TABLE youtube_analytics (\n\tid UUID NOT NULL, \n\tchannel_id UUID NOT NULL, \n\tworkspace_id UUID NOT NULL, \n\tcreated_by_user_id UUID NOT NULL, \n\treport JSONB NOT NULL, \n\tcreated_at TIMESTAMP WITH TIME ZONE DEFAULT now() NOT NULL, \n\tPRIMARY KEY (id), \n\tFOREIGN KEY(channel_id) REFERENCES youtube_channels (id), \n\tFOREIGN KEY(workspace_id) REFERENCES workspaces (id), \n\tFOREIGN KEY(created_by_user_id) REFERENCES users (id)\n)\n\n"
    )
    op.execute("CREATE INDEX ix_youtube_analytics_channel_id ON youtube_analytics (channel_id)")
    op.execute("CREATE INDEX ix_youtube_analytics_workspace_id ON youtube_analytics (workspace_id)")
    for name in ["youtube_packages", "youtube_clips"]:
        op.execute(
            f"CREATE TRIGGER freeze_approved BEFORE UPDATE OR DELETE ON {name} FOR EACH ROW EXECUTE FUNCTION studio_frozen_approval()"
        )
    op.execute("""CREATE FUNCTION studio_youtube_approval_lock() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF OLD.approved_at IS NOT NULL AND (NEW.plan IS DISTINCT FROM OLD.plan OR NEW.package_id IS DISTINCT FROM OLD.package_id OR NEW.channel_id IS DISTINCT FROM OLD.channel_id OR NEW.clip_id IS DISTINCT FROM OLD.clip_id OR NEW.workspace_id IS DISTINCT FROM OLD.workspace_id OR NEW.production_id IS DISTINCT FROM OLD.production_id OR NEW.approved_by_user_id IS DISTINCT FROM OLD.approved_by_user_id OR NEW.approved_at IS DISTINCT FROM OLD.approved_at) THEN RAISE EXCEPTION 'Approved publication plan is immutable' USING ERRCODE='23514'; END IF; RETURN NEW; END $$;
    CREATE TRIGGER freeze_publication_plan BEFORE UPDATE ON youtube_releases FOR EACH ROW EXECUTE FUNCTION studio_youtube_approval_lock();
    CREATE FUNCTION studio_youtube_asset_lock() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN
    IF EXISTS(SELECT 1 FROM youtube_clips WHERE status='approved' AND asset_id=OLD.id) OR EXISTS(SELECT 1 FROM youtube_packages WHERE status='approved' AND content->'thumbnail_asset_ids' ? OLD.id::text) THEN RAISE EXCEPTION 'Approved publication asset is immutable' USING ERRCODE='23514'; END IF;
    IF TG_OP='DELETE' THEN RETURN OLD; END IF; RETURN NEW; END $$;
    CREATE TRIGGER freeze_youtube_asset BEFORE UPDATE OR DELETE ON media_assets FOR EACH ROW EXECUTE FUNCTION studio_youtube_asset_lock();""")


def downgrade():
    op.execute(
        "DROP TRIGGER freeze_youtube_asset ON media_assets; DROP FUNCTION studio_youtube_asset_lock(); DROP TRIGGER freeze_publication_plan ON youtube_releases; DROP FUNCTION studio_youtube_approval_lock();"
    )
    for name in reversed(TABLES):
        op.drop_table(name)
