# Global artist creation and cultural direction follow-up — November 5, 2026

Deployed locally: searchable artist language/culture inputs, 8,043 IANA language entries, optional custom cultural wording and language tags, randomized context-aware band-name suggestions, and a performance-style selector for media generation. Approved Look Bibles and generation proposals now carry language names/codes, culture, region, artist instructions, production format and approved song context. Fresh proposal variation IDs are stable across retries; source identity and continuity remain binding. See [artist creation](artist-creation.md).

Production/identity/direction/media regression coverage passed (42 existing targeted tests), and both new world-language/context/idempotency tests passed. Ruff passed. TypeScript/Vite builds and three frontend unit tests passed; the lazy artist route including the catalog remains below its 100 KiB gzip budget. Chromium checks passed for the existing artist-creation workflow and for eight language searches, keyboard code selection, custom culture, fresh names, preserving an entered name, picking a suggestion, actual band creation, saved creative instructions and a 390px layout. Desktop screenshot inspected. All local services are healthy. Actual generated cultural imagery is not certified: no paid provider calls were made.

Earlier records below describe their own executed baselines, not a new full-suite run for this change.

---

# Provider pricing follow-up — November 5, 2026

The deployed application now uses a 31-model bundled pricing catalog, optional non-expiring overrides and role `enabled` flags. Prices remain saved while disabled. OpenAI images are available with their existing key/model and a labeled studio reserve; all other enable flags were preserved. The default disabled video route moved from deprecated Kling 2.1 to compatible Kling 2.5.

Executed for this change: **51 backend pricing/lyrics/music/media tests passed**, including no-price fallback, old/no-date overrides, model switching, disable/re-enable behavior, secret redaction and both Kling transport contracts. Ruff passed. **3 frontend tests**, TypeScript/Vite builds, bundle budgets and **1 focused Chromium provider-settings/mobile check passed**. The deployed API reported pricing configured for all six roles and OpenAI image available. All local services are healthy. No paid provider calls were made. The full Phase 7 baseline below was executed before this follow-up; the targeted suites above validate this pricing change. See [pricing sources and assumptions](provider-pricing.md).

---

# Phase 7 verification baseline — Phases 1–7, November 5, 2026

Phase 7 is implemented and deployed locally. See [Phase 7 workflow, configuration and limits](phase7.md). Live Google authorization, upload, eligibility and analytics remain unverified without an authorized account; all external Google responses in automated tests are mocked. No real Google writes or paid provider calls were made.

| Check | Executed result |
| --- | --- |
| Backend | **146 passed**, including **33 Phase 7 tests**; three dependency deprecation warnings. Ruff format/check and Alembic schema consistency passed. Deployed migration **0010 (head)**. |
| Metadata | Six context-based title angles; descriptions and tags use language, production/artist/format, song type, mood, theme, genre, audience and keyword hints. Mandatory six language tags retained through edits and release preparation. All four supported languages and metadata budgets tested. Suggestions use local rules and require human review; no measured CTR claim. |
| Media | Actual final-frame JPEGs (three to five), deterministic Indic typography, metadata/caption/report ZIP and actual reviewed 720×1280 Shorts. Approved packages, clips and referenced assets protected by database guards. |
| Google protocol/security | PKCE/offline single-use OAuth, scope checks, encrypted tokens/session URLs, role/tenant isolation, exact publication approval, private-first resumable chunks, lost-response recovery, uncertain-POST reconciliation, stale schedule guards, owned caption/playlist/video operations and read-only status recovery tested with HTTPX mock transports. |
| Deletion/retention | Disconnect/revoke/delete-data removes Google caches, scrubs and cancels linked jobs and preserves authored packages/finals. Revoked refresh grants and 29-day cache expiry tested. Deployed hourly task registration and maintenance smoke test passed without Google calls. |
| Frontend | TypeScript/Vite production builds and **3 Vitest tests passed**. Gzip budgets passed: initial entry approximately **91 KiB**, publishing route **5.3 KiB**, YouTube route **4.7 KiB**, CSS **9.2 KiB**. |
| Chromium | **7 passed** across foundation and Phases 2–7. Phase 7 used actual workers for final rendering, Telugu thumbnail generation, context fields, package revision/approval, ZIP download and playable approved Short. Desktop and 390px mobile screenshots inspected; no horizontal overflow. |
| CLI | Approved publishing ZIP and rendered clip downloaded through deployed CLI; archive entries and nonempty video verified. |
| Persistence | All four queues processed verification jobs; PostgreSQL, Redis, API, workers, scheduler and web restarted. Approved package/clip records and thumbnail/clip SHA-256 hashes survived unchanged. All local services healthy afterward. |

Reproduction: backend checks use the isolated `_test` database; browser checks target the localhost application with real Origin/CSRF handling. `scripts/verify-phase7-persistence.py record`, `scripts/verify-local.ps1`, then `scripts/verify-phase7-persistence.py verify` reproduce the restart check after a browser run. Evidence is stored in `test-results/phase7-publishing.png`, `phase7-mobile.png`, `phase7-persistence.json` and `phase7-verification.json`.

Short synthetic fixtures establish behavior, not multi-hour concert performance, subjective music/video quality, native 4K provenance, Google audit approval or real channel readiness. Impressions/CTR are not supplied by the implemented analytics reports; inspect YouTube Studio for those metrics. Hosted/cloud deployment remains a later phase.

---

# Previous verification — Phases 1–6, November 3, 2026

Phase 6 is implemented locally: original-source finishing, versioned mastered audio, landscape/portrait 1080p and 4K deliverables, measured quality gates, continuity review and immutable final approval. See [workflow and limits](phase6.md).

| Check | Executed result |
| --- | --- |
| Backend | **113 passed**, including **10 Phase 6 tests**. Ruff and Alembic schema check passed against isolated PostgreSQL. Application migration is **0009 (head)**. |
| Actual 4K rendering | Real FFmpeg exports at **3840×2160** and **2160×3840** from original recordings, with burned-in credits, audio and chapter metadata. Output fully decoded and measured. Missing playback proxies did not affect finishing. |
| Mastering | Floating-point timeline mix, measured two-pass loudness normalization, new 48 kHz stereo 24-bit PCM WAV/RF64 and AAC MP4. Original audio bytes unchanged; encoded true peak/loudness measured. |
| Quality/approval | Wrong output dimensions and actual sampled black intervals detected; missing audible audio/credits blocked. Injected technical failure could not be approved. Explicit human review required; approved export and asset database mutations rejected. |
| Recovery/security | Stage recovery skipped completed segment rendering. Owned lease renewal, stale-attempt rejection, running-process cancellation, tenant isolation, viewer write denials, range downloads and same-size file-corruption detection tested. |
| Frontend | TypeScript/Vite production builds and **3 Vitest tests passed**. Bundle limits passed; finishing route approximately 4 KiB gzip. Desktop/mobile finishing views visually inspected. |
| Chromium | **6 passed** across foundation, identity/formats, lyrics/audio, direction, proxy editing and finishing. Finishing test exercised preflight, original-source 1080p render, measured report, playable final video, report download and human approval, including 390px layout. |
| Persistence | All four worker queues passed storage checks, followed by a full database/Redis/API/worker/scheduler/web restart. Approved final record, human review, MP4, mastered WAV and QC JSON hashes remained unchanged. All services healthy. |
| CLI | Real `finishing get`, quality-report export and streamed mastered-WAV download passed after restart; downloaded master checksum matched the immutable asset. |

Verification used short synthetic fixtures, including actual 4K processing. Multi-hour concert load/performance, native 4K capture provenance, subjective visual/audio fidelity, HDR and hosted/Azure deployment are not certified. No paid provider calls occurred. Publishing remains Phase 7.

# Phase 5 verification history — November 3, 2026

Phase 4 local direction planning is complete. Phase 5 generation adapters, recorded-media ingest, proxy editing and review are implemented locally. Final UHD finishing/export remains Phase 6. See [Phase 5 scope and limits](phase5.md).

| Check | Executed result |
| --- | --- |
| Backend | **103 passed**, including **13 Phase 5 tests**. Ruff passed. Isolated test PostgreSQL only; migration `0008` and Alembic schema check passed. |
| Real processing | FFmpeg/FFprobe ingest a synthetic camera recording, create H.264/AAC proxies/posters and waveform envelopes, render a layered review edit with audio and Unicode titles, and crop a five-second vocal/video segment without changing the original audio. HTTP Range playback returned 206; downloaded original bytes matched the upload. |
| Provider contracts | Mocked OpenAI multipart reference-image edits and fal queue POST/status/result URLs; approved inputs, idempotent job checkpoints, uncertain charges, known-task resume, older proposals, invoice reconciliation, key rotation and budget reservation/release. No paid calls or live quality certification. |
| Lip-sync validation | Telugu, Tamil, Hindi and English approved vocal/singer/segment contracts. Wrong singers and out-of-range segments rejected. Perceptual singing alignment remains human-reviewed and live-unverified. |
| Permissions and approval | Cross-workspace media/download denials, viewer write denials, same-production source bounds, required identity/rights review, edit-source approval requirements, frozen approved media/edits and version preservation tested. |
| Frontend | TypeScript/Vite builds and **3 Vitest tests passed**. Gzip budgets passed: initial JS 93,151 bytes, media route 5,535, editor route 7,382, CSS 9,029. Bundled Noto fonts are separate static assets. |
| Chromium | **5 workflows passed**: foundation, identity/formats, lyrics/audio, direction and recorded-media/proxy editing. New workflow covers upload, worker proxy, approval, browser playback, gain/title edits, undo/redo, review render, comments, second version, comparison, approved-version switching and 390px layout. Desktop/mobile screenshots visually inspected; Indic fonts render in browser and review video. |
| Restart/persistence | All four worker queues passed real storage checks. Full PostgreSQL/Redis/API/worker/scheduler/web restart retained records and Windows media. Phase 5 edit versions, comments, media metadata and original checksums verified unchanged. All services healthy, application migration **0008 (head)**. |
| CLI | Real authenticated `media get`, `edits get` and streamed original download passed against the local API. |

Provider keys remain in the ignored, server-only JSON. MusicAPI.ai remains default music and OpenAI default lyrics. Visual models/prices must be configured and explicitly approved before paid generation. Live provider entitlement, delivered visual quality, invoices, Azure deployment, mastering, final 4K output and publishing have not been verified by this release.

# Phase 2 verification history — November 2, 2026

Phase 2 identity and production planning is implemented and running locally. [Usage, architecture and honest limitations](phase2.md).

| Check | Latest executed result |
|---|---|
| Backend | **48 passed**, including the original 37 tests and 11 Phase 2 cases; isolated PostgreSQL 17; no migration drift |
| Frontend components | **3 passed** |
| Browser | **2 passed** (final run: 23.4 seconds total), covering the existing studio workflow plus the seven-member Phase 2 scenario |
| Scenario A | Same approved seven-member Telugu band in studio, unplugged/acoustic and festival formats; identical identity/member/role/instrument/reference locks, different wardrobe/stages and independent look versions |
| Database guards | Direct SQL mutations to approved identities, reference rows/assets, member details, looks and production identity locks rejected |
| Continuity | Costume, instrument, reference, role, member and stage metadata comparison; identity uncertainty and mandatory visual review are explicit. Browser detected an altered costume/instrument and saved version 2 of a look. |
| Workspace security | Cross-workspace identities, image previews, projects, look history, approvals and continuity reports denied; viewer mutations denied |
| CLI | Installed `musicstudio productions formats list --json` executed against the running API; production creation through the same API tested |
| Migration | Additive migration 0003 applied in isolated tests and the running local stack; `alembic check` reports no new upgrade operations |
| Restart persistence | Passed: one approved identity, seven members, seven reference previews and **two** unchanged Look Bible versions survived PostgreSQL/API restart; verification script never assigns legacy ownership |
| UI QA | Desktop and 390-pixel mobile screenshots inspected; no horizontal document overflow in browser acceptance; continuity uses structured fields with optional advanced JSON |
| Build/lint | TypeScript/Vite build and Python Ruff checks passed |
| Gzip budgets | Passed: entry JS 92,800 bytes, CSS 7,323 bytes, identity route 3,150 bytes, production route 4,422 bytes; largest shared lazy chunk 26,432 bytes |
| Services | API, web, PostgreSQL, Redis, scheduler and all four worker queues healthy; migration service exited successfully |

Current endpoints: UI http://localhost:3000; API/OpenAPI http://localhost:8001/docs (host port 8000 was unavailable). Existing .env credentials remain unchanged. No paid provider operation or publication ran.

Final browser artifacts: `test-results/phase2-identity.png`, `phase2-production.png`, `phase2-mobile.png`, plus the original studio desktop/mobile screenshots. The references are explicitly labeled synthetic test fixtures, not AI-created photorealistic performers. Browser tests intentionally leave labeled test productions, artists, workspaces and assets in the local application. No preexisting records or approved assets were overwritten.

Phase 2 adds no mocked runtime provider. Planning is deterministic local code; reference images are manual uploads using real storage. Automated tests mock provider transport only where already documented in the Phase 1 baseline. Automated facial identity matching and semantic AI interpretation are not implemented; every metadata match still requires human visual review. OpenAI character generation, video/music generation, rendering, full concert setlists, rights/cost approvals and YouTube publication remain later phases. Real Google/Azure/YouTube integrations remain unverified without authorized resources.

Known non-failing test warnings remain in the existing Authlib/Starlette httpx compatibility layer and test-only JOSE helper. No new test failures remain.

---
# Phase 1 baseline verification — November 2, 2026

This verification history covers the Phases 1–4 local studio, lyrics/audio and production-direction workflows. The full music/video/concert platform is not complete.

| Check | Executed result |
|---|---|
| Docker images | UI (Node build + unprivileged Nginx), API, worker (FFmpeg/FFprobe), test and Chromium browser images built |
| Compose startup | Successful; UI/API, PostgreSQL 17, Redis, generation/render/publishing/analytics workers and scheduler healthy; migration container exited 0 |
| Windows endpoints | UI/health HTTP 200 at localhost:3000; API readiness healthy at localhost:8001; API host port 8000 could not bind, so .env selects 8001 |
| Migrations | 0001 foundation and 0002 security applied; `alembic check` reports no new upgrade operations |
| Backend tests | **37 passed** against isolated PostgreSQL 17, including API/CLI, storage, worker recovery, ownership migration and security |
| Frontend tests | **3 passed** with Vitest |
| Browser acceptance | **1 passed** (expanded Chromium workflow, 16.4 seconds total): local session login, artist creation, Unicode instructions/history/presets, worker completion, authorized download, workspace switching/cache isolation and mobile navigation |
| CLI → UI | Solo performer created through installed CLI, returned through web API proxy, and browser-created performer rendered in React |
| Local persistence | Windows verification script passed both before and after security migration: all four queues wrote checksum-verified files; performer/job state and authenticated downloads survived a full service restart. Final post-migration performer ID: d2c965e9-da35-44a2-83fe-694340ba1065. |
| Security isolation | Two independent users/workspaces; cross-tenant lists, reads, downloads, job/retry URLs and prompt history denied; spoofed body owner IDs ignored; viewer writes denied; revoked membership blocks workers |
| Session/CSRF | HttpOnly cookies verified in Chromium; CSRF/origin rejection, logout, expiry, revocation and browser-cookie/bearer separation tested |
| OIDC offline | Actual Authlib S256 PKCE + signed RSA callback path exercised with mocked Google transport; invalid signature, issuer, audience, expiry, nonce and state rejected |
| CLI pairing | Explicit approval, expiring grants and one-time token retrieval tested. OS keyring code is implemented; real interactive host credential-store login has not been run. |
| Migration safety | Legacy rows remain unassigned after login; explicit administrative assignment preserves original bytes and verifies tenant-prefixed copies in isolated tests. No legacy owner has been selected in the running app. |
| Python lint | `ruff check src tests migrations`: all checks passed |
| Frontend compilation | TypeScript and Vite production build passed |
| npm audit | Final dependency installation reports **0 vulnerabilities**; this is not an operating-system image vulnerability scan |
| Bundle budgets | Passed: initial JS 92,575 bytes gzip; CSS 6,941 bytes gzip; largest shared lazy chunk 26,432 bytes gzip; each route chunk < 2,400 bytes gzip |
| API latency | 100 sequential tenant-aware performer-list requests through the installed HTTP client: p50 45.42 ms, p95 101.77 ms; p95 budget 250 ms. This includes local client overhead, not a cloud SLA. |

Backend tests report deprecation warnings from the installed Starlette/Authlib httpx compatibility layer and the test-only Authlib JOSE signing helper. Tests pass; no provider API has been substituted or invented. The current runtime dependencies are constrained in backend/requirements.lock and web/package-lock.json. Test-tool dependencies retain compatible ranges.

Browser artifacts: `test-results/overview.png`, `artists.png`, and `mobile.png`. The final browser runner proxies the public localhost origin inside its own container, preserving actual browser Origin/CSRF behavior without overriding security headers. Tests intentionally leave labeled artists, workspace records and verification assets in the running local database. Backend tests use a separate database and refuse to truncate a non-test database.

Mocks are limited to provider transport, Azure SDK contract objects and deliberate worker-failure injection. The normal UI/CLI/worker/persistence path uses real PostgreSQL, Redis, Celery and Windows bind-mounted storage. No paid generation provider is configured. No synthetic media output is presented as a real rendered video.

Not verified: real Google OAuth/account consent, Azure Blob resources, YouTube OAuth/upload/analytics, ACA/AKS/Helm deployment, hosted CI, a real host OS keyring flow, 4K rendering, singing lip-sync or production identity consistency. Provider credentials, account configuration and later production modules are required. See security.md for remaining security-addendum features and architecture.md for the nine-phase roadmap.

FFprobe execution was also verified in the render worker (version 7.1.5). Its presence is a foundation capability; no final media render was performed.



## Phase 4 verification — November 2, 2026

The Phase 4 local direction workflow is implemented; Phase 3 is partial. This is not the full media-generation pipeline.

| Check | Executed result |
| --- | --- |
| Backend regression | **65 passed** against isolated PostgreSQL, including **17 Phase 4 tests**; Ruff passed |
| Schema | Running database at **0005**; isolated `alembic upgrade head` and `alembic check` passed |
| Frontend | TypeScript and Vite production build passed; **3 Vitest tests passed** |
| Chromium acceptance | **3 passed** in 27.5 seconds: existing foundation and seven-member identity workflows plus concert direction creation, approvals, stage revision/profile approval, plan export, reload persistence and desktop/mobile layout |
| Direction integrity | Tests cover contiguous coverage, short-duration adaptation, 12/30/60/100 presets, format-aware scenes, chapters, instrument/cast validation, invalid coordinates/cameras, cross-tenant denial, viewer/producer/reviewer roles, immutable approved plans/stages and preserved revisions |
| Bundle budgets | Passed: initial JS ~93 KB gzip, direction route ~4.8 KB gzip, CSS ~8 KB gzip; production builds remain under configured limits |
| Browser artifacts | `test-results/phase4-direction.png` and `test-results/phase4-mobile.png`; visually inspected |

Earlier acceptance attempts caught an exact-label test locator issue and actual mobile form overflow. The locator and responsive layout were corrected before the successful final run. Backend dependencies retain the existing Starlette/Authlib deprecation warnings. No paid API calls, media generation, rendering or publishing occurred. The test browser lacks Telugu glyph fonts; Unicode text round-trips through the API, database and exports are verified.

See [Phase 4 scope and limitations](phase4.md): timing remains manual and unverified against approved audio; cinematic direction is rule-based, using supplied story briefs. Full Phase 3 lyric/song/audio workflows remain unfinished.

Service restart persistence also passed: `scripts/verify-phase4-persistence.py record`, API/web restart, then `verify` confirmed saved direction versions and stage-library fingerprints were unchanged. Existing database records and media were preserved.

## Phase 3 completion — November 3, 2026

The lyrics, song/audio and music-provider workflows are implemented locally, alongside Phase 4 direction planning.

| Check | Executed result |
| --- | --- |
| Backend regression | **90 passed**, including **25 Phase 3 tests**. The final MusicAPI first-poll scheduling change also passed the focused 25-test suite. Ruff passed. |
| Provider contracts | Mocked HTTP contracts for OpenAI Responses, Gemini generateContent, MusicAPI Sonic submission/polling, ElevenLabs Music and Stability Stable Audio. No paid calls. |
| Real media processing | FFprobe/FFmpeg decoded synthetic stereo/mono WAV fixtures, measured audio, generated an MP3 preview, rejected corrupt inputs and preserved original bytes/checksums. |
| Budget/recovery | Idempotent proposals, explicit paid approval, insufficient-budget rejection, usage accounting, uncertain-charge reservation, billing reconciliation, provider-key rotation, stored-result recovery and known-task polling without another POST were tested. |
| Approval/security | Six-language Unicode lyrics, version preservation, approved lyrics/audio/asset immutability, append-only timing corrections, wrong-singer rejection, tenant isolation and viewer write denials were tested. |
| Direction integration | An approved stereo master supplied the actual duration and pinned an immutable audio-analysis revision in a direction plan. |
| Frontend | TypeScript/Vite production builds and **3 Vitest tests passed**. Bundle budgets passed: initial JS 93,041 bytes gzip, lyrics route 3,935, songs route 6,183, CSS 7,944. |
| Chromium | **4 passed** in 29.8 seconds: foundation, seven-member identities, production direction, and the new Phase 3 workflow. Phase 3 covered Telugu lyrics edit/approve/revise/export, real worker audio ingest, MP3 preview playback, audio approval/download, timing corrections, reload persistence and mobile layout. |
| Restart persistence | Approved lyrics versions, audio versions, analysis history and original audio hashes survived API/web/worker replacement unchanged (`scripts/verify-phase3-persistence.py`). |

Phase 3 screenshots: `test-results/phase3-song.png` and `test-results/phase3-mobile.png`, visually inspected. Earlier browser attempts identified an exact-label selector issue in the language datalist; the corrected workflow passed. The test browser lacks Indic fonts, so Unicode data round-trips are asserted independently of screenshot glyph availability.

MusicAPI.ai is the shipped music default. OpenAI remains the lyrics default; Gemini, ElevenLabs Music and Stable Audio are independently configurable alternatives for their roles. Keys remain private and routes ship disabled. No real provider account, generation quality, commercial plan entitlement, invoice or MusicAPI delivery CDN has been live-verified. Stable Audio is implemented for instrumental generation; no automatic stem-separation charge or transcription/alignment charge is issued. See phase3.md and provider-configuration.md for configuration and supported boundaries.

## November 6, 2026 — initial band image approval

Deployed migration 0011 and the initial-image plan API, generation worker and character-reference UI. The browser acceptance test verifies seven characters/eight images, cost review, required acknowledgments, approval payload and mobile width. Its paid approval endpoint is mocked; no provider request or real paid job is created. The existing seven-member identity/three-production browser scenario also passes. Frontend unit tests: 3 passed. Production build and live service health checks passed.

Prepared a proposed plan for Deccan Dhwani through the live API: seven characters, eight images, $16 budget reserve using the currently configured image reserve. Approval was not submitted and no paid images were generated. The plan is visible after refreshing the character-reference page. Actual image quality and group/portrait identity matching remain subject to human review after the user approves generation.

### Final fal deployment and verification

Switched the enabled live image role to `fal-ai/z-image/turbo`, preserving platform credentials and other role flags. Added text-to-image bootstrap plus queued image-to-image portraits, with durable request IDs to avoid duplicate submissions while polling. The master is 1920x1024 with explicit spacious composition and bright/elegant background direction; portraits are 768x1024. The live Deccan Dhwani plan was replaced with a proposed seven-character/eight-image fal plan at a $0.045 budget reserve. The previous unapproved OpenAI plan is superseded and hidden; no generation was approved or charged.

Verification: 166 backend tests passed before the fal changes; after the fal and layout changes, 18 focused identity/pricing tests and 14 existing media tests passed. Frontend 3 tests and production build passed. The deployed browser acceptance test passed with the $0.045 fal cost breakdown, required acknowledgments and mobile width. Earlier existing phase-2 browser workflow also passed. Provider requests were mocked; live paid fal generation and visual identity matching have not been certified.

## November 6, 2026 — cinematic lyrics and music

Deployed shared cinematic direction for every selected song language, with language-native default and Ilaiyaraaja, A. R. Rahman, DSP and Thaman inspired arrangement options. Lyrics prompts request cinematic imagery, natural prosody and singable hooks; music proposals inherit the selected direction from approved lyrics or accept an override. Approved lyrics production notes and song music briefs now reach the music provider. MusicAPI/Suno receives style instructions in tags and preserves approved sung lyrics separately. Proposal cards show the music direction before paid approval. Existing enable flags, budgets and approval gates are unchanged.

Validation: 33 backend cinematic/phase-3 tests passed, including exact mocked MusicAPI request content, French style inheritance/override and language-specific targets for Telugu, Tamil, French, Japanese, Arabic and Spanish. Production frontend build and lint passed. The new composer-selector browser test and existing lyrics/revisions/audio-import browser workflow passed. The selector test needed a sign-in completion wait before navigation; the corrected run passed. Browser music proposal calls were mocked, and no paid lyrics or music generation was made. Real audio quality remains a creative target requiring listening review.

## November 23, 2026 — standalone still-image song videos

Deployed migration 0013, song-video planning/approval APIs, checkpointed image generation and local FFmpeg slideshow encoding. The song detail page now offers image count (default one, maximum twelve), mood, image style (realistic, animated/cartoon stills, anime, 3D, watercolor, oil painting, digital art, custom), culture, aesthetics, scene/style notes and 1080p/4K output. The plan shows prompts, image count, equal hold times and cost before paid approval. No artist identity or full production is required. Model inputs are archived through the existing request logger.

Verification: all fourteen new song-video tests passed across focused runs, covering every style, default/static output, fal queued image requests, full-duration multi-image output, recovery without repeated generation, uncertain billing and workspace access. FFmpeg tests verified actual MP4 duration, audio presence and red/green/blue image order at representative times. Six artifact-management tests passed; thirty-one existing lyrics/music/identity-image tests passed. The single-image renderer test initially needed its missing test import restored; the corrected test passed. Build, lint and isolated Alembic schema check passed. The browser test verified default image count/style, anime/romantic selection, three-image cost/hold-time review and mobile layout; its paid proposal was mocked. Existing composer-selector browser behavior passed. No paid provider generation or publishing occurred during verification. Native provider image quality is not certified by these tests.

## November 23, 2026 — song workflow artifact browser

Implemented **Song workflow** with searchable/paged created songs, five clickable flow stages, green completed output states, gray incomplete states, artifact lists and a right-hand image/audio/video/details preview. Standalone song videos and song-linked production exports/YouTube records are aggregated by explicit IDs. Partial artwork and generation/publication drafts do not incorrectly turn green. Media downloads enforce workspace scope and selected-song membership; YouTube channel credentials are excluded. A direct link is available on song detail pages. Narrow CSP frame permission supports privacy-enhanced YouTube embeds for valid saved video IDs.

Validation: three backend tests passed for partial-to-complete artwork/video flow, actual artifact retrieval, unrelated-asset and cross-workspace rejection, and draft-versus-published YouTube status without credential leakage. Browser acceptance passed image/audio/MP4 selection and preview, green/gray stages, metadata details and mobile width. Production build and lint passed. Browser fixtures were isolated; no live songs, model generations or publications were created for testing.

## Artist-optional productions and selection-driven briefs (2026-11-23)

Migration 0015 allows nullable production artists/identities, links productions to songs and plans to productions, and preserves nullable identity locking. Isolated migration upgrade and schema drift check passed. Backend lint passed; 47 targeted tests passed covering new standalone creation/brief review and existing production, lyrics/music, cultural context and deletion behavior. Another 35-test run passed all behavior except an obsolete expected format count, subsequently corrected. Frontend TypeScript/Vite build passed. Isolated Playwright passed type-first setup, no artist gate, editable brief review, start/save and production-to-song navigation; existing seven-member/three-performance-format acceptance also passed. No live paid model calls were made by these tests.

## Context-matched still-video VFX (2026-11-23)

40 backend checks passed against source mounted with PYTHONPATH=/app/src. Coverage includes actual 1080p MP4 encoding for all nine resolved presets with slow zoom and crossfade, frame count/audio/duration, explicit override and context mapping, local artwork reuse, unchanged billing, idempotency, validation, existing image generation/retry and workflow behavior. Crossfade inputs are normalized to 24 fps and 1/24 time base. A local-only rendition fails closed if artwork is missing. Production TypeScript/Vite build passed. Isolated Playwright passed video options/default Auto/intensity/motion/transition submission and standalone creation. No live paid requests were made. API/workers/web deployed and readiness checked.

## Cinematic motion and four-request batches (2026-11-23)

Migration 0016 and schema drift check passed in the isolated backend database. Added immutable cast identity links, immutable approved motion plans and dependent clip artifacts. 42 targeted backend checks passed across cinematic motion, existing song videos, standalone creation, production formats, artifact deletion and workflow. Two additional checks passed for mixed known/uncertain batch recovery and tenant isolation. Two actual-render VFX regressions passed for None and audio-reactive waveform. Backend lint and production TypeScript/Vite build passed. Real local encoding checks cover fixed-duration unique clips, complete master audio, unused allowance release, reference reuse and an isolated single-clip replacement retaining other artifacts. Batch checks cover four in-flight requests, repeated polling without repeated POSTs and admission of a fifth shot after capacity opens. Explicitly tested 120 seconds → 24 images/24 five-second clips; ten-second shot inputs are rejected.

Browser checks passed the existing seven-member production formats, still-video/VFX setup and standalone creation. New cinematic acceptance passed typed Swiss location, male/female/duet field visibility, five-second setting, 24-shot storyboard preview, distinct image/motion approvals, quote invalidation on edited direction, and mobile width. Paid endpoints were mocked in browser tests; all fixtures used separate test databases/media and no live provider keys. No real paid generation was run.
