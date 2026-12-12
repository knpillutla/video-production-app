import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, type Page, type Performer } from "../api";
import { Button, ErrorNotice, PageHeading } from "../components/ui";
type Preset = { id: string; name: string; category: string; content: string };
type Version = { id: string; version: number; content: string };
export default function Prompts() {
  const [content, setContent] = useState("");
  const [name, setName] = useState("");
  const [artist, setArtist] = useState("");
  const [offset, setOffset] = useState(0);
  const client = useQueryClient();
  const presets = useQuery({
    queryKey: ["presets", offset],
    queryFn: () => api<Preset[]>(`/prompt-presets?offset=${offset}`),
  });
  const artists = useQuery({
    queryKey: ["performers", "prompt-selector"],
    queryFn: () => api<Page<Performer>>("/performers?limit=100"),
  });
  const history = useQuery({
    queryKey: ["instruction-history", artist],
    queryFn: () =>
      api<Version[]>(`/performers/${artist}/creative-instructions`),
    enabled: !!artist,
  });
  const save = useMutation({
    mutationFn: (draft: boolean) =>
      api(
        draft
          ? "/prompt-presets"
          : `/performers/${artist}/creative-instructions`,
        {
          method: "POST",
          body: JSON.stringify(
            draft
              ? { name: name || "Creative draft", category: "artist", content }
              : { content },
          ),
        },
      ),
    onSuccess: () => client.invalidateQueries(),
  });
  const preview = useMutation({
    mutationFn: () =>
      api<{
        layers: { priority: number; source: string; text: string }[];
        conflicts: string[];
        interpretation: string;
      }>("/creative-instructions/preview", {
        method: "POST",
        body: JSON.stringify({ content }),
      }),
  });
  return (
    <>
      <PageHeading
        eyebrow="CREATIVE INSTRUCTIONS"
        title="Make the direction your own."
        description="Optional multilingual instructions, reusable drafts, and append-only artist prompt history."
      />
      <div className="dashboard-columns">
        <section className="panel account-panel">
          <label>
            Additional Creative Instructions
            <textarea
              maxLength={8000}
              rows={9}
              value={content}
              onChange={(e) => setContent(e.target.value)}
              placeholder="Describe your creative direction in any language…"
            />
          </label>
          <small>
            {content.length} / 8000 characters. Empty uses automatic direction.
            This release saves direction; it does not generate media.
          </small>
          <label>
            Draft / preset name
            <input
              maxLength={160}
              value={name}
              onChange={(e) => setName(e.target.value)}
            />
          </label>
          <div className="form-actions">
            <Button variant="outline" onClick={() => setContent("")}>
              Clear
            </Button>
            <Button variant="outline" onClick={() => preview.mutate()}>
              Preview instructions
            </Button>
            <Button disabled={save.isPending} onClick={() => save.mutate(true)}>
              Save draft / preset
            </Button>
          </div>
          <label>
            Artist for version history
            <select value={artist} onChange={(e) => setArtist(e.target.value)}>
              <option value="">Select an artist</option>
              {artists.data?.items.map((a) => (
                <option key={a.id} value={a.id}>
                  {a.name}
                </option>
              ))}
            </select>
          </label>
          <Button
            disabled={!artist || save.isPending}
            onClick={() => save.mutate(false)}
          >
            Save artist instruction version
          </Button>
          <ErrorNotice error={save.error || preview.error} />
          {save.isSuccess && (
            <div role="status" className="success">
              Instructions saved to this workspace.
            </div>
          )}
          {preview.data && (
            <div className="instruction-preview">
              <p>{preview.data.interpretation}</p>
              {preview.data.conflicts.map((c) => (
                <div className="error" key={c}>
                  {c}
                </div>
              ))}
              {preview.data.layers.map((l) => (
                <div className="health-row" key={l.priority}>
                  <strong>
                    {l.priority}. {l.source}
                  </strong>
                  <p>{l.text || "Automatic direction"}</p>
                </div>
              ))}
            </div>
          )}
        </section>
        <section className="panel account-panel">
          <h2>Workspace drafts & presets</h2>
          {presets.data?.map((p) => (
            <button
              className="preset-card"
              key={p.id}
              onClick={() => {
                setContent(p.content);
                setName(p.name);
              }}
            >
              <strong>{p.name}</strong>
              <small>{p.content.slice(0, 130) || "Automatic direction"}</small>
            </button>
          ))}
          {!presets.data?.length && <p>No saved presets yet.</p>}
          <div className="form-actions">
            <Button
              variant="outline"
              disabled={offset === 0}
              onClick={() => setOffset(Math.max(0, offset - 24))}
            >
              Previous
            </Button>
            <Button
              variant="outline"
              disabled={(presets.data?.length ?? 0) < 24}
              onClick={() => setOffset(offset + 24)}
            >
              Next
            </Button>
          </div>
          <h3>Artist instruction history</h3>
          {history.data?.map((v) => (
            <button
              className="preset-card"
              key={v.id}
              onClick={() => setContent(v.content)}
            >
              <strong>Version {v.version}</strong>
              <small>{v.content.slice(0, 200) || "Automatic direction"}</small>
            </button>
          ))}
        </section>
      </div>
    </>
  );
}
