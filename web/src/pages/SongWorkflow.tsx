import { useEffect, useRef, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  AlertTriangle,
  ArrowRight,
  CheckCircle2,
  ChevronLeft,
  ChevronRight,
  Circle,
  Copy,
  Download,
  FileText,
  Image,
  Layers,
  Loader2,
  Maximize2,
  Mic,
  Minimize2,
  Music2,
  Pencil,
  Play,
  Repeat,
  RotateCcw,
  Square,
  Trash2,
  Upload,
  Video,
  X,
  Youtube,
} from "lucide-react";
import { api, useStudio, type Page } from "../api";
import { CharacterCastingPanel } from "../components/CharacterCastingPanel";
import { Button, ErrorNotice, PageHeading, Pagination } from "../components/ui";
import { DeleteArtifact } from "../components/DeleteArtifact";
import { downloadFile } from "./Lyrics";

type Song = {
  id: string;
  title: string;
  language: string;
  production_minutes?: number | null;
  stages_completed?: number | null;
  stages_total?: number | null;
  progress_pct?: number | null;
  production_status?: string | null;
};
type Artifact = {
  id: string;
  label: string;
  kind: string;
  status: string;
  data: unknown;
  media_url?: string;
  media_type?: string;
  filename?: string;
  size?: number;
  source?: string;
  href?: string;
  youtube_url?: string;
  youtube_id?: string;
  retry_url?: string;
  retry_body?: Record<string, unknown>;
  delete_url?: string;
};
type PipelineStep = {
  step: number;
  key: string;
  label: string;
  status: string;
  model?: string;
  started_at?: string;
  finished_at?: string;
  duration_seconds?: number | null;
  estimated_max_seconds?: number | null;
  input_tokens?: number;
  output_tokens?: number;
  summary?: string;
  output?: unknown;
  error?: string;
};
type PlannedShot = {
  position: number;
  label: string;
  fal_model: string;
  duration_seconds: number;
  pacing_zone?: string;
  motion_prompt?: string;
  chain_to_next?: boolean;
  generated: boolean;
};
type Stage = {
  key: string;
  label: string;
  complete: boolean;
  skipped?: boolean;
  duration_minutes?: number | null;
  pipeline_steps?: PipelineStep[];
  planned_shots?: PlannedShot[];
  planned_choreo_cuts?: Array<Record<string, unknown>>;
  artifacts: Artifact[];
};

function estimateShotPricing(
  plannedModel: string,
  durationSec: number,
  pacingZone: string,
  motionPrompt: string,
  engineOverride: "auto" | "local_vastai" | "omni12" | "hybrid" | "veo31" | "kling25",
  keyframeChain: boolean,
): { modelLabel: string; billableSec: number; costUsd: number; isVeo: boolean; isDrone: boolean } {
  let m = plannedModel || "local-vastai/ltx2.5";
  if (m !== "local-perspective-drone") {
    if (engineOverride === "local_vastai" || engineOverride === "auto") {
      m = "local-vastai/ltx2.5";
    } else if (engineOverride === "omni12") {
      m = "gemini-omni-1.2-flash";
    } else if (engineOverride === "veo31") {
      m = "fal-ai/veo3.1/fast/image-to-video";
    } else if (engineOverride === "kling25") {
      m = "fal-ai/kling-video/v2.5-turbo/pro/image-to-video";
    } else if (engineOverride === "hybrid") {
      const low = (motionPrompt || "").toLowerCase();
      const isHero =
        pacingZone === "climax" ||
        /(dive|clash|strike|sword|battle|attack|spiral|swoop|explosion|impact|chase|aerial)/.test(low);
      m = isHero
        ? "fal-ai/veo3.1/fast/image-to-video"
        : "fal-ai/kling-video/v2.5-turbo/pro/image-to-video";
    }
  }
  if (m === "local-perspective-drone") {
    return { modelLabel: "Local Drone", billableSec: durationSec || 5, costUsd: 0, isVeo: false, isDrone: true };
  }
  if (m.includes("local-vastai") || m.includes("ltx")) {
    const billable = Math.max(1, Math.min(15, Math.round(durationSec || 6)));
    return {
      modelLabel: "LTX-2.5 (Vast.ai)",
      billableSec: billable,
      costUsd: 0,
      isVeo: false,
      isDrone: false,
    };
  }
  if (m.includes("omni")) {
    const billable = Math.max(3, Math.min(15, Math.round(durationSec || 5)));
    return {
      modelLabel: keyframeChain ? "Omni 1.2 Chain" : "Omni 1.2 Flash",
      billableSec: billable,
      costUsd: Number((billable * 0.07).toFixed(2)),
      isVeo: false,
      isDrone: false,
    };
  }
  if (m.includes("veo3.1")) {
    const billable = durationSec <= 4 ? 4 : durationSec <= 6 ? 6 : 8;
    return {
      modelLabel: keyframeChain ? "Veo 3.1 Chain" : "Veo 3.1 Fast",
      billableSec: billable,
      costUsd: Number((billable * 0.1).toFixed(2)),
      isVeo: true,
      isDrone: false,
    };
  }
  if (m.includes("v2.1")) {
    const billable = durationSec >= 8 ? 10 : 5;
    return {
      modelLabel: "Kling 2.1 Std",
      billableSec: billable,
      costUsd: Number((billable * 0.056).toFixed(2)),
      isVeo: false,
      isDrone: false,
    };
  }
  const billable = durationSec >= 8 ? 10 : 5;
  return {
    modelLabel: keyframeChain ? "Kling 2.5 Chain" : "Kling 2.5 Pro",
    billableSec: billable,
    costUsd: Number((billable * 0.07).toFixed(2)),
    isVeo: false,
    isDrone: false,
  };
}
type Workflow = { song: Song; total_minutes?: number | null; stages: Stage[] };

const icons: Record<string, typeof FileText> = {
  song: FileText,
  images: Image,
  audio: Music2,
  tts: Mic,
  video: Video,
  lipsync: Mic,
  assemble: Layers,
  extended: Repeat,
  youtube: Youtube,
};

const ACTIVE_STATUSES = new Set([
  "running",
  "queued",
  "generating",
  "rendering",
  "approved",
  "sent",
  "submitted",
  "pending",
  "polling",
  "processing",
  "uploading",
]);

function extractError(artifact: Artifact): string {
  if (artifact.data && typeof artifact.data === "object") {
    const rec = artifact.data as Record<string, unknown>;
    if (typeof rec.error === "string" && rec.error.trim()) return rec.error.trim();
    if (typeof rec.message === "string" && artifact.status === "failed" && rec.message.trim()) {
      return rec.message.trim();
    }
  }
  return "";
}

function YouTubePackageCard({ pkg }: { pkg: Record<string, unknown> }) {
  const [copiedKey, setCopiedKey] = useState("");
  const copyText = (key: string, value: string) => {
    navigator.clipboard?.writeText(value).then(() => {
      setCopiedKey(key);
      window.setTimeout(() => setCopiedKey((c) => (c === key ? "" : c)), 1800);
    }).catch(() => { });
  };

  const primaryTitle = String(pkg.primary_title || "");
  const titleCandidates = Array.isArray(pkg.title_candidates) ? pkg.title_candidates.map(String) : [];
  const description = String(pkg.description || "");
  const tags = Array.isArray(pkg.tags) ? pkg.tags.map(String) : [];
  const tagsJoined = tags.join(", ");
  const pinnedComment = String(pkg.pinned_comment || "");
  const thumbConcepts = Array.isArray(pkg.thumbnail_concepts) ? pkg.thumbnail_concepts.map(String) : [];
  const shortsTitle = String(pkg.shorts_title || "");
  const shortsDesc = String(pkg.shorts_description || "");
  const shortsTags = Array.isArray(pkg.shorts_tags) ? pkg.shorts_tags.map(String) : [];
  const uploadVideos = Array.isArray(pkg.upload_videos)
    ? (pkg.upload_videos as Array<{ label: string; kind: string; asset_id: string; download_url: string }>)
    : [];

  return (
    <div style={{ display: "grid", gap: "1rem", marginTop: "0.75rem" }}>
      {uploadVideos.length > 0 && (
        <div style={{ padding: "0.85rem", borderRadius: "10px", background: "rgba(79,119,45,0.08)", border: "1px solid rgba(79,119,45,0.28)", display: "grid", gap: "0.55rem" }}>
          <strong style={{ fontSize: "0.92rem" }}>Choose video to upload to YouTube (4K Master, Extended Broadcast, or 9:16 Short)</strong>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            {uploadVideos.map((v) => (
              <Button
                key={v.asset_id}
                variant={v.kind === "extended_broadcast" ? "default" : "outline"}
                onClick={() =>
                  downloadFile(
                    `${v.download_url}${v.download_url.includes("?") ? "&" : "?"}download=true`,
                    `${v.kind}-${v.asset_id.slice(0, 8)}.mp4`,
                  ).catch(() => { })
                }
              >
                <Download size={14} />
                Download {v.label}
              </Button>
            ))}
            <Link className="button button-outline" to="/youtube">
              <Youtube size={14} />
              Manage YouTube Channels
            </Link>
          </div>
        </div>
      )}

      <div style={{ padding: "0.85rem", borderRadius: "10px", border: "1px solid rgba(0,0,0,0.12)", display: "grid", gap: "0.5rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
          <strong>Recommended Title ({primaryTitle.length}/100)</strong>
          <Button variant="outline" onClick={() => copyText("title", primaryTitle)}>
            <Copy size={13} /> {copiedKey === "title" ? "Copied!" : "Copy title"}
          </Button>
        </div>
        <div style={{ fontSize: "1.02rem", fontWeight: 600 }}>{primaryTitle}</div>
        {titleCandidates.length > 1 && (
          <div style={{ display: "grid", gap: "0.35rem", marginTop: "0.25rem" }}>
            <span style={{ fontSize: "0.78rem", opacity: 0.72 }}>Alternative high-CTR title options:</span>
            {titleCandidates.map((t, idx) => (
              <div key={idx} style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", fontSize: "0.86rem", padding: "0.35rem 0.5rem", borderRadius: "6px", background: "rgba(0,0,0,0.03)" }}>
                <span>{t}</span>
                <button
                  type="button"
                  onClick={() => copyText(`t-${idx}`, t)}
                  style={{ border: "1px solid rgba(0,0,0,0.16)", borderRadius: "6px", background: "#fff", padding: "0.2rem 0.5rem", cursor: "pointer", fontSize: "0.75rem", flexShrink: 0 }}
                >
                  {copiedKey === `t-${idx}` ? "Copied" : "Copy"}
                </button>
              </div>
            ))}
          </div>
        )}
      </div>

      <div style={{ padding: "0.85rem", borderRadius: "10px", border: "1px solid rgba(0,0,0,0.12)", display: "grid", gap: "0.45rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
          <strong>SEO Description ({description.length}/5000)</strong>
          <Button variant="outline" onClick={() => copyText("desc", description)}>
            <Copy size={13} /> {copiedKey === "desc" ? "Copied!" : "Copy description"}
          </Button>
        </div>
        <pre style={{ margin: 0, whiteSpace: "pre-wrap", fontFamily: "inherit", fontSize: "0.86rem", lineHeight: 1.45, maxHeight: "260px", overflowY: "auto", padding: "0.6rem", borderRadius: "6px", background: "rgba(0,0,0,0.03)" }}>
          {description}
        </pre>
      </div>

      <div style={{ padding: "0.85rem", borderRadius: "10px", border: "1px solid rgba(0,0,0,0.12)", display: "grid", gap: "0.45rem" }}>
        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
          <strong>YouTube Tags ({tags.length} tags · {tagsJoined.length}/500 chars)</strong>
          <Button variant="outline" onClick={() => copyText("tags", tagsJoined)}>
            <Copy size={13} /> {copiedKey === "tags" ? "Copied!" : "Copy all tags"}
          </Button>
        </div>
        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.35rem" }}>
          {tags.map((tag, idx) => (
            <span key={idx} className="badge" style={{ fontSize: "0.78rem" }}>{tag}</span>
          ))}
        </div>
      </div>

      {pinnedComment && (
        <div style={{ padding: "0.85rem", borderRadius: "10px", border: "1px solid rgba(0,0,0,0.12)", display: "grid", gap: "0.4rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
            <strong>Pinned Comment (Retention & Engagement Hook)</strong>
            <Button variant="outline" onClick={() => copyText("pin", pinnedComment)}>
              <Copy size={13} /> {copiedKey === "pin" ? "Copied!" : "Copy comment"}
            </Button>
          </div>
          <p style={{ margin: 0, fontSize: "0.88rem" }}>{pinnedComment}</p>
        </div>
      )}

      {thumbConcepts.length > 0 && (
        <div style={{ padding: "0.85rem", borderRadius: "10px", border: "1px solid rgba(0,0,0,0.12)", display: "grid", gap: "0.4rem" }}>
          <strong>High-CTR Thumbnail Text Overlay Ideas</strong>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            {thumbConcepts.map((c, idx) => (
              <span key={idx} className="badge" style={{ background: "rgba(217,119,6,0.14)", color: "#92400e", fontWeight: 700, padding: "0.3rem 0.65rem" }}>{c}</span>
            ))}
          </div>
        </div>
      )}

      {shortsTitle && (
        <div style={{ padding: "0.85rem", borderRadius: "10px", border: "1px solid rgba(0,0,0,0.12)", background: "rgba(220,38,38,0.04)", display: "grid", gap: "0.5rem" }}>
          <strong>YouTube Short (9:16 Vertical) Metadata</strong>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
            <span style={{ fontWeight: 600 }}>{shortsTitle}</span>
            <Button variant="outline" onClick={() => copyText("sh-title", shortsTitle)}>
              <Copy size={13} /> {copiedKey === "sh-title" ? "Copied!" : "Copy Short title"}
            </Button>
          </div>
          {shortsDesc && (
            <div style={{ display: "grid", gap: "0.35rem" }}>
              <pre style={{ margin: 0, whiteSpace: "pre-wrap", fontFamily: "inherit", fontSize: "0.84rem" }}>{shortsDesc}</pre>
              <div>
                <Button variant="outline" onClick={() => copyText("sh-desc", shortsDesc)}>
                  <Copy size={13} /> {copiedKey === "sh-desc" ? "Copied!" : "Copy Short caption"}
                </Button>
              </div>
            </div>
          )}
          {shortsTags.length > 0 && (
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
              <span style={{ fontSize: "0.8rem", opacity: 0.78 }}>{shortsTags.join(", ")}</span>
              <Button variant="outline" onClick={() => copyText("sh-tags", shortsTags.join(", "))}>
                <Copy size={13} /> {copiedKey === "sh-tags" ? "Copied!" : "Copy Short tags"}
              </Button>
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ArtifactPreview({
  artifact,
  songId,
  sourceImage,
  onPrev,
  onNext,
  positionLabel,
  onOpenPopup,
}: {
  artifact: Artifact;
  songId: string;
  sourceImage?: Artifact;
  onPrev?: () => void;
  onNext?: () => void;
  positionLabel?: string;
  onOpenPopup?: () => void;
}) {
  const sourceImageUrl = useArtifactBlobUrl(
    artifact.kind === "video" ? sourceImage?.media_url : undefined,
  );
  const workspace = useStudio((s) => s.workspace);
  const cache = useQueryClient();
  const [url, setUrl] = useState("");
  const retryStep = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: Record<string, unknown> }) =>
      api(path, {
        method: "POST",
        ...(body && Object.keys(body).length > 0 ? { body: JSON.stringify(body) } : {}),
      }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
      cache.invalidateQueries({ queryKey: ["workflow-songs"] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const deleteItem = useMutation({
    mutationFn: (path: string) => api(path, { method: "DELETE" }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const [error, setError] = useState<unknown>();
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    setUrl("");
    setError(undefined);
    if (!artifact.media_url) {
      setLoading(false);
      return;
    }
    if (artifact.kind === "video") {
      const sep = artifact.media_url.includes("?") ? "&" : "?";
      setUrl(`/api/v1${artifact.media_url}${sep}workspace_id=${encodeURIComponent(workspace)}`);
      setLoading(false);
      return;
    }
    const controller = new AbortController();
    let current = "";
    let active = true;
    setLoading(true);
    fetch("/api/v1" + artifact.media_url, {
      headers: { "X-Workspace-ID": workspace },
      signal: controller.signal,
    })
      .then(async (r) => {
        if (!r.ok)
          throw new Error(
            "Could not load the artifact preview. The file may have been removed.",
          );
        return r.blob();
      })
      .then((blob) => {
        current = URL.createObjectURL(blob);
        if (active) setUrl(current);
        else URL.revokeObjectURL(current);
      })
      .catch((e) => {
        if (active && e.name !== "AbortError") setError(e);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
      controller.abort();
      if (current) URL.revokeObjectURL(current);
    };
  }, [artifact.media_url, workspace]);

  const youtube =
    artifact.kind === "youtube" &&
    artifact.youtube_id &&
    /^[A-Za-z0-9_-]{11}$/.test(artifact.youtube_id);
  const artifactError = extractError(artifact);
  const isRunning = ACTIVE_STATUSES.has(artifact.status);
  const isFailed =
    artifact.status === "failed" ||
    artifact.status === "needs_reconciliation" ||
    !!artifactError;

  return (
    <section
      className="panel song-artifact-preview"
      aria-label="Artifact preview"
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
        <p className="eyebrow" style={{ margin: 0 }}>
          ARTIFACT PREVIEW{positionLabel ? ` · ${positionLabel}` : ""}
        </p>
        <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
          {onPrev && (
            <Button variant="outline" onClick={onPrev} aria-label="Previous item">
              <ChevronLeft size={15} />
              Prev
            </Button>
          )}
          {onNext && (
            <Button variant="outline" onClick={onNext} aria-label="Next item">
              Next
              <ChevronRight size={15} />
            </Button>
          )}
          {onOpenPopup && (
            <Button variant="outline" onClick={onOpenPopup} aria-label="Open full screen popup">
              <Maximize2 size={14} />
              Popup
            </Button>
          )}
        </div>
      </div>
      <h2>{artifact.label}</h2>
      <p>
        <span className="badge">{artifact.status.replaceAll("_", " ")}</span>
        {artifact.source && ` · ${artifact.source}`}
      </p>

      {isRunning && (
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
            Step in progress ({artifact.status.replaceAll("_", " ")}
            {typeof (artifact.data as Record<string, unknown> | null)?.progress_pct === "number"
              ? ` · ${(artifact.data as Record<string, unknown>).progress_pct}%`
              : ""})...
          </strong>
          {typeof (artifact.data as Record<string, unknown> | null)?.progress_pct === "number" ? (
            <progress value={Number((artifact.data as Record<string, unknown>).progress_pct)} max={100} style={{ width: "100%" }} />
          ) : (
            <progress style={{ width: "100%" }} />
          )}
        </div>
      )}

      {isFailed && (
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
              maxHeight: "240px",
              overflowY: "auto",
            }}
          >
            {artifactError ||
              "This step failed. Open the step workspace below to fix configuration or retry."}
          </pre>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            {artifact.retry_url && (
              <Button
                disabled={retryStep.isPending}
                onClick={() => retryStep.mutate({ path: artifact.retry_url!, body: artifact.retry_body })}
              >
                <RotateCcw size={14} />
                {retryStep.isPending ? "Resuming..." : "Retry / Resume step now"}
              </Button>
            )}
            <Link
              className="button button-outline"
              to={artifact.href || `/songs/${songId}`}
            >
              <Play size={14} />
              Open step workspace
            </Link>
          </div>
        </div>
      )}

      <ErrorNotice error={error || retryStep.error || deleteItem.error} />
      {loading && <p role="status">Loading artifact...</p>}
      {url && artifact.kind === "image" && (
        <img src={url} alt={artifact.label} />
      )}
      {url && artifact.kind === "audio" && (
        <audio controls src={url} aria-label={artifact.label} />
      )}
      {artifact.kind === "video" && sourceImage && (
        <div
          style={{
            display: "flex",
            alignItems: "center",
            gap: "0.85rem",
            padding: "0.6rem 0.75rem",
            borderRadius: "10px",
            border: "1px solid rgba(0,0,0,0.12)",
            background: "rgba(0,0,0,0.025)",
            marginBottom: "0.65rem",
            flexWrap: "wrap",
          }}
        >
          <div
            style={{
              width: "160px",
              aspectRatio: "16 / 9",
              borderRadius: "7px",
              overflow: "hidden",
              background: "rgba(0,0,0,0.08)",
              flexShrink: 0,
              display: "grid",
              placeItems: "center",
            }}
          >
            {sourceImageUrl ? (
              <img
                src={sourceImageUrl}
                alt={sourceImage.label}
                style={{ width: "100%", height: "100%", objectFit: "cover", margin: 0 }}
              />
            ) : (
              <Image size={20} style={{ opacity: 0.45 }} />
            )}
          </div>
          <div style={{ display: "grid", gap: "0.2rem" }}>
            <span style={{ fontSize: "0.72rem", fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.06em", opacity: 0.65 }}>
              Original source image
            </span>
            <strong style={{ fontSize: "0.92rem" }}>{sourceImage.label}</strong>
            <span style={{ fontSize: "0.8rem", opacity: 0.72 }}>
              This video clip was animated directly from this still frame.
            </span>
          </div>
        </div>
      )}
      {url && artifact.kind === "video" && (
        <div style={{ position: "relative", display: "grid", placeItems: "center" }}>
          {onPrev && (
            <button
              type="button"
              aria-label="Previous video"
              onClick={onPrev}
              style={{
                position: "absolute",
                left: "0.55rem",
                top: "50%",
                transform: "translateY(-50%)",
                zIndex: 4,
                width: "40px",
                height: "40px",
                borderRadius: "50%",
                border: "1px solid rgba(255,255,255,0.32)",
                background: "rgba(20,23,28,0.78)",
                color: "#fff",
                display: "grid",
                placeItems: "center",
                cursor: "pointer",
              }}
            >
              <ChevronLeft size={22} />
            </button>
          )}
          <video
            key={artifact.id}
            controls
            preload="metadata"
            src={url}
            aria-label={artifact.label}
            onLoadedMetadata={(e) => {
              const v = e.currentTarget;
              if (v.currentTime === 0 && Number.isFinite(v.duration) && v.duration > 2.5) {
                v.currentTime = 1.5;
              }
            }}
            style={{ width: "100%" }}
          />
          {onNext && (
            <button
              type="button"
              aria-label="Next video"
              onClick={onNext}
              style={{
                position: "absolute",
                right: "0.55rem",
                top: "50%",
                transform: "translateY(-50%)",
                zIndex: 4,
                width: "40px",
                height: "40px",
                borderRadius: "50%",
                border: "1px solid rgba(255,255,255,0.32)",
                background: "rgba(20,23,28,0.78)",
                color: "#fff",
                display: "grid",
                placeItems: "center",
                cursor: "pointer",
              }}
            >
              <ChevronRight size={22} />
            </button>
          )}
        </div>
      )}
      {youtube && (
        <iframe
          title="YouTube video preview"
          src={`https://www.youtube-nocookie.com/embed/${artifact.youtube_id}`}
          allowFullScreen
          loading="lazy"
        />
      )}

      <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
        {artifact.media_url && (
          <Button
            variant="outline"
            onClick={() =>
              downloadFile(
                `${artifact.media_url}${(artifact.media_url || "").includes("?") ? "&" : "?"}download=true`,
                artifact.filename ||
                `${artifact.id}.${artifact.kind === "image" ? "png" : artifact.kind === "audio" ? "audio" : artifact.kind === "video" ? "mp4" : "bin"}`,
              ).catch(setError)
            }
          >
            Download artifact
          </Button>
        )}
        {artifact.youtube_url && (
          <a
            className="button button-outline"
            href={artifact.youtube_url}
            target="_blank"
            rel="noreferrer"
          >
            Open on YouTube
          </a>
        )}
        {artifact.href && (
          <Link className="button button-outline" to={artifact.href}>
            Open step workspace
          </Link>
        )}
        {artifact.delete_url && (
          <Button
            variant="outline"
            disabled={deleteItem.isPending}
            onClick={() => deleteItem.mutate(artifact.delete_url!)}
          >
            <Trash2 size={14} />
            {deleteItem.isPending
              ? "Deleting..."
              : "Delete artifact (to recreate)"}
          </Button>
        )}
      </div>

      {Boolean(artifact.data) && typeof artifact.data === "object" && (artifact.data as Record<string, unknown>).artifact_type === "youtube_package" && (
        <YouTubePackageCard pkg={artifact.data as Record<string, unknown>} />
      )}

      {artifact.data !== undefined && artifact.data !== null && (
        <details open={!artifact.media_url && !youtube && !(typeof artifact.data === "object" && (artifact.data as Record<string, unknown>).artifact_type === "youtube_package")}>
          <summary>Artifact details</summary>
          <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
            {JSON.stringify(artifact.data, null, 2)}
          </pre>
        </details>
      )}
    </section>
  );
}


function useArtifactBlobUrl(mediaUrl?: string) {
  const workspace = useStudio((s) => s.workspace);
  const [url, setUrl] = useState("");
  useEffect(() => {
    setUrl("");
    if (!mediaUrl) return;
    const controller = new AbortController();
    let current = "";
    let active = true;
    fetch("/api/v1" + mediaUrl, {
      headers: { "X-Workspace-ID": workspace },
      signal: controller.signal,
    })
      .then((r) => (r.ok ? r.blob() : null))
      .then((blob) => {
        if (!blob) return;
        current = URL.createObjectURL(blob);
        if (active) setUrl(current);
        else URL.revokeObjectURL(current);
      })
      .catch(() => { });
    return () => {
      active = false;
      controller.abort();
      if (current) URL.revokeObjectURL(current);
    };
  }, [mediaUrl, workspace]);
  return url;
}

function AudioVariationCard({
  artifact,
  index,
  isSelecting,
  isDeleting,
  onSelect,
  onDelete,
}: {
  artifact: Artifact;
  index: number;
  isSelecting: boolean;
  isDeleting?: boolean;
  onSelect?: (versionId: string) => void;
  onDelete?: (versionId: string) => void;
}) {
  const workspace = useStudio((s) => s.workspace);
  const blobUrl = useArtifactBlobUrl(artifact.kind === "video" ? undefined : artifact.media_url);
  const url =
    artifact.kind === "video" && artifact.media_url
      ? `/api/v1${artifact.media_url}${artifact.media_url.includes("?") ? "&" : "?"}workspace_id=${encodeURIComponent(workspace)}`
      : blobUrl;
  const versionId = String((artifact.data as Record<string, unknown>)?.version_id || "");
  const isApproved = artifact.status === "approved";
  return (
    <div
      style={{
        padding: "0.85rem 1rem",
        borderRadius: "10px",
        border: isApproved ? "2px solid #4f772d" : "1px solid rgba(0,0,0,0.12)",
        background: isApproved ? "rgba(79,119,45,0.06)" : "#fff",
        display: "grid",
        gap: "0.55rem",
      }}
    >
      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.6rem", flexWrap: "wrap" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
          <Music2 size={16} />
          <strong>Variation {index + 1} · {artifact.label}</strong>
          {isApproved ? (
            <span
              className="badge"
              style={{ background: "rgba(34,139,34,0.16)", color: "#1b5e20", fontWeight: 600 }}
            >
              Selected for video
            </span>
          ) : (
            <span className="badge">Alternative</span>
          )}
        </div>
        <div style={{ display: "flex", gap: "0.45rem", alignItems: "center" }}>
          {!isApproved && versionId && onSelect && (
            <Button
              disabled={isSelecting}
              onClick={() => onSelect(versionId)}
            >
              <CheckCircle2 size={14} />
              {isSelecting ? "Selecting..." : "Use this version"}
            </Button>
          )}
          {url && (
            <a
              className="button button-outline"
              href={url}
              download={artifact.filename || `variation-${index + 1}.mp3`}
            >
              Download MP3
            </a>
          )}
          {!isApproved && versionId && onDelete && (
            <Button
              variant="outline"
              disabled={isDeleting}
              title="Delete this MP3 variation"
              aria-label={`Delete Variation ${index + 1}`}
              style={{ color: "#9c1f1f", borderColor: "rgba(180,35,35,0.35)" }}
              onClick={() => onDelete(versionId)}
            >
              <Trash2 size={14} />
              Delete
            </Button>
          )}
        </div>
      </div>
      {url ? (
        <audio controls preload="metadata" src={url} style={{ width: "100%" }} />
      ) : (
        <small style={{ opacity: 0.7 }}>Loading audio preview...</small>
      )}
    </div>
  );
}

function VideoShotChoiceTile({
  artifact,
  sourceImage,
  selected,
  onClick,
  onDelete,
  deleting,
}: {
  artifact: Artifact;
  sourceImage?: Artifact;
  selected: boolean;
  onClick: () => void;
  onDelete?: () => void;
  deleting?: boolean;
}) {
  const thumbUrl = useArtifactBlobUrl(sourceImage?.media_url);
  return (
    <div style={{ display: "flex", alignItems: "stretch", gap: "0.35rem" }}>
      <button
        className={`song-artifact-choice ${selected ? "selected" : ""}`}
        onClick={onClick}
        aria-pressed={selected}
        style={{
          flex: 1,
          minWidth: 0,
          ...(sourceImage
            ? { display: "flex", alignItems: "center", gap: "0.6rem", textAlign: "left" }
            : {}),
        }}
      >
        {sourceImage && (
          <div
            style={{
              width: "68px",
              aspectRatio: "16 / 9",
              borderRadius: "6px",
              overflow: "hidden",
              background: "rgba(0,0,0,0.08)",
              flexShrink: 0,
              display: "grid",
              placeItems: "center",
            }}
          >
            {thumbUrl ? (
              <img
                src={thumbUrl}
                alt={sourceImage.label}
                style={{ width: "100%", height: "100%", objectFit: "cover", margin: 0 }}
              />
            ) : (
              <Image size={16} style={{ opacity: 0.45 }} />
            )}
          </div>
        )}
        <div style={{ display: "grid", gap: "0.15rem", minWidth: 0 }}>
          <strong style={{ overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
            {artifact.label}
          </strong>
          <span>
            {artifact.kind} · {artifact.status.replaceAll("_", " ")}
          </span>
        </div>
      </button>
      {onDelete && (
        <button
          type="button"
          title={`Delete ${artifact.label}`}
          aria-label={`Delete ${artifact.label}`}
          disabled={deleting}
          onClick={(e) => {
            e.stopPropagation();
            onDelete();
          }}
          style={{
            border: "1px solid rgba(200, 40, 40, 0.28)",
            background: "rgba(200, 40, 40, 0.05)",
            color: "#9c1f1f",
            borderRadius: "8px",
            padding: "0 0.55rem",
            display: "grid",
            placeItems: "center",
            cursor: deleting ? "wait" : "pointer",
            flexShrink: 0,
          }}
        >
          <Trash2 size={15} />
        </button>
      )}
    </div>
  );
}

function ImageThumbTile({
  artifact,
  selected,
  onClick,
  onDelete,
  onRecreateWithModel,
  deleting,
}: {
  artifact: Artifact;
  selected: boolean;
  onClick: () => void;
  onDelete?: () => void;
  onRecreateWithModel?: (modelKey: string) => void;
  deleting?: boolean;
}) {
  const url = useArtifactBlobUrl(artifact.media_url);
  const shortName = artifact.label.split("\u00b7")[0].trim() || artifact.label;
  const rawImgModel = String((artifact.data as Record<string, unknown> | undefined)?.actual_model || "").toLowerCase();
  const imgQaObj = (artifact.data as Record<string, unknown> | undefined)?.qa as
    | { pass?: boolean; note?: string; issues?: string[] }
    | undefined;
  const imgQaFlagged = Boolean(imgQaObj && imgQaObj.pass === false);
  const imgQaPassed = Boolean(imgQaObj && imgQaObj.pass === true && imgQaObj.note !== "skipped");
  const activeImgKey = rawImgModel.includes("imagen4")
    ? "imagen4"
    : rawImgModel.includes("flux")
      ? "flux"
      : rawImgModel.includes("z_image") || rawImgModel.includes("z-image")
        ? "z_image"
        : "gemini";
  return (
    <div style={{ position: "relative" }}>
      <button
        type="button"
        className={`song-artifact-choice ${selected ? "selected" : ""}`}
        onClick={onClick}
        aria-pressed={selected}
        title={artifact.label}
        style={{
          width: "100%",
          padding: "0.35rem",
          display: "flex",
          flexDirection: "column",
          alignItems: "center",
          gap: "0.3rem",
          textAlign: "center",
        }}
      >
        <div
          style={{
            position: "relative",
            width: "100%",
            aspectRatio: "16 / 10",
            borderRadius: "6px",
            overflow: "hidden",
            background: "rgba(0,0,0,0.06)",
            display: "grid",
            placeItems: "center",
          }}
        >
          {url ? (
            <img
              src={url}
              alt={artifact.label}
              style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
            />
          ) : (
            <Image size={20} style={{ opacity: 0.45 }} />
          )}
          {imgQaFlagged && (
            <span
              style={{
                position: "absolute",
                top: "0.25rem",
                left: "0.25rem",
                padding: "0.1rem 0.36rem",
                borderRadius: "999px",
                background: "rgba(185,28,28,0.94)",
                color: "#fff",
                fontSize: "0.6rem",
                fontWeight: 700,
              }}
            >
              ⚠ Flagged QA
            </span>
          )}
          {imgQaPassed && (
            <span
              style={{
                position: "absolute",
                top: "0.25rem",
                left: "0.25rem",
                padding: "0.08rem 0.34rem",
                borderRadius: "999px",
                background: "rgba(21,128,61,0.9)",
                color: "#fff",
                fontSize: "0.6rem",
                fontWeight: 700,
              }}
            >
              ✓ QA OK
            </span>
          )}
        </div>
        <span
          style={{
            fontSize: "0.75rem",
            fontWeight: 600,
            lineHeight: 1.2,
            overflow: "hidden",
            textOverflow: "ellipsis",
            whiteSpace: "nowrap",
            width: "100%",
          }}
        >
          {shortName}
        </span>
      </button>
      {onRecreateWithModel && (
        <div
          style={{
            display: "flex",
            gap: "0.2rem",
            marginTop: "0.22rem",
            justifyContent: "center",
          }}
        >
          {[
            { key: "gemini", label: "Nano" },
            { key: "flux", label: "Flux" },
            { key: "z_image", label: "Z-Img" },
            { key: "imagen4", label: "Imagen 4" },
          ].map((m) => {
            const isActive = activeImgKey === m.key;
            return (
              <button
                key={m.key}
                type="button"
                disabled={deleting}
                title={`Recreate ${shortName} with ${m.label}`}
                onClick={(e) => {
                  e.stopPropagation();
                  onRecreateWithModel(m.key);
                }}
                style={{
                  flex: 1,
                  padding: "0.14rem 0.2rem",
                  fontSize: "0.66rem",
                  fontWeight: isActive ? 700 : 600,
                  borderRadius: "5px",
                  border: isActive ? "1px solid #4f772d" : "1px solid rgba(15,23,42,0.16)",
                  background: isActive ? "rgba(79,119,45,0.14)" : "#fff",
                  color: isActive ? "#2d4a16" : "#374151",
                  cursor: deleting ? "wait" : "pointer",
                  margin: 0,
                }}
              >
                {m.label}
              </button>
            );
          })}
        </div>
      )}
      {onDelete && (
        <button
          type="button"
          title={`Delete ${shortName}`}
          aria-label={`Delete ${shortName}`}
          disabled={deleting}
          onClick={(e) => {
            e.stopPropagation();
            onDelete();
          }}
          style={{
            position: "absolute",
            top: "0.45rem",
            right: "0.45rem",
            zIndex: 2,
            width: "26px",
            height: "26px",
            borderRadius: "6px",
            border: "1px solid rgba(255,255,255,0.35)",
            background: "rgba(18, 22, 28, 0.78)",
            color: "#ff8a80",
            display: "grid",
            placeItems: "center",
            cursor: deleting ? "wait" : "pointer",
            padding: 0,
            margin: 0,
          }}
        >
          <Trash2 size={13} />
        </button>
      )}
    </div>
  );
}

function VideoTileCard({
  artifact,
  sourceImage,
  selected,
  onClick,
  onDelete,
  onRecreateWithModel,
  deleting,
  modelLabel,
  priceLabel,
  isVeo,
  isDrone,
  pending,
}: {
  artifact: Artifact;
  sourceImage?: Artifact;
  selected: boolean;
  onClick: () => void;
  onDelete?: () => void;
  onRecreateWithModel?: (modelKey: string) => void;
  deleting?: boolean;
  modelLabel?: string;
  priceLabel?: string;
  isVeo?: boolean;
  isDrone?: boolean;
  pending?: boolean;
}) {
  const thumbUrl = useArtifactBlobUrl(sourceImage?.media_url);
  const qaObj = (artifact.data as Record<string, unknown> | undefined)?.qa as
    | { pass?: boolean; note?: string; issues?: string[] }
    | undefined;
  const qaFlagged = Boolean(qaObj && qaObj.pass === false);
  const qaPassed = Boolean(qaObj && qaObj.pass === true && qaObj.note !== "skipped");
  return (
    <div style={{ position: "relative" }}>
      <button
        type="button"
        onClick={onClick}
        title={qaFlagged ? `QA Flagged: ${qaObj?.note || "Hallucination detected"}` : undefined}
        style={{
          width: "100%",
          border: qaFlagged
            ? "2px solid #dc2626"
            : selected
              ? "2px solid #4f772d"
              : pending
                ? "1px dashed rgba(0,0,0,0.28)"
                : "1px solid rgba(0,0,0,0.12)",
          borderRadius: "10px",
          padding: "0.35rem",
          background: qaFlagged ? "rgba(220,38,38,0.06)" : selected ? "rgba(79,119,45,0.08)" : pending ? "rgba(0,0,0,0.02)" : "#fff",
          cursor: pending ? "default" : "pointer",
          display: "grid",
          gap: "0.3rem",
          textAlign: "left",
          opacity: pending ? 0.82 : 1,
        }}
      >
        <div
          style={{
            position: "relative",
            width: "100%",
            aspectRatio: "16 / 9",
            borderRadius: "7px",
            overflow: "hidden",
            background: "rgba(0,0,0,0.08)",
            display: "grid",
            placeItems: "center",
          }}
        >
          {thumbUrl ? (
            <img
              src={thumbUrl}
              alt={artifact.label}
              style={{ width: "100%", height: "100%", objectFit: "cover", margin: 0 }}
            />
          ) : (
            <Video size={20} style={{ opacity: 0.45 }} />
          )}
          {qaFlagged && (
            <span
              style={{
                position: "absolute",
                top: "0.3rem",
                left: "0.35rem",
                padding: "0.12rem 0.42rem",
                borderRadius: "999px",
                background: "rgba(185,28,28,0.94)",
                color: "#fff",
                fontSize: "0.64rem",
                fontWeight: 700,
              }}
            >
              ⚠ Flagged QA
            </span>
          )}
          {qaPassed && (
            <span
              style={{
                position: "absolute",
                top: "0.3rem",
                left: "0.35rem",
                padding: "0.1rem 0.38rem",
                borderRadius: "999px",
                background: "rgba(21,128,61,0.88)",
                color: "#fff",
                fontSize: "0.62rem",
                fontWeight: 700,
              }}
            >
              ✓ QA OK
            </span>
          )}
          <span
            aria-hidden="true"
            style={{
              position: "absolute",
              bottom: "0.3rem",
              left: "0.35rem",
              display: "inline-flex",
              alignItems: "center",
              gap: "0.2rem",
              padding: "0.12rem 0.38rem",
              borderRadius: "999px",
              background: pending ? "rgba(180,110,15,0.85)" : "rgba(12,16,22,0.74)",
              color: "#fff",
              fontSize: "0.66rem",
              fontWeight: 600,
            }}
          >
            {pending ? "Pending" : <><Play size={10} /> MP4</>}
          </span>
        </div>
        <div style={{ display: "grid", gap: "0.15rem", padding: "0 0.1rem" }}>
          <span
            style={{
              fontSize: "0.78rem",
              fontWeight: selected ? 700 : 600,
              whiteSpace: "nowrap",
              overflow: "hidden",
              textOverflow: "ellipsis",
            }}
          >
            {artifact.label}
          </span>
          {(modelLabel || priceLabel) && (() => {
            const isLocalVast = Boolean(modelLabel?.toLowerCase().includes("ltx") || modelLabel?.toLowerCase().includes("vast"));
            return (
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.25rem", fontSize: "0.7rem" }}>
                <span
                  style={{
                    padding: "0.06rem 0.32rem",
                    borderRadius: "4px",
                    background: isLocalVast
                      ? "rgba(5,150,105,0.12)"
                      : isVeo
                        ? "rgba(79,70,229,0.12)"
                        : isDrone
                          ? "rgba(34,139,34,0.12)"
                          : "rgba(0,0,0,0.06)",
                    color: isLocalVast ? "#065f46" : isVeo ? "#3730a3" : isDrone ? "#1b5e20" : "#374151",
                    fontWeight: 600,
                    whiteSpace: "nowrap",
                    overflow: "hidden",
                    textOverflow: "ellipsis",
                  }}
                >
                  {modelLabel}
                </span>
                <strong style={{ color: isLocalVast ? "#065f46" : isDrone ? "#1b5e20" : "#111827", whiteSpace: "nowrap" }}>
                  {priceLabel}
                </strong>
              </div>
            );
          })()}
        </div>
      </button>
      {onRecreateWithModel && (
        <div
          style={{
            display: "flex",
            flexWrap: "wrap",
            gap: "0.2rem",
            marginTop: "0.24rem",
          }}
        >
          {[
            { key: "local_vastai", label: "Local Vast", title: "Local Vast.ai (LTX-2.5 · $0)", active: Boolean(modelLabel?.toLowerCase().includes("ltx") || modelLabel?.toLowerCase().includes("vast")) },
            { key: "omni12", label: "Omni 1.2", title: "Gemini Omni 1.2 Flash", active: Boolean(modelLabel?.toLowerCase().includes("omni")) },
            { key: "veo31", label: "Veo 3.1", title: "Google Veo 3.1 Fast", active: Boolean(isVeo) },
            { key: "kling25", label: "Kling", title: "Kling 2.5 Turbo Pro", active: !isVeo && !isDrone && !modelLabel?.toLowerCase().includes("omni") && !modelLabel?.toLowerCase().includes("ltx") && !modelLabel?.toLowerCase().includes("vast") },
            { key: "local", label: "Drone", title: "Local Drone ($0)", active: Boolean(isDrone) },
          ].map((m) => (
            <button
              key={m.key}
              type="button"
              disabled={deleting}
              title={`Recreate ${artifact.label} with ${m.title}`}
              onClick={(e) => {
                e.stopPropagation();
                onRecreateWithModel(m.key);
              }}
              style={{
                flex: "1 1 auto",
                padding: "0.14rem 0.28rem",
                fontSize: "0.65rem",
                fontWeight: m.active ? 700 : 600,
                borderRadius: "5px",
                whiteSpace: "nowrap",
                border: m.active
                  ? m.key === "local_vastai"
                    ? "1px solid #059669"
                    : m.key === "veo31"
                      ? "1px solid #4f46e5"
                      : m.key === "local"
                        ? "1px solid #2e7d32"
                        : "1px solid #4f772d"
                  : "1px solid rgba(15,23,42,0.16)",
                background: m.active
                  ? m.key === "local_vastai"
                    ? "rgba(5,150,105,0.14)"
                    : m.key === "veo31"
                      ? "rgba(79,70,229,0.14)"
                      : m.key === "local"
                        ? "rgba(34,139,34,0.14)"
                        : "rgba(79,119,45,0.14)"
                  : "#fff",
                color: m.active
                  ? m.key === "local_vastai"
                    ? "#065f46"
                    : m.key === "veo31"
                      ? "#3730a3"
                      : m.key === "local"
                        ? "#1b5e20"
                        : "#2d4a16"
                  : "#374151",
                cursor: deleting ? "wait" : "pointer",
                margin: 0,
              }}
            >
              {m.label}
            </button>
          ))}
        </div>
      )}
      {onDelete && (
        <button
          type="button"
          title="Delete this clip (recreate only this shot)"
          aria-label={`Delete ${artifact.label}`}
          disabled={deleting}
          onClick={(e) => {
            e.stopPropagation();
            onDelete();
          }}
          style={{
            position: "absolute",
            top: "0.45rem",
            right: "0.45rem",
            zIndex: 2,
            width: "26px",
            height: "26px",
            borderRadius: "6px",
            border: "1px solid rgba(255,255,255,0.35)",
            background: "rgba(18, 22, 28, 0.78)",
            color: "#ff8a80",
            display: "grid",
            placeItems: "center",
            cursor: deleting ? "wait" : "pointer",
            padding: 0,
            margin: 0,
          }}
        >
          <Trash2 size={13} />
        </button>
      )}
    </div>
  );
}

function ImageLightboxModal({
  artifact,
  songId,
  onPrev,
  onNext,
  onClose,
}: {
  artifact: Artifact;
  songId: string;
  onPrev?: () => void;
  onNext?: () => void;
  onClose: () => void;
}) {
  const url = useArtifactBlobUrl(artifact.media_url);
  const cache = useQueryClient();
  const containerRef = useRef<HTMLDivElement>(null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const deleteItem = useMutation({
    mutationFn: (path: string) => api(path, { method: "DELETE" }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
      cache.invalidateQueries({ queryKey: ["budget"] });
      onClose();
    },
  });

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      if (e.key === "ArrowLeft" && onPrev) onPrev();
      if (e.key === "ArrowRight" && onNext) onNext();
    };
    const onFsChange = () => {
      setIsFullscreen(Boolean(document.fullscreenElement));
    };
    window.addEventListener("keydown", onKey);
    document.addEventListener("fullscreenchange", onFsChange);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.removeEventListener("fullscreenchange", onFsChange);
    };
  }, [onClose, onPrev, onNext]);

  const [tweakText, setTweakText] = useState("");
  const [retakeModel, setRetakeModel] = useState("auto");
  const [retakeChain, setRetakeChain] = useState<"" | "true" | "false">("");
  useEffect(() => {
    setTweakText("");
    setRetakeModel("auto");
    setRetakeChain("");
  }, [artifact.id]);

  const toggleFullscreen = async () => {
    try {
      if (!document.fullscreenElement && containerRef.current?.requestFullscreen) {
        await containerRef.current.requestFullscreen();
      } else if (document.fullscreenElement && document.exitFullscreen) {
        await document.exitFullscreen();
      } else {
        setIsFullscreen((v) => !v);
      }
    } catch {
      setIsFullscreen((v) => !v);
    }
  };

  return (
    <div
      ref={containerRef}
      role="dialog"
      aria-modal="true"
      aria-label={artifact.label}
      onClick={onClose}
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 1000,
        background: "rgba(10, 12, 16, 0.88)",
        display: "grid",
        placeItems: "center",
        padding: isFullscreen ? "0.75rem" : "1.5rem",
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          background: "#14171c",
          color: "#f5f7fa",
          borderRadius: isFullscreen ? "0px" : "12px",
          padding: "0.85rem",
          width: isFullscreen ? "100vw" : "min(1080px, 94vw)",
          maxHeight: isFullscreen ? "100vh" : "92vh",
          display: "grid",
          gridTemplateRows: "auto 1fr",
          gap: "0.75rem",
          boxShadow: "0 20px 60px rgba(0,0,0,0.5)",
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            flexWrap: "wrap",
          }}
        >
          <strong style={{ fontSize: "0.95rem" }}>{artifact.label}</strong>
          <div style={{ display: "flex", gap: "0.45rem", alignItems: "center", flexWrap: "wrap" }}>
            {onPrev && (
              <Button variant="outline" onClick={onPrev} aria-label="Previous item">
                <ChevronLeft size={15} />
                Prev
              </Button>
            )}
            {onNext && (
              <Button variant="outline" onClick={onNext} aria-label="Next item">
                Next
                <ChevronRight size={15} />
              </Button>
            )}
            <Button variant="outline" onClick={toggleFullscreen}>
              {isFullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
              {isFullscreen ? "Exit full screen" : "Full screen"}
            </Button>
            {artifact.media_url && (
              <Button
                variant="outline"
                onClick={() =>
                  downloadFile(
                    `${artifact.media_url}${(artifact.media_url || "").includes("?") ? "&" : "?"}download=true`,
                    artifact.filename || `${artifact.id}.${artifact.kind === "video" ? "mp4" : "png"}`,
                  ).catch(() => { })
                }
              >
                Download
              </Button>
            )}
            {artifact.delete_url && (
              <Button
                variant="outline"
                disabled={deleteItem.isPending}
                onClick={() => deleteItem.mutate(artifact.delete_url!)}
              >
                <Trash2 size={14} />
                {deleteItem.isPending ? "Deleting..." : "Delete (to recreate)"}
              </Button>
            )}
            <Button variant="outline" onClick={onClose} aria-label="Close popup">
              <X size={14} />
              Close
            </Button>
          </div>
        </div>
        {(artifact.kind === "image" || artifact.kind === "video") && artifact.delete_url && (() => {
          const modalQa = (artifact.data as Record<string, unknown> | undefined)?.qa as
            | {
              pass?: boolean;
              note?: string;
              issues?: string[];
              likely_cause?: string;
              how_to_fix?: string;
              retake_prompt_tweak?: string;
            }
            | undefined;
          const canRecreate =
            artifact.kind === "video"
              ? Boolean(tweakText.trim() || retakeModel !== "auto" || retakeChain !== "")
              : Boolean(tweakText.trim() || retakeModel !== "auto");
          return (
            <div style={{ display: "grid", gap: "0.45rem" }}>
              {artifact.kind === "video" && modalQa?.pass === false && (
                <div
                  style={{
                    display: "grid",
                    gap: "0.25rem",
                    padding: "0.45rem 0.65rem",
                    borderRadius: "8px",
                    background: "rgba(220, 38, 38, 0.16)",
                    border: "1px solid rgba(248, 113, 113, 0.45)",
                    fontSize: "0.78rem",
                    color: "#fecaca",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.4rem", flexWrap: "wrap", fontWeight: 700 }}>
                    <span>⚠ QA Flagged: {modalQa.note || (modalQa.issues || []).join(", ") || "Defect detected"}</span>
                    <button
                      type="button"
                      onClick={() =>
                        setTweakText(
                          String(modalQa.retake_prompt_tweak || "").trim() ||
                          `Fix defect: ${modalQa.note || "eliminate extra limbs or distorted anatomy"}; keep anatomy clean and natural`,
                        )
                      }
                      style={{ fontSize: "0.72rem", padding: "0.15rem 0.45rem", cursor: "pointer", borderRadius: "5px" }}
                    >
                      Auto-fill fix
                    </button>
                  </div>
                  {modalQa.likely_cause && (
                    <div style={{ fontSize: "0.74rem", opacity: 0.92 }}>
                      <strong>Likely cause:</strong> {modalQa.likely_cause}
                    </div>
                  )}
                  {modalQa.how_to_fix && (
                    <div style={{ fontSize: "0.74rem", color: "#bbf7d0" }}>
                      <strong>How to fix:</strong> {modalQa.how_to_fix}
                    </div>
                  )}
                </div>
              )}
              <div style={{ display: "flex", gap: "0.45rem", alignItems: "center", flexWrap: "wrap" }}>
                <input
                  type="text"
                  value={tweakText}
                  onChange={(e) => setTweakText(e.target.value)}
                  placeholder={
                    artifact.kind === "video"
                      ? "Optional motion tweak (e.g. slower smooth camera sweep, clean natural anatomy, steady wings)"
                      : "Optional tweak for this shot (e.g. open-air slender golden pillars, wide blue sky, no thick walls)"
                  }
                  style={{
                    flex: "1 1 260px",
                    margin: 0,
                    background: "#1e232b",
                    color: "#f5f7fa",
                    border: "1px solid rgba(255,255,255,0.18)",
                    borderRadius: "6px",
                    padding: "0.42rem 0.65rem",
                    fontSize: "0.82rem",
                  }}
                />
                {artifact.kind === "image" && (
                  <select
                    aria-label="Retake image model"
                    value={retakeModel}
                    onChange={(e) => setRetakeModel(e.target.value)}
                    style={{
                      width: "auto",
                      margin: 0,
                      background: "#1e232b",
                      color: "#f5f7fa",
                      border: "1px solid rgba(255,255,255,0.18)",
                      borderRadius: "6px",
                      padding: "0.4rem 0.5rem",
                      fontSize: "0.78rem",
                    }}
                  >
                    <option value="auto">Same model</option>
                    <option value="gemini">Nano Banana Pro</option>
                    <option value="flux">Flux 2</option>
                    <option value="z_image">Z-Image Turbo</option>
                    <option value="imagen4">Google Imagen 4</option>
                  </select>
                )}
                {artifact.kind === "video" && (
                  <>
                    <select
                      aria-label="Retake video model"
                      value={retakeModel}
                      onChange={(e) => setRetakeModel(e.target.value)}
                      style={{
                        width: "auto",
                        margin: 0,
                        background: "#1e232b",
                        color: "#f5f7fa",
                        border: "1px solid rgba(255,255,255,0.18)",
                        borderRadius: "6px",
                        padding: "0.4rem 0.5rem",
                        fontSize: "0.78rem",
                      }}
                    >
                      <option value="auto">Same model</option>
                      <option value="local_vastai">Local Vast.ai · LTX-2.5 ($0)</option>
                      <option value="omni12">Gemini Omni 1.2 Flash ($0.35)</option>
                      <option value="veo31">Veo 3.1 Fast</option>
                      <option value="kling25">Kling 2.5 Pro</option>
                      <option value="local">Local Drone ($0)</option>
                    </select>
                    <select
                      aria-label="Retake keyframe chaining"
                      value={retakeChain}
                      onChange={(e) => setRetakeChain(e.target.value as "" | "true" | "false")}
                      style={{
                        width: "auto",
                        margin: 0,
                        background: "#1e232b",
                        color: "#f5f7fa",
                        border: "1px solid rgba(255,255,255,0.18)",
                        borderRadius: "6px",
                        padding: "0.4rem 0.5rem",
                        fontSize: "0.78rem",
                      }}
                    >
                      <option value="">Chain: Default</option>
                      <option value="true">Chain→Next: ON</option>
                      <option value="false">Chain→Next: OFF</option>
                    </select>
                  </>
                )}
                <Button
                  disabled={deleteItem.isPending || !canRecreate}
                  onClick={() => {
                    const params = new URLSearchParams({ auto_resume: "true" });
                    if (tweakText.trim()) params.set("tweak", tweakText.trim());
                    if (artifact.kind === "video") {
                      if (retakeModel && retakeModel !== "auto") params.set("video_model", retakeModel);
                      if (retakeChain) params.set("chain_to_next", retakeChain);
                    } else if (artifact.kind === "image" && retakeModel && retakeModel !== "auto") {
                      params.set("image_model", retakeModel);
                    }
                    const sep = artifact.delete_url!.includes("?") ? "&" : "?";
                    deleteItem.mutate(`${artifact.delete_url}${sep}${params.toString()}`);
                  }}
                >
                  <RotateCcw size={14} />
                  {deleteItem.isPending ? "Recreating..." : "Delete & recreate"}
                </Button>
              </div>
            </div>
          );
        })()}
        <div
          style={{
            position: "relative",
            display: "grid",
            placeItems: "center",
            overflow: "auto",
            minHeight: "240px",
            padding: "0 3.2rem",
          }}
        >
          {onPrev && (
            <button
              type="button"
              aria-label="Previous"
              onClick={onPrev}
              style={{
                position: "absolute",
                left: "0.4rem",
                top: "50%",
                transform: "translateY(-50%)",
                zIndex: 5,
                width: "42px",
                height: "42px",
                borderRadius: "50%",
                border: "1px solid rgba(255,255,255,0.28)",
                background: "rgba(20,23,28,0.82)",
                color: "#fff",
                display: "grid",
                placeItems: "center",
                cursor: "pointer",
              }}
            >
              <ChevronLeft size={24} />
            </button>
          )}
          {url ? (
            artifact.kind === "video" ? (
              <video
                key={artifact.id}
                src={url}
                controls
                autoPlay
                playsInline
                style={{
                  maxWidth: "100%",
                  maxHeight: isFullscreen ? "88vh" : "76vh",
                  borderRadius: "6px",
                  background: "#000",
                }}
              />
            ) : (
              <img
                src={url}
                alt={artifact.label}
                style={{
                  maxWidth: "100%",
                  maxHeight: isFullscreen ? "88vh" : "76vh",
                  objectFit: "contain",
                  borderRadius: "6px",
                }}
              />
            )
          ) : (
            <p role="status">Loading {artifact.kind === "video" ? "video" : "image"}...</p>
          )}
          {onNext && (
            <button
              type="button"
              aria-label="Next"
              onClick={onNext}
              style={{
                position: "absolute",
                right: "0.4rem",
                top: "50%",
                transform: "translateY(-50%)",
                zIndex: 5,
                width: "42px",
                height: "42px",
                borderRadius: "50%",
                border: "1px solid rgba(255,255,255,0.28)",
                background: "rgba(20,23,28,0.82)",
                color: "#fff",
                display: "grid",
                placeItems: "center",
                cursor: "pointer",
              }}
            >
              <ChevronRight size={24} />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

function StageArtifacts({
  stage,
  songId,
  storyboardImages = [],
  productionFormat = "",
}: {
  stage: Stage;
  songId: string;
  storyboardImages?: Artifact[];
  productionFormat?: string;
}) {
  const isDialogueFilm =
    productionFormat === "movie_comedy_skit" ||
    productionFormat === "movie_short_film" ||
    productionFormat === "movie_short" ||
    productionFormat.startsWith("webseries_");
  const cache = useQueryClient();
  const [selected, setSelected] = useState("");
  const [detailTab, setDetailTab] = useState<"artifacts" | "logs">("artifacts");
  const [autoReturnToArtifacts, setAutoReturnToArtifacts] = useState(false);
  const [popupArtifact, setPopupArtifact] = useState<Artifact | null>(null);
  const [extMinutes, setExtMinutes] = useState(8);
  const [shortSeconds, setShortSeconds] = useState(28);
  const [assembleOverlayText, setAssembleOverlayText] = useState("");
  const [smartClipExtend, setSmartClipExtend] = useState(false);
  const isConcertProd = productionFormat === "concert";
  const [finStoryOrder, setFinStoryOrder] = useState(false);
  const [finAiFoley, setFinAiFoley] = useState(!isConcertProd);
  const [finBeatSync, setFinBeatSync] = useState(!isDialogueFilm && !isConcertProd);
  const [finSpeedRamp, setFinSpeedRamp] = useState(!isDialogueFilm && !isConcertProd);
  const [finTitleCards, setFinTitleCards] = useState(false);
  const [finCinemaScope, setFinCinemaScope] = useState(false);
  const [finColorMatch, setFinColorMatch] = useState(!isConcertProd);
  const [finImpactPhysics, setFinImpactPhysics] = useState(!isDialogueFilm && !isConcertProd);
  const [finBurnSubs, setFinBurnSubs] = useState(false);
  const [finChapterLabels, setFinChapterLabels] = useState(false);
  const [imageEngine, setImageEngine] = useState<"auto" | "openai" | "gemini" | "gemini_pro" | "z_image">("gemini");
  const [studioActionBusy, setStudioActionBusy] = useState<"" | "preview" | "trailer" | "dc" | "img_qa" | "lang_ed">("");
  const [langEdSelected, setLangEdSelected] = useState<string[]>(["en", "te", "hi"]);
  const [langEdVoice, setLangEdVoice] = useState<"male" | "female">("male");
  const [langEdLocalizeOverlays, setLangEdLocalizeOverlays] = useState(false);
  const [studioActionMsg, setStudioActionMsg] = useState("");
  const [studioActionStep, setStudioActionStep] = useState<PipelineStep | null>(null);
  const [liveNowMs, setLiveNowMs] = useState(() => Date.now());
  const hasRunningStep = Boolean(
    (stage.pipeline_steps || []).some((s) => s.status === "running") || studioActionStep?.status === "running",
  );
  useEffect(() => {
    if (!hasRunningStep) return;
    setLiveNowMs(Date.now());
    const id = window.setInterval(() => setLiveNowMs(Date.now()), 1000);
    return () => window.clearInterval(id);
  }, [hasRunningStep]);
  const formatStepTimer = (st: PipelineStep): string | null => {
    const fmt = (sec: number) => {
      const s = Math.max(0, Math.round(sec));
      return s >= 60 ? `${Math.floor(s / 60)}m ${s % 60}s` : `${s}s`;
    };
    let elapsed: number | null = typeof st.duration_seconds === "number" ? st.duration_seconds : null;
    if (st.status === "running" && st.started_at) {
      const t0 = Date.parse(st.started_at);
      if (!Number.isNaN(t0)) {
        elapsed = Math.max(0, (liveNowMs - t0) / 1000);
      }
    }
    const maxS = typeof st.estimated_max_seconds === "number" && st.estimated_max_seconds > 0 ? st.estimated_max_seconds : null;
    if (elapsed !== null && maxS !== null) return `${fmt(elapsed)} / ${fmt(maxS)}`;
    if (elapsed !== null) return fmt(elapsed);
    if (maxS !== null && st.status === "pending") return `0s / ${fmt(maxS)}`;
    return null;
  };
  const [dcOpen, setDcOpen] = useState(false);
  const [dcOrder, setDcOrder] = useState<number[]>([]);
  const [dcExcluded, setDcExcluded] = useState<Record<number, boolean>>({});
  const [dcTransitions, setDcTransitions] = useState<Record<string, string>>({});
  const [ytPackageLang, setYtPackageLang] = useState<"en" | "song">("en");
  const [ytChannelId, setYtChannelId] = useState("");
  const [ytPrivacy, setYtPrivacy] = useState<"private" | "unlisted" | "public">("private");
  const [ytUploadModal, setYtUploadModal] = useState<null | { videoKind: string; label?: string }>(null);
  const ytChannels = useQuery({
    queryKey: ["youtube-channels-workflow"],
    queryFn: () => api<Array<{ id: string; title: string; status: string }>>("/youtube/channels?limit=50"),
    enabled: stage.key === "youtube",
  });
  const activeYtChannels = (ytChannels.data || []).filter((c) => c.status !== "disconnected");
  const selectedYtChannel = activeYtChannels.find((c) => c.id === ytChannelId) || activeYtChannels[0];
  const [recreateStyle, setRecreateStyle] = useState("");
  const [recreateEngine, setRecreateEngine] = useState("gemini");
  const [recreateVisualMode, setRecreateVisualMode] = useState("multi_scene");
  const [recreateDeityRef, setRecreateDeityRef] = useState("");
  const savedDurationInfo = (() => {
    const uiArt = stage.artifacts.find((a) => a.label === "User inputs");
    const uiData = uiArt?.data as Record<string, unknown> | undefined;
    const sel = (uiData?.selections || uiData?.selection) as Record<string, unknown> | undefined;
    const raw = Number(sel?.target_duration_seconds);
    const secs = Number.isFinite(raw) && raw >= 15 && raw <= 600 ? Math.round(raw) : 180;
    const isAuto = String(sel?.duration_mode || "") === "auto";
    return { secs, isAuto };
  })();
  const savedSongDuration = savedDurationInfo.secs;
  const savedDurationIsAuto = savedDurationInfo.isAuto;
  const [songDurationOverride, setSongDurationOverride] = useState<number>(savedSongDuration);
  const [songDurationUnit, setSongDurationUnit] = useState<"auto" | "sec" | "min">(savedDurationIsAuto ? "auto" : "min");
  const [songDurationText, setSongDurationText] = useState<string>(String(Number((savedSongDuration / 60).toFixed(2))));
  useEffect(() => {
    setSongDurationOverride(savedSongDuration);
    setSongDurationUnit(savedDurationIsAuto ? "auto" : "min");
    setSongDurationText(String(Number((savedSongDuration / 60).toFixed(2))));
  }, [songId, savedSongDuration, savedDurationIsAuto]);
  useEffect(() => {
    if (songDurationUnit === "auto") return;
    setSongDurationText(songDurationUnit === "min" ? String(Number((songDurationOverride / 60).toFixed(2))) : String(songDurationOverride));
  }, [songDurationUnit]);
  const deityRefs = useQuery({
    queryKey: ["deity-references"],
    queryFn: () => api<{ id: string; filename: string; preview_url: string }[]>("/workflow/deity-references"),
  });
  const uploadDeityRef = useMutation({
    mutationFn: async (file: File) => {
      const st = useStudio.getState();
      const res = await fetch(
        `/api/v1/workflow/deity-references?filename=${encodeURIComponent(file.name || "deity-ref.png")}`,
        {
          method: "POST",
          headers: {
            "Content-Type": file.type || "application/octet-stream",
            ...(st.workspace ? { "X-Workspace-ID": st.workspace } : {}),
            "X-CSRF-Token": st.csrf,
          },
          body: file,
        },
      );
      if (!res.ok) throw new Error("Failed to upload deity reference image");
      return res.json() as Promise<{ id: string; filename: string }>;
    },
    onSuccess: (created) => {
      cache.invalidateQueries({ queryKey: ["deity-references"] });
      setRecreateDeityRef(created.id);
    },
  });
  const artifact =
    stage.artifacts.find((a) => a.id === selected) || stage.artifacts[0];
  const imageArtifacts = stage.artifacts.filter(
    (a) => a.kind === "image" && Boolean(a.media_url),
  );
  const otherArtifacts = stage.artifacts.filter(
    (a) => !(a.kind === "image" && Boolean(a.media_url)),
  );
  const hasFailed = stage.artifacts.some(
    (a) => a.status === "failed" || a.status === "needs_reconciliation",
  );
  const hasActive = stage.artifacts.some(
    (a) =>
      ACTIVE_STATUSES.has(a.status) &&
      !(a.status === "approved" && (a.kind === "audio" || a.label.startsWith("Lyrics") || (stage.key === "song" && stage.complete))),
  );
  const stagePipelineRunning = (stage.pipeline_steps || []).some((st) => st.status === "running");
  const isStageRunning = hasActive || stagePipelineRunning;
  useEffect(() => {
    setStudioActionStep(null);
    if (isStageRunning) {
      setDetailTab("logs");
      setAutoReturnToArtifacts(true);
    } else {
      setDetailTab("artifacts");
      setAutoReturnToArtifacts(false);
    }
  }, [songId, stage.key]);
  useEffect(() => {
    if (autoReturnToArtifacts && !isStageRunning && stage.complete) {
      setDetailTab("artifacts");
      setAutoReturnToArtifacts(false);
    }
  }, [autoReturnToArtifacts, isStageRunning, stage.complete]);
  const [audioVoiceGender, setAudioVoiceGender] = useState<"female" | "male" | "duet">("female");
  const inlineAction = stage.artifacts.find((a) => a.retry_url);
  const runInline = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: Record<string, unknown> }) =>
      api(path, {
        method: "POST",
        ...(body && Object.keys(body).length > 0 ? { body: JSON.stringify(body) } : {}),
      }),
    onMutate: () => {
      setDetailTab("logs");
      setAutoReturnToArtifacts(true);
    },
    onSuccess: () => {
      setDetailTab("logs");
      setAutoReturnToArtifacts(true);
      cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
      cache.invalidateQueries({ queryKey: ["workflow-songs"] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const stopInline = useMutation({
    mutationFn: () =>
      api(`/songs/${songId}/workflow/stop/${stage.key}`, { method: "POST" }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
      cache.invalidateQueries({ queryKey: ["workflow-songs"] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const deleteRowArtifact = useMutation({
    mutationFn: (path: string) => api(path, { method: "DELETE" }),
    onSuccess: () => {
      setSelected("");
      cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
      cache.invalidateQueries({ queryKey: ["workflow-songs"] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const uploadAudio = useMutation({
    mutationFn: async (file: File) => {
      const st = useStudio.getState();
      const res = await fetch(
        `/api/v1/songs/${songId}/workflow/audio/upload?filename=${encodeURIComponent(file.name || "uploaded.mp3")}`,
        {
          method: "POST",
          headers: {
            "Content-Type": file.type || "application/octet-stream",
            ...(st.workspace ? { "X-Workspace-ID": st.workspace } : {}),
            "X-CSRF-Token": st.csrf,
          },
          body: file,
        },
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Audio upload failed" }));
        throw new Error(typeof err.detail === "string" ? err.detail : "Audio upload failed");
      }
      return res.json();
    },
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
      cache.invalidateQueries({ queryKey: ["workflow-songs"] });
    },
  });

  const audioArtifacts = stage.artifacts.filter(
    (a) => a.kind === "audio" && Boolean(a.media_url),
  );
  const isAudioGallery = (stage.key === "audio" || stage.key === "tts") && audioArtifacts.length > 0;
  const isImageGallery = stage.key === "images";
  const isVideoGallery = stage.key === "video";
  const [videoPanelOpen, setVideoPanelOpen] = useState(false);
  const [videoMotionEngine, setVideoMotionEngine] = useState<"auto" | "local_vastai" | "omni12" | "hybrid" | "veo31" | "kling25">("auto");
  const [videoKeyframeChain, setVideoKeyframeChain] = useState(false);
  const firstImageSvId = String(
    (imageArtifacts[0]?.data as Record<string, unknown> | undefined)?.song_video_id || "",
  );
  const deleteAllImages = useMutation({
    mutationFn: async () => {
      if (!firstImageSvId) throw new Error("Missing song video ID");
      return api(`/song-videos/${firstImageSvId}`, { method: "DELETE" });
    },
    onSuccess: () => {
      setSelected("");
      cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
      cache.invalidateQueries({ queryKey: ["workflow-songs"] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const recreateAllImages = useMutation({
    mutationFn: async () => {
      if (!firstImageSvId) throw new Error("Missing song video ID");
      await api(`/song-videos/${firstImageSvId}`, { method: "DELETE" });
      const refParam = recreateDeityRef ? `&deity_reference_asset_id=${encodeURIComponent(recreateDeityRef)}` : "";
      return api(
        `/songs/${songId}/workflow/run/images?image_style=${encodeURIComponent(recreateStyle)}&spiritual_image_engine=${encodeURIComponent(recreateEngine)}&spiritual_visual_mode=${encodeURIComponent(recreateVisualMode)}${refParam}`,
        {
          method: "POST",
        },
      );
    },
    onSuccess: () => {
      setDetailTab("logs");
      setAutoReturnToArtifacts(true);
      cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
      cache.invalidateQueries({ queryKey: ["workflow-songs"] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const mediaArtifacts = stage.artifacts.filter(
    (a) => (a.kind === "image" || a.kind === "video") && Boolean(a.media_url),
  );
  const popupIndex = popupArtifact
    ? imageArtifacts.findIndex((a) => a.id === popupArtifact.id)
    : -1;
  const mediaPopupIndex = popupArtifact
    ? mediaArtifacts.findIndex((a) => a.id === popupArtifact.id)
    : -1;

  if (isAudioGallery) {
    const nonAudioArtifacts = stage.artifacts.filter((a) => {
      if (a.kind === "audio" && Boolean(a.media_url)) return false;
      // Hide stale historical failed/reconciliation attempts once valid MP3s have succeeded
      if (stage.complete && (a.status === "failed" || a.status === "needs_reconciliation" || Boolean(extractError(a)))) {
        return false;
      }
      return true;
    });
    return (
      <section className="panel" aria-label="Music MP3 variations" style={{ display: "grid", gap: "0.8rem" }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.75rem", flexWrap: "wrap" }}>
          <div>
            <h2 style={{ margin: 0 }}>{stage.label} variations</h2>
            <p style={{ margin: "0.2rem 0 0", fontSize: "0.85rem", opacity: 0.8 }}>
              Listen to all {audioArtifacts.length} {audioArtifacts.length === 1 ? "track" : "variations"} below, pick the version you want, or upload your own MP3.
            </p>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
            <label
              className="button button-outline"
              style={{ cursor: "pointer", margin: 0, display: "inline-flex", alignItems: "center", gap: "0.4rem" }}
            >
              <Upload size={14} />
              {uploadAudio.isPending ? "Uploading..." : "Upload MP3 / Audio"}
              <input
                type="file"
                accept=".mp3,.wav,.flac,.ogg,.m4a,audio/*"
                style={{ display: "none" }}
                disabled={uploadAudio.isPending}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (f) uploadAudio.mutate(f);
                  e.target.value = "";
                }}
              />
            </label>
            {!hasActive && (
              <>
                <select
                  aria-label="Suno vocal voice gender"
                  value={audioVoiceGender}
                  onChange={(e) => setAudioVoiceGender(e.target.value as "female" | "male" | "duet")}
                  style={{ width: "auto", margin: 0, fontSize: "0.84rem" }}
                >
                  <option value="female">Female voice (Default — clean high pitch)</option>
                  <option value="male">Male voice</option>
                  <option value="duet">Female + Male duet</option>
                </select>
                <Button
                  variant="outline"
                  disabled={runInline.isPending}
                  onClick={() =>
                    runInline.mutate({
                      path: `/songs/${songId}/workflow/run/${stage.key}?recreate=true&vocal_gender=${audioVoiceGender}`,
                    })
                  }
                >
                  <RotateCcw size={14} />
                  {runInline.isPending ? "Starting..." : "Regenerate with Suno"}
                </Button>
                <Button
                  variant="outline"
                  disabled={deleteRowArtifact.isPending}
                  style={{ color: "#9c1f1f", borderColor: "rgba(180,35,35,0.35)" }}
                  onClick={() => {
                    if (window.confirm("Delete all generated MP3 variations for this song? You can then click Start / run to regenerate.")) {
                      deleteRowArtifact.mutate(`/songs/${songId}/workflow/stage/${stage.key}`);
                    }
                  }}
                >
                  <Trash2 size={14} />
                  {deleteRowArtifact.isPending ? "Deleting..." : "Delete MP3s"}
                </Button>
              </>
            )}
            {(!stage.complete || hasFailed || !!inlineAction) && !hasActive && (
              <Button
                disabled={runInline.isPending}
                onClick={() =>
                  runInline.mutate({
                    path: `/songs/${songId}/workflow/run/${stage.key}?vocal_gender=${audioVoiceGender}`,
                  })
                }
              >
                {hasFailed ? <RotateCcw size={14} /> : <Play size={14} />}
                {runInline.isPending ? "Starting..." : "Generate / resume MP3"}
              </Button>
            )}
          </div>
        </div>
        <ErrorNotice error={runInline.error || deleteRowArtifact.error} />
        <div style={{ display: "grid", gap: "0.65rem" }}>
          {audioArtifacts.map((a, idx) => (
            <AudioVariationCard
              key={`${a.id}-${idx}`}
              artifact={a}
              index={idx}
              isSelecting={runInline.isPending}
              isDeleting={deleteRowArtifact.isPending}
              onSelect={(versionId) =>
                runInline.mutate({
                  path: `/songs/${songId}/workflow/audio/${versionId}/select`,
                })
              }
              onDelete={(versionId) =>
                deleteRowArtifact.mutate(`/songs/${songId}/workflow/audio/${versionId}`)
              }
            />
          ))}
        </div>
        {nonAudioArtifacts.length > 0 && (
          <div style={{ display: "grid", gap: "0.55rem" }}>
            {nonAudioArtifacts.map((a, index) => {
              const ad = (a.data || {}) as Record<string, unknown>;
              if (ad.kind === "audio_director_plan") {
                const isDone = a.status === "completed";
                const isStale = Boolean(ad.is_stale);
                const shotCount = Number(ad.shot_count || 0);
                const edlCount = Number(ad.edl_cut_count || 0);
                const actualDur = ad.actual_duration_sec ? Number(ad.actual_duration_sec) : null;
                const stepDur = ad.step_duration_seconds != null ? Number(ad.step_duration_seconds) : null;
                const estMax = ad.estimated_max_seconds != null ? Number(ad.estimated_max_seconds) : 25;
                const stepModel = String(ad.step_model || "gemini-3.5-flash-lite");
                const breakdown = (ad.camera_breakdown || {}) as Record<string, number>;
                const shotsList = Array.isArray(ad.shots) ? (ad.shots as Array<Record<string, unknown>>) : [];
                return (
                  <div
                    key={`${a.id}-${index}`}
                    style={{
                      padding: "0.85rem 1rem",
                      borderRadius: "10px",
                      border: isDone ? "1.5px solid #4f772d" : "1.5px solid #d97706",
                      background: isDone ? "rgba(79,119,45,0.05)" : "rgba(217,119,6,0.05)",
                      display: "grid",
                      gap: "0.6rem",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.6rem", flexWrap: "wrap" }}>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                        <strong>{a.label}</strong>
                        <span
                          className="badge"
                          style={{
                            background: isDone ? "rgba(34,139,34,0.16)" : "rgba(217,119,6,0.16)",
                            color: isDone ? "#1b5e20" : "#92400e",
                            fontWeight: 600,
                          }}
                        >
                          {runInline.isPending ? "Running..." : isDone ? "Completed" : isStale ? "Audio changed — refresh" : "Pending"}
                        </span>
                        <span style={{ fontSize: "0.78rem", opacity: 0.72 }}>
                          {stepModel} · {stepDur !== null ? `${stepDur.toFixed(1)}s` : "—"} / {estMax}s
                        </span>
                      </div>
                      <Button
                        variant={isDone ? "outline" : "default"}
                        disabled={runInline.isPending}
                        onClick={() =>
                          runInline.mutate({
                            path: `/songs/${songId}/workflow/audio/analyze-shots`,
                          })
                        }
                      >
                        <RotateCcw size={14} />
                        {runInline.isPending
                          ? "Analyzing MP3..."
                          : isDone
                            ? "Re-analyze Selected MP3"
                            : "Run Audio-Directed Shot Plan"}
                      </Button>
                    </div>

                    {isDone && shotCount > 0 ? (
                      <>
                        <div style={{ display: "flex", gap: "0.55rem", flexWrap: "wrap", fontSize: "0.83rem" }}>
                          {actualDur !== null && (
                            <span className="badge" style={{ background: "#fff", border: "1px solid rgba(0,0,0,0.12)" }}>
                              Real Suno Audio: <strong>{actualDur.toFixed(1)}s</strong>
                            </span>
                          )}
                          <span className="badge" style={{ background: "#fff", border: "1px solid rgba(0,0,0,0.12)" }}>
                            Images / Cameras to Create: <strong>{shotCount}</strong>
                          </span>
                          {edlCount > 0 && (
                            <span className="badge" style={{ background: "#fff", border: "1px solid rgba(0,0,0,0.12)" }}>
                              Broadcast Cuts (2–3.8s): <strong>{edlCount}</strong>
                            </span>
                          )}
                          {Object.entries(breakdown).map(([k, v]) => (
                            <span key={k} className="badge" style={{ background: "rgba(79,119,45,0.1)", color: "#1b5e20" }}>
                              {v} {k.replaceAll("_", " ")}
                            </span>
                          ))}
                        </div>
                        <details>
                          <summary style={{ cursor: "pointer", fontSize: "0.84rem", fontWeight: 600, color: "#1b5e20" }}>
                            Inspect all {shotsList.length} planned shots &amp; Omni vocal sync cues
                          </summary>
                          <div style={{ display: "grid", gap: "0.4rem", marginTop: "0.5rem", maxHeight: "260px", overflowY: "auto" }}>
                            {shotsList.map((sh, sIdx) => {
                              const sLyrics = String(sh.sung_lyrics || "").trim();
                              const cType = String(sh.camera_type || "shot").replaceAll("_", " ");
                              const dur = String(sh.clip_duration_seconds || sh.duration_sec || "");
                              return (
                                <div
                                  key={sIdx}
                                  style={{
                                    padding: "0.45rem 0.6rem",
                                    borderRadius: "6px",
                                    background: "#fff",
                                    border: "1px solid rgba(0,0,0,0.08)",
                                    fontSize: "0.8rem",
                                    display: "grid",
                                    gap: "0.2rem",
                                  }}
                                >
                                  <div style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", flexWrap: "wrap" }}>
                                    <strong>
                                      Shot #{sIdx + 1} · {cType} ({dur}s)
                                    </strong>
                                    <span style={{ opacity: 0.75 }}>{String(sh.dominant_instrument || "")}</span>
                                  </div>
                                  {sLyrics && (
                                    <div style={{ color: "#1b5e20", fontWeight: 600 }}>
                                      Omni Lip-Sync Lyrics: &ldquo;{sLyrics}&rdquo;
                                    </div>
                                  )}
                                  <div style={{ opacity: 0.8 }}>{String(sh.image_prompt || "")}</div>
                                </div>
                              );
                            })}
                          </div>
                        </details>
                      </>
                    ) : (
                      <p style={{ margin: 0, fontSize: "0.83rem", opacity: 0.85 }}>
                        Click <strong>Use this version</strong> on your favorite Suno MP3 above (or click <strong>Run Audio-Directed Shot Plan</strong>) to listen to the real MP3 and plan the exact number of shots, vocal close-ups, and crowd/instrument cuts before moving to Images.
                      </p>
                    )}
                  </div>
                );
              }
              const err = extractError(a);
              return (
                <div
                  key={`${a.id}-${index}`}
                  style={{
                    padding: "0.6rem 0.75rem",
                    borderRadius: "8px",
                    border: err ? "1px solid rgba(200,40,40,0.35)" : "1px solid rgba(0,0,0,0.08)",
                    background: err ? "rgba(200,40,40,0.05)" : "rgba(0,0,0,0.02)",
                    display: "grid",
                    gap: "0.25rem",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                    <strong>{a.label}</strong>
                    <span className="badge">{a.status.replaceAll("_", " ")}</span>
                  </div>
                  {err && (
                    <pre style={{ margin: 0, whiteSpace: "pre-wrap", overflowWrap: "anywhere", fontSize: "0.82rem", color: "#9c1f1f" }}>
                      {err}
                    </pre>
                  )}
                </div>
              );
            })}
          </div>
        )}
      </section>
    );
  }

  if (isImageGallery) {
    return (
      <section className="panel" aria-label="Stage artifacts" style={{ display: "grid", gap: "0.75rem" }}>
        <CharacterCastingPanel
          songId={songId}
          selectedStyle={recreateStyle || undefined}
          onApproved={(aid) => setRecreateDeityRef(aid)}
        />
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.75rem", flexWrap: "wrap" }}>
          <div>
            <h2 style={{ margin: 0 }}>{stage.label} artifacts</h2>
            <p style={{ margin: "0.2rem 0 0", fontSize: "0.85rem", opacity: 0.8 }}>
              {imageArtifacts.length} {imageArtifacts.length === 1 ? "image" : "images"} — click any image to open popup &amp; full screen
            </p>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
            {!hasActive && firstImageSvId && (
              <>
                <select
                  aria-label="Artwork style for recreating all images"
                  value={recreateStyle}
                  onChange={(e) => setRecreateStyle(e.target.value)}
                  style={{ width: "auto", margin: 0, fontSize: "0.84rem" }}
                >
                  <option value="">Song style (from Create Song)</option>
                  <option value="mythological_vfx">Live-Action Epic Mythological Realism (IMAX VFX)</option>
                  <option value="realistic_grandeur">Realistic Grandeur (Cinema)</option>
                  <option value="digital_art">Digital painting</option>
                  <option value="oil_painting">Oil painting</option>
                  <option value="watercolor">Watercolor</option>
                  <option value="3d">3D / Temple Murti</option>
                  <option value="realistic">Realistic</option>
                </select>
                <select
                  aria-label="Image engine for recreating all images"
                  value={recreateEngine}
                  onChange={(e) => setRecreateEngine(e.target.value)}
                  style={{ width: "auto", margin: 0, fontSize: "0.84rem" }}
                >
                  <option value="gemini">Gemini (Nano Banana — Default)</option>
                  <option value="z_image">Z-Image Turbo</option>
                  <option value="openai">ChatGPT (latest)</option>
                  <option value="flux_ultra">Flux 1.1 Pro Ultra</option>
                </select>
                <select
                  aria-label="Visual mode for recreating all images"
                  value={recreateVisualMode}
                  onChange={(e) => setRecreateVisualMode(e.target.value)}
                  style={{ width: "auto", margin: 0, fontSize: "0.84rem" }}
                >
                  <option value="multi_scene">Multi-Scene</option>
                  <option value="single_image_360">1 Image → 360° Rig (Locked Env)</option>
                  <option value="single_image_3d_orbit">1 Image → 3D Kling Orbit (6 sweeps)</option>
                  <option value="single_image_motion">1 Image → Multi-Motion ($0)</option>
                  <option value="single_image_local_vfx">1 Image → Local Drone VFX ($0 video)</option>
                </select>
                <select
                  aria-label="Deity murti reference photo"
                  value={recreateDeityRef}
                  onChange={(e) => setRecreateDeityRef(e.target.value)}
                  style={{ width: "auto", maxWidth: "170px", margin: 0, fontSize: "0.84rem" }}
                >
                  <option value="">No murti ref</option>
                  {(deityRefs.data ?? []).map((r) => (
                    <option key={r.id} value={r.id}>
                      {r.filename}
                    </option>
                  ))}
                </select>
                <label
                  className="button button-outline"
                  style={{ cursor: "pointer", margin: 0, display: "inline-flex", alignItems: "center", gap: "0.3rem", fontSize: "0.84rem" }}
                >
                  <Upload size={13} />
                  {uploadDeityRef.isPending ? "Uploading..." : "Upload murti ref"}
                  <input
                    type="file"
                    accept=".png,.jpg,.jpeg,.webp,image/*"
                    style={{ display: "none" }}
                    disabled={uploadDeityRef.isPending}
                    onChange={(e) => {
                      const f = e.target.files?.[0];
                      if (f) uploadDeityRef.mutate(f);
                      e.target.value = "";
                    }}
                  />
                </label>
                <Button
                  variant="outline"
                  disabled={studioActionBusy !== "" || recreateAllImages.isPending || stage.artifacts.length === 0}
                  onClick={async () => {
                    const t0 = Date.now();
                    setStudioActionBusy("img_qa");
                    setDetailTab("logs");
                    setAutoReturnToArtifacts(false);
                    setStudioActionStep({
                      key: "qa_scan_images",
                      step: (stage.pipeline_steps || []).length + 1,
                      label: "Vision QA Scan (All Storyboard Images)",
                      status: "running",
                      started_at: new Date(t0).toISOString(),
                      estimated_max_seconds: 25,
                      summary: `Auditing ${stage.artifacts.length} storyboard images for anatomy, cloning, style & defects...`,
                    });
                    try {
                      const res = await api<{ scanned: number; flagged_shots: number[] }>(
                        `/songs/${songId}/qa-scan-images`,
                        { method: "POST" },
                      );
                      const okMsg =
                        res.flagged_shots.length > 0
                          ? `QA scanned ${res.scanned} images — Flagged: #${res.flagged_shots.join(", #")} (click any red card to fix)`
                          : `QA scanned ${res.scanned} images — all clean!`;
                      setStudioActionMsg(okMsg);
                      setStudioActionStep((prev) =>
                        prev ? { ...prev, status: "completed", duration_seconds: (Date.now() - t0) / 1000, summary: okMsg } : null,
                      );
                      await cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
                      setDetailTab("artifacts");
                    } catch (e) {
                      const errMsg = `Image QA scan failed: ${(e as Error).message}`;
                      setStudioActionMsg(errMsg);
                      setStudioActionStep((prev) =>
                        prev ? { ...prev, status: "failed", duration_seconds: (Date.now() - t0) / 1000, error: errMsg } : null,
                      );
                    } finally {
                      setStudioActionBusy("");
                    }
                  }}
                >
                  {studioActionBusy === "img_qa" ? "Scanning Images QA..." : "QA Scan Images"}
                </Button>
                <Button
                  variant="outline"
                  disabled={recreateAllImages.isPending}
                  onClick={() => {
                    if (window.confirm("Delete all current images (keeping Song & Suno MP3) and recreate them in the selected style?")) {
                      recreateAllImages.mutate();
                    }
                  }}
                >
                  <Trash2 size={14} />
                  {recreateAllImages.isPending ? "Recreating..." : "Delete all & recreate images"}
                </Button>
                <Button
                  variant="ghost"
                  disabled={deleteAllImages.isPending || recreateAllImages.isPending}
                  onClick={() => {
                    if (
                      window.confirm(
                        "Delete all generated images for this song? They will NOT be recreated automatically — you can click Start / run images step when ready.",
                      )
                    ) {
                      deleteAllImages.mutate();
                    }
                  }}
                >
                  <Trash2 size={14} />
                  {deleteAllImages.isPending ? "Deleting..." : "Delete all images"}
                </Button>
              </>
            )}
            {(!stage.complete || hasFailed || !!inlineAction) && !hasActive && (
              <>
                <select
                  aria-label="Scene image model"
                  value={imageEngine}
                  onChange={(e) => setImageEngine(e.target.value as "auto" | "openai" | "gemini" | "gemini_pro" | "z_image")}
                  style={{ width: "auto", margin: 0, fontSize: "0.84rem" }}
                >
                  <option value="gemini">Nano Banana Standard (~$0.04 · Default)</option>
                  <option value="gemini_pro">Nano Banana Pro (~$0.15 · Ultra)</option>
                  <option value="z_image">Z-Image Turbo (~$0.01 · Fast Test)</option>
                  <option value="openai">OpenAI GPT-Image (Direct OpenAI)</option>
                  <option value="auto">Auto (Nano Banana · OpenAI fallback)</option>
                </select>
                <Button
                  disabled={runInline.isPending}
                  onClick={() =>
                    runInline.mutate({
                      path: `/songs/${songId}/workflow/run/${stage.key}?image_engine=${encodeURIComponent(imageEngine)}`,
                    })
                  }
                >
                  {hasFailed || (stage.key === "assemble" && stage.complete) ? <RotateCcw size={14} /> : <Play size={14} />}
                  {runInline.isPending
                    ? "Starting..."
                    : hasFailed
                      ? `Restart / resume ${stage.label.toLowerCase()}`
                      : stage.key === "assemble" && stage.complete
                        ? "Restart / re-assemble 4K MP4"
                        : `Start / run ${stage.label.toLowerCase()} step`}
                </Button>
              </>
            )}
          </div>
        </div>

        {hasActive && (
          <div
            role="status"
            style={{
              padding: "0.6rem",
              borderRadius: "8px",
              background: "rgba(0,0,0,0.035)",
              display: "grid",
              gap: "0.3rem",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem" }}>
              <strong style={{ fontSize: "0.85rem" }}>Running {stage.label.toLowerCase()}...</strong>
              <Button
                variant="outline"
                disabled={stopInline.isPending}
                onClick={() => stopInline.mutate()}
                style={{ borderColor: "rgba(180,35,35,0.45)", color: "#9c1f1f", padding: "0.25rem 0.6rem", fontSize: "0.8rem" }}
              >
                <Square size={12} />
                {stopInline.isPending ? "Stopping..." : "Stop"}
              </Button>
            </div>
            <progress style={{ width: "100%" }} />
          </div>
        )}

        <ErrorNotice error={runInline.error || stopInline.error || recreateAllImages.error} />

        {(() => {
          // Map each existing image to its true 1-based shot slot (e.g. "Image 4" -> slot 4)
          // so deleting or regenerating Image 2 NEVER shifts Image 4 up into Scene 2!
          const bySlot = new Map<number, Artifact>();
          let maxSlot = 0;
          imageArtifacts.forEach((a, idx) => {
            const detPos = Number(((a as unknown as { details?: Record<string, unknown> }).details)?.position);
            const m = String(a.label || "").match(/\b(\d+)\b/);
            const slotNum = Number.isFinite(detPos) && detPos >= 0 ? detPos + 1 : m ? Number(m[1]) : idx + 1;
            bySlot.set(slotNum, a);
            if (slotNum > maxSlot) maxSlot = slotNum;
          });
          // Also read total planned slots from "Artwork plan · X/Y images" status artifact so trailing deleted/pending slots stay visible
          let plannedTotal = maxSlot;
          for (const stA of stage.artifacts) {
            const pm = String(stA.label || "").match(/\/\s*(\d+)\s*images/i);
            if (pm) {
              const n = Number(pm[1]);
              if (n > plannedTotal) plannedTotal = n;
            }
          }
          const totalSlots = Math.max(plannedTotal, maxSlot, imageArtifacts.length);

          // Build ordered slots 1..totalSlots grouped by scene_label (or locked 1:1 Scene N when no multi-shot scene_label)
          type SlotEntry = { slotNum: number; a?: Artifact };
          const groups: { sceneNum: number; label: string; items: SlotEntry[] }[] = [];
          for (let s = 1; s <= totalSlots; s++) {
            const a = bySlot.get(s);
            const rawLbl = a
              ? String(((a as unknown as { details?: Record<string, unknown> }).details)?.scene_label || "").trim()
              : "";
            const prev = groups[groups.length - 1];
            if (rawLbl && prev && prev.label === rawLbl) {
              prev.items.push({ slotNum: s, a });
            } else {
              groups.push({ sceneNum: s, label: rawLbl || `Scene ${s}`, items: [{ slotNum: s, a }] });
            }
          }

          const renderEmptySlot = (slotNum: number) => (
            <div
              key={`empty-slot-${slotNum}`}
              style={{
                border: "1.5px dashed rgba(107,114,128,0.45)",
                borderRadius: "10px",
                padding: "0.45rem",
                background: "rgba(249,250,251,0.85)",
                display: "grid",
                gap: "0.35rem",
                alignContent: "center",
                justifyItems: "center",
                textAlign: "center",
              }}
            >
              <div
                style={{
                  width: "100%",
                  aspectRatio: "16 / 9",
                  borderRadius: "6px",
                  background: "rgba(229,231,235,0.55)",
                  display: "grid",
                  placeItems: "center",
                  fontSize: "0.75rem",
                  color: "#6b7280",
                  padding: "0.35rem",
                }}
              >
                {hasActive ? "Generating..." : "Empty (Deleted)"}
              </div>
              <div style={{ fontSize: "0.78rem", fontWeight: 600, color: "#374151" }}>Image {slotNum}</div>
              {!hasActive && (
                <div style={{ fontSize: "0.68rem", color: "#6b7280" }}>Click Restart / resume images</div>
              )}
            </div>
          );

          if (groups.length === 0) return null;

          return (
            <div
              style={{
                display: "flex",
                flexWrap: "wrap",
                gap: "0.75rem",
                alignItems: "flex-start",
                width: "100%",
                maxWidth: "100%",
                boxSizing: "border-box",
              }}
            >
              {groups.map((grp, gIdx) => (
                <div
                  key={`${grp.label}-${grp.sceneNum}-${gIdx}`}
                  style={{
                    padding: "0.6rem 0.7rem",
                    borderRadius: "10px",
                    background: "rgba(255,255,255,0.85)",
                    border: "1.5px solid rgba(15,23,42,0.14)",
                    boxShadow: "0 1px 3px rgba(0,0,0,0.04)",
                    display: "grid",
                    gap: "0.5rem",
                    flex: "0 1 auto",
                    maxWidth: "100%",
                    boxSizing: "border-box",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.75rem" }}>
                    <strong style={{ fontSize: "0.82rem", color: "#111827" }}>
                      🎬 {grp.label === `Scene ${grp.sceneNum}` ? grp.label : `Scene ${gIdx + 1} · ${grp.label}`}
                    </strong>
                    <small
                      style={{
                        fontSize: "0.71rem",
                        fontWeight: 600,
                        color: "#4b5563",
                        background: "rgba(15,23,42,0.06)",
                        padding: "0.12rem 0.45rem",
                        borderRadius: "999px",
                        whiteSpace: "nowrap",
                      }}
                    >
                      {grp.items.length} {grp.items.length === 1 ? "image" : "images"}
                    </small>
                  </div>
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "0.6rem", alignItems: "flex-start" }}>
                    {grp.items.map(({ slotNum, a }) => (
                      <div key={a ? `${a.id}-${slotNum}` : `empty-slot-${slotNum}`} style={{ width: 158, maxWidth: "100%" }}>
                        {!a ? (
                          renderEmptySlot(slotNum)
                        ) : (
                          <ImageThumbTile
                            artifact={a}
                            selected={popupArtifact?.id === a.id || a === artifact}
                            onClick={() => {
                              setSelected(a.id);
                              setPopupArtifact(a);
                            }}
                            onDelete={a.delete_url ? () => deleteRowArtifact.mutate(a.delete_url!) : undefined}
                            onRecreateWithModel={
                              a.delete_url
                                ? (modelKey) => {
                                  const sep = a.delete_url!.includes("?") ? "&" : "?";
                                  deleteRowArtifact.mutate(`${a.delete_url}${sep}image_model=${encodeURIComponent(modelKey)}&auto_resume=true`);
                                }
                                : undefined
                            }
                            deleting={deleteRowArtifact.isPending}
                          />
                        )}
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          );
        })()}

        {otherArtifacts.length > 0 && (
          <div style={{ display: "grid", gap: "0.5rem" }}>
            {otherArtifacts.map((a, index) => {
              const err = extractError(a);
              return (
                <div
                  key={`${a.id}-${index}`}
                  style={{
                    padding: "0.65rem 0.75rem",
                    borderRadius: "8px",
                    border: err ? "1px solid rgba(200,40,40,0.35)" : "1px solid rgba(0,0,0,0.08)",
                    background: err ? "rgba(200,40,40,0.05)" : "rgba(0,0,0,0.02)",
                    display: "grid",
                    gap: "0.3rem",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                    <strong>{a.label}</strong>
                    <span className="badge">{a.status.replaceAll("_", " ")}</span>
                  </div>
                  {err && (
                    <pre style={{ margin: 0, whiteSpace: "pre-wrap", overflowWrap: "anywhere", fontSize: "0.82rem", color: "#9c1f1f" }}>
                      {err}
                    </pre>
                  )}
                </div>
              );
            })}
          </div>
        )}

        {popupArtifact && (
          <ImageLightboxModal
            artifact={popupArtifact}
            songId={songId}
            onPrev={
              imageArtifacts.length > 1
                ? () =>
                  setPopupArtifact(
                    imageArtifacts[(popupIndex - 1 + imageArtifacts.length) % imageArtifacts.length],
                  )
                : undefined
            }
            onNext={
              imageArtifacts.length > 1
                ? () =>
                  setPopupArtifact(
                    imageArtifacts[(popupIndex + 1) % imageArtifacts.length],
                  )
                : undefined
            }
            onClose={() => setPopupArtifact(null)}
          />
        )}
      </section>
    );
  }

  const isPostProcessing =
    stage.key === "lipsync" &&
    ((stage.planned_choreo_cuts || []).length > 0 ||
      stage.artifacts.some((a) => Boolean((a.data as Record<string, unknown> | undefined)?.is_choreographed_cut)));

  if (isPostProcessing) {
    const ppVideoArtifacts = stage.artifacts.filter(
      (a) => a.kind === "video" && Boolean(a.media_url) && Boolean((a.data as Record<string, unknown> | undefined)?.is_choreographed_cut),
    );
    const ppPlanned = stage.planned_choreo_cuts || [];
    const ppByIdx = new Map<number, Artifact>();
    for (const ca of ppVideoArtifacts) {
      const ci = Number((ca.data as Record<string, unknown> | undefined)?.cut_index ?? -1);
      if (ci >= 0) ppByIdx.set(ci, ca);
    }
    const ppSteps = stage.pipeline_steps || [];
    const ppDoneSteps = ppSteps.filter((st) => st.status === "completed").length;
    const ppRunningStep = ppSteps.find((st) => st.status === "running");
    const ppVocalEstCnt = ppPlanned.filter((pc) => Boolean(pc.needs_lipsync || pc.camera_type === "vocal_closeup")).length;
    const ppEstUsd = (ppVocalEstCnt * 0.014).toFixed(2);
    const activePpVid = ppVideoArtifacts.find((a) => a.id === selected) || ppVideoArtifacts[0] || null;
    const activePpIdx = activePpVid ? ppVideoArtifacts.findIndex((a) => a.id === activePpVid.id) : -1;
    const showPpPopup = videoPanelOpen && Boolean(activePpVid);
    // Default to Pipeline Logs while running (matching Song & Assemble 4K behavior)
    const effPpTab = ppRunningStep && autoReturnToArtifacts ? "logs" : detailTab;

    const actNames: Record<string, string> = {
      act1_cobalt: "Act 1 · Opening (Cobalt)",
      act2_amber: "Act 2 · Chorus Build (Amber)",
      act3_magenta: "Act 3 · Solo & Jam (Magenta)",
      act4_gold: "Act 4 · Peak Lift (Gold)",
      act5_finale: "Act 5 · Finale Climax",
    };
    type PpSlot = {
      cutIndex: number;
      actGrade: string;
      cameraIndex: number;
      cameraType: string;
      cameraMove: string;
      startSec: number;
      endSec: number;
      needsLipsync: boolean;
      artifact: Artifact | null;
    };
    const ppSlots: PpSlot[] =
      ppPlanned.length > 0
        ? ppPlanned.map((pc, idx) => {
            const ci = Number(pc.cut_index ?? idx);
            const art = ppByIdx.get(ci) || null;
            const ad = (art?.data as Record<string, unknown> | undefined) || {};
            return {
              cutIndex: ci,
              actGrade: String(pc.act_grade || ad.act_grade || "act2_amber"),
              cameraIndex: Number(pc.camera_index ?? ad.source_camera_index ?? 0),
              cameraType: String(pc.camera_type || ad.camera_type || ""),
              cameraMove: String(pc.camera_move || ad.camera_move || "cut"),
              startSec: Number(pc.start_sec ?? 0),
              endSec: Number(pc.end_sec ?? 0),
              needsLipsync: Boolean(pc.needs_lipsync || pc.camera_type === "vocal_closeup" || ad.lip_sync),
              artifact: art,
            };
          })
        : ppVideoArtifacts.map((ca, idx) => {
            const ad = (ca.data as Record<string, unknown> | undefined) || {};
            return {
              cutIndex: Number(ad.cut_index ?? idx),
              actGrade: String(ad.act_grade || "act2_amber"),
              cameraIndex: Number(ad.source_camera_index ?? 0),
              cameraType: String(ad.camera_type || ""),
              cameraMove: String(ad.camera_move || "cut"),
              startSec: 0,
              endSec: 0,
              needsLipsync: Boolean(ad.lip_sync),
              artifact: ca,
            };
          });
    const ppGroups: { key: string; title: string; items: PpSlot[] }[] = [];
    const ppGroupMap = new Map<string, { key: string; title: string; items: PpSlot[] }>();
    for (const sl of ppSlots) {
      let g = ppGroupMap.get(sl.actGrade);
      if (!g) {
        g = { key: sl.actGrade, title: actNames[sl.actGrade] || sl.actGrade.replaceAll("_", " "), items: [] };
        ppGroupMap.set(sl.actGrade, g);
        ppGroups.push(g);
      }
      g.items.push(sl);
    }
    const ppReadyCount = ppSlots.filter((s) => Boolean(s.artifact)).length;

    return (
      <div style={{ display: "grid", gridTemplateColumns: "1fr", gap: "0.85rem", alignItems: "start" }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem", flexWrap: "wrap" }}>
          <div style={{ display: "flex", gap: "0.35rem" }}>
            <button
              type="button"
              className={effPpTab === "artifacts" ? "primary" : "ghost"}
              onClick={() => {
                setAutoReturnToArtifacts(false);
                setDetailTab("artifacts");
              }}
              style={{ padding: "0.32rem 0.8rem", fontSize: "0.82rem", margin: 0 }}
            >
              Artifacts ({ppReadyCount}/{ppSlots.length} cuts)
            </button>
            <button
              type="button"
              className={effPpTab === "logs" ? "primary" : "ghost"}
              onClick={() => {
                setAutoReturnToArtifacts(false);
                setDetailTab("logs");
              }}
              style={{ padding: "0.32rem 0.8rem", fontSize: "0.82rem", margin: 0 }}
            >
              Pipeline Logs
              {ppSteps.length > 0 ? ` (${ppDoneSteps}/${ppSteps.length}${ppRunningStep ? " · Running" : ""})` : ""}
            </button>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
            <span className="badge">
              Local Choreography: $0.00 · Kling LipSync ({ppVocalEstCnt} vocal cuts): ~${ppEstUsd}
            </span>
            <Button
              disabled={runInline.isPending || Boolean(ppRunningStep)}
              onClick={() => {
                setAutoReturnToArtifacts(true);
                setDetailTab("logs");
                runInline.mutate({ path: `/songs/${songId}/workflow/run/lipsync` });
              }}
            >
              {ppRunningStep ? "Running Post-Processing..." : ppReadyCount > 0 ? "Re-run Post-Processing" : "Start / run Post-Processing"}
            </Button>
          </div>
        </div>

        <ErrorNotice error={runInline.error} />

        {effPpTab === "logs" ? (
          <section className="panel" style={{ display: "grid", gap: "0.65rem", padding: "0.95rem 1.05rem", background: "#fff" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.5rem" }}>
              <strong style={{ fontSize: "0.92rem" }}>
                Post-Processing (Camera Cuts &amp; Lip-Sync) · Pipeline Logs ({ppDoneSteps}/{ppSteps.length})
              </strong>
              <small style={{ opacity: 0.72 }}>Local Supersampled Camera Choreography ($0) + Vocal-Isolated Kling LipSync</small>
            </div>
            {ppSteps.length === 0 ? (
              <p style={{ margin: 0, fontSize: "0.85rem", opacity: 0.75 }}>
                Ready to run: {ppSlots.length} local camera-choreographed broadcast cuts ($0.00) + {ppVocalEstCnt} Kling LipSync vocal close-ups (~${ppEstUsd}). Click <strong>Start / run Post-Processing</strong> above.
              </p>
            ) : (
              <div style={{ display: "grid", gap: "0.45rem" }}>
                {ppSteps.map((st, sIdx) => {
                  const isRun = st.status === "running";
                  const isOk = st.status === "completed";
                  const isErr = st.status === "failed" || st.status === "error";
                  const elSec =
                    st.duration_seconds != null
                      ? Math.round(st.duration_seconds)
                      : st.started_at && isRun
                        ? Math.max(0, Math.round((liveNowMs - new Date(st.started_at).getTime()) / 1000))
                        : null;
                  const estSec = st.estimated_max_seconds != null ? Math.round(st.estimated_max_seconds) : null;
                  return (
                    <div
                      key={`${st.key}-${sIdx}`}
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: "0.6rem",
                        flexWrap: "wrap",
                        padding: "0.5rem 0.75rem",
                        borderRadius: 8,
                        border: isErr
                          ? "1px solid rgba(200,40,40,0.35)"
                          : isOk
                            ? "1px solid rgba(46,125,50,0.28)"
                            : isRun
                              ? "1px solid rgba(202,138,4,0.45)"
                              : "1px solid rgba(15,23,42,0.1)",
                        background: isErr
                          ? "rgba(200,40,40,0.05)"
                          : isOk
                            ? "rgba(46,125,50,0.05)"
                            : isRun
                              ? "rgba(250,204,21,0.08)"
                              : "rgba(15,23,42,0.02)",
                      }}
                    >
                      <div style={{ display: "grid", gap: "0.15rem" }}>
                        <strong style={{ fontSize: "0.82rem" }}>
                          {isOk ? "✓ " : isRun ? "⏳ " : isErr ? "⚠ " : "• "}
                          Step {st.step}: {st.label}
                        </strong>
                        {st.summary && <small style={{ opacity: 0.78 }}>{st.summary}</small>}
                        {st.error && <small style={{ color: "#9c1f1f" }}>{st.error}</small>}
                      </div>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", fontSize: "0.75rem", fontVariantNumeric: "tabular-nums" }}>
                        {st.model && <span className="badge">{st.model}</span>}
                        {elSec != null && (
                          <span className="badge">
                            {elSec}s{estSec != null ? ` / ${estSec}s` : ""}
                          </span>
                        )}
                        <span className="badge">{st.status}</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        ) : (
          <section className="panel" style={{ display: "grid", gap: "0.75rem" }}>
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.5rem" }}>
              <div>
                <h2 style={{ margin: 0 }}>Post-Processing · Final Scenes in Playback Order</h2>
                <p style={{ margin: "0.2rem 0 0", fontSize: "0.84rem", opacity: 0.8 }}>
                  {ppReadyCount}/{ppSlots.length} choreographed &amp; lip-synced cuts ready — click any ready cut to preview before Dumb Assemble 4K
                </p>
              </div>
            </div>
            <div style={{ display: "grid", gap: "0.65rem" }}>
              {ppGroups.map((grp) => (
                <div
                  key={grp.key}
                  style={{
                    border: "1px solid rgba(15,23,42,0.12)",
                    borderRadius: 10,
                    padding: "0.65rem 0.75rem",
                    background: "rgba(15,23,42,0.018)",
                    display: "grid",
                    gap: "0.55rem",
                  }}
                >
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                    <strong style={{ fontSize: "0.84rem" }}>🎬 {grp.title}</strong>
                    <span className="badge">
                      {grp.items.filter((i) => Boolean(i.artifact)).length}/{grp.items.length} clips
                    </span>
                  </div>
                  <div
                    style={{
                      display: "grid",
                      gridTemplateColumns: "repeat(auto-fill, minmax(205px, 1fr))",
                      gap: "0.65rem",
                    }}
                  >
                    {grp.items.map((sl) => {
                      const ca = sl.artifact;
                      const isSel = Boolean(ca && activePpVid?.id === ca.id);
                      const moveLbl = sl.cameraMove.replaceAll("_", " ");
                      const srcImg = storyboardImages?.[sl.cameraIndex] || storyboardImages?.[0];
                      const isLipSynced = Boolean(ca && (ca.data as Record<string, unknown> | undefined)?.lip_sync);
                      const isLipSyncRunning = Boolean(!isLipSynced && ca && String((ca.data as Record<string, unknown> | undefined)?.lipsync_status || "") === "running");
                      const isOriginalAsIs = sl.cameraMove === "original" || sl.cameraMove === "as_is" || sl.cameraMove === "static_wide";
                      const cutModelLbl = sl.needsLipsync
                        ? (isLipSynced ? "✓ Kling LipSync" : isLipSyncRunning ? "⏳ Lip-Syncing..." : "Kling LipSync")
                        : isOriginalAsIs
                          ? `Original Cam ${sl.cameraIndex + 1}`
                          : `Cam ${sl.cameraIndex + 1} · ${moveLbl}`;
                      const cutPriceLbl = `${sl.startSec.toFixed(1)}s–${sl.endSec.toFixed(1)}s · ${sl.needsLipsync ? "$0.014" : "$0"}`;
                      const provenanceRow = (
                        <div style={{ display: "flex", flexWrap: "wrap", gap: "0.28rem", marginTop: "0.28rem" }}>
                          {isOriginalAsIs ? (
                            <span
                              style={{
                                fontSize: "0.64rem",
                                fontWeight: 600,
                                padding: "0.1rem 0.42rem",
                                borderRadius: 999,
                                background: "rgba(16,185,129,0.14)",
                                color: "#047857",
                              }}
                            >
                              Original Cam {sl.cameraIndex + 1} (As-Is)
                            </span>
                          ) : (
                            <>
                              <span
                                style={{
                                  fontSize: "0.64rem",
                                  fontWeight: 600,
                                  padding: "0.1rem 0.42rem",
                                  borderRadius: 999,
                                  background: "rgba(37,99,235,0.12)",
                                  color: "#1d4ed8",
                                }}
                              >
                                Camera Cut · {moveLbl}
                              </span>
                              <span
                                style={{
                                  fontSize: "0.64rem",
                                  fontWeight: 600,
                                  padding: "0.1rem 0.42rem",
                                  borderRadius: 999,
                                  background: "rgba(15,23,42,0.08)",
                                  color: "#334155",
                                }}
                              >
                                from Original Cam {sl.cameraIndex + 1}
                              </span>
                            </>
                          )}
                          {sl.needsLipsync && (
                            <span
                              style={{
                                fontSize: "0.64rem",
                                fontWeight: 600,
                                padding: "0.1rem 0.42rem",
                                borderRadius: 999,
                                background: isLipSynced
                                  ? "rgba(46,125,50,0.16)"
                                  : isLipSyncRunning
                                    ? "rgba(37,99,235,0.16)"
                                    : "rgba(217,119,6,0.15)",
                                color: isLipSynced ? "#1b5e20" : isLipSyncRunning ? "#1d4ed8" : "#b45309",
                              }}
                            >
                              {isLipSynced ? "Lip-Sync ✓" : isLipSyncRunning ? "⏳ Lip-Syncing..." : "Lip-Sync Pending"}
                            </span>
                          )}
                        </div>
                      );
                      if (!ca) {
                        return (
                          <div key={`pp-pending-${sl.cutIndex}`} style={{ display: "grid", gap: "0.15rem" }}>
                            <VideoTileCard
                              artifact={{
                                id: `pp-pending-${sl.cutIndex}`,
                                kind: "video",
                                label: `Cut ${sl.cutIndex + 1} · ${sl.cameraType.replaceAll("_", " ")}`,
                                status: "pending",
                                data: {},
                              }}
                              sourceImage={srcImg}
                              selected={false}
                              pending
                              modelLabel={cutModelLbl}
                              priceLabel={cutPriceLbl}
                              onClick={() => {}}
                            />
                            {provenanceRow}
                          </div>
                        );
                      }
                      return (
                        <div key={ca.id} style={{ display: "grid", gap: "0.15rem" }}>
                          <VideoTileCard
                            artifact={{
                              ...ca,
                              label: `Cut ${sl.cutIndex + 1} · ${sl.cameraType.replaceAll("_", " ")}`,
                            }}
                            sourceImage={srcImg}
                            selected={isSel}
                            modelLabel={cutModelLbl}
                            priceLabel={cutPriceLbl}
                            onClick={() => {
                              setSelected(ca.id);
                              setVideoPanelOpen(true);
                            }}
                            onDelete={ca.delete_url ? () => deleteRowArtifact.mutate(ca.delete_url!) : undefined}
                            deleting={deleteRowArtifact.isPending}
                          />
                          {provenanceRow}
                        </div>
                      );
                    })}
                  </div>
                </div>
              ))}
            </div>
          </section>
        )}

        {showPpPopup && activePpVid && (
          <ImageLightboxModal
            artifact={activePpVid}
            songId={songId}
            onPrev={
              ppVideoArtifacts.length > 1 && activePpIdx >= 0
                ? () => setSelected(ppVideoArtifacts[(activePpIdx - 1 + ppVideoArtifacts.length) % ppVideoArtifacts.length].id)
                : undefined
            }
            onNext={
              ppVideoArtifacts.length > 1 && activePpIdx >= 0
                ? () => setSelected(ppVideoArtifacts[(activePpIdx + 1) % ppVideoArtifacts.length].id)
                : undefined
            }
            onClose={() => setVideoPanelOpen(false)}
          />
        )}
      </div>
    );
  }

  if (isVideoGallery) {
    const videoArtifacts = stage.artifacts.filter((a) => a.kind === "video" && Boolean(a.media_url));
    const otherVideoArtifacts = stage.artifacts.filter((a) => !(a.kind === "video" && Boolean(a.media_url)));
    const plannedShots: PlannedShot[] = stage.planned_shots || [];
    const masterVideoArtifacts = videoArtifacts.filter(
      (va) => !Boolean((va.data as Record<string, unknown> | undefined)?.is_choreographed_cut),
    );
    const choreoCutArtifacts = videoArtifacts.filter((va) =>
      Boolean((va.data as Record<string, unknown> | undefined)?.is_choreographed_cut),
    );
    const vidByPos = new Map<number, Artifact>();
    for (const va of masterVideoArtifacts) {
      const m = va.label.match(/(\d+)/);
      if (m) vidByPos.set(Number(m[1]) - 1, va);
    }
    const shotRows =
      plannedShots.length > 0
        ? plannedShots.map((ps) => {
          const existing = vidByPos.get(ps.position) || null;
          const pricing = estimateShotPricing(
            ps.fal_model,
            ps.duration_seconds,
            ps.pacing_zone || "",
            ps.motion_prompt || "",
            videoMotionEngine,
            Boolean(ps.chain_to_next) || videoKeyframeChain,
          );
          return { pos: ps.position, label: ps.label, existing, pricing };
        })
        : videoArtifacts.map((va, i) => {
          const m = va.label.match(/(\d+)/);
          const pos = m ? Number(m[1]) - 1 : i;
          const sd = ((va.data as Record<string, unknown>)?.shot as Record<string, unknown>) || {};
          const actualM = String((va.data as Record<string, unknown>)?.actual_model || sd.fal_model || "");
          const durS = Number(sd.clip_duration_seconds || sd.duration_seconds || 5);
          const pricing = estimateShotPricing(
            actualM,
            durS,
            String(sd.pacing_zone || ""),
            String(sd.motion_prompt || sd.video_prompt || ""),
            videoMotionEngine,
            videoKeyframeChain,
          );
          return { pos, label: va.label, existing: va, pricing };
        });
    const totalEstUsd = shotRows.reduce((acc, r) => acc + r.pricing.costUsd, 0);
    const remainingRows = shotRows.filter((r) => !r.existing);
    const remainingEstUsd = remainingRows.reduce((acc, r) => acc + r.pricing.costUsd, 0);
    const veoCount = shotRows.filter((r) => r.pricing.isVeo).length;
    const droneCount = shotRows.filter((r) => r.pricing.isDrone).length;
    const klingCount = shotRows.length - veoCount - droneCount;
    const activeVid = videoArtifacts.find((a) => a.id === selected) || videoArtifacts[0] || null;
    const activeVidIdx = activeVid ? videoArtifacts.findIndex((a) => a.id === activeVid.id) : -1;
    const showRightPanel = videoPanelOpen && Boolean(activeVid);
    const vidPipelineSteps = stage.pipeline_steps || [];
    const vidDoneSteps = vidPipelineSteps.filter((st) => st.status === "completed").length;
    const vidRunningStep = vidPipelineSteps.find((st) => st.status === "running");
    const plannedChoreoCuts = stage.planned_choreo_cuts || [];
    const choreoByCutIdx = new Map<number, Artifact>();
    for (const ca of choreoCutArtifacts) {
      const ci = Number((ca.data as Record<string, unknown> | undefined)?.cut_index ?? -1);
      if (ci >= 0) choreoByCutIdx.set(ci, ca);
    }
    return (
      <div
        style={{
          display: "grid",
          gridTemplateColumns: "1fr",
          gap: "0.85rem",
          alignItems: "start",
        }}
      >
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem", flexWrap: "wrap" }}>
          <div style={{ display: "flex", gap: "0.35rem" }}>
            <button
              type="button"
              className={detailTab === "artifacts" ? "primary" : "ghost"}
              onClick={() => setDetailTab("artifacts")}
              style={{ padding: "0.32rem 0.8rem", fontSize: "0.82rem", margin: 0 }}
            >
              Artifacts
            </button>
            <button
              type="button"
              className={detailTab === "logs" ? "primary" : "ghost"}
              onClick={() => setDetailTab("logs")}
              style={{ padding: "0.32rem 0.8rem", fontSize: "0.82rem", margin: 0 }}
            >
              Pipeline Logs
              {vidPipelineSteps.length > 0
                ? ` (${vidDoneSteps}/${vidPipelineSteps.length}${vidRunningStep ? " · Running" : ""})`
                : ""}
            </button>
          </div>
          {vidRunningStep && (
            <span style={{ fontSize: "0.78rem", color: "#8d6e00", fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>
              Running: {vidRunningStep.label}
              {(() => {
                const el = vidRunningStep.started_at
                  ? Math.max(0, Math.round((liveNowMs - new Date(vidRunningStep.started_at).getTime()) / 1000))
                  : null;
                const est = vidRunningStep.estimated_max_seconds ?? null;
                return el != null && est != null ? ` (${el}s / ${est}s)` : el != null ? ` (${el}s)` : "";
              })()}
            </span>
          )}
        </div>

        {detailTab === "logs" ? (
          <section
            className="panel"
            style={{ display: "grid", gap: "0.65rem", padding: "0.95rem 1.05rem", background: "#fff" }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
              <strong style={{ fontSize: "0.92rem" }}>Video Clips · Live Pipeline Logs ({vidDoneSteps}/{vidPipelineSteps.length})</strong>
              <small style={{ opacity: 0.7 }}>Master Omni Clips · Local Camera Choreography ($0) · Kling LipSync</small>
            </div>
            {vidPipelineSteps.length === 0 ? (
              <p style={{ margin: 0, fontSize: "0.85rem", opacity: 0.72 }}>No pipeline steps recorded yet. Click Start / run video clips to begin.</p>
            ) : (
              <div style={{ display: "grid", gap: "0.45rem" }}>
                {vidPipelineSteps.map((st, sIdx) => {
                  const isRun = st.status === "running";
                  const isOk = st.status === "completed";
                  const isErr = st.status === "failed" || st.status === "error";
                  const elSec =
                    st.duration_seconds != null
                      ? Math.round(st.duration_seconds)
                      : st.started_at && isRun
                        ? Math.max(0, Math.round((liveNowMs - new Date(st.started_at).getTime()) / 1000))
                        : null;
                  const estSec = st.estimated_max_seconds != null ? Math.round(st.estimated_max_seconds) : null;
                  return (
                    <div
                      key={`${st.key}-${sIdx}`}
                      style={{
                        display: "flex",
                        justifyContent: "space-between",
                        alignItems: "center",
                        gap: "0.6rem",
                        flexWrap: "wrap",
                        padding: "0.5rem 0.75rem",
                        borderRadius: 8,
                        border: isErr
                          ? "1px solid rgba(200,40,40,0.35)"
                          : isOk
                            ? "1px solid rgba(46,125,50,0.28)"
                            : isRun
                              ? "1px solid rgba(202,138,4,0.45)"
                              : "1px solid rgba(15,23,42,0.1)",
                        background: isErr
                          ? "rgba(200,40,40,0.05)"
                          : isOk
                            ? "rgba(46,125,50,0.05)"
                            : isRun
                              ? "rgba(250,204,21,0.08)"
                              : "rgba(15,23,42,0.02)",
                      }}
                    >
                      <div style={{ display: "grid", gap: "0.15rem" }}>
                        <strong style={{ fontSize: "0.82rem" }}>
                          {isOk ? "✓ " : isRun ? "⏳ " : isErr ? "⚠ " : "• "}
                          Step {st.step}: {st.label}
                        </strong>
                        {st.summary && <small style={{ opacity: 0.78 }}>{st.summary}</small>}
                        {st.error && <small style={{ color: "#9c1f1f" }}>{st.error}</small>}
                      </div>
                      <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", fontSize: "0.75rem", fontVariantNumeric: "tabular-nums" }}>
                        {st.model && <span className="badge">{st.model}</span>}
                        {elSec != null && (
                          <span className="badge">
                            {elSec}s{estSec != null ? ` / ${estSec}s` : ""}
                          </span>
                        )}
                        <span className="badge">{st.status}</span>
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>
        ) : (
        <section className="panel" aria-label="Video Clips artifacts" style={{ display: "grid", gap: "0.75rem", minWidth: 0 }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.75rem", flexWrap: "wrap" }}>
            <div>
              <h2 style={{ margin: 0 }}>{stage.label} artifacts</h2>
              <p style={{ margin: "0.2rem 0 0", fontSize: "0.85rem", opacity: 0.8 }}>
                {videoArtifacts.length} {videoArtifacts.length === 1 ? "clip" : "clips"} — click any clip to watch in popup
              </p>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
              <select
                aria-label="Motion model engine"
                value={videoMotionEngine}
                onChange={(e) => setVideoMotionEngine(e.target.value as "auto" | "local_vastai" | "omni12" | "hybrid" | "veo31" | "kling25")}
                style={{ width: "auto", margin: 0, fontSize: "0.8rem", padding: "0.35rem 0.55rem" }}
              >
                <option value="auto">Auto (Local Vast.ai · LTX-2.5 · $0)</option>
                <option value="local_vastai">All Local Vast.ai · LTX-2.5 ($0)</option>
                <option value="omni12">All Gemini Omni 1.2 Flash ($0.35/5s)</option>
                <option value="veo31">All Google Veo 3.1 Fast</option>
                <option value="kling25">All Kling 2.5 Turbo Pro ($0.35/5s)</option>
                <option value="hybrid">Smart Hybrid (Veo 3.1 Action + Kling 2.5)</option>
              </select>
              <label
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "0.3rem",
                  fontSize: "0.8rem",
                  padding: "0.3rem 0.55rem",
                  borderRadius: "6px",
                  border: "1px solid rgba(0,0,0,0.14)",
                  background: videoKeyframeChain ? "rgba(79,119,45,0.1)" : "#fff",
                  cursor: "pointer",
                  margin: 0,
                }}
                title="Interpolate each shot from Frame N to Frame N+1 using First-to-Last Frame chaining"
              >
                <input
                  type="checkbox"
                  checked={videoKeyframeChain}
                  onChange={(e) => setVideoKeyframeChain(e.target.checked)}
                  style={{ margin: 0 }}
                />
                First→Last chain
              </label>
              {videoArtifacts.length > 0 && (
                <Button
                  variant="outline"
                  onClick={() => setVideoPanelOpen((o) => !o)}
                >
                  {showRightPanel ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
                  {showRightPanel ? "Close popup" : "Open player popup"}
                </Button>
              )}
              {hasActive && (
                <Button
                  variant="outline"
                  disabled={stopInline.isPending}
                  onClick={() => stopInline.mutate()}
                  style={{ borderColor: "rgba(180,35,35,0.45)", color: "#9c1f1f" }}
                >
                  <Square size={12} />
                  {stopInline.isPending ? "Stopping..." : "Stop"}
                </Button>
              )}
              {(!stage.complete || hasFailed || !!inlineAction) && !hasActive && (
                <Button
                  disabled={runInline.isPending}
                  onClick={() =>
                    runInline.mutate({
                      path: `/songs/${songId}/workflow/run/video?motion_engine=${videoMotionEngine}&keyframe_chain=${videoKeyframeChain}`,
                    })
                  }
                >
                  {hasFailed ? <RotateCcw size={14} /> : <Play size={14} />}
                  {runInline.isPending
                    ? "Starting..."
                    : hasFailed || videoArtifacts.length > 0
                      ? "Restart / resume video clips"
                      : "Start / run video clips"}
                </Button>
              )}
            </div>
          </div>

          {hasActive && (
            <div
              role="status"
              style={{
                padding: "0.6rem 0.75rem",
                borderRadius: "8px",
                background: "rgba(0,0,0,0.035)",
                display: "grid",
                gap: "0.35rem",
              }}
            >
              <strong style={{ fontSize: "0.85rem" }}>Generating video clips...</strong>
              <progress style={{ width: "100%", height: "10px" }} />
            </div>
          )}

          <ErrorNotice error={runInline.error || stopInline.error || deleteRowArtifact.error} />

          {shotRows.length > 0 && (
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "0.75rem",
                flexWrap: "wrap",
                padding: "0.55rem 0.8rem",
                borderRadius: "8px",
                border: "1px solid rgba(79,119,45,0.28)",
                background: "rgba(79,119,45,0.06)",
                fontSize: "0.84rem",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", gap: "0.65rem", flexWrap: "wrap" }}>
                <strong>
                  Est. total ({shotRows.length} shots): ${totalEstUsd.toFixed(2)}
                </strong>
                <span style={{ opacity: 0.78 }}>
                  {[
                    veoCount > 0 ? `${veoCount} Veo 3.1 Fast` : "",
                    klingCount > 0 ? `${klingCount} ${videoMotionEngine === "kling25" || videoMotionEngine === "hybrid" ? "Kling 2.5 Pro" : videoMotionEngine === "omni12" ? "Omni 1.2 Flash" : "LTX-2.5 (Vast.ai · $0)"}` : "",
                    droneCount > 0 ? `${droneCount} Local Drone ($0)` : "",
                  ]
                    .filter(Boolean)
                    .join(" · ")}
                </span>
              </div>
              <div style={{ display: "flex", alignItems: "center", gap: "0.55rem", flexWrap: "wrap" }}>
                {remainingRows.length > 0 && remainingRows.length < shotRows.length && (
                  <strong style={{ color: "#1b5e20" }}>
                    To generate ({remainingRows.length} pending): ${remainingEstUsd.toFixed(2)}
                  </strong>
                )}
                {videoArtifacts.length > 0 && (
                  <Button
                    variant="outline"
                    disabled={studioActionBusy !== ""}
                    onClick={async () => {
                      const t0 = Date.now();
                      setStudioActionBusy("dc");
                      setDetailTab("logs");
                      setAutoReturnToArtifacts(false);
                      setStudioActionStep({
                        key: "qa_scan_clips",
                        step: (stage.pipeline_steps || []).length + 1,
                        label: "Vision QA Scan (All Video Clips)",
                        status: "running",
                        started_at: new Date(t0).toISOString(),
                        estimated_max_seconds: 30,
                        summary: "Inspecting frames at high detail for anatomy, blur, and visual consistency...",
                      });
                      try {
                        const res = await api<{ scanned: number; flagged_shots: number[] }>(
                          `/songs/${songId}/workflow/qa-clips`,
                          { method: "POST" },
                        );
                        const okMsg =
                          res.flagged_shots.length > 0
                            ? `QA scanned ${res.scanned} clips — Flagged shots: ${res.flagged_shots.join(", ")} (click any red card to retake)`
                            : `QA scanned ${res.scanned} clips — all clean!`;
                        setStudioActionMsg(okMsg);
                        setStudioActionStep((prev) =>
                          prev ? { ...prev, status: "completed", duration_seconds: (Date.now() - t0) / 1000, summary: okMsg } : null,
                        );
                        await cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
                        setDetailTab("artifacts");
                      } catch (e) {
                        const errMsg = `QA scan failed: ${(e as Error).message}`;
                        setStudioActionMsg(errMsg);
                        setStudioActionStep((prev) =>
                          prev ? { ...prev, status: "failed", duration_seconds: (Date.now() - t0) / 1000, error: errMsg } : null,
                        );
                      } finally {
                        setStudioActionBusy("");
                      }
                    }}
                    style={{ padding: "0.24rem 0.55rem", fontSize: "0.75rem" }}
                  >
                    {studioActionBusy === "dc" ? "Scanning QA..." : "QA Scan Clips"}
                  </Button>
                )}
              </div>
            </div>
          )}
          {studioActionMsg && (
            <div style={{ fontSize: "0.78rem", color: /failed|error/i.test(studioActionMsg) ? "#b91c1c" : "#15803d", fontWeight: 600 }}>{studioActionMsg}</div>
          )}

          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill, minmax(165px, 1fr))",
              gap: "0.65rem",
            }}
          >
            {shotRows.map((row) => {
              const srcImg = row.pos >= 0 && row.pos < storyboardImages.length ? storyboardImages[row.pos] : undefined;
              const priceStr = `${row.pricing.billableSec}s · $${row.pricing.costUsd.toFixed(2)}`;
              if (row.existing) {
                const a = row.existing;
                return (
                  <VideoTileCard
                    key={a.id}
                    artifact={a}
                    sourceImage={srcImg}
                    selected={showRightPanel && activeVid?.id === a.id}
                    modelLabel={row.pricing.modelLabel}
                    priceLabel={priceStr}
                    isVeo={row.pricing.isVeo}
                    isDrone={row.pricing.isDrone}
                    onClick={() => {
                      setSelected(a.id);
                      setVideoPanelOpen(true);
                    }}
                    onDelete={a.delete_url ? () => deleteRowArtifact.mutate(a.delete_url!) : undefined}
                    onRecreateWithModel={
                      a.delete_url
                        ? (modelKey) => {
                          const sep = a.delete_url!.includes("?") ? "&" : "?";
                          deleteRowArtifact.mutate(`${a.delete_url}${sep}video_model=${encodeURIComponent(modelKey)}&auto_resume=true`);
                        }
                        : undefined
                    }
                    deleting={deleteRowArtifact.isPending}
                  />
                );
              }
              return (
                <VideoTileCard
                  key={`planned-${row.pos}`}
                  artifact={{
                    id: `planned-${row.pos}`,
                    kind: "video",
                    label: row.label,
                    status: "pending",
                    data: {},
                  }}
                  sourceImage={srcImg}
                  selected={false}
                  pending
                  modelLabel={row.pricing.modelLabel}
                  priceLabel={priceStr}
                  isVeo={row.pricing.isVeo}
                  isDrone={row.pricing.isDrone}
                  onClick={() => { }}
                />
              );
            })}
          </div>

          {(plannedChoreoCuts.length > 0 || choreoCutArtifacts.length > 0) && (() => {
            const actNames: Record<string, string> = {
              act1_cobalt: "Act 1 · Opening (Cobalt)",
              act2_amber: "Act 2 · Chorus Build (Amber)",
              act3_magenta: "Act 3 · Solo & Jam (Magenta)",
              act4_gold: "Act 4 · Peak Lift (Gold)",
              act5_finale: "Act 5 · Finale Climax",
            };
            type CutSlot = {
              cutIndex: number;
              actGrade: string;
              cameraIndex: number;
              cameraType: string;
              cameraMove: string;
              startSec: number;
              endSec: number;
              needsLipsync: boolean;
              artifact: Artifact | null;
            };
            const slots: CutSlot[] =
              plannedChoreoCuts.length > 0
                ? plannedChoreoCuts.map((pc, idx) => {
                    const ci = Number(pc.cut_index ?? idx);
                    const art = choreoByCutIdx.get(ci) || null;
                    const ad = (art?.data as Record<string, unknown> | undefined) || {};
                    return {
                      cutIndex: ci,
                      actGrade: String(pc.act_grade || ad.act_grade || "act2_amber"),
                      cameraIndex: Number(pc.camera_index ?? ad.source_camera_index ?? 0),
                      cameraType: String(pc.camera_type || ad.camera_type || ""),
                      cameraMove: String(pc.camera_move || ad.camera_move || "cut"),
                      startSec: Number(pc.start_sec ?? 0),
                      endSec: Number(pc.end_sec ?? 0),
                      needsLipsync: Boolean(pc.needs_lipsync || pc.camera_type === "vocal_closeup" || ad.lip_sync),
                      artifact: art,
                    };
                  })
                : choreoCutArtifacts.map((ca, idx) => {
                    const ad = (ca.data as Record<string, unknown> | undefined) || {};
                    return {
                      cutIndex: Number(ad.cut_index ?? idx),
                      actGrade: String(ad.act_grade || "act2_amber"),
                      cameraIndex: Number(ad.source_camera_index ?? 0),
                      cameraType: String(ad.camera_type || ""),
                      cameraMove: String(ad.camera_move || "cut"),
                      startSec: 0,
                      endSec: 0,
                      needsLipsync: Boolean(ad.lip_sync),
                      artifact: ca,
                    };
                  });
            const groups: { key: string; title: string; items: CutSlot[] }[] = [];
            const groupMap = new Map<string, { key: string; title: string; items: CutSlot[] }>();
            for (const sl of slots) {
              let g = groupMap.get(sl.actGrade);
              if (!g) {
                g = { key: sl.actGrade, title: actNames[sl.actGrade] || sl.actGrade.replaceAll("_", " "), items: [] };
                groupMap.set(sl.actGrade, g);
                groups.push(g);
              }
              g.items.push(sl);
            }
            const readyChoreoCount = slots.filter((s) => Boolean(s.artifact)).length;
            return (
              <div style={{ display: "grid", gap: "0.65rem", marginTop: "0.35rem" }}>
                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.5rem" }}>
                  <strong style={{ fontSize: "0.9rem" }}>
                    Choreographed Broadcast Cuts ({readyChoreoCount}/{slots.length} ready · $0 Local + Kling LipSync)
                  </strong>
                  <small style={{ opacity: 0.75 }}>
                    Scene / Act boxes from Camera Choreography Script — empty slots fill automatically after Master Clips finish
                  </small>
                </div>
                <div style={{ display: "grid", gap: "0.65rem" }}>
                  {groups.map((grp) => (
                    <div
                      key={grp.key}
                      style={{
                        border: "1px solid rgba(15,23,42,0.12)",
                        borderRadius: 10,
                        padding: "0.6rem 0.7rem",
                        background: "rgba(15,23,42,0.018)",
                        display: "grid",
                        gap: "0.5rem",
                      }}
                    >
                      <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                        <strong style={{ fontSize: "0.82rem" }}>🎬 {grp.title}</strong>
                        <span className="badge">
                          {grp.items.filter((i) => Boolean(i.artifact)).length}/{grp.items.length} cuts
                        </span>
                      </div>
                      <div
                        style={{
                          display: "grid",
                          gridTemplateColumns: "repeat(auto-fill, minmax(190px, 1fr))",
                          gap: "0.5rem",
                        }}
                      >
                        {grp.items.map((sl) => {
                          const ca = sl.artifact;
                          const isSel = Boolean(ca && activeVid?.id === ca.id);
                          const moveLbl = sl.cameraMove.replaceAll("_", " ");
                          if (!ca) {
                            return (
                              <div
                                key={`pending-cut-${sl.cutIndex}`}
                                style={{
                                  padding: "0.5rem 0.6rem",
                                  borderRadius: 8,
                                  border: "1px dashed rgba(15,23,42,0.24)",
                                  background: "rgba(255,255,255,0.65)",
                                  display: "grid",
                                  gap: "0.22rem",
                                  opacity: 0.82,
                                }}
                              >
                                <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.35rem" }}>
                                  <strong style={{ fontSize: "0.78rem", color: "#475569" }}>
                                    ⏳ Cut {sl.cutIndex + 1} (Pending)
                                  </strong>
                                  <span className="badge" style={{ fontSize: "0.66rem" }}>
                                    {sl.needsLipsync ? "Kling LipSync" : `Cam ${sl.cameraIndex + 1}`}
                                  </span>
                                </div>
                                <div style={{ fontSize: "0.72rem", color: "#64748b" }}>
                                  {moveLbl} · {sl.cameraType.replaceAll("_", " ")}
                                </div>
                                <div style={{ fontSize: "0.68rem", color: "#94a3b8" }}>
                                  {sl.startSec.toFixed(1)}s–{sl.endSec.toFixed(1)}s · Local $0
                                </div>
                              </div>
                            );
                          }
                          return (
                            <button
                              key={ca.id}
                              type="button"
                              onClick={() => {
                                setSelected(ca.id);
                                setVideoPanelOpen(true);
                              }}
                              style={{
                                textAlign: "left",
                                padding: "0.5rem 0.6rem",
                                borderRadius: 8,
                                border: isSel ? "2px solid #2e7d32" : "1px solid rgba(46,125,50,0.28)",
                                background: isSel ? "rgba(46,125,50,0.08)" : "#fff",
                                cursor: "pointer",
                                display: "grid",
                                gap: "0.25rem",
                              }}
                            >
                              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.35rem" }}>
                                <strong style={{ fontSize: "0.78rem", color: "#111827" }}>
                                  ▶ Cut {sl.cutIndex + 1}
                                </strong>
                                <span
                                  style={{
                                    fontSize: "0.68rem",
                                    fontWeight: 600,
                                    padding: "0.1rem 0.4rem",
                                    borderRadius: 999,
                                    background: sl.needsLipsync ? "rgba(46,125,50,0.14)" : "rgba(15,23,42,0.07)",
                                    color: sl.needsLipsync ? "#1b5e20" : "#334155",
                                  }}
                                >
                                  {sl.needsLipsync ? "Kling LipSync" : `Cam ${sl.cameraIndex + 1}`}
                                </span>
                              </div>
                              <div style={{ fontSize: "0.72rem", color: "#475569", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                                {moveLbl} · {sl.cameraType.replaceAll("_", " ")}
                              </div>
                              <div style={{ fontSize: "0.68rem", color: "#64748b", whiteSpace: "nowrap", overflow: "hidden", textOverflow: "ellipsis" }}>
                                {sl.startSec.toFixed(1)}s–{sl.endSec.toFixed(1)}s · Ready
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  ))}
                </div>
              </div>
            );
          })()}

          {otherVideoArtifacts.length > 0 && (
            <div style={{ display: "grid", gap: "0.5rem" }}>
              {otherVideoArtifacts.map((a, index) => {
                const err = extractError(a);
                return (
                  <div
                    key={`${a.id}-${index}`}
                    style={{
                      padding: "0.65rem 0.75rem",
                      borderRadius: "8px",
                      border: err ? "1px solid rgba(200,40,40,0.35)" : "1px solid rgba(0,0,0,0.08)",
                      background: err ? "rgba(200,40,40,0.05)" : "rgba(0,0,0,0.02)",
                      display: "grid",
                      gap: "0.3rem",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                      <strong>{a.label}</strong>
                      <span className="badge">{a.status.replaceAll("_", " ")}</span>
                    </div>
                    {err && (
                      <pre style={{ margin: 0, whiteSpace: "pre-wrap", overflowWrap: "anywhere", fontSize: "0.82rem", color: "#9c1f1f" }}>
                        {err}
                      </pre>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>
        )}

        {showRightPanel && activeVid && (
          <ImageLightboxModal
            artifact={activeVid}
            songId={songId}
            onPrev={
              videoArtifacts.length > 1 && activeVidIdx >= 0
                ? () =>
                  setSelected(
                    videoArtifacts[(activeVidIdx - 1 + videoArtifacts.length) % videoArtifacts.length].id,
                  )
                : undefined
            }
            onNext={
              videoArtifacts.length > 1 && activeVidIdx >= 0
                ? () =>
                  setSelected(
                    videoArtifacts[(activeVidIdx + 1) % videoArtifacts.length].id,
                  )
                : undefined
            }
            onClose={() => setVideoPanelOpen(false)}
          />
        )}
      </div>
    );
  }

  return (
    <div className="song-artifact-columns">
      <section className="panel song-artifact-list" aria-label="Stage artifacts">
        <h2>{stage.label} artifacts</h2>
        <p>
          {stage.artifacts.length}{" "}
          {stage.artifacts.length === 1 ? "artifact" : "artifacts"}
        </p>

        {hasActive && (() => {
          const activeArt = stage.artifacts.find((a) => ACTIVE_STATUSES.has(a.status));
          const activePct =
            activeArt?.data && typeof activeArt.data === "object" && typeof (activeArt.data as Record<string, unknown>).progress_pct === "number"
              ? Number((activeArt.data as Record<string, unknown>).progress_pct)
              : null;
          return (
            <div
              role="status"
              style={{
                padding: "0.6rem",
                borderRadius: "8px",
                background: "rgba(0,0,0,0.035)",
                display: "grid",
                gap: "0.35rem",
                marginBottom: "0.5rem",
              }}
            >
              <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.5rem" }}>
                <strong style={{ fontSize: "0.85rem" }}>
                  {activePct !== null
                    ? `Uploading ${activePct}%...`
                    : `Running ${stage.label.toLowerCase()}...`}
                </strong>
                <Button
                  variant="outline"
                  disabled={stopInline.isPending}
                  onClick={() => stopInline.mutate()}
                  style={{ borderColor: "rgba(180,35,35,0.45)", color: "#9c1f1f", padding: "0.25rem 0.6rem", fontSize: "0.8rem" }}
                >
                  <Square size={12} />
                  {stopInline.isPending ? "Stopping..." : "Stop"}
                </Button>
              </div>
              {activePct !== null ? (
                <progress value={activePct} max={100} style={{ width: "100%", height: "10px" }} />
              ) : (
                <progress style={{ width: "100%", height: "10px" }} />
              )}
            </div>
          );
        })()}
        <ErrorNotice error={runInline.error || stopInline.error || deleteRowArtifact.error} />
        {(!stage.complete || hasFailed || !!inlineAction || stage.key === "song" || stage.key === "extended" || stage.key === "assemble" || stage.key === "youtube") && !hasActive && (
          <div style={{ marginBottom: "0.5rem", display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            {stage.key === "youtube" ? (
              <div style={{ display: "grid", gap: "0.65rem", width: "100%", minWidth: 0, boxSizing: "border-box" }}>
                <div style={{ padding: "0.6rem", borderRadius: "8px", border: "1px solid rgba(0,0,0,0.1)", background: "rgba(0,0,0,0.02)", display: "grid", gap: "0.4rem", boxSizing: "border-box", minWidth: 0, maxWidth: "100%", overflow: "hidden" }}>
                  <span style={{ fontSize: "0.72rem", fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em", opacity: 0.65 }}>
                    1. Packaging (Title, Desc & Tags)
                  </span>
                  <select
                    aria-label="YouTube package language"
                    value={ytPackageLang}
                    onChange={(e) => setYtPackageLang(e.target.value === "song" ? "song" : "en")}
                    style={{ width: "100%", margin: 0, fontSize: "0.84rem" }}
                  >
                    <option value="en">English (Pan-India / Global)</option>
                    <option value="song">Match Song Language</option>
                  </select>
                  <Button
                    disabled={runInline.isPending || hasActive}
                    style={{ width: "100%", whiteSpace: "normal", justifyContent: "center" }}
                    onClick={() =>
                      runInline.mutate({
                        path: `/songs/${songId}/workflow/run/youtube?package_language=${ytPackageLang}&channel_name=${encodeURIComponent(selectedYtChannel?.title || "")}`,
                      })
                    }
                  >
                    <Youtube size={14} />
                    {runInline.isPending ? "Generating..." : "Generate Package"}
                  </Button>
                </div>

                <div style={{ padding: "0.6rem", borderRadius: "8px", border: "1px solid rgba(0,0,0,0.1)", background: "rgba(0,0,0,0.02)", display: "grid", gap: "0.4rem", boxSizing: "border-box", minWidth: 0, maxWidth: "100%", overflow: "hidden" }}>
                  <span style={{ fontSize: "0.72rem", fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em", opacity: 0.65 }}>
                    2. 9:16 Vertical Short
                  </span>
                  <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
                    <select
                      aria-label="YouTube Short duration"
                      value={shortSeconds}
                      onChange={(e) => setShortSeconds(Number(e.target.value) || 28)}
                      style={{ width: "68px", margin: 0, fontSize: "0.82rem", flexShrink: 0, padding: "0.35rem 0.3rem" }}
                    >
                      <option value={15}>15s</option>
                      <option value={25}>25s</option>
                      <option value={28}>28s</option>
                      <option value={30}>30s</option>
                      <option value={45}>45s</option>
                    </select>
                    <Button
                      variant="outline"
                      disabled={runInline.isPending || hasActive}
                      style={{ flex: 1, minWidth: 0, justifyContent: "center", whiteSpace: "normal", padding: "0.4rem 0.45rem", fontSize: "0.82rem" }}
                      onClick={() =>
                        runInline.mutate({
                          path: `/songs/${songId}/workflow/run/youtube_short?short_seconds=${shortSeconds}`,
                        })
                      }
                    >
                      <Video size={14} />
                      Create Short
                    </Button>
                  </div>
                </div>

                <div style={{ padding: "0.6rem", borderRadius: "8px", border: "1px solid rgba(79,119,45,0.28)", background: "rgba(79,119,45,0.05)", display: "grid", gap: "0.4rem", boxSizing: "border-box", minWidth: 0, maxWidth: "100%", overflow: "hidden" }}>
                  <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.35rem" }}>
                    <span style={{ fontSize: "0.72rem", fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em", opacity: 0.75 }}>
                      3. Publish to Channel
                    </span>
                    <Link to="/youtube" style={{ fontSize: "0.74rem" }}>
                      Channels →
                    </Link>
                  </div>
                  <select
                    aria-label="Target YouTube channel"
                    value={selectedYtChannel?.id || ""}
                    onChange={(e) => setYtChannelId(e.target.value)}
                    style={{ width: "100%", margin: 0, fontSize: "0.84rem" }}
                  >
                    {activeYtChannels.length === 0 ? (
                      <option value="">No channel connected</option>
                    ) : (
                      activeYtChannels.map((c) => (
                        <option key={c.id} value={c.id}>{c.title}</option>
                      ))
                    )}
                  </select>
                  <select
                    aria-label="YouTube upload privacy"
                    value={ytPrivacy}
                    onChange={(e) => setYtPrivacy((e.target.value as "private" | "unlisted" | "public") || "private")}
                    style={{ width: "100%", margin: 0, fontSize: "0.84rem" }}
                  >
                    <option value="private">Visibility: Private</option>
                    <option value="unlisted">Visibility: Unlisted</option>
                    <option value="public">Visibility: Public</option>
                  </select>
                  <Button
                    disabled={runInline.isPending || studioActionBusy !== "" || activeYtChannels.length === 0}
                    style={{ width: "100%", whiteSpace: "normal", justifyContent: "center" }}
                    onClick={async () => {
                      setStudioActionBusy("dc");
                      setStudioActionMsg("");
                      try {
                        const res = await api<{
                          content_type: string;
                          queued: Array<{ language: string; label: string; channel: string }>;
                          skipped: Array<{ language: string; label: string; channel: string; status: string }>;
                          missing_channels: Array<{ language: string; label: string; content_type: string }>;
                        }>(`/songs/${songId}/workflow/upload-all-editions?privacy=${ytPrivacy}`, { method: "POST" });
                        const parts: string[] = [];
                        if (res.queued.length > 0) {
                          parts.push(
                            `Queued: ${res.queued.map((q) => `${q.label} → ${q.channel}`).join(", ")}`,
                          );
                        }
                        if (res.skipped.length > 0) {
                          parts.push(
                            `Already uploaded/queued: ${res.skipped.map((s) => `${s.label} (${s.channel})`).join(", ")}`,
                          );
                        }
                        if (res.missing_channels.length > 0) {
                          parts.push(
                            `⚠️ No YouTube channel mapped yet for: ${res.missing_channels.map((m) => `${m.label} (${m.content_type})`).join(", ")} — go to YouTube Channels to assign each language channel!`,
                          );
                        }
                        setStudioActionMsg(parts.join(" · ") || "No editions ready to upload.");
                        await cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
                      } catch (e) {
                        setStudioActionMsg(`Auto-upload failed: ${(e as Error).message}`);
                      } finally {
                        setStudioActionBusy("");
                      }
                    }}
                  >
                    <Upload size={14} />
                    {studioActionBusy === "dc" ? "Routing & Queuing..." : "Auto-Upload All Mapped Languages"}
                  </Button>
                  {(() => {
                    const hasShortArt = stage.artifacts.some(
                      (a) =>
                        a.source === "youtube-short" ||
                        Boolean((a.data as Record<string, unknown> | undefined)?.is_native_short),
                    );
                    const isNativeShortProd = stage.artifacts.some(
                      (a) => Boolean((a.data as Record<string, unknown> | undefined)?.is_native_short),
                    );
                    return (
                      <>
                        {isNativeShortProd ? (
                          <Button
                            disabled={runInline.isPending || activeYtChannels.length === 0}
                            style={{ width: "100%", whiteSpace: "normal", justifyContent: "center", background: "#dc2626", borderColor: "#dc2626" }}
                            onClick={() => setYtUploadModal({ videoKind: "short", label: "YouTube Short (9:16)" })}
                          >
                            <Upload size={14} />
                            Upload as YouTube Short (9:16)
                          </Button>
                        ) : (
                          <>
                            <Button
                              variant="outline"
                              disabled={runInline.isPending || activeYtChannels.length === 0}
                              style={{ width: "100%", whiteSpace: "normal", justifyContent: "center" }}
                              onClick={() => setYtUploadModal({ videoKind: "long" })}
                            >
                              <Upload size={14} />
                              Upload Long Video (Manual Channel)
                            </Button>
                            <Button
                              variant="outline"
                              disabled={runInline.isPending || activeYtChannels.length === 0 || !hasShortArt}
                              style={{ width: "100%", whiteSpace: "normal", justifyContent: "center" }}
                              onClick={() => setYtUploadModal({ videoKind: "short" })}
                            >
                              <Upload size={14} />
                              Upload 9:16 Short
                            </Button>
                          </>
                        )}
                      </>
                    );
                  })()}
                  {(() => {
                    const pkgArt = stage.artifacts.find((a) => (a.data as Record<string, unknown> | undefined)?.artifact_type === "youtube_package");
                    const uvs = Array.isArray((pkgArt?.data as Record<string, unknown> | undefined)?.upload_videos)
                      ? ((pkgArt?.data as Record<string, unknown>).upload_videos as Array<{ label: string; kind: string; asset_id: string }>)
                      : [];
                    const langUvs = uvs.filter((v) => v.kind.startsWith("lang_"));
                    return langUvs.map((lv) => (
                      <Button
                        key={lv.asset_id}
                        variant="outline"
                        disabled={runInline.isPending || activeYtChannels.length === 0}
                        style={{ width: "100%", whiteSpace: "normal", justifyContent: "center" }}
                        onClick={() => setYtUploadModal({ videoKind: lv.kind, label: lv.label })}
                      >
                        <Upload size={14} />
                        Upload {lv.label}
                      </Button>
                    ));
                  })()}
                </div>
              </div>
            ) : stage.key === "extended" ? (
              <div style={{ display: "grid", gap: "0.45rem", width: "100%" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, fontSize: "0.85rem", fontWeight: 600 }}>
                    Minutes:
                    <input
                      type="number"
                      aria-label="Extended broadcast target minutes"
                      min={5}
                      max={180}
                      value={extMinutes}
                      onChange={(e) => setExtMinutes(Math.max(5, Math.min(180, Number(e.target.value) || 8)))}
                      style={{ width: "78px", margin: 0, padding: "0.35rem 0.45rem" }}
                    />
                  </label>
                  {[8, 15, 30, 60, 180].map((m) => (
                    <button
                      key={m}
                      type="button"
                      onClick={() => setExtMinutes(m)}
                      style={{
                        border: extMinutes === m ? "1.5px solid #4f772d" : "1px solid rgba(0,0,0,0.16)",
                        background: extMinutes === m ? "rgba(79,119,45,0.12)" : "#fff",
                        borderRadius: "999px",
                        padding: "0.2rem 0.55rem",
                        fontSize: "0.78rem",
                        cursor: "pointer",
                      }}
                    >
                      {m >= 60 ? `${m / 60}h` : `${m}m`}
                    </button>
                  ))}
                  <Button
                    disabled={runInline.isPending || hasActive}
                    onClick={() =>
                      runInline.mutate({
                        path: `/songs/${songId}/workflow/run/extended?target_minutes=${Math.max(5, Math.min(180, extMinutes))}`,
                      })
                    }
                  >
                    <Repeat size={14} />
                    {runInline.isPending
                      ? "Queuing..."
                      : `Build ${extMinutes}m broadcast (2.5s seamless loop)`}
                  </Button>
                </div>
                <span style={{ fontSize: "0.78rem", opacity: 0.72 }}>
                  Optional step — enter any duration (5–180 min) or skip straight to the YouTube tab to upload your 4K Master MP4.
                </span>
              </div>
            ) : stage.key === "assemble" ? (
              <div style={{ display: "grid", gap: "0.4rem", width: "100%" }}>
                <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                  <input
                    type="text"
                    aria-label="Optional on-video title overlay (leave blank for none)"
                    placeholder="Optional title on video (leave blank for none)"
                    value={assembleOverlayText}
                    onChange={(e) => setAssembleOverlayText(e.target.value)}
                    style={{ flex: "1 1 220px", minWidth: "180px", margin: 0, padding: "0.4rem 0.55rem", fontSize: "0.85rem" }}
                  />
                  <Button
                    disabled={runInline.isPending}
                    onClick={() =>
                      runInline.mutate({
                        path: `/songs/${songId}/workflow/run/assemble?title_overlay_text=${encodeURIComponent(assembleOverlayText.trim())}&smart_clip_extension=${smartClipExtend ? "true" : "false"}&ai_foley=${finAiFoley ? "true" : "false"}&beat_sync=${finBeatSync ? "true" : "false"}&speed_ramp=${finSpeedRamp ? "true" : "false"}&title_cards=${finTitleCards ? "true" : "false"}&cinemascope_239=${finCinemaScope ? "true" : "false"}&color_match=${finColorMatch ? "true" : "false"}&impact_physics=${finImpactPhysics ? "true" : "false"}&burn_subtitles=${finBurnSubs ? "true" : "false"}&show_chapter_labels=${finChapterLabels ? "true" : "false"}&story_order_forward=${finStoryOrder ? "true" : "false"}`,
                      })
                    }
                  >
                    {hasFailed || stage.complete ? <RotateCcw size={14} /> : <Play size={14} />}
                    {runInline.isPending
                      ? "Starting..."
                      : hasFailed
                        ? "Restart / resume assemble 4k"
                        : stage.complete
                          ? "Restart / re-assemble 4K MP4"
                          : "Assemble 4K MP4"}
                  </Button>
                </div>
                <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", flexWrap: "wrap", fontSize: "0.8rem" }}>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }} title="Generate frame-synced AI foley sound effects per clip via MMAudio (~$0.01/clip, cached)">
                    <input type="checkbox" checked={finAiFoley} onChange={(e) => setFinAiFoley(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    AI Foley SFX
                  </label>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }} title="Snap combat and building cuts directly onto musical drum transients">
                    <input type="checkbox" checked={finBeatSync} onChange={(e) => setFinBeatSync(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    Beat-sync cuts
                  </label>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }} title="Apply Baahubali-style fast-into-0.55x slow-motion speed-ramping on peak climax clashes">
                    <input type="checkbox" checked={finSpeedRamp} onChange={(e) => setFinSpeedRamp(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    Impact slow-mo ramp
                  </label>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }} title="Render molten-gold opening title reveal and poetic closing epilogue card">
                    <input type="checkbox" checked={finTitleCards} onChange={(e) => setFinTitleCards(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    Title &amp; epilogue cards
                  </label>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }} title="Add 2.39:1 IMAX / CinemaScope anamorphic widescreen letterbox framing">
                    <input type="checkbox" checked={finCinemaScope} onChange={(e) => setFinCinemaScope(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    2.39:1 CinemaScope
                  </label>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }} title="Automatically match exposure & white balance shot-to-shot toward the scene anchor">
                    <input type="checkbox" checked={finColorMatch} onChange={(e) => setFinColorMatch(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    Color match
                  </label>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }} title="Add physical camera shake, 2-frame impact flash, and 40Hz sub-bass boom on climax hits">
                    <input type="checkbox" checked={finImpactPhysics} onChange={(e) => setFinImpactPhysics(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    Impact shake + boom
                  </label>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }} title="Always generate & burn clean English subtitles (auto-translates non-English songs/narrations; .srt also saved for YouTube CC)">
                    <input type="checkbox" checked={finBurnSubs} onChange={(e) => setFinBurnSubs(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    English subtitles (always on)
                  </label>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }} title="Show lower-third scene/chapter labels on video (OFF by default for clean cinema)">
                    <input type="checkbox" checked={finChapterLabels} onChange={(e) => setFinChapterLabels(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    Chapter labels
                  </label>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }}>
                    <input type="checkbox" checked={smartClipExtend} onChange={(e) => setSmartClipExtend(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    Smart clip extend
                  </label>
                  <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, cursor: "pointer" }} title="For story-tied songs: keep Acts strictly forward in time (Act 1 -> Act 2 -> Climax -> Finale) and show the final shot ONLY ONCE at the very end">
                    <input type="checkbox" checked={finStoryOrder} onChange={(e) => setFinStoryOrder(e.target.checked)} style={{ width: "auto", margin: 0 }} />
                    Story Order (Forward Only)
                  </label>
                </div>
                <span style={{ fontSize: "0.76rem", opacity: 0.72 }}>
                  Unified 70mm filmic color grade &amp; 35mm fine grain are applied automatically on every 4K master.
                </span>
                <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap", marginTop: "0.2rem" }}>
                  <Button
                    variant="outline"
                    disabled={studioActionBusy !== ""}
                    onClick={async () => {
                      const t0 = Date.now();
                      setStudioActionBusy("preview");
                      setDetailTab("logs");
                      setAutoReturnToArtifacts(false);
                      setStudioActionMsg("Rendering 720p Director's Rough Cut (~15s)...");
                      setStudioActionStep({
                        key: "preview_rough_cut",
                        step: (stage.pipeline_steps || []).length + 1,
                        label: "Preview Rough Cut (720p FFmpeg)",
                        status: "running",
                        started_at: new Date(t0).toISOString(),
                        estimated_max_seconds: 25,
                        summary: "Stitching clips with 0.45s crossfades & master audio at 720p...",
                      });
                      try {
                        await api(
                          `/songs/${songId}/workflow/preview-cut?cinemascope_239=${finCinemaScope ? "true" : "false"}&beat_sync=${finBeatSync ? "true" : "false"}&speed_ramp=${finSpeedRamp ? "true" : "false"}&title_cards=${finTitleCards ? "true" : "false"}&smart_clip_extension=${smartClipExtend ? "true" : "false"}`,
                          { method: "POST" },
                        );
                        const okMsg = "720p Rough Cut Preview ready! Select it in Assemble 4K artifacts.";
                        setStudioActionMsg(okMsg);
                        setStudioActionStep((prev) =>
                          prev ? { ...prev, status: "completed", duration_seconds: (Date.now() - t0) / 1000, summary: okMsg } : null,
                        );
                        await cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
                        setDetailTab("artifacts");
                      } catch (e) {
                        const errMsg = `Preview failed: ${(e as Error).message}`;
                        setStudioActionMsg(errMsg);
                        setStudioActionStep((prev) =>
                          prev ? { ...prev, status: "failed", duration_seconds: (Date.now() - t0) / 1000, error: errMsg } : null,
                        );
                      } finally {
                        setStudioActionBusy("");
                      }
                    }}
                    style={{ padding: "0.3rem 0.6rem", fontSize: "0.78rem" }}
                  >
                    <Play size={13} />
                    {studioActionBusy === "preview" ? "Rendering 720p..." : "Preview Rough Cut (720p)"}
                  </Button>
                  <Button
                    variant="outline"
                    disabled={studioActionBusy !== ""}
                    onClick={async () => {
                      const t0 = Date.now();
                      setStudioActionBusy("trailer");
                      setDetailTab("logs");
                      setAutoReturnToArtifacts(false);
                      setStudioActionMsg("Auto-cutting 9:16 Vertical Trailer (Shorts / Reels)...");
                      setStudioActionStep({
                        key: "vertical_trailer",
                        step: (stage.pipeline_steps || []).length + 1,
                        label: "9:16 Vertical Trailer (Shorts / Reels)",
                        status: "running",
                        started_at: new Date(t0).toISOString(),
                        estimated_max_seconds: 35,
                        summary: "Smart-cropping peak clips to 9:16 vertical format with audio...",
                      });
                      try {
                        await api(`/songs/${songId}/workflow/vertical-trailer?target_seconds=24`, { method: "POST" });
                        const okMsg = "9:16 Vertical Trailer ready! Select it in Assemble 4K artifacts.";
                        setStudioActionMsg(okMsg);
                        setStudioActionStep((prev) =>
                          prev ? { ...prev, status: "completed", duration_seconds: (Date.now() - t0) / 1000, summary: okMsg } : null,
                        );
                        await cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
                        setDetailTab("artifacts");
                      } catch (e) {
                        const errMsg = `Trailer failed: ${(e as Error).message}`;
                        setStudioActionMsg(errMsg);
                        setStudioActionStep((prev) =>
                          prev ? { ...prev, status: "failed", duration_seconds: (Date.now() - t0) / 1000, error: errMsg } : null,
                        );
                      } finally {
                        setStudioActionBusy("");
                      }
                    }}
                    style={{ padding: "0.3rem 0.6rem", fontSize: "0.78rem" }}
                  >
                    <Video size={13} />
                    {studioActionBusy === "trailer" ? "Cutting 9:16..." : "9:16 Vertical Trailer (Shorts)"}
                  </Button>
                  <Button
                    variant="outline"
                    onClick={() => {
                      const shotCount = storyboardImages.filter((a) => a.kind === "image").length || 12;
                      if (!dcOpen && dcOrder.length === 0 && shotCount > 0) {
                        setDcOrder(Array.from({ length: shotCount }, (_, idx) => idx));
                      }
                      setDcOpen((v) => !v);
                    }}
                    style={{ padding: "0.3rem 0.6rem", fontSize: "0.78rem" }}
                  >
                    {dcOpen ? "Hide Director's Cut" : "Director's Cut Timeline"}
                  </Button>
                </div>
                {studioActionMsg && (
                  <div style={{ fontSize: "0.78rem", color: /failed|error/i.test(studioActionMsg) ? "#b91c1c" : "#15803d", fontWeight: 600 }}>{studioActionMsg}</div>
                )}
                {stage.complete && (
                  <div
                    style={{
                      marginTop: "0.35rem",
                      padding: "0.65rem 0.75rem",
                      borderRadius: "10px",
                      border: "1px solid rgba(101, 163, 13, 0.28)",
                      background: "rgba(101, 163, 13, 0.05)",
                      display: "grid",
                      gap: "0.45rem",
                    }}
                  >
                    <strong style={{ fontSize: "0.82rem" }}>Multi-Language 4K Editions (For Separate Language Channels)</strong>
                    <div style={{ display: "flex", gap: "0.65rem", flexWrap: "wrap", fontSize: "0.78rem" }}>
                      {([
                        ["en", "English"],
                        ["te", "Telugu (తెలుగు)"],
                        ["hi", "Hindi (हिन्दी)"],
                        ["ta", "Tamil"],
                        ["kn", "Kannada"],
                        ["es", "Spanish"],
                      ] as Array<[string, string]>).map(([code, lbl]) => {
                        const checked = langEdSelected.includes(code);
                        return (
                          <label key={code} style={{ display: "inline-flex", alignItems: "center", gap: "0.3rem", margin: 0, cursor: "pointer" }}>
                            <input
                              type="checkbox"
                              checked={checked}
                              onChange={(e) => {
                                if (e.target.checked) {
                                  setLangEdSelected((prev) => Array.from(new Set([...prev, code])));
                                } else {
                                  setLangEdSelected((prev) => prev.filter((x) => x !== code));
                                }
                              }}
                              style={{ width: "auto", margin: 0 }}
                            />
                            {lbl}
                          </label>
                        );
                      })}
                    </div>
                    <div style={{ display: "flex", alignItems: "center", gap: "0.65rem", flexWrap: "wrap", fontSize: "0.77rem" }}>
                      <select
                        value={langEdVoice}
                        onChange={(e) => setLangEdVoice(e.target.value as "male" | "female")}
                        style={{ margin: 0, padding: "0.25rem 0.45rem", fontSize: "0.77rem", width: "auto" }}
                      >
                        <option value="male">Voice: Male Narrator</option>
                        <option value="female">Voice: Female Narrator</option>
                      </select>
                      <label
                        style={{ display: "inline-flex", alignItems: "center", gap: "0.3rem", margin: 0, cursor: "pointer" }}
                        title="Unchecked = Option A (~15s instant 4K stream-copy audio-swap). Checked = Option B (also translates & renders native-script on-screen cards)."
                      >
                        <input
                          type="checkbox"
                          checked={langEdLocalizeOverlays}
                          onChange={(e) => setLangEdLocalizeOverlays(e.target.checked)}
                          style={{ width: "auto", margin: 0 }}
                        />
                        Also translate on-screen Location &amp; Fact cards (Option B · slower)
                      </label>
                    </div>
                    <div>
                      <Button
                        variant="outline"
                        disabled={studioActionBusy !== "" || langEdSelected.length === 0}
                        style={{ padding: "0.3rem 0.65rem", fontSize: "0.78rem" }}
                        onClick={async () => {
                          const t0 = Date.now();
                          setStudioActionBusy("lang_ed");
                          setDetailTab("logs");
                          setAutoReturnToArtifacts(false);
                          const modeLbl = langEdLocalizeOverlays ? "Option B (Localized Cards)" : "Option A (Fast 4K Audio-Swap)";
                          setStudioActionMsg(`Generating ${langEdSelected.join(", ").toUpperCase()} 4K editions (${modeLbl})...`);
                          setStudioActionStep({
                            key: "language_editions",
                            step: (stage.pipeline_steps || []).length + 1,
                            label: `Multi-Language 4K Editions (${langEdSelected.join(", ").toUpperCase()})`,
                            status: "running",
                            started_at: new Date(t0).toISOString(),
                            estimated_max_seconds: langEdLocalizeOverlays ? 180 : 45,
                            summary: `Culturally adapting narration, generating native Neural voiceovers & muxing 4K masters (${modeLbl})...`,
                          });
                          try {
                            const res = await api<{ created: string[] }>(`/songs/${songId}/workflow/language-editions`, {
                              method: "POST",
                              body: JSON.stringify({
                                languages: langEdSelected,
                                voice_gender: langEdVoice,
                                localize_overlays: langEdLocalizeOverlays,
                              }),
                            });
                            const okMsg = `Created 4K editions: ${res.created.map((x) => x.toUpperCase()).join(", ")} — ready to download or upload to each language YouTube channel!`;
                            setStudioActionMsg(okMsg);
                            setStudioActionStep((prev) =>
                              prev ? { ...prev, status: "completed", duration_seconds: (Date.now() - t0) / 1000, summary: okMsg } : null,
                            );
                            await cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
                            setDetailTab("artifacts");
                          } catch (e) {
                            const errMsg = `Language editions failed: ${(e as Error).message}`;
                            setStudioActionMsg(errMsg);
                            setStudioActionStep((prev) =>
                              prev ? { ...prev, status: "failed", duration_seconds: (Date.now() - t0) / 1000, error: errMsg } : null,
                            );
                          } finally {
                            setStudioActionBusy("");
                          }
                        }}
                      >
                        {studioActionBusy === "lang_ed" ? "Generating Language Editions..." : `Generate ${langEdSelected.map((x) => x.toUpperCase()).join(" + ")} 4K Editions`}
                      </Button>
                    </div>
                  </div>
                )}
                {dcOpen && dcOrder.length > 0 && (
                  <div
                    style={{
                      padding: "0.55rem",
                      borderRadius: "10px",
                      border: "1px solid var(--border)",
                      background: "var(--surface)",
                      display: "grid",
                      gap: "0.45rem",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem" }}>
                      <span style={{ fontSize: "0.78rem", fontWeight: 700 }}>
                        Director&apos;s Cut Timeline (Reorder, Hide Shots &amp; Pick Cut Transitions)
                      </span>
                      <Button
                        disabled={studioActionBusy !== ""}
                        onClick={async () => {
                          setStudioActionBusy("dc");
                          try {
                            const activeOrder = dcOrder.filter((s) => !dcExcluded[s]);
                            await api(`/songs/${songId}/workflow/directors-cut`, {
                              method: "POST",
                              body: JSON.stringify({ shot_order: activeOrder, transitions: dcTransitions }),
                            });
                            setStudioActionMsg(`Director's Cut saved (${activeOrder.length} active shots). Click Preview or Assemble 4K!`);
                          } catch (e) {
                            setStudioActionMsg(`Save failed: ${(e as Error).message}`);
                          } finally {
                            setStudioActionBusy("");
                          }
                        }}
                        style={{ padding: "0.25rem 0.6rem", fontSize: "0.76rem" }}
                      >
                        {studioActionBusy === "dc" ? "Saving..." : "Save Cut"}
                      </Button>
                    </div>
                    <div style={{ display: "flex", gap: "0.45rem", overflowX: "auto", paddingBottom: "0.2rem" }}>
                      {dcOrder.map((shotIdx, posIdx) => {
                        const isHidden = !!dcExcluded[shotIdx];
                        return (
                          <div
                            key={`${shotIdx}-${posIdx}`}
                            style={{
                              minWidth: "126px",
                              padding: "0.4rem",
                              borderRadius: "8px",
                              border: "1px solid var(--border)",
                              opacity: isHidden ? 0.45 : 1,
                              display: "grid",
                              gap: "0.3rem",
                              fontSize: "0.74rem",
                            }}
                          >
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontWeight: 700 }}>
                              <span>Shot {shotIdx + 1}</span>
                              <button
                                type="button"
                                onClick={() => setDcExcluded((prev) => ({ ...prev, [shotIdx]: !prev[shotIdx] }))}
                                style={{ fontSize: "0.68rem", padding: "0.1rem 0.3rem", cursor: "pointer" }}
                              >
                                {isHidden ? "Show" : "Hide"}
                              </button>
                            </div>
                            <div style={{ display: "flex", gap: "0.25rem" }}>
                              <button
                                type="button"
                                disabled={posIdx === 0}
                                onClick={() => {
                                  if (posIdx === 0) return;
                                  const next = [...dcOrder];
                                  [next[posIdx - 1], next[posIdx]] = [next[posIdx], next[posIdx - 1]];
                                  setDcOrder(next);
                                }}
                                style={{ flex: 1, fontSize: "0.72rem", padding: "0.1rem", cursor: "pointer" }}
                              >
                                ←
                              </button>
                              <button
                                type="button"
                                disabled={posIdx === dcOrder.length - 1}
                                onClick={() => {
                                  if (posIdx === dcOrder.length - 1) return;
                                  const next = [...dcOrder];
                                  [next[posIdx], next[posIdx + 1]] = [next[posIdx + 1], next[posIdx]];
                                  setDcOrder(next);
                                }}
                                style={{ flex: 1, fontSize: "0.72rem", padding: "0.1rem", cursor: "pointer" }}
                              >
                                →
                              </button>
                            </div>
                            {posIdx < dcOrder.length - 1 && (
                              <select
                                aria-label={`Transition after shot ${shotIdx + 1}`}
                                value={dcTransitions[String(posIdx)] || "auto"}
                                onChange={(e) =>
                                  setDcTransitions((prev) => ({ ...prev, [String(posIdx)]: e.target.value }))
                                }
                                style={{ margin: 0, padding: "0.18rem", fontSize: "0.7rem" }}
                              >
                                <option value="auto">Cut: Auto</option>
                                <option value="hard_cut">Hard Cut</option>
                                <option value="fade">Crossfade</option>
                                <option value="fadeblack">Dip Black</option>
                                <option value="flash_white">Flash Impact</option>
                              </select>
                            )}
                          </div>
                        );
                      })}
                    </div>
                  </div>
                )}
              </div>
            ) : stage.key === "song" ? (
              <div style={{ display: "grid", gap: "0.45rem", width: "100%" }}>
                <label style={{ margin: 0, fontSize: "0.8rem", display: "grid", gap: "0.25rem" }}>
                  Duration override ({songDurationUnit === "auto" ? "Auto · LLM decides" : songDurationUnit === "min" ? "minutes, max 10m" : "seconds, max 600s"})
                  <div style={{ display: "flex", alignItems: "center", gap: "0.35rem", flexWrap: "wrap" }}>
                    <input
                      type={songDurationUnit === "auto" ? "text" : "number"}
                      min={songDurationUnit === "min" ? 0.25 : 15}
                      max={songDurationUnit === "min" ? 10 : 600}
                      step="any"
                      aria-label="Song duration override"
                      disabled={songDurationUnit === "auto"}
                      value={songDurationUnit === "auto" ? "Auto (LLM)" : songDurationText}
                      onChange={(e) => {
                        if (songDurationUnit === "auto") return;
                        const raw = e.target.value;
                        setSongDurationText(raw);
                        const n = Number(raw);
                        if (raw.trim() !== "" && Number.isFinite(n) && n > 0) {
                          const secs = Math.round(songDurationUnit === "min" ? n * 60 : n);
                          if (secs >= 15 && secs <= 600) {
                            setSongDurationOverride(secs);
                          }
                        }
                      }}
                      onBlur={() => {
                        if (songDurationUnit === "auto") return;
                        const n = Number(songDurationText);
                        const rawSecs = Number.isFinite(n) && n > 0 ? (songDurationUnit === "min" ? n * 60 : n) : songDurationOverride || 180;
                        const clamped = Math.max(15, Math.min(600, Math.round(rawSecs)));
                        setSongDurationOverride(clamped);
                        setSongDurationText(songDurationUnit === "min" ? String(Number((clamped / 60).toFixed(2))) : String(clamped));
                      }}
                      style={{ width: "86px", margin: 0, padding: "0.3rem 0.45rem", fontSize: "0.84rem" }}
                    />
                    <select
                      aria-label="Duration override unit"
                      value={songDurationUnit}
                      onChange={(e) => {
                        const v = e.target.value;
                        setSongDurationUnit(v === "auto" ? "auto" : v === "min" ? "min" : "sec");
                      }}
                      style={{ width: "auto", margin: 0, padding: "0.3rem 0.4rem", fontSize: "0.82rem" }}
                    >
                      <option value="auto">Auto (LLM)</option>
                      <option value="min">min</option>
                      <option value="sec">sec</option>
                    </select>
                    <button
                      type="button"
                      onClick={() => setSongDurationUnit("auto")}
                      style={{
                        border: songDurationUnit === "auto" ? "1.5px solid #4f772d" : "1px solid rgba(0,0,0,0.16)",
                        background: songDurationUnit === "auto" ? "rgba(79,119,45,0.12)" : "#fff",
                        borderRadius: "999px",
                        padding: "0.18rem 0.48rem",
                        fontSize: "0.75rem",
                        fontWeight: songDurationUnit === "auto" ? 600 : 400,
                        cursor: "pointer",
                      }}
                    >
                      Auto
                    </button>
                    {[30, 60, 120, 180, 240, 300, 360, 480, 600].map((sec) => (
                      <button
                        key={sec}
                        type="button"
                        onClick={() => {
                          const nextUnit = songDurationUnit === "auto" ? "min" : songDurationUnit;
                          setSongDurationUnit(nextUnit);
                          setSongDurationOverride(sec);
                          setSongDurationText(nextUnit === "min" ? String(Number((sec / 60).toFixed(2))) : String(sec));
                        }}
                        style={{
                          border: songDurationUnit !== "auto" && songDurationOverride === sec ? "1.5px solid #4f772d" : "1px solid rgba(0,0,0,0.16)",
                          background: songDurationUnit !== "auto" && songDurationOverride === sec ? "rgba(79,119,45,0.12)" : "#fff",
                          borderRadius: "999px",
                          padding: "0.18rem 0.48rem",
                          fontSize: "0.75rem",
                          cursor: "pointer",
                        }}
                      >
                        {sec >= 60 ? `${sec / 60}m` : `${sec}s`}
                      </button>
                    ))}
                  </div>
                </label>
                <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
                  {(!stage.complete || hasFailed) && (
                    <Button
                      disabled={runInline.isPending}
                      onClick={() =>
                        runInline.mutate({
                          path:
                            songDurationUnit === "auto"
                              ? `/songs/${songId}/workflow/run/song`
                              : `/songs/${songId}/workflow/run/song?duration_override_seconds=${Math.max(15, Math.min(600, songDurationOverride))}`,
                        })
                      }
                    >
                      {hasFailed ? <RotateCcw size={14} /> : <Play size={14} />}
                      {runInline.isPending
                        ? "Starting..."
                        : hasFailed
                          ? `Restart song (${songDurationUnit === "auto" ? "Auto" : `${songDurationOverride}s`})`
                          : `Start / run song step (${songDurationUnit === "auto" ? "Auto" : `${songDurationOverride}s`})`}
                    </Button>
                  )}
                  {(stage.complete || hasFailed) && (
                    <>
                      {stage.complete && (
                        <Button
                          variant="outline"
                          onClick={async () => {
                            try {
                              const token = localStorage.getItem("studio_access_token") || "";
                              const resp = await fetch(`/api/songs/${songId}/workflow/ypp-authorship-proof`, {
                                headers: token ? { Authorization: `Bearer ${token}` } : {},
                              });
                              if (!resp.ok) return;
                              const blob = await resp.blob();
                              const url = URL.createObjectURL(blob);
                              const a = document.createElement("a");
                              a.href = url;
                              a.download = `ypp-authorship-proof-${songId}.md`;
                              a.click();
                              URL.revokeObjectURL(url);
                            } catch {
                              // ignore download errors
                            }
                          }}
                        >
                          Download YPP Proof (.md)
                        </Button>
                      )}
                      <Button
                        variant="outline"
                        disabled={deleteRowArtifact.isPending}
                        style={{ color: "#9c1f1f", borderColor: "rgba(180,35,35,0.35)" }}
                        onClick={() => {
                          if (window.confirm("Delete generated brief & lyrics for this song? You can then adjust duration and click Start / run.")) {
                            deleteRowArtifact.mutate(`/songs/${songId}/workflow/stage/song`);
                          }
                        }}
                      >
                        <Trash2 size={14} />
                        {deleteRowArtifact.isPending ? "Deleting..." : "Delete brief & lyrics"}
                      </Button>
                    </>
                  )}
                </div>
              </div>
            ) : (
              <Button
                disabled={runInline.isPending}
                onClick={() =>
                  runInline.mutate({
                    path: `/songs/${songId}/workflow/run/${stage.key}`,
                  })
                }
              >
                {hasFailed ? <RotateCcw size={14} /> : <Play size={14} />}
                {runInline.isPending
                  ? "Starting..."
                  : hasFailed
                    ? `Restart / resume ${stage.label.toLowerCase()}`
                    : `Start / run ${stage.label.toLowerCase()} step`}
              </Button>
            )}
          </div>
        )}

        {imageArtifacts.length > 0 && (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill, minmax(92px, 1fr))",
              gap: "0.5rem",
              marginBottom: otherArtifacts.length > 0 ? "0.65rem" : 0,
            }}
          >
            {imageArtifacts.map((a, index) => (
              <ImageThumbTile
                key={`${a.id}-${index}`}
                artifact={a}
                selected={a === artifact}
                onClick={() => {
                  setSelected(a.id);
                  setPopupArtifact(a);
                }}
                onDelete={a.delete_url ? () => deleteRowArtifact.mutate(a.delete_url!) : undefined}
                deleting={deleteRowArtifact.isPending}
              />
            ))}
          </div>
        )}

        {otherArtifacts.map((a, index) => {
          const mShot = a.label.match(/(?:Motion|Lip-synced)\s+shot\s+(\d+)/i);
          const sIdx = mShot ? Number(mShot[1]) - 1 : -1;
          const srcImg =
            a.kind === "video" && sIdx >= 0 && sIdx < storyboardImages.length
              ? storyboardImages[sIdx]
              : undefined;
          return (
            <VideoShotChoiceTile
              key={`${a.id}-${index}`}
              artifact={a}
              sourceImage={srcImg}
              selected={a === artifact}
              onClick={() => setSelected(a.id)}
              onDelete={a.delete_url ? () => deleteRowArtifact.mutate(a.delete_url!) : undefined}
              deleting={deleteRowArtifact.isPending}
            />
          );
        })}

        {!stage.artifacts.length && (
          <>
            <p>Not started yet. Click above to start this step.</p>
          </>
        )}
      </section>

      {artifact ? (() => {
        const navItems = otherArtifacts.length > 0 ? otherArtifacts : stage.artifacts;
        const navIdx = navItems.findIndex((a) => a.id === artifact.id);
        const matchShot = artifact.label.match(/(?:Motion|Lip-synced)\s+shot\s+(\d+)/i);
        const shotIdx = matchShot ? Number(matchShot[1]) - 1 : -1;
        const matchedSourceImage =
          artifact.kind === "video" && shotIdx >= 0 && shotIdx < storyboardImages.length
            ? storyboardImages[shotIdx]
            : undefined;
        const storyboardSummary = (() => {
          if (stage.key !== "song") return null;
          let planShots: Array<Record<string, unknown>> = [];
          let storyScript = "";
          let visualBrief = "";
          let storyTheme = "";
          for (const a of stage.artifacts) {
            const d = (a.data || {}) as Record<string, unknown>;
            const candidates = [
              d.reviewed_briefs,
              d.chatgpt_raw_output,
              d.briefs,
              d.effective,
              d,
            ].filter((x): x is Record<string, unknown> => Boolean(x && typeof x === "object"));
            const sel = (d.user_selections || d.selections || d.selection || {}) as Record<string, unknown>;
            if (!storyTheme && typeof sel.custom_theme === "string" && sel.custom_theme.trim()) {
              storyTheme = sel.custom_theme.trim();
            }
            for (const eff of candidates) {
              if (!storyTheme && typeof eff.chosen_story_theme === "string" && eff.chosen_story_theme.trim()) {
                storyTheme = eff.chosen_story_theme.trim();
              }
              if (!storyScript && typeof eff.story_summary === "string" && eff.story_summary.trim()) {
                storyScript = eff.story_summary.trim();
              }
              if (!visualBrief && typeof eff.image_brief === "string" && eff.image_brief.trim()) {
                visualBrief = eff.image_brief.trim();
              }
              if (!planShots.length && Array.isArray(eff.choreography_plan) && eff.choreography_plan.length > 0) {
                planShots = eff.choreography_plan as Array<Record<string, unknown>>;
              }
            }
            if (!planShots.length && Array.isArray(d.choreography_models) && d.choreography_models.length > 0) {
              planShots = d.choreography_models as Array<Record<string, unknown>>;
            }
          }
          if (!planShots.length && !visualBrief && !storyScript) return null;
          const klingCount = planShots.filter(
            (s) => String(s.playback_mode || "") !== "reverse" && String(s.video_model || "").includes("kling"),
          ).length;
          const reverseCount = planShots.filter((s) => String(s.playback_mode || "") === "reverse").length;
          const droneCount = Math.max(0, planShots.length - klingCount - reverseCount);
          return (
            <section
              className="panel"
              style={{ marginBottom: "0.75rem", padding: "0.95rem 1.1rem", display: "grid", gap: "0.6rem" }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", flexWrap: "wrap", gap: "0.5rem" }}>
                <div>
                  <span className="eyebrow" style={{ fontSize: "0.72rem" }}>Visual Story &amp; Storyboard Summary</span>
                  <h3 style={{ margin: "0.15rem 0 0", fontSize: "1rem" }}>
                    {planShots.length > 0 ? `${planShots.length}-Scene Storyboard` : "Visual Direction"}
                  </h3>
                </div>
                {planShots.length > 0 && (
                  <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", fontSize: "0.75rem" }}>
                    <span className="badge" style={{ background: "rgba(79,119,45,0.12)", color: "#2d5a1b" }}>
                      {klingCount} Kling AI
                    </span>
                    <span className="badge" style={{ background: "rgba(37,99,235,0.1)", color: "#1d4ed8" }}>
                      {droneCount} Local Drone ($0)
                    </span>
                    {reverseCount > 0 && (
                      <span className="badge" style={{ background: "rgba(147,51,234,0.1)", color: "#6b21a8" }}>
                        {reverseCount} Reverse ($0)
                      </span>
                    )}
                  </div>
                )}
              </div>
              {storyTheme && (
                <p style={{ margin: 0, fontSize: "0.84rem", background: "rgba(79,119,45,0.06)", padding: "0.45rem 0.65rem", borderRadius: "6px" }}>
                  <strong>Story theme:</strong> {storyTheme}
                </p>
              )}
              {storyScript && (
                <div
                  style={{
                    fontSize: "0.86rem",
                    lineHeight: 1.55,
                    background: "rgba(15,23,42,0.03)",
                    borderLeft: "3px solid #4f772d",
                    padding: "0.6rem 0.8rem",
                    borderRadius: "6px",
                    whiteSpace: "pre-wrap",
                  }}
                >
                  <div style={{ fontWeight: 700, marginBottom: "0.25rem", fontSize: "0.8rem", textTransform: "uppercase", letterSpacing: "0.04em", opacity: 0.78 }}>
                    Story Script Summary
                  </div>
                  {storyScript}
                </div>
              )}
              {visualBrief && (
                <p style={{ margin: 0, fontSize: "0.84rem", opacity: 0.9, lineHeight: 1.45 }}>
                  {visualBrief}
                </p>
              )}
              {planShots.length > 0 && (
                <div style={{ display: "grid", gap: "0.4rem", maxHeight: "260px", overflowY: "auto", paddingRight: "0.25rem" }}>
                  {planShots.map((sh, idx) => {
                    const isRev = String(sh.playback_mode || "") === "reverse";
                    const isKling = !isRev && String(sh.video_model || "").includes("kling");
                    const revSrc = sh.reverse_from_shot ? ` ← Shot ${sh.reverse_from_shot}` : "";
                    const holdS = typeof sh.hold_last_frame_seconds === "number" ? ` · ${sh.hold_last_frame_seconds}s hold` : "";
                    return (
                      <div
                        key={idx}
                        style={{
                          padding: "0.45rem 0.65rem",
                          borderRadius: "8px",
                          border: "1px solid rgba(15,23,42,0.09)",
                          background: "#fafafa",
                          fontSize: "0.82rem",
                        }}
                      >
                        <div style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", alignItems: "center", marginBottom: "0.2rem" }}>
                          <strong>
                            Scene {idx + 1}: {String(sh.shot_type || "Scene")}
                          </strong>
                          <span style={{ fontSize: "0.73rem", opacity: 0.78, whiteSpace: "nowrap" }}>
                            {isRev ? `Reverse${revSrc} ($0)` : isKling ? "Kling AI" : "Local Drone ($0)"}
                            {holdS}
                          </span>
                        </div>
                        <div style={{ opacity: 0.85, lineHeight: 1.38 }}>
                          {String(sh.image_prompt || sh.choreography || "").slice(0, 220)}
                          {String(sh.image_prompt || "").length > 220 ? "…" : ""}
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          );
        })();
        const pipelineSteps: PipelineStep[] = [
          ...(stage.pipeline_steps || []),
          ...(studioActionStep ? [studioActionStep] : []),
        ];
        const doneStepCount = pipelineSteps.filter((st: PipelineStep) => st.status === "completed").length;
        const runningStep = pipelineSteps.find((st: PipelineStep) => st.status === "running");
        const hasLogs = pipelineSteps.length > 0;
        const stepBadgeStyle = (status: string): React.CSSProperties => {
          if (status === "completed") return { background: "#e8f5e9", color: "#1b5e20", border: "1px solid #a5d6a7" };
          if (status === "running") return { background: "#fff8e1", color: "#8d6e00", border: "1px solid #ffe082" };
          if (status === "failed") return { background: "#ffebee", color: "#b71c1c", border: "1px solid #ef9a9a" };
          return { background: "#f3f4f6", color: "#4b5563", border: "1px solid #e5e7eb" };
        };
        const liveProgressStrip = hasLogs ? (
          <div
            style={{
              display: "flex",
              flexWrap: "wrap",
              gap: "0.45rem",
              alignItems: "center",
              padding: "0.55rem 0.75rem",
              borderRadius: "10px",
              border: "1px solid rgba(15,23,42,0.1)",
              background: "#fafaf8",
              marginBottom: "0.35rem",
            }}
          >
            {pipelineSteps.map((st: PipelineStep) => (
              <button
                key={st.key}
                type="button"
                onClick={() => {
                  setAutoReturnToArtifacts(false);
                  setDetailTab("logs");
                }}
                style={{
                  ...stepBadgeStyle(st.status),
                  padding: "0.24rem 0.6rem",
                  borderRadius: "999px",
                  fontSize: "0.75rem",
                  fontWeight: 600,
                  cursor: "pointer",
                  margin: 0,
                }}
                title="Click to inspect step output in Pipeline Logs"
              >
                {st.status === "completed" ? "✓ " : st.status === "running" ? "⏳ " : st.status === "failed" ? "✗ " : "○ "}
                Step {st.step}: {st.key === "pass0_blueprint" ? "Enrich & Blueprint" : st.key === "pass1_story" ? "Story & Beats" : st.key === "pass2_brief" ? "Shot Brief & Score" : st.label}
                {(() => {
                  const tl = formatStepTimer(st);
                  return tl ? ` (${tl})` : "";
                })()}
              </button>
            ))}
          </div>
        ) : null;
        return (
          <div style={{ display: "grid", gap: "0.4rem", minWidth: 0 }}>
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "0.5rem",
                borderBottom: "1px solid rgba(15,23,42,0.1)",
                paddingBottom: "0.45rem",
                marginBottom: "0.15rem",
              }}
            >
              <div style={{ display: "inline-flex", gap: "0.35rem" }}>
                <button
                  type="button"
                  className={detailTab === "artifacts" ? "primary" : "ghost"}
                  onClick={() => {
                    setAutoReturnToArtifacts(false);
                    setDetailTab("artifacts");
                  }}
                  style={{ padding: "0.32rem 0.8rem", fontSize: "0.82rem", margin: 0 }}
                >
                  Artifacts
                </button>
                <button
                  type="button"
                  className={detailTab === "logs" ? "primary" : "ghost"}
                  onClick={() => {
                    setAutoReturnToArtifacts(false);
                    setDetailTab("logs");
                  }}
                  style={{ padding: "0.32rem 0.8rem", fontSize: "0.82rem", margin: 0 }}
                >
                  Pipeline Logs
                  {hasLogs ? ` (${doneStepCount}/${pipelineSteps.length}${runningStep ? " · Running" : ""})` : ""}
                </button>
              </div>
              {runningStep && (
                <span style={{ fontSize: "0.78rem", color: "#8d6e00", fontWeight: 600, fontVariantNumeric: "tabular-nums" }}>
                  ⏳ Running {runningStep.label}…{(() => {
                    const tl = formatStepTimer(runningStep);
                    return tl ? ` (${tl})` : "";
                  })()}
                </span>
              )}
            </div>
            {liveProgressStrip}
            {detailTab === "logs" ? (
              <section
                className="panel"
                style={{
                  display: "grid",
                  gap: "0.75rem",
                  padding: "0.95rem 1.05rem",
                  background: "#fff",
                  border: "1px solid rgba(15,23,42,0.1)",
                }}
              >
                <div>
                  <div style={{ fontSize: "0.74rem", fontWeight: 700, textTransform: "uppercase", letterSpacing: "0.05em", opacity: 0.65 }}>
                    {stage.label} · Execution Log
                  </div>
                  <h3 style={{ margin: "0.15rem 0 0", fontSize: "1.02rem" }}>
                    Step-by-Step Progress &amp; Outputs
                  </h3>
                </div>
                {pipelineSteps.length === 0 ? (
                  <p style={{ margin: 0, fontSize: "0.85rem", opacity: 0.72 }}>
                    No step logs recorded for this stage yet. Click Start / Retry to watch live step progress and full JSON outputs here.
                  </p>
                ) : (
                  <div style={{ display: "grid", gap: "0.65rem" }}>
                    {(() => {
                      const selId = String(selected || "");
                      const hasPerProcess = Boolean(
                        selId && pipelineSteps.some((s: PipelineStep & { artifact_id?: string }) => s.artifact_id === selId),
                      );
                      const visibleSteps = hasPerProcess
                        ? pipelineSteps.filter((s: PipelineStep & { artifact_id?: string }) => s.artifact_id === selId)
                        : pipelineSteps;
                      const fmtClock = (iso?: string | null) => {
                        if (!iso) return "";
                        const d = new Date(iso);
                        return Number.isNaN(d.getTime()) ? "" : d.toLocaleTimeString([], { hour: "2-digit", minute: "2-digit", second: "2-digit" });
                      };
                      return visibleSteps.map((st: PipelineStep) => {
                        const startClock = fmtClock(st.started_at);
                        const endClock = fmtClock(st.finished_at);
                        return (
                          <div
                            key={st.key}
                            style={{
                              padding: "0.75rem 0.9rem",
                              borderRadius: "10px",
                              border: "1px solid rgba(15,23,42,0.1)",
                              background: "#fafafa",
                              display: "grid",
                              gap: "0.4rem",
                            }}
                          >
                            <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                              <div style={{ display: "grid", gap: "0.12rem" }}>
                                <strong style={{ fontSize: "0.9rem" }}>{st.label}</strong>
                                {(startClock || endClock) && (
                                  <span style={{ fontSize: "0.72rem", opacity: 0.68, fontVariantNumeric: "tabular-nums" }}>
                                    {startClock ? `Started ${startClock}` : ""}
                                    {startClock && endClock ? " · " : ""}
                                    {endClock ? `Ended ${endClock}` : st.status === "running" && startClock ? " · In progress" : ""}
                                  </span>
                                )}
                              </div>
                              <div style={{ display: "inline-flex", gap: "0.4rem", alignItems: "center", flexWrap: "wrap" }}>
                                {st.model && (
                                  <span style={{ fontSize: "0.73rem", opacity: 0.7 }}>{st.model}</span>
                                )}
                                {(() => {
                                  const timerLabel = formatStepTimer(st);
                                  return timerLabel ? (
                                    <span
                                      style={{
                                        fontSize: "0.74rem",
                                        fontWeight: st.status === "running" ? 700 : 600,
                                        color: st.status === "running" ? "#92400e" : "inherit",
                                        opacity: st.status === "running" ? 1 : 0.78,
                                        fontVariantNumeric: "tabular-nums",
                                      }}
                                    >
                                      {timerLabel}
                                    </span>
                                  ) : null;
                                })()}
                                {(st.input_tokens || st.output_tokens) ? (
                                  <span style={{ fontSize: "0.73rem", opacity: 0.7 }}>
                                    {st.input_tokens || 0} in / {st.output_tokens || 0} out
                                  </span>
                                ) : null}
                                <span
                                  style={{
                                    ...stepBadgeStyle(st.status),
                                    padding: "0.14rem 0.5rem",
                                    borderRadius: "999px",
                                    fontSize: "0.72rem",
                                    fontWeight: 700,
                                    textTransform: "capitalize",
                                  }}
                                >
                                  {st.status}
                                </span>
                              </div>
                            </div>
                            {st.summary && (
                              <div style={{ fontSize: "0.82rem", opacity: 0.88, lineHeight: 1.45 }}>
                                {st.summary}
                              </div>
                            )}
                            {st.error && (
                              <div style={{ fontSize: "0.8rem", color: "#b71c1c", background: "#ffebee", padding: "0.4rem 0.55rem", borderRadius: "6px" }}>
                                {st.error}
                              </div>
                            )}
                            {st.output != null && (
                              <details>
                                <summary style={{ cursor: "pointer", fontSize: "0.78rem", fontWeight: 600, opacity: 0.8 }}>
                                  Inspect full Step {st.step} output JSON
                                </summary>
                                <pre
                                  style={{
                                    margin: "0.45rem 0 0",
                                    padding: "0.65rem",
                                    borderRadius: "8px",
                                    background: "#111827",
                                    color: "#e5e7eb",
                                    fontSize: "0.74rem",
                                    maxHeight: "340px",
                                    overflow: "auto",
                                    whiteSpace: "pre-wrap",
                                    wordBreak: "break-word",
                                  }}
                                >
                                  {JSON.stringify(st.output, null, 2)}
                                </pre>
                              </details>
                            )}
                          </div>
                        );
                      });
                    })()}
                  </div>
                )}
              </section>
            ) : (
              <>
                {storyboardSummary}
                <ArtifactPreview
                  key={artifact.id}
                  artifact={artifact}
                  songId={songId}
                  sourceImage={matchedSourceImage}
                  positionLabel={navItems.length > 1 && navIdx >= 0 ? `${navIdx + 1} / ${navItems.length}` : undefined}
                  onPrev={
                    navItems.length > 1 && navIdx >= 0
                      ? () => setSelected(navItems[(navIdx - 1 + navItems.length) % navItems.length].id)
                      : undefined
                  }
                  onNext={
                    navItems.length > 1 && navIdx >= 0
                      ? () => setSelected(navItems[(navIdx + 1) % navItems.length].id)
                      : undefined
                  }
                  onOpenPopup={
                    (artifact.kind === "video" || artifact.kind === "image") && artifact.media_url
                      ? () => setPopupArtifact(artifact)
                      : undefined
                  }
                />
              </>
            )}
          </div>
        );
      })() : (
        <section className="panel song-artifact-preview song-flow-empty">
          <FileText size={36} />
          <h2>{stage.label} not started</h2>
          <p>
            Start or resume from this stage — completed earlier stages stay
            saved.
          </p>
          {stage.key === "youtube" ? (
            <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", flexWrap: "wrap", justifyContent: "center" }}>
              <select
                aria-label="YouTube package language"
                value={ytPackageLang}
                onChange={(e) => setYtPackageLang(e.target.value === "song" ? "song" : "en")}
                style={{ width: "auto", margin: 0 }}
              >
                <option value="en">English (Pan-India / Global)</option>
                <option value="song">Match Song Language</option>
              </select>
              <Button
                disabled={runInline.isPending}
                onClick={() =>
                  runInline.mutate({
                    path: `/songs/${songId}/workflow/run/youtube?package_language=${ytPackageLang}&channel_name=${encodeURIComponent(selectedYtChannel?.title || "")}`,
                  })
                }
              >
                <Youtube size={14} />
                {runInline.isPending ? "Generating..." : "Generate YouTube Package"}
              </Button>
              <select
                aria-label="YouTube Short duration"
                value={shortSeconds}
                onChange={(e) => setShortSeconds(Number(e.target.value) || 28)}
                style={{ width: "auto", margin: 0 }}
              >
                <option value={15}>15s Short</option>
                <option value={25}>25s Short</option>
                <option value={28}>28s Short</option>
                <option value={30}>30s Short</option>
                <option value={45}>45s Short</option>
              </select>
              <Button
                variant="outline"
                disabled={runInline.isPending}
                onClick={() =>
                  runInline.mutate({
                    path: `/songs/${songId}/workflow/run/youtube_short?short_seconds=${shortSeconds}`,
                  })
                }
              >
                <Video size={14} />
                Create 9:16 YouTube Short
              </Button>
              <Link className="button button-outline" to="/youtube">
                <Play size={14} />
                YouTube OAuth Upload
              </Link>
            </div>
          ) : stage.key === "extended" ? (
            <div style={{ display: "grid", gap: "0.6rem", justifyItems: "center" }}>
              <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap", justifyContent: "center" }}>
                <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", margin: 0, fontSize: "0.85rem", fontWeight: 600 }}>
                  Minutes:
                  <input
                    type="number"
                    aria-label="Extended broadcast target minutes"
                    min={5}
                    max={180}
                    value={extMinutes}
                    onChange={(e) => setExtMinutes(Math.max(5, Math.min(180, Number(e.target.value) || 8)))}
                    style={{ width: "78px", margin: 0, padding: "0.35rem 0.45rem" }}
                  />
                </label>
                {[8, 15, 30, 60, 180].map((m) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => setExtMinutes(m)}
                    style={{
                      border: extMinutes === m ? "1.5px solid #4f772d" : "1px solid rgba(0,0,0,0.16)",
                      background: extMinutes === m ? "rgba(79,119,45,0.12)" : "#fff",
                      borderRadius: "999px",
                      padding: "0.2rem 0.55rem",
                      fontSize: "0.78rem",
                      cursor: "pointer",
                    }}
                  >
                    {m >= 60 ? `${m / 60}h` : `${m}m`}
                  </button>
                ))}
                <Button
                  disabled={runInline.isPending}
                  onClick={() =>
                    runInline.mutate({
                      path: `/songs/${songId}/workflow/run/extended?target_minutes=${Math.max(5, Math.min(180, extMinutes))}`,
                    })
                  }
                >
                  <Repeat size={14} />
                  {runInline.isPending
                    ? "Starting..."
                    : `Build ${extMinutes}m broadcast (2.5s seamless loop)`}
                </Button>
              </div>
              <span style={{ fontSize: "0.8rem", opacity: 0.72 }}>
                Optional — enter any duration (5–180 min) anytime during the flow, or skip directly to YouTube to upload your 4K Master.
              </span>
            </div>
          ) : stage.key === "audio" ? (
            <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", flexWrap: "wrap", justifyContent: "center" }}>
              <select
                aria-label="Suno vocal voice gender"
                value={audioVoiceGender}
                onChange={(e) => setAudioVoiceGender(e.target.value as "female" | "male" | "duet")}
                style={{ width: "auto", margin: 0, fontSize: "0.86rem" }}
              >
                <option value="female">Female voice (Default — clean high pitch)</option>
                <option value="male">Male voice</option>
                <option value="duet">Female + Male duet</option>
              </select>
              <Button
                disabled={runInline.isPending}
                onClick={() =>
                  runInline.mutate({
                    path: `/songs/${songId}/workflow/run/${stage.key}?vocal_gender=${audioVoiceGender}`,
                  })
                }
              >
                <Play size={14} />
                {runInline.isPending ? "Starting..." : "Generate with Suno"}
              </Button>
              <label
                className="button button-outline"
                style={{ cursor: "pointer", margin: 0, display: "inline-flex", alignItems: "center", gap: "0.4rem" }}
              >
                <Upload size={14} />
                {uploadAudio.isPending ? "Uploading..." : "Upload MP3 / Audio (skip Suno)"}
                <input
                  type="file"
                  accept=".mp3,.wav,.flac,.ogg,.m4a,audio/*"
                  style={{ display: "none" }}
                  disabled={uploadAudio.isPending}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) uploadAudio.mutate(f);
                    e.target.value = "";
                  }}
                />
              </label>
            </div>
          ) : (
            <Button
              disabled={runInline.isPending}
              onClick={() =>
                runInline.mutate({
                  path: `/songs/${songId}/workflow/run/${stage.key}`,
                })
              }
            >
              <Play size={14} />
              {runInline.isPending
                ? "Starting..."
                : `Start ${stage.label.toLowerCase()} step`}
            </Button>
          )}
        </section>
      )}
      {ytUploadModal && (() => {
        const ch = selectedYtChannel;
        const existingUpload = stage.artifacts.find((a) => {
          const d = (a.data || {}) as Record<string, unknown>;
          return (
            d.video_kind === ytUploadModal.videoKind &&
            d.channel_id === ch?.id &&
            (a.status === "published" || a.status === "uploading" || a.status === "queued")
          );
        });
        const existingUrl = existingUpload?.youtube_url || String(((existingUpload?.data || {}) as Record<string, unknown>).youtube_url || "");
        const alreadyPublished = existingUpload?.status === "published";
        const alreadyInFlight = existingUpload?.status === "uploading" || existingUpload?.status === "queued";
        const kindTitle = ytUploadModal.videoKind === "short" ? "9:16 YouTube Short" : "Long Video (4K Master)";
        return (
          <div
            role="dialog"
            aria-modal="true"
            aria-label="Confirm YouTube upload"
            onClick={() => setYtUploadModal(null)}
            style={{
              position: "fixed",
              inset: 0,
              zIndex: 1000,
              background: "rgba(15, 20, 26, 0.65)",
              display: "grid",
              placeItems: "center",
              padding: "1rem",
            }}
          >
            <div
              onClick={(e) => e.stopPropagation()}
              style={{
                width: "min(480px, 100%)",
                background: "#fff",
                borderRadius: "12px",
                padding: "1.25rem",
                display: "grid",
                gap: "0.85rem",
                boxShadow: "0 20px 50px rgba(0,0,0,0.28)",
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center" }}>
                <h3 style={{ margin: 0 }}>Upload {kindTitle}</h3>
                <button type="button" onClick={() => setYtUploadModal(null)} style={{ border: "none", background: "transparent", cursor: "pointer" }}>
                  <X size={18} />
                </button>
              </div>
              <div style={{ display: "grid", gap: "0.4rem" }}>
                <strong style={{ fontSize: "0.85rem" }}>Select target YouTube channel:</strong>
                {activeYtChannels.map((c) => (
                  <label
                    key={c.id}
                    style={{
                      display: "flex",
                      alignItems: "center",
                      gap: "0.55rem",
                      padding: "0.55rem 0.7rem",
                      borderRadius: "8px",
                      border: ch?.id === c.id ? "2px solid #4f772d" : "1px solid rgba(0,0,0,0.14)",
                      background: ch?.id === c.id ? "rgba(79,119,45,0.08)" : "#fff",
                      cursor: "pointer",
                      margin: 0,
                    }}
                  >
                    <input
                      type="radio"
                      name="yt-upload-channel"
                      checked={ch?.id === c.id}
                      onChange={() => setYtChannelId(c.id)}
                      style={{ width: "auto", margin: 0 }}
                    />
                    <strong>{c.title}</strong>
                  </label>
                ))}
              </div>
              <label style={{ display: "grid", gap: "0.3rem", margin: 0, fontSize: "0.85rem", fontWeight: 600 }}>
                Visibility
                <select
                  value={ytPrivacy}
                  onChange={(e) => setYtPrivacy((e.target.value as "private" | "unlisted" | "public") || "private")}
                  style={{ margin: 0 }}
                >
                  <option value="private">Private (review in YouTube Studio first)</option>
                  <option value="unlisted">Unlisted</option>
                  <option value="public">Public</option>
                </select>
              </label>
              {alreadyInFlight && (
                <div style={{ padding: "0.7rem", borderRadius: "8px", background: "rgba(217,119,6,0.12)", color: "#92400e", fontSize: "0.85rem" }}>
                  This {kindTitle} is already uploading to <strong>{ch?.title}</strong>.
                </div>
              )}
              {alreadyPublished && (
                <div style={{ padding: "0.75rem", borderRadius: "8px", border: "1px solid rgba(217,119,6,0.45)", background: "rgba(217,119,6,0.1)", color: "#78350f", fontSize: "0.85rem", display: "grid", gap: "0.35rem" }}>
                  <strong>Already uploaded to {ch?.title}!</strong>
                  <span>This {kindTitle} was already uploaded to this channel. To avoid duplicates, you can delete the existing video on YouTube and re-upload.</span>
                  {existingUrl && (
                    <a href={existingUrl} target="_blank" rel="noreferrer" style={{ fontWeight: 600 }}>
                      Open existing video on YouTube ↗
                    </a>
                  )}
                </div>
              )}
              <div style={{ display: "flex", justifyContent: "flex-end", gap: "0.5rem", flexWrap: "wrap" }}>
                <Button variant="outline" onClick={() => setYtUploadModal(null)}>Cancel</Button>
                {alreadyPublished ? (
                  <Button
                    disabled={runInline.isPending || !ch}
                    style={{ background: "#b91c1c", color: "#fff" }}
                    onClick={() => {
                      if (!ch) return;
                      runInline.mutate({
                        path: `/songs/${songId}/workflow/run/youtube_upload?channel_id=${ch.id}&video_kind=${ytUploadModal.videoKind}&privacy=${ytPrivacy}&package_language=${ytPackageLang}&replace_existing=true`,
                      });
                      setYtUploadModal(null);
                    }}
                  >
                    <Trash2 size={14} />
                    Delete on YouTube & Re-upload
                  </Button>
                ) : (
                  <Button
                    disabled={runInline.isPending || !ch || alreadyInFlight}
                    onClick={() => {
                      if (!ch) return;
                      runInline.mutate({
                        path: `/songs/${songId}/workflow/run/youtube_upload?channel_id=${ch.id}&video_kind=${ytUploadModal.videoKind}&privacy=${ytPrivacy}&package_language=${ytPackageLang}`,
                      });
                      setYtUploadModal(null);
                    }}
                  >
                    <Upload size={14} />
                    Confirm & Upload to {ch?.title || "Channel"}
                  </Button>
                )}
              </div>
            </div>
          </div>
        );
      })()}
      {popupArtifact && (
        <ImageLightboxModal
          artifact={popupArtifact}
          songId={songId}
          onPrev={
            mediaArtifacts.length > 1 && mediaPopupIndex >= 0
              ? () => {
                const nextItem = mediaArtifacts[(mediaPopupIndex - 1 + mediaArtifacts.length) % mediaArtifacts.length];
                setSelected(nextItem.id);
                setPopupArtifact(nextItem);
              }
              : undefined
          }
          onNext={
            mediaArtifacts.length > 1 && mediaPopupIndex >= 0
              ? () => {
                const nextItem = mediaArtifacts[(mediaPopupIndex + 1) % mediaArtifacts.length];
                setSelected(nextItem.id);
                setPopupArtifact(nextItem);
              }
              : undefined
          }
          onClose={() => setPopupArtifact(null)}
        />
      )}
    </div>
  );
}

export default function SongWorkflow() {
  const [params, setParams] = useSearchParams();
  const cache = useQueryClient();
  const [q, setQ] = useState("");
  const [offset, setOffset] = useState(0);
  const [editingTitle, setEditingTitle] = useState(false);
  const [titleDraft, setTitleDraft] = useState("");

  const renameTitle = useMutation({
    mutationFn: ({ id, title }: { id: string; title: string }) =>
      api<{ id: string; title: string }>(`/songs/${id}/title`, {
        method: "PATCH",
        body: JSON.stringify({ title }),
      }),
    onSuccess: () => {
      setEditingTitle(false);
      cache.invalidateQueries({ queryKey: ["song-workflow", songId] });
      cache.invalidateQueries({ queryKey: ["workflow-songs"] });
    },
  });

  const songs = useQuery({
    queryKey: ["workflow-songs", offset, q],
    queryFn: () =>
      api<Page<Song>>(`/songs?offset=${offset}&q=${encodeURIComponent(q)}`),
    refetchInterval: 5000,
  });

  const songId = params.get("song") || songs.data?.items[0]?.id || "";
  const explicitStep = params.get("step") || "";

  const graph = useQuery({
    queryKey: ["song-workflow", songId],
    queryFn: () => api<Workflow>(`/songs/${songId}/workflow`),
    enabled: !!songId,
    refetchInterval: 2500,
  });

  const smartDefaultStage = (() => {
    const stages = graph.data?.stages || [];
    const inProg = stages.find(
      (s) =>
        !s.skipped &&
        (s.artifacts.some((a) =>
          ["running", "queued", "generating", "rendering", "approved", "in_progress"].includes(
            (a.status || "").toLowerCase(),
          ),
        ) ||
          (s.pipeline_steps || []).some((p) => (p.status || "").toLowerCase() === "running")),
    );
    if (inProg) return inProg.key;
    const failed = stages.find(
      (s) =>
        !s.skipped &&
        (s.artifacts.some((a) => ["failed", "error"].includes((a.status || "").toLowerCase())) ||
          (s.pipeline_steps || []).some((p) => (p.status || "").toLowerCase() === "failed")),
    );
    if (failed) return failed.key;
    return "song";
  })();
  const stageKey = explicitStep || smartDefaultStage;

  const stage =
    graph.data?.stages.find((s) => s.key === stageKey) ||
    graph.data?.stages[0];
  const select = (id: string, key?: string) =>
    key ? setParams({ song: id, step: key }) : setParams({ song: id });

  const activeStages = graph.data?.stages.filter((s) => !s.skipped) || [];
  const totalStages = activeStages.length;
  const completedStages = activeStages.filter((s) => s.complete).length;
  const nextIncomplete = activeStages.find((s) => !s.complete);

  return (
    <>
      <PageHeading
        eyebrow="STUDIO PRODUCTION TRACKER"
        title="Production studio"
        description="Track progress across every stage, inspect full error messages, and resume from any failed or not-started step."
      />
      <ErrorNotice error={songs.error || graph.error} />
      <div className="song-flow-shell">
        <aside className="panel song-flow-library">
          <h2>Created songs</h2>
          <label>
            Search created songs
            <input
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                setOffset(0);
              }}
              placeholder="Song name..."
            />
          </label>
          <div className="song-flow-song-list">
            {songs.data?.items.map((song) => (
              <div
                key={song.id}
                style={{
                  display: "flex",
                  alignItems: "center",
                  gap: "0.35rem",
                }}
              >
                <button
                  className={`song-artifact-choice ${songId === song.id ? "selected" : ""}`}
                  onClick={() => select(song.id)}
                  aria-pressed={songId === song.id}
                  style={{ flex: 1, minWidth: 0, display: "grid", gap: "0.22rem", textAlign: "left" }}
                >
                  {(() => {
                    const isSel = songId === song.id && graph.data;
                    const activeStages = isSel ? graph.data.stages.filter((s) => !s.skipped) : [];
                    const doneN = isSel
                      ? activeStages.filter((s) => s.complete).length
                      : (song.stages_completed ?? null);
                    const totalN = isSel
                      ? (activeStages.length || graph.data.stages.length)
                      : (song.stages_total ?? null);
                    const pctVal =
                      doneN != null && totalN != null && totalN > 0
                        ? Math.round((doneN / totalN) * 100)
                        : (song.progress_pct ?? null);
                    const minsVal = isSel
                      ? (graph.data.total_minutes ?? song.production_minutes)
                      : song.production_minutes;
                    const stRaw = song.production_status || (pctVal != null && pctVal >= 100 ? "completed" : doneN && doneN > 0 ? "in_progress" : "");
                    const statusBadgeMap: Record<string, { label: string; bg: string; color: string; border: string }> = {
                      running: { label: "Running", bg: "#fff8e1", color: "#8d6e00", border: "#ffe082" },
                      queued: { label: "Queued", bg: "#e3f2fd", color: "#1565c0", border: "#90caf9" },
                      stopped: { label: "Stopped", bg: "#f3f4f6", color: "#4b5563", border: "#d1d5db" },
                      error: { label: "Error", bg: "#ffebee", color: "#b71c1c", border: "#ef9a9a" },
                      completed: { label: "Completed", bg: "#e8f5e9", color: "#1b5e20", border: "#a5d6a7" },
                      in_progress: { label: "In progress", bg: "#f0fdf4", color: "#166534", border: "#bbf7d0" },
                    };
                    const badge = statusBadgeMap[stRaw] || null;
                    return (
                      <>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "0.35rem" }}>
                          <strong style={{ minWidth: 0, overflow: "hidden", textOverflow: "ellipsis" }}>{song.title}</strong>
                          {badge && (
                            <span
                              style={{
                                flexShrink: 0,
                                fontSize: "0.66rem",
                                fontWeight: 700,
                                padding: "0.08rem 0.42rem",
                                borderRadius: "999px",
                                background: badge.bg,
                                color: badge.color,
                                border: `1px solid ${badge.border}`,
                                lineHeight: 1.35,
                              }}
                            >
                              {badge.label}
                            </span>
                          )}
                        </div>
                        <span style={{ fontSize: "0.75rem", opacity: 0.8 }}>
                          {song.language}
                          {doneN != null && totalN != null ? ` · ${doneN}/${totalN} steps` : ""}
                          {pctVal != null ? ` · ${pctVal}%` : ""}
                          {minsVal != null ? ` · ${minsVal} min` : ""}
                        </span>
                        {pctVal != null && (
                          <div
                            style={{
                              height: "4px",
                              width: "100%",
                              borderRadius: "999px",
                              background: "rgba(15,23,42,0.1)",
                              overflow: "hidden",
                            }}
                          >
                            <div
                              style={{
                                height: "100%",
                                width: `${Math.min(100, Math.max(0, pctVal))}%`,
                                background: stRaw === "error" ? "#dc2626" : pctVal >= 100 ? "#2e7d32" : "#4f772d",
                                transition: "width 0.3s ease",
                              }}
                            />
                          </div>
                        )}
                      </>
                    );
                  })()}
                </button>
                <div onClick={(e) => e.stopPropagation()}>
                  <DeleteArtifact
                    kind="songs"
                    id={song.id}
                    compact
                    onDeleted={() => {
                      cache.invalidateQueries({ queryKey: ["workflow-songs"] });
                      if (songId === song.id) setParams({});
                    }}
                  />
                </div>
              </div>
            ))}
          </div>
          {songs.data?.total === 0 && (
            <p>
              No songs found. <Link to="/songs">Create a song</Link>
            </p>
          )}
          {songs.data && (
            <Pagination
              page={offset / 24}
              total={songs.data.total}
              onChange={(page) => setOffset(page * 24)}
            />
          )}
          <Link to="/songs">Open song library</Link>
        </aside>

        <div className="song-flow-main">
          {graph.data && stage ? (
            <>
              <div className="panel song-flow-overview">
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: "0.75rem",
                    flexWrap: "wrap",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flex: 1, minWidth: 0 }}>
                    {editingTitle ? (
                      <form
                        onSubmit={(e) => {
                          e.preventDefault();
                          const trimmed = titleDraft.trim();
                          if (trimmed && trimmed !== graph.data.song.title) {
                            renameTitle.mutate({ id: graph.data.song.id, title: trimmed });
                          } else {
                            setEditingTitle(false);
                          }
                        }}
                        style={{ display: "flex", alignItems: "center", gap: "0.4rem", flex: 1, maxWidth: "560px" }}
                      >
                        <input
                          value={titleDraft}
                          onChange={(e) => setTitleDraft(e.target.value)}
                          onKeyDown={(e) => {
                            if (e.key === "Escape") setEditingTitle(false);
                          }}
                          autoFocus
                          maxLength={160}
                          style={{ flex: 1, fontSize: "1.05rem", fontWeight: 600, padding: "0.3rem 0.55rem" }}
                        />
                        <Button type="submit" disabled={renameTitle.isPending || !titleDraft.trim()}>
                          {renameTitle.isPending ? "Saving..." : "Save"}
                        </Button>
                        <Button type="button" variant="outline" onClick={() => setEditingTitle(false)}>
                          Cancel
                        </Button>
                      </form>
                    ) : (
                      <>
                        <h2 style={{ margin: 0 }}>{graph.data.song.title}</h2>
                        <button
                          type="button"
                          title="Rename title"
                          onClick={() => {
                            setTitleDraft(graph.data.song.title);
                            setEditingTitle(true);
                          }}
                          style={{
                            background: "transparent",
                            border: "1px solid transparent",
                            borderRadius: "6px",
                            padding: "0.25rem",
                            cursor: "pointer",
                            color: "var(--muted)",
                            display: "inline-flex",
                            alignItems: "center",
                          }}
                        >
                          <Pencil size={15} />
                        </button>
                      </>
                    )}
                    <DeleteArtifact
                      kind="songs"
                      id={graph.data.song.id}
                      compact
                      onDeleted={() => {
                        cache.invalidateQueries({ queryKey: ["workflow-songs"] });
                        setParams({});
                      }}
                    />
                  </div>
                  {nextIncomplete && (
                    <Button
                      onClick={() => select(songId, nextIncomplete.key)}
                    >
                      <Play size={14} />
                      Go to {nextIncomplete.label}
                    </Button>
                  )}
                </div>

                <div style={{ display: "grid", gap: "0.3rem", margin: "0.6rem 0" }}>
                  <div
                    style={{
                      display: "flex",
                      justifyContent: "space-between",
                      fontSize: "0.85rem",
                    }}
                  >
                    <strong>
                      Workflow progress: {completedStages} / {totalStages} stages
                      completed
                    </strong>
                    <span>
                      {totalStages
                        ? Math.round((completedStages / totalStages) * 100)
                        : 0}
                      %
                    </span>
                  </div>
                  <progress
                    value={completedStages}
                    max={Math.max(1, totalStages)}
                    style={{ width: "100%", height: "10px" }}
                  />
                </div>

                <nav
                  className="song-flow-stages"
                  aria-label="Song workflow stages"
                >
                  {graph.data.stages.map((s, index) => {
                    const Icon = icons[s.key] || FileText;
                    const failed = s.artifacts.some(
                      (a) =>
                        a.status === "failed" ||
                        a.status === "needs_reconciliation",
                    );
                    const active = s.artifacts.some(
                      (a) =>
                        ACTIVE_STATUSES.has(a.status) &&
                        !(a.status === "approved" && (a.kind === "audio" || a.label.startsWith("Lyrics") || (s.key === "song" && s.complete))),
                    );
                    const statusLabel = s.complete
                      ? "Completed"
                      : s.skipped
                        ? "Skipped / Not used"
                        : failed
                          ? "Failed"
                          : active
                            ? "In progress"
                            : "Not started";
                    return (
                      <div className="song-flow-stage-wrap" key={s.key}>
                        <button
                          className={`song-flow-stage ${s.complete ? "complete" : "incomplete"} ${stage.key === s.key ? "selected" : ""}`}
                          aria-pressed={stage.key === s.key}
                          aria-label={`${s.label}: ${statusLabel.toLowerCase()}`}
                          onClick={() => select(songId, s.key)}
                          style={
                            failed && !s.complete
                              ? { borderColor: "rgba(200,40,40,0.55)" }
                              : s.skipped && !s.complete
                                ? { opacity: 0.62, borderStyle: "dashed" }
                                : undefined
                          }
                        >
                          <Icon size={22} />
                          <strong>{s.label}</strong>
                          <span>
                            {s.complete ? (
                              <CheckCircle2 size={14} />
                            ) : failed ? (
                              <AlertTriangle size={14} color="#b42318" />
                            ) : active ? (
                              <Loader2 size={14} />
                            ) : (
                              <Circle size={14} />
                            )}{" "}
                            {statusLabel}
                          </span>
                          {active && !s.complete && (
                            <progress
                              style={{ width: "100%", height: "6px", marginTop: "0.2rem" }}
                            />
                          )}
                          <small>
                            {s.artifacts.length}{" "}
                            {s.artifacts.length === 1 ? "artifact" : "artifacts"}
                          </small>
                          {s.complete && s.duration_minutes != null && (
                            <small style={{ opacity: 0.8, fontWeight: 600 }}>
                              {s.duration_minutes} min
                            </small>
                          )}
                        </button>
                        {index < graph.data.stages.length - 1 && (
                          <ArrowRight className="song-flow-arrow" size={16} />
                        )}
                      </div>
                    );
                  })}
                </nav>
              </div>
              <StageArtifacts
                key={`${songId}:${stage.key}`}
                stage={stage}
                songId={songId}
                productionFormat={String(
                  (
                    graph.data.stages
                      .find((s) => s.key === "song")
                      ?.artifacts.find((a) => a.label === "User inputs")
                      ?.data as Record<string, unknown> | undefined
                  )?.production_format || "",
                )}
                storyboardImages={
                  graph.data.stages
                    .find((s) => s.key === "images")
                    ?.artifacts.filter((a) => a.kind === "image" && Boolean(a.media_url)) || []
                }
              />
            </>
          ) : (
            <section className="panel song-flow-empty">
              <Music2 size={36} />
              <h2>
                {graph.isFetching ? "Loading production studio..." : "Choose a production"}
              </h2>
              <p>Your created songs, documentaries, and saved artifacts appear here.</p>
            </section>
          )}
        </div>
      </div>
    </>
  );
}
