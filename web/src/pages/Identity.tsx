import { DeleteArtifact } from '../components/DeleteArtifact';
import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useParams } from "react-router-dom";
import { Check, ImagePlus, LockKeyhole, Plus } from "lucide-react";
import { api, useStudio, type Performer } from "../api";
import { IdentityImages } from "../components/IdentityImages";
import { ArtistLora } from "../components/ArtistLora";
import type { Identity } from "../production-types";
import { Button, ErrorNotice, PageHeading } from "../components/ui";
import {
  GENDER_OPTIONS,
  InstrumentPicker,
  PERFORMANCE_MODE_OPTIONS,
} from "../components/InstrumentPicker";
function ReferencePreview({ id }: { id: string }) {
  const [url, setUrl] = useState("");
  const [failed, setFailed] = useState(false);
  const workspace = useStudio((s) => s.workspace);
  useEffect(() => {
    const controller = new AbortController();
    let local = "";
    fetch(`/api/v1/references/${id}/preview`, {
      headers: { "X-Workspace-ID": workspace },
      signal: controller.signal,
    })
      .then((r) => {
        if (!r.ok) throw new Error("Preview unavailable");
        return r.blob();
      })
      .then((b) => {
        local = URL.createObjectURL(b);
        setUrl(local);
      })
      .catch((e) => {
        if (e.name !== "AbortError") setFailed(true);
      });
    return () => {
      controller.abort();
      if (local) URL.revokeObjectURL(local);
    };
  }, [id, workspace]);
  return url ? (
    <img
      className="identity-preview"
      src={url}
      alt="Character reference"
    />
  ) : (
    <span className="muted">
      {failed ? "Preview unavailable" : "Loading reference…"}
    </span>
  );
}
function MemberEditor({
  member,
  performer,
  locked,
  onSaved,
}: {
  member: Performer["members"][number];
  performer: string;
  locked: boolean;
  onSaved: () => void;
}) {
  const [gender, setGender] = useState(member.gender || "unspecified");
  const [age, setAge] = useState<number>(
    member.age || (member.gender === "female" ? 25 : member.gender === "male" ? 27 : 26),
  );
  const [performanceMode, setPerformanceMode] = useState(
    member.performance_mode || "vocal",
  );
  const [instruments, setInstruments] = useState<string[]>(
    member.instruments || [],
  );
  const save = useMutation({
    mutationFn: (data: unknown) =>
      api(`/performers/${performer}/members/${member.id}`, {
        method: "PATCH",
        body: JSON.stringify(data),
      }),
    onSuccess: onSaved,
  });
  return (
    <form
      className="member-editor"
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        save.mutate({
          name: f.get("name"),
          role: f.get("role"),
          gender,
          age,
          performance_mode: performanceMode,
          instruments: performanceMode === "instrumental" || performanceMode === "both" ? instruments : [],
        });
      }}
    >
      <label>
        Member name
        <input
          name="name"
          defaultValue={member.name}
          required
          maxLength={160}
          disabled={locked}
        />
      </label>
      <label>
        Role
        <input
          name="role"
          defaultValue={member.role}
          required
          maxLength={100}
          disabled={locked}
        />
      </label>
      <label>
        Gender
        <select
          name="gender"
          value={gender}
          onChange={(e) => {
            const next = e.target.value;
            setGender(next);
            if (next === "female") setAge(25);
            else if (next === "male") setAge(27);
          }}
          disabled={locked}
        >
          {GENDER_OPTIONS.map((g) => (
            <option key={g.value} value={g.value}>
              {g.label}
            </option>
          ))}
        </select>
      </label>
      <label>
        Age
        <input
          name="age"
          type="number"
          min={18}
          max={90}
          value={age}
          onChange={(e) => setAge(Number(e.target.value) || 25)}
          disabled={locked}
        />
      </label>
      <label>
        Performance mode
        <select
          name="performance_mode"
          value={performanceMode}
          onChange={(e) => setPerformanceMode(e.target.value)}
          disabled={locked}
        >
          {PERFORMANCE_MODE_OPTIONS.map((m) => (
            <option key={m.value} value={m.value}>
              {m.label}
            </option>
          ))}
        </select>
      </label>
      {(performanceMode === "instrumental" || performanceMode === "both" || instruments.length > 0) && (
        <InstrumentPicker
          value={instruments}
          onChange={setInstruments}
          disabled={locked}
        />
      )}
      <small className="mono">{member.id}</small>
      {!locked && (
        <Button variant="outline" disabled={save.isPending}>
          Save member details
        </Button>
      )}
      <ErrorNotice error={save.error} />
    </form>
  );
}
export default function IdentityPage() {
  const { performerId = "" } = useParams();
  const client = useQueryClient();
  const [selected, setSelected] = useState("");
  const [imageBusy, setImageBusy] = useState(false);
  const [offset, setOffset] = useState(0);
  const [view, setView] = useState("master_portrait");
  const [evidence, setEvidence] = useState("");
  const [uploadError, setUploadError] = useState<unknown>();
  const artist = useQuery({
    queryKey: ["performer", performerId],
    queryFn: () => api<Performer>(`/performers/${performerId}`),
  });
  const versions = useQuery({
    queryKey: ["identities", performerId, offset],
    queryFn: () =>
      api<Identity[]>(`/performers/${performerId}/identities?offset=${offset}`),
  });
  const active =
    versions.data?.find((v) => v.id === selected) || versions.data?.[0];
  const locked = artist.data?.status === "identity_approved";
  const refresh = () => {
    client.invalidateQueries({ queryKey: ["identities", performerId] });
    client.invalidateQueries({ queryKey: ["performer", performerId] });
    client.invalidateQueries({ queryKey: ["performers"] });
  };
  const action = useMutation({
    mutationFn: ({ path, data }: { path: string; data?: unknown }) =>
      api<Identity>(path, {
        method: "POST",
        body: data ? JSON.stringify(data) : undefined,
      }),
    onSuccess: (v) => {
      setSelected(v.id);
      refresh();
    },
  });
  const deleteDraft = useMutation({
    mutationFn: (identityId: string) =>
      api(`/identities/${identityId}`, { method: "DELETE" }),
    onSuccess: () => {
      setSelected("");
      client.invalidateQueries({ queryKey: ["identity-image-plans", performerId] });
      client.invalidateQueries({ queryKey: ["budget"] });
      refresh();
    },
  });
  async function upload(file: File | undefined, member: string) {
    if (!file || !active) return;
    try {
      if (file.size > 1024 * 1024)
        throw new Error("Use an image of 1 MiB or smaller.");
      if (evidence.trim().length < 5)
        throw new Error(
          "Describe your reference ownership or permission first.",
        );
      const encoded = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = reject;
        reader.readAsDataURL(file);
      });
      setUploadError(null);
      action.mutate({
        path: `/identities/${active.id}/references`,
        data: {
          member_id: member,
          view,
          image_base64: encoded,
          permission_evidence: evidence,
        },
      });
    } catch (e) {
      setUploadError(e);
    }
  }
  return (
    <>
      <PageHeading
        eyebrow="CHARACTER REFERENCE LIBRARY"
        title={artist.data?.name || "Performer identity"}
        description="Permanent member IDs. Versioned reference sets. Approved identities protected in PostgreSQL."
        action={
          <Button
            disabled={action.isPending || imageBusy}
            onClick={() => {
              setOffset(0);
              action.mutate({ path: `/performers/${performerId}/identities` });
            }}
          >
            <Plus size={15} />
            New identity version
          </Button>
        }
      />
      <ErrorNotice
        error={artist.error || versions.error || action.error || deleteDraft.error || uploadError}
      />
      <DeleteArtifact kind='artists' id={performerId} redirect='/performers' />
      <IdentityImages
        performerId={performerId}
        count={artist.data?.members.length || 0}
        locked={!!locked}
        onBusy={setImageBusy}
        onUpdated={() => {
          setSelected("");
          refresh();
        }}
      />
      <ArtistLora performerId={performerId} />
      <section className="panel account-panel">
        <div className="section-heading">
          <h2>Member identity & roles</h2>
          {locked && (
            <span className="badge">
              <LockKeyhole size={12} />
              Approved membership locked
            </span>
          )}
        </div>
        <p>
          Set names, vocal roles, and instruments before taking an identity
          snapshot. Clothing and stage direction are managed separately in each
          production.
        </p>
        <div className="identity-members">
          {artist.data?.members.map((m) => (
            <MemberEditor
              key={m.id}
              member={m}
              performer={performerId}
              locked={!!locked || imageBusy}
              onSaved={refresh}
            />
          ))}
        </div>
      </section>
      <section className="panel account-panel">
        <div className="toolbar">
          <label>
            Identity version
            <select
              aria-label="Identity version"
              value={active?.id || ""}
              onChange={(e) => setSelected(e.target.value)}
            >
              {versions.data?.map((v) => (
                <option value={v.id} key={v.id}>
                  Version {v.version} · {v.status}
                </option>
              ))}
            </select>
          </label>
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            {active?.status === "draft" && (
              <Button
                variant="outline"
                disabled={deleteDraft.isPending || imageBusy}
                onClick={() => deleteDraft.mutate(active.id)}
              >
                {deleteDraft.isPending ? "Deleting?" : "Delete draft version"}
              </Button>
            )}
            <Button
              variant="outline"
              disabled={offset === 0}
              onClick={() => {
                setSelected("");
                setOffset(Math.max(0, offset - 24));
              }}
            >
              Newer
            </Button>{" "}
            <Button
              variant="outline"
              disabled={(versions.data?.length ?? 0) < 24}
              onClick={() => {
                setSelected("");
                setOffset(offset + 24);
              }}
            >
              Older
            </Button>
          </div>
        </div>
        <ErrorNotice error={deleteDraft.error} />
        {active ? (
          <>
            <div className="notice">
              <LockKeyhole size={18} />
              <p>
                {active.status === "approved"
                  ? "This exact reference set is approved and immutable. New productions can lock this identity version."
                  : "Upload at least one master portrait for every member, then review and approve. Additional angles strengthen the reference set. No AI generation runs here."}
              </p>
            </div>
            {active.status === "draft" && (
              <div className="form-row">
                <label>
                  Reference view
                  <select
                    value={view}
                    onChange={(e) => setView(e.target.value)}
                  >
                    {[
                      "master_portrait",
                      "front",
                      "profile",
                      "three_quarter",
                      "full_body",
                      "instrument",
                      "neutral",
                    ].map((v) => (
                      <option key={v} value={v}>
                        {v.replaceAll("_", " ")}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Ownership / permission evidence
                  <textarea
                    aria-label="Reference permission evidence"
                    maxLength={2000}
                    value={evidence}
                    onChange={(e) => setEvidence(e.target.value)}
                    placeholder="Describe who owns the image or your permission to use it."
                  />
                </label>
              </div>
            )}
            <div className="reference-grid">
              {active.members.map((m) => (
                <article className="reference-card" key={m.member_id}>
                  <h3>{m.name}</h3>
                  <p>
                    {m.role} ·{" "}
                    {m.instruments.join(", ") || "No instruments set"}
                  </p>
                  <small className="mono">{m.member_id.slice(0, 8)}</small>
                  <div className="reference-thumbnails">
                    {active.references
                      .filter((r) => r.member_id === m.member_id)
                      .map((r) => (
                        <figure key={r.id}>
                          <ReferencePreview id={r.id} />
                          <figcaption>{r.view.replaceAll("_", " ")}</figcaption>
                        </figure>
                      ))}
                  </div>
                  {active.status === "draft" && (
                    <label className="upload-label">
                      <ImagePlus size={16} />
                      Upload {view.replaceAll("_", " ")} for {m.name}
                      <input
                        type="file"
                        accept="image/png,image/jpeg,image/webp"
                        aria-label={`Reference image for ${m.name}`}
                        disabled={action.isPending}
                        onChange={(e) => {
                          upload(e.target.files?.[0], m.member_id);
                          e.currentTarget.value = "";
                        }}
                      />
                      <small>PNG / JPEG / WebP · 1 MiB · max 4096 px</small>
                    </label>
                  )}
                </article>
              ))}
            </div>
            {active.status === "draft" ? (
              <Button
                disabled={action.isPending}
                onClick={() =>
                  action.mutate({ path: `/identities/${active.id}/approve` })
                }
              >
                <Check size={16} />
                Approve identity version
              </Button>
            ) : (
              <Link
                to={`/productions?performer=${performerId}`}
                className="button button-primary"
              >
                Create a production with this artist
              </Link>
            )}
            <small>
              Reference integrity is checked with SHA-256. Automated facial
              similarity is not implemented; visual identity still requires
              human review.
            </small>
          </>
        ) : (
          <div className="empty">
            <ImagePlus size={30} />
            <h3>No identity snapshots yet</h3>
            <p>
              Set the member details above, then create an identity version.
            </p>
          </div>
        )}
      </section>
    </>
  );
}

