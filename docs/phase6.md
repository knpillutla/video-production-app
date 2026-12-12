# Phase 6 — finishing and quality control

Open a production's **Finishing & final exports** screen. Choose an approved edit, a visible credits title/subtitle, output resolution and mastering settings. Confirm SDR source review, run preflight and queue the final export. Finishing is local FFmpeg work and makes no paid provider requests.

## Deliverables

Each numbered final version pins an immutable approved edit and its approved original media. It produces an SDR BT.709 H.264/AAC MP4, a separate 48 kHz stereo 24-bit PCM WAV (RF64 when required), measured quality JSON and a persisted final-review record. The landscape profiles are 1920×1080 and 3840×2160; portrait profiles are 1080×1920 and 2160×3840. Frame rate follows the approved edit (24/25/30 fps). Scene/song/chapter markers remain in the edit; song/chapter markers are embedded into the MP4. Titles/subtitles are burned in. Assets use 64-bit byte sizes for large deliverables.

Finishing reads checksum-verified **originals**, never browser proxies. Source trims, speed, gain, audio layers/stems, titles, subtitles, overlays, geometry, opacity, basic color adjustments and overlapping transitions follow the edit. Higher-resolution output uses conventional scaling; a 4K raster never certifies native 4K capture, AI restoration or visual fidelity. The report identifies smaller/declared-upscaled sources and unverified capture. HDR-tagged video is rejected: there is no certified HDR/tone-map workflow in this release.

## Audio mastering

Original masters remain unchanged. The render creates a floating-point stereo mix, applies a selectable 20–80 Hz high-pass filter and optional gentle 2:1 compression, then measures and applies FFmpeg's two-pass `loudnorm`. Controls include target integrated LUFS (-24 to -9), true-peak ceiling (-3 to -1 dBTP) and loudness range (5–20 LU). An extra 0.5 dB peak margin accommodates AAC encoding; the **encoded MP4 is remeasured** rather than assuming the PCM measurement survives encoding. The mastered WAV is a separate versioned deliverable. Crowd/recorder audio and stems can be mixed nondestructively on the existing timeline's audio tracks.

## Quality gates and review

Preflight requires an approved edit and approved sources, an audible active track, a visible credits entry, valid source trims and bounded layer counts. It reports picture gaps, mixed Look Bible versions, identity-version metadata conflicts, subtitle readability and scaling provenance. These are metadata checks, not face/instrument recognition.

Completed exports undergo a full audio/video decode, stream/codec/resolution/frame-rate/pixel-format checks, duration and stream-start timestamp checks, encoded loudness and true-peak analysis, and channel RMS/peak/DC measurements. Loudness deviations over 1 LU for programs of at least three seconds, unmeasurable/silent audio, true peak over the selected ceiling plus 0.1 dB measurement tolerance, corrupt output and stream/profile failures block approval. Very short programs require listening review. Stereo imbalance over 6 dB is flagged for review. Black/stationary intervals are detected from a 2 fps, 320-pixel-wide analysis pass and reported for human assessment; intentional artwork, fades and holds can trigger them.

Identity, costumes, instruments, stage, repeated/distorted crowds, flicker/frame defects, singing mouth motion, perceptual A/V sync, vocal intelligibility, subtitle reading quality, credits and rights require explicit human attestations on the actual final deliverables. Timestamp agreement does not prove lip-sync. The UI distinguishes `technical_status` from final human approval; **failed technical gates cannot be overridden**. Approved final records and all three referenced assets have PostgreSQL update/delete protection. Changes require a new final version.

## Recovery and operating limits

The render queue runs with a 3 GiB memory limit and two CPUs locally. Timelines retain their eight-hour recipe limit, twenty tracks and one thousand entries. Finishing supports at most eight simultaneous visual layers and twenty-four intersecting entries per segment. Each segment is at most thirty seconds, with frame-number boundaries at edit changes to avoid cumulative timing drift. Long concert performance and scratch-disk capacity have not been load-certified; substantial local disk and render time are required.

Segments, assembly, mastering, muxing and QC checkpoint separately in private storage. A successful stage yields the worker and resumes through the PostgreSQL outbox. Render leases renew while a worker is alive; an interrupted worker can be reclaimed after its five-minute lease expires. Subprocesses check job ownership/authorization/cancellation at roughly two-second intervals. Failed jobs can resume after the underlying problem is fixed; cancelled exports require a new version. Only one active render per production is permitted. Committed source/output assets are never overwritten. Scratch checkpoints are removed after canonical deliverables commit; failed/interrupted runs retain checkpoints for recovery, and interrupted cleanup needs administrator retention management.

Native final downloads are workspace-authorized, streamed and support HTTP ranges. Local deliverable integrity checks are cached by checksum plus file size/modification/change signature, so repeated seeks do not repeatedly hash an unchanged large file; signature changes force verification. Azure SDK storage remains available, but hosted/Azure performance and deployment are not certified by local verification.

## API and CLI

- `POST /edits/{id}/finishing/preflight`, `POST /edits/{id}/exports`
- `GET /productions/{id}/exports`, `GET /exports/{id}`
- `POST /exports/{id}/approve`, `/cancel`, `/resume`
- `GET /exports/{id}/report` (current quality and human review), `/file` (video/audio/static QC asset)

The `musicstudio finishing` CLI exposes `preflight`, `render`, `list`, `get`, `approve`, `cancel`, `resume`, `report` and streamed `download`. `render` and `preflight` accept `--file settings.json`; `approve` requires `--review review.json` containing all explicit review attestations. Use `musicstudio jobs watch EXPORT_ID --timeout 3600 --json` for a longer render. The API OpenAPI page documents exact settings and review schemas. Downloads remain available as unapproved candidates for review and are labeled accordingly.

## Implementation references

The audio normalization, mixing, statistics and sampled black/freeze filters follow the [official FFmpeg filter documentation](https://ffmpeg.org/ffmpeg-filters.html). These tools provide measurements and deterministic processing; they do not certify artistic quality or rights.

Migration `0009_finishing` adds final versions and approval/asset immutability and widens asset sizes to `BIGINT`. Back up database and media together. YouTube packaging/publishing remains Phase 7.
