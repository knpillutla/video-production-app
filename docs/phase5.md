# Phase 5 — generation, recorded media and proxy editing

Phase 4 is implemented locally: immutable approved direction plans, storyboards, setlists, stage and camera layouts, manual revisions and exports. Phase 5 adds the media pipeline and nondestructive editing described below. Final mastering, quality gates and 4K finishing/export are documented in [Phase 6](phase6.md).

## Use it

Open a production, then **Media & generation** or **Open timeline editor**. Import a camera take, artwork or separate recorder track with ownership, venue and performer/audience release evidence. Workers inspect the original and create playback proxies, posters, waveform envelopes and embedded timecode metadata. Review identity, costume, instruments, rights and continuity before approving each take. Approval freezes both the media record and its referenced assets.

Original files are immutable and checksum verified. Video takes support one video stream up to 9.5 megapixels (including UHD/DCI 4K), at most one audio stream, up to eight channels, thirty minutes and 1 GiB. Images support PNG/JPEG/WebP, 40 MiB and 40 megapixels; separate audio supports WAV/MP3/FLAC/M4A/OGG up to 128 MiB. Split long concerts into camera takes and import recorder tracks/stems separately. Declared native/upscaled/unknown provenance and measured pixel dimensions are recorded separately; dimensions do not prove native capture or visual fidelity. Original downloads stream from private storage; browser proxy playback supports authenticated HTTP ranges.

Use the waveform sync comparison as a coarse suggestion (0.1-second envelope resolution, +/-30-second search, first two minutes). Its score is heuristic, not calibrated confidence or automatic frame sync. Use embedded/declared timecodes and manual source-in/timeline-start corrections, and review alignment. Multiple camera takes can be placed on separate tracks, trimmed, moved or replaced through the clip inspector.

## Generation

Private `providers.local.json` independently routes `image`, `video` and `lip_sync`, in addition to lyrics and music. Image adapters support OpenAI GPT Image and `fal-ai/flux/dev/image-to-image`. Video supports `fal-ai/kling-video/v2.5-turbo/pro/image-to-video` (the previous Kling 2.1 endpoint is deprecated); lip-sync supports `fal-ai/sync-lipsync/v2`. These are implemented adapters, not a generic guarantee that arbitrary endpoint IDs work. Choose the exact documented supported model, configure the platform key, use its enabled flag. Bundled model pricing supplies estimates automatically; optional overrides do not expire. Image defaults to GPT Image 2.6 Sunburst. No paid request runs without approval. See [pricing](provider-pricing.md). MusicAPI.ai remains the default music route and OpenAI the default lyrics route.

Generation requires an approved Look Bible and approved identity master references. Optional direction/shot links must match the approved Look Bible and cast. Video uses an approved source image; fal's single-image adapter uses one master reference or an approved group image. OpenAI can receive multiple approved master portraits. Outputs retain provider/model, request/task ID, references, rights evidence and shot provenance and enter human review.

Lip-sync requires an approved source video, the reviewed on-screen singer and a separately approved vocal track associated with the same performer. Only the selected five- or ten-second vocal/video segment is sent. The original approved master is preserved. Identity, singing mouth motion and instrument motion need human review; no perfect lip-sync, face or instrument guarantee is made. Telugu, Tamil, Hindi and English segment validation is tested; perceptual quality from live providers is not certified.

An owner/administrator must explicitly acknowledge the paid estimate and external transfer of selected references/media before each submission. The workspace budget is reserved before dispatch. A durable checkpoint precedes every paid POST; uncertain submissions retain their reservation for invoice reconciliation and are never automatically resubmitted. A known fal task can resume by polling its existing ID. Delivered results checkpoint into private immutable storage before import. Media costs are estimates until an administrator reconciles the actual provider invoice. Credentials never reach the browser or delivery CDN. Provider result downloads allow only configured HTTPS CDN hosts, public DNS addresses and no redirects.

## Editing and review

The browser editor references proxies and saves separate JSON recipes. It supports up to twenty video/audio/overlay/text/subtitle tracks, source trims, placement/dragging/frame nudges, manual sync offsets, camera/source replacement, speed, gain, opacity/geometry, basic color controls, cuts/fades/overlapping dissolves, titles/subtitles, scene/song/chapter markers and thirty-step session undo/redo. Save a new numbered version, compare versions, export a recipe and add/resolve timecoded comments. Approved edits are immutable; further changes save as a new draft. Approval requires all referenced sources to be approved. An approved direction can seed shot media and setlist audio; missing/short takes remain explicit gaps.

Browser playback is a convenient proxy approximation, not a sample-accurate mastering monitor. Background FFmpeg review renders bake the edit's layers, transitions, titles and review audio mix into 640x360 or 360x640 H.264/AAC segments, up to 120 seconds and 24 intersecting entries. Long timelines remain editable without rendering high-resolution originals in the browser. Inspect review segments before approval; UHD is a planning setting, not a Phase 5 final export. Local Indic fonts support mixed Telugu/Tamil/Hindi/English titles; Noto license is distributed with them.

## API and CLI

The media and edit routes use the same workspace membership, session/CSRF checks, writer/reviewer permissions, audit logging and durable PostgreSQL job outbox as earlier phases. The CLI provides `musicstudio media list/import/approve/generate/approve-generation/resume-generation/reconcile` and `musicstudio edits list/save/approve/preview/comment/compare/export`. Import accepts a metadata JSON plus a local file and streams it in chunks. `approve-generation` requires both `--acknowledge-paid-operation` and `--acknowledge-external-transfer`. JSON schemas are available in `/docs`.

Migration `0008_media_editing` adds media clips, media requests, edit versions, comments and database immutability triggers. Back up PostgreSQL and media together. This is a verified local implementation; live external generation, Azure deployment, final 4K finishing and publishing are separate operational validations.

## Provider references

- [OpenAI image generation and reference-image edits](https://developers.openai.com/api/docs/guides/image-generation)
- [fal queue API and task polling](https://fal.ai/docs/documentation/model-apis/inference/queue)
- [fal FLUX image-to-image schema](https://fal.ai/models/fal-ai/flux/dev/image-to-image/api)
- [fal Kling image-to-video schema](https://fal.ai/models/fal-ai/kling-video/v2.1/standard/image-to-video/api)
- [fal Sync lip-sync schema](https://fal.ai/models/fal-ai/sync-lipsync/v2/api)
