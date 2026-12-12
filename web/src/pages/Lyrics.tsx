import { useEffect, useState } from "react";
import { Link, useNavigate, useParams, useSearchParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, useStudio, type Page, type Performer } from "../api";
import { Button, ErrorNotice, PageHeading, Pagination } from "../components/ui";
import { ComposerStyle } from "../components/ComposerStyle";

type Section = {
  label: string;
  kind: "lyrics" | "instrumental";
  text: string;
  singer_member_id: string | null;
};
type Content = {
  sections: Section[];
  hook: string;
  production_brief: string;
  transliteration: string;
  translation: string;
};
type Doc = {
  id: string;
  title: string;
  language: string;
  performer_id: string | null;
  brief: Record<string, unknown>;
};
type Version = {
  id: string;
  version: number;
  status: string;
  content: Content;
  provenance: Record<string, unknown>;
};
type Generation = {
  id: string;
  status: string;
  provider: { platform: string; model: string };
  estimate_microusd: number;
  actual_microusd: number | null;
  error: string | null;
};
const empty = (): Content => ({
  sections: [
    { label: "Pallavi", kind: "lyrics", text: "", singer_member_id: null },
  ],
  hook: "",
  production_brief: "",
  transliteration: "",
  translation: "",
});
const usd = (n: number) => `$${(n / 1000000).toFixed(6)}`;
export async function downloadFile(path: string, name: string) {
  const workspace = useStudio.getState().workspace;
  // Normalize accidental double-'?' query strings (e.g. "...?v=abc?download=true")
  const firstQ = path.indexOf("?");
  const normalizedPath =
    firstQ >= 0
      ? path.slice(0, firstQ + 1) + path.slice(firstQ + 1).replace(/\?/g, "&")
      : path;
  const fullPath = normalizedPath.startsWith("/api/v1")
    ? normalizedPath
    : "/api/v1" + normalizedPath;

  // For workflow asset endpoints (especially large 4K MP4s), use a native streaming browser
  // download via workspace_id query param so Chrome starts downloading immediately with
  // native progress bar and zero in-memory blob buffering.
  if (fullPath.includes("/workflow/assets/")) {
    const hasWs = /[?&]workspace_id=/.test(fullPath);
    const hasDl = /[?&]download=/.test(fullPath);
    let directUrl = fullPath;
    if (!hasWs && workspace) {
      directUrl += `${directUrl.includes("?") ? "&" : "?"}workspace_id=${encodeURIComponent(workspace)}`;
    }
    if (!hasDl) {
      directUrl += `${directUrl.includes("?") ? "&" : "?"}download=true`;
    }
    const a = document.createElement("a");
    a.href = directUrl;
    a.download = name;
    a.rel = "noopener";
    document.body.appendChild(a);
    a.click();
    a.remove();
    return;
  }

  const r = await fetch(fullPath, {
    headers: { "X-Workspace-ID": workspace },
  });
  if (!r.ok) throw new Error(`Download failed (HTTP ${r.status})`);
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 60000);
}
export default function Lyrics() {
  const nav = useNavigate();
  const [offset, setOffset] = useState(0);
  const [q, setQ] = useState("");
  const options = useQuery({
    queryKey: ["lyrics-options"],
    queryFn: () =>
      api<{ languages: Record<string, string>; telugu_presets: string[] }>(
        "/lyrics/options",
      ),
  });
  const performers = useQuery({
    queryKey: ["performers-select"],
    queryFn: () => api<Page<Performer>>("/performers?limit=100"),
  });
  const list = useQuery({
    queryKey: ["lyrics", offset, q],
    queryFn: () =>
      api<Page<Doc>>(`/lyrics?offset=${offset}&q=${encodeURIComponent(q)}`),
  });
  const create = useMutation({
    mutationFn: (body: unknown) =>
      api<Doc>("/lyrics", { method: "POST", body: JSON.stringify(body) }),
    onSuccess: (d) => nav("/lyrics/" + d.id),
  });
  return (
    <>
      <PageHeading
        eyebrow="LYRICS STUDIO"
        title="Find the words. Keep your voice."
        description="Original multilingual lyrics with version history, singer assignments and approval."
      />
      <ErrorNotice
        error={list.error || options.error || performers.error || create.error}
      />
      <section className="panel direction-panel">
        <h2>New lyrics document</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            create.mutate({
              title: f.get("title"),
              language: f.get("language"),
              performer_id: f.get("performer") || null,
              brief: {
                composer_style: f.get("composer_style"),
                theme: f.get("theme"),
                story: f.get("story"),
                mood: f.get("mood"),
                genre: f.get("genre"),
                target_duration_seconds: Number(f.get("duration")),
                vocal_arrangement: f.get("vocals"),
                instruments: String(f.get("instruments"))
                  .split(",")
                  .map((v) => v.trim())
                  .filter(Boolean),
                tempo: f.get("tempo") ? Number(f.get("tempo")) : null,
                dialect: f.get("dialect"),
                audience: f.get("audience"),
                instructions: f.get("instructions"),
              },
            });
          }}
        >
          <div className="form-row">
            <label>
              Lyrics title
              <input name="title" required maxLength={160} />
            </label>
            <label>
              Lyrics language
              <input
                name="language"
                list="lyric-languages"
                defaultValue="te"
                required
                maxLength={20}
              />
              <datalist id="lyric-languages">
                {Object.entries(options.data?.languages || {}).map(
                  ([code, name]) => (
                    <option key={code} value={code}>
                      {name}
                    </option>
                  ),
                )}
              </datalist>
            </label>
            <label>
              Performer (optional)
              <select name="performer">
                <option value="">Independent song</option>
                {performers.data?.items.map((p) => (
                  <option key={p.id} value={p.id}>
                    {p.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Theme
              <input name="theme" maxLength={2000} />
            </label>
            <label>
              Mood
              <input name="mood" maxLength={300} />
            </label>
            <label>
              Genre / Telugu preset
              <input name="genre" list="telugu-presets" maxLength={300} />
              <datalist id="telugu-presets">
                {options.data?.telugu_presets.map((p) => (
                  <option key={p}>{p}</option>
                ))}
              </datalist>
            </label>
            <label>
              Target duration (seconds)
              <input
                name="duration"
                type="number"
                defaultValue={180}
                min={15}
                max={900}
                required
              />
            </label>
            <label>
              Tempo (optional BPM)
              <input name="tempo" type="number" min={30} max={240} />
            </label>
            <label>
              Vocal arrangement
              <input name="vocals" maxLength={1000} />
            </label>
            <label>
              Instruments (comma separated)
              <input name="instruments" />
            </label>
            <label>
              Dialect
              <input name="dialect" maxLength={200} />
            </label>
            <label>
              Intended audience
              <input name="audience" maxLength={500} />
            </label>
          </div>
          <label>
            Story
            <textarea name="story" maxLength={4000} />
          </label>
          <ComposerStyle />
          <label>
            Creative instructions
            <textarea name="instructions" maxLength={8000} />
          </label>
          <Button disabled={create.isPending}>Create lyrics document</Button>
        </form>
      </section>
      <section className="panel direction-panel">
        <label>
          Search lyrics
          <input
            value={q}
            onChange={(e) => {
              setQ(e.target.value);
              setOffset(0);
            }}
          />
        </label>
        {list.data?.items.map((d) => (
          <div className="direction-actions" key={d.id}>
            <Link to={"/lyrics/" + d.id}>
              <strong>{d.title}</strong> ·{" "}
              {options.data?.languages[d.language] || d.language}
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
export function LyricsDetail() {
  const [setupParams]=useSearchParams();
  const { documentId = "" } = useParams();
  const creativeContext=useQuery({queryKey:['lyrics-creative-context',documentId],queryFn:()=>api<{plan:{song_id:string;id:string}|null}>('/lyrics/'+documentId+'/creative-context')});
  const cache = useQueryClient();
  const [offset, setOffset] = useState(0);
  const [selected, setSelected] = useState("");
  const [content, setContent] = useState<Content>(empty);
  const [localError, setLocalError] = useState<unknown>();
  const doc = useQuery({
    queryKey: ["lyrics-document", documentId],
    queryFn: () => api<Doc>("/lyrics/" + documentId),
  });
  const versions = useQuery({
    queryKey: ["lyrics-versions", documentId, offset],
    queryFn: () =>
      api<Version[]>(`/lyrics/${documentId}/versions?offset=${offset}`),
    refetchInterval: 5000,
  });
  const requests = useQuery({
    queryKey: ["lyrics-requests", documentId],
    queryFn: () =>
      api<Generation[]>(`/lyrics/${documentId}/generation-requests`),
    refetchInterval: 5000,
  });
  const performer = useQuery({
    queryKey: ["lyrics-cast", doc.data?.performer_id],
    queryFn: () => api<Performer>("/performers/" + doc.data?.performer_id),
    enabled: !!doc.data?.performer_id,
  });
  const funds = useQuery({
    queryKey: ["budget"],
    queryFn: () =>
      api<{
        limit_microusd: number;
        spent_microusd: number;
        reserved_microusd: number;
      }>("/budget"),
    refetchInterval: 5000,
  });
  const active =
    versions.data?.find((v) => v.id === selected) || versions.data?.[0];
  useEffect(() => {
    setContent(active ? structuredClone(active.content) : empty());
  }, [active?.id]);
  const change = useMutation({
    mutationFn: ({
      path,
      body,
      method = "POST",
    }: {
      path: string;
      body?: unknown;
      method?: string;
    }) =>
      api<{ id?: string; version?: number }>(path, {
        method,
        headers: { "Idempotency-Key": crypto.randomUUID() },
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      }),
    onSuccess: (r) => {
      if (r.id && r.version) setSelected(r.id);
      cache.invalidateQueries({ queryKey: ["lyrics-versions", documentId] });
      cache.invalidateQueries({ queryKey: ["lyrics-requests", documentId] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const run = (path: string, body?: unknown, method?: string) =>
    change.mutate({ path, body, method });
  const section = (index: number, patch: Partial<Section>) =>
    setContent((c) => ({
      ...c,
      sections: c.sections.map((s, i) =>
        i === index ? { ...s, ...patch } : s,
      ),
    }));
  return (
    <>
      <PageHeading
        eyebrow="LYRICS · VERSIONED ORIGINALS"
        title={doc.data?.title || "Lyrics studio"}
        description={`${doc.data?.language || ""} · Edit freely; approved versions are preserved.`}
      />
      <Link to="/lyrics">← Lyrics library</Link>
      <ErrorNotice
        error={
          doc.error ||
          versions.error ||
          performer.error ||
          requests.error ||
          funds.error ||
          change.error ||
          localError
        }
      />
      <section className="panel direction-panel">
        <h2>Lyrics editor</h2>
        {setupParams.has('setup')&&<p role='status'>Song and creative briefs are saved. Enable the lyrics provider in provider configuration, then propose lyrics generation below.</p>}
        {creativeContext.data?.plan&&<p><Link to={'/songs/'+creativeContext.data.plan.song_id}>Continue to music & images</Link> · <Link to={'/song-workflow?song='+creativeContext.data.plan.song_id}>Song workflow</Link></p>}
        {active && (
          <p>
            Version ID: <code>{active.id}</code>
          </p>
        )}
        <label>
          Lyrics version
          <select
            value={active?.id || ""}
            onChange={(e) => setSelected(e.target.value)}
          >
            <option value="">New draft</option>
            {versions.data?.map((v) => (
              <option key={v.id} value={v.id}>
                Version {v.version} · {v.status} · {String(v.provenance.source)}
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
            Newer versions
          </Button>
          <Button
            variant="ghost"
            disabled={(versions.data?.length || 0) < 24}
            onClick={() => setOffset((v) => v + 24)}
          >
            Older versions
          </Button>
          {active && (
            <>
              <Button
                disabled={change.isPending || active.status === "approved"}
                onClick={() => run(`/lyrics-versions/${active.id}/approve`)}
              >
                Approve lyrics
              </Button>
              <Button
                variant="outline"
                onClick={() =>
                  downloadFile(
                    `/lyrics-versions/${active.id}/export`,
                    `lyrics-v${active.version}.txt`,
                  ).catch(setLocalError)
                }
              >
                Export provider-ready lyrics
              </Button>
            </>
          )}
        </div>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            run(`/lyrics/${documentId}/versions`, {
              content,
              provenance_note: f.get("provenance"),
            });
          }}
        >
          {content.sections.map((s, index) => (
            <fieldset className="reference-card" key={index}>
              <legend>Section {index + 1}</legend>
              <div className="form-row">
                <label>
                  Section label
                  <input
                    value={s.label}
                    maxLength={100}
                    required
                    onChange={(e) => section(index, { label: e.target.value })}
                  />
                </label>
                <label>
                  Section type
                  <select
                    value={s.kind}
                    onChange={(e) =>
                      section(index, {
                        kind: e.target.value as Section["kind"],
                      })
                    }
                  >
                    <option value="lyrics">Lyrics</option>
                    <option value="instrumental">Instrumental marker</option>
                  </select>
                </label>
                <label>
                  Singer
                  <select
                    value={s.singer_member_id || ""}
                    onChange={(e) =>
                      section(index, {
                        singer_member_id: e.target.value || null,
                      })
                    }
                  >
                    <option value="">Unassigned</option>
                    {performer.data?.members.map((m) => (
                      <option value={m.id} key={m.id}>
                        {m.name} · {m.role}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              <label>
                Section text
                <textarea
                  value={s.text}
                  maxLength={12000}
                  onChange={(e) => section(index, { text: e.target.value })}
                />
              </label>
              <Button
                type="button"
                variant="ghost"
                disabled={content.sections.length === 1}
                onClick={() =>
                  setContent((c) => ({
                    ...c,
                    sections: c.sections.filter((_, i) => i !== index),
                  }))
                }
              >
                Remove section
              </Button>
            </fieldset>
          ))}
          <Button
            type="button"
            variant="outline"
            disabled={content.sections.length >= 40}
            onClick={() =>
              setContent((c) => ({
                ...c,
                sections: [
                  ...c.sections,
                  {
                    label: "Charanam",
                    kind: "lyrics",
                    text: "",
                    singer_member_id: null,
                  },
                ],
              }))
            }
          >
            Add section
          </Button>
          {(
            [
              "hook",
              "production_brief",
              "transliteration",
              "translation",
            ] as const
          ).map((key) => (
            <label key={key}>
              {
                {
                  hook: "Hook / chorus",
                  production_brief: "Music-production brief",
                  transliteration: "Transliteration",
                  translation: "Translation",
                }[key]
              }
              <textarea
                value={content[key]}
                maxLength={
                  key === "hook"
                    ? 2000
                    : key === "production_brief"
                      ? 8000
                      : 30000
                }
                onChange={(e) =>
                  setContent((c) => ({ ...c, [key]: e.target.value }))
                }
              />
            </label>
          ))}
          <label>
            Originality / editing provenance
            <input
              name="provenance"
              minLength={5}
              maxLength={2000}
              required
              placeholder="Original text written by me, or describe this revision"
            />
          </label>
          <Button disabled={change.isPending}>Save new lyrics version</Button>
        </form>
      </section>
      <section className="panel direction-panel">
        <h2>Generate or regenerate lyrics</h2>
        <p>
          Uses the configured lyrics provider: OpenAI by default, or Gemini. A
          proposal shows estimated cost; an owner or administrator must approve
          the paid operation. Provider output is always a draft.
        </p>
        <Link to="/providers">Provider configuration</Link>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            run(`/lyrics/${documentId}/generation-requests`, {
              instructions: f.get("instructions"),
              revise_version_id: active?.id || null,
            });
          }}
        >
          <label>
            Generation / revision instructions
            <textarea name="instructions" maxLength={8000} />
          </label>
          <Button disabled={change.isPending}>Propose lyrics generation</Button>
        </form>
        {requests.data?.map((r) => (
          <article className="reference-card" key={r.id}>
            <strong>
              {r.provider.platform} · {r.provider.model} · {r.status}
            </strong>
            <p>
              Reserved estimate: {usd(r.estimate_microusd)}
              {r.actual_microusd !== null &&
                ` · Usage-based cost: ${usd(r.actual_microusd)}`}
            </p>
            {r.error && <p role="status">{r.error}</p>}
            {r.status === "proposed" && (
              <Button
                disabled={change.isPending}
                onClick={() =>
                  run(`/lyrics-generation/${r.id}/approve`, {
                    acknowledge_paid_operation: true,
                  })
                }
              >
                Approve paid generation · {usd(r.estimate_microusd)}
              </Button>
            )}
            {["sent", "needs_reconciliation"].includes(r.status) && (
              <details>
                <summary>Reconcile provider billing (administrator)</summary>
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    const f = new FormData(e.currentTarget);
                    run(`/lyrics-generation/${r.id}/reconcile`, {
                      actual_microusd: Math.round(
                        Number(f.get("actual")) * 1e6,
                      ),
                      evidence: f.get("evidence"),
                    });
                  }}
                >
                  <label>
                    Verified actual charge (USD)
                    <input
                      name="actual"
                      type="number"
                      min="0"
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
                    Record reconciliation
                  </Button>
                </form>
              </details>
            )}
          </article>
        ))}
      </section>
      <section className="panel direction-panel">
        <h2>Workspace generation budget</h2>
        <p>
          Limit {usd(funds.data?.limit_microusd || 0)} · Spent{" "}
          {usd(funds.data?.spent_microusd || 0)} · Reserved{" "}
          {usd(funds.data?.reserved_microusd || 0)}
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            run(
              "/budget",
              {
                limit_microusd: Math.round(
                  Number(new FormData(e.currentTarget).get("limit")) * 1e6,
                ),
              },
              "PUT",
            );
          }}
        >
          <label>
            Workspace limit (USD, administrator)
            <input
              name="limit"
              type="number"
              min="0"
              max="1000000"
              step="0.01"
              required
            />
          </label>
          <Button disabled={change.isPending}>Set budget limit</Button>
        </form>
      </section>
    </>
  );
}


