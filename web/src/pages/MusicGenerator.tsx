import { useCreativeContext } from '../components/useCreativeContext';
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { api } from "../api";
import { Button, ErrorNotice } from "../components/ui";
import { ComposerStyle } from "../components/ComposerStyle";
type RequestRow = {
  id: string;
  status: string;
  provider: { platform: string; model: string };
  provider_job_id: string | null;
  estimate_microusd: number;
  actual_microusd: number | null;
  error: string | null;
  payload?: { cinematic_style?: string; lyrics_production_brief?: string; song_music_brief?: string; prompt: string; style: string };
};
const money = (n: number) => `$${(n / 1e6).toFixed(6)}`;
export default function MusicGenerator({ songId }: { songId: string }) {
  const cache = useQueryClient();
  const context = useCreativeContext(songId);
  const creative = context.data?.plan;
  const [offset, setOffset] = useState(0);
  const history = useQuery({
    queryKey: ["music-requests", songId, offset],
    queryFn: () =>
      api<RequestRow[]>(
        `/songs/${songId}/generation-requests?offset=${offset}`,
      ),
    refetchInterval: 5000,
  });
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api(path, {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["music-requests", songId] });
      cache.invalidateQueries({ queryKey: ["song-versions", songId] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  return (
    <section className="panel direction-panel">
      <h2>Generate music</h2>
      <p>
        MusicAPI.ai is the default. ElevenLabs Music and Stable Audio are
        alternatives through the independent music route. Provider limits
        differ; Stable Audio is used for instrumental beds. Generation requires
        a configured key, a saved budget estimate, workspace budget and separate
        paid approval.
      </p>
      <Link to="/providers">Provider settings</Link> ·{" "}
      <Link to="/lyrics">Lyrics and workspace budget</Link>
      <ErrorNotice error={history.error || change.error} />
      {creative&&<p>Music brief and approved lyrics are filled from your creative plan. Edit the brief below to override it. <Link to={'/lyrics/'+creative.lyrics_document_id}>Review lyrics</Link></p>}
      <form key={creative?.id||'manual'}
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          change.mutate({
            path: `/songs/${songId}/generation-requests`,
            body: {
              composer_style: f.get("composer_style"),
              prompt: f.get("prompt"),
              style: f.get("style"),
              duration_seconds: Number(f.get("duration")),
              instrumental: f.get("instrumental") === "on",
              lyrics_version_id: f.get("lyrics") || null,
              license_evidence: f.get("license"),
              voice_notes: f.get("voice"),
            },
          });
        }}
      >
        <label>
          Music generation brief
          <textarea name="prompt" defaultValue={creative?.effective.music_brief||""} minLength={5} maxLength={4000} required />
        </label>
        <ComposerStyle inherit />
        <div className="form-row">
          <label>
            Style tags
            <input name="style" maxLength={1000} />
          </label>
          <label>
            Requested duration (seconds)
            <input
              name="duration"
              type="number"
              min="3"
              max="600"
              defaultValue={creative?.selection.target_duration_seconds||180}
              required
            />
          </label>
          <label>
            Approved lyrics version ID
            <input key={context.data?.approved_lyrics_version_id||"none"} name="lyrics" defaultValue={context.data?.approved_lyrics_version_id||""} placeholder="Auto-selected from the creative flow once lyrics are approved" />
          </label>
        </div>
        <label>
          <input name="instrumental" type="checkbox" />
          Instrumental without sung lyrics
        </label>
        <label>
          Generation rights / license evidence
          <textarea
            name="license"
            minLength={5}
            maxLength={4000}
            required
            placeholder="Account plan and intended usage rights; no unlicensed voice imitation"
          />
        </label>
        <label>
          Authorized voice notes
          <textarea name="voice" maxLength={4000} />
        </label>
        <Button disabled={change.isPending}>Propose music generation</Button>
      </form>
      {history.data?.map((r) => (
        <article className="reference-card" key={r.id}>
          <strong>
            {r.provider.platform} · {r.provider.model} · {r.status}
          </strong>
          <p>
            Estimate: {money(r.estimate_microusd)} ·{" "}
            {r.actual_microusd === null
              ? "Invoice reconciliation pending"
              : `Verified billed amount: ${money(r.actual_microusd)}`}
          </p>
          {r.provider_job_id && (
            <small>Provider task: {r.provider_job_id}</small>
          )}
          {r.error && <p role="status">{r.error}</p>}
          {r.payload?.cinematic_style && <details><summary>Review music direction</summary><p>{r.payload.cinematic_style}</p><p>{r.payload.prompt}</p><p>{r.payload.style}</p><p>{r.payload.lyrics_production_brief}</p><p>{r.payload.song_music_brief}</p></details>}
          {r.status === "proposed" && (
            <Button
              disabled={change.isPending}
              onClick={() =>
                change.mutate({
                  path: `/music-generation/${r.id}/approve`,
                  body: { acknowledge_paid_operation: true },
                })
              }
            >
              Approve paid music generation · {money(r.estimate_microusd)}
            </Button>
          )}
          {r.status === "needs_reconciliation" &&
            r.provider_job_id &&
            r.provider.platform === "musicapi" && (
              <Button
                variant="outline"
                disabled={change.isPending}
                onClick={() =>
                  change.mutate({ path: `/music-generation/${r.id}/resume` })
                }
              >
                Resume existing task polling
              </Button>
            )}
          {["needs_reconciliation", "sent", "succeeded"].includes(r.status) && (
            <details>
              <summary>Reconcile music billing (administrator)</summary>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  const f = new FormData(e.currentTarget);
                  change.mutate({
                    path: `/music-generation/${r.id}/reconcile`,
                    body: {
                      actual_microusd: Math.round(
                        Number(f.get("actual")) * 1e6,
                      ),
                      evidence: f.get("evidence"),
                    },
                  });
                }}
              >
                <label>
                  Verified charge (USD)
                  <input
                    name="actual"
                    type="number"
                    min="0"
                    max="1000000"
                    step="0.000001"
                    required
                  />
                </label>
                <label>
                  Provider billing evidence
                  <input
                    name="evidence"
                    minLength={10}
                    maxLength={4000}
                    required
                  />
                </label>
                <Button disabled={change.isPending}>
                  Record music billing
                </Button>
              </form>
            </details>
          )}
        </article>
      ))}
      <div className="direction-actions">
        <Button
          variant="ghost"
          disabled={!offset}
          onClick={() => setOffset((v) => Math.max(0, v - 24))}
        >
          Newer generation requests
        </Button>
        <Button
          variant="ghost"
          disabled={(history.data?.length || 0) < 24}
          onClick={() => setOffset((v) => v + 24)}
        >
          Older generation requests
        </Button>
      </div>
      <p>
        MusicAPI may return multiple takes. Results are saved privately,
        analyzed and added as separate draft audio versions; no generated master
        is automatically approved. Duration and exact lyric adherence depend on
        the provider and require review.
      </p>
    </section>
  );
}


