import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api";
import { Button, ErrorNotice, PageHeading } from "../components/ui";
import type { Look, Production } from "../production-types";

type Point = { x: number; y: number };
type Camera = Point & {
  id: string;
  name: string;
  purpose: string;
  lens_mm: number;
};
type Stage = {
  width_m: number;
  depth_m: number;
  geometry: string;
  environment: string;
  positions: (Point & { member_id: string; microphone: string })[];
  cameras: Camera[];
  lighting: (Point & { name: string; purpose: string })[];
  audience: (Point & { name: string; purpose: string })[];
  led_backdrop: string;
  reference_asset_ids: string[];
};
type Item = {
  song_version_id?: string;
  audio_analysis_id?: string;
  title: string;
  kind: string;
  duration_seconds: number;
  story: string;
  singer_member_ids: string[];
  guests: { name: string; role: string; permission_evidence: string }[];
  audio_provenance: string;
};
type Shot = {
  number: number;
  start: number;
  end: number;
  setlist_index: number;
  camera_id: string;
  scene: string;
  framing: string;
  movement: string;
  description: string;
  transition: string;
  member_ids: string[];
  instrument: string;
};
type Plan = {
  coverage: string;
  mood: string;
  budget_usd: number;
  stage: Stage;
  setlist: Item[];
  shots: Shot[];
  notes: string;
  duration_seconds?: number;
  chapters?: { start: number; title: string; kind: string }[];
  timing_status?: string;
};
type Revision = {
  id: string;
  version: number;
  status: string;
  look_bible_id: string;
  content: Plan;
};
type Profile = {
  id: string;
  name: string;
  version: number;
  status: string;
  content: Stage;
};
const editable = (p: Plan): Plan => ({
  coverage: p.coverage,
  mood: p.mood,
  budget_usd: p.budget_usd,
  stage: p.stage,
  setlist: p.setlist,
  shots: p.shots,
  notes: p.notes,
});
function download(name: string, value: unknown) {
  const url = URL.createObjectURL(
    new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }),
  );
  const a = document.createElement("a");
  a.href = url;
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
function StageMap({
  stage,
  names,
}: {
  stage: Stage;
  names: Record<string, string>;
}) {
  const sx = (x: number) => 50 + (x / stage.width_m) * 90,
    sy = (y: number) => 50 - (y / stage.depth_m) * 80;
  return (
    <svg
      className="stage-map"
      viewBox="0 0 100 100"
      role="img"
      aria-label="Stage layout showing performers, cameras, lighting and audience"
    >
      <rect
        x="4"
        y="6"
        width="92"
        height="88"
        rx={stage.geometry === "round" ? 35 : 3}
        fill="#162532"
        stroke="#6f8f99"
      />
      <text x="50" y="12" textAnchor="middle" fill="#c8d9e0" fontSize="3">
        BACKDROP · {stage.width_m} × {stage.depth_m} m
      </text>
      {stage.lighting.map((p, i) => (
        <text key={"l" + i} x={sx(p.x)} y={sy(p.y)} fill="#f5c95d" fontSize="3">
          ☀ {p.name}
        </text>
      ))}
      {stage.audience.map((p, i) => (
        <text key={"a" + i} x={sx(p.x)} y={sy(p.y)} fill="#9ba7bd" fontSize="3">
          {p.name}
        </text>
      ))}
      {stage.positions.map((p) => (
        <g key={p.member_id}>
          <circle cx={sx(p.x)} cy={sy(p.y)} r="2" fill="#dfb68b" />
          <text
            x={sx(p.x)}
            y={sy(p.y) + 5}
            textAnchor="middle"
            fontSize="3"
            fill="white"
          >
            {names[p.member_id] || p.member_id.slice(0, 8)}
          </text>
        </g>
      ))}
      {stage.cameras.map((p) => (
        <g key={p.id}>
          <rect
            x={sx(p.x) - 2}
            y={sy(p.y) - 2}
            width="4"
            height="3"
            fill="#75bfb0"
          />
          <text
            x={sx(p.x)}
            y={sy(p.y) + 5}
            textAnchor="middle"
            fontSize="3"
            fill="#75bfb0"
          >
            {p.id}
          </text>
        </g>
      ))}
    </svg>
  );
}
function ShotEditor({
  shot,
  plan,
  names,
  onSave,
  busy,
}: {
  shot: Shot;
  plan: Plan;
  names: Record<string, string>;
  onSave: (shot: Shot) => void;
  busy: boolean;
}) {
  return (
    <details>
      <summary>Edit shot {shot.number}</summary>
      <form
        onSubmit={(e) => {
          e.preventDefault();
          const f = new FormData(e.currentTarget);
          onSave({
            ...shot,
            description: String(f.get("description")),
            camera_id: String(f.get("camera")),
            framing: String(f.get("framing")),
            movement: String(f.get("movement")),
            transition: String(f.get("transition")),
            member_ids: f.getAll("members").map(String),
          });
        }}
      >
        <label>
          Shot brief
          <textarea
            name="description"
            defaultValue={shot.description}
            maxLength={2000}
            required
          />
        </label>
        <label>
          Camera
          <select name="camera" defaultValue={shot.camera_id}>
            {plan.stage.cameras.map((c) => (
              <option key={c.id} value={c.id}>
                {c.name}
              </option>
            ))}
          </select>
        </label>
        <label>
          Framing
          <input
            name="framing"
            defaultValue={shot.framing}
            maxLength={200}
            required
          />
        </label>
        <label>
          Movement
          <input
            name="movement"
            defaultValue={shot.movement}
            maxLength={300}
            required
          />
        </label>
        <label>
          Transition
          <input
            name="transition"
            defaultValue={shot.transition}
            maxLength={100}
            required
          />
        </label>
        <label>
          Performer / singer assignments
          <select name="members" multiple defaultValue={shot.member_ids}>
            {plan.stage.positions.map((m) => (
              <option key={m.member_id} value={m.member_id}>
                {names[m.member_id] || m.member_id.slice(0, 8)}
              </option>
            ))}
          </select>
        </label>
        <Button disabled={busy}>Save shot as new version</Button>
      </form>
    </details>
  );
}
function StageFields({
  value,
  onChange,
  names,
}: {
  value: string;
  onChange: (v: string) => void;
  names: Record<string, string>;
}) {
  let stage: Stage;
  try {
    stage = JSON.parse(value);
    if (
      !stage ||
      !Array.isArray(stage.positions) ||
      !Array.isArray(stage.cameras) ||
      !Array.isArray(stage.lighting) ||
      !Array.isArray(stage.audience)
    )
      return null;
  } catch {
    return null;
  }
  const update = (next: Stage) => onChange(JSON.stringify(next, null, 2));
  return (
    <div>
      <div className="form-row">
        <label>
          Stage width (metres)
          <input
            type="number"
            min="2"
            max="100"
            step="0.1"
            value={stage.width_m}
            onChange={(e) =>
              update({ ...stage, width_m: Number(e.target.value) })
            }
          />
        </label>
        <label>
          Stage depth (metres)
          <input
            type="number"
            min="2"
            max="100"
            step="0.1"
            value={stage.depth_m}
            onChange={(e) =>
              update({ ...stage, depth_m: Number(e.target.value) })
            }
          />
        </label>
        <label>
          Stage geometry
          <select
            value={stage.geometry}
            onChange={(e) => update({ ...stage, geometry: e.target.value })}
          >
            {["rectangle", "thrust", "round"].map((g) => (
              <option key={g}>{g}</option>
            ))}
          </select>
        </label>
      </div>
      <label>
        LED backdrop
        <input
          value={stage.led_backdrop}
          maxLength={1000}
          onChange={(e) => update({ ...stage, led_backdrop: e.target.value })}
        />
      </label>
      <h3>Performer positions</h3>
      {stage.positions.map((position, index) => (
        <div className="form-row" key={position.member_id}>
          <label>
            {names[position.member_id] || "Performer"} · X (m)
            <input
              type="number"
              step="0.1"
              value={position.x}
              onChange={(e) =>
                update({
                  ...stage,
                  positions: stage.positions.map((v, i) =>
                    i === index ? { ...v, x: Number(e.target.value) } : v,
                  ),
                })
              }
            />
          </label>
          <label>
            Y (m)
            <input
              type="number"
              step="0.1"
              value={position.y}
              onChange={(e) =>
                update({
                  ...stage,
                  positions: stage.positions.map((v, i) =>
                    i === index ? { ...v, y: Number(e.target.value) } : v,
                  ),
                })
              }
            />
          </label>
          <label>
            Microphone
            <input
              value={position.microphone}
              maxLength={160}
              onChange={(e) =>
                update({
                  ...stage,
                  positions: stage.positions.map((v, i) =>
                    i === index ? { ...v, microphone: e.target.value } : v,
                  ),
                })
              }
            />
          </label>
        </div>
      ))}
      <h3>Camera positions</h3>
      {stage.cameras.map((camera, index) => (
        <div className="form-row" key={camera.id}>
          <label>
            {camera.id} · X (m)
            <input
              type="number"
              step="0.1"
              value={camera.x}
              onChange={(e) =>
                update({
                  ...stage,
                  cameras: stage.cameras.map((v, i) =>
                    i === index ? { ...v, x: Number(e.target.value) } : v,
                  ),
                })
              }
            />
          </label>
          <label>
            Y (m)
            <input
              type="number"
              step="0.1"
              value={camera.y}
              onChange={(e) =>
                update({
                  ...stage,
                  cameras: stage.cameras.map((v, i) =>
                    i === index ? { ...v, y: Number(e.target.value) } : v,
                  ),
                })
              }
            />
          </label>
          <label>
            Lens (mm)
            <input
              type="number"
              min="10"
              max="400"
              value={camera.lens_mm}
              onChange={(e) =>
                update({
                  ...stage,
                  cameras: stage.cameras.map((v, i) =>
                    i === index ? { ...v, lens_mm: Number(e.target.value) } : v,
                  ),
                })
              }
            />
          </label>
        </div>
      ))}
      <StageMap stage={stage} names={names} />
    </div>
  );
}
export default function Direction() {
  const { productionId = "" } = useParams();
  const cache = useQueryClient();
  const [selected, setSelected] = useState("");
  const [offset, setOffset] = useState(0);
  const [lookId, setLookId] = useState("");
  const [items, setItems] = useState<Item[]>([
    {
      title: "Opening song",
      kind: "song",
      duration_seconds: 180,
      story: "",
      singer_member_ids: [],
      guests: [],
      audio_provenance: "manual_timing_unverified",
    },
  ]);
  const [editor, setEditor] = useState("");
  const [stageEditor, setStageEditor] = useState("");
  const [localError, setLocalError] = useState<unknown>();
  const production = useQuery({
    queryKey: ["production", productionId],
    queryFn: () => api<Production>(`/productions/${productionId}`),
  });
  const looks = useQuery({
    queryKey: ["looks-direction", productionId],
    queryFn: () => api<Look[]>(`/productions/${productionId}/looks`),
  });
  const revisions = useQuery({
    queryKey: ["direction", productionId, offset],
    queryFn: () =>
      api<Revision[]>(
        `/productions/${productionId}/direction?offset=${offset}`,
      ),
  });
  const attachedAudio = useQuery({
    queryKey: ["production-audio", productionId],
    queryFn: () =>
      api<{
        version: { id: string };
        song: { title: string };
        analysis: { id: string; report: { duration_seconds: number } };
      } | null>(`/productions/${productionId}/audio`),
  });
  const profiles = useQuery({
    queryKey: ["stages"],
    queryFn: () => api<Profile[]>("/stages"),
  });
  const active =
    revisions.data?.find((r) => r.id === selected) || revisions.data?.[0];
  const approvedLooks =
    looks.data?.filter((l) => l.status === "approved") || [];
  const actualLook = lookId || approvedLooks[0]?.id || "";
  const names = Object.fromEntries(
    (
      looks.data?.find((l) => l.id === active?.look_bible_id)?.content
        .members || []
    ).map((m) => [m.member_id, m.name]),
  );
  useEffect(() => {
    if (active) {
      setEditor(JSON.stringify(editable(active.content), null, 2));
      setStageEditor(JSON.stringify(active.content.stage, null, 2));
    }
  }, [active]);
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api<Revision>(path, {
        method: "POST",
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      }),
    onSuccess: (r) => {
      setSelected(r.id);
      cache.invalidateQueries({ queryKey: ["direction", productionId] });
      cache.invalidateQueries({ queryKey: ["stages"] });
    },
  });
  const run = (path: string, body?: unknown) => {
    setLocalError(undefined);
    change.mutate({ path, body });
  };
  return (
    <>
      <PageHeading
        eyebrow="PHASE 4 · PRODUCTION DIRECTION"
        title={production.data?.title || "Direction studio"}
        description="Plan the show, lock continuity and review every shot."
      />
      <Link to={`/productions/${productionId}`}>← Production & Look Bible</Link>
      <div className="notice">
        <p>
          Local rule-based planning. Unlinked timing is provisional; attached
          approved masters use a pinned analysis revision. Storyboard cards are
          shot briefs; media generation comes in Phase 5. Approval here does not
          authorize spending, rights or publishing.
        </p>
      </div>
      <ErrorNotice
        error={
          production.error ||
          looks.error ||
          revisions.error ||
          profiles.error ||
          change.error ||
          localError
        }
      />
      <section className="panel direction-panel">
        <h2>Concert setlist & director</h2>
        {attachedAudio.data?.analysis && (
          <Button
            variant="outline"
            onClick={() => {
              const a = attachedAudio.data!;
              setItems([
                {
                  title: a.song.title,
                  kind: "song",
                  duration_seconds: a.analysis.report.duration_seconds,
                  story: "",
                  singer_member_ids: [],
                  guests: [],
                  audio_provenance: "approved_audio",
                  song_version_id: a.version.id,
                  audio_analysis_id: a.analysis.id,
                },
              ]);
            }}
          >
            Use attached approved master
          </Button>
        )}
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            run(`/productions/${productionId}/direction/generate`, {
              look_bible_id: actualLook,
              coverage: f.get("coverage"),
              mood: f.get("mood"),
              budget_usd: Number(f.get("budget")),
              camera_count: Number(f.get("cameras")),
              stage_profile_id: f.get("profile") || null,
              setlist: items,
              notes: f.get("notes"),
            });
          }}
        >
          <div className="form-row">
            <label>
              Approved Look Bible
              <select
                value={actualLook}
                onChange={(e) => setLookId(e.target.value)}
                required
              >
                <option value="">Approve a Look Bible first</option>
                {approvedLooks.map((l) => (
                  <option key={l.id} value={l.id}>
                    Version {l.version}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Coverage
              <select name="coverage" defaultValue="cinematic">
                <option value="quick">Quick · ~12 shots</option>
                <option value="cinematic">Cinematic · ~30 shots</option>
                <option value="extended">Extended · ~60 shots</option>
                <option value="full">Full · ~100 shots</option>
              </select>
            </label>
            <label>
              Cameras
              <input
                name="cameras"
                type="number"
                min="1"
                max="12"
                defaultValue="3"
                required
              />
            </label>
          </div>
          <div className="form-row">
            <label>
              Mood
              <input
                name="mood"
                defaultValue="Expressive and intimate"
                maxLength={500}
                required
              />
            </label>
            <label>
              Planning budget (USD)
              <input
                name="budget"
                type="number"
                min="0"
                max="10000000"
                step="0.01"
                defaultValue="0"
                required
              />
            </label>
            <label>
              Reusable stage
              <select name="profile">
                <option value="">Design from Look Bible</option>
                {profiles.data
                  ?.filter((p) => p.status === "approved")
                  .map((p) => (
                    <option value={p.id} key={p.id}>
                      {p.name} · v{p.version}
                    </option>
                  ))}
              </select>
            </label>
          </div>
          <ol className="setlist-editor">
            {items.map((item, index) => (
              <li key={index}>
                <div className="form-row">
                  <label>
                    Item {index + 1} title
                    <input
                      value={item.title}
                      required
                      maxLength={160}
                      onChange={(e) =>
                        setItems((v) =>
                          v.map((s, i) =>
                            i === index ? { ...s, title: e.target.value } : s,
                          ),
                        )
                      }
                    />
                  </label>
                  <label>
                    Type
                    <select
                      value={item.kind}
                      onChange={(e) =>
                        setItems((v) =>
                          v.map((s, i) =>
                            i === index ? { ...s, kind: e.target.value } : s,
                          ),
                        )
                      }
                    >
                      {[
                        "song",
                        "introduction",
                        "interlude",
                        "solo",
                        "applause",
                        "audience",
                        "encore",
                        "credits",
                      ].map((k) => (
                        <option key={k}>{k}</option>
                      ))}
                    </select>
                  </label>
                  <label>
                    Duration (seconds)
                    <input
                      type="number"
                      value={item.duration_seconds}
                      min="0.1"
                      max="3600"
                      step="0.1"
                      required
                      onChange={(e) =>
                        setItems((v) =>
                          v.map((s, i) =>
                            i === index
                              ? {
                                  ...s,
                                  duration_seconds: Number(e.target.value),
                                }
                              : s,
                          ),
                        )
                      }
                    />
                  </label>
                </div>
                <label>
                  Story / emotional brief
                  <textarea
                    value={item.story}
                    maxLength={4000}
                    onChange={(e) =>
                      setItems((v) =>
                        v.map((s, i) =>
                          i === index ? { ...s, story: e.target.value } : s,
                        ),
                      )
                    }
                  />
                </label>
                <div className="direction-actions">
                  <Button
                    type="button"
                    variant="outline"
                    disabled={index === 0}
                    onClick={() =>
                      setItems((v) => {
                        const a = [...v];
                        [a[index - 1], a[index]] = [a[index], a[index - 1]];
                        return a;
                      })
                    }
                  >
                    Move up
                  </Button>
                  <Button
                    type="button"
                    variant="ghost"
                    disabled={items.length === 1}
                    onClick={() =>
                      setItems((v) => v.filter((_, i) => i !== index))
                    }
                  >
                    Remove
                  </Button>
                </div>
              </li>
            ))}
          </ol>
          <Button
            type="button"
            variant="outline"
            disabled={items.length >= 100}
            onClick={() =>
              setItems((v) => [
                ...v,
                {
                  title: "Next song",
                  kind: "song",
                  duration_seconds: 180,
                  story: "",
                  singer_member_ids: [],
                  guests: [],
                  audio_provenance: "manual_timing_unverified",
                },
              ])
            }
          >
            Add setlist item
          </Button>
          <label>
            Director instructions
            <textarea name="notes" maxLength={8000} />
          </label>
          <Button disabled={change.isPending || !actualLook}>
            Generate direction plan
          </Button>
        </form>
      </section>
      {active && (
        <>
          <section className="panel direction-panel">
            <div className="direction-actions">
              <h2>
                Storyboard · v{active.version} · {active.status}
              </h2>
              <Button
                disabled={change.isPending || active.status === "approved"}
                onClick={() => run(`/direction/${active.id}/approve`)}
              >
                Approve direction
              </Button>
              <Button
                variant="outline"
                onClick={async () => {
                  try {
                    download(
                      `direction-v${active.version}.json`,
                      await api(`/direction/${active.id}/export`),
                    );
                  } catch (e) {
                    setLocalError(e);
                  }
                }}
              >
                Export plan
              </Button>
            </div>
            <label>
              Version history
              <select
                value={active.id}
                onChange={(e) => setSelected(e.target.value)}
              >
                {revisions.data?.map((r) => (
                  <option key={r.id} value={r.id}>
                    Version {r.version} · {r.status}
                  </option>
                ))}
              </select>
            </label>
            <div className="direction-actions">
              <Button
                variant="ghost"
                disabled={!offset}
                onClick={() => {
                  setOffset((v) => Math.max(0, v - 24));
                  setSelected("");
                }}
              >
                Newer versions
              </Button>
              <Button
                variant="ghost"
                disabled={(revisions.data?.length || 0) < 24}
                onClick={() => {
                  setOffset((v) => v + 24);
                  setSelected("");
                }}
              >
                Older versions
              </Button>
            </div>
            <p>{active.content.timing_status}</p>
            <div className="chapter-list">
              {active.content.chapters?.map((c, i) => (
                <span className="badge" key={i}>
                  {c.start.toFixed(1)}s · {c.title}
                </span>
              ))}
            </div>
            <div className="storyboard">
              {active.content.shots.map((s) => (
                <article className="shot-card" key={s.number}>
                  <div className="shot-frame">
                    <span>{s.scene}</span>
                    <strong>{s.framing}</strong>
                    <small>
                      {s.camera_id} · {s.movement}
                    </small>
                  </div>
                  <h3>
                    #{s.number} · {s.start.toFixed(1)}–{s.end.toFixed(1)}s
                  </h3>
                  <p>{s.description}</p>
                  <small>
                    {s.member_ids
                      .map((id) => names[id] || id.slice(0, 8))
                      .join(", ")}
                    {s.instrument && ` · ${s.instrument}`} · {s.transition}
                  </small>
                  {active.status === "approved" && (
                    <Link
                      to={`/productions/${productionId}/media?direction=${active.id}&shot=${s.number}`}
                    >
                      Generate this shot
                    </Link>
                  )}
                  <ShotEditor
                    key={active.id + "-" + s.number}
                    shot={s}
                    plan={active.content}
                    names={names}
                    busy={change.isPending}
                    onSave={(shot) =>
                      run(`/productions/${productionId}/direction`, {
                        look_bible_id: active.look_bible_id,
                        plan: {
                          ...editable(active.content),
                          shots: active.content.shots.map((v) =>
                            v.number === shot.number ? shot : v,
                          ),
                        },
                      })
                    }
                  />
                </article>
              ))}
            </div>
          </section>
          <section className="panel direction-panel">
            <h2>Stage designer & camera plot</h2>
            <StageMap stage={active.content.stage} names={names} />
            <p>
              {active.content.stage.environment} ·{" "}
              {active.content.stage.led_backdrop}
            </p>
            <div className="table-wrap">
              <table>
                <thead>
                  <tr>
                    <th>Camera</th>
                    <th>Coverage</th>
                    <th>Lens</th>
                    <th>Position (m)</th>
                  </tr>
                </thead>
                <tbody>
                  {active.content.stage.cameras.map((c) => (
                    <tr key={c.id}>
                      <td>{c.id}</td>
                      <td>{c.purpose}</td>
                      <td>{c.lens_mm} mm</td>
                      <td>
                        {c.x}, {c.y}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <details>
              <summary>
                Edit stage geometry, positions, lights, microphones and cameras
              </summary>
              <p>
                Coordinates are metres from stage centre. Saving creates a new
                draft direction version and preserves all previous versions.
              </p>
              <StageFields
                value={stageEditor}
                onChange={setStageEditor}
                names={names}
              />
              <label>
                Stage configuration
                <textarea
                  className="json-editor"
                  value={stageEditor}
                  onChange={(e) => setStageEditor(e.target.value)}
                />
              </label>
              <Button
                disabled={change.isPending}
                onClick={() => {
                  try {
                    run(`/productions/${productionId}/direction`, {
                      look_bible_id: active.look_bible_id,
                      plan: {
                        ...editable(active.content),
                        stage: JSON.parse(stageEditor),
                      },
                    });
                  } catch (e) {
                    setLocalError(e);
                  }
                }}
              >
                Save stage as new direction version
              </Button>
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  try {
                    const f = new FormData(e.currentTarget);
                    run("/stages", {
                      name: f.get("name"),
                      stage: JSON.parse(stageEditor),
                    });
                  } catch (e) {
                    setLocalError(e);
                  }
                }}
              >
                <label>
                  Reusable stage name
                  <input name="name" required maxLength={160} />
                </label>
                <Button variant="outline" disabled={change.isPending}>
                  Save reusable stage profile
                </Button>
              </form>
            </details>
            <h3>Reusable profiles</h3>
            {profiles.data?.map((p) => (
              <div className="direction-actions" key={p.id}>
                <span>
                  {p.name} · v{p.version} · {p.status}
                </span>
                <Button
                  variant="outline"
                  disabled={change.isPending || p.status === "approved"}
                  onClick={() => run(`/stages/${p.id}/approve`)}
                >
                  Approve stage
                </Button>
              </div>
            ))}
          </section>
          <section className="panel direction-panel">
            <h2>Manual direction overrides</h2>
            <p>
              Edit shots, singer assignments, guest permission evidence, setlist
              order or stage details. Shots must cover the setlist without gaps
              or overlaps. Save creates a new draft, including when revising an
              approved plan.
            </p>
            <details>
              <summary>Edit complete direction plan</summary>
              <label>
                Direction configuration
                <textarea
                  className="json-editor"
                  value={editor}
                  onChange={(e) => setEditor(e.target.value)}
                />
              </label>
              <Button
                disabled={change.isPending}
                onClick={() => {
                  try {
                    run(`/productions/${productionId}/direction`, {
                      look_bible_id: active.look_bible_id,
                      plan: JSON.parse(editor),
                    });
                  } catch (e) {
                    setLocalError(e);
                  }
                }}
              >
                Save new direction version
              </Button>
            </details>
          </section>
        </>
      )}
      {!active && !revisions.isLoading && (
        <div className="empty">
          Approve a Look Bible, build your setlist and generate the first
          direction plan.
        </div>
      )}
    </>
  );
}
