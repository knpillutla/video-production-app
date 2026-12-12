import { useEffect, useRef, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, useStudio, type Page, type Job } from "../api";
import { Button, ErrorNotice, PageHeading, Pagination } from "../components/ui";
import { downloadFile } from "./Lyrics";
import { mediaUrl } from "./Media";
import TimelinePlayer from "./TimelinePlayer";
import {
  emptyRecipe,
  newEntry,
  entryDuration,
  type Recipe,
  type Entry,
  type Edit,
  type MediaClip,
  type Track,
} from "../studio-media-types";
import type { Production } from "../production-types";
type EditComparison = {
  added: string[];
  removed: string[];
  changed: string[];
  settings_changed: boolean;
};
type Comment = { id: string; seconds: number; text: string; resolved: boolean };
export default function Editor() {
  const { productionId = "" } = useParams();
  const cache = useQueryClient();
  const [recipe, setRecipe] = useState<Recipe>(emptyRecipe);
  const [past, setPast] = useState<Recipe[]>([]);
  const [future, setFuture] = useState<Recipe[]>([]);
  const [selected, setSelected] = useState("");
  const [editId, setEditId] = useState("");
  const [bank, setBank] = useState<Record<string, MediaClip>>({});
  const [time, setTime] = useState(0);
  const [playing, setPlaying] = useState(false);
  const [context, setContext] = useState<AudioContext | null>(null);
  const [scale, setScale] = useState(8);
  const [offset, setOffset] = useState(0);
  const [mediaOffset, setMediaOffset] = useState(0);
  const [search, setSearch] = useState("");
  const [error, setError] = useState<unknown>();
  const [previewId, setPreviewId] = useState("");
  const [comparison, setComparison] = useState<EditComparison>();
  const drag = useRef<{ id: string; x: number; start: number } | null>(null);
  const [dragTime, setDragTime] = useState<number | null>(null);
  const production = useQuery({
    queryKey: ["production", productionId],
    queryFn: () => api<Production>(`/productions/${productionId}`),
  });
  const history = useQuery({
    queryKey: ["edits", productionId, offset],
    queryFn: () =>
      api<Edit[]>(`/productions/${productionId}/edits?offset=${offset}`),
  });
  const selectedEdit = editId || history.data?.[0]?.id || "";
  const edit = useQuery({
    queryKey: ["edit", selectedEdit],
    queryFn: () => api<Edit>(`/edits/${selectedEdit}`),
    enabled: !!selectedEdit,
  });
  const library = useQuery({
    queryKey: ["editor-media", productionId, mediaOffset, search],
    queryFn: () =>
      api<Page<MediaClip>>(
        `/productions/${productionId}/media?offset=${mediaOffset}&q=${encodeURIComponent(search)}`,
      ),
    refetchInterval: 5000,
  });
  const directions = useQuery({
    queryKey: ["editor-directions", productionId],
    queryFn: () =>
      api<{ id: string; version: number; status: string }[]>(
        `/productions/${productionId}/direction`,
      ),
  });
  const comments = useQuery({
    queryKey: ["edit-comments", selectedEdit],
    queryFn: () => api<Comment[]>(`/edits/${selectedEdit}/comments`),
    enabled: !!selectedEdit,
    refetchInterval: 5000,
  });
  const preview = useQuery({
    queryKey: ["edit-preview-job", previewId],
    queryFn: () => api<Job>(`/jobs/${previewId}`),
    enabled: !!previewId,
    refetchInterval: (q) =>
      ["succeeded", "failed"].includes(q.state.data?.status || "")
        ? false
        : 2000,
  });
  useEffect(() => {
    if (edit.data) {
      setRecipe(structuredClone(edit.data.content));
      setBank((b) => ({ ...b, ...edit.data!.media }));
      setPast([]);
      setFuture([]);
      setSelected("");
      setComparison(undefined);
      setPlaying(false);
      setTime(0);
    }
  }, [edit.data?.id]);
  useEffect(() => {
    if (library.data)
      setBank((b) => ({
        ...b,
        ...Object.fromEntries(library.data!.items.map((c) => [c.id, c])),
      }));
  }, [library.data]);
  useEffect(
    () => () => {
      context?.close().catch(() => {});
    },
    [context],
  );
  const dirty = JSON.stringify(recipe) !== JSON.stringify(edit.data?.content);
  const chosen = recipe.entries.find((e) => e.id === selected);
  const apply = (next: Recipe) => {
    setPast((p) => [...p, structuredClone(recipe)].slice(-30));
    setFuture([]);
    setRecipe(next);
  };
  const undo = () => {
    if (!past.length) return;
    setFuture((v) => [structuredClone(recipe), ...v].slice(0, 30));
    setRecipe(past[past.length - 1]);
    setPast((p) => p.slice(0, -1));
    setPlaying(false);
  };
  const redo = () => {
    if (!future.length) return;
    setPast((p) => [...p, structuredClone(recipe)].slice(-30));
    setRecipe(future[0]);
    setFuture((v) => v.slice(1));
    setPlaying(false);
  };
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api<{ id?: string; job_id?: string }>(path, {
        method: "POST",
        ...(body === undefined ? {} : { body: JSON.stringify(body) }),
      }),
    onSuccess: (r, vars) => {
      cache.invalidateQueries({ queryKey: ["edits", productionId] });
      cache.invalidateQueries({ queryKey: ["edit-comments", selectedEdit] });
      cache.invalidateQueries({ queryKey: ["edit", selectedEdit] });
      if (r.id && vars.path.includes("/productions/")) {
        setEditId(r.id);
        cache.invalidateQueries({ queryKey: ["edit", r.id] });
      }
      if (r.job_id) setPreviewId(r.job_id);
    },
  });
  const updateEntry = (next: Entry) =>
    apply({
      ...recipe,
      entries: recipe.entries.map((e) => (e.id === next.id ? next : e)),
    });
  const addMedia = (clip: MediaClip) => {
    let track = recipe.tracks.find(
      (t) => t.kind === (clip.kind === "audio" ? "audio" : "video"),
    );
    const tracks = [...recipe.tracks];
    if (!track) {
      track = {
        id: crypto.randomUUID(),
        name: clip.kind === "audio" ? "Audio" : "Picture",
        kind: clip.kind === "audio" ? "audio" : "video",
        muted: false,
      };
      tracks.push(track);
    }
    const duration = Math.min(
      clip.kind === "image" ? 5 : clip.details.report!.duration_seconds,
      recipe.duration_seconds - time,
    );
    if (duration <= 0) return;
    const entry = newEntry(track.id, clip.id, time, duration);
    if (clip.kind === "video") entry.gain_db = -60;
    apply({ ...recipe, tracks, entries: [...recipe.entries, entry] });
    setSelected(entry.id);
  };
  const addText = (kind: "text" | "subtitle") => {
    let track = recipe.tracks.find((t) => t.kind === kind);
    const tracks = [...recipe.tracks];
    if (!track) {
      track = {
        id: crypto.randomUUID(),
        name: kind === "text" ? "Titles" : "Subtitles",
        kind,
        muted: false,
      };
      tracks.push(track);
    }
    const entry = newEntry(
      track.id,
      null,
      Math.min(
        time,
        Math.max(
          0,
          recipe.duration_seconds - Math.min(1, recipe.duration_seconds),
        ),
      ),
      Math.min(
        5,
        recipe.duration_seconds -
          Math.min(
            time,
            Math.max(
              0,
              recipe.duration_seconds - Math.min(1, recipe.duration_seconds),
            ),
          ),
      ),
    );
    entry.text = kind === "text" ? "Your title" : "Subtitle text";
    if (kind === "subtitle") {
      entry.y = 0.8;
      entry.height = 0.18;
      entry.font_size = 36;
    }
    apply({ ...recipe, tracks, entries: [...recipe.entries, entry] });
    setSelected(entry.id);
  };
  const play = async () => {
    try {
      if (!playing) {
        let audio = context;
        if (!audio) {
          audio = new AudioContext();
          setContext(audio);
        }
        await audio.resume();
        if (time >= recipe.duration_seconds) setTime(0);
      }
      setPlaying((v) => !v);
    } catch (e) {
      setError(e);
    }
  };
  const nudge = (frames: number) => {
    if (chosen)
      updateEntry({
        ...chosen,
        start: Math.max(
          0,
          Math.min(
            recipe.duration_seconds - entryDuration(chosen),
            chosen.start + frames / recipe.fps,
          ),
        ),
      });
  };
  const loaded = !!edit.data;
  return (
    <>
      <PageHeading
        eyebrow="NONDESTRUCTIVE TIMELINE"
        title={production.data?.title || "Timeline editor"}
        description="Edit proxies on multiple tracks. Save versions, review timecodes and preserve every original."
      />
      <div className="direction-actions">
        <Link to={`/productions/${productionId}`}>← Production</Link>
        <Link
          className="button button-outline"
          to={`/productions/${productionId}/media`}
        >
          Media library & generation
        </Link>
        <Button
          disabled={change.isPending}
          onClick={() =>
            change.mutate({
              path: `/productions/${productionId}/edits`,
              body: { recipe },
            })
          }
        >
          Save new edit version
        </Button>
        <span role="status">
          {dirty
            ? "Unsaved changes"
            : `Saved · v${edit.data?.version || 1} · ${edit.data?.status || "draft"}`}
        </span>
      </div>
      <Link
        className="button button-outline"
        to={`/productions/${productionId}/finishing`}
      >
        Finishing & final exports
      </Link>
      <ErrorNotice
        error={
          production.error ||
          history.error ||
          edit.error ||
          library.error ||
          comments.error ||
          preview.error ||
          change.error ||
          error
        }
      />
      <section className="panel direction-panel">
        <div className="form-row">
          <label>
            Edit version
            <select
              aria-label="Edit version"
              value={selectedEdit}
              onChange={(e) => {
                setEditId(e.target.value);
                setPlaying(false);
              }}
            >
              <option value="">Unsaved edit</option>
              {history.data?.map((e) => (
                <option value={e.id} key={e.id}>
                  Edit v{e.version} · {e.status}
                </option>
              ))}
            </select>
          </label>
          <label>
            Compare against
            <select
              key={selectedEdit}
              defaultValue=""
              onChange={async (e) => {
                try {
                  if (e.target.value && selectedEdit)
                    setComparison(
                      await api<EditComparison>(
                        `/edits/${selectedEdit}/compare/${e.target.value}`,
                      ),
                    );
                } catch (e) {
                  setError(e);
                }
              }}
            >
              <option value="">Select saved version</option>
              {history.data?.map((e) => (
                <option value={e.id} key={e.id}>
                  Edit v{e.version}
                </option>
              ))}
            </select>
          </label>
        </div>
        <div className="direction-actions">
          <Button
            variant="ghost"
            disabled={!offset}
            onClick={() => setOffset((v) => Math.max(0, v - 24))}
          >
            Newer edits
          </Button>
          <Button
            variant="ghost"
            disabled={(history.data?.length || 0) < 24}
            onClick={() => setOffset((v) => v + 24)}
          >
            Older edits
          </Button>
          <Button
            variant="outline"
            disabled={
              !loaded ||
              dirty ||
              change.isPending ||
              edit.data?.status === "approved"
            }
            onClick={() =>
              change.mutate({ path: `/edits/${selectedEdit}/approve` })
            }
          >
            Approve edit version
          </Button>
          <Button
            variant="outline"
            disabled={!loaded || dirty}
            onClick={() =>
              downloadFile(
                `/edits/${selectedEdit}/export`,
                `edit-v${edit.data?.version}.json`,
              ).catch(setError)
            }
          >
            Export edit recipe
          </Button>
        </div>
        {comparison !== undefined && (
          <div className="edit-diff" role="status">
            <strong>Version comparison</strong>
            <p>
              {(comparison as EditComparison).added.length} added clips ·{" "}
              {(comparison as EditComparison).removed.length} removed clips ·{" "}
              {(comparison as EditComparison).changed.length} changed clips
            </p>
            <p>
              {(comparison as EditComparison).settings_changed
                ? "Timeline settings, tracks or markers differ."
                : "Timeline settings match."}
            </p>
          </div>
        )}
        <details>
          <summary>Timeline settings & approved direction</summary>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              const duration = Number(f.get("duration"));
              if (
                recipe.entries.some(
                  (e) => e.start + entryDuration(e) > duration,
                )
              ) {
                setError(
                  new Error(
                    "Trim or move clips before shortening the timeline",
                  ),
                );
                return;
              }
              apply({
                ...recipe,
                duration_seconds: duration,
                fps: Number(f.get("fps")) as Recipe["fps"],
                aspect: String(f.get("aspect")) as Recipe["aspect"],
                target_resolution: String(
                  f.get("resolution"),
                ) as Recipe["target_resolution"],
                notes: String(f.get("notes")),
              });
            }}
            key={
              recipe.duration_seconds + "-" + recipe.fps + "-" + recipe.aspect
            }
          >
            <div className="form-row">
              <label>
                Timeline duration (seconds)
                <input
                  name="duration"
                  type="number"
                  min="0.1"
                  max="28800"
                  step="0.001"
                  defaultValue={recipe.duration_seconds}
                  required
                />
              </label>
              <label>
                Timeline frame rate
                <select name="fps" defaultValue={recipe.fps}>
                  {[24, 25, 30].map((f) => (
                    <option value={f} key={f}>
                      {f} fps
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Canvas aspect
                <select name="aspect" defaultValue={recipe.aspect}>
                  <option>16:9</option>
                  <option>9:16</option>
                </select>
              </label>
              <label>
                Planned final resolution
                <select
                  name="resolution"
                  defaultValue={recipe.target_resolution}
                >
                  <option value="1080p">1080p</option>
                  <option value="2160p">2160p UHD</option>
                </select>
              </label>
            </div>
            <label>
              Edit notes
              <textarea
                name="notes"
                maxLength={8000}
                defaultValue={recipe.notes}
              />
            </label>
            <Button>Apply timeline settings</Button>
          </form>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              change.mutate({
                path: `/productions/${productionId}/edits/from-direction`,
                body: {
                  direction_id: new FormData(e.currentTarget).get("direction"),
                },
              });
            }}
          >
            <label>
              Seed from approved direction
              <select name="direction" required>
                <option value="">Choose approved direction</option>
                {directions.data
                  ?.filter((d) => d.status === "approved")
                  .map((d) => (
                    <option key={d.id} value={d.id}>
                      Direction v{d.version}
                    </option>
                  ))}
              </select>
            </label>
            <Button disabled={change.isPending}>
              Create edit from direction
            </Button>
          </form>
          <p>
            Only approved shot media and linked approved audio are placed
            automatically. Missing or short takes remain gaps for manual
            editing.
          </p>
        </details>
      </section>
      <section className="panel direction-panel">
        <TimelinePlayer
          recipe={recipe}
          bank={bank}
          time={time}
          setTime={setTime}
          playing={playing}
          setPlaying={setPlaying}
          context={context}
        />
        <div className="direction-actions">
          <Button onClick={play}>
            {playing ? "Pause timeline" : "Play timeline"}
          </Button>
          <Button
            variant="outline"
            onClick={() => {
              setPlaying(false);
              setTime(0);
            }}
          >
            Go to start
          </Button>
          <span className="mono">
            {time.toFixed(3)} / {recipe.duration_seconds.toFixed(3)} s · frame{" "}
            {Math.round(time * recipe.fps)}
          </span>
          <Button variant="ghost" disabled={!past.length} onClick={undo}>
            Undo
          </Button>
          <Button variant="ghost" disabled={!future.length} onClick={redo}>
            Redo
          </Button>
        </div>
        <label>
          Timeline playhead
          <input
            type="range"
            min="0"
            max={recipe.duration_seconds}
            step={1 / recipe.fps}
            value={time}
            onChange={(e) => {
              setPlaying(false);
              setTime(Number(e.target.value));
            }}
          />
        </label>
        <div className="direction-actions">
          <Button variant="outline" onClick={() => addText("text")}>
            Add title
          </Button>
          <Button variant="outline" onClick={() => addText("subtitle")}>
            Add subtitle
          </Button>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              if (recipe.tracks.length >= 20) {
                setError(new Error("At most twenty tracks are supported"));
                return;
              }
              apply({
                ...recipe,
                tracks: [
                  ...recipe.tracks,
                  {
                    id: crypto.randomUUID(),
                    name: String(f.get("name")),
                    kind: String(f.get("kind")) as Track["kind"],
                    muted: false,
                  },
                ],
              });
            }}
          >
            <label>
              New track name
              <input name="name" required maxLength={100} />
            </label>
            <label>
              New track type
              <select name="kind">
                {["video", "audio", "overlay", "text", "subtitle"].map((t) => (
                  <option key={t}>{t}</option>
                ))}
              </select>
            </label>
            <Button variant="outline">Add track</Button>
          </form>
          <label>
            Timeline zoom
            <input
              type="range"
              min="0.2"
              max="40"
              step="0.2"
              value={scale}
              onChange={(e) => setScale(Number(e.target.value))}
            />
          </label>
        </div>
        <div className="timeline-scroller">
          <div
            className="timeline-canvas"
            style={{ width: Math.max(600, recipe.duration_seconds * scale) }}
          >
            <div className="timeline-ruler">
              {Array.from(
                {
                  length: Math.min(
                    100,
                    Math.ceil(
                      recipe.duration_seconds /
                        Math.max(1, Math.ceil(recipe.duration_seconds / 50)),
                    ),
                  ),
                },
                (_, i) => {
                  const t =
                    i * Math.max(1, Math.ceil(recipe.duration_seconds / 50));
                  return (
                    <span key={i} style={{ left: t * scale }}>
                      {t}s
                    </span>
                  );
                },
              )}
              {recipe.markers.map((m, i) => (
                <button
                  key={i}
                  title={m.kind + ": " + m.label}
                  className="timeline-marker"
                  style={{ left: m.seconds * scale }}
                  onClick={() => {
                    setTime(m.seconds);
                    setPlaying(false);
                  }}
                >
                  ◆
                </button>
              ))}
            </div>
            <div className="timeline-playhead" style={{ left: time * scale }} />
            {recipe.tracks.map((track) => (
              <div
                className={"timeline-track track-" + track.kind}
                key={track.id}
                onClick={(e) => {
                  if (e.target === e.currentTarget) {
                    setPlaying(false);
                    setTime(
                      Math.min(
                        recipe.duration_seconds,
                        Math.max(
                          0,
                          (e.clientX -
                            e.currentTarget.getBoundingClientRect().left) /
                            scale,
                        ),
                      ),
                    );
                  }
                }}
              >
                <span className="track-name">
                  {track.name} · {track.kind}
                  <Button
                    variant="ghost"
                    onClick={() =>
                      apply({
                        ...recipe,
                        tracks: recipe.tracks.map((t) =>
                          t.id === track.id ? { ...t, muted: !t.muted } : t,
                        ),
                      })
                    }
                  >
                    {track.muted ? "Enable" : "Mute / hide"}
                  </Button>
                </span>
                {recipe.entries
                  .filter((e) => e.track_id === track.id)
                  .map((entry) => (
                    <button
                      className={
                        "timeline-block" +
                        (selected === entry.id ? " selected" : "")
                      }
                      key={entry.id}
                      aria-label={`Timeline clip ${entry.text || bank[entry.clip_id || ""]?.details.filename || "media"}`}
                      style={{
                        left:
                          (drag.current?.id === entry.id && dragTime !== null
                            ? dragTime
                            : entry.start) * scale,
                        width: Math.max(18, entryDuration(entry) * scale),
                      }}
                      onClick={(e) => {
                        e.stopPropagation();
                        setSelected(entry.id);
                      }}
                      onPointerDown={(e) => {
                        if (e.button !== 0) return;
                        e.currentTarget.setPointerCapture(e.pointerId);
                        drag.current = {
                          id: entry.id,
                          x: e.clientX,
                          start: entry.start,
                        };
                        setSelected(entry.id);
                        setPlaying(false);
                      }}
                      onPointerMove={(e) => {
                        if (drag.current?.id !== entry.id) return;
                        setDragTime(
                          Math.max(
                            0,
                            Math.min(
                              recipe.duration_seconds - entryDuration(entry),
                              drag.current.start +
                                (e.clientX - drag.current.x) / scale,
                            ),
                          ),
                        );
                      }}
                      onPointerUp={() => {
                        if (
                          drag.current?.id === entry.id &&
                          dragTime !== null &&
                          Math.abs(dragTime - entry.start) > 0.001
                        )
                          updateEntry({
                            ...entry,
                            start:
                              Math.round(dragTime * recipe.fps) / recipe.fps,
                          });
                        drag.current = null;
                        setDragTime(null);
                      }}
                      onPointerCancel={() => {
                        drag.current = null;
                        setDragTime(null);
                      }}
                    >
                      <strong>
                        {entry.text ||
                          bank[entry.clip_id || ""]?.details.filename ||
                          "Source"}
                      </strong>
                      <small>
                        {entry.start.toFixed(2)}s ·{" "}
                        {entryDuration(entry).toFixed(2)}s
                        {entry.transition !== "cut"
                          ? ` · ${entry.transition}`
                          : ""}
                      </small>
                    </button>
                  ))}
              </div>
            ))}
          </div>
        </div>
        <p>
          Drag a clip to move it. Select it to trim, replace its source, correct
          sync or adjust its look and gain. Undo/redo applies to this unsaved
          editing session; saved versions preserve review history.
        </p>
      </section>
      {chosen && (
        <section className="panel direction-panel">
          <h2>Clip inspector</h2>
          <div className="direction-actions">
            <Button variant="outline" onClick={() => nudge(-1)}>
              Move one frame left
            </Button>
            <Button variant="outline" onClick={() => nudge(1)}>
              Move one frame right
            </Button>
            <Button
              variant="ghost"
              onClick={() => {
                apply({
                  ...recipe,
                  entries: recipe.entries.filter((e) => e.id !== chosen.id),
                });
                setSelected("");
              }}
            >
              Remove timeline clip
            </Button>
          </div>
          <form
            key={JSON.stringify(chosen)}
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              const next = { ...chosen };
              for (const key of [
                "start",
                "source_in",
                "source_out",
                "speed",
                "gain_db",
                "opacity",
                "x",
                "y",
                "width",
                "height",
                "brightness",
                "contrast",
                "saturation",
                "transition_seconds",
                "font_size",
              ] as const)
                (next as unknown as Record<string, unknown>)[key] = Number(
                  f.get(key),
                );
              next.track_id = String(f.get("track"));
              next.clip_id = String(f.get("source") || "") || null;
              next.text = String(f.get("text") || "");
              next.color = String(f.get("color"));
              next.transition = String(
                f.get("transition"),
              ) as Entry["transition"];
              if (
                next.source_out <= next.source_in ||
                next.start + entryDuration(next) >
                  recipe.duration_seconds + 0.001
              ) {
                setError(
                  new Error("Clip trims and start must fit the timeline"),
                );
                return;
              }
              updateEntry(next);
            }}
          >
            <div className="form-row">
              <label>
                Clip track
                <select name="track" defaultValue={chosen.track_id}>
                  {recipe.tracks.map((t) => (
                    <option key={t.id} value={t.id}>
                      {t.name} · {t.kind}
                    </option>
                  ))}
                </select>
              </label>
              <label>
                Replace source / camera
                <select name="source" defaultValue={chosen.clip_id || ""}>
                  <option value="">Text or subtitle</option>
                  {Object.values(bank)
                    .filter((c) => ["draft", "approved"].includes(c.status))
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.details.camera_label || c.details.filename} ·{" "}
                        {c.status}
                      </option>
                    ))}
                </select>
              </label>
              {(
                [
                  {
                    key: "start",
                    label: "Timeline start (seconds)",
                    min: 0,
                    max: 28800,
                  },
                  {
                    key: "source_in",
                    label: "Source in / manual sync (seconds)",
                    min: 0,
                    max: 28800,
                  },
                  {
                    key: "source_out",
                    label: "Source out (seconds)",
                    min: 0.001,
                    max: 28800,
                  },
                  { key: "speed", label: "Playback speed", min: 0.25, max: 4 },
                  {
                    key: "gain_db",
                    label: "Audio gain (dB)",
                    min: -60,
                    max: 12,
                  },
                  { key: "opacity", label: "Opacity", min: 0, max: 1 },
                  { key: "x", label: "Overlay X", min: 0, max: 1 },
                  { key: "y", label: "Overlay Y", min: 0, max: 1 },
                  { key: "width", label: "Overlay width", min: 0.01, max: 1 },
                  { key: "height", label: "Overlay height", min: 0.01, max: 1 },
                  { key: "brightness", label: "Brightness", min: -1, max: 1 },
                  { key: "contrast", label: "Contrast", min: 0, max: 2 },
                  { key: "saturation", label: "Saturation", min: 0, max: 3 },
                  {
                    key: "transition_seconds",
                    label: "Transition duration (seconds)",
                    min: 0,
                    max: 5,
                  },
                  {
                    key: "font_size",
                    label: "Title font size",
                    min: 12,
                    max: 160,
                  },
                ] as const
              ).map((field) => (
                <label key={field.key}>
                  {field.label}
                  <input
                    name={field.key}
                    type="number"
                    min={field.min}
                    max={field.max}
                    step={field.key === "font_size" ? 1 : 0.001}
                    defaultValue={chosen[field.key]}
                    required
                  />
                </label>
              ))}
              <label>
                Transition
                <select name="transition" defaultValue={chosen.transition}>
                  <option>cut</option>
                  <option>fade</option>
                  <option>dissolve</option>
                </select>
              </label>
              <label>
                Text color
                <input name="color" type="color" defaultValue={chosen.color} />
              </label>
            </div>
            <label>
              Title / subtitle text
              <textarea
                name="text"
                maxLength={4000}
                defaultValue={chosen.text}
              />
            </label>
            <Button>Apply clip changes</Button>
          </form>
        </section>
      )}
      <section className="panel direction-panel">
        <h2>Source bin</h2>
        <label>
          Find source media
          <input
            value={search}
            onChange={(e) => {
              setSearch(e.target.value);
              setMediaOffset(0);
            }}
          />
        </label>
        <div className="source-bin">
          {library.data?.items
            .filter(
              (c) =>
                ["draft", "approved"].includes(c.status) && c.proxy_asset_id,
            )
            .map((c) => (
              <article className="source-card" key={c.id}>
                {c.poster_asset_id && <img src={mediaUrl(c.id, true)} alt="" />}
                <strong>{c.details.camera_label || c.details.filename}</strong>
                <small>
                  {c.kind} · {c.origin} · {c.status}
                </small>
                {!!c.details.report?.waveform?.length && (
                  <svg
                    className="source-waveform"
                    viewBox="0 0 512 40"
                    preserveAspectRatio="none"
                    role="img"
                    aria-label={`Audio waveform for ${c.details.filename}`}
                  >
                    <path
                      d={c.details.report.waveform
                        .map(
                          (value, i) =>
                            `M${(i * 512) / c.details.report!.waveform.length},${20 - Math.min(1, Math.abs(value)) * 19}v${Math.min(1, Math.abs(value)) * 38}`,
                        )
                        .join(" ")}
                      stroke="#687e39"
                    />
                  </svg>
                )}
                <Button variant="outline" onClick={() => addMedia(c)}>
                  Add {c.details.filename} to timeline
                </Button>
              </article>
            ))}
        </div>
        {library.data && (
          <Pagination
            page={mediaOffset / 24}
            total={library.data.total}
            onChange={(p) => setMediaOffset(p * 24)}
          />
        )}
      </section>
      <section className="panel direction-panel">
        <h2>Scene, song & chapter markers</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            apply({
              ...recipe,
              markers: [
                ...recipe.markers,
                {
                  seconds: Number(f.get("seconds")),
                  kind: String(
                    f.get("kind"),
                  ) as Recipe["markers"][number]["kind"],
                  label: String(f.get("label")),
                },
              ],
            });
          }}
        >
          <div className="form-row">
            <label>
              Marker time (seconds)
              <input
                name="seconds"
                type="number"
                min="0"
                max={recipe.duration_seconds}
                step="0.001"
                defaultValue="0"
                required
              />
            </label>
            <label>
              Marker kind
              <select name="kind">
                <option>scene</option>
                <option>song</option>
                <option>chapter</option>
              </select>
            </label>
            <label>
              Marker label
              <input name="label" maxLength={200} required />
            </label>
          </div>
          <Button variant="outline">Add timeline marker</Button>
        </form>
        {recipe.markers.map((m, i) => (
          <div className="direction-actions" key={i}>
            <Button
              variant="ghost"
              onClick={() => {
                setTime(m.seconds);
                setPlaying(false);
              }}
            >
              {m.seconds.toFixed(3)}s · {m.kind} · {m.label}
            </Button>
            <Button
              variant="ghost"
              onClick={() =>
                apply({
                  ...recipe,
                  markers: recipe.markers.filter((_, j) => j !== i),
                })
              }
            >
              Remove marker
            </Button>
          </div>
        ))}
      </section>
      <section className="panel direction-panel">
        <h2>Timecoded review comments</h2>
        {!loaded || dirty ? (
          <p>Save your edit before adding comments to a specific version.</p>
        ) : (
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              change.mutate({
                path: `/edits/${selectedEdit}/comments`,
                body: {
                  seconds: Number(f.get("time")),
                  text: f.get("comment"),
                },
              });
            }}
          >
            <label>
              Comment time (seconds)
              <input
                name="time"
                type="number"
                min="0"
                max={recipe.duration_seconds}
                step="0.001"
                defaultValue={time.toFixed(3)}
                required
              />
            </label>
            <label>
              Review comment
              <textarea name="comment" maxLength={4000} required />
            </label>
            <Button disabled={change.isPending}>Add timecoded comment</Button>
          </form>
        )}
        {comments.data?.map((c) => (
          <article className="reference-card" key={c.id}>
            <Button
              variant="ghost"
              onClick={() => {
                setTime(c.seconds);
                setPlaying(false);
              }}
            >
              {c.seconds.toFixed(3)}s
            </Button>
            <p>{c.text}</p>
            <Button
              variant="outline"
              disabled={c.resolved || change.isPending}
              onClick={() =>
                change.mutate({ path: `/edit-comments/${c.id}/resolve` })
              }
            >
              {c.resolved ? "Resolved" : "Resolve comment"}
            </Button>
          </article>
        ))}
      </section>
      <section className="panel direction-panel">
        <h2>Background review proxy</h2>
        <p>
          Render a low-resolution review segment, including the edit’s audio
          mix, titles, subtitles, overlays, transitions and color adjustments.
          Originals are unchanged. This is not a final 4K export.
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            change.mutate({
              path: `/edits/${selectedEdit}/preview`,
              body: {
                start_seconds: Number(f.get("start")),
                duration_seconds: Number(f.get("duration")),
              },
            });
          }}
        >
          <div className="form-row">
            <label>
              Review segment start
              <input
                name="start"
                type="number"
                min="0"
                max={recipe.duration_seconds}
                step="0.001"
                defaultValue="0"
                required
              />
            </label>
            <label>
              Review segment duration
              <input
                name="duration"
                type="number"
                min="0.1"
                max="120"
                step="0.001"
                defaultValue={Math.min(30, recipe.duration_seconds)}
                required
              />
            </label>
          </div>
          <Button disabled={!loaded || dirty || change.isPending}>
            Queue review preview
          </Button>
        </form>
        {preview.data && (
          <p role="status">
            Review proxy: {preview.data.status}
            {preview.data.error ? ` · ${preview.data.error}` : ""}
          </p>
        )}
        {preview.data?.status === "succeeded" && (
          <video
            controls
            preload="metadata"
            className="review-video"
            src={`/api/v1/edit-previews/${previewId}/play?workspace_id=${encodeURIComponent(useStudio.getState().workspace)}`}
            aria-label="Rendered review proxy"
          />
        )}
      </section>
    </>
  );
}
