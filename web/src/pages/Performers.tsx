import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ArrowUpRight, Maximize2, Plus, Search, Users, X } from "lucide-react";
import { api, useStudio, type Page, type Performer } from "../api";
import {
  Button,
  Dialog,
  ErrorNotice,
  PageHeading,
} from "../components/ui";
import { SearchableChoice } from "../components/SearchableChoice";
import { cultureChoices, languageChoices } from "../components/artistChoices";
import { BandNameSuggestions } from "../components/BandNameSuggestions";
import { DeleteArtifact } from "../components/DeleteArtifact";
import {
  GENDER_OPTIONS,
  InstrumentPicker,
  OUTFIT_STYLE_OPTIONS,
  PERFORMANCE_MODE_OPTIONS,
} from "../components/InstrumentPicker";

type BandMemberDraft = {
  sourceId: string;
  name: string;
  gender: string;
  performance_mode: string;
  instruments: string[];
};

const MODE_SECTIONS = [
  { key: "vocal", title: "Vocalists" },
  { key: "instrumental", title: "Instrumentalists" },
  { key: "both", title: "Vocal & Instrumental" },
  { key: "character", title: "Character / On-screen Artists" },
] as const;

function modeLabel(mode?: string) {
  return (
    PERFORMANCE_MODE_OPTIONS.find((m) => m.value === mode)?.label || "Vocal"
  );
}

function genderLabel(gender?: string) {
  return (
    GENDER_OPTIONS.find((g) => g.value === gender)?.label || "Unspecified"
  );
}

function primaryMode(p: Performer): string {
  const modes = new Set(
    p.members.map((m) => m.performance_mode || "vocal"),
  );
  if (modes.size === 0) return "vocal";
  if (modes.has("both") || (modes.has("vocal") && modes.has("instrumental"))) {
    return "both";
  }
  if (modes.has("instrumental")) return "instrumental";
  if (modes.has("character")) return "character";
  return "vocal";
}

function roleForMode(mode: string, isSolo: boolean) {
  if (mode === "character") return "character artist";
  if (mode === "instrumental") return "instrumentalist";
  if (mode === "both") return "vocalist & instrumentalist";
  return isSolo ? "lead vocal" : "performer";
}

function usePreviewBlob(previewUrl?: string | null) {
  const workspace = useStudio((s) => s.workspace);
  const [blobUrl, setBlobUrl] = useState("");
  useEffect(() => {
    if (!previewUrl) {
      setBlobUrl("");
      return;
    }
    const controller = new AbortController();
    let local = "";
    fetch(previewUrl, {
      headers: { "X-Workspace-ID": workspace },
      signal: controller.signal,
    })
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => {
        if (!b) return;
        local = URL.createObjectURL(b);
        setBlobUrl(local);
      })
      .catch(() => {});
    return () => {
      controller.abort();
      if (local) URL.revokeObjectURL(local);
    };
  }, [previewUrl, workspace]);
  return blobUrl;
}

function ArtistAvatar({
  performer,
  tone,
  size = 56,
  onPreview,
}: {
  performer: Performer;
  tone: number;
  size?: number;
  onPreview: (name: string, url: string) => void;
}) {
  const blobUrl = usePreviewBlob(performer.preview_url);
  if (blobUrl) {
    return (
      <button
        type="button"
        title={`View ${performer.name} full image`}
        aria-label={`View ${performer.name} full image`}
        onClick={(e) => {
          e.stopPropagation();
          onPreview(performer.name, blobUrl);
        }}
        style={{
          width: `${size}px`,
          height: `${size}px`,
          minWidth: `${size}px`,
          padding: 0,
          border: "1px solid rgba(0,0,0,0.12)",
          borderRadius: "10px",
          overflow: "hidden",
          cursor: "zoom-in",
          background: "#f3f4ef",
        }}
      >
        <img
          src={blobUrl}
          alt={performer.name}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            objectPosition: "top center",
            display: "block",
          }}
        />
      </button>
    );
  }
  return (
    <div
      className={`tone-${tone}`}
      style={{
        width: `${size}px`,
        height: `${size}px`,
        minWidth: `${size}px`,
        borderRadius: "10px",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        fontWeight: 600,
        fontSize: size > 80 ? "1.6rem" : "1rem",
        letterSpacing: "0.04em",
        border: "1px solid rgba(0,0,0,0.08)",
      }}
    >
      {performer.name.slice(0, 2).toUpperCase()}
    </div>
  );
}

function DetailPanel({
  performer,
  onPreview,
  onDeleted,
}: {
  performer: Performer | null;
  onPreview: (name: string, url: string) => void;
  onDeleted: () => void;
}) {
  const blobUrl = usePreviewBlob(performer?.preview_url);
  if (!performer) {
    return (
      <aside
        className="panel"
        style={{
          padding: "1.5rem",
          position: "sticky",
          top: "1rem",
          alignSelf: "start",
          textAlign: "center",
          opacity: 0.8,
        }}
      >
        <Users size={28} style={{ margin: "0 auto 0.5rem" }} />
        <h3 style={{ margin: "0 0 0.35rem" }}>Select an item</h3>
        <p style={{ margin: 0, fontSize: "0.9rem" }}>
          Click any box on the left to inspect its full details, members,
          instruments, and portrait here.
        </p>
      </aside>
    );
  }

  return (
    <aside
      className="panel"
      style={{
        padding: "1.25rem",
        position: "sticky",
        top: "1rem",
        alignSelf: "start",
        display: "grid",
        gap: "0.9rem",
      }}
    >
      <div style={{ display: "flex", gap: "0.9rem", alignItems: "center" }}>
        {blobUrl ? (
          <button
            type="button"
            title={`View ${performer.name} full image`}
            onClick={() => onPreview(performer.name, blobUrl)}
            style={{
              width: "96px",
              height: "120px",
              minWidth: "96px",
              padding: 0,
              border: "1px solid rgba(0,0,0,0.12)",
              borderRadius: "12px",
              overflow: "hidden",
              cursor: "zoom-in",
              background: "#f3f4ef",
            }}
          >
            <img
              src={blobUrl}
              alt={performer.name}
              style={{
                width: "100%",
                height: "100%",
                objectFit: "cover",
                objectPosition: "top center",
                display: "block",
              }}
            />
          </button>
        ) : (
          <ArtistAvatar
            performer={performer}
            tone={0}
            size={84}
            onPreview={onPreview}
          />
        )}
        <div style={{ minWidth: 0, flex: 1 }}>
          <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", marginBottom: "0.3rem" }}>
            <span className="badge">
              {performer.status === "identity_approved"
                ? "Identity approved"
                : "Draft identity"}
            </span>
            <span className="badge">{performer.performer_type}</span>
          </div>
          <h2 style={{ margin: "0 0 0.2rem", fontSize: "1.25rem" }}>
            {performer.name}
          </h2>
          <small className="mono" style={{ opacity: 0.7 }}>
            ID {performer.id.slice(0, 8)}
          </small>
        </div>
      </div>

      <div
        style={{
          display: "grid",
          gridTemplateColumns: "1fr 1fr",
          gap: "0.5rem 0.75rem",
          fontSize: "0.88rem",
          borderTop: "1px solid rgba(0,0,0,0.08)",
          paddingTop: "0.75rem",
        }}
      >
        <div>
          <small style={{ opacity: 0.65, display: "block" }}>Languages</small>
          <strong>{performer.languages.join(" / ").toUpperCase()}</strong>
        </div>
        <div>
          <small style={{ opacity: 0.65, display: "block" }}>Culture</small>
          <strong>{performer.culture || "Not set"}</strong>
        </div>
        <div>
          <small style={{ opacity: 0.65, display: "block" }}>Country</small>
          <strong>{performer.country || "Not set"}</strong>
        </div>
        <div>
          <small style={{ opacity: 0.65, display: "block" }}>Region</small>
          <strong>{performer.region || "Not set"}</strong>
        </div>
        <div style={{ gridColumn: "1 / -1" }}>
          <small style={{ opacity: 0.65, display: "block" }}>
            Ethnicity / Race
          </small>
          <strong>{performer.ethnicity || "Not set"}</strong>
        </div>
      </div>

      <div
        style={{
          borderTop: "1px solid rgba(0,0,0,0.08)",
          paddingTop: "0.75rem",
          display: "grid",
          gap: "0.5rem",
        }}
      >
        <strong style={{ fontSize: "0.9rem" }}>
          Members ({performer.members.length})
        </strong>
        {performer.members.map((m) => (
          <div
            key={m.id}
            style={{
              padding: "0.55rem 0.7rem",
              borderRadius: "8px",
              background: "rgba(0,0,0,0.03)",
              fontSize: "0.85rem",
              display: "grid",
              gap: "0.2rem",
            }}
          >
            <div style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem" }}>
              <strong>{m.name}</strong>
              <span style={{ opacity: 0.75 }}>{m.role}</span>
            </div>
            <div style={{ opacity: 0.75 }}>
              {genderLabel(m.gender)}
              {m.age ? ` · Age ${m.age}` : ""} · {modeLabel(m.performance_mode)}
            </div>
            {m.instruments && m.instruments.length > 0 && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.3rem", marginTop: "0.2rem" }}>
                {m.instruments.map((inst) => (
                  <span key={inst} className="badge" style={{ fontSize: "0.72rem" }}>
                    {inst}
                  </span>
                ))}
              </div>
            )}
          </div>
        ))}
      </div>

      <div
        style={{
          display: "flex",
          gap: "0.5rem",
          flexWrap: "wrap",
          borderTop: "1px solid rgba(0,0,0,0.08)",
          paddingTop: "0.75rem",
        }}
      >
        <Link
          className="button button-primary"
          to={`/performers/${performer.id}`}
          style={{ flex: 1, justifyContent: "center" }}
        >
          Manage identity & images
          <ArrowUpRight size={15} />
        </Link>
        <DeleteArtifact
          kind="artists"
          id={performer.id}
          onDeleted={onDeleted}
        />
      </div>
    </aside>
  );
}

export default function Performers({
  mode = "all",
}: {
  mode?: "artists" | "bands" | "all";
}) {
  const nav = useNavigate();
  const [params, setParams] = useSearchParams();
  const [open, setOpen] = useState(params.has("create"));
  const [lightbox, setLightbox] = useState<{ name: string; url: string } | null>(
    null,
  );
  const [fullScreen, setFullScreen] = useState(false);
  const [selectedId, setSelectedId] = useState("");

  // Filters
  const [search, setSearch] = useState("");
  const [filterType, setFilterType] = useState("all");
  const [filterCulture, setFilterCulture] = useState("");
  const [filterCountry, setFilterCountry] = useState("");
  const [filterRegion, setFilterRegion] = useState("");
  const [filterEthnicity, setFilterEthnicity] = useState("");
  const [filterGender, setFilterGender] = useState("");

  // Create modal state
  const defaultPerformerType = mode === "bands" ? "band" : "solo";
  const [type, setType] = useState(defaultPerformerType);
  const [name, setName] = useState("");
  const [language, setLanguage] = useState("te");
  const [culture, setCulture] = useState("");
  const [country, setCountry] = useState("");
  const [region, setRegion] = useState("");
  const [ethnicity, setEthnicity] = useState("");
  const [instructions, setInstructions] = useState("");
  const [gender, setGender] = useState("female");
  const [age, setAge] = useState<number>(25);
  const [performanceMode, setPerformanceMode] = useState("vocal");
  const [outfitStyle, setOutfitStyle] = useState("auto");
  const [instruments, setInstruments] = useState<string[]>([]);
  const [generateImage, setGenerateImage] = useState(true);
  const [bandSource, setBandSource] = useState<"generate" | "existing">(
    "generate",
  );
  const [bandLineup, setBandLineup] = useState<BandMemberDraft[]>([]);
  const [pickArtistId, setPickArtistId] = useState("");

  useEffect(() => {
    setType(mode === "bands" ? "band" : "solo");
    setSelectedId("");
  }, [mode]);

  useEffect(() => {
    if (!fullScreen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFullScreen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullScreen]);

  const client = useQueryClient();
  const list = useQuery({
    queryKey: ["performers", "all"],
    queryFn: () => api<Page<Performer>>("/performers?limit=100"),
  });

  const allItems = list.data?.items || [];
  const soloArtists = useMemo(
    () => allItems.filter((p) => p.performer_type === "solo"),
    [allItems],
  );

  const scopedItems = useMemo(() => {
    if (mode === "artists") return allItems.filter((p) => p.performer_type === "solo");
    if (mode === "bands") return allItems.filter((p) => p.performer_type !== "solo");
    return allItems;
  }, [allItems, mode]);

  const distinct = (getter: (p: Performer) => string | undefined) =>
    Array.from(
      new Set(
        scopedItems
          .map((p) => (getter(p) || "").trim())
          .filter(Boolean),
      ),
    ).sort((a, b) => a.localeCompare(b));

  const cultures = useMemo(() => distinct((p) => p.culture), [scopedItems]);
  const countries = useMemo(() => distinct((p) => p.country), [scopedItems]);
  const regions = useMemo(() => distinct((p) => p.region), [scopedItems]);
  const ethnicities = useMemo(() => distinct((p) => p.ethnicity), [scopedItems]);

  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return scopedItems.filter((p) => {
      if (q && !p.name.toLowerCase().includes(q)) return false;
      if (filterType !== "all") {
        const hasMode =
          primaryMode(p) === filterType ||
          p.members.some((m) => (m.performance_mode || "vocal") === filterType);
        if (!hasMode) return false;
      }
      if (filterCulture && (p.culture || "").trim() !== filterCulture) return false;
      if (filterCountry && (p.country || "").trim() !== filterCountry) return false;
      if (filterRegion && (p.region || "").trim() !== filterRegion) return false;
      if (filterEthnicity && (p.ethnicity || "").trim() !== filterEthnicity) return false;
      if (
        filterGender &&
        !p.members.some((m) => (m.gender || "unspecified") === filterGender)
      ) {
        return false;
      }
      return true;
    });
  }, [
    scopedItems,
    search,
    filterType,
    filterCulture,
    filterCountry,
    filterRegion,
    filterEthnicity,
    filterGender,
  ]);

  const grouped = useMemo(() => {
    const sections = MODE_SECTIONS.map((sec) => ({
      ...sec,
      items: filtered.filter((p) => primaryMode(p) === sec.key),
    })).filter((sec) => sec.items.length > 0);
    return sections;
  }, [filtered]);

  const selectedPerformer = useMemo(
    () =>
      filtered.find((p) => p.id === selectedId) ||
      filtered[0] ||
      null,
    [filtered, selectedId],
  );

  const hasActiveFilters = Boolean(
    search ||
      filterType !== "all" ||
      filterCulture ||
      filterCountry ||
      filterRegion ||
      filterEthnicity ||
      filterGender,
  );

  const mutation = useMutation({
    mutationFn: async (data: unknown) => {
      const created = await api<Performer>("/performers", {
        method: "POST",
        body: JSON.stringify(data),
      });
      if (generateImage) {
        try {
          const plan = await api<{ id: string }>(
            `/performers/${created.id}/image-plans`,
            {
              method: "POST",
              headers: { "Idempotency-Key": crypto.randomUUID() },
              body: JSON.stringify({
                performance_style: "auto",
                outfit_style: outfitStyle,
                instructions: "",
              }),
            },
          );
          await api(`/identity-image-plans/${plan.id}/approve`, {
            method: "POST",
            body: JSON.stringify({
              acknowledge_paid_operation: true,
              acknowledge_external_transfer: true,
              fictional_character_rights_reviewed: true,
            }),
          });
        } catch {
          // Artist/band is already created; the identity page will show the plan/budget state.
        }
      }
      return created;
    },
    onSuccess: (created) => {
      client.invalidateQueries({ queryKey: ["performers"] });
      client.invalidateQueries({ queryKey: ["overview"] });
      client.invalidateQueries({ queryKey: ["budget"] });
      setOpen(false);
      setName("");
      setCulture("");
      setCountry("");
      setRegion("");
      setEthnicity("");
      setInstructions("");
      setLanguage("te");
      setType(defaultPerformerType);
      setGender("female");
      setAge(25);
      setPerformanceMode("vocal");
      setOutfitStyle("auto");
      setInstruments([]);
      setBandSource("generate");
      setBandLineup([]);
      setPickArtistId("");
      setParams({});
      if (generateImage) {
        nav(`/performers/${created.id}`);
      } else {
        setSelectedId(created.id);
      }
    },
  });

  const headingCopy =
    mode === "artists"
      ? {
          eyebrow: "ARTIST LIBRARY",
          title: "Artists",
          description:
            "Browse solo vocalists, instrumentalists, and character artists. Filter by culture, country, region, ethnicity, or type.",
          cta: "Create an artist",
        }
      : mode === "bands"
        ? {
            eyebrow: "BAND & ENSEMBLE LIBRARY",
            title: "Bands",
            description:
              "Create bands via jam-session image extraction or assemble your own lineup from existing artists.",
            cta: "Create a band",
          }
        : {
            eyebrow: "ARTIST & BAND LIBRARY",
            title: "Great stories need great artists.",
            description:
              "Create original performers with stable member identities and their own creative voice.",
            cta: "Create an artist",
          };

  const performerTypeOptions =
    mode === "artists"
      ? ["solo"]
      : mode === "bands"
        ? ["duo", "band", "ensemble", "choir", "orchestra"]
        : ["solo", "duo", "band", "ensemble", "choir", "orchestra"];

  return (
    <>
      <PageHeading
        eyebrow={headingCopy.eyebrow}
        title={headingCopy.title}
        description={headingCopy.description}
        action={
          <Button
            onClick={() => {
              mutation.reset();
              setType(defaultPerformerType);
              setOpen(true);
            }}
          >
            <Plus size={17} />
            {headingCopy.cta}
          </Button>
        }
      />

      {/* Filter Bar */}
      <section
        className="panel"
        style={{
          padding: "0.9rem 1rem",
          marginBottom: "1rem",
          display: "grid",
          gap: "0.75rem",
        }}
      >
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(150px, 1fr))",
            gap: "0.6rem",
            alignItems: "end",
          }}
        >
          <label style={{ margin: 0, minWidth: 0 }}>
            Search
            <div className="search" style={{ margin: 0, width: "100%", minWidth: 0, boxSizing: "border-box" }}>
              <Search size={15} />
              <input
                aria-label="Search artists"
                placeholder="Name..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                style={{ width: "100%", minWidth: 0 }}
              />
            </div>
          </label>
          <label style={{ margin: 0 }}>
            Type
            <select
              value={filterType}
              onChange={(e) => setFilterType(e.target.value)}
            >
              <option value="all">All types</option>
              {PERFORMANCE_MODE_OPTIONS.map((m) => (
                <option key={m.value} value={m.value}>
                  {m.label}
                </option>
              ))}
            </select>
          </label>
          <label style={{ margin: 0 }}>
            Culture
            <select
              value={filterCulture}
              onChange={(e) => setFilterCulture(e.target.value)}
            >
              <option value="">All cultures</option>
              {cultures.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </label>
          <label style={{ margin: 0 }}>
            Country
            <select
              value={filterCountry}
              onChange={(e) => setFilterCountry(e.target.value)}
            >
              <option value="">All countries</option>
              {countries.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </label>
          <label style={{ margin: 0 }}>
            Region
            <select
              value={filterRegion}
              onChange={(e) => setFilterRegion(e.target.value)}
            >
              <option value="">All regions</option>
              {regions.map((r) => (
                <option key={r} value={r}>
                  {r}
                </option>
              ))}
            </select>
          </label>
          <label style={{ margin: 0 }}>
            Ethnicity / Race
            <select
              value={filterEthnicity}
              onChange={(e) => setFilterEthnicity(e.target.value)}
            >
              <option value="">All ethnicities</option>
              {ethnicities.map((eth) => (
                <option key={eth} value={eth}>
                  {eth}
                </option>
              ))}
            </select>
          </label>
          {mode !== "bands" && (
            <label style={{ margin: 0 }}>
              Gender
              <select
                value={filterGender}
                onChange={(e) => setFilterGender(e.target.value)}
              >
                <option value="">All genders</option>
                {GENDER_OPTIONS.map((g) => (
                  <option key={g.value} value={g.value}>
                    {g.label}
                  </option>
                ))}
              </select>
            </label>
          )}
        </div>
        <div
          style={{
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
            fontSize: "0.85rem",
          }}
        >
          <span>
            Showing <strong>{filtered.length}</strong> of {scopedItems.length}{" "}
            {mode === "bands" ? "bands" : "artists"}
          </span>
          {hasActiveFilters && (
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                setSearch("");
                setFilterType("all");
                setFilterCulture("");
                setFilterCountry("");
                setFilterRegion("");
                setFilterEthnicity("");
                setFilterGender("");
              }}
            >
              Clear filters
            </Button>
          )}
        </div>
      </section>

      <ErrorNotice error={list.error} />

      {list.isPending ? (
        <div role="status" className="loading">
          Loading...
        </div>
      ) : filtered.length ? (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "minmax(0, 1.5fr) minmax(300px, 1fr)",
            gap: "1.1rem",
            alignItems: "start",
          }}
        >
          {/* Left: Subsections of compact boxes */}
          <div style={{ display: "grid", gap: "1.25rem" }}>
            {grouped.map((section) => (
              <section key={section.key} style={{ display: "grid", gap: "0.6rem" }}>
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "0.5rem",
                    borderBottom: "1px solid rgba(0,0,0,0.08)",
                    paddingBottom: "0.35rem",
                  }}
                >
                  <h3 style={{ margin: 0, fontSize: "0.95rem" }}>
                    {section.title}
                  </h3>
                  <span className="badge" style={{ fontSize: "0.72rem" }}>
                    {section.items.length}
                  </span>
                </div>
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))",
                    gap: "0.65rem",
                  }}
                >
                  {section.items.map((p, i) => {
                    const isSelected = selectedPerformer?.id === p.id;
                    return (
                      <article
                        className="artist-card"
                        key={p.id}
                        onClick={() => setSelectedId(p.id)}
                        style={{
                          padding: "0.65rem",
                          display: "flex",
                          alignItems: "center",
                          gap: "0.65rem",
                          cursor: "pointer",
                          border: isSelected
                            ? "2px solid var(--accent, #7da54b)"
                            : undefined,
                          boxShadow: isSelected
                            ? "0 0 0 2px rgba(125,165,75,0.18)"
                            : undefined,
                        }}
                      >
                        <ArtistAvatar
                          performer={p}
                          tone={i % 4}
                          size={54}
                          onPreview={(artistName, url) =>
                            setLightbox({ name: artistName, url })
                          }
                        />
                        <div style={{ minWidth: 0, flex: 1 }}>
                          <div
                            style={{
                              display: "flex",
                              alignItems: "center",
                              gap: "0.3rem",
                              marginBottom: "0.15rem",
                            }}
                          >
                            <span className="badge" style={{ fontSize: "0.68rem" }}>
                              {p.status === "identity_approved"
                                ? "Approved"
                                : "Draft"}
                            </span>
                            {p.performer_type !== "solo" && (
                              <span style={{ fontSize: "0.7rem", opacity: 0.7 }}>
                                {p.performer_type}
                              </span>
                            )}
                          </div>
                          <strong
                            style={{
                              display: "block",
                              fontSize: "0.95rem",
                              whiteSpace: "nowrap",
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                            }}
                          >
                            {p.name}
                          </strong>
                          <small
                            style={{
                              display: "block",
                              opacity: 0.72,
                              whiteSpace: "nowrap",
                              overflow: "hidden",
                              textOverflow: "ellipsis",
                            }}
                          >
                            {[p.culture, p.country || p.region]
                              .filter(Boolean)
                              .join(" · ") ||
                              p.languages.join(" / ").toUpperCase()}
                          </small>
                        </div>
                        <DeleteArtifact
                          compact
                          kind="artists"
                          id={p.id}
                          onDeleted={() => {
                            if (selectedId === p.id) setSelectedId("");
                          }}
                        />
                      </article>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>

          {/* Right: Full Detail Panel */}
          <DetailPanel
            performer={selectedPerformer}
            onPreview={(artistName, url) =>
              setLightbox({ name: artistName, url })
            }
            onDeleted={() => setSelectedId("")}
          />
        </div>
      ) : (
        <div className="empty panel">
          <Users size={36} />
          <h2>
            {hasActiveFilters
              ? "No matching records"
              : mode === "bands"
                ? "No bands yet"
                : "Your artist library starts here"}
          </h2>
          <p>
            {hasActiveFilters
              ? "Try clearing or adjusting your filters."
              : mode === "bands"
                ? "Create a band from a jam-session image or assemble one from your existing artists."
                : "Add a solo vocalist, instrumentalist, or character artist to your studio."}
          </p>
          <Button
            onClick={() => {
              setType(defaultPerformerType);
              setOpen(true);
            }}
          >
            <Plus size={16} />
            {headingCopy.cta}
          </Button>
        </div>
      )}

      {/* Create Artist / Band Dialog */}
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title={type === "solo" ? "Create an artist" : "Create a band"}
        description="Save metadata and optionally generate the portrait or jam-session image immediately."
      >
        <form
          className="artist-form"
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            const count = Number(f.get("member_count") || 2);
            const usesInstruments =
              performanceMode === "instrumental" || performanceMode === "both";
            const chosenInstruments = usesInstruments ? instruments : [];

            let membersPayload;
            if (type === "solo") {
              membersPayload = [
                {
                  name: String(f.get("name") || "").trim(),
                  role: roleForMode(performanceMode, true),
                  gender,
                  age,
                  performance_mode: performanceMode,
                  instruments: chosenInstruments,
                },
              ];
            } else if (bandSource === "existing" && bandLineup.length > 0) {
              membersPayload = bandLineup.map((m) => ({
                name: m.name,
                role: roleForMode(m.performance_mode, false),
                gender: m.gender,
                performance_mode: m.performance_mode,
                instruments:
                  m.performance_mode === "instrumental" ||
                  m.performance_mode === "both"
                    ? m.instruments
                    : [],
              }));
            } else {
              membersPayload = Array.from({ length: count }, (_, i) => ({
                name: `Member ${i + 1}`,
                role: roleForMode(performanceMode, false),
                gender: "unspecified",
                performance_mode: performanceMode,
                instruments: chosenInstruments,
              }));
            }

            mutation.mutate({
              name: f.get("name"),
              creative_instructions: f.get("creative_instructions"),
              performer_type: type,
              languages: [f.get("language")],
              culture: f.get("culture"),
              country: f.get("country"),
              region: f.get("region"),
              ethnicity: f.get("ethnicity"),
              members: membersPayload,
            });
          }}
        >
          <label>
            {type === "solo"
              ? "Artist name (optional — auto-generated if blank)"
              : "Band or ensemble name (optional — auto-generated if blank)"}
            <input
              name="name"
              value={name}
              onChange={(e) => setName(e.target.value)}
              maxLength={160}
              placeholder="Leave blank for an AI-generated unique name"
            />
          </label>
          <div className="form-row">
            <label>
              Performer type
              <select
                name="type"
                value={type}
                onChange={(e) => setType(e.target.value)}
              >
                {performerTypeOptions.map((t) => (
                  <option key={t} value={t}>
                    {t[0].toUpperCase() + t.slice(1)}
                  </option>
                ))}
              </select>
            </label>
            <SearchableChoice
              label={
                performanceMode === "character"
                  ? "Cultural / film language"
                  : performanceMode === "instrumental"
                    ? "Musical / cultural language"
                    : "Singing language"
              }
              name="language"
              value={language}
              options={languageChoices}
              onChange={setLanguage}
              required
              placeholder="Type a language name or code..."
            />
          </div>

          <div className="form-row">
            <SearchableChoice
              label="Culture"
              name="culture"
              value={culture}
              options={cultureChoices}
              onChange={setCulture}
              custom
              placeholder="Search cultures or type your own..."
            />
            <label>
              Country
              <input
                name="country"
                value={country}
                onChange={(e) => setCountry(e.target.value)}
                maxLength={100}
                placeholder="e.g. India, USA"
              />
            </label>
          </div>

          <div className="form-row">
            <label>
              Region
              <input
                name="region"
                value={region}
                onChange={(e) => setRegion(e.target.value)}
                maxLength={100}
                placeholder="e.g. South Indian, Punjab"
              />
            </label>
            <label>
              Ethnicity / Race
              <input
                name="ethnicity"
                value={ethnicity}
                onChange={(e) => setEthnicity(e.target.value)}
                maxLength={100}
                placeholder="Optional"
              />
            </label>
          </div>

          {type === "solo" ? (
            <>
              <div className="form-row">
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
                    required
                  />
                </label>
                <label>
                  Performance mode
                  <select
                    name="performance_mode"
                    value={performanceMode}
                    onChange={(e) => setPerformanceMode(e.target.value)}
                  >
                    {PERFORMANCE_MODE_OPTIONS.map((m) => (
                      <option key={m.value} value={m.value}>
                        {m.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              {(performanceMode === "instrumental" ||
                performanceMode === "both") && (
                <InstrumentPicker
                  value={instruments}
                  onChange={setInstruments}
                />
              )}
            </>
          ) : (
            <>
              <BandNameSuggestions
                key={language + culture + instructions}
                language={language}
                culture={culture}
                instructions={instructions}
                onChoose={setName}
              />
              <label>
                How do you want to build this band?
                <select
                  value={bandSource}
                  onChange={(e) =>
                    setBandSource(e.target.value as "generate" | "existing")
                  }
                >
                  <option value="generate">
                    Generate new band (jam-session image & extract characters)
                  </option>
                  <option value="existing">
                    Assemble band from existing artists
                  </option>
                </select>
              </label>

              {bandSource === "generate" ? (
                <>
                  <div className="form-row">
                    <label>
                      Number of members
                      <input
                        key={type}
                        name="member_count"
                        type="number"
                        min={type === "duo" ? 2 : 2}
                        max={type === "duo" ? 2 : 16}
                        defaultValue={type === "duo" ? 2 : 4}
                        required
                      />
                    </label>
                    <label>
                      Default performance mode
                      <select
                        name="performance_mode"
                        value={performanceMode}
                        onChange={(e) => setPerformanceMode(e.target.value)}
                      >
                        {PERFORMANCE_MODE_OPTIONS.map((m) => (
                          <option key={m.value} value={m.value}>
                            {m.label}
                          </option>
                        ))}
                      </select>
                    </label>
                  </div>
                  {(performanceMode === "instrumental" ||
                    performanceMode === "both") && (
                    <InstrumentPicker
                      value={instruments}
                      onChange={setInstruments}
                    />
                  )}
                </>
              ) : (
                <div style={{ display: "grid", gap: "0.6rem" }}>
                  <div style={{ display: "flex", gap: "0.5rem", alignItems: "end" }}>
                    <label style={{ flex: 1, margin: 0 }}>
                      Add artist to band lineup
                      <select
                        value={pickArtistId}
                        onChange={(e) => setPickArtistId(e.target.value)}
                      >
                        <option value="">Choose an existing artist...</option>
                        {soloArtists
                          .filter(
                            (a) =>
                              !bandLineup.some((m) => m.sourceId === a.id),
                          )
                          .map((a) => (
                            <option key={a.id} value={a.id}>
                              {a.name} ({a.culture || a.languages.join("/")})
                            </option>
                          ))}
                      </select>
                    </label>
                    <Button
                      type="button"
                      variant="outline"
                      disabled={!pickArtistId}
                      onClick={() => {
                        const found = soloArtists.find(
                          (a) => a.id === pickArtistId,
                        );
                        if (!found) return;
                        const m = found.members[0];
                        setBandLineup((prev) => [
                          ...prev,
                          {
                            sourceId: found.id,
                            name: found.name,
                            gender: m?.gender || "unspecified",
                            performance_mode: m?.performance_mode || "vocal",
                            instruments: m?.instruments || [],
                          },
                        ]);
                        setPickArtistId("");
                      }}
                    >
                      Add
                    </Button>
                  </div>

                  {bandLineup.map((member, idx) => (
                    <div
                      key={member.sourceId}
                      style={{
                        padding: "0.65rem",
                        borderRadius: "8px",
                        border: "1px solid rgba(0,0,0,0.1)",
                        display: "grid",
                        gap: "0.5rem",
                      }}
                    >
                      <div
                        style={{
                          display: "flex",
                          justifyContent: "space-between",
                          alignItems: "center",
                        }}
                      >
                        <strong>
                          {idx + 1}. {member.name}
                        </strong>
                        <button
                          type="button"
                          aria-label={`Remove ${member.name}`}
                          onClick={() =>
                            setBandLineup((prev) =>
                              prev.filter((m) => m.sourceId !== member.sourceId),
                            )
                          }
                          style={{
                            border: "none",
                            background: "transparent",
                            cursor: "pointer",
                          }}
                        >
                          <X size={15} />
                        </button>
                      </div>
                      <label style={{ margin: 0 }}>
                        Role / Mode
                        <select
                          value={member.performance_mode}
                          onChange={(e) => {
                            const nextMode = e.target.value;
                            setBandLineup((prev) =>
                              prev.map((m) =>
                                m.sourceId === member.sourceId
                                  ? { ...m, performance_mode: nextMode }
                                  : m,
                              ),
                            );
                          }}
                        >
                          {PERFORMANCE_MODE_OPTIONS.map((opt) => (
                            <option key={opt.value} value={opt.value}>
                              {opt.label}
                            </option>
                          ))}
                        </select>
                      </label>
                      {(member.performance_mode === "instrumental" ||
                        member.performance_mode === "both") && (
                        <InstrumentPicker
                          value={member.instruments}
                          onChange={(nextInst) =>
                            setBandLineup((prev) =>
                              prev.map((m) =>
                                m.sourceId === member.sourceId
                                  ? { ...m, instruments: nextInst }
                                  : m,
                              ),
                            )
                          }
                        />
                      )}
                    </div>
                  ))}
                  {bandLineup.length === 0 && (
                    <small className="muted">
                      Add at least 2 existing artists to assemble your band.
                    </small>
                  )}
                </div>
              )}
            </>
          )}

          <label>
            Outfit style
            <select
              name="outfit_style"
              value={outfitStyle}
              onChange={(e) => setOutfitStyle(e.target.value)}
            >
              {OUTFIT_STYLE_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Additional Creative Instructions
            <textarea
              name="creative_instructions"
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              rows={3}
              maxLength={8000}
              placeholder="Optional: describe appearance, outfit, or vibe (defaults to modern & elegant clothing, attractive face, slim build)."
            />
          </label>
          <label style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
            <input
              type="checkbox"
              checked={generateImage}
              onChange={(e) => setGenerateImage(e.target.checked)}
              style={{ width: "auto" }}
            />
            <span>
              {type === "solo"
                ? "Generate character image immediately (optional — can also recreate later)"
                : "Generate jam-session & character images immediately (optional)"}
            </span>
          </label>
          <ErrorNotice error={mutation.error} />
          <div className="form-actions">
            <Button
              type="button"
              variant="outline"
              onClick={() => setOpen(false)}
            >
              Cancel
            </Button>
            <Button
              disabled={
                mutation.isPending ||
                (type !== "solo" &&
                  bandSource === "existing" &&
                  bandLineup.length < 2)
              }
            >
              {mutation.isPending ? "Creating..." : "Create artist"}
              <ArrowUpRight size={15} />
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Full-image Lightbox */}
      <Dialog
        open={!!lightbox && !fullScreen}
        onOpenChange={(next) => {
          if (!next) {
            setFullScreen(false);
            setLightbox(null);
          }
        }}
        title={lightbox?.name || "Artist portrait"}
        description="Full character reference preview."
      >
        {lightbox && (
          <div style={{ display: "grid", gap: "0.75rem" }}>
            <div style={{ display: "flex", justifyContent: "center" }}>
              <img
                src={lightbox.url}
                alt={lightbox.name}
                style={{
                  maxWidth: "100%",
                  maxHeight: "72vh",
                  objectFit: "contain",
                  borderRadius: "10px",
                }}
              />
            </div>
            <div style={{ display: "flex", justifyContent: "flex-end", gap: "0.5rem" }}>
              <Button
                type="button"
                variant="outline"
                onClick={() => setFullScreen(true)}
              >
                <Maximize2 size={15} />
                Full screen
              </Button>
            </div>
          </div>
        )}
      </Dialog>

      {/* True Full-Screen Image Viewer */}
      {lightbox && fullScreen && (
        <div
          role="dialog"
          aria-label={`${lightbox.name} full screen preview`}
          onClick={() => setFullScreen(false)}
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 9999,
            background: "rgba(10, 12, 10, 0.94)",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "1.5rem",
            cursor: "zoom-out",
          }}
        >
          <button
            type="button"
            aria-label="Exit full screen"
            onClick={(e) => {
              e.stopPropagation();
              setFullScreen(false);
            }}
            style={{
              position: "fixed",
              top: "1rem",
              right: "1rem",
              background: "rgba(255,255,255,0.14)",
              color: "#fff",
              border: "1px solid rgba(255,255,255,0.25)",
              borderRadius: "999px",
              width: "40px",
              height: "40px",
              display: "flex",
              alignItems: "center",
              justifyContent: "center",
              cursor: "pointer",
            }}
          >
            <X size={20} />
          </button>
          <img
            src={lightbox.url}
            alt={lightbox.name}
            onClick={(e) => e.stopPropagation()}
            style={{
              maxWidth: "96vw",
              maxHeight: "94vh",
              objectFit: "contain",
              borderRadius: "8px",
              cursor: "default",
              boxShadow: "0 12px 48px rgba(0,0,0,0.6)",
            }}
          />
        </div>
      )}
    </>
  );
}
