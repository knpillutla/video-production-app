import { useState } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, useStudio } from "../api";
import { Button, ErrorNotice, PageHeading } from "../components/ui";
import { downloadFile } from "./Lyrics";
import type { Edit } from "../studio-media-types";
import type { Production } from "../production-types";
type Finding = { code: string; severity: string; message: string };
type Quality = {
  findings?: Finding[];
  technical_status?: string;
  preflight?: Quality;
  native_4k_certified?: boolean;
  resolution_classification?: string;
  expected_dimensions?: number[];
  progress?: {
    stage: string;
    completed_segments?: number;
    total_segments?: number;
  };
  mastering?: { target_lufs: number; true_peak_ceiling_dbtp: number };
  encoded_audio?: {
    integrated_lufs: number | null;
    true_peak_dbtp: number | null;
    loudness_range_lu: number | null;
    stereo_rms_difference_db: number | null;
  };
  video?: {
    width: number;
    height: number;
    fps: number;
    duration_seconds: number;
    full_decode_passed: boolean;
    black_intervals: unknown[];
    freeze_starts: number[];
  };
  limitations?: string[];
};
type Export = {
  id: string;
  edit_id: string;
  version: number;
  status: string;
  settings: { resolution: string; target_lufs: number; true_peak_dbtp: number };
  report: Quality;
  video_asset_id: string | null;
  audio_asset_id: string | null;
  report_asset_id: string | null;
  error: string | null;
  approved_at: string | null;
  review: { note?: string };
};
const reviewFields = [
  [
    "identity_continuity",
    "I checked performer identity and continuity against the approved references.",
  ],
  [
    "costumes_instruments_stage",
    "I checked costumes, instrument assignment, microphones and stage.",
  ],
  [
    "lip_sync_av_sync",
    "I checked singing lip-sync and perceptual audio/video synchronization.",
  ],
  [
    "vocals_and_mix",
    "I listened for vocal clarity, stereo balance, clipping and the final mix.",
  ],
  [
    "crowd_motion_frames",
    "I checked crowd repetition, motion, flicker, frame defects and intentional holds.",
  ],
  [
    "subtitles_credits_rights",
    "I checked subtitle timing, visible credits and rights evidence.",
  ],
  [
    "warnings_reviewed",
    "I reviewed all quality warnings, including any upscaled or unverified sources.",
  ],
] as const;
export const exportUrl = (id: string, kind = "video", inline = false) =>
  `/api/v1/exports/${id}/file?workspace_id=${encodeURIComponent(useStudio.getState().workspace)}&kind=${kind}&inline=${inline}`;
function Findings({ report }: { report?: Quality }) {
  return (
    <>
      {report?.findings?.map((f, i) => (
        <p className={"qc-finding qc-" + f.severity} key={f.code + i}>
          <strong>
            {f.severity === "error" ? "Blocked" : "Review"} ·{" "}
            {f.code.replaceAll("_", " ")}
          </strong>
          <br />
          {f.message}
        </p>
      ))}
    </>
  );
}
export default function Finishing() {
  const { productionId = "" } = useParams();
  const [params] = useSearchParams();
  const cache = useQueryClient();
  const [selected, setSelected] = useState(params.get("edit") || "");
  const [offset, setOffset] = useState(0);
  const [editOffset, setEditOffset] = useState(0);
  const [preflight, setPreflight] = useState<Quality>();
  const [error, setError] = useState<unknown>();
  const production = useQuery({
    queryKey: ["production", productionId],
    queryFn: () => api<Production>(`/productions/${productionId}`),
  });
  const edits = useQuery({
    queryKey: ["finish-edits", productionId, editOffset],
    queryFn: () =>
      api<Edit[]>(`/productions/${productionId}/edits?offset=${editOffset}`),
  });
  const editId =
    selected || edits.data?.find((e) => e.status === "approved")?.id || "";
  const edit = useQuery({
    queryKey: ["finish-edit", editId],
    queryFn: () => api<Edit>(`/edits/${editId}`),
    enabled: !!editId,
  });
  const exports = useQuery({
    queryKey: ["exports", productionId, offset],
    queryFn: () =>
      api<Export[]>(`/productions/${productionId}/exports?offset=${offset}`),
    refetchInterval: 3000,
  });
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api<Export | Quality>(path, {
        method: "POST",
        ...(body ? { body: JSON.stringify(body) } : {}),
      }),
    onSuccess: (result, v) => {
      if (v.path.endsWith("/preflight")) setPreflight(result as Quality);
      else {
        cache.invalidateQueries({ queryKey: ["exports", productionId] });
        setOffset(0);
      }
    },
  });
  const busy = exports.data?.some((e) =>
    ["queued", "rendering"].includes(e.status),
  );
  return (
    <>
      <PageHeading
        eyebrow="FINISHING & QUALITY CONTROL"
        title={production.data?.title || "Final exports"}
        description="Render approved edits from original sources, master the mix and review measured quality gates."
      />
      <div className="direction-actions">
        <Link to={`/productions/${productionId}`}>← Production</Link>
        <Link
          className="button button-outline"
          to={`/productions/${productionId}/editor`}
        >
          Timeline editor
        </Link>
        <Link to={`/productions/${productionId}/media`}>Source media</Link>
      </div>
      <Link
        className="button button-outline"
        to={`/productions/${productionId}/publishing`}
      >
        YouTube publishing package
      </Link>
      <ErrorNotice
        error={
          production.error ||
          edits.error ||
          edit.error ||
          exports.error ||
          change.error ||
          error
        }
      />
      <section className="panel direction-panel">
        <h2>Prepare a final export</h2>
        <p>
          Exports use approved originals, not playback proxies. Audio is mixed
          and mastered into a new 48 kHz stereo 24-bit WAV, then encoded into an
          SDR H.264/AAC MP4. Existing masters and edits remain unchanged.
        </p>
        <label>
          Approved edit for finishing
          <select
            aria-label="Approved edit for finishing"
            value={editId}
            onChange={(e) => {
              setSelected(e.target.value);
              setPreflight(undefined);
            }}
          >
            <option value="">Approve an edit in the timeline first</option>
            {edits.data
              ?.filter((e) => e.status === "approved")
              .map((e) => (
                <option key={e.id} value={e.id}>
                  Edit v{e.version} · approved
                </option>
              ))}
          </select>
        </label>
        <div className="direction-actions">
          <Button
            variant="ghost"
            disabled={!editOffset}
            onClick={() => setEditOffset((v) => Math.max(0, v - 24))}
          >
            Newer edits
          </Button>
          <Button
            variant="ghost"
            disabled={(edits.data?.length || 0) < 24}
            onClick={() => setEditOffset((v) => v + 24)}
          >
            Older edits
          </Button>
        </div>
        {edit.data?.status === "approved" && (
          <form
            key={editId}
            onChange={() => setPreflight(undefined)}
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              const action = (
                e.nativeEvent as SubmitEvent
              ).submitter?.getAttribute("name");
              const body = {
                resolution: f.get("resolution"),
                target_lufs: Number(f.get("lufs")),
                true_peak_dbtp: Number(f.get("peak")),
                loudness_range_lu: Number(f.get("lra")),
                highpass_hz: Number(f.get("highpass")),
                compressor: f.get("compressor") === "on",
                credits_entry_id: f.get("credits"),
                source_color_reviewed: true,
                notes: f.get("notes"),
              };
              change.mutate({
                path: `/edits/${editId}/${action === "render" ? "exports" : "finishing/preflight"}`,
                body,
              });
            }}
          >
            <div className="form-row">
              <label>
                Export resolution
                <select
                  name="resolution"
                  defaultValue={edit.data.content.target_resolution}
                >
                  <option value="1080p">
                    1080p ·{" "}
                    {edit.data.content.aspect === "16:9"
                      ? "1920 × 1080"
                      : "1080 × 1920"}
                  </option>
                  <option value="2160p">
                    4K UHD ·{" "}
                    {edit.data.content.aspect === "16:9"
                      ? "3840 × 2160"
                      : "2160 × 3840"}
                  </option>
                </select>
              </label>
              <label>
                Target loudness (LUFS)
                <input
                  name="lufs"
                  type="number"
                  min="-24"
                  max="-9"
                  step="0.1"
                  defaultValue="-14"
                  required
                />
              </label>
              <label>
                True-peak ceiling (dBTP)
                <input
                  name="peak"
                  type="number"
                  min="-3"
                  max="-1"
                  step="0.1"
                  defaultValue="-1"
                  required
                />
              </label>
              <label>
                Loudness range (LU)
                <input
                  name="lra"
                  type="number"
                  min="5"
                  max="20"
                  step="0.1"
                  defaultValue="11"
                  required
                />
              </label>
              <label>
                High-pass filter (Hz)
                <input
                  name="highpass"
                  type="number"
                  min="20"
                  max="80"
                  defaultValue="20"
                  required
                />
              </label>
              <label>
                Visible credits entry
                <select name="credits" required>
                  <option value="">
                    Choose a visible credits title/subtitle
                  </option>
                  {edit.data.content.entries
                    .filter((e) => !e.clip_id && e.text)
                    .map((e) => (
                      <option key={e.id} value={e.id}>
                        {e.text.slice(0, 100)} · {e.start.toFixed(2)}s
                      </option>
                    ))}
                </select>
              </label>
            </div>
            <label className="check-label">
              <input type="checkbox" name="compressor" />
              Apply gentle 2:1 mix compression before loudness mastering
            </label>
            <label className="check-label">
              <input type="checkbox" required />I reviewed source color: this is
              an SDR production. HDR finishing is unsupported.
            </label>
            <label>
              Finishing notes
              <textarea name="notes" maxLength={4000} />
            </label>
            <div className="direction-actions">
              <Button
                variant="outline"
                name="check"
                disabled={change.isPending}
              >
                Run finishing preflight
              </Button>
              <Button name="render" disabled={change.isPending || busy}>
                Queue final export
              </Button>
            </div>
          </form>
        )}
        <p>
          4K describes the output raster. Smaller or previously upscaled sources
          are reported as upscaled; native capture is not certified. Basic color
          controls use the approved edit. Full HDR grading and AI restoration
          are not enabled.
        </p>
        {preflight && (
          <div role="status">
            <h3>Preflight results</h3>
            <p>
              {preflight.expected_dimensions?.join(" × ")} ·{" "}
              {preflight.resolution_classification?.replaceAll("_", " ")}
            </p>
            <Findings report={preflight} />
          </div>
        )}
      </section>
      <section className="panel direction-panel">
        <h2>Master versions & quality reports</h2>
        {!exports.data?.length && (
          <p>
            No final exports yet. Add visible credits, approve your timeline
            edit, then run preflight.
          </p>
        )}
        {exports.data?.map((row) => (
          <article className="finish-card" key={row.id}>
            <div className="direction-actions">
              <h3>
                Final v{row.version} ·{" "}
                {row.settings.resolution === "2160p" ? "4K UHD" : "1080p"}
              </h3>
              <span className={"badge status-" + row.status}>
                {" "}
                {row.status.replaceAll("_", " ")}
              </span>
            </div>
            <p>
              {row.settings.target_lufs} LUFS target ·{" "}
              {row.settings.true_peak_dbtp} dBTP ceiling · Technical QC:{" "}
              {row.report.technical_status || "pending"}
            </p>
            {row.report.progress && (
              <p role="status">
                Stage: {row.report.progress.stage}
                {row.report.progress.total_segments
                  ? ` · ${row.report.progress.completed_segments}/${row.report.progress.total_segments} segments`
                  : ""}
              </p>
            )}
            {row.error && <p role="alert">{row.error}</p>}
            <div className="direction-actions">
              {["queued", "rendering"].includes(row.status) && (
                <Button
                  variant="outline"
                  disabled={change.isPending}
                  onClick={() =>
                    change.mutate({ path: `/exports/${row.id}/cancel` })
                  }
                >
                  Cancel render
                </Button>
              )}
              {row.status === "failed" && (
                <Button
                  variant="outline"
                  disabled={change.isPending}
                  onClick={() =>
                    change.mutate({ path: `/exports/${row.id}/resume` })
                  }
                >
                  Resume from checkpoint
                </Button>
              )}
              <Button
                variant="outline"
                onClick={() =>
                  downloadFile(
                    `/exports/${row.id}/report`,
                    `quality-v${row.version}.json`,
                  ).catch(setError)
                }
              >
                Download quality report
              </Button>
              {row.video_asset_id && (
                <a className="button button-outline" href={exportUrl(row.id)}>
                  Download{" "}
                  {row.status === "approved" ? "approved" : "candidate"} MP4
                </a>
              )}
              {row.audio_asset_id && (
                <a
                  className="button button-outline"
                  href={exportUrl(row.id, "audio")}
                >
                  Download mastered WAV
                </a>
              )}
            </div>
            {row.video_asset_id && (
              <video
                className="review-video"
                controls
                preload="none"
                src={exportUrl(row.id, "video", true)}
                aria-label={`Final video v${row.version}`}
              />
            )}
            <details>
              <summary>Quality measurements & continuity findings</summary>
              {row.report.encoded_audio && (
                <dl className="quality-metrics">
                  <dt>Encoded loudness</dt>
                  <dd>
                    {row.report.encoded_audio.integrated_lufs ?? "Unmeasurable"}{" "}
                    LUFS
                  </dd>
                  <dt>Encoded true peak</dt>
                  <dd>
                    {row.report.encoded_audio.true_peak_dbtp ?? "Unmeasurable"}{" "}
                    dBTP
                  </dd>
                  <dt>Stereo RMS difference</dt>
                  <dd>
                    {row.report.encoded_audio.stereo_rms_difference_db?.toFixed(
                      2,
                    ) ?? "Unavailable"}{" "}
                    dB
                  </dd>
                </dl>
              )}
              {row.report.video && (
                <p>
                  {row.report.video.width} × {row.report.video.height} ·{" "}
                  {row.report.video.fps} fps ·{" "}
                  {row.report.video.duration_seconds.toFixed(3)}s · Full decode{" "}
                  {row.report.video.full_decode_passed ? "passed" : "failed"}
                </p>
              )}
              <Findings report={row.report.preflight} />
              <Findings report={row.report} />
              {row.report.limitations?.map((t) => (
                <p key={t}>{t}</p>
              ))}
            </details>
            {row.status === "needs_review" && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const f = new FormData(e.currentTarget);
                  change.mutate({
                    path: `/exports/${row.id}/approve`,
                    body: {
                      ...Object.fromEntries(
                        reviewFields.map(([key]) => [key, f.get(key) === "on"]),
                      ),
                      note: f.get("note"),
                    },
                  });
                }}
              >
                <h4>Final human review</h4>
                <p>
                  Technical checks do not certify identity, motion or listening
                  quality. Review the actual final MP4 and master, including
                  every warning, before approval.
                </p>
                {reviewFields.map(([key, label]) => (
                  <label className="check-label" key={key}>
                    <input name={key} type="checkbox" required />
                    {label}
                  </label>
                ))}
                <label>
                  Final review note
                  <textarea
                    name="note"
                    minLength={10}
                    maxLength={4000}
                    required
                  />
                </label>
                <Button
                  disabled={
                    change.isPending || row.report.technical_status !== "passed"
                  }
                >
                  Approve final export
                </Button>
                {row.report.technical_status === "failed" && (
                  <p>
                    Technical errors block approval. Correct the edit or
                    mastering settings and create a new final version.
                  </p>
                )}
              </form>
            )}
            {row.status === "approved" && (
              <p className="success">
                Approved final master. Further finishing changes require a new
                version. {row.review.note}
              </p>
            )}
          </article>
        ))}
        <div className="direction-actions">
          <Button
            variant="ghost"
            disabled={!offset}
            onClick={() => setOffset((v) => Math.max(0, v - 24))}
          >
            Newer exports
          </Button>
          <Button
            variant="ghost"
            disabled={(exports.data?.length || 0) < 24}
            onClick={() => setOffset((v) => v + 24)}
          >
            Older exports
          </Button>
        </div>
      </section>
    </>
  );
}
