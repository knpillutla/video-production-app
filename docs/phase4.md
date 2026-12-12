# Phase 4 — Production direction

Open a production and select **Open direction studio**. Approve its Look Bible first.

The local direction workflow includes:

- Ordered concert setlists with songs, introductions, interludes, solos, applause, audience sequences, encores and credits. Each item has a duration and story brief. Chapters are derived from the same timeline.
- Quick (~12), Cinematic (~30), Extended (~60) and Full (~100) shot presets. Coverage adapts to short durations and ensures every setlist item receives coverage. One to twelve cameras are supported.
- Format-aware rule-based direction: cinematic narrative, performance coverage or alternating hybrid scenes. Shots include framing, movement, transitions, singer/cast assignments and instruments from the locked identity.
- Storyboard cards, individual shot editing, camera coverage tables and a stage diagram. These are planning boards, not generated illustrations or video.
- Stage controls for dimensions, geometry, performer positions, microphones, camera positions and lenses. Advanced editing supports lighting, LED backdrops, audience zones, references and guest permission evidence.
- Named, versioned reusable stage profiles with explicit approval. Profiles retain stable member IDs; reuse with a different cast requires a revised profile.
- JSON plan export and CSV shot-list export through the API. CSV contains setlist titles and protects spreadsheet formula prefixes.

All changes create a new draft version. Approved directions and stage profiles are immutable at the PostgreSQL level. Owners, administrators and reviewers can approve; producers can create and revise. Viewers can read. All resources are scoped to the selected workspace. Approval, creation and revision events are audited.

Each plan snapshots the specific approved Look Bible, identity references, costumes, roles, instruments and continuity rules. The stage footprint, unique camera/member IDs, singer assignments and full timeline are validated. Shots must be consecutively numbered, contiguous, positive in duration, within the corresponding setlist item and cover the whole concert. The local planner supports up to eight hours and 100 setlist items.

## API and CLI

All API paths start with `/api/v1`:

| Operation | Endpoint |
| --- | --- |
| Generate local proposal | `POST /productions/{id}/direction/generate` |
| Save manual revision | `POST /productions/{id}/direction` |
| Version history | `GET /productions/{id}/direction?offset=0` |
| Plan | `GET /direction/{id}` |
| Approve | `POST /direction/{id}/approve` |
| Export | `GET /direction/{id}/export?format=json` or `csv` |
| Stage library | `GET /stages?offset=0`, `POST /stages` |
| Approve stage | `POST /stages/{id}/approve` |

`musicstudio direction` exposes generate, revise, list, approve, export, stage-save, stages and stage-approve commands, using the same API and authorization as the UI. Generate/revise/stage-save accept `--file` JSON. See `/docs` for validated request schemas.

Example generation request (replace the Look Bible ID):

```json
{
  "look_bible_id": "00000000-0000-0000-0000-000000000000",
  "coverage": "cinematic",
  "camera_count": 3,
  "mood": "Warm, hopeful and intimate",
  "budget_usd": 250,
  "setlist": [
    {"title": "Introduction", "kind": "introduction", "duration_seconds": 20},
    {"title": "Opening song", "duration_seconds": 180, "story": "A reunion at sunrise"},
    {"title": "Encore", "kind": "encore", "duration_seconds": 120}
  ]
}
```

## Current boundaries

Phase 3 now supports attaching an approved stereo master and pinning its audio-analysis revision. In Direction Studio use **Use attached approved master** to derive the timeline from that source. Setlist items without an audio link remain manually entered and explicitly unverified. The director uses local rules and the supplied story brief; it does not interpret lyrics semantically. Camera choreography and stage feasibility require human review. Guest names and permission evidence are planning metadata, not newly generated permanent identities.

Direction approval does not authorize costs, rights or publication. Budget is a user-entered allowance, not a media quote. Applause and audience sequences are planned generated content, never labeled real recordings. Image/video storyboard generation, synchronized multi-song audio, lip-sync, editing and rendering belong to later work. No paid API calls occur in Phase 4 planning.
