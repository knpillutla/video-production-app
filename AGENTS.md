# AGENTS.md — AI Music Video Studio Grounding Principles

This file defines the non-negotiable architectural, quality, cost, and operational principles for **AI Music Video Studio** (`c:\neel-1\projects\music-video`). Every change must respect these rules so we never drift or regress across iterations.

---

## 1. Strict Format Isolation & Zero Hardcoding
- **Never cross-contaminate production formats:** Changes for **Concerts** must never break **Documentaries**, **Short Films**, **Comedy Skits**, **Web Series**, or **Music Videos** (and vice versa). Guard format-specific logic explicitly (e.g., `production_format == "concert"`).
- **Zero hardcoded counts or templates:** Always derive camera counts, clip targets, cast sizes, and UI labels dynamically from the actual plan/timeline — never hardcode `6`, `7`, or a fixed 4-member template.
- **YPP Non-Repetitiveness by Design:** Randomize venues, opening shots (`Start Scene`), climax camera archetypes (`Climax Scene`), band stage-chemistry groupings (duo / trio / all-band / none), virtual camera move sequences, and 5-Act lighting evolution per production (seeded deterministically per song so re-runs stay reproducible).

---

## 2. Idempotency & Zero Wasted Provider Spend
- **Every paid & compute step must be idempotent:**
  1. **Already saved in Postgres** → skip (`$0.00`).
  2. **Already cached on disk** (`/media/_studio_cache/`) → reuse without calling external APIs (`$0.00`).
  3. **Already submitted to provider** (`.reqid` / `request_id` saved) → poll existing request (`IN_QUEUE`/`IN_PROGRESS` → wait; `COMPLETED` → download). **Never double-submit.**
  4. **Missing or deleted by user** → recreate only the missing item(s) and move forward.
- **Content-hashed / deterministic asset IDs:** Never collide with `media_assets_pkey` on re-runs; use content-hashed UUIDs and deterministic logical cache keys immune to FFmpeg header shifts.
- **Never swallow provider/save errors silently:** Always surface exact errors in Pipeline Logs and log tracebacks clearly.

---

## 3. Full Visibility: Pipeline Logs, Timers & Cost Transparency
- **Separate distinct operations into their own Pipeline Log steps** (e.g., inside Post-Processing: **Step 1: Local Camera Choreography · `$0.00`** and **Step 2: Kling LipSync · `~$X.XX`**).
- **Live `elapsed / expected` timer & model badge on every step:** Always populate `started_at`, `finished_at`, `duration_seconds`, `estimated_max_seconds`, and `model` cleanly.
- **Upfront cost visibility:** Show estimated cost per stage/model before execution so decisions can be made on cost vs. quality.
- **Visual provenance on artifacts:** Every Post-Processing cut card must show a 16:9 thumbnail + clear provenance badges (`Original Cam N (As-Is)` vs. `Camera Cut · <move> from Original Cam N`, plus `Lip-Sync ✓` / `Lip-Sync Pending`).

---

## 4. Live Concert Broadcast Architecture (Concerts Only for Now)
- **Fixed Multi-Angle Master Camera Pool (cost-capped even for 5–8 min concerts):**
  - `<= 1 min`: 7–8 Master Cameras (`5s`)
  - `1–3 min`: 12–14 Master Cameras (`8s`, with Front / Left 3/4 / Right 3/4 character angles + Sweeping Aerial Over-Audience Drone Sweeps)
  - `> 3 min`: 14–16 Master Cameras (`8s`, full Front / Left 3/4 / Right 3/4 coverage + Macro stage detail + Sweeping Aerial Drone Sweeps)
- **Camera Choreography Script created upfront in `Music / MP3`:** Gemini listens to the finished Suno MP3 and locks beat-synced cut points, camera assignments, randomized opening/climax hooks, virtual camera moves, 5-Act lighting grades, and lip-sync flags before Images/Video run.
- **1st appearance = `Original Cam N (As-Is)`** (native 1080p pass-through, razor-sharp); **2nd+ reuses = Virtual Camera Cut** (`push_in`, `pull_out`, `pan_left/right`, `punch_in_left/right`, `handheld_sway`, `diagonal_swoop_tl/tr`, `top_drop_zoom`, `whip_zoom_center`, and `mirror_crowd` **strictly on pure audience-only shots — NEVER flip band members**).
- **Strict Continuity & 360° Locked Concert Venue Pack (4 Plates):**
  - Lock Stage Hero outfits (never leak pose-sheet casual clothes), exact instrument colors/finishes, and exact cast band count (zero uncast background drummers).
  - Auto-generate & cache a **Locked 360° Venue Pack** per Stage Hero SHA (`Plate 1: Front Stage Hero` → `Plate 2: Reverse Arena & Cultural Crowd`, `Plate 3: 45° Side-Wing Stage`, `Plate 4: Back-of-Arena Aerial`) so ALL 12–16 camera angles share ONE identical stadium, LED wall, cultural audience, and lighting palette with zero venue/color drift.
  - Keep 8s I2V `motion_prompt`s physically continuous (high-altitude over-audience glides, 25°–45° arcs, gentle crane rises — never 150ft fly-ins that force I2V to hallucinate strangers).
  - **No Silent Singer During Vocals:** Whenever vocals play, either cut to musicians/crowd/behind-the-band reverse, OR if the Lead Singer is visible (solo `vocal_closeup` or singing `duo_chemistry`), flag for **Kling LipSync** (`fal-ai/kling-video/lipsync/audio-to-video`, vocal-formant-isolated Suno audio slice, capped at 55s cumulative).
- **Dumb Assemble 4K:** Simply stitches pre-choreographed, pre-lip-synced Post-Processing cuts in exact order `0 → N-1` with `0.04s` live-switcher cuts, arena room glue, live crowd cheer + finale applause swell, and broadcast lower-third — with `impact_physics` (screen shake/booms), `speed_ramp`, `beat_sync`, and `color_match` disabled on concerts.

---

## 5. Safe Operations & Database Guardrails
- **NEVER restart `render-worker` or `generation-worker` while a job is running/queued on that worker.** Always query first:
  ```sql
  SELECT id, kind, queue, status FROM production_jobs WHERE status IN ('running', 'queued');
  ```
- **PostgreSQL Immutability Trigger (`studio_song_video_lock`):** Never mutate `song_videos.payload` after approval — store mutable runtime state in `song_videos.checkpoint`.
- **Always restart `web` after rebuilding `api`** (if `web` was not rebuilt) so Nginx upstream DNS stays fresh.
- **Always syntax-check** (`python -m py_compile ...` / `tsc -b && vite build`) before deploying.

---

*Living document — we will refine and expand these principles as we evolve each format (Concerts, Short Films, Comedy Skits, Documentaries, Web Series).*
