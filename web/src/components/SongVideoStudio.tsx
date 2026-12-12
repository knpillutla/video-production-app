import { SceneFields, readScenes, type SceneValues } from "./SceneFields";
import {
  MotionStoryboard,
  type MotionDetails,
  type StoryShot,
} from "./MotionStoryboard";
import { VFXFields, readVFX, type VFXValues } from "./VFXFields";
import { useCreativeContext } from "./useCreativeContext";
import { useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, useStudio } from "../api";
import { Button, ErrorNotice } from "./ui";
import {
  OVERLAY_POSITIONS,
  OVERLAY_STYLES,
  TitleOverlayPreview,
  useStudioImageBlob,
  type StudioImage,
} from "../pages/Images";
import { DeleteArtifact } from "./DeleteArtifact";
import { downloadFile } from "../pages/Lyrics";
type Video = {
  id: string;
  title: string;
  status: string;
  error: string | null;
  estimate_microusd: number;
  provider: { platform: string; model: string };
  motion?: MotionDetails;
  clips?: { position: number; asset_id: string }[];
  payload: {
    vfx?: VFXValues & { reason: string; cost_note: string };
    source_video_id?: string;
    timeline?: StoryShot[];
    options: SceneValues & {
      image_count: number;
      resolution: string;
      mood: string;
    };
    duration_seconds: number;
    seconds_per_image: number;
    unit_estimate_microusd: number;
    cost_note: string;
    prompts: string[];
  };
  images: { position: number; asset_id: string }[];
  video_asset_id: string | null;
};
const money = (n: number) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 4,
  }).format(n / 1e6);
function Preview({ video }: { video: Video }) {
  const workspace = useStudio((s) => s.workspace);
  const [url, setUrl] = useState("");
  const [error, setError] = useState<unknown>();
  const [play, setPlay] = useState(false);
  const first = video.images[0]?.asset_id;
  useEffect(() => {
    if (!first) return;
    let alive = true;
    let object = "";
    fetch(`/api/v1/song-videos/${video.id}/media${play ? "" : "?image=0"}`, {
      headers: { "X-Workspace-ID": workspace },
    })
      .then(async (r) => {
        if (!r.ok) throw new Error("Preview unavailable");
        return r.blob();
      })
      .then((blob) => {
        object = URL.createObjectURL(blob);
        if (alive) setUrl(object);
        else URL.revokeObjectURL(object);
      })
      .catch((e) => {
        if (alive) setError(e);
      });
    return () => {
      alive = false;
      if (object) URL.revokeObjectURL(object);
      setUrl("");
    };
  }, [video.id, first, workspace, play]);
  return (
    <>
      <ErrorNotice error={error} />
      {url &&
        (play ? (
          <video
            src={url}
            controls
            style={{ width: "100%", maxHeight: "32rem" }}
          />
        ) : (
          <img
            src={url}
            alt="Generated artwork for the song video"
            style={{ width: "100%", maxHeight: "32rem", objectFit: "contain" }}
          />
        ))}
      {video.video_asset_id && !play && (
        <Button variant="outline" onClick={() => setPlay(true)}>
          Preview full song video
        </Button>
      )}
    </>
  );
}
export default function SongVideoStudio({ songId }: { songId: string }) {
  const context = useCreativeContext(songId);
  const creative = context.data?.plan;
  const cache = useQueryClient();
  const [error, setError] = useState<unknown>();
  const [offset, setOffset] = useState(0);
  const [studioImageId, setStudioImageId] = useState("");
  const [overlayTitle, setOverlayTitle] = useState("");
  const [overlaySubtitle, setOverlaySubtitle] = useState("");
  const [overlayPosition, setOverlayPosition] = useState("bottom_right");
  const [overlayStyle, setOverlayStyle] = useState("clean_modern");
  const libraryImages = useQuery({
    queryKey: ["studio-images", "ready"],
    queryFn: () => api<StudioImage[]>("/studio-images?status=ready"),
  });
  const chosenLibImg = libraryImages.data?.find((i) => i.id === studioImageId) || null;
  const chosenLibBlob = useStudioImageBlob(chosenLibImg?.preview_url);
  const versions = useQuery({
    queryKey: ["song-video-audio", songId],
    queryFn: () =>
      api<{ id: string; version: number; status: string; role: string }[]>(
        `/songs/${songId}/versions`,
      ),
  });
  const videos = useQuery({
    queryKey: ["song-videos", songId, offset],
    queryFn: () => api<Video[]>(`/songs/${songId}/videos?offset=${offset}`),
    refetchInterval: 4000,
  });
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api(path, {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        ...(body ? { body: JSON.stringify(body) } : {}),
      }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["song-videos", songId] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  return (
    <section className="panel direction-panel">
      <h2>Song video · still images & motion</h2>
      <p>
        Create a complete video from an approved song and automatically
        generated artwork. One image stays static throughout the song. Multiple
        images appear in sequence for equal shares of the full duration, with
        optional camera motion, transitions and context-matched VFX. On-screen
        male/female artists are optional and independent of the musical artist.
      </p>
      <ErrorNotice
        error={error || versions.error || videos.error || change.error}
      />
      <form
        key={creative?.id || "manual"}
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          change.mutate({
            path: `/songs/${songId}/videos`,
            body: {
              ...readVFX(f),
              ...readScenes(f),
              song_version_id: f.get("audio"),
              theme: creative?.selection.theme || "",
              subject: creative?.selection.subject || "",
              world: creative?.selection.world || "realistic",
              visual_grandeur: f.get("visual_grandeur"),
              brief_override: f.get("brief_override"),
              image_count: Number(f.get("image_count")),
              image_style: f.get("image_style"),
              style_notes: f.get("style_notes"),
              mood: f.get("mood"),
              culture: f.get("culture"),
              aesthetics: f.get("aesthetics"),
              instructions: f.get("instructions"),
              resolution: f.get("resolution"),
              studio_image_id: studioImageId || null,
              title_overlay_text: overlayTitle,
              title_overlay_subtitle: overlaySubtitle,
              title_overlay_position: overlayPosition,
              title_overlay_style: overlayStyle,
            },
          });
        }}
      >
        <div
          style={{
            padding: "0.85rem",
            borderRadius: "10px",
            border: "1px solid rgba(0,0,0,0.08)",
            background: "rgba(0,0,0,0.02)",
            display: "grid",
            gap: "0.65rem",
            marginBottom: "0.85rem",
          }}
        >
          <strong style={{ fontSize: "0.92rem" }}>
            Reusable title image &amp; native-language song text overlay
          </strong>
          <div className="form-row">
            <label>
              Use saved image from Images library (optional, $0 image cost)
              <select
                value={studioImageId}
                onChange={(e) => setStudioImageId(e.target.value)}
              >
                <option value="">Generate fresh image(s) below</option>
                {libraryImages.data?.map((img) => (
                  <option key={img.id} value={img.id}>
                    {img.title} ({img.style} ? {img.genre})
                  </option>
                ))}
              </select>
            </label>
            <label>
              Song title overlay (any language: Telugu, Hindi, English...)
              <input
                value={overlayTitle}
                onChange={(e) => setOverlayTitle(e.target.value)}
                maxLength={200}
                placeholder="Leave blank for no text overlay"
              />
            </label>
          </div>
          <div className="form-row">
            <label>
              Overlay subtitle (optional)
              <input
                value={overlaySubtitle}
                onChange={(e) => setOverlaySubtitle(e.target.value)}
                maxLength={200}
                placeholder="e.g. Artist or album name"
              />
            </label>
            <label>
              Text placement
              <select
                value={overlayPosition}
                onChange={(e) => setOverlayPosition(e.target.value)}
              >
                {OVERLAY_POSITIONS.map((pos) => (
                  <option key={pos.value} value={pos.value}>
                    {pos.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Typography style
              <select
                value={overlayStyle}
                onChange={(e) => setOverlayStyle(e.target.value)}
              >
                {OVERLAY_STYLES.map((st) => (
                  <option key={st.value} value={st.value}>
                    {st.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          {chosenLibBlob && (
            <div style={{ maxWidth: "560px" }}>
              <TitleOverlayPreview
                src={chosenLibBlob}
                alt={chosenLibImg?.title || "Selected title image"}
                title={overlayTitle}
                subtitle={overlaySubtitle}
                position={overlayPosition}
                style={overlayStyle}
              />
            </div>
          )}
        </div>
        <div className="form-row">
          <label>
            Approved song master
            <select
              key={
                versions.data?.filter(
                  (v) => v.status === "approved" && v.role === "master",
                )[0]?.id || "none"
              }
              name="audio"
              defaultValue={
                versions.data?.filter(
                  (v) => v.status === "approved" && v.role === "master",
                )[0]?.id || ""
              }
              required
            >
              <option value="">Select approved audio</option>
              {versions.data
                ?.filter((v) => v.status === "approved" && v.role === "master")
                .map((v) => (
                  <option value={v.id} key={v.id}>
                    Master version {v.version}
                  </option>
                ))}
            </select>
          </label>
          <label>
            Image count
            <input
              name="image_count"
              type="number"
              min={1}
              max={12}
              defaultValue={creative?.selection.image_count || 1}
              required
            />
          </label>
          <label>
            Image style
            <select
              name="image_style"
              defaultValue={creative?.selection.image_style || "realistic"}
            >
              {[
                ["realistic", "Realistic / cinematic photography"],
                ["animated", "Animated / cartoon stills"],
                ["anime", "Anime"],
                ["3d", "3D render"],
                ["watercolor", "Watercolor"],
                ["oil_painting", "Oil painting"],
                ["digital_art", "Digital art"],
                ["custom", "Custom style"],
              ].map(([key, label]) => (
                <option key={key} value={key}>
                  {label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Song-video mood
            <select
              name="mood"
              defaultValue={creative?.selection.mood || "auto"}
            >
              {[
                "auto",
                "romantic",
                "soulful",
                "melody",
                "folk",
                "devotional",
                "energetic",
                "concert",
                "casual",
              ].map((m) => (
                <option key={m} value={m}>
                  {m === "auto" ? "From song context" : m}
                </option>
              ))}
            </select>
          </label>
          <label>
            Visual grandeur
            <select
              name="visual_grandeur"
              defaultValue={creative?.selection.visual_grandeur || "grand"}
            >
              {["intimate", "cinematic", "grand", "epic"].map((g) => (
                <option key={g} value={g}>
                  {g}
                </option>
              ))}
            </select>
          </label>
          <label>
            Video resolution
            <select
              name="resolution"
              defaultValue={creative?.selection.resolution || "1080p"}
            >
              <option value="1080p">1080p · 16:9</option>
              <option value="4k">4K · 16:9 (scaled where needed)</option>
            </select>
          </label>
        </div>
        <SceneFields values={creative?.selection} />
        <VFXFields values={creative?.selection} />
        <label>
          Culture / regional aesthetics
          <input
            name="culture"
            defaultValue={creative?.selection.culture || ""}
            maxLength={100}
            placeholder="Optional; defaults to the artist’s saved culture"
          />
        </label>
        <label>
          Image style notes
          <input
            name="style_notes"
            maxLength={1500}
            placeholder="Optional: describe your own illustration or photography treatment"
          />
        </label>
        <label>
          Artwork aesthetics
          <textarea
            name="aesthetics"
            maxLength={1500}
            defaultValue="Elegant, artistic, beautiful, bright, cinematic and refined"
          />
        </label>
        <label>
          Image brief — user override
          <textarea
            name="brief_override"
            defaultValue={creative?.effective.image_brief || ""}
            maxLength={6000}
            rows={5}
            placeholder="Optional. Replaces automatic creative defaults. Your generated brief is filled here when using Create song."
          />
        </label>
        <label>
          Additional song-video image instructions
          <textarea
            name="instructions"
            maxLength={6000}
            placeholder="For example: tender romance beside a moonlit lake, elegant architecture, warm luminous colors"
          />
        </label>
        <Button disabled={change.isPending}>
          Plan song video & image cost
        </Button>
        <p>
          Default: 1 image. Choose up to 12. Planning makes no paid request;
          approval generates artwork. Motion formats then stop for storyboard
          review and a separate motion-cost approval. Cinematic shot count
          follows the audio duration; the image count applies to Still and
          Visualizer.
        </p>
      </form>
      <Link to="/lyrics">Workspace spending limit</Link>
      {videos.data?.map((v) => (
        <article key={v.id} className="reference-card">
          <h3>
            {v.payload.options.video_type &&
            v.payload.options.video_type !== "still"
              ? "Motion storyboard"
              : v.payload.options.image_count === 1
                ? "Static-image song video"
                : `${v.payload.options.image_count}-image song video`}{" "}
            · {v.status === "ready" ? "Ready for review" : v.status}
          </h3>
          <p>
            {v.payload.duration_seconds.toFixed(2)} seconds total · about{" "}
            {v.payload.seconds_per_image.toFixed(2)} seconds per image ·{" "}
            {v.payload.options.resolution}
          </p>
          <p>
            {v.images.length} / {v.payload.options.image_count} images ready ·{" "}
            {v.provider.platform} · {v.provider.model}
          </p>
          <p>
            {v.payload.options.image_count} images ×{" "}
            {money(v.payload.unit_estimate_microusd)} ={" "}
            <strong>
              Estimated image reserve {money(v.estimate_microusd)}
            </strong>
          </p>
          <small>{v.payload.cost_note}</small>
          {v.payload.vfx && (
            <p>
              VFX:{" "}
              <strong>{v.payload.vfx.vfx_preset?.replaceAll("_", " ")}</strong>{" "}
              · {v.payload.vfx.vfx_intensity} ·{" "}
              {v.payload.vfx.camera_motion?.replaceAll("_", " ")} ·{" "}
              {v.payload.vfx.image_transition}
              <br />
              {v.payload.vfx.reason}
              <br />
              {v.payload.vfx.cost_note}
            </p>
          )}
          <details>
            <summary>Review image prompts</summary>
            {v.payload.prompts.map((p, i) => (
              <pre
                key={i}
                style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}
              >
                {p}
              </pre>
            ))}
          </details>
          {["approved", "generating", "rendering"].includes(v.status) && (
            <div
              role="status"
              style={{
                padding: "0.7rem",
                borderRadius: "8px",
                background: "rgba(0,0,0,0.035)",
                display: "grid",
                gap: "0.35rem",
              }}
            >
              <strong>
                {v.status === "rendering"
                  ? "Stitching final video & syncing audio..."
                  : v.images.length < v.payload.options.image_count
                    ? `Generating storyboard images: ${v.images.length} / ${v.payload.options.image_count}`
                    : `Generating motion clips: ${v.clips?.length || 0} / ${v.payload.options.image_count}`}
              </strong>
              <progress
                value={
                  v.images.length < v.payload.options.image_count
                    ? v.images.length
                    : v.clips?.length || 0
                }
                max={Math.max(1, v.payload.options.image_count)}
                style={{ width: "100%" }}
              />
            </div>
          )}
          {v.error && (
            <div
              role="alert"
              style={{
                padding: "0.75rem",
                borderRadius: "8px",
                border: "1px solid rgba(200, 40, 40, 0.35)",
                background: "rgba(200, 40, 40, 0.06)",
                display: "grid",
                gap: "0.45rem",
              }}
            >
              <strong style={{ color: "#9c1f1f" }}>Full error details</strong>
              <pre
                style={{
                  margin: 0,
                  whiteSpace: "pre-wrap",
                  overflowWrap: "anywhere",
                  fontSize: "0.84rem",
                  maxHeight: "220px",
                  overflowY: "auto",
                }}
              >
                {v.error}
              </pre>
            </div>
          )}
          {["failed", "needs_reconciliation", "reconciled"].includes(v.status) && (
            <div style={{ display: "flex", gap: "0.6rem", alignItems: "center", flexWrap: "wrap" }}>
              <Button
                disabled={change.isPending}
                onClick={() =>
                  change.mutate({ path: `/song-videos/${v.id}/resume`, body: {} })
                }
              >
                {change.isPending
                  ? "Resuming..."
                  : "Resume missing steps (idempotent)"}
              </Button>
              <small style={{ opacity: 0.72 }}>
                Keeps all {v.images.length} saved image(s) and {v.clips?.length || 0} saved clip(s); generates only what is missing.
              </small>
            </div>
          )}
          {v.payload.timeline &&
          v.payload.options.video_type &&
          v.payload.options.video_type !== "still" ? (
            <MotionStoryboard
              key={v.id + (v.motion?.provider ? "quoted" : "draft")}
              id={v.id}
              status={v.status}
              timeline={v.payload.timeline}
              motion={v.motion || {}}
              imageCount={v.images.length}
              clipCount={v.clips?.length || 0}
              clipPositions={v.clips?.map((c) => c.position) || []}
              allowance={v.payload.options.replacement_allowance_percent}
              pending={change.isPending}
              onChange={(path, body) => change.mutate({ path, body })}
            />
          ) : (
            v.images.length > 0 && <Preview video={v} />
          )}
          {v.status === "proposed" && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                change.mutate({
                  path: `/song-videos/${v.id}/approve`,
                  body: {
                    acknowledge_paid_operation: true,
                    acknowledge_external_transfer: true,
                    rights_reviewed: true,
                  },
                });
              }}
            >
              <label>
                <input type="checkbox" required />I approve the displayed paid
                image generation.
              </label>
              <label>
                <input type="checkbox" required />I approve sending the song
                context and instructions to this provider.
              </label>
              <label>
                <input type="checkbox" required />I reviewed the song and
                artwork usage rights.
              </label>
              <Button disabled={change.isPending}>
                Approve images & create song video
              </Button>
            </form>
          )}
          {v.images.length === v.payload.options.image_count &&
            ["ready", "failed"].includes(v.status) && (
              <details>
                <summary>Add or change VFX using saved images</summary>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    change.mutate({
                      path: "/song-videos/" + v.id + "/effects",
                      body: readVFX(new FormData(e.currentTarget)),
                    });
                  }}
                >
                  <VFXFields
                    values={{
                      ...v.payload.vfx,
                      video_type: v.payload.options.video_type,
                    }}
                  />
                  <p>
                    Creates a new video rendition using the saved images and
                    audio. No paid image generation.
                  </p>
                  <Button disabled={change.isPending}>
                    Render VFX with saved images
                  </Button>
                </form>
              </details>
            )}
          {v.video_asset_id &&
            v.payload.options.video_type &&
            v.payload.options.video_type !== "still" && <Preview video={v} />}
          {v.video_asset_id && (
            <Button
              onClick={() =>
                downloadFile(
                  `/song-videos/${v.id}/media?download=true`,
                  `${v.id}.mp4`,
                ).catch(setError)
              }
            >
              Download song video MP4
            </Button>
          )}
          {["failed", "needs_reconciliation"].includes(v.status) && (
            <Button
              variant="outline"
              disabled={change.isPending}
              onClick={() =>
                change.mutate({ path: `/song-videos/${v.id}/resume` })
              }
            >
              Resume saved images / local render
            </Button>
          )}
          {["needs_reconciliation", "ready", "failed"].includes(v.status) && (
            <details>
              <summary>Reconcile actual image charges</summary>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const f = new FormData(e.currentTarget);
                  change.mutate({
                    path: `/song-videos/${v.id}/reconcile`,
                    body: {
                      actual_microusd: Math.round(Number(f.get("cost")) * 1e6),
                      evidence: f.get("evidence"),
                    },
                  });
                }}
              >
                <label>
                  Actual total image cost (USD)
                  <input
                    name="cost"
                    type="number"
                    min="0"
                    step="0.000001"
                    required
                  />
                </label>
                <label>
                  Provider billing evidence
                  <textarea
                    name="evidence"
                    minLength={10}
                    maxLength={4000}
                    required
                  />
                </label>
                <Button disabled={change.isPending}>Save actual charges</Button>
              </form>
            </details>
          )}
          <DeleteArtifact kind="song-videos" id={v.id} />
        </article>
      ))}
      <div className="direction-actions">
        <Button
          variant="ghost"
          disabled={!offset}
          onClick={() => setOffset(Math.max(0, offset - 12))}
        >
          Newer song videos
        </Button>
        <Button
          variant="ghost"
          disabled={(videos.data?.length || 0) < 12}
          onClick={() => setOffset(offset + 12)}
        >
          Older song videos
        </Button>
      </div>
    </section>
  );
}

