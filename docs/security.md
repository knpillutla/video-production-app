# Authentication, workspaces, and creative instructions

The security addendum in `master-prompt-addition-users.txt` extends Phase 1 before further content workflows. Implemented: Google OIDC code flow with S256 PKCE, server-side Google subject provisioning, personal/team workspaces, membership roles, revocable hashed sessions, CSRF protection, tenant-filtered APIs/downloads, tenant-aware worker execution, invitations, CLI browser pairing, secure credential-store support, creative instruction versions/presets, and an ownership-preserving migration. These are foundation features, not a production certification or a completed video pipeline.

## Google setup

Create a Google Cloud OAuth consent application and a **Web application** OAuth client. Configure the exact authorized redirect URI:

```
http://localhost:3000/api/v1/auth/google/callback
```

Set backend configuration in `.env`:

```
MUSICSTUDIO_GOOGLE_CLIENT_ID=your-client-id
MUSICSTUDIO_GOOGLE_CLIENT_SECRET=your-client-secret
MUSICSTUDIO_PUBLIC_URL=http://localhost:3000
MUSICSTUDIO_SESSION_SECRET=at-least-32-random-characters
MUSICSTUDIO_AUTH_MODE=google
```

Run `docker compose up -d` to recreate services. Use the UI origin consistently: do not alternate localhost/127.0.0.1 or use the API port for sign-in. Google callback URI must match the configured public URL. The Nginx auth location suppresses request logging so authorization codes are not logged. No Google refresh/access tokens are persisted for login. Only `openid email profile` scopes are requested; signing in never authorizes YouTube.

For remote deployments additionally set `MUSICSTUDIO_ENVIRONMENT=production`, a unique 32+ character API token (legacy configuration guard), an HTTPS `MUSICSTUDIO_PUBLIC_URL`, and a unique 32+ character session secret. Secure cookies are enforced outside local mode, and local-login/token paths are disabled. Store these backend secrets in Key Vault/Kubernetes secret references when cloud deployment is implemented. The Compose environment is local by default and is not a hardened cloud deployment.

The explicit `AUTH_MODE=local` path provides one development owner for offline local usage. It is not Google authentication. No test identity HTTP endpoint exists. Automated tests create fictional identities directly in the isolated test database, then use real hashed application sessions and the same authorization service. Offline signed JWT tests exercise Authlib's actual validation path with generated RSA keys and mocked Google discovery/token/JWKS transport. Real Google OAuth has not been verified without account credentials.

## Sessions and CLI

Browser sessions are random, stored as SHA-256 hashes in PostgreSQL, expire after 12 hours, and use HttpOnly/SameSite=Lax cookies. State-changing cookie requests require an HMAC CSRF header and the configured public Origin. Session management supports explicit revocation; membership and account status are checked on each request. The OIDC state cookie expires after ten minutes. Session revocation is local to the application; it does not revoke the Google account.

Host CLI: install `pip install -e ./backend`, configure the API URL (this machine uses `http://localhost:8001`), then run:

```
musicstudio auth login
musicstudio auth status --json
musicstudio workspaces list --json
musicstudio workspaces use WORKSPACE_UUID
musicstudio users me --json
musicstudio auth logout
```

The login command opens the account page and displays a one-time authorization code. Sign in, then explicitly approve that code in **Users & workspace → Authorize your CLI**. The CLI polls with a separate high-entropy device secret. Pending grants expire after five minutes; approved credentials are encrypted while briefly awaiting one-time delivery. The application service credential is saved in the OS keyring. No Google passwords or browser cookies are pasted into the CLI. This is application pairing after browser OIDC, not a claim to implement Google's restricted device flow. An OS keyring is required for interactive login; headless containers fail closed rather than writing plaintext token files.

For explicitly authorized unattended identities, an operator with direct database access can run:

```
musicstudio admin provision-service USER_UUID --hours 12 --confirm
```

The credential is displayed once. Inject it through a backend secret as `MUSICSTUDIO_SERVICE_TOKEN`; never commit it. `MUSICSTUDIO_WORKSPACE_ID` selects an authorized workspace for automation. This command does not create or grant platform administrator privileges. Offline database administrative commands are a trusted deployment-operator boundary, not tenant-facing HTTP endpoints.

## Workspace isolation

All current lists, counts, reads, retries, media downloads, prompt history and write operations filter by authorized workspace. The backend assigns creator/owner fields; body-supplied IDs do not override them. A selected workspace header is checked against current membership. Switching workspace clears query caches and remounts route state. Members inherit performer ownership through their parent record.

Roles: owner/administrator manage membership; owner/administrator/producer create records and jobs; reviewer/viewer can read current foundation resources. Approvals and project-specific review assignments are later work. An administrator cannot access unrelated workspace media merely by having platform administrator status. The user-directory endpoint requires an explicitly provisioned platform-admin database flag, with no email-domain inference.

Invitation tokens are hashed in PostgreSQL, expire after seven days, are consumed once, and require a matching verified Google email. The owner copies the invitation token for sharing; the system does not send email. Removing or downgrading a member revokes API and worker permission on subsequent checks. Workers load tenant and initiator from durable job records, never from queue tenant payloads, and check permission again before saving output.

New media keys use `workspaces/WORKSPACE_UUID/checks/JOB_UUID.txt`. Downloads are authorized API responses, never public directory serving. Azure remains private and streams through the authorized API; scoped SAS download generation is not implemented.

## Safe migration

Migration `0002` adds nullable ownership to old tables and preserves all rows/bytes. Unassigned legacy records are quarantined: ordinary APIs cannot return them. Google login never assigns legacy data. Existing unassigned jobs cannot execute new work. New application writes always assign ownership.

An operator must inspect the unassigned records, identify the authorized user/workspace, back up the database and media, and explicitly confirm:

```
musicstudio admin assign-legacy WORKSPACE_UUID USER_UUID --confirm
```

The command verifies that the supplied user owns the supplied workspace; copies unowned media to workspace-prefixed immutable keys, verifies checksums, and assigns metadata in one database transaction. Original media is preserved. A failed transaction may leave harmless unreferenced copies, which must not be blindly deleted. The tool intentionally does not auto-select an owner. It has **not** been run on this application's existing legacy records; the isolated migration test verifies byte preservation.

## Creative instructions

Artist creation offers an optional 8000-character Unicode text area. The Creative Instructions screen provides clear/reset, structured preview, saved workspace drafts/presets, reusable selection, and append-only performer instruction versions. Empty instructions retain automatic direction. No AI call runs when saving or previewing.

Composition order is security → provider constraints → approved identity → continuity → format → user text → defaults. User text is explicitly untrusted data. A basic conflict heuristic flags some approval/identity conflicts; it is not comprehensive semantic interpretation. Authorization and future paid/rights/publication gates must remain enforced in code regardless of prompt content. The API reports generation unavailable. Phase 2 adds production-specific instructions retained in each locked production and Look Bible, with explicit human application/review. Additional workflow screens will be added with their production modules.

## Remaining addendum work

Real Google consent/account verification; full external identity linking; ownership transfer; account deactivation and platform user-status UI; full administrator/support audit UI; invitation revocation; project-scoped RBAC and RLS defense in depth; workspace quotas/budgets; project-level prompt versions; thumbnails/music/story prompt integration; Azure signed links and deployment verification; and live YouTube credential isolation remain outstanding. No nonexistent delete/export/publish workflow is represented as tested.

References: [Google OIDC](https://developers.google.com/identity/openid-connect/openid-connect), [Authlib web clients and PKCE](https://docs.authlib.org/en/stable/oauth2/client/web/index.html).



Phase 4 direction and stage profiles inherit workspace authorization. Writers create draft revisions; owners/administrators/reviewers approve. PostgreSQL triggers prevent updates/deletes of approved records. Plans snapshot locked identity and approved look references, validate performer/instrument assignments and enforce timeline coverage. All writes are audited. Plan approval leaves cost, rights and publishing approvals false. CSV exports escape formula-leading text.


Phase 3 adds private JSON keys, independent provider routing, workspace budget reservations, explicit paid-operation approval and durable submission checkpoints. Unknown paid outcomes hold reservations for reconciliation and cannot use generic job retry. MusicAPI tasks with a known ID can resume polling without another submission. Generated media downloads enforce HTTPS, exact approved CDN hosts, public addresses, bounded reads, no redirects and no forwarded API credentials. External HTTP info logging is suppressed to avoid exposing signed media URLs. Uploaded originals are checksummed and preserved; approved lyrics/audio are immutable, analysis revisions append-only. Lyrics/audio approval is separate from paid-operation approval. See phase3.md for live-provider verification limits.

Phase 5 media playback and original downloads require an authenticated session/service principal plus current workspace membership, including query-scoped workspace checks for native media elements. Writes require producer roles; approvals require reviewer/administrator/owner roles, and paid requests require administrator/owner plus explicit charge and external-transfer acknowledgements. Approved media/edits and referenced assets have PostgreSQL update/delete protection. Media worker inputs and outputs are checksum checked, originals are immutable, and output URLs are constrained to verified HTTPS CDN allowlists without redirects or credential forwarding. Imported media still requires human rights/identity review; declared release text is evidence supplied by the producer, not independent legal clearance.

Phase 6 export creation requires a producer role and an approved edit with approved sources. Final approval requires a reviewer/administrator/owner, passed technical gates and every human-review attestation. Approval freezes the export record and MP4/WAV/QC assets in PostgreSQL. Cross-workspace exports, reports and native downloads remain inaccessible. Render workers verify original hashes, renew owned leases, check authorization between/during subprocess stages and never modify approved source masters. Scratch cleanup is restricted to the completed export's internal checkpoint prefix and occurs only after canonical assets commit.


Phase 7 YouTube configuration, OAuth scopes, encrypted token/session storage, explicit publication approval, recovery, 29-day connected-service cache expiry and deletion are documented in [Phase 7](phase7.md). Keep the scheduler running and apply deletion to operator-managed backups. Live Google authorization and publication have not been verified.
