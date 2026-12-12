# Phase 7 — YouTube operations

Phase 7 implements local YouTube channel authorization, editorial packages, thumbnails, derived clips, release approvals, resumable publication and supported analytics. Open **YouTube** for channel operations or **Publishing** from a production's finishing page. UI and CLI use the same workspace-scoped API. Google transport tests are simulated; an authorized account is required to verify real consent, upload, channel eligibility and analytics.

## Editorial workflow

1. Approve a final export in Finishing. Original masters remain unchanged.
2. Generate a package with Telugu, Tamil, Hindi or English metadata. Supply song type (concert, love song, melody, soulful, etc.), mood, theme, genre, intended audience and up to 12 keywords. Production title, artist and format provide the base context. Suggestions use local deterministic editorial rules, not a paid language-model request. They produce six distinct title angles, a contextual description and relevant tags. Human review decides accuracy and appeal; no CTR, recommendation placement, audience growth or monetization is guaranteed.
3. All videos include six required tags: **[Language] song**, **soulful song**, **[Language] music video**, **[Language] music song**, **[Language] music concert**, **[Language] music orchestra**. Custom tags are deduplicated case-insensitively and must fit the shared 500-character budget and 30-tag studio limit. Mandatory tags are restored when saving or approving metadata and when preparing release plans. Reviewers must still verify that metadata accurately describes the video. Tags are not appended as keyword spam to descriptions. [YouTube explains that titles, thumbnails and descriptions matter more than tags](https://support.google.com/youtube/answer/146402).
4. Select three to five actual final-video frames and deterministic Unicode thumbnail layouts. Native Indic typography uses Noto fonts. Frames are not AI-generated alternate scenes. Edit titles, descriptions, credits, tags, captions, playlist recommendation and disclosures in a new version. Approved versions and their assets are immutable.
5. Chapters come from valid approved edit markers; captions come from subtitle tracks. Timing is retained. ZIP download includes metadata, caption VTT, thumbnails, final QC and rights/cost reports plus master lineage; the large MP4 is downloaded separately.
6. Create Shorts (720×1280), teasers, song excerpts or highlights from the approved final. Crop and audio require human review. These are actual FFmpeg deliverables, not placeholder URLs. Shorts eligibility, copyright claims and processing are determined by YouTube.

## Private server configuration

Keep `services.youtube_oauth` in the private provider JSON; never place credentials in frontend bundles:

```json
{
  "client_id": "YOUR_GOOGLE_WEB_CLIENT_ID",
  "client_secret": "YOUR_GOOGLE_CLIENT_SECRET",
  "token_encryption_key": "YOUR_FERNET_KEY",
  "allow_public": false
}
```

The example file contains no real key. A local Fernet key has been generated in the private configuration. Preserve it with encrypted backups: changing it makes stored grants and upload sessions unreadable. Enable YouTube Data API v3 and YouTube Analytics API in the Google project. Configure a web OAuth client and consent screen/test users as applicable. Register the exact callback shown in the UI, normally `http://localhost:3000/api/v1/youtube/oauth/callback`. Hosted environments need HTTPS, a deployment-specific privacy policy/contact, reviewed OAuth settings and any required Google verification/audit.

Requested scopes: `youtube.upload`, `youtube.force-ssl`, `yt-analytics.readonly`. OAuth uses PKCE, single-use ten-minute state and offline consent; tokens and resumable upload URLs are encrypted at rest. Google passwords are never collected. An administrator must accept the displayed data policy and YouTube Terms before connecting. CLI: `musicstudio youtube channels connect --accept-data-policy`; open the returned URL in a browser signed in to the same studio account. Multiple channels are supported; uploads verify channel ownership and reject ambiguous multi-channel grants.

## Publication and recovery

Draft a release for an approved package and optionally an approved derived clip. Choose the exact channel, upload versus update, privacy, UTC-aware schedule, playlist and caption option. Creating a draft does not write to Google. An administrator must approve the complete plan and its rights/disclosure attestations. Public, unlisted and scheduled operations additionally require `allow_public: true` in private configuration. Leave it false until the owner has reviewed actual project/channel eligibility.

New uploads start **private**. The worker uses 8 MiB resumable chunks, encrypted durable session checkpoints and progress queries before resuming. Metadata, thumbnail, captions and optional owned playlist membership precede the approved visibility change. Quotas, verification restrictions, processing failures and eligibility remain authoritative in Google Cloud/YouTube Studio. An old or near-expired schedule is blocked rather than accidentally publishing immediately.

A lost upload-initialization response is marked uncertain; it is not automatically repeated. Reconcile a verified existing video or inspect Google before making another release. Ambiguous caption/playlist creation is also reconciled before retrying. Resume uses a known session; an expired session requires manual investigation. Read-only status sync can confirm a visibility change whose response was lost. Cancellation stops future local work; an external request already in flight and already-uploaded videos are not undone. This application does not delete remote YouTube videos.

## Data policy and deletion

This self-hosted studio uses YouTube API Services. The workspace operator stores encrypted OAuth tokens, channel metadata, release metadata/status and requested analytics in its PostgreSQL database. Authorized workspace members see data according to their role. Approved video files, captions, thumbnails and metadata are sent to Google only through approved operations. Google credentials are not shared with music/image/video generation providers. Studio sign-in uses session cookies; this feature adds no advertising trackers. Contact your workspace administrator (the server operator) about privacy or deletion.

**Disconnect, revoke & delete local data** attempts Google's token revocation, clears credentials/channel metadata, removes channel analytics and release history, and cancels/scrubs associated publication jobs. `/youtube/channels/{id}/delete-data` provides the same action. A local placeholder containing the studio channel UUID and revocation outcome remains for audit/UI feedback. Original media, approved final exports, locally authored packages and derived clips remain. Existing YouTube videos remain. If revocation cannot be confirmed, the UI directs you to [Google Account permissions](https://myaccount.google.com/permissions). A revoked/expired refresh grant detected during use also purges its local connected-service cache.

A conservative hourly maintenance task expires connected-service caches at **29 days**, including old analytics, release records and upload sessions. Channel authorization expires locally after 29 days since connection; reconnect monthly to renew it. This deliberately uses deletion rather than indefinite historical analytics storage or automatic background Google requests. Schedule/remote visibility remains on YouTube after local history expires. Keep the scheduler running; disconnected deployments cannot run timed deletion. Workspace operators must apply the same deletion policy to backups and any independently exported data, and provide their own contact details/privacy policy before hosting this for other people. These controls are implementation features, not Google audit certification.

By using these YouTube features, users agree to the [YouTube Terms of Service](https://www.youtube.com/t/terms). See the [Google Privacy Policy](https://policies.google.com/privacy) and [YouTube API Developer Policies](https://developers.google.com/youtube/terms/developer-policies).

## Analytics and verification limits

Reports show returned daily views, watch minutes, average view duration, likes and comments. Optional per-video retention reports use supported retention dimensions. No invented analytics are filled in. Impressions and CTR are unavailable in this implementation's reports and are shown as unavailable with a YouTube Studio link. Historical rows do not imply live data; channel metrics may lag.

Automated checks exercise actual local thumbnail/clip rendering, immutable approvals, tenant/role isolation, OAuth binding, encrypted credentials, resumable request contracts, uncertain-write recovery, scheduled/public gates, ownership checks, data deletion and contextual multilingual metadata. External HTTP responses in tests are mocked. There have been no real OAuth connections, uploads, public releases or paid provider calls in verification. Live verification requires the owner's authorized channel and remains an explicit deployment acceptance step.

Official implementation references: [OAuth web flow](https://developers.google.com/identity/protocols/oauth2/web-server), [resumable uploads](https://developers.google.com/youtube/v3/guides/using_resumable_upload_protocol), [video insert](https://developers.google.com/youtube/v3/docs/videos/insert), [video status](https://developers.google.com/youtube/v3/docs/videos), [thumbnails](https://developers.google.com/youtube/v3/docs/thumbnails/set), [captions](https://developers.google.com/youtube/v3/docs/captions/insert), [channel analytics](https://developers.google.com/youtube/analytics/channel_reports), [synthetic-media disclosure](https://support.google.com/youtube/answer/14328491).
