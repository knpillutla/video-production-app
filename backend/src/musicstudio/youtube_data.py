"""Conservative deletion of connected-service caches; original media is preserved."""

from datetime import datetime, timedelta, timezone

from sqlalchemy import delete, or_, select
from sqlalchemy.orm import Session

from musicstudio.db import engine
from musicstudio.models import Job, YouTubeAnalytics, YouTubeChannel, YouTubeRelease


def purge_channel(db, channel, status="disconnected", revoked=False):
    releases = list(db.scalars(select(YouTubeRelease.id).where(YouTubeRelease.channel_id == channel.id)))
    jobs = db.scalars(
        select(Job).where(
            Job.workspace_id == channel.workspace_id,
            Job.kind.in_(["youtube_publish", "youtube_sync", "youtube_analytics"]),
            or_(
                Job.id.in_(releases),
                Job.payload["release_id"].astext.in_([str(v) for v in releases]),
                Job.payload["channel_id"].astext == str(channel.id),
            ),
        )
    ).all()
    for job in jobs:
        job.status = "cancelled"
        job.payload = {}
        job.result = {}
        job.error = "Connected channel data removed; reconnect before creating new operations"
        job.lease_until = None
    db.execute(delete(YouTubeAnalytics).where(YouTubeAnalytics.channel_id == channel.id))
    db.execute(delete(YouTubeRelease).where(YouTubeRelease.channel_id == channel.id))
    channel.credentials = ""
    channel.youtube_id = "removed-" + str(channel.id)
    channel.title = "Disconnected channel"
    channel.scopes = []
    channel.status = status
    channel.details = {"google_revocation_confirmed": revoked, "data_removed": True}
    channel.expires_at = datetime.now(timezone.utc)


def expire_caches(db, now=None):
    """29-day absolute cache lifetime, checked hourly; no Google requests or writes."""
    now = now or datetime.now(timezone.utc)
    cutoff = now - timedelta(days=29)
    count = 0
    for channel in db.scalars(
        select(YouTubeChannel).where(YouTubeChannel.credentials != "").with_for_update()
    ):
        authorized = channel.details.get("authorized_at")
        try:
            since = datetime.fromisoformat(authorized) if authorized else channel.created_at
        except (ValueError, TypeError):
            since = channel.created_at
        if since < cutoff:
            purge_channel(db, channel, status="reauthorization_required")
            count += 1
    db.execute(delete(YouTubeAnalytics).where(YouTubeAnalytics.created_at < cutoff))
    # Reauthorization must not extend the lifetime of old video responses or upload sessions.
    for release in db.scalars(select(YouTubeRelease).where(YouTubeRelease.created_at < cutoff)):
        jobs = db.scalars(
            select(Job).where(or_(Job.id == release.id, Job.payload["release_id"].astext == str(release.id)))
        )
        for job in jobs:
            job.status = "cancelled"
            job.payload = {}
            job.result = {}
            job.error = "YouTube cache lifetime expired"
            job.lease_until = None
        db.delete(release)
    return count


def maintenance():
    with Session(engine()) as db:
        count = expire_caches(db)
        db.commit()
        return {"expired_channels": count}
