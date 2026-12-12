# Phase 2 — identities and production formats

Phase 2 adds a working local identity-to-production workflow to the existing workspace-secured application. No AI provider credentials or paid operations are required.

## UI workflow

1. Open **Artists & bands**, create a performer, and choose **Manage identity**.
2. Set each member's name, vocal/performance role and instruments. Permanent member UUIDs remain stable.
3. Choose **New identity version** to snapshot those details.
4. Enter reference ownership/permission evidence, then upload a master portrait for each member. Optional front, profile, three-quarter, full-body, instrument and neutral views are supported.
5. Review the images and **Approve identity version**. The snapshot, references, referenced asset metadata and permanent member details become immutable in PostgreSQL. Correcting references requires a new version, not replacing an approved one. A changed permanent lineup requires a new performer; guest appearances remain later work.
6. Open **Productions → New production**, select the artist and an approved identity version, then choose a production format and creative mode.
7. Review the generated Look Bible; edit wardrobe, environment, lighting, palette, camera, hair and makeup as a **new version** when needed. Approve the desired version.
8. Use **Continuity review** to edit stage, costume, role and instrument observations against an approved look; advanced JSON import is optional. The plan template is only a starting point: revise it to describe actual observed material before comparing.

Identity snapshots detect edits made after a draft was created and block approval of stale member details. Approval also verifies that every reference exists and its bytes match the stored checksum. Approved identities remain reusable across productions; each production locks one exact version.

## Formats and creative control

The versioned, extensible registry at `backend/src/musicstudio/formats.py` contains 13 formats: cinematic, hybrid, performance-only, studio, unplugged/acoustic, virtual live, festival, arena, recorded concert, lyric, visualizer, Shorts and promotional trailer. The local format key for unplugged/acoustic is `unplugged_concert`. Each registry entry includes inputs, supported performers, stage/costume/light/camera rules, timeline structure, audio requirements, render profile identifiers, quality gates, cost model and packaging deliverables. These are planning contracts, not working media renderers.

- **Proposal:** deterministic local direction produces a draft Look Bible for approval.
- **Automatic:** local preset direction is accepted automatically when no custom instructions are supplied. This does not approve spending, rights or publication; those gates remain false.
- **Manual:** the user supplies the environment, lighting, palette, camera and every member's costume. All member IDs must match the locked identity exactly once.

Additional creative instructions are optional Unicode text, limited to 8000 characters, and retained in the production/Look Bible with the existing priority composition. They are explicitly untrusted. The local planner does not perform semantic AI interpretation: custom text keeps the look in draft, even if automatic mode was requested. Apply the desired details using the editor and approve them. The current keyword conflict check catches some identity/approval conflicts; backend identity and permission locks apply regardless of prompt wording.

The Look Bible includes a concept, reference assets, stable member roles/instruments/positions, wardrobe/hair/makeup, environment, lighting/palette, camera/lens suggestions, background guidance, continuity rules, independent version and approval history, and a cost section. Local planning has no provider charge. Media generation estimates remain null until real verified prices and cost approvals are implemented. Reference images do not establish commercial clearance merely because evidence text was entered.

## Reference storage and protection

Accepted uploads: single-frame PNG, JPEG or WebP, at most 1 MiB encoded-file size, at most 4096 pixels per edge and 16 megapixels. The backend validates and decodes with Pillow 13, rejects malformed/animated/oversized images, then stores a canonical RGB PNG (maximum 8 MiB) under a generated workspace key. Embedded metadata is not retained. The input file is not overwritten, and unrelated existing media is untouched. Permission evidence is stored with each reference.

Thumbnails are authenticated 384-pixel previews, not original video/image downloads. Original canonical bytes use the existing checksum-verified authenticated asset download. Downloads now preserve appropriate `.png`/`.txt` filename extensions. No browser storage paths are trusted and no images are public.

PostgreSQL migration `0003` adds six tables and approval guards, without changing ownership or deleting previous records. Database triggers protect approved identity/look versions, references and their assets, member details after approval, and production identity/workspace locks. API approvals and mutations use row locks for serial version allocation and reference/approval coordination. Shared workspace roles continue to apply: producers create plans and uploads; owners, administrators and reviewers approve identities and looks. All current reads, previews, approvals and reports are tenant scoped.

An upload followed by a failed database transaction can leave an unreferenced immutable file. Do not delete media blindly; retention/garbage collection is future operations work. Do not downgrade the migration without a backup: downgrading removes the Phase 2 tables and guards.

## Continuity engine

Observed metadata is compared with the approved look for identity version, member lineup, duplicates, member roles, instruments, costume, reference asset and stage/environment. Differences produce persisted findings with severity, affected member, confidence and suggested correction. Supplied identity confidence below 0.9 or absent is flagged for review.

This is **metadata continuity**, not a facial embedding, costume vision, or footage-analysis model. Confidence supplied by a reviewer is not an automated score. Even exact metadata matches return `needs_review`, with an explicit visual-review finding; mismatches return `failed`. No report claims perfect identity consistency or silently grants final quality/publishing approval. Timecoded footage checks belong to later media/QC phases.

## CLI

All normal commands use the same authorized REST API as React:

```powershell
musicstudio performers member-update PERFORMER_ID MEMBER_ID --name "Singer" --role "lead vocal" --instrument flute
musicstudio performers identities create PERFORMER_ID --json
musicstudio performers identities list PERFORMER_ID --json
musicstudio performers references add IDENTITY_ID --member MEMBER_ID --file C:/references/portrait.png --permission "Describe your permission evidence"
musicstudio performers identities approve IDENTITY_ID --json
musicstudio performers references approve PERFORMER_ID --json
musicstudio productions formats list --json
musicstudio productions create --performer PERFORMER_ID --identity IDENTITY_ID --title "Melody Session" --format studio_session --mode proposal --json
musicstudio productions look generate PROJECT_ID --json
musicstudio productions look generate PROJECT_ID --file C:/plans/manual-look.json --json
musicstudio productions look approve PROJECT_ID --json
musicstudio productions continuity-check PROJECT_ID --file C:/plans/observations.json --json
```

The `references approve` convenience command approves the most recent identity version for that performer. `look approve` approves the most recent look for the supplied production. Explicit identity approval accepts an identity-version ID. Continuity CLI exits 1 for failed metadata checks and 0 for matching metadata still requiring human review. Host login/keyring and service-identity workspace selection work as described in security.md. Prefix commands with `docker compose exec api` to use the installed local container CLI; host image files must be accessible in that container when using `--file`.

## Acceptance and limits

The backend acceptance scenario uses one fictional seven-member Telugu band with clearly synthetic fixture images. It verifies three formats with the same identity/member/role/instrument/reference IDs, different costumes and stages, independently versioned Look Bibles, immutable approval guards, and detectable continuity errors. It does not claim realistic fictional character creation. Cross-workspace requests and viewer writes are rejected.

A real browser scenario uploads all seven references, approves the identity, creates and approves studio/unplugged/festival looks, changes an observed costume to detect a violation, and saves a new look revision. See verification.md for executed results and screenshots.

Not enabled: OpenAI character generation, AI interpretation of custom text, facial similarity models, shot/media generation, full setlists/timelines, 4K rendering, commercial rights approval, or publishing. Those remain later phases or provider integrations. No provider charges have been incurred.

Pillow handling follows its [image validation API](https://pillow.readthedocs.io/en/stable/reference/Image.html) and [security guidance](https://pillow.readthedocs.io/en/stable/handbook/security.html).

