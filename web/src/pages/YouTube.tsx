import { useState } from "react";
import { Link } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, useStudio, type Page } from "../api";
import { Button, ErrorNotice, PageHeading, Pagination } from "../components/ui";
export type Channel = {
  id: string;
  youtube_id: string;
  title: string;
  status: string;
  details: {
    description: string;
    google_revocation_confirmed?: boolean;
    routing?: { content_type?: "all" | "documentary" | "music"; language?: string };
  };
};
export type Pack = {
  id: string;
  version: number;
  status: string;
  final_export_id: string;
  content: {
    title_candidates: string[];
    title: string;
    description: string;
    credits: string;
    tags: string[];
    language: string;
    thumbnail_asset_ids: string[];
    selected_thumbnail_id: string;
    captions: { start: number; end: number; text: string }[];
    playlist_recommendation: string;
    series: string;
    episode: string;
    contains_synthetic_media: boolean;
    made_for_kids: boolean;
    rights_evidence: string;
    disclosure_note: string;
    chapters_ready: boolean;
    shorts_suggestions: { start: number; duration: number; title: string }[];
  };
};
export type Clip = {
  id: string;
  final_export_id: string;
  status: string;
  asset_id: string | null;
  settings: { title: string; start: number; duration: number; kind: string };
  report: { width: number; height: number; duration_seconds: number };
};
export type Release = {
  id: string;
  status: string;
  channel_id: string;
  remote_video_id: string | null;
  error: string | null;
  progress: { stage?: string; offset?: number; size?: number };
  plan: {
    series?: string;
    episode?: string;
    title: string;
    description: string;
    thumbnail_asset_id: string;
    contains_synthetic_media: boolean;
    made_for_kids: boolean;
    request: {
      privacy: string;
      publish_at: string | null;
      action: string;
      playlist_id: string;
      clip_id: string | null;
    };
  };
  remote_status: {
    status?: { privacyStatus: string; publishAt?: string };
    observed_at?: string;
  };
};
export const thumbUrl = (pack: string, asset: string) =>
  `/api/v1/youtube/packages/${pack}/asset/${asset}?workspace_id=${encodeURIComponent(useStudio.getState().workspace)}`;
export const clipUrl = (id: string, download = false) =>
  `/api/v1/youtube/clips/${id}/play?workspace_id=${encodeURIComponent(useStudio.getState().workspace)}&download=${download}`;
function ReleaseCard({
  row,
  channels,
  mutate,
  busy,
}: {
  row: Release;
  channels: Channel[];
  mutate: (path: string, body?: unknown) => void;
  busy: boolean;
}) {
  return (
    <article className="publish-card">
      <h3>{row.plan.title}</h3>
      <span className={"badge status-" + row.status}>
        {row.status.replaceAll("_", " ")}
      </span>
      {row.plan.series && (
        <p>
          {row.plan.series} · {row.plan.episode}
        </p>
      )}
      <p>
        {channels.find((c) => c.id === row.channel_id)?.title || row.channel_id}{" "}
        · {row.plan.request.action} · {row.plan.request.privacy}
        {row.plan.request.publish_at
          ? ` · Scheduled ${new Date(row.plan.request.publish_at).toLocaleString()}`
          : ""}
      </p>
      <p>
        Disclosure:{" "}
        {row.plan.contains_synthetic_media
          ? "Altered/synthetic content"
          : "Not declared synthetic"}{" "}
        · Audience:{" "}
        {row.plan.made_for_kids ? "Made for kids" : "Not made for kids"}
      </p>
      <p>Target video: {row.remote_video_id || "New private upload"}</p>
      <details>
        <summary>Review the exact publication plan</summary>
        <p>{row.plan.description}</p>
        <p>
          Playlist: {row.plan.request.playlist_id || "None"} · Clip:{" "}
          {row.plan.request.clip_id || "Approved full final export"}
        </p>
      </details>
      {row.progress.stage && (
        <p role="status">
          {row.progress.stage.replaceAll("_", " ")}
          {row.progress.size
            ? ` · ${Math.round(((row.progress.offset || 0) / row.progress.size) * 100)}% uploaded`
            : ""}
        </p>
      )}
      {row.error && <p role="alert">{row.error}</p>}
      {row.status === "draft" && (
        <form
          onSubmit={(e) => {
            e.preventDefault();
            mutate(`/youtube/releases/${row.id}/approve`, {
              acknowledge_external_write: true,
              channel_visibility_schedule_reviewed: true,
              rights_disclosure_reviewed: true,
              note: new FormData(e.currentTarget).get("note"),
            });
          }}
        >
          <label className="check-label">
            <input type="checkbox" required />I approve writing this exact
            title, description, thumbnail and selected caption/playlist to this
            channel.
          </label>
          <label className="check-label">
            <input type="checkbox" required />I reviewed visibility and
            schedule, including public or unlisted exposure.
          </label>
          <label className="check-label">
            <input type="checkbox" required />I reviewed rights, audience
            designation and synthetic-content disclosure.
          </label>
          <label>
            Publication approval note
            <textarea name="note" minLength={10} required />
          </label>
          <Button disabled={busy}>Approve YouTube operation</Button>
        </form>
      )}
      {[
        "draft",
        "approved",
        "uploading",
        "needs_attention",
        "uncertain",
      ].includes(row.status) && (
        <Button
          variant="ghost"
          disabled={busy}
          onClick={() => mutate(`/youtube/releases/${row.id}/cancel`)}
        >
          Cancel local publication job
        </Button>
      )}
      {row.status === "needs_attention" && (
        <Button
          variant="outline"
          disabled={busy}
          onClick={() => mutate(`/youtube/releases/${row.id}/resume`)}
        >
          Resume existing checkpoint
        </Button>
      )}
      {row.status === "uncertain" && (
        <details>
          <summary>Reconcile with an existing YouTube video</summary>
          <p>
            Check YouTube Studio before continuing. This verifies an existing
            video and preserves any uncertain caption/playlist checkpoint; it
            does not start another upload.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              mutate(`/youtube/releases/${row.id}/reconcile`, {
                video_id: f.get("video"),
                verified_approved_export: true,
                note: f.get("note"),
              });
            }}
          >
            <label>
              Verified YouTube video ID
              <input
                name="video"
                required
                defaultValue={row.remote_video_id || ""}
              />
            </label>
            <label className="check-label">
              <input type="checkbox" required />I verified this video is the
              approved export on the intended channel.
            </label>
            <label>
              Reconciliation evidence
              <input name="note" minLength={10} required />
            </label>
            <Button disabled={busy}>Verify existing video</Button>
          </form>
        </details>
      )}
      {row.remote_video_id && (
        <div className="direction-actions">
          <a
            target="_blank"
            rel="noreferrer"
            href={`https://www.youtube.com/watch?v=${row.remote_video_id}`}
          >
            Open YouTube video
          </a>
          <Button
            variant="outline"
            disabled={busy}
            onClick={() => mutate(`/youtube/releases/${row.id}/sync`)}
          >
            Refresh actual publication status
          </Button>
        </div>
      )}
      {row.remote_status.observed_at && (
        <p>
          Observed on YouTube:{" "}
          {row.remote_status.status?.privacyStatus || "Unknown"} ·{" "}
          {new Date(row.remote_status.observed_at).toLocaleString()}
        </p>
      )}
    </article>
  );
}
export function ReleaseList({
  productionId,
  channels,
}: {
  productionId?: string;
  channels: Channel[];
}) {
  const cache = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [channel, setChannel] = useState("");
  const [month, setMonth] = useState("");
  const rows = useQuery({
    queryKey: ["youtube-releases", productionId, offset, channel, month],
    queryFn: () =>
      api<Page<Release>>(
        `/youtube/releases?offset=${offset}${productionId ? `&production_id=${productionId}` : ""}${channel ? `&channel_id=${channel}` : ""}${month ? `&month=${month}` : ""}`,
      ),
    refetchInterval: 5000,
  });
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api(path, {
        method: "POST",
        ...(body ? { body: JSON.stringify(body) } : {}),
      }),
    onSuccess: () =>
      cache.invalidateQueries({ queryKey: ["youtube-releases"] }),
  });
  return (
    <section className="panel direction-panel">
      <h2>Release calendar & history</h2>
      <div className="form-row">
        <label>
          Calendar month
          <input
            type="month"
            value={month}
            onChange={(e) => {
              setMonth(e.target.value);
              setOffset(0);
            }}
          />
        </label>
        <label>
          Filter release channel
          <select
            value={channel}
            onChange={(e) => {
              setChannel(e.target.value);
              setOffset(0);
            }}
          >
            <option value="">All channels</option>
            {channels.map((c) => (
              <option key={c.id} value={c.id}>
                {c.title}
              </option>
            ))}
          </select>
        </label>
      </div>
      <p>
        Times display in {Intl.DateTimeFormat().resolvedOptions().timeZone}. A
        scheduled plan is confirmed only after YouTube returns its actual
        private publish time. Cancelling a local job does not reverse an
        in-flight write or an already scheduled/live video.
      </p>
      <ErrorNotice error={rows.error || change.error} />
      {rows.data?.items.map((row) => (
        <ReleaseCard
          key={row.id}
          row={row}
          channels={channels}
          busy={change.isPending}
          mutate={(path, body) => change.mutate({ path, body })}
        />
      ))}
      {rows.data && !rows.data.total && <p>No releases in this view.</p>}
      {rows.data && (
        <Pagination
          page={offset / 24}
          total={rows.data.total}
          onChange={(page) => setOffset(page * 24)}
        />
      )}
    </section>
  );
}
export default function YouTube() {
  const cache = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [channel, setChannel] = useState("");
  const [analyticsOffset, setAnalyticsOffset] = useState(0);
  const config = useQuery({
    queryKey: ["youtube-config"],
    queryFn: () =>
      api<{
        oauth_ready: boolean;
        public_enabled: boolean;
        redirect_uri: string;
        client_id_preview?: string;
      }>("/youtube/config"),
  });
  const channels = useQuery({
    queryKey: ["youtube-channels", offset],
    queryFn: () => api<Channel[]>(`/youtube/channels?offset=${offset}`),
    refetchInterval: 10000,
  });
  const selected = channel || channels.data?.[0]?.id || "";
  const snapshots = useQuery({
    queryKey: ["youtube-analytics", selected, analyticsOffset],
    queryFn: () =>
      api<
        {
          id: string;
          created_at: string;
          report: {
            columnHeaders: { name: string }[];
            rows: (number | string)[][];
            start_date: string;
            end_date: string;
            limitations: string[];
          };
        }[]
      >(`/youtube/channels/${selected}/analytics?offset=${analyticsOffset}`),
    enabled: !!selected,
    refetchInterval: 5000,
  });
  const [privacyAccepted, setPrivacyAccepted] = useState(false);
  const [credsNotice, setCredsNotice] = useState("");
  const uploadCreds = useMutation({
    mutationFn: async (file: File) => {
      const st = useStudio.getState();
      const res = await fetch("/api/v1/youtube/credentials", {
        method: "POST",
        headers: {
          "Content-Type": "application/json",
          ...(st.workspace ? { "X-Workspace-ID": st.workspace } : {}),
          "X-CSRF-Token": st.csrf,
        },
        body: await file.text(),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok) throw new Error(data.detail || "Failed to save YouTube credentials JSON");
      return data as { oauth_ready: boolean; client_id_preview?: string };
    },
    onSuccess: (data) => {
      setCredsNotice(`Saved OAuth credentials (${data.client_id_preview || "ready"}). Tick the policy box below and click Connect YouTube channel.`);
      cache.invalidateQueries({ queryKey: ["youtube-config"] });
    },
  });
  const connect = useMutation({
    mutationFn: () =>
      api<{ authorization_url: string }>(
        "/youtube/connect?privacy_accepted=true",
        {
          method: "POST",
        },
      ),
    onSuccess: (r) => window.location.assign(r.authorization_url),
  });
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api(path, {
        method: "POST",
        ...(body ? { body: JSON.stringify(body) } : {}),
      }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["youtube-channels"] });
      cache.invalidateQueries({ queryKey: ["youtube-analytics"] });
    },
  });
  const labels: Record<string, string> = {
    day: "Date",
    views: "Views",
    estimatedMinutesWatched: "Watch time (minutes)",
    averageViewDuration: "Average view duration (seconds)",
    likes: "Likes",
    comments: "Comments",
    elapsedVideoTimeRatio: "Video position (ratio)",
    audienceWatchRatio: "Audience watch ratio",
    relativeRetentionPerformance: "Relative retention",
  };
  return (
    <>
      <PageHeading
        eyebrow="CHANNEL OPERATIONS"
        title="YouTube releases & performance"
        description="Connect authorized channels, approve publication plans and inspect returned platform metrics."
      />
      <ErrorNotice
        error={
          config.error ||
          channels.error ||
          snapshots.error ||
          uploadCreds.error ||
          connect.error ||
          change.error
        }
      />
      <section className="panel direction-panel">
        <h2>Authorized channels</h2>
        <p>
          Upload your Google Cloud OAuth <code>client_secret_*.json</code> file below (must have Authorized Redirect URI:{" "}
          <code>{config.data?.redirect_uri}</code>).
        </p>
        <div style={{ display: "flex", alignItems: "center", gap: "0.75rem", flexWrap: "wrap", marginBottom: "0.75rem" }}>
          <label className="button button-outline" style={{ cursor: "pointer", margin: 0 }}>
            {uploadCreds.isPending ? "Saving credentials..." : config.data?.oauth_ready ? "Replace OAuth Credentials JSON" : "Upload Google OAuth Credentials JSON"}
            <input
              type="file"
              accept=".json,application/json"
              style={{ display: "none" }}
              disabled={uploadCreds.isPending}
              onChange={(e) => {
                const f = e.target.files?.[0];
                if (f) uploadCreds.mutate(f);
                e.target.value = "";
              }}
            />
          </label>
          {config.data?.oauth_ready ? (
            <span className="badge" style={{ background: "rgba(34,139,34,0.14)", color: "#1b5e20", fontWeight: 600 }}>
              OAuth credentials saved {config.data.client_id_preview ? `(${config.data.client_id_preview})` : "✓"}
            </span>
          ) : (
            <span className="badge">No OAuth credentials uploaded yet</span>
          )}
        </div>
        {credsNotice && (
          <p role="status" style={{ color: "#1b5e20", fontWeight: 600, marginTop: 0 }}>{credsNotice}</p>
        )}
        <details>
          <summary>YouTube data policy</summary>
          <p>
            This self-hosted studio uses YouTube API Services. The workspace
            server stores encrypted Google access and refresh tokens, channel
            information, publication history and requested analytics. Workspace
            members can see channel and release information according to their
            roles. Only administrators connect or approve external writes.
            Approved video, metadata, captions and thumbnails are sent to
            Google; analytics is used to display your channel performance.
            Google credentials are not sent to music, image or video generation
            providers. This application uses session cookies for sign-in and
            does not add advertising trackers. Contact your workspace
            administrator, who operates this server, for data and privacy
            questions. Backups are controlled by that administrator and must
            follow the same deletion schedule. Disconnect removes local
            connected-service data and attempts Google revocation; it does not
            delete your YouTube videos or studio source media. All
            connected-service caches expire after 29 days. By using these
            features you agree to the YouTube Terms linked below.
          </p>
        </details>
        <label style={{ display: "inline-flex", alignItems: "center", gap: "0.5rem", cursor: "pointer", margin: "0.4rem 0 0.75rem" }}>
          <input
            type="checkbox"
            checked={privacyAccepted}
            onChange={(e) => setPrivacyAccepted(e.target.checked)}
            style={{ width: "auto", margin: 0 }}
          />
          I accept the YouTube data policy and YouTube Terms.
        </label>
        <Button
          disabled={
            !config.data?.oauth_ready || !privacyAccepted || connect.isPending
          }
          onClick={() => connect.mutate()}
        >
          Connect YouTube channel
        </Button>
        <p>
          Public/unlisted/scheduled operations:{" "}
          {config.data?.public_enabled
            ? "Enabled by administrator"
            : "Disabled until an administrator reviews project and channel restrictions"}
          . Google Cloud and YouTube Studio show authoritative quota, audit and
          feature eligibility.
        </p>
        <p>
          Disconnect deletes local Google credentials, channel metadata,
          analytics and release history. Your original videos, publishing
          packages and videos already on YouTube remain. Service caches expire
          after 29 days; reconnect monthly to renew authorization. Revocation
          can affect channels sharing a Google grant.
        </p>
        <p>
          <a
            href="https://myaccount.google.com/permissions"
            target="_blank"
            rel="noreferrer"
          >
            Manage Google access
          </a>
          {" · "}
          <a
            href="https://www.youtube.com/t/terms"
            target="_blank"
            rel="noreferrer"
          >
            YouTube Terms
          </a>
          {" · "}
          <a
            href="https://policies.google.com/privacy"
            target="_blank"
            rel="noreferrer"
          >
            Google Privacy Policy
          </a>
        </p>
        {channels.data?.map((c) => (
          <article className="publish-card" key={c.id}>
            <h3>{c.title}</h3>
            <span className="badge">{c.status.replaceAll("_", " ")}</span>
            <small className="mono">{c.youtube_id}</small>
            <p>{c.details.description}</p>
            {c.status !== "disconnected" && (
              <div
                style={{
                  margin: "0.55rem 0",
                  padding: "0.6rem 0.7rem",
                  borderRadius: "8px",
                  border: "1px solid rgba(101,163,13,0.28)",
                  background: "rgba(101,163,13,0.06)",
                  display: "grid",
                  gap: "0.4rem",
                }}
              >
                <strong style={{ fontSize: "0.82rem" }}>Auto-Upload Channel Routing</strong>
                <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}>
                  <select
                    aria-label={`Content type for ${c.title}`}
                    value={c.details.routing?.content_type || "all"}
                    onChange={async (e) => {
                      await api(`/youtube/channels/${c.id}/routing`, {
                        method: "PATCH",
                        body: JSON.stringify({
                          content_type: e.target.value,
                          language: c.details.routing?.language || "all",
                        }),
                      });
                      cache.invalidateQueries({ queryKey: ["youtube-channels"] });
                    }}
                    style={{ margin: 0, width: "auto", fontSize: "0.8rem", padding: "0.28rem 0.45rem" }}
                  >
                    <option value="all">Content: All Types</option>
                    <option value="documentary">Content: Documentaries</option>
                    <option value="music">Content: Songs &amp; Music</option>
                  </select>
                  <select
                    aria-label={`Language for ${c.title}`}
                    value={c.details.routing?.language || "all"}
                    onChange={async (e) => {
                      await api(`/youtube/channels/${c.id}/routing`, {
                        method: "PATCH",
                        body: JSON.stringify({
                          content_type: c.details.routing?.content_type || "all",
                          language: e.target.value,
                        }),
                      });
                      cache.invalidateQueries({ queryKey: ["youtube-channels"] });
                    }}
                    style={{ margin: 0, width: "auto", fontSize: "0.8rem", padding: "0.28rem 0.45rem" }}
                  >
                    <option value="all">Language: Manual / Any</option>
                    <option value="en">Language: English (en)</option>
                    <option value="te">Language: Telugu (తెలుగు)</option>
                    <option value="hi">Language: Hindi (हिन्दी)</option>
                    <option value="ta">Language: Tamil (தமிழ்)</option>
                    <option value="kn">Language: Kannada (ಕನ್ನಡ)</option>
                    <option value="ml">Language: Malayalam (മലയാളം)</option>
                    <option value="es">Language: Spanish (Español)</option>
                    <option value="fr">Language: French (Français)</option>
                    <option value="de">Language: German (Deutsch)</option>
                  </select>
                </div>
              </div>
            )}
            {c.status === "disconnected" && (
              <p>
                Local channel data, analytics and release history removed.
                Google revocation{" "}
                {c.details.google_revocation_confirmed
                  ? "confirmed"
                  : "not confirmed; review Google Account access"}
                .
              </p>
            )}
            <Button
              variant="outline"
              disabled={change.isPending || c.status === "disconnected"}
              onClick={() =>
                change.mutate({ path: `/youtube/channels/${c.id}/disconnect` })
              }
            >
              Disconnect, revoke & delete local data
            </Button>
            <p>
              Google revocation can affect other channels sharing the same
              grant. Reconnect a channel if its authorization expires.
            </p>
          </article>
        ))}
        <div className="direction-actions">
          <Button
            variant="ghost"
            disabled={!offset}
            onClick={() => setOffset((v) => Math.max(0, v - 24))}
          >
            Previous channels
          </Button>
          <Button
            variant="ghost"
            disabled={(channels.data?.length || 0) < 24}
            onClick={() => setOffset((v) => v + 24)}
          >
            More channels
          </Button>
          <Link to="/productions">
            Open a production to prepare its publishing package
          </Link>
        </div>
      </section>
      <ReleaseList channels={channels.data || []} />
      <section className="panel direction-panel">
        <h2>Channel analytics</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            change.mutate({
              path: `/youtube/channels/${selected}/analytics`,
              body: {
                start_date: f.get("start"),
                end_date: f.get("end"),
                video_id: f.get("video") || null,
                retention: f.get("retention") === "on",
              },
            });
          }}
        >
          <div className="form-row">
            <label>
              Analytics channel
              <select
                value={selected}
                onChange={(e) => {
                  setChannel(e.target.value);
                  setAnalyticsOffset(0);
                }}
                required
              >
                <option value="">Choose channel</option>
                {channels.data?.map((c) => (
                  <option key={c.id} value={c.id}>
                    {c.title}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Analytics start date
              <input
                name="start"
                type="date"
                required
                defaultValue={new Date(
                  Date.now() - 28 * 86400000,
                ).toLocaleDateString("en-CA")}
              />
            </label>
            <label>
              Analytics end date
              <input
                name="end"
                type="date"
                required
                defaultValue={new Date().toLocaleDateString("en-CA")}
              />
            </label>
            <label>
              Optional owned video ID
              <input name="video" />
            </label>
          </div>
          <label className="check-label">
            <input name="retention" type="checkbox" />
            Request retention for the specified video
          </label>
          <Button disabled={!selected || change.isPending}>
            Fetch supported analytics
          </Button>
        </form>
        <p>
          Impressions and thumbnail CTR are unavailable through this report. Use
          YouTube Studio for unsupported metrics or native experiments.
          Comparisons here are observational and do not establish causation.
        </p>
        {snapshots.data?.map((s) => (
          <article className="publish-card" key={s.id}>
            <h3>
              {s.report.start_date} – {s.report.end_date}
            </h3>
            <p>Retrieved {new Date(s.created_at).toLocaleString()}</p>
            {s.report.rows.length ? (
              <div className="table-wrap">
                <table>
                  <thead>
                    <tr>
                      {s.report.columnHeaders.map((h) => (
                        <th key={h.name}>{labels[h.name] || h.name}</th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {s.report.rows.map((row, i) => (
                      <tr key={i}>
                        {row.map((value, j) => (
                          <td key={j}>{value ?? "Unavailable"}</td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            ) : (
              <p>No rows returned. Data may be delayed or unavailable.</p>
            )}
            {s.report.limitations.map((l) => (
              <p key={l}>{l}</p>
            ))}
          </article>
        ))}
        <div className="direction-actions">
          <Button
            variant="ghost"
            disabled={!analyticsOffset}
            onClick={() => setAnalyticsOffset((v) => Math.max(0, v - 24))}
          >
            Newer reports
          </Button>
          <Button
            variant="ghost"
            disabled={(snapshots.data?.length || 0) < 24}
            onClick={() => setAnalyticsOffset((v) => v + 24)}
          >
            Older reports
          </Button>
        </div>
      </section>
    </>
  );
}
