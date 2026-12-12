# Architecture and phased plan

## Unified architecture

Browser → Nginx web container → versioned FastAPI REST API → shared domain services → PostgreSQL 17.

Typer CLI → same REST API. No second implementation of performer or job behavior.

API transaction → durable PostgreSQL job/outbox row → periodic dispatcher → Redis → dedicated Celery queue/worker → storage adapter → verified asset row and audit event.

Generation, rendering, publishing, and analytics use independent worker containers sharing one versioned Python package. Workers support storage verification, lyrics/music/visual generation, audio analysis, media proxy ingest and edit review rendering. Publishing and analytics remain planned. The scheduler is a single Celery Beat instance. PostgreSQL persists checkpoints/results, lease ownership, retry counts and dispatch times; Redis carries wakeup messages. There are no provider calls in HTTP handlers.

A job leases its row for 180 seconds, longer than the 120-second hard task limit. Duplicate messages cannot steal an active lease. A periodic dispatcher redelivers queued or expired jobs. Storage output uses a deterministic job key, immutable writes and a transactional asset insert. Retries use exponential delay, stop after three failures and can be resumed explicitly. This is a foundation for a workflow engine, not a complete multi-step workflow implementation. Cancellation, large-job heartbeats, per-segment checkpoints, approvals, and cost ledgers must be added before long renders or paid work.

Storage is a protocol with local and Azure SDK implementations. Azure uses DefaultAzureCredential (managed identity in cloud) or an explicit connection string. The adapter never makes containers public. Account/container provisioning is external. No Azure credentials are required locally. S3 is planned.

The security addendum is implemented as a shared authorization module before content expansion. Google OIDC uses code + PKCE and backend-managed hashed sessions. Users own personal workspaces and can create team workspaces; centralized membership checks govern every current API and worker operation. Local-only development login is forbidden in non-local environments. See [security design, setup, migration and remaining gaps](security.md). Legacy rows remain unassigned until explicit administrative ownership confirmation. Multi-user tests cover two identities/workspaces, role changes, invitations, media isolation and revoked worker access. Cloud deployment hardening and project-scoped permissions remain acceptance gates.
Structured request logs include generated request IDs, route, HTTP status and elapsed time, without Authorization values. Server-Timing reports API time. FastAPI is instrumented using OpenTelemetry; export/collector configuration is deferred. Health endpoints separate liveness from PostgreSQL/Redis readiness. Worker health checks use targeted Celery pings.

## Phase acceptance gates

Each phase must update verification results and operational limitations before the next. Credentials and possible costs below are dependencies, not authorization to spend.

| Phase | Dependencies | Credentials / possible costs | Acceptance |
|---|---|---|---|
| 1 Foundation | Docker Desktop; image and package downloads | None; local compute/disk | Compose, migrations, CLI→API→React, queue execution, Windows storage, restart persistence, automated tests |
| 2 Identity and formats | Phase 1; versioned domain and approval models | None for manual references; OpenAI only for optional generation | Same seven-member band in three formats; immutable identity versions, independently versioned looks, detected continuity violations |
| 3 Lyrics and music | Approved identities; song/lyrics versioning; provider contracts | OpenAI and authorized music credentials if used; configured prices and explicit cost approval | Editable multilingual lyrics, legal manual audio import, approval/version history, confidence-labeled analysis |
| 4 Direction | Formats, approved audio and Look Bibles | Optional AI credentials; estimates/approval | Duration-aware shot plans and concert setlists; manual overrides and identity/stage references |
| 5 Media/editing | Assets/provenance, approvals, task recovery | Documented video/lip-sync providers; explicit budgets | Proxy ingest, non-destructive timeline, synchronization, replaceable clips; no original 4K thumbnail loading |
| 6 Finishing/QC | Timeline schema, render segment state | Local FFmpeg; optional cloud/GPU costs | Resumable multi-song render, checksum/encoding validation, quality report, native/upscaled labels, human sign-off |
| 7 YouTube | Rights/quality approvals, secure credential storage | Authorized Google OAuth channel; current policy review | Private upload only after approval; actual API status and supported analytics; no invented metrics |
| 8 Operations | Domain events and project ownership | OIDC, optional monitoring/storage services | RBAC and isolation, rights evidence, spending limits, backup/restore and concurrent-edit tests |
| 9 Cloud | Hardened identity/networking; external storage and DB | Actual Azure/Kubernetes account; infrastructure spend approval | ACA and Helm deployment, migrations, private storage, workload identity, scaling/recovery tests on real resources |

Implementation order follows the provided nine-phase specification. Phases 1–2 are implemented locally, with selected authentication/ownership work from Phase 8 pulled forward by the security addendum. Phases 3–4 add lyrics, licensed audio, provider adapters, analysis and local direction planning; Phase 5 adds visual generation adapters, recorded ingest and proxy editing. Phase 6 adds mastering, original-source finishing and quality gates; Phase 7 adds YouTube operations; Phases 8–9 remain planned. Identity references are reviewed manually; visual identity matching and generation quality are not certified. Final 4K finishing is implemented locally; publishing is implemented locally with live Google account verification still outstanding. No prices or AI capabilities are assumed.

## Performance budgets

Foundation budgets: initial JS <= 200 KiB gzip; lazy route JS <= 100 KiB gzip each; CSS <= 25 KiB gzip. Lists fetch <= 100 records (24 by default); no unbounded frontend collections. API request latency is recorded, with local performer-list p95 target <= 250 ms over 100 sequential requests. These are development budgets, not cloud SLAs. Browser screenshots verify desktop/mobile layout; a later phase must add Core Web Vitals collection under representative media load. See executed measurements in verification.md.

Sources consulted: [Compose startup gating](https://docs.docker.com/compose/how-tos/startup-order/), [SQLAlchemy psycopg dialect](https://docs.sqlalchemy.org/en/20/dialects/postgresql.html), [Celery acknowledgments and prefetch](https://docs.celeryq.dev/en/latest/userguide/optimizing.html). Dependency locks and executed builds, rather than assumed compatibility, establish the supported local baseline.


Phase 2 detail: [identity and format architecture, database guards, workflow modes and limits](phase2.md).



Phase 4 detail: [production direction](phase4.md). Direction plans and stage profiles use workspace ownership, immutable approval triggers and parent-row locking for version allocation. UI and CLI use the same validated API. Creative planning runs locally; no queue, provider or paid operation is involved.


Phase 3 detail: [lyrics, music providers and audio architecture](phase3.md). MusicAPI.ai is the independent music-route default; OpenAI is the lyrics default. PostgreSQL holds paid proposals, budget reservations, submission/result checkpoints and local asset lineage. Worker polls are free-status operations and do not repeat submission POSTs. Approved audio and lyrics use database immutability guards; manual timing corrections append analysis revisions.

Phase 5 adds streamed original-media writes/downloads, file-backed worker processing, immutable media approvals and JSON edit recipes (`0008`). Media processing and review previews run on the render queue with longer task/lease limits; paid visual submissions run on the generation queue with durable sent/submitted/downloaded checkpoints. Delivery checkpoints separate external billing from local import, preventing automatic duplicate paid POSTs. The editor uses bounded proxies and requests 120-second review segments rather than loading high-resolution originals. See [Phase 5](phase5.md).

Phase 6 adds `final_exports` (`0009`) with immutable approved edit references, numbered mastered deliverables, technical reports, explicit human approval and protected output assets. Rendering runs in frame-aligned, checkpointed segments from original sources; separate stages assemble floating-point audio/video, master audio, mux final files and perform QC. A live worker renews its five-minute lease; guarded subprocesses stop on cancellation or lost job ownership. Final assets use BIGINT byte sizes, private streaming range downloads and filesystem-signature-aware local integrity caching. See [Phase 6](phase6.md).


Phase 7 adds encrypted channel grants, immutable editorial packages/derived clips, approved release plans, resumable publication checkpoints, real supported analytics responses and hourly connected-service cache expiry (`0010`). Publishing and analytics use their respective queues; no generic retry repeats uncertain external creation. See [Phase 7](phase7.md).
