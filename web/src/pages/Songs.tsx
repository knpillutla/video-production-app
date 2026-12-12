import SongVideoStudio from '../components/SongVideoStudio';
import { DeleteArtifact } from '../components/DeleteArtifact';
import { useEffect, useState } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  api,
  useStudio,
  downloadAsset,
  type Page,
  type Performer,
} from "../api";
import MusicGenerator from "./MusicGenerator";
import { Button, ErrorNotice, PageHeading, Pagination } from "../components/ui";

type Song = {
  id: string;
  title: string;
  language: string;
  performer_id: string | null;
  music_brief: string;
};
type Variant = {
  id: string;
  version: number;
  status: string;
  filename: string;
  role: string;
  asset_id: string | null;
  license_evidence: string;
  source: string;
  voice_notes: string;
};
type Marker = {
  start: number;
  end: number;
  kind: string;
  label: string;
  singer_member_id: string | null;
};
type Report = {
  duration_seconds: number;
  sample_rate: number;
  channels: number;
  codec: string;
  integrated_lufs: number | null;
  true_peak_dbtp: number | null;
  clipping_risk: boolean | null;
  waveform: number[];
  tempo_bpm: number | null;
  tempo_confidence: number | null;
  beat_positions: number[];
  markers: Marker[];
  timing_source: string;
  limitations: string[];
};
type Analysis = { id: string; revision: number; report: Report };
function TimingMarkers({
  value,
  onChange,
}: {
  value: string;
  onChange: (v: string) => void;
}) {
  let markers: Marker[];
  try {
    const parsed = JSON.parse(value);
    if (!Array.isArray(parsed)) return null;
    markers = parsed;
  } catch {
    return null;
  }
  const update = (next: Marker[]) => onChange(JSON.stringify(next, null, 2));
  return (
    <div>
      <h3>Section and lyric timing markers</h3>
      {markers.map((marker, index) => (
        <fieldset className="reference-card" key={index}>
          <legend>Marker {index + 1}</legend>
          <div className="form-row">
            <label>
              Marker {index + 1} start (seconds)
              <input
                type="number"
                min="0"
                step="0.001"
                value={marker.start}
                onChange={(e) =>
                  update(
                    markers.map((m, i) =>
                      i === index ? { ...m, start: Number(e.target.value) } : m,
                    ),
                  )
                }
              />
            </label>
            <label>
              Marker {index + 1} end (seconds)
              <input
                type="number"
                min="0"
                step="0.001"
                value={marker.end}
                onChange={(e) =>
                  update(
                    markers.map((m, i) =>
                      i === index ? { ...m, end: Number(e.target.value) } : m,
                    ),
                  )
                }
              />
            </label>
            <label>
              Marker type
              <select
                value={marker.kind}
                onChange={(e) =>
                  update(
                    markers.map((m, i) =>
                      i === index ? { ...m, kind: e.target.value } : m,
                    ),
                  )
                }
              >
                {[
                  "section",
                  "vocal",
                  "instrumental",
                  "lyric",
                  "emotion",
                  "peak",
                ].map((k) => (
                  <option key={k}>{k}</option>
                ))}
              </select>
            </label>
            <label>
              Marker label
              <input
                value={marker.label}
                maxLength={500}
                onChange={(e) =>
                  update(
                    markers.map((m, i) =>
                      i === index ? { ...m, label: e.target.value } : m,
                    ),
                  )
                }
              />
            </label>
          </div>
          <label>
            Singer member ID (optional)
            <input
              value={marker.singer_member_id || ""}
              onChange={(e) =>
                update(
                  markers.map((m, i) =>
                    i === index
                      ? { ...m, singer_member_id: e.target.value || null }
                      : m,
                  ),
                )
              }
            />
          </label>
          <Button
            type="button"
            variant="ghost"
            onClick={() => update(markers.filter((_, i) => i !== index))}
          >
            Remove timing marker
          </Button>
        </fieldset>
      ))}
      <Button
        type="button"
        variant="outline"
        onClick={() =>
          update([
            ...markers,
            {
              start: 0,
              end: 0.5,
              kind: "section",
              label: "Opening",
              singer_member_id: null,
            },
          ])
        }
      >
        Add timing marker
      </Button>
    </div>
  );
}
async function putAudio(id: string, file: File) {
  return api(`/song-versions/${id}/audio`, {
    method: "PUT",
    headers: { "Content-Type": "application/octet-stream" },
    body: file,
  });
}
export default function Songs() {
  const nav = useNavigate();
  const [offset, setOffset] = useState(0);
  const [q, setQ] = useState("");
  const performers = useQuery({
    queryKey: ["performers-select"],
    queryFn: () => api<Page<Performer>>("/performers?limit=100"),
  });
  const list = useQuery({
    queryKey: ["songs", offset, q],
    queryFn: () =>
      api<Page<Song>>(`/songs?offset=${offset}&q=${encodeURIComponent(q)}`),
  });
  const create = useMutation({
    mutationFn: (body: unknown) =>
      api<Song>("/songs", { method: "POST", body: JSON.stringify(body) }),
    onSuccess: (s) => nav("/songs/" + s.id),
  });
  return (
    <>
      <PageHeading
        eyebrow="SONG LIBRARY"
        title="Keep every take. Approve your master."
        description="Licensed audio imports, stems and variants with nondestructive analysis."
      />
      <ErrorNotice error={list.error || performers.error || create.error} />
      <div className="notice">
        <p>
          Manual import is available. MusicAPI.ai is the default generation
          provider. ElevenLabs Music and Stable Audio can be selected in the
          private JSON. Visual identity and singing voice are tracked
          separately.
        </p>
      </div>
      <section className="panel direction-panel">
        <h2>New song</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            create.mutate({
              title: f.get("title"),
              language: f.get("language"),
              performer_id: f.get("performer") || null,
              music_brief: f.get("brief"),
            });
          }}
        >
          <div className="form-row">
            <label>
              Song title
              <input name="title" required maxLength={160} />
            </label>
            <label>
              Song language
              <input
                name="language"
                defaultValue="te"
                required
                maxLength={20}
              />
            </label>
            <label>
              Song performer
              <select name="performer">
                <option value="">Independent song</option>
                {performers.data?.items.map((p) => (
                  <option value={p.id} key={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <label>
            Music-production brief
            <textarea name="brief" maxLength={8000} />
          </label>
          <Button disabled={create.isPending}>Create song</Button>
        </form>
      </section>
      <section className="panel direction-panel">
        <label>
          Search songs
          <input
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setOffset(0);
            }}
          />
        </label>
        {list.data?.items.map((s) => (
          <div className="direction-actions" key={s.id}>
            <Link to={"/songs/" + s.id}>
              <strong>{s.title}</strong> · {s.language}
            </Link>
          </div>
        ))}
        {list.data && (
          <Pagination
            page={offset / 24}
            total={list.data.total}
            onChange={(p) => setOffset(p * 24)}
          />
        )}
      </section>
    </>
  );
}
export function SongDetail() {
  const { songId = "" } = useParams();
  const cache = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState("");
  const [error, setError] = useState<unknown>();
  const [preview, setPreview] = useState("");
  const [markers, setMarkers] = useState("[]");
  const song = useQuery({
    queryKey: ["song", songId],
    queryFn: () => api<Song>("/songs/" + songId),
  });
  const variants = useQuery({
    queryKey: ["song-versions", songId, offset],
    queryFn: () => api<Variant[]>(`/songs/${songId}/versions?offset=${offset}`),
    refetchInterval: 3000,
  });
  const active =
    variants.data?.find((v) => v.id === selected) || variants.data?.[0];
  const analyses = useQuery({
    queryKey: ["audio-analysis", active?.id],
    queryFn: () => api<Analysis[]>(`/song-versions/${active?.id}/analysis`),
    enabled: !!active,
    refetchInterval: 3000,
  });
  const productions = useQuery({
    queryKey: ["productions-attach"],
    queryFn: () =>
      api<Page<{ id: string; title: string }>>("/productions?limit=100"),
  });
  const report = analyses.data?.[0];
  useEffect(() => {
    setMarkers(JSON.stringify(report?.report.markers || [], null, 2));
  }, [report?.id]);
  useEffect(() => {
    setPreview("");
    if (!active || !report) return;
    let url = "";
    let cancelled = false;
    fetch(`/api/v1/song-versions/${active.id}/preview`, {
      headers: { "X-Workspace-ID": useStudio.getState().workspace },
    })
      .then(async (r) => {
        if (!r.ok) throw new Error("Audio preview failed");
        const blob = await r.blob();
        if (!cancelled) {
          url = URL.createObjectURL(blob);
          setPreview(url);
        }
      })
      .catch((e) => {
        if (!cancelled) setError(e);
      });
    return () => {
      cancelled = true;
      if (url) URL.revokeObjectURL(url);
    };
  }, [active?.id, !!report]);
  const invalidate = () => {
    cache.invalidateQueries({ queryKey: ["song-versions", songId] });
    cache.invalidateQueries({ queryKey: ["audio-analysis"] });
    cache.invalidateQueries({ queryKey: ["assets"] });
  };
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api(path, {
        method: "POST",
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      }),
    onSuccess: invalidate,
  });
  const upload = useMutation({
    mutationFn: async ({
      form,
      resume,
    }: {
      form: FormData;
      resume?: string;
    }) => {
      const file = form.get("audio") as File;
      if (!file || !file.size) throw new Error("Select an audio file");
      if (file.size > 64 * 1024 * 1024)
        throw new Error("Audio upload limit is 64 MiB");
      let id = resume;
      if (!id) {
        const version = await api<Variant>(`/songs/${songId}/imports`, {
          method: "POST",
          body: JSON.stringify({
            filename: file.name,
            role: form.get("role"),
            license_evidence: form.get("license"),
            source: form.get("source"),
            voice_notes: form.get("voice"),
            lyrics_version_id: form.get("lyrics") || null,
          }),
        });
        id = version.id;
      }
      await putAudio(id, file);
      return id;
    },
    onSuccess: (id) => {
      setSelected(id);
      invalidate();
    },
    onError: invalidate,
  });
  return (
    <>
      <PageHeading
        eyebrow="SONGS · APPROVAL & ANALYSIS"
        title={song.data?.title || "Song library"}
        description="Original audio stays immutable. Previews and timing revisions are separate."
      />
      <Link to="/songs">← Song library</Link>
      <ErrorNotice
        error={
          song.error ||
          variants.error ||
          analyses.error ||
          productions.error ||
          change.error ||
          upload.error ||
          error
        }
      />
      <section className="panel direction-panel">
        <h2>Import audio variant</h2>
        <p>
          WAV, MP3, FLAC, OGG or M4A · up to 64 MiB and 15 minutes. Masters must
          be stereo. Stems, vocals and other tracks may be mono.
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            upload.mutate({ form: new FormData(e.currentTarget) });
          }}
        >
          <label>
            Audio file
            <input
              name="audio"
              type="file"
              accept=".wav,.mp3,.flac,.ogg,.m4a"
              required
            />
          </label>
          <div className="form-row">
            <label>
              Track role
              <select name="role">
                {[
                  "master",
                  "vocal",
                  "instrumental",
                  "stem",
                  "speech",
                  "ambience",
                  "applause",
                ].map((r) => (
                  <option key={r}>{r}</option>
                ))}
              </select>
            </label>
            <label>
              Audio source
              <input
                name="source"
                defaultValue="Manual licensed import"
                required
                maxLength={100}
              />
            </label>
            <label>
              Approved lyrics version ID (optional)
              <input
                name="lyrics"
                placeholder="Copy the version ID shown in Lyrics studio"
              />
            </label>
          </div>
          <label>
            License / permission evidence
            <textarea name="license" minLength={5} maxLength={4000} required />
          </label>
          <label>
            Singing voice identity / notes
            <textarea
              name="voice"
              maxLength={4000}
              placeholder="Describe the authorized voice and any continuity limitations"
            />
          </label>
          <Button disabled={upload.isPending}>
            {upload.isPending ? "Uploading audio…" : "Import and analyze audio"}
          </Button>
        </form>
      </section>
      <DeleteArtifact kind='songs' id={songId} redirect='/songs' />
      <Link className="button button-outline" to={'/song-workflow?song='+songId}>View song workflow</Link>
      <SongVideoStudio songId={songId} />
      <MusicGenerator songId={songId} />
      {active && (
        <section className="panel direction-panel">
          <h2>Audio versions</h2>
          <label>
            Audio version
            <select
              value={active.id}
              onChange={(e) => setSelected(e.target.value)}
            >
              {variants.data?.map((v) => (
                <option key={v.id} value={v.id}>
                  Version {v.version} · {v.role} · {v.status}
                </option>
              ))}
            </select>
          </label>
          <div className="direction-actions">
            <Button
              variant="ghost"
              disabled={!offset}
              onClick={() => setOffset((v) => Math.max(0, v - 24))}
            >
              Newer audio
            </Button>
            <Button
              variant="ghost"
              disabled={(variants.data?.length || 0) < 24}
              onClick={() => setOffset((v) => v + 24)}
            >
              Older audio
            </Button>
          </div>
          <p>
            {active.filename} · {active.source}
          </p>
          <p>License: {active.license_evidence}</p>
          <small className="mono">Song version ID: {active.id}</small>
          <p>
            Voice:{" "}
            {active.voice_notes ||
              "Not specified; voice consistency is not assumed"}
          </p>
          <div className="direction-actions">
            <Button
              disabled={change.isPending || active.status !== "draft"}
              onClick={() =>
                change.mutate({ path: `/song-versions/${active.id}/approve` })
              }
            >
              Approve audio
            </Button>
            {active.asset_id && (
              <Button
                variant="outline"
                onClick={() => downloadAsset(active.asset_id!).catch(setError)}
              >
                Download original audio
              </Button>
            )}
          </div>
          {active.status === "processing" && (
            <p role="status">
              Analyzing audio in the background…{" "}
              <Link to="/jobs">View jobs</Link>
            </p>
          )}
          {active.status === "rejected" && (
            <p role="status">
              This file failed validation. Import a supported audio-only file as
              a new variant.
            </p>
          )}
          {active.status === "upload_pending" && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                upload.mutate({
                  form: new FormData(e.currentTarget),
                  resume: active.id,
                });
              }}
            >
              <label>
                Resume pending audio upload
                <input
                  name="audio"
                  type="file"
                  accept=".wav,.mp3,.flac,.ogg,.m4a"
                  required
                />
              </label>
              <Button disabled={upload.isPending}>Resume upload</Button>
            </form>
          )}
          {preview && (
            <audio
              controls
              src={preview}
              preload="metadata"
              aria-label="Song audio preview"
            />
          )}
          {report && (
            <>
              <h3>Audio analysis · revision {report.revision}</h3>
              <div className="audio-metrics">
                <span>
                  Duration{" "}
                  <strong>{report.report.duration_seconds.toFixed(2)} s</strong>
                </span>
                <span>
                  Channels <strong>{report.report.channels}</strong>
                </span>
                <span>
                  Sample rate <strong>{report.report.sample_rate} Hz</strong>
                </span>
                <span>
                  Loudness{" "}
                  <strong>
                    {report.report.integrated_lufs ?? "Unavailable"} LUFS
                  </strong>
                </span>
                <span>
                  True peak{" "}
                  <strong>
                    {report.report.true_peak_dbtp ?? "Unavailable"} dBTP
                  </strong>
                </span>
                <span>
                  Tempo{" "}
                  <strong>{report.report.tempo_bpm ?? "Unknown"} BPM</strong>
                </span>
              </div>
              <p>
                Timing source: {report.report.timing_source} · Confidence:{" "}
                {report.report.tempo_confidence === null
                  ? "Manual correction"
                  : report.report.tempo_confidence}{" "}
                · Clipping risk:{" "}
                {report.report.clipping_risk === null
                  ? "Unknown"
                  : report.report.clipping_risk
                    ? "Detected"
                    : "Not detected"}
              </p>
              <svg
                viewBox="0 0 512 100"
                className="audio-waveform"
                role="img"
                aria-label="Audio waveform"
              >
                <line x1="0" x2="512" y1="50" y2="50" stroke="#718069" />
                {report.report.waveform.map((v, i) => (
                  <line
                    key={i}
                    x1={(i * 512) / report.report.waveform.length}
                    x2={(i * 512) / report.report.waveform.length}
                    y1={50 - v * 48}
                    y2={50 + v * 48}
                    stroke="#819e42"
                  />
                ))}
              </svg>
              <p>
                {report.report.beat_positions.length} beat suggestions ·{" "}
                {report.report.markers.length} manual section / lyric markers
              </p>
              <ul>
                {report.report.limitations.map((l) => (
                  <li key={l}>{l}</li>
                ))}
              </ul>
              <details>
                <summary>Correct tempo and timing</summary>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    try {
                      const f = new FormData(e.currentTarget);
                      change.mutate({
                        path: `/song-versions/${active.id}/analysis`,
                        body: {
                          tempo_bpm: f.get("tempo")
                            ? Number(f.get("tempo"))
                            : null,
                          beat_positions: String(f.get("beats"))
                            .split(",")
                            .map((v) => v.trim())
                            .filter(Boolean)
                            .map(Number),
                          markers: JSON.parse(markers),
                          note: f.get("note"),
                        },
                      });
                    } catch (e) {
                      setError(e);
                    }
                  }}
                >
                  <label>
                    Corrected tempo (BPM)
                    <input
                      name="tempo"
                      type="number"
                      min="30"
                      max="240"
                      step="0.01"
                      defaultValue={report.report.tempo_bpm || ""}
                    />
                  </label>
                  <label>
                    Corrected beat positions (seconds, comma separated)
                    <textarea
                      name="beats"
                      defaultValue={report.report.beat_positions.join(", ")}
                    />
                  </label>
                  <p>
                    Markers use start/end seconds, kind (section, vocal,
                    instrumental, lyric, emotion or peak), label and optional
                    singer_member_id. These are human-entered annotations; no
                    automatic transcription or singer identification is claimed.
                  </p>
                  <TimingMarkers value={markers} onChange={setMarkers} />
                  <details>
                    <summary>Advanced marker data</summary>
                    <label>
                      Timing markers JSON
                      <textarea
                        className="json-editor"
                        value={markers}
                        onChange={(e) => setMarkers(e.target.value)}
                      />
                    </label>
                  </details>
                  <label>
                    Correction evidence / note
                    <input
                      name="note"
                      minLength={5}
                      maxLength={2000}
                      required
                    />
                  </label>
                  <Button disabled={change.isPending}>
                    Save timing revision
                  </Button>
                </form>
              </details>
              <details>
                <summary>Analysis history</summary>
                {analyses.data?.map((a) => (
                  <p key={a.id}>
                    Revision {a.revision} · {a.report.timing_source} ·{" "}
                    {a.report.tempo_bpm ?? "Unknown"} BPM
                  </p>
                ))}
              </details>
            </>
          )}
          {active.status === "approved" && active.role === "master" && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                const id = new FormData(e.currentTarget).get("production");
                change.mutate({
                  path: `/productions/${id}/audio`,
                  body: { song_version_id: active.id },
                });
              }}
            >
              <label>
                Attach master to production
                <select name="production" required>
                  <option value="">Select production</option>
                  {productions.data?.items.map((p) => (
                    <option key={p.id} value={p.id}>
                      {p.title}
                    </option>
                  ))}
                </select>
              </label>
              <Button disabled={change.isPending}>
                Attach approved master
              </Button>
              {change.isSuccess && <p role="status">Saved.</p>}
            </form>
          )}
        </section>
      )}
    </>
  );
}
export function Providers() {
  const config = useQuery({
    queryKey: ["providers"],
    queryFn: () =>
      api<{
        roles: {
          role: string;
          platform: string;
          model: string;
          enabled: boolean;
          key_configured: boolean;
          adapter_implemented: boolean;
          pricing: {
            basis: string;
            source: string;
            note: string;
            input_usd_per_million?: string;
            output_usd_per_million?: string;
            usd_per_generation?: string;
            usd_per_second?: string;
          } | null;
          available: boolean;
        }[];
      }>("/providers"),
  });
  return (
    <>
      <PageHeading
        eyebrow="PROVIDER SETTINGS"
        title="Choose the right platform for each task."
        description="Lyrics, image and video routing are independent. Keys stay on the server."
      />
      <ErrorNotice error={config.error} />
      <section className="panel direction-panel">
        <p>
          Edit the private providers.local.json file on the server. Lyrics
          defaults to OpenAI and also supports Gemini. Set the model, enable the
          route with enabled: true or turn it off with enabled: false. Bundled
          model pricing supplies budget estimates automatically. Prices do not
          expire and stay saved when a route is off. Optional pricing overrides
          are for account-specific rates; you do not need to edit prices to
          switch providers.
        </p>
        <div className="table-wrap">
          <table>
            <thead>
              <tr>
                <th>Role</th>
                <th>Platform</th>
                <th>Model</th>
                <th>Key</th>
                <th>Enabled</th>
                <th>Budget pricing</th>
                <th>Adapter</th>
              </tr>
            </thead>
            <tbody>
              {config.data?.roles.map((r) => (
                <tr key={r.role}>
                  <td>{r.role}</td>
                  <td>{r.platform}</td>
                  <td>{r.model || "Not set"}</td>
                  <td>{r.key_configured ? "Configured" : "Not configured"}</td>
                  <td>{r.enabled ? "On" : "Off"}</td>
                  <td>
                    {r.pricing ? (
                      <>
                        <strong>
                          {r.pricing.basis === "estimate"
                            ? "Estimate"
                            : r.pricing.basis === "custom"
                              ? "Custom rate"
                              : "Published rate"}
                        </strong>
                        <div>
                          {r.pricing.input_usd_per_million
                            ? `$${r.pricing.input_usd_per_million} input / $${r.pricing.output_usd_per_million} output per 1M tokens`
                            : [
                                r.pricing.usd_per_generation &&
                                  `$${r.pricing.usd_per_generation}/generation`,
                                r.pricing.usd_per_second &&
                                  `$${r.pricing.usd_per_second}/second`,
                              ]
                                .filter(Boolean)
                                .join(" + ")}
                        </div>
                        {r.pricing.note && <small>{r.pricing.note}</small>}
                      </>
                    ) : (
                      "No estimate"
                    )}
                  </td>
                  <td>
                    {r.adapter_implemented
                      ? r.available
                        ? "Configured"
                        : "Disabled / incomplete configuration"
                      : "Not implemented"}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
        <p>
          Manual licensed audio import is available. MusicAPI.ai (default),
          ElevenLabs Music and Stable Audio adapters are installed; configured
          credentials and an enabled route are required. Estimates are for
          budgeting; the provider invoice determines actual charges. Do not
          paste credentials into lyrics or song briefs.
        </p>
      </section>
    </>
  );
}




