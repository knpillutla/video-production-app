# Phase 3 — Lyrics and music

Use **Lyrics studio**, **Song library**, and **Providers** in the sidebar.

## Lyrics studio

Create a lyrics document in Telugu, Tamil, Kannada, Malayalam, Hindi, English or a custom language code. The brief captures theme, story, mood, genre/preset, duration, vocal arrangement, instruments, tempo, dialect, audience and instructions. Telugu presets include nostalgic melody, romance, friendship, festivals, folk, dance, wedding, devotional, family, acoustic, indie, classical fusion and cinematic styles.

Write or generate labeled sections (including pallavi/anupallavi/charanam), hooks, instrumental markers, singer assignments, transliteration, translation and a production brief. Manual edits always create a new version. Approvers lock a version; subsequent edits preserve it and create a draft. The text export includes structured section tags, singer names and the production brief.

The **lyrics** route defaults to OpenAI; Gemini is an alternative. Adapters use the documented [OpenAI Responses structured-output interface](https://developers.openai.com/api/docs/guides/structured-outputs) and [Gemini generateContent interface](https://ai.google.dev/api/generate-content). Configured models must support the requested structured output. No model or current price is silently substituted.

Generation creates a cost proposal first. Owners/administrators must set a workspace budget and explicitly approve each paid operation. A proposal can regenerate from an existing version and revision instructions. Provider output is a draft requiring review. Token usage and configured rates determine the recorded usage cost; invoice discounts, taxes and credits may differ.

## Song library and audio

Create a song, then import legally obtained WAV, MP3, FLAC, OGG or M4A audio. Each variant records license evidence, source, track role, optional approved lyrics and separate singing-voice notes. Masters, vocals, instrumentals, stems, speech, ambience and applause are supported. Visual performer identity never implies a stable singing voice.

Uploads are bounded to 64 MiB and fifteen minutes. FFprobe/FFmpeg runs in workers, checks the actual audio-only format, records duration/sample rate/channels/codec, measures integrated loudness/true peak/loudness range and flags clipping risk. A waveform and separate compact MP3 preview are produced. The original bytes are preserved with SHA-256 verification and an authorized download.

Tempo/beat positions are explicitly low-confidence heuristic suggestions and can be wrong or half/double time. Add manual section, vocal, instrumental, lyric, emotion or peak markers and singer assignments; corrections append analysis revisions. No automatic transcription, singer identification, emotional inference or word/syllable forced alignment is claimed. Manual lyric markers provide timing where automatic alignment is unavailable.

Only analyzed audio can be approved; masters must be stereo. Approved audio versions/assets and analysis history have database immutability guards. Corrections remain separate from the audio. Mastering, crossfades and audio/video rendering belong to finishing work.

## Music generation providers

The independent **music** route defaults to **MusicAPI.ai**, using its documented Sonic API. Alternatives are **ElevenLabs Music** and **Stability Stable Audio 2/2.5**. This is a MusicAPI.ai integration, not a claim of a first-party Suno API. MusicAPI model aliases and duration hints are subject to the provider's behavior; review the result.

- [MusicAPI generation](https://docs.musicapi.ai/concat-music) and [task polling](https://docs.musicapi.ai/get-sonic-music): one approved submission creates a task; workers poll every twenty seconds. Multiple returned takes become separate audio versions. Current models are configured explicitly, with `sonic-v6` as the shipped default model.
- [ElevenLabs compose music](https://elevenlabs.io/docs/api-reference/music/compose): synchronous MP3 generation from a prompt and requested duration. Approved lyric text can be included in the prompt; exact sung-word adherence requires review.
- [Stability text-to-audio](https://docs.stability.ai/api-reference/stable-audio-2/text-to-audio): instrumental beds/sound design through the documented multipart API. This adapter rejects vocal-lyrics requests and enforces the documented duration/model limits.

All adapters require keys, automatic catalog pricing or optional saved overrides, budget reservation, generation rights evidence and separate paid approval. Produced audio is imported privately, analyzed and left unapproved. Stem separation is not automatically purchased; legally obtained stems can be imported as variants.

Music costs are estimated using configured per-request/per-second rates. MusicAPI and Stable Audio require a positive per-generation rate. On completion, the estimate is booked as estimated spend, clearly marked pending invoice reconciliation. An administrator can enter the verified actual amount and evidence; the ledger adjusts the difference.

## Recovery and safety

Submission state is committed before any paid HTTP POST. A timeout, lost response or crash in the uncertain window never automatically repeats the POST. Budget remains reserved for billing reconciliation. A known MusicAPI task can resume free polling/download without re-submission. Synchronous responses and downloaded files have checkpoints; stored results can finish without paying again. Provider-key/model/pricing changes invalidate unsent approvals.

Provider media downloads require HTTPS and an exact administrator-approved CDN host in `platforms.musicapi.media_hosts`; localhost/private addresses and redirects are rejected and no API credential is forwarded to a CDN. The example includes documented Suno CDN hosts. If MusicAPI returns its own delivery CDN, add that exact verified hostname and resume the existing task. Generated results are never fetched from arbitrary user-entered URLs.

All endpoints, workers and CLI operations use workspace ownership. Writers create drafts/proposals/imports; owners/administrators approve paid requests and budgets; owners/administrators/reviewers approve creative versions/audio. Viewer writes and cross-workspace access are rejected. Provider keys remain in the private read-only mounted JSON, never browser state or API responses.

## Phase 4 integration

Attach an approved stereo master to a production from the Song library. In Direction Studio choose **Use attached approved master**. The planner derives duration from the selected analysis and pins song-version and analysis IDs. Concert setlists can reference multiple approved masters via the same API/manual direction editor. Approved lyrics can supply the literal story text when no separate story brief is entered; no semantic AI interpretation is claimed. Existing manual plans retain their original provenance.

## API and CLI

Interactive request schemas are in `/docs`. API families include `/lyrics`, `/lyrics-versions`, `/lyrics-generation`, `/songs`, `/song-versions`, `/music-generation`, `/providers`, `/budget` and `/productions/{id}/audio` under `/api/v1`.

`musicstudio lyrics` supports create/list/versions/revise/approve/export/propose/generations/approve-generation/budget/reconcile. `musicstudio songs` supports create/list/versions/import-audio/analysis/correct/approve/download/attach/propose/generations/approve-generation/resume-generation/reconcile. Paid CLI approval requires the explicit `--acknowledge-paid-operation` flag. Commands use the same REST endpoints and authorization as the UI. File-based commands accept JSON matching the API schemas.

No paid provider calls were made during implementation. Adapter contracts and recovery are tested with mocked transports; actual account access, model quality, lyrics adherence, provider invoicing and delivery-CDN configuration require live account verification.
