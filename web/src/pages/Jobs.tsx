import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Activity, ArrowRight, CheckCircle2, RotateCcw } from "lucide-react";
import { api, type Job, type Page } from "../api";
import { Button, ErrorNotice, PageHeading, Pagination } from "../components/ui";
export default function Jobs() {
  const [page, setPage] = useState(0);
  const [queue, setQueue] = useState("generation");
  const client = useQueryClient();
  const list = useQuery({
    queryKey: ["jobs", page],
    queryFn: () => api<Page<Job>>(`/jobs?offset=${page * 24}`),
    refetchInterval: 3000,
  });
  const run = useMutation({
    mutationFn: () =>
      api("/jobs", {
        method: "POST",
        headers: {
          "Idempotency-Key": Array.from(
            crypto.getRandomValues(new Uint8Array(16)),
            (b) => b.toString(16).padStart(2, "0"),
          ).join(""),
        },
        body: JSON.stringify({ kind: "storage_verify", queue }),
      }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["jobs"] }),
  });
  const retry = useMutation({
    mutationFn: (id: string) => api(`/jobs/${id}/retry`, { method: "POST" }),
    onSuccess: () => client.invalidateQueries({ queryKey: ["jobs"] }),
  });
  return (
    <>
      <PageHeading
        eyebrow="PRODUCTION OPERATIONS"
        title="A little work behind the scenes."
        description="Durable jobs, dedicated queues, and a clear view of every result."
      />
      <section className="verification panel">
        <div className="empty-icon">
          <Activity size={25} />
        </div>
        <div>
          <h2>Verify your media pipeline</h2>
          <p>
            Queue a real background job that writes an immutable test asset,
            verifies its checksum, and records it in your library.
          </p>
          <small>No AI generation. No provider charges.</small>
        </div>
        <div className="verify-controls">
          <label>
            Worker queue
            <select
              aria-label="Worker queue"
              value={queue}
              onChange={(e) => setQueue(e.target.value)}
            >
              {["generation", "render", "publishing", "analytics"].map((q) => (
                <option key={q}>{q}</option>
              ))}
            </select>
          </label>
          <Button disabled={run.isPending} onClick={() => run.mutate()}>
            Run storage check
            <ArrowRight size={16} />
          </Button>
        </div>
      </section>
      <ErrorNotice error={list.error || run.error || retry.error} />
      {run.isSuccess && (
        <div role="status" className="success">
          Verification queued. Results update automatically.
        </div>
      )}
      <div className="panel table-wrap">
        <table>
          <thead>
            <tr>
              <th>Job / ID</th>
              <th>Queue</th>
              <th>Status</th>
              <th>Attempts</th>
              <th>Result</th>
            </tr>
          </thead>
          <tbody>
            {list.data?.items.map((job) => (
              <tr key={job.id}>
                <td>
                  <strong>
                    {job.kind === "audio_analyze"
                      ? "Audio analysis"
                      : job.kind === "lyrics_generate"
                        ? "Lyrics generation"
                        : job.kind === "music_generate"
                          ? "Music generation"
                          : job.kind === "media_ingest"
                            ? "Media inspection & proxy"
                            : job.kind === "identity_images"
                              ? "Band & character images"
                              : job.kind === "media_generate"
                                ? "Visual generation"
                                : job.kind === "timeline_preview"
                                  ? "Edit review preview"
                                  : job.kind === "final_render"
                                    ? "Final render & quality control"
                                    : job.kind.startsWith("youtube_")
                                      ? job.kind.replaceAll("_", " ")
                                      : "Storage verification"}
                  </strong>
                  <small className="mono">
                    {job.id.slice(0, 8)} ·{" "}
                    {new Date(job.created_at).toLocaleString()}
                  </small>
                </td>
                <td>{job.queue}</td>
                <td>
                  <span className={`badge status-${job.status}`}>
                    {job.status === "succeeded" && <CheckCircle2 size={12} />}{" "}
                    {job.status}
                  </span>
                </td>
                <td>{job.attempts}</td>
                <td>
                  {job.status === "succeeded" ? (
                    <small className="mono">
                      {job.result.checksum ? (
                        <>
                          {String(job.result.checksum).slice(0, 16)}…<br />
                          Checksum verified
                        </>
                      ) : job.kind === "audio_analyze" ? (
                        "Audio analysis complete"
                      ) : job.kind === "music_generate" ? (
                        "Music variants imported"
                      ) : job.kind === "identity_images" ? (
                        "Band images ready for identity review"
                      ) : job.kind === "media_generate" ? (
                        "Media take imported"
                      ) : job.kind === "media_ingest" ? (
                        "Media proxy ready"
                      ) : job.kind === "timeline_preview" ? (
                        "Review preview ready"
                      ) : job.kind === "final_render" ? (
                        "Final export ready for quality review"
                      ) : (
                        "Lyrics draft created"
                      )}
                    </small>
                  ) : job.status === "failed" ? (
                    <>
                      <small>{job.error}</small>
                      <Button
                        variant="outline"
                        onClick={() => retry.mutate(job.id)}
                        disabled={
                          retry.isPending ||
                          [
                            "lyrics_generate",
                            "music_generate",
                            "media_generate",
                            "identity_images",
                            "song_video",
                            "youtube_publish",
                          ].includes(job.kind)
                        }
                      >
                        <RotateCcw size={12} />
                        Retry
                      </Button>
                    </>
                  ) : (
                    <small>Awaiting worker</small>
                  )}
                </td>
              </tr>
            ))}
          </tbody>
        </table>
        {list.isPending ? (
          <div role="status" className="loading">
            Loading jobs…
          </div>
        ) : (
          !list.data?.items.length && (
            <div className="empty">
              <Activity size={32} />
              <h3>All quiet in the studio.</h3>
              <p>Run a storage check to test your background workers.</p>
            </div>
          )
        )}
      </div>
      <Pagination
        page={page}
        total={list.data?.total ?? 0}
        onChange={setPage}
      />
    </>
  );
}

