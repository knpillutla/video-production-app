# Operations and limitations

- Run `docker compose ps` and `docker compose logs --tail 100 api generation-worker scheduler` for health and errors.
- If ports 3000/8000 are busy, stop the conflicting app or edit the loopback port mappings. CLI in the container still uses api:8000.
- Docker Desktop must run Linux containers; the PowerShell launcher checks Docker availability. Build downloads need internet. Once images exist and providers stay disabled, the studio operates locally without Azure.
- Migrations: `docker compose run --rm migrate`. Do not edit applied migrations. Tests execute `alembic check` for drift. Downgrades can delete data; back up first.
- A Redis outage pauses dispatch; durable queued jobs remain in PostgreSQL. Once Redis and the scheduler resume, queued work is retried. Dead jobs remain visible and require explicit retry. Do not flush the production Redis to test recovery.
- Only run one scheduler per local deployment. Scale workers independently using Compose/Cloud tooling later. Docker Compose memory/CPU limits are a local starting point, not render capacity estimates.
- The verification payload is tiny and memory-buffered. Future video upload/download adapters must stream and validate content, support proxy media and resumable transfers. Current authenticated downloads are not signed download URLs.
- Azure adapter uses the official Python SDK. Install managed identity permissions (Storage Blob Data Contributor scoped to the private container), configure account URL and precreate the container. No real Azure upload/download or checksum acceptance claim is made without an authorized account. Do not add cloud secrets to React, screenshots or logs.
- Windows secrets live in git-ignored `.env`. Restrict filesystem access. Local mode has one development owner; Google mode uses user IDs, workspace ownership, roles, CSRF and revocable sessions. Project-level RBAC remains pending. See security.md for the mandatory production configuration and isolation limits.
- Workers are non-root; UI uses Nginx unprivileged on port 8080; API uses UID 10001. Database and broker run their official entrypoints. API/OpenAPI are available on loopback; require authenticated ingress and TLS before remote use.
- OpenTelemetry instrumentation creates spans, but no collector/exporter deployment is provisioned. Request logs and Server-Timing are available now.
- Persistent backups and a tested restore procedure are required before production use. Suggested backup: `docker compose exec -T postgres pg_dump -U musicstudio -Fc musicstudio` to a binary-safe host file, plus the entire media directory. PowerShell 7.4+ preserves native binary redirection; older PowerShell does not. Use a supported backup tool for automation.
- ACA/AKS/Helm resources, GPU scheduling, YouTube OAuth, paid providers, 4K rendering, approval workflows, rights evidence, analytics, identity references, and the professional timeline are future phases. Queue names and FFmpeg installation alone do not implement these features.


Phase 2 adds approved identity/reference and Look Bible database guards. See phase2.md before editing member records or attempting migration downgrade. Run scripts/verify-phase2.ps1 after browser acceptance to verify identity/look/reference persistence. No legacy ownership assignment is performed by Phase 2.



Phase 7 YouTube configuration, OAuth scopes, encrypted token/session storage, explicit publication approval, recovery, 29-day connected-service cache expiry and deletion are documented in [Phase 7](phase7.md). Keep the scheduler running and apply deletion to operator-managed backups. Live Google authorization and publication have not been verified.
