import { DeleteArtifact } from "../components/DeleteArtifact";
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Link,
  Navigate,
  useNavigate,
  useParams,
  useSearchParams,
} from "react-router-dom";
import { ArrowUpRight, Clapperboard, Plus } from "lucide-react";
import { api, type Page, type Performer } from "../api";
import type { Format, Identity, Look, Production } from "../production-types";
import {
  Button,
  Dialog,
  ErrorNotice,
  PageHeading,
  Pagination,
} from "../components/ui";
function LookFields({ look }: { look: Look }) {
  return (
    <>
      <div className="form-row">
        <label>
          Environment
          <textarea
            name="environment"
            required
            maxLength={2000}
            defaultValue={look.content.environment}
          />
        </label>
        <label>
          Lighting
          <textarea
            name="lighting"
            required
            maxLength={1000}
            defaultValue={look.content.lighting}
          />
        </label>
      </div>
      <label>
        Palette (comma separated)
        <input
          name="palette"
          defaultValue={look.content.palette.join(", ")}
          required
        />
      </label>
      <label>
        Camera language
        <textarea
          name="camera"
          maxLength={1000}
          defaultValue={look.content.camera}
          required
        />
      </label>
      <div className="identity-members">
        {look.content.members.map((m) => (
          <div className="reference-card" key={m.member_id}>
            <h3>{m.name}</h3>
            <small>
              {m.role} · {m.instruments.join(", ")}
            </small>
            <label>
              Costume for {m.name}
              <textarea
                name={`costume-${m.member_id}`}
                required
                maxLength={1000}
                defaultValue={m.costume}
              />
            </label>
            <label>
              Hairstyle
              <input
                name={`hair-${m.member_id}`}
                maxLength={300}
                defaultValue={m.hairstyle}
              />
            </label>
            <label>
              Makeup
              <input
                name={`makeup-${m.member_id}`}
                maxLength={300}
                defaultValue={m.makeup}
              />
            </label>
          </div>
        ))}
      </div>
    </>
  );
}
function readLook(f: FormData, look: Look) {
  return {
    environment: f.get("environment"),
    lighting: f.get("lighting"),
    palette: String(f.get("palette"))
      .split(",")
      .map((v) => v.trim())
      .filter(Boolean),
    camera: f.get("camera"),
    member_looks: look.content.members.map((m) => ({
      member_id: m.member_id,
      costume: f.get(`costume-${m.member_id}`),
      hairstyle: f.get(`hair-${m.member_id}`),
      makeup: f.get(`makeup-${m.member_id}`),
    })),
  };
}
type Observations = {
  look_bible_id: string;
  identity_version_id: string;
  environment: string;
  members: {
    member_id: string;
    role: string;
    instruments: string[];
    costume: string;
    reference_asset_id: string;
    identity_confidence: number | null;
  }[];
};
export function ProductionDetail() {
  const { productionId = "" } = useParams();
  const client = useQueryClient();
  const [selected, setSelected] = useState("");
  const [editing, setEditing] = useState(false);
  const [observation, setObservation] = useState("");
  const [advanced, setAdvanced] = useState(false);
  let observed: Observations | null = null;
  try {
    const value = JSON.parse(observation);
    if (
      value &&
      typeof value.environment === "string" &&
      typeof value.look_bible_id === "string" &&
      Array.isArray(value.members) &&
      value.members.length <= 200 &&
      value.members.every(
        (m: Observations["members"][number]) =>
          m &&
          typeof m.member_id === "string" &&
          typeof m.role === "string" &&
          typeof m.costume === "string" &&
          Array.isArray(m.instruments) &&
          m.instruments.every((v) => typeof v === "string"),
      )
    )
      observed = value;
  } catch {
    /* Advanced imports are validated on submission. */
  }
  const updateObserved = (value: Observations) =>
    setObservation(JSON.stringify(value, null, 2));
  const [localError, setLocalError] = useState<unknown>();
  const [offset, setOffset] = useState(0);
  const p = useQuery({
    queryKey: ["production", productionId],
    queryFn: () => api<Production>(`/productions/${productionId}`),
  });
  const looks = useQuery({
    queryKey: ["looks", productionId, offset],
    queryFn: () =>
      api<Look[]>(`/productions/${productionId}/looks?offset=${offset}`),
  });
  const look = looks.data?.find((l) => l.id === selected) || looks.data?.[0];
  const reports = useQuery({
    queryKey: ["continuity", productionId],
    queryFn: () =>
      api<
        {
          id: string;
          status: string;
          observed: { look_bible_id: string };
          findings: {
            code: string;
            severity: string;
            message: string;
            member_id?: string;
          }[];
        }[]
      >(`/productions/${productionId}/continuity`),
  });
  const change = useMutation({
    mutationFn: ({ path, data }: { path: string; data?: unknown }) =>
      api<Look>(path, {
        method: "POST",
        body: data ? JSON.stringify(data) : undefined,
      }),
    onSuccess: (l) => {
      setSelected(l.id);
      setEditing(false);
      client.invalidateQueries({ queryKey: ["looks", productionId] });
    },
  });
  const check = useMutation({
    mutationFn: (data: unknown) =>
      api(`/productions/${productionId}/continuity`, {
        method: "POST",
        body: JSON.stringify(data),
      }),
    onSuccess: () =>
      client.invalidateQueries({ queryKey: ["continuity", productionId] }),
  });
  if (
    p.data &&
    ["music_video_still", "music_video_motion"].includes(p.data.format_key) &&
    p.data.song_id
  )
    return <Navigate to={"/songs/" + p.data.song_id} replace />;
  return (
    <>
      <Link
        className="button button-outline"
        to={`/productions/${productionId}/direction`}
      >
        Open direction studio
      </Link>{" "}
      <Link
        className="button button-outline"
        to={`/productions/${productionId}/media`}
      >
        Media & generation
      </Link>{" "}
      <Link
        className="button button-outline"
        to={`/productions/${productionId}/editor`}
      >
        Open timeline editor
      </Link>
      <Link
        className="button button-outline"
        to={`/productions/${productionId}/finishing`}
      >
        Finishing & final exports
      </Link>
      <PageHeading
        eyebrow="PRODUCTION PROJECT"
        title={p.data?.title || "Production"}
        description={`${p.data?.performer_name || ""} · ${p.data?.format_key?.replaceAll("_", " ") || ""} · identity ${p.data?.identity_version_id?.slice(0, 8) || ""}`}
        action={
          <Link className="button button-outline" to="/productions">
            All productions
          </Link>
        }
      />
      <DeleteArtifact kind="videos" id={productionId} redirect="/productions" />
      <Link
        className="button button-outline"
        to={`/productions/${productionId}/publishing`}
      >
        YouTube publishing package
      </Link>
      <ErrorNotice
        error={
          p.error || looks.error || change.error || check.error || localError
        }
      />
      {look && (
        <>
          <section className="panel account-panel">
            <div className="toolbar">
              <label>
                Look Bible version
                <select
                  aria-label="Look Bible version"
                  value={look.id}
                  onChange={(e) => {
                    setSelected(e.target.value);
                    setEditing(false);
                  }}
                >
                  {looks.data?.map((l) => (
                    <option key={l.id} value={l.id}>
                      Version {l.version} · {l.status}
                    </option>
                  ))}
                </select>
              </label>
              <div>
                <Button
                  variant="outline"
                  disabled={offset === 0}
                  onClick={() => {
                    setOffset(Math.max(0, offset - 24));
                    setSelected("");
                  }}
                >
                  Newer
                </Button>{" "}
                <Button
                  variant="outline"
                  disabled={(looks.data?.length ?? 0) < 24}
                  onClick={() => {
                    setOffset(offset + 24);
                    setSelected("");
                  }}
                >
                  Older
                </Button>
              </div>
            </div>
            <div className="notice">
              <Clapperboard size={20} />
              <p>
                Identity is locked. Look changes create new versions. This local
                plan does not approve costs, rights, or publication.
              </p>
            </div>
            <div className="look-summary">
              <div>
                <small>STAGE / ENVIRONMENT</small>
                <h3>{look.content.environment}</h3>
              </div>
              <div>
                <small>LIGHTING</small>
                <p>{look.content.lighting}</p>
              </div>
              <div>
                <small>CAMERA LANGUAGE</small>
                <p>{look.content.camera}</p>
              </div>
              <div>
                <small>COLOR PALETTE</small>
                <p>{look.content.palette.join(" · ")}</p>
              </div>
            </div>
            <div className="reference-grid">
              {look.content.members.map((m) => (
                <div className="reference-card" key={m.member_id}>
                  <h3>{m.name}</h3>
                  <p>
                    {m.role} ·{" "}
                    {m.instruments.join(", ") || "No instruments set"}
                  </p>
                  <small>Costume</small>
                  <p>{m.costume}</p>
                  <small>
                    {m.position} · {m.hairstyle}
                  </small>
                  <small className="mono">
                    Identity member {m.member_id.slice(0, 8)} · reference{" "}
                    {m.reference_asset_id.slice(0, 8)}
                  </small>
                </div>
              ))}
            </div>
            {p.data?.instructions && (
              <div className="notice">
                <p>
                  <strong>
                    Additional creative instructions — retained for review
                  </strong>
                  <br />
                  {p.data.instructions}
                  <br />
                  <small>
                    No semantic AI interpretation ran. Apply these details with
                    the look editor.
                  </small>
                </p>
              </div>
            )}
            <p>{look.content.budget.status}</p>
            <div className="form-actions">
              <Button variant="outline" onClick={() => setEditing(!editing)}>
                Edit as a new look version
              </Button>
              <Button
                variant="outline"
                disabled={
                  change.isPending || p.data?.creative_mode === "manual"
                }
                onClick={() =>
                  change.mutate({ path: `/productions/${productionId}/looks` })
                }
              >
                Generate new local proposal
              </Button>
              {look.status === "draft" && (
                <Button
                  disabled={change.isPending}
                  onClick={() =>
                    change.mutate({ path: `/looks/${look.id}/approve` })
                  }
                >
                  Approve Look Bible
                </Button>
              )}
            </div>
            {editing && (
              <form
                key={look.id}
                onSubmit={(e) => {
                  e.preventDefault();
                  change.mutate({
                    path: `/productions/${productionId}/looks`,
                    data: readLook(new FormData(e.currentTarget), look),
                  });
                }}
              >
                <LookFields look={look} />
                <Button disabled={change.isPending}>
                  Save new Look Bible version
                </Button>
              </form>
            )}
          </section>
          <section className="panel account-panel">
            <h2>Continuity review</h2>
            <p>
              Compare observed metadata with an approved Look Bible. Enter
              actual review observations. Visual facial similarity and footage
              analysis are not automated.
            </p>
            <Button
              variant="outline"
              disabled={look.status !== "approved"}
              onClick={() =>
                setObservation(
                  JSON.stringify(
                    {
                      look_bible_id: look.id,
                      identity_version_id: p.data?.identity_version_id,
                      environment: look.content.environment,
                      members: look.content.members.map((m) => ({
                        member_id: m.member_id,
                        role: m.role,
                        instruments: m.instruments,
                        costume: m.costume,
                        reference_asset_id: m.reference_asset_id,
                        identity_confidence: null,
                      })),
                    },
                    null,
                    2,
                  ),
                )
              }
            >
              Load plan as an observation template
            </Button>
            {observed && (
              <>
                <label>
                  Observed stage / environment
                  <textarea
                    rows={2}
                    value={observed.environment}
                    maxLength={2000}
                    onChange={(e) =>
                      updateObserved({
                        ...observed!,
                        environment: e.target.value,
                      })
                    }
                  />
                </label>
                <details className="observation-details">
                  <summary>
                    Performer observations ({observed.members.length})
                  </summary>
                  <div className="identity-members">
                    {observed.members.map((m, index) => (
                      <div className="reference-card" key={m.member_id}>
                        <h3>
                          {look.content.members.find(
                            (v) => v.member_id === m.member_id,
                          )?.name || "Performer"}
                        </h3>
                        <label>
                          Observed costume for{" "}
                          {look.content.members.find(
                            (v) => v.member_id === m.member_id,
                          )?.name || index + 1}
                          <textarea
                            maxLength={1000}
                            value={m.costume}
                            onChange={(e) =>
                              updateObserved({
                                ...observed!,
                                members: observed!.members.map((v, i) =>
                                  i === index
                                    ? { ...v, costume: e.target.value }
                                    : v,
                                ),
                              })
                            }
                          />
                        </label>
                        <label>
                          Observed role
                          <input
                            maxLength={100}
                            value={m.role}
                            onChange={(e) =>
                              updateObserved({
                                ...observed!,
                                members: observed!.members.map((v, i) =>
                                  i === index
                                    ? { ...v, role: e.target.value }
                                    : v,
                                ),
                              })
                            }
                          />
                        </label>
                        <label>
                          Observed instruments
                          <input
                            key={
                              m.member_id +
                              observed.look_bible_id +
                              m.instruments.join(",")
                            }
                            defaultValue={m.instruments.join(", ")}
                            onBlur={(e) =>
                              updateObserved({
                                ...observed!,
                                members: observed!.members.map((v, i) =>
                                  i === index
                                    ? {
                                        ...v,
                                        instruments: e.target.value
                                          .split(",")
                                          .map((v) => v.trim())
                                          .filter(Boolean),
                                      }
                                    : v,
                                ),
                              })
                            }
                          />
                        </label>
                        <label>
                          Reviewer identity confidence (optional)
                          <input
                            type="number"
                            min={0}
                            max={1}
                            step={0.01}
                            key={
                              m.member_id +
                              observed.look_bible_id +
                              String(m.identity_confidence)
                            }
                            defaultValue={m.identity_confidence ?? ""}
                            onBlur={(e) =>
                              updateObserved({
                                ...observed!,
                                members: observed!.members.map((v, i) =>
                                  i === index
                                    ? {
                                        ...v,
                                        identity_confidence:
                                          e.target.value === ""
                                            ? null
                                            : Number(e.target.value),
                                      }
                                    : v,
                                ),
                              })
                            }
                          />
                        </label>
                        <small>
                          Human-supplied observations. Matching text does not
                          verify the actual footage.
                        </small>
                      </div>
                    ))}
                  </div>
                </details>
              </>
            )}
            <Button variant="outline" onClick={() => setAdvanced(!advanced)}>
              {advanced ? "Hide advanced JSON" : "Advanced JSON import"}
            </Button>
            {advanced && (
              <label>
                Observed continuity metadata
                <textarea
                  aria-label="Observed continuity metadata"
                  spellCheck={false}
                  className="mono"
                  rows={12}
                  maxLength={200000}
                  value={observation}
                  onChange={(e) => setObservation(e.target.value)}
                />
              </label>
            )}
            <Button
              disabled={
                look.status !== "approved" || !observation || check.isPending
              }
              onClick={() => {
                try {
                  setLocalError(null);
                  check.mutate(JSON.parse(observation));
                } catch (e) {
                  setLocalError(e);
                }
              }}
            >
              Run continuity comparison
            </Button>
            {reports.data?.map((r) => (
              <article className="continuity-report" key={r.id}>
                <span
                  className={`badge status-${r.status === "failed" ? "failed" : "queued"}`}
                >
                  {r.status.replaceAll("_", " ")}
                </span>
                <small>
                  Checked Look Bible version{" "}
                  {looks.data?.find((l) => l.id === r.observed.look_bible_id)
                    ?.version || "from earlier history"}
                </small>
                {r.findings.map((f, i) => (
                  <div
                    className={
                      f.severity === "error" ? "error" : "review-finding"
                    }
                    key={i}
                  >
                    <strong>{f.code}</strong> · {f.message}
                  </div>
                ))}
              </article>
            ))}
          </section>
        </>
      )}
    </>
  );
}
export default function Productions() {
  const [params] = useSearchParams();
  const [open, setOpen] = useState(false);
  const [entryType, setEntryType] = useState(
    params.get("performer") ? "artist" : "music_video_still",
  );
  const [artist, setArtist] = useState(params.get("performer") || "");
  const [identity, setIdentity] = useState("");
  const [format, setFormat] = useState("studio_session");
  const [mode, setMode] = useState("proposal");
  const [page, setPage] = useState(0);
  const navigate = useNavigate();
  const projects = useQuery({
    queryKey: ["productions", page],
    queryFn: () => api<Page<Production>>(`/productions?offset=${page * 24}`),
  });
  const artists = useQuery({
    queryKey: ["performers", "production-selector"],
    queryFn: () => api<Page<Performer>>("/performers?limit=100"),
  });
  const registry = useQuery({
    queryKey: ["formats"],
    queryFn: () => api<Format[]>("/productions/formats"),
  });
  const identities = useQuery({
    queryKey: ["identities", artist, "production-selector"],
    queryFn: () =>
      api<Identity[]>(`/performers/${artist}/identities?approved_only=true`),
    enabled: !!artist,
  });
  const approved =
    identities.data?.filter((v) => v.status === "approved") || [];
  useEffect(() => {
    setIdentity("");
  }, [artist]);
  const selectedIdentity =
    approved.find((v) => v.id === identity) || approved[0];
  const create = useMutation({
    mutationFn: (data: unknown) =>
      api<Production>("/productions", {
        method: "POST",
        body: JSON.stringify(data),
      }),
    onSuccess: (p) => navigate(`/productions/${p.id}`),
  });
  const spec = registry.data?.find((f) => f.key === format);
  return (
    <>
      <PageHeading
        eyebrow="PRODUCTION PROJECTS"
        title="Your music. Your production."
        description="Choose a production type first. Artist identities are optional for scene-only music videos."
        action={
          <Button onClick={() => setOpen(true)}>
            <Plus size={16} />
            New production
          </Button>
        }
      />
      <ErrorNotice error={projects.error || registry.error} />
      <div className="artist-grid">
        {projects.data?.items.map((p) => (
          <Link
            to={`/productions/${p.id}`}
            className="panel production-card"
            key={p.id}
          >
            <Clapperboard size={24} />
            <span className="eyebrow">{p.format_key.replaceAll("_", " ")}</span>
            <h2>{p.title}</h2>
            <small className="mono">
              {p.identity_version_id
                ? "Locked identity " + p.identity_version_id.slice(0, 8)
                : "Standalone production · no artist required"}
            </small>
            <span className="text-link">
              {p.song_id ? "Open song production" : "Open Look Bible"}
              <ArrowUpRight size={15} />
            </span>
          </Link>
        ))}
      </div>
      {!projects.isPending && !projects.data?.items.length && (
        <section className="panel empty">
          <Clapperboard size={35} />
          <h2>Choose a type to start your production.</h2>
          <p>
            Still-image and narrative music videos do not require an artist.
            Performance formats use approved identities.
          </p>
          <Button variant="outline" onClick={() => setOpen(true)}>
            Choose production type
          </Button>
        </section>
      )}
      <Pagination
        page={page}
        total={projects.data?.total || 0}
        onChange={setPage}
      />
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title="New production"
        description="Local creative planning. No paid generation or publishing."
      >
        <label>
          Production type
          <select
            aria-label="Production type"
            value={entryType}
            onChange={(e) => setEntryType(e.target.value)}
          >
            <option value="music_video_still">
              Music video — Still images (no artist required)
            </option>
            <option value="music_video_motion">
              Music video — Motion · Cinematic (artist optional)
            </option>
            <option value="artist">Artist / band performance or concert</option>
          </select>
        </label>
        {entryType !== "artist" && (
          <>
            <p>
              Start from selected song context, style, subject and image
              options. No artist or identity reference is required.
            </p>
            <Button onClick={() => navigate("/create-song?type=" + entryType)}>
              Continue with selected type
            </Button>
          </>
        )}
        {entryType === "artist" && (
          <form
            className="artist-form"
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              const manual =
                mode === "manual"
                  ? {
                      environment: f.get("environment"),
                      lighting: f.get("lighting"),
                      palette: String(f.get("palette"))
                        .split(",")
                        .map((v) => v.trim())
                        .filter(Boolean),
                      camera: f.get("camera"),
                      member_looks: selectedIdentity?.members.map((m) => ({
                        member_id: m.member_id,
                        costume: f.get(`costume-${m.member_id}`),
                      })),
                    }
                  : undefined;
              create.mutate({
                title: f.get("title"),
                performer_id: artist,
                identity_version_id: selectedIdentity?.id,
                format_key: format,
                creative_mode: mode,
                instructions: f.get("instructions"),
                manual_look: manual,
              });
            }}
          >
            <label>
              Production title
              <input name="title" required maxLength={160} />
            </label>
            <label>
              Performer
              <select
                aria-label="Production performer"
                value={artist}
                onChange={(e) => setArtist(e.target.value)}
                required
              >
                <option value="">Select an artist</option>
                {artists.data?.items.map((a) => (
                  <option key={a.id} value={a.id}>
                    {a.name}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Approved identity
              <select
                aria-label="Approved identity"
                value={selectedIdentity?.id || ""}
                onChange={(e) => setIdentity(e.target.value)}
                required
              >
                <option value="">Select an approved version</option>
                {approved.map((v) => (
                  <option key={v.id} value={v.id}>
                    Version {v.version} · {v.members.length} members
                  </option>
                ))}
              </select>
            </label>
            {artist && !approved.length && (
              <p>
                Approve an identity for this artist before creating a
                production.{" "}
                <Link to={`/performers/${artist}`}>Open identities</Link>
              </p>
            )}
            <label>
              Production format
              <select
                aria-label="Production format"
                value={format}
                onChange={(e) => setFormat(e.target.value)}
              >
                {registry.data?.map((f) => (
                  <option key={f.key} value={f.key}>
                    {f.name}
                  </option>
                ))}
              </select>
            </label>
            {spec && (
              <div className="format-preview">
                <p>{spec.environment}</p>
                <small>
                  {spec.costume}
                  <br />
                  {spec.camera}
                </small>
              </div>
            )}
            <label>
              Creative control
              <select
                aria-label="Creative control"
                value={mode}
                onChange={(e) => setMode(e.target.value)}
              >
                <option value="proposal">
                  Local proposal requiring approval
                </option>
                <option value="automatic">Automatic local direction</option>
                <option value="manual">Manual selection</option>
              </select>
            </label>
            {mode === "manual" && (
              <>
                <label>
                  Environment
                  <textarea name="environment" required maxLength={2000} />
                </label>
                <label>
                  Lighting
                  <textarea name="lighting" required maxLength={1000} />
                </label>
                <label>
                  Palette (comma separated)
                  <input name="palette" required />
                </label>
                <label>
                  Camera language
                  <textarea name="camera" required maxLength={1000} />
                </label>
                {selectedIdentity?.members.map((m) => (
                  <label key={m.member_id}>
                    Costume for {m.name}
                    <input
                      name={`costume-${m.member_id}`}
                      maxLength={1000}
                      required
                    />
                  </label>
                ))}
              </>
            )}
            <label>
              Additional Creative Instructions
              <textarea name="instructions" maxLength={8000} rows={3} />
              <small>
                Preserved for review. Custom text requires review and manual
                application; it is not silently interpreted by AI.
              </small>
            </label>
            <ErrorNotice error={create.error} />
            <Button disabled={!selectedIdentity || create.isPending}>
              {create.isPending
                ? "Creating…"
                : "Create production & Look Bible"}
            </Button>
          </form>
        )}
      </Dialog>
    </>
  );
}
