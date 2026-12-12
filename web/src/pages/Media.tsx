import { useEffect, useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, useStudio, type Page } from "../api";
import { Button, ErrorNotice, PageHeading, Pagination } from "../components/ui";
import type { Look, Production } from "../production-types";
import type { MediaClip } from "../studio-media-types";
export const mediaUrl = (id: string, poster = false) =>
  `/api/v1/media/${id}/play?workspace_id=${encodeURIComponent(useStudio.getState().workspace)}${poster ? "&poster=true" : ""}`;
export const originalUrl = (id: string) =>
  `/api/v1/media/${id}/download?workspace_id=${encodeURIComponent(useStudio.getState().workspace)}`;
function uploadFile(id: string, file: File, progress: (n: number) => void) {
  return new Promise<void>((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("PUT", `/api/v1/media/${id}/original`);
    xhr.withCredentials = true;
    xhr.setRequestHeader("Content-Type", "application/octet-stream");
    xhr.setRequestHeader("X-Workspace-ID", useStudio.getState().workspace);
    xhr.setRequestHeader("X-CSRF-Token", useStudio.getState().csrf);
    xhr.upload.onprogress = (e) => {
      if (e.lengthComputable) progress(Math.round((e.loaded / e.total) * 100));
    };
    xhr.onload = () => {
      if (xhr.status >= 200 && xhr.status < 300) resolve();
      else {
        if (xhr.status === 401) useStudio.getState().setExpired(true);
        try {
          reject(
            new Error(JSON.parse(xhr.responseText).detail || "Upload failed"),
          );
        } catch {
          reject(new Error("Upload failed"));
        }
      }
    };
    xhr.onerror = () =>
      reject(
        new Error(
          "Upload interrupted; resume this take with the same original file",
        ),
      );
    xhr.send(file);
  });
}
type Direction = {
  id: string;
  version: number;
  status: string;
  look_bible_id: string;
  content: {
    shots: { number: number; member_ids: string[]; description: string }[];
  };
};
type Generation = {
  id: string;
  status: string;
  role: string;
  estimate_microusd: number;
  actual_microusd: number | null;
  provider: { platform: string; model: string };
  provider_job_id: string | null;
  payload: {
    prompt: string;
    duration_seconds: number;
    member_ids: string[];
    source_clip_id: string | null;
    singer_member_id: string | null;
    license_evidence: string;
    shot_number: number | null;
  };
  error: string | null;
};
const usd = (n: number) => `$${(n / 1e6).toFixed(6)}`;
export default function Media() {
  const { productionId = "" } = useParams();
  const [params] = useSearchParams();
  const cache = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [q, setQ] = useState("");
  const [progress, setProgress] = useState(0);
  const [error, setError] = useState<unknown>();
  const [direction, setDirection] = useState(params.get("direction") || "");
  const [shot, setShot] = useState(params.get("shot") || "");
  const [cast, setCast] = useState<string[]>([]);
  const [look, setLook] = useState("");
  const [role, setRole] = useState("image");
  const [syncResult, setSyncResult] = useState<{
    offset_seconds: number | null;
    confidence: number;
    status: string;
  }>();
  const production = useQuery({
    queryKey: ["production", productionId],
    queryFn: () => api<Production>(`/productions/${productionId}`),
  });
  const looks = useQuery({
    queryKey: ["media-looks", productionId],
    queryFn: () => api<Look[]>(`/productions/${productionId}/looks`),
  });
  const directions = useQuery({
    queryKey: ["media-directions", productionId],
    queryFn: () => api<Direction[]>(`/productions/${productionId}/direction`),
  });
  const library = useQuery({
    queryKey: ["media", productionId, offset, q],
    queryFn: () =>
      api<Page<MediaClip>>(
        `/productions/${productionId}/media?offset=${offset}&q=${encodeURIComponent(q)}`,
      ),
    refetchInterval: 3000,
  });
  const requests = useQuery({
    queryKey: ["visual-requests", productionId],
    queryFn: () =>
      api<Generation[]>(
        `/productions/${productionId}/media/generation-requests`,
      ),
    refetchInterval: 5000,
  });
  const chosenDirection = directions.data?.find((d) => d.id === direction);
  const approvedLooks =
    looks.data?.filter((l) => l.status === "approved") || [];
  const lookId =
    chosenDirection?.look_bible_id || look || approvedLooks[0]?.id || "";
  const members =
    looks.data?.find((l) => l.id === lookId)?.content.members || [];
  useEffect(() => {
    const scene = chosenDirection?.content.shots.find(
      (s) => s.number === Number(shot),
    );
    if (scene) setCast(scene.member_ids);
  }, [chosenDirection?.id, shot]);
  const invalidate = () => {
    cache.invalidateQueries({ queryKey: ["media", productionId] });
    cache.invalidateQueries({ queryKey: ["visual-requests", productionId] });
    cache.invalidateQueries({ queryKey: ["budget"] });
  };
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api(path, {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      }),
    onSuccess: invalidate,
  });
  const uploading = useMutation({
    mutationFn: async ({
      form,
      resume,
    }: {
      form: FormData;
      resume?: string;
    }) => {
      const file = form.get("file") as File;
      if (!file?.size) throw new Error("Choose an original file");
      if (file.size > 1024 * 1024 * 1024)
        throw new Error(
          "Originals are limited to 1 GiB; split longer recordings into camera takes",
        );
      let id = resume;
      if (!id) {
        const clip = await api<MediaClip>(
          `/productions/${productionId}/media/imports`,
          {
            method: "POST",
            body: JSON.stringify({
              filename: file.name,
              kind: form.get("kind"),
              origin: form.get("origin"),
              camera_label: form.get("camera"),
              declared_timecode: form.get("timecode"),
              license_evidence: form.get("license"),
              venue_release: form.get("venue"),
              performer_release: form.get("release"),
              member_ids: form.getAll("members"),
              resolution_origin: form.get("resolution"),
              capture_notes: form.get("notes"),
            }),
          },
        );
        id = clip.id;
      }
      setProgress(0);
      await uploadFile(id, file, setProgress);
    },
    onSuccess: invalidate,
    onError: invalidate,
  });
  return (
    <>
      <PageHeading
        eyebrow="MEDIA GENERATION & INGEST"
        title={production.data?.title || "Production media"}
        description="Keep originals intact. Generate takes, review proxies and build your edit."
      />
      <div className="direction-actions">
        <Link to={`/productions/${productionId}`}>← Production</Link>
        <Link
          className="button button-outline"
          to={`/productions/${productionId}/editor`}
        >
          Open timeline editor
        </Link>
        <Link to="/providers">Provider settings</Link>
        <Link to="/lyrics">Workspace budget</Link>
      </div>
      <ErrorNotice
        error={
          production.error ||
          looks.error ||
          directions.error ||
          library.error ||
          requests.error ||
          change.error ||
          uploading.error ||
          error
        }
      />
      <section className="panel direction-panel">
        <h2>Import recorded footage, artwork or recorder audio</h2>
        <p>
          Video: up to 1 GiB · Image: 40 MiB · Audio: 128 MiB · Recorded takes:
          up to 30 minutes. High-resolution originals remain private; workers
          create smaller playback proxies.
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            uploading.mutate({ form: new FormData(e.currentTarget) });
          }}
        >
          <label>
            Original media file
            <input
              name="file"
              type="file"
              accept=".mp4,.mov,.mkv,.webm,.png,.jpg,.jpeg,.webp,.wav,.mp3,.flac,.m4a,.ogg"
              required
            />
          </label>
          <div className="form-row">
            <label>
              Media kind
              <select name="kind">
                <option value="video">Video</option>
                <option value="image">Image / artwork</option>
                <option value="audio">Recorder audio</option>
              </select>
            </label>
            <label>
              Declared provenance
              <select name="origin">
                <option value="recorded">Recorded source</option>
                <option value="external_generated">
                  Externally generated media
                </option>
              </select>
            </label>
            <label>
              Camera / recorder label
              <input
                name="camera"
                maxLength={100}
                placeholder="Camera A · stage left"
              />
            </label>
            <label>
              Declared source timecode
              <input name="timecode" maxLength={50} placeholder="01:00:00:00" />
            </label>
            <label>
              Resolution provenance
              <select name="resolution">
                <option value="unknown">Not verified</option>
                <option value="native">Declared native capture</option>
                <option value="upscaled">Declared upscaled</option>
              </select>
            </label>
            <label>
              Visible performers
              <select name="members" multiple>
                {members.map((m) => (
                  <option value={m.member_id} key={m.member_id}>
                    {m.name} · {m.role}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label>
            License / ownership evidence
            <textarea name="license" minLength={5} maxLength={4000} required />
          </label>
          <label>
            Venue / location release
            <textarea name="venue" minLength={5} maxLength={4000} required />
          </label>
          <label>
            Performer / audience release
            <textarea name="release" minLength={5} maxLength={4000} required />
          </label>
          <label>
            Capture and resolution notes
            <textarea name="notes" maxLength={2000} />
          </label>
          <Button disabled={uploading.isPending}>
            {uploading.isPending
              ? `Uploading ${progress}%`
              : "Upload original and queue proxy"}
          </Button>
        </form>
      </section>
      <section className="panel direction-panel">
        <h2>Generate an image, video or lip-sync take</h2>
        <p>
          Images can use OpenAI or fal; video and lip-sync use configured fal
          adapters. Only approved source media, identity references, looks and
          vocal tracks are used. Results require human review; identity, singing
          lip-sync and instrument motion are not guaranteed.
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            change.mutate({
              path: `/productions/${productionId}/media/generation-requests`,
              body: {
                role,
                look_bible_id: lookId,
                direction_id: direction || null,
                shot_number: shot ? Number(shot) : null,
                prompt: f.get("prompt"),
                performance_style: f.get("performance-style") || "auto",
                member_ids: cast,
                source_clip_id: f.get("source") || null,
                song_version_id: f.get("vocal") || null,
                singer_member_id: f.get("singer") || null,
                audio_start: Number(f.get("audio-start") || 0),
                video_start: Number(f.get("video-start") || 0),
                duration_seconds: Number(f.get("duration")),
                license_evidence: f.get("license"),
              },
            });
          }}
        >
          <label>
            Song / performance style
            <select name="performance-style">
              {[
                "auto",
                "concert",
                "casual",
                "soulful",
                "romantic",
                "melody",
                "folk",
                "devotional",
                "energetic",
              ].map((style) => (
                <option key={style} value={style}>
                  {style === "auto" ? "From production and song brief" : style}
                </option>
              ))}
            </select>
          </label>
          <div className="form-row">
            <label>
              Generation type
              <select value={role} onChange={(e) => setRole(e.target.value)}>
                <option value="image">Image</option>
                <option value="video">Image to video</option>
                <option value="lip_sync">Vocal-driven lip-sync</option>
              </select>
            </label>
            <label>
              Approved Look Bible
              <select
                value={lookId}
                disabled={!!chosenDirection}
                onChange={(e) => setLook(e.target.value)}
                required
              >
                <option value="">Approve a Look Bible first</option>
                {approvedLooks.map((l) => (
                  <option key={l.id} value={l.id}>
                    Look v{l.version}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Approved direction
              <select
                value={direction}
                onChange={(e) => {
                  setDirection(e.target.value);
                  setShot("");
                }}
              >
                <option value="">Manual shot brief</option>
                {directions.data
                  ?.filter((d) => d.status === "approved")
                  .map((d) => (
                    <option value={d.id} key={d.id}>
                      Direction v{d.version}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Shot number
              <select
                value={shot}
                onChange={(e) => setShot(e.target.value)}
                disabled={!direction}
              >
                <option value="">Select shot</option>
                {chosenDirection?.content.shots.map((s) => (
                  <option value={s.number} key={s.number}>
                    Shot {s.number} · {s.description.slice(0, 70)}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Cast references
              <select
                multiple
                value={cast}
                onChange={(e) =>
                  setCast([...e.target.selectedOptions].map((o) => o.value))
                }
              >
                {members.map((m) => (
                  <option key={m.member_id} value={m.member_id}>
                    {m.name} · {m.role}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Approved source image / video
              <select name="source">
                <option value="">No source (image generation only)</option>
                {library.data?.items
                  .filter(
                    (c) =>
                      c.status === "approved" &&
                      c.kind === (role === "lip_sync" ? "video" : "image"),
                  )
                  .map((c) => (
                    <option value={c.id} key={c.id}>
                      {c.details.filename}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Requested video duration
              <select name="duration">
                <option value="5">5 seconds</option>
                <option value="10">10 seconds</option>
              </select>
            </label>
          </div>
          <label>
            Original shot brief
            <textarea name="prompt" minLength={5} maxLength={6000} required />
            <small>
              Language, culture, regional context, artist instructions and the
              song brief are included automatically. Describe any extra
              clothing, background, seating or mood preferences here.
            </small>
          </label>
          {role === "lip_sync" && (
            <div className="form-row">
              <label>
                Correct on-screen singer
                <select name="singer" required>
                  <option value="">Choose singer</option>
                  {members.map((m) => (
                    <option value={m.member_id} key={m.member_id}>
                      {m.name}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Approved vocal song-version ID
                <input
                  name="vocal"
                  required
                  placeholder="A separately approved vocal track"
                />
              </label>
              <label>
                Vocal segment start (seconds)
                <input
                  name="audio-start"
                  type="number"
                  min="0"
                  max="1800"
                  step="0.001"
                  defaultValue="0"
                />
              </label>
              <label>
                Video segment start (seconds)
                <input
                  name="video-start"
                  type="number"
                  min="0"
                  max="1800"
                  step="0.001"
                  defaultValue="0"
                />
              </label>
            </div>
          )}
          <label>
            Generation rights / licensing evidence
            <textarea name="license" minLength={5} maxLength={4000} required />
          </label>
          <Button disabled={change.isPending || !lookId}>
            Propose visual generation
          </Button>
        </form>
        {requests.data?.map((r) => (
          <article className="reference-card" key={r.id}>
            <strong>
              {r.role} · {r.provider.platform} · {r.status}
            </strong>
            <p>
              {r.provider.model} · Estimate {usd(r.estimate_microusd)} ·{" "}
              {r.actual_microusd === null
                ? "Invoice reconciliation pending"
                : `Verified charge ${usd(r.actual_microusd)}`}
            </p>
            <p>{r.payload.prompt}</p>
            <small>
              Request {r.id} ·{" "}
              {r.role === "image"
                ? "One image"
                : `${r.payload.duration_seconds}-second segment`}{" "}
              · {r.payload.member_ids.length} cast references
              {r.payload.shot_number ? ` · Shot ${r.payload.shot_number}` : ""}
            </small>
            {r.payload.source_clip_id && (
              <p>
                Approved source:{" "}
                {library.data?.items.find(
                  (c) => c.id === r.payload.source_clip_id,
                )?.details.filename || r.payload.source_clip_id}
              </p>
            )}
            <p>Rights evidence: {r.payload.license_evidence}</p>
            {r.error && <p role="status">{r.error}</p>}
            {r.status === "proposed" && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  change.mutate({
                    path: `/media-generation/${r.id}/approve`,
                    body: {
                      acknowledge_paid_operation: true,
                      acknowledge_external_transfer: true,
                    },
                  });
                }}
              >
                <label className="check-label">
                  <input type="checkbox" required />I approve the paid estimate
                  and sending the selected references/media to this provider.
                </label>
                <Button disabled={change.isPending}>
                  Approve paid visual generation
                </Button>
              </form>
            )}
            {r.status === "needs_reconciliation" &&
              r.provider_job_id &&
              r.provider.platform === "fal" && (
                <Button
                  variant="outline"
                  disabled={change.isPending}
                  onClick={() =>
                    change.mutate({ path: `/media-generation/${r.id}/resume` })
                  }
                >
                  Resume existing fal task
                </Button>
              )}
            {["sent", "succeeded", "needs_reconciliation"].includes(
              r.status,
            ) && (
              <details>
                <summary>Reconcile visual generation billing</summary>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const f = new FormData(e.currentTarget);
                    change.mutate({
                      path: `/media-generation/${r.id}/reconcile`,
                      body: {
                        actual_microusd: Math.round(
                          Number(f.get("cost")) * 1e6,
                        ),
                        evidence: f.get("evidence"),
                      },
                    });
                  }}
                >
                  <label>
                    Verified actual charge (USD)
                    <input
                      name="cost"
                      type="number"
                      min="0"
                      step="0.000001"
                      required
                    />
                  </label>
                  <label>
                    Provider invoice evidence
                    <input
                      name="evidence"
                      minLength={10}
                      maxLength={4000}
                      required
                    />
                  </label>
                  <Button disabled={change.isPending}>
                    Record billing reconciliation
                  </Button>
                </form>
              </details>
            )}
          </article>
        ))}
      </section>
      <section className="panel direction-panel">
        <h2>Link approved master or vocal/stem audio</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            change.mutate({
              path: `/productions/${productionId}/media/audio-source`,
              body: {
                song_version_id: new FormData(e.currentTarget).get("version"),
              },
            });
          }}
        >
          <label>
            Approved song-version ID
            <input name="version" required />
          </label>
          <Button disabled={change.isPending}>
            Add approved audio to media library
          </Button>
        </form>
      </section>
      <section className="panel direction-panel">
        <h2>Coarse recorded-camera synchronization</h2>
        <p>
          Compares recorded audio envelopes. Suggestions are uncertain and need
          manual, frame-level correction in the timeline; generated audio is
          never presented as real-concert evidence.
        </p>
        <form
          onSubmit={async (e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            try {
              setSyncResult(
                await api(`/productions/${productionId}/media/sync`, {
                  method: "POST",
                  body: JSON.stringify({
                    reference_clip_id: f.get("reference"),
                    target_clip_id: f.get("target"),
                  }),
                }),
              );
            } catch (e) {
              setError(e);
            }
          }}
        >
          <div className="form-row">
            <label>
              Sync reference
              <select name="reference" required>
                {library.data?.items
                  .filter(
                    (c) =>
                      c.origin === "recorded" && c.details.report?.has_audio,
                  )
                  .map((c) => (
                    <option value={c.id} key={c.id}>
                      {c.details.camera_label || c.details.filename}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Sync target
              <select name="target" required>
                {library.data?.items
                  .filter(
                    (c) =>
                      c.origin === "recorded" && c.details.report?.has_audio,
                  )
                  .map((c) => (
                    <option value={c.id} key={c.id}>
                      {c.details.camera_label || c.details.filename}
                    </option>
                  ))}
              </select>
            </label>
          </div>
          <Button>Suggest camera offset</Button>
        </form>
        {syncResult && (
          <p role="status">
            Suggested target shift: {syncResult.offset_seconds ?? "Unknown"}{" "}
            seconds · Confidence {syncResult.confidence} · Manual confirmation
            required.
          </p>
        )}
      </section>
      <section className="panel direction-panel">
        <h2>Production media library</h2>
        <label>
          Search production media
          <input
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setOffset(0);
            }}
          />
        </label>
        <div className="media-grid">
          {library.data?.items.map((c) => (
            <article className="media-card" key={c.id}>
              {c.poster_asset_id && (
                <img
                  src={mediaUrl(c.id, true)}
                  alt={`Poster for ${c.details.filename}`}
                />
              )}
              <h3>{c.details.filename}</h3>
              <span className="badge">
                {c.kind} · {c.origin} · {c.status}
              </span>
              <small className="mono">Media ID: {c.id}</small>
              {c.details.report && (
                <p>
                  {c.details.report.width || "Audio"}
                  {c.details.report.height
                    ? ` × ${c.details.report.height}`
                    : ""}{" "}
                  ·{" "}
                  {c.kind === "image"
                    ? "Still image"
                    : `${c.details.report.duration_seconds.toFixed(2)} s`}{" "}
                  · {c.details.camera_label || "No camera label"}
                </p>
              )}
              {c.details.report?.embedded_timecode && (
                <p>Embedded timecode: {c.details.report.embedded_timecode}</p>
              )}
              {c.proxy_asset_id &&
                (c.kind === "video" ? (
                  <video
                    controls
                    preload="metadata"
                    src={mediaUrl(c.id)}
                    aria-label={`Proxy ${c.details.filename}`}
                  />
                ) : c.kind === "audio" ? (
                  <audio controls preload="metadata" src={mediaUrl(c.id)} />
                ) : null)}
              {c.asset_id && (
                <a className="button button-outline" href={originalUrl(c.id)}>
                  Download original
                </a>
              )}
              {c.status === "processing" && (
                <p role="status">
                  Inspection and proxy generation queued.{" "}
                  <Link to="/jobs">View jobs</Link>
                </p>
              )}
              {c.status === "rejected" && (
                <p role="status">
                  Media processing failed. Check the original format, limits or
                  worker job.
                </p>
              )}
              {c.status === "uploading" && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    uploading.mutate({
                      form: new FormData(e.currentTarget),
                      resume: c.id,
                    });
                  }}
                >
                  <label>
                    Resume original upload
                    <input name="file" type="file" required />
                  </label>
                  <Button disabled={uploading.isPending}>
                    Resume this take
                  </Button>
                </form>
              )}
              <details>
                <summary>Rights, continuity and review</summary>
                <p>License: {c.details.license_evidence}</p>
                <p>
                  Venue: {c.details.venue_release || "Generated environment"}
                </p>
                <p>
                  Performer release:{" "}
                  {c.details.performer_release ||
                    "Approved identity references and generation rights evidence"}
                </p>
                <p>
                  Resolution origin:{" "}
                  {c.details.resolution_origin || "Not independently verified"}.
                  Pixel dimensions do not prove native capture.
                </p>
                <p>{c.details.capture_notes}</p>
                {c.status === "draft" && (
                  <form
                    onSubmit={(e) => {
                      e.preventDefault();
                      const f = new FormData(e.currentTarget);
                      change.mutate({
                        path: `/media/${c.id}/approve`,
                        body: {
                          identity_checked: true,
                          rights_checked: true,
                          review_note: f.get("note"),
                          lip_sync_reviewed: f.get("lip") === "on",
                        },
                      });
                    }}
                  >
                    <label className="check-label">
                      <input type="checkbox" required />I checked the performer
                      identity, costume, instruments and stage.
                    </label>
                    <label className="check-label">
                      <input type="checkbox" required />I checked rights and
                      release evidence.
                    </label>
                    {c.details.generation_role === "lip_sync" && (
                      <label className="check-label">
                        <input name="lip" type="checkbox" required />I reviewed
                        the correct singer, vocal segment and lip alignment.
                      </label>
                    )}
                    <label>
                      Media review note
                      <input
                        name="note"
                        minLength={10}
                        maxLength={4000}
                        required
                      />
                    </label>
                    <Button disabled={change.isPending}>
                      Approve media take
                    </Button>
                  </form>
                )}
              </details>
            </article>
          ))}
        </div>
        {library.data && (
          <Pagination
            page={offset / 24}
            total={library.data.total}
            onChange={(p) => setOffset(p * 24)}
          />
        )}
      </section>
    </>
  );
}
