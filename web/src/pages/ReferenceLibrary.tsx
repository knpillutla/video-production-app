import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Check,
  Edit3,
  Globe,
  Loader2,
  Maximize2,
  Minimize2,
  RefreshCw,
  Save,
  Search,
  Sparkles,
  Tag,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api, useStudio } from "../api";
import { Button, ErrorNotice, PageHeading } from "../components/ui";

type SearchResult = {
  url: string;
  thumbnail_url: string;
  title: string;
  source: string;
  asset_id?: string;
};

function isLocalResult(item: SearchResult): boolean {
  return item.source === "local_generated" || item.thumbnail_url.startsWith("/api/");
}

type SavedBand = {
  id: string;
  name: string;
  performer_type: string;
  culture: string;
  languages: string[];
  members: { name: string; role: string }[];
  ref_count: number;
};

type SavedRef = {
  id: string;
  title: string;
  tags: string[];
  search_query?: string;
  source_url?: string;
  width?: number;
  height?: number;
  preview_url: string;
  created_at?: string;
};

function ProtectedThumb({
  url,
  alt,
  full,
  compact,
}: {
  url: string;
  alt: string;
  full?: boolean;
  compact?: boolean;
}) {
  const workspace = useStudio((s) => s.workspace);
  const [src, setSrc] = useState("");
  useEffect(() => {
    let active = true;
    let objUrl = "";
    fetch(url, {
      headers: workspace ? { "X-Workspace-ID": workspace } : {},
    })
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => {
        if (!active || !b) return;
        objUrl = URL.createObjectURL(b);
        setSrc(objUrl);
      })
      .catch(() => { });
    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [url, workspace]);
  if (!src) {
    return (
      <div
        style={
          compact
            ? {
                width: "76px",
                height: "58px",
                borderRadius: "6px",
                background: "rgba(0,0,0,0.05)",
                display: "grid",
                placeItems: "center",
                fontSize: "0.68rem",
                opacity: 0.65,
              }
            : {
                width: "100%",
                aspectRatio: "4 / 3",
                background: "rgba(0,0,0,0.05)",
                display: "grid",
                placeItems: "center",
                fontSize: "0.78rem",
                opacity: 0.65,
              }
        }
      >
        ...
      </div>
    );
  }
  return (
    <img
      src={src}
      alt={alt}
      style={
        compact
          ? {
              width: "76px",
              height: "58px",
              objectFit: "cover",
              borderRadius: "6px",
              border: "1px solid rgba(0,0,0,0.12)",
              display: "block",
            }
          : full
          ? {
              maxWidth: "100%",
              maxHeight: "82vh",
              objectFit: "contain",
              display: "block",
              margin: "0 auto",
            }
          : {
              width: "100%",
              aspectRatio: "4 / 3",
              objectFit: "cover",
              display: "block",
            }
      }
    />
  );
}

export default function ReferenceLibrary() {
  const cache = useQueryClient();
  const [queryInput, setQueryInput] = useState("");
  const [activeQuery, setActiveQuery] = useState("");
  const [searchPage, setSearchPage] = useState(1);
  const [selectedUrls, setSelectedUrls] = useState<Record<string, SearchResult>>({});
  const [saveModalOpen, setSaveModalOpen] = useState(false);
  const [primaryTag, setPrimaryTag] = useState("");
  const [extraTags, setExtraTags] = useState("");
  const [tagFilter, setTagFilter] = useState("");
  const [categoryFilter, setCategoryFilter] = useState("all");
  const [languageFilter, setLanguageFilter] = useState("");
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editingTagsText, setEditingTagsText] = useState("");
  const [recreatingId, setRecreatingId] = useState<string | null>(null);
  const [recreateTweak, setRecreateTweak] = useState("");
  const [recreateGender, setRecreateGender] = useState<"auto" | "male" | "female">("auto");
  const [cacheBusters, setCacheBusters] = useState<Record<string, number>>({});
  const [uploadTags, setUploadTags] = useState("");
  const [saveNotice, setSaveNotice] = useState("");
  const [previewItem, setPreviewItem] = useState<
    | { kind: "search"; item: SearchResult }
    | { kind: "saved"; item: SavedRef }
    | null
  >(null);
  const [isFullscreen, setIsFullscreen] = useState(false);
  const lightboxRef = useRef<HTMLDivElement | null>(null);
  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setPreviewItem(null);
    };
    const onFs = () => setIsFullscreen(Boolean(document.fullscreenElement));
    window.addEventListener("keydown", onKey);
    document.addEventListener("fullscreenchange", onFs);
    return () => {
      window.removeEventListener("keydown", onKey);
      document.removeEventListener("fullscreenchange", onFs);
    };
  }, []);
  const toggleFullscreen = async () => {
    try {
      if (!document.fullscreenElement && lightboxRef.current) {
        await lightboxRef.current.requestFullscreen();
      } else if (document.fullscreenElement) {
        await document.exitFullscreen();
      }
    } catch {
      // ignore fullscreen errors
    }
  };

  const search = useQuery({
    queryKey: ["reference-search", activeQuery, searchPage],
    queryFn: () =>
      api<{ query: string; page: number; has_more: boolean; local_count?: number; results: SearchResult[] }>(
        `/reference-library/search?q=${encodeURIComponent(activeQuery)}&page=${searchPage}&limit=28`,
      ),
    enabled: activeQuery.trim().length >= 2,
  });

  const saved = useQuery({
    queryKey: ["reference-library", tagFilter, categoryFilter, languageFilter],
    queryFn: () => {
      const qs = new URLSearchParams();
      if (tagFilter.trim()) qs.set("tag", tagFilter.trim());
      if (categoryFilter && categoryFilter !== "all") qs.set("category", categoryFilter);
      if (languageFilter) qs.set("language", languageFilter);
      const qstr = qs.toString();
      return api<{ items: SavedRef[]; tags: string[]; bands?: SavedBand[] }>(
        `/reference-library${qstr ? `?${qstr}` : ""}`,
      );
    },
  });

  const saveBatch = useMutation({
    mutationFn: (payload: {
      items: { url: string; title: string; asset_id?: string }[];
      tags: string[];
      search_query: string;
    }) =>
      api<{ saved: SavedRef[]; failed: { url: string; error: string }[] }>(
        "/reference-library/save",
        {
          method: "POST",
          body: JSON.stringify(payload),
        },
      ),
    onSuccess: (res) => {
      cache.invalidateQueries({ queryKey: ["reference-library"] });
      setSaveModalOpen(false);
      setSelectedUrls({});
      setExtraTags("");
      setSaveNotice(
        `Saved ${res.saved.length} reference ${res.saved.length === 1 ? "image" : "images"}` +
        (res.failed.length ? ` (${res.failed.length} could not be downloaded)` : "") +
        ". Production image generation will automatically match them by tag!",
      );
    },
  });

  const uploadLocal = useMutation({
    mutationFn: async ({ file, tags }: { file: File; tags: string }) => {
      const st = useStudio.getState();
      const res = await fetch(
        `/api/v1/reference-library/upload?filename=${encodeURIComponent(file.name || "reference.png")}&tags=${encodeURIComponent(tags)}`,
        {
          method: "POST",
          headers: {
            "Content-Type": file.type || "application/octet-stream",
            ...(st.workspace ? { "X-Workspace-ID": st.workspace } : {}),
            "X-CSRF-Token": st.csrf,
          },
          body: file,
        },
      );
      if (!res.ok) {
        const err = await res.json().catch(() => ({ detail: "Upload failed" }));
        throw new Error(typeof err.detail === "string" ? err.detail : "Upload failed");
      }
      return res.json();
    },
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["reference-library"] });
      setSaveNotice("Uploaded reference image with tags.");
    },
  });

  const deleteBand = useMutation({
    mutationFn: (bandId: string) =>
      api<{ deleted_band: string; deleted_refs: number }>(`/reference-library/bands/${bandId}`, {
        method: "DELETE",
      }),
    onSuccess: (res) => {
      cache.invalidateQueries({ queryKey: ["reference-library"] });
      cache.invalidateQueries({ queryKey: ["performers"] });
      cache.invalidateQueries({ queryKey: ["performers-concert"] });
      setSaveNotice(`Deleted band "${res.deleted_band}" and ${res.deleted_refs} character image(s).`);
    },
  });

  const clearAllRefs = useMutation({
    mutationFn: (includeBands: boolean) =>
      api<{ deleted_refs: number; deleted_bands: number }>(
        `/reference-library/clear-all?include_bands=${includeBands ? "true" : "false"}`,
        { method: "DELETE" },
      ),
    onSuccess: (res, includeBands) => {
      cache.invalidateQueries({ queryKey: ["reference-library"] });
      cache.invalidateQueries({ queryKey: ["performers"] });
      cache.invalidateQueries({ queryKey: ["performers-concert"] });
      setSaveNotice(
        includeBands
          ? `Deleted ${res.deleted_bands} saved band(s) and ${res.deleted_refs} reference character(s).`
          : `Deleted all ${res.deleted_refs} reference character(s).`,
      );
    },
  });

  const recreateRef = useMutation({
    mutationFn: (payload: { id: string; prompt_tweak: string; gender: "auto" | "male" | "female" }) =>
      api<{ recreated: boolean; item: SavedRef }>(`/reference-library/${payload.id}/recreate`, {
        method: "POST",
        body: JSON.stringify({ prompt_tweak: payload.prompt_tweak, gender: payload.gender }),
      }),
    onSuccess: (_res, vars) => {
      setCacheBusters((prev) => ({ ...prev, [vars.id]: Date.now() }));
      setRecreatingId(null);
      setRecreateTweak("");
      cache.invalidateQueries({ queryKey: ["reference-library"] });
      setSaveNotice("Recreated character image in Reference Library.");
    },
  });

  const updateTags = useMutation({
    mutationFn: ({ id, tags }: { id: string; tags: string[] }) =>
      api(`/reference-library/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ tags }),
      }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["reference-library"] });
      setEditingId(null);
    },
  });

  const removeRef = useMutation({
    mutationFn: (id: string) =>
      api(`/reference-library/${id}`, { method: "DELETE" }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["reference-library"] });
    },
  });

  const [extractingId, setExtractingId] = useState<string | null>(null);
  const extractPortraits = useMutation({
    mutationFn: (id: string) => {
      setExtractingId(id);
      return api<{ created: SavedRef[] }>(`/reference-library/${id}/extract-portraits`, {
        method: "POST",
      });
    },
    onSuccess: (res) => {
      setExtractingId(null);
      cache.invalidateQueries({ queryKey: ["reference-library"] });
      setSaveNotice(
        `Extracted ${res.created.length} clean studio reference ${res.created.length === 1 ? "portrait" : "portraits"} (face + full-body standing) and saved to your Reference Library!`,
      );
    },
    onError: () => {
      setExtractingId(null);
    },
  });

  const selectedList = Object.values(selectedUrls);

  const toggleSelect = (item: SearchResult) => {
    setSelectedUrls((prev) => {
      const next = { ...prev };
      if (next[item.url]) {
        delete next[item.url];
      } else {
        next[item.url] = item;
      }
      return next;
    });
  };

  const openSaveModal = () => {
    setPrimaryTag(activeQuery || queryInput);
    setExtraTags("");
    setSaveModalOpen(true);
  };

  return (
    <div style={{ display: "grid", gap: "1.1rem" }}>
      <PageHeading
        eyebrow="REFERENCE IMAGE LIBRARY"
        title="Search & Tag Reference Images"
        description="Search internet images, save & tag your favorites (e.g. Shirdi Sai Baba, Lord Ganesha, temple sanctums). Production image generation automatically matches saved images by tag for authentic likeness."
      />

      {/* Section 1: Internet Search */}
      <section className="panel" style={{ display: "grid", gap: "0.85rem" }}>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            flexWrap: "wrap",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
            <Globe size={18} />
            <h2 style={{ margin: 0 }}>Search studio &amp; internet images</h2>
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
            <input
              type="text"
              placeholder="Tags for local upload (e.g. Shirdi Sai Baba)"
              value={uploadTags}
              onChange={(e) => setUploadTags(e.target.value)}
              style={{ width: "260px", margin: 0, fontSize: "0.85rem" }}
            />
            <label
              className="button button-outline"
              style={{
                cursor: "pointer",
                margin: 0,
                display: "inline-flex",
                alignItems: "center",
                gap: "0.35rem",
              }}
            >
              <Upload size={14} />
              {uploadLocal.isPending ? "Uploading..." : "Upload local photo"}
              <input
                type="file"
                accept=".png,.jpg,.jpeg,.webp,image/*"
                style={{ display: "none" }}
                disabled={uploadLocal.isPending}
                onChange={(e) => {
                  const f = e.target.files?.[0];
                  if (!f) return;
                  const chosenTags =
                    uploadTags.trim() ||
                    window.prompt("Enter tag(s) for this image (comma-separated):", activeQuery || "Shirdi Sai Baba") ||
                    "";
                  if (chosenTags.trim()) {
                    uploadLocal.mutate({ file: f, tags: chosenTags.trim() });
                  }
                  e.target.value = "";
                }}
              />
            </label>
          </div>
        </div>

        <form
          onSubmit={(e) => {
            e.preventDefault();
            const q = queryInput.trim();
            if (q.length >= 2) {
              setSelectedUrls({});
              setSaveNotice("");
              setSearchPage(1);
              setActiveQuery(q);
            }
          }}
          style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}
        >
          <input
            type="text"
            value={queryInput}
            onChange={(e) => setQueryInput(e.target.value)}
            placeholder="e.g. Shirdi Sai Baba Samadhi Mandir murti, Tirupati Balaji, Lord Ganesha..."
            style={{ flex: 1, minWidth: "260px", margin: 0 }}
            required
          />
          <Button type="submit" disabled={search.isFetching || queryInput.trim().length < 2}>
            {search.isFetching ? <Loader2 size={15} className="spin" /> : <Search size={15} />}
            {search.isFetching ? "Searching..." : "Search images"}
          </Button>
        </form>

        <ErrorNotice error={search.error || saveBatch.error || uploadLocal.error} />

        {saveNotice && (
          <div
            role="status"
            style={{
              padding: "0.6rem 0.8rem",
              borderRadius: "8px",
              background: "rgba(38, 125, 58, 0.1)",
              border: "1px solid rgba(38, 125, 58, 0.3)",
              fontSize: "0.88rem",
            }}
          >
            {saveNotice}
          </div>
        )}

        {selectedList.length > 0 && (
          <div
            style={{
              display: "flex",
              alignItems: "center",
              justifyContent: "space-between",
              gap: "0.75rem",
              padding: "0.65rem 0.85rem",
              borderRadius: "8px",
              background: "rgba(92, 138, 36, 0.12)",
              border: "1px solid rgba(92, 138, 36, 0.35)",
              flexWrap: "wrap",
            }}
          >
            <strong>
              {selectedList.length} {selectedList.length === 1 ? "image" : "images"} selected
            </strong>
            <div style={{ display: "flex", gap: "0.5rem" }}>
              <Button variant="outline" onClick={() => setSelectedUrls({})}>
                Clear selection
              </Button>
              <Button onClick={openSaveModal}>
                <Save size={14} />
                Save &amp; Tag selected ({selectedList.length})
              </Button>
            </div>
          </div>
        )}

        {search.data && (
          <>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.75rem", flexWrap: "wrap" }}>
              <p style={{ margin: 0, fontSize: "0.84rem", opacity: 0.78 }}>
                Page <strong>{searchPage}</strong> · Showing{" "}
                {search.data.local_count ? (
                  <>
                    <strong>{search.data.local_count} studio generated</strong> +{" "}
                    {Math.max(0, search.data.results.length - search.data.local_count)} internet
                  </>
                ) : (
                  search.data.results.length
                )}{" "}
                results for <strong>{search.data.query}</strong> — select images across any pages, then click <strong>Save &amp; Tag</strong>.
              </p>
              <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
                <Button variant="outline" disabled={searchPage <= 1 || search.isFetching} onClick={() => setSearchPage((p) => Math.max(1, p - 1))}>
                  Previous page
                </Button>
                <span style={{ fontSize: "0.84rem", fontWeight: 600 }}>Page {searchPage}</span>
                <Button variant="outline" disabled={!search.data.has_more || search.isFetching} onClick={() => setSearchPage((p) => p + 1)}>
                  Next page
                </Button>
              </div>
            </div>
            <div
              style={{
                display: "grid",
                gridTemplateColumns: "repeat(auto-fill, minmax(185px, 1fr))",
                gap: "0.7rem",
              }}
            >
              {search.data.results.map((item) => {
                const isSel = Boolean(selectedUrls[item.url]);
                const local = isLocalResult(item);
                return (
                  <div
                    key={item.url}
                    style={{
                      position: "relative",
                      borderRadius: "10px",
                      overflow: "hidden",
                      border: isSel ? "3px solid #5c8a24" : local ? "1px solid rgba(92,138,36,0.45)" : "1px solid rgba(0,0,0,0.12)",
                      background: "#fff",
                      display: "grid",
                      gridTemplateRows: "auto 1fr",
                    }}
                  >
                    {local && (
                      <span
                        style={{
                          position: "absolute",
                          top: "6px",
                          left: "6px",
                          zIndex: 2,
                          padding: "0.14rem 0.45rem",
                          borderRadius: "999px",
                          fontSize: "0.68rem",
                          fontWeight: 700,
                          background: "rgba(38, 125, 58, 0.92)",
                          color: "#fff",
                          pointerEvents: "none",
                        }}
                      >
                        Studio generated
                      </span>
                    )}
                    <button
                      type="button"
                      title="Click to open popup & full screen"
                      onClick={() => setPreviewItem({ kind: "search", item })}
                      style={{ padding: 0, border: "none", background: "none", cursor: "zoom-in", display: "block", width: "100%" }}
                    >
                      {local ? (
                        <ProtectedThumb url={item.thumbnail_url} alt={item.title} />
                      ) : (
                        <img
                          src={`/api/v1/reference-library/proxy?url=${encodeURIComponent(item.thumbnail_url || item.url)}`}
                          alt={item.title}
                          loading="lazy"
                          referrerPolicy="no-referrer"
                          style={{
                            width: "100%",
                            aspectRatio: "4 / 3",
                            objectFit: "cover",
                            display: "block",
                            background: "rgba(0,0,0,0.05)",
                          }}
                        />
                      )}
                    </button>
                    <div style={{ padding: "0.4rem 0.5rem", display: "grid", gap: "0.35rem" }}>
                      <div
                        style={{
                          fontSize: "0.78rem",
                          whiteSpace: "nowrap",
                          overflow: "hidden",
                          textOverflow: "ellipsis",
                        }}
                        title={item.title}
                      >
                        {item.title}
                      </div>
                      <Button
                        type="button"
                        variant={isSel ? "default" : "outline"}
                        onClick={() => toggleSelect(item)}
                        style={{ padding: "0.22rem 0.5rem", fontSize: "0.75rem", width: "100%", justifyContent: "center" }}
                      >
                        {isSel && <Check size={12} />}
                        {isSel ? "Selected" : "Select"}
                      </Button>
                    </div>
                  </div>
                );
              })}
            </div>
            <div style={{ display: "flex", alignItems: "center", justifyContent: "center", gap: "0.6rem", marginTop: "0.25rem" }}>
              <Button variant="outline" disabled={searchPage <= 1 || search.isFetching} onClick={() => setSearchPage((p) => Math.max(1, p - 1))}>
                Previous page
              </Button>
              <span style={{ fontSize: "0.86rem", fontWeight: 600 }}>Page {searchPage}</span>
              <Button variant="outline" disabled={!search.data.has_more || search.isFetching} onClick={() => setSearchPage((p) => p + 1)}>
                Next page
              </Button>
            </div>
          </>
        )}
      </section>

      {/* Section 2: Saved Reference Library */}
      <section className="panel" style={{ display: "grid", gap: "0.85rem" }}>
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            flexWrap: "wrap",
          }}
        >
          <div>
            <h2 style={{ margin: 0 }}>
              Saved Reference Library ({saved.data?.items.length ?? 0})
            </h2>
            <p style={{ margin: "0.2rem 0 0", fontSize: "0.84rem", opacity: 0.78 }}>
              Automatically matched by tag when generating images in your song workflow (e.g. deity name <strong>Shri Shirdi Sai Baba</strong> matches tag <strong>shirdi sai baba</strong>).
            </p>
          </div>
          <div style={{ display: "flex", gap: "0.45rem", alignItems: "center", flexWrap: "wrap" }}>
            <select
              aria-label="Filter by category"
              value={categoryFilter}
              onChange={(e) => setCategoryFilter(e.target.value)}
              style={{ width: "auto", margin: 0, fontSize: "0.8rem" }}
            >
              <option value="all">Category: All</option>
              <option value="bands">Bands &amp; Band Members</option>
              <option value="characters">Character Images</option>
              <option value="male">Male Characters</option>
              <option value="female">Female Characters</option>
              <option value="animal">Animals &amp; Creatures</option>
              <option value="assets">Locations &amp; Assets</option>
              <option value="spiritual">Spiritual / Deities</option>
              <option value="turnarounds">4-Pose Turnarounds</option>
              <option value="collages">Band Collages / Stage</option>
            </select>
            <select
              aria-label="Filter by language"
              value={languageFilter}
              onChange={(e) => setLanguageFilter(e.target.value)}
              style={{ width: "auto", margin: 0, fontSize: "0.8rem" }}
            >
              <option value="">Language: All</option>
              <option value="te">Telugu</option>
              <option value="hi">Hindi</option>
              <option value="ta">Tamil</option>
              <option value="kn">Kannada</option>
              <option value="ml">Malayalam</option>
              <option value="sa">Sanskrit</option>
              <option value="en">English</option>
              <option value="pa">Punjabi</option>
              <option value="bn">Bengali</option>
              <option value="mr">Marathi</option>
              <option value="es">Spanish</option>
            </select>
            <input
              type="text"
              placeholder="Search by tag, name, or band..."
              value={tagFilter}
              onChange={(e) => setTagFilter(e.target.value)}
              style={{ width: "210px", margin: 0 }}
            />
            <Button
              variant="outline"
              disabled={clearAllRefs.isPending}
              onClick={() => {
                if (window.confirm("Delete ALL reference character images from the Reference Library?")) {
                  clearAllRefs.mutate(false);
                }
              }}
              style={{ padding: "0.35rem 0.65rem", fontSize: "0.78rem", color: "#b91c1c", borderColor: "#fca5a5" }}
            >
              <Trash2 size={13} />
              Delete All Characters
            </Button>
            <Button
              variant="outline"
              disabled={clearAllRefs.isPending}
              onClick={() => {
                if (
                  window.confirm(
                    "Delete ALL saved Bands/Members AND ALL Reference Library characters? You will start fresh.",
                  )
                ) {
                  clearAllRefs.mutate(true);
                }
              }}
              style={{ padding: "0.35rem 0.65rem", fontSize: "0.78rem", color: "#991b1b", borderColor: "#f87171", background: "#fef2f2" }}
            >
              <Trash2 size={13} />
              Delete All Bands &amp; Characters
            </Button>
          </div>
        </div>

        {(saved.data?.bands?.length ?? 0) > 0 && (
          <div style={{ display: "grid", gap: "0.45rem", padding: "0.65rem 0.75rem", borderRadius: 10, background: "#f8fafc", border: "1px solid #e2e8f0" }}>
            <div style={{ fontSize: "0.8rem", fontWeight: 700, color: "#0f172a" }}>
              🎸 Saved Bands ({saved.data?.bands?.length}) — click a band to filter or delete the whole band + all its characters
            </div>
            <div style={{ display: "flex", gap: "0.55rem", flexWrap: "wrap" }}>
              {saved.data?.bands?.map((b) => (
                <div
                  key={b.id}
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "0.55rem",
                    padding: "0.45rem 0.65rem",
                    borderRadius: 9,
                    background: "#fff",
                    border: tagFilter.toLowerCase() === b.name.toLowerCase() ? "1.5px solid #5c8a24" : "1px solid #cbd5e1",
                  }}
                >
                  <button
                    type="button"
                    onClick={() => setTagFilter(tagFilter.toLowerCase() === b.name.toLowerCase() ? "" : b.name)}
                    style={{ border: "none", background: "none", padding: 0, cursor: "pointer", textAlign: "left" }}
                  >
                    <div style={{ fontSize: "0.82rem", fontWeight: 700, color: "#111827" }}>
                      {b.name}
                      {b.languages.length > 0 && (
                        <span style={{ marginLeft: "0.35rem", fontSize: "0.7rem", fontWeight: 600, color: "#475569" }}>
                          ({b.languages.join(", ")})
                        </span>
                      )}
                    </div>
                    <div style={{ fontSize: "0.71rem", color: "#4b5563" }}>
                      {b.members.map((m) => m.name).join(", ") || "No members"} · {b.ref_count} ref images
                    </div>
                  </button>
                  <button
                    type="button"
                    disabled={deleteBand.isPending}
                    title={`Delete band "${b.name}" and all its character images`}
                    onClick={() => {
                      if (
                        window.confirm(
                          `Delete whole band "${b.name}" (${b.members.length} members) AND all ${b.ref_count} of its Reference Library images?`,
                        )
                      ) {
                        deleteBand.mutate(b.id);
                      }
                    }}
                    style={{
                      display: "inline-flex",
                      alignItems: "center",
                      gap: "0.25rem",
                      border: "1px solid #fca5a5",
                      background: "#fef2f2",
                      color: "#b91c1c",
                      borderRadius: 7,
                      padding: "0.25rem 0.5rem",
                      fontSize: "0.72rem",
                      fontWeight: 600,
                      cursor: "pointer",
                    }}
                  >
                    <Trash2 size={12} />
                    Delete Band
                  </button>
                </div>
              ))}
            </div>
          </div>
        )}

        {(saved.data?.tags?.length ?? 0) > 0 && (
          <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
            <button
              type="button"
              className="badge"
              onClick={() => setTagFilter("")}
              style={{
                cursor: "pointer",
                border: !tagFilter ? "1px solid #5c8a24" : "1px solid rgba(0,0,0,0.12)",
                background: !tagFilter ? "rgba(92,138,36,0.14)" : undefined,
              }}
            >
              All
            </button>
            {saved.data?.tags.map((t) => (
              <button
                key={t}
                type="button"
                className="badge"
                onClick={() => setTagFilter(tagFilter === t ? "" : t)}
                style={{
                  cursor: "pointer",
                  border: tagFilter === t ? "1px solid #5c8a24" : "1px solid rgba(0,0,0,0.12)",
                  background: tagFilter === t ? "rgba(92,138,36,0.14)" : undefined,
                }}
              >
                <Tag size={11} style={{ marginRight: "0.25rem", verticalAlign: "-1px" }} />
                {t}
              </button>
            ))}
          </div>
        )}

        <ErrorNotice error={saved.error || updateTags.error || removeRef.error || clearAllRefs.error || recreateRef.error || deleteBand.error} />

        {(saved.data?.items.length ?? 0) === 0 ? (
          <p style={{ margin: 0, opacity: 0.75 }}>
            No saved reference images yet. Search above, select images, and click <strong>Save &amp; Tag</strong>.
          </p>
        ) : (
          <div
            style={{
              display: "grid",
              gridTemplateColumns: "repeat(auto-fill, minmax(215px, 1fr))",
              gap: "0.85rem",
            }}
          >
            {saved.data?.items.map((item) => (
              <div
                key={item.id}
                style={{
                  borderRadius: "10px",
                  overflow: "hidden",
                  border: "1px solid rgba(0,0,0,0.12)",
                  background: "#fff",
                  display: "grid",
                  gridTemplateRows: "auto 1fr",
                }}
              >
                <button
                  type="button"
                  title="Click to open popup & full screen"
                  onClick={() => setPreviewItem({ kind: "saved", item })}
                  style={{ padding: 0, border: "none", background: "none", cursor: "zoom-in", display: "block", width: "100%" }}
                >
                  <ProtectedThumb
                    url={
                      cacheBusters[item.id]
                        ? `${item.preview_url}${item.preview_url.includes("?") ? "&" : "?"}v=${cacheBusters[item.id]}`
                        : item.preview_url
                    }
                    alt={item.title}
                  />
                </button>
                <div style={{ padding: "0.55rem 0.65rem", display: "grid", gap: "0.45rem" }}>
                  <div
                    style={{
                      fontSize: "0.84rem",
                      fontWeight: 600,
                      whiteSpace: "nowrap",
                      overflow: "hidden",
                      textOverflow: "ellipsis",
                    }}
                    title={item.title}
                  >
                    {item.title}
                  </div>
                  {editingId === item.id ? (
                    <div style={{ display: "grid", gap: "0.35rem" }}>
                      <input
                        type="text"
                        value={editingTagsText}
                        onChange={(e) => setEditingTagsText(e.target.value)}
                        placeholder="comma-separated tags"
                        style={{ margin: 0, fontSize: "0.8rem" }}
                      />
                      <div style={{ display: "flex", gap: "0.35rem" }}>
                        <Button
                          disabled={updateTags.isPending}
                          onClick={() =>
                            updateTags.mutate({
                              id: item.id,
                              tags: editingTagsText
                                .split(",")
                                .map((s) => s.trim())
                                .filter(Boolean),
                            })
                          }
                          style={{ padding: "0.25rem 0.55rem", fontSize: "0.78rem" }}
                        >
                          Save
                        </Button>
                        <Button
                          variant="outline"
                          onClick={() => setEditingId(null)}
                          style={{ padding: "0.25rem 0.55rem", fontSize: "0.78rem" }}
                        >
                          Cancel
                        </Button>
                      </div>
                    </div>
                  ) : (
                    <>
                      <div style={{ display: "flex", gap: "0.3rem", flexWrap: "wrap" }}>
                        {item.tags.map((t) => (
                          <span key={t} className="badge" style={{ fontSize: "0.73rem" }}>
                            {t}
                          </span>
                        ))}
                      </div>
                      {recreatingId === item.id && (
                        <div style={{ display: "grid", gap: "0.35rem", padding: "0.45rem", borderRadius: 8, background: "#f8fafc", border: "1px solid #cbd5e1" }}>
                          <div style={{ display: "flex", gap: "0.3rem", alignItems: "center" }}>
                            <select
                              aria-label="Gender lock"
                              value={recreateGender}
                              onChange={(e) => setRecreateGender(e.target.value as "auto" | "male" | "female")}
                              style={{ margin: 0, fontSize: "0.74rem", padding: "0.22rem 0.35rem", width: "auto" }}
                            >
                              <option value="auto">Gender: Auto</option>
                              <option value="female">Female</option>
                              <option value="male">Male</option>
                            </select>
                            <input
                              type="text"
                              value={recreateTweak}
                              onChange={(e) => setRecreateTweak(e.target.value)}
                              placeholder="Optional tweak (outfit, age, instrument)..."
                              style={{ margin: 0, fontSize: "0.74rem", flex: 1, minWidth: 0 }}
                            />
                          </div>
                          <div style={{ display: "flex", gap: "0.35rem" }}>
                            <Button
                              disabled={recreateRef.isPending}
                              onClick={() =>
                                recreateRef.mutate({
                                  id: item.id,
                                  prompt_tweak: recreateTweak.trim(),
                                  gender: recreateGender,
                                })
                              }
                              style={{ padding: "0.22rem 0.55rem", fontSize: "0.75rem" }}
                            >
                              {recreateRef.isPending ? "Recreating..." : "Recreate Now"}
                            </Button>
                            <Button
                              variant="outline"
                              onClick={() => setRecreatingId(null)}
                              style={{ padding: "0.22rem 0.55rem", fontSize: "0.75rem" }}
                            >
                              Cancel
                            </Button>
                          </div>
                        </div>
                      )}
                      <div style={{ display: "flex", gap: "0.4rem", marginTop: "0.15rem", flexWrap: "wrap" }}>
                        <Button
                          variant="outline"
                          disabled={recreateRef.isPending}
                          onClick={() => {
                            setRecreatingId(recreatingId === item.id ? null : item.id);
                            setRecreateGender("auto");
                            setRecreateTweak("");
                          }}
                          title="Recreate this character image in place"
                          style={{ padding: "0.25rem 0.5rem", fontSize: "0.76rem" }}
                        >
                          <RefreshCw size={12} />
                          Recreate
                        </Button>
                        {!item.tags.includes("studio-portrait") && (
                          <Button
                            variant="outline"
                            disabled={extractPortraits.isPending}
                            onClick={() => extractPortraits.mutate(item.id)}
                            title="Create 2 clean plain-gray studio references (close-up face + full-body standing) from this photo"
                            style={{ padding: "0.25rem 0.5rem", fontSize: "0.76rem" }}
                          >
                            <Sparkles size={12} />
                            {extractPortraits.isPending && extractingId === item.id
                              ? "Extracting (~10s)..."
                              : "Extract portraits"}
                          </Button>
                        )}
                        <Button
                          variant="outline"
                          onClick={() => {
                            setEditingId(item.id);
                            setEditingTagsText(item.tags.join(", "));
                          }}
                          style={{ padding: "0.25rem 0.5rem", fontSize: "0.76rem" }}
                        >
                          <Edit3 size={12} />
                          Edit tags
                        </Button>
                        <Button
                          variant="outline"
                          disabled={removeRef.isPending}
                          onClick={() => {
                            if (window.confirm("Remove this reference image?")) {
                              removeRef.mutate(item.id);
                            }
                          }}
                          style={{
                            padding: "0.25rem 0.5rem",
                            fontSize: "0.76rem",
                            color: "#9c1f1f",
                            borderColor: "rgba(180,35,35,0.35)",
                          }}
                        >
                          <Trash2 size={12} />
                          Delete
                        </Button>
                      </div>
                    </>
                  )}
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Image Lightbox Popup with Full Screen */}
      {previewItem && (
        <div
          ref={lightboxRef}
          role="dialog"
          aria-modal="true"
          onClick={() => setPreviewItem(null)}
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 1100,
            background: "rgba(10, 12, 16, 0.88)",
            display: "grid",
            placeItems: "center",
            padding: "1rem",
          }}
        >
          <div
            onClick={(e) => e.stopPropagation()}
            style={{
              width: isFullscreen ? "100%" : "min(1060px, 96vw)",
              maxHeight: "94vh",
              background: "#12151a",
              color: "#fff",
              borderRadius: isFullscreen ? 0 : "12px",
              overflow: "hidden",
              display: "grid",
              gridTemplateRows: "auto 1fr",
              border: "1px solid rgba(255,255,255,0.14)",
            }}
          >
            <div
              style={{
                display: "flex",
                alignItems: "center",
                justifyContent: "space-between",
                gap: "0.75rem",
                padding: "0.65rem 0.9rem",
                borderBottom: "1px solid rgba(255,255,255,0.12)",
                flexWrap: "wrap",
              }}
            >
              <strong style={{ fontSize: "0.9rem", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap", maxWidth: "55%" }}>
                {previewItem.item.title}
              </strong>
              <div style={{ display: "flex", gap: "0.45rem", alignItems: "center" }}>
                {previewItem.kind === "search" && (
                  <Button
                    variant={selectedUrls[previewItem.item.url] ? "default" : "outline"}
                    onClick={() => toggleSelect(previewItem.item)}
                    style={{ padding: "0.3rem 0.65rem", fontSize: "0.82rem" }}
                  >
                    {selectedUrls[previewItem.item.url] && <Check size={14} />}
                    {selectedUrls[previewItem.item.url] ? "Selected" : "Select for tag"}
                  </Button>
                )}
                <Button
                  variant="outline"
                  onClick={toggleFullscreen}
                  style={{ padding: "0.3rem 0.65rem", fontSize: "0.82rem", background: "#fff", color: "#111" }}
                >
                  {isFullscreen ? <Minimize2 size={14} /> : <Maximize2 size={14} />}
                  {isFullscreen ? "Exit full screen" : "Full screen"}
                </Button>
                <Button
                  variant="outline"
                  onClick={() => setPreviewItem(null)}
                  style={{ padding: "0.3rem 0.65rem", fontSize: "0.82rem", background: "#fff", color: "#111" }}
                >
                  <X size={14} />
                  Close
                </Button>
              </div>
            </div>
            <div style={{ padding: "0.75rem", display: "grid", placeItems: "center", overflow: "auto", background: "#0b0d10" }}>
              {previewItem.kind === "search" ? (
                isLocalResult(previewItem.item) ? (
                  <ProtectedThumb url={previewItem.item.thumbnail_url} alt={previewItem.item.title} full />
                ) : (
                  <img
                    src={`/api/v1/reference-library/proxy?url=${encodeURIComponent(previewItem.item.url)}`}
                    alt={previewItem.item.title}
                    referrerPolicy="no-referrer"
                    style={{ maxWidth: "100%", maxHeight: "82vh", objectFit: "contain", display: "block" }}
                  />
                )
              ) : (
                <ProtectedThumb url={previewItem.item.preview_url} alt={previewItem.item.title} full />
              )}
            </div>
          </div>
        </div>
      )}

      {/* Save & Tag Modal */}
      {saveModalOpen && (
        <div
          role="dialog"
          aria-modal="true"
          style={{
            position: "fixed",
            inset: 0,
            zIndex: 1000,
            background: "rgba(0,0,0,0.55)",
            display: "grid",
            placeItems: "center",
            padding: "1rem",
          }}
        >
          <div
            className="panel"
            style={{
              width: "min(560px, 100%)",
              maxHeight: "90vh",
              overflow: "auto",
              display: "grid",
              gap: "0.85rem",
              background: "#fff",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between" }}>
              <h3 style={{ margin: 0 }}>
                Save &amp; Tag {selectedList.length} {selectedList.length === 1 ? "image" : "images"}
              </h3>
              <button
                type="button"
                aria-label="Close"
                onClick={() => setSaveModalOpen(false)}
                style={{ background: "none", border: "none", cursor: "pointer", padding: "0.25rem" }}
              >
                <X size={18} />
              </button>
            </div>

            <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
              {selectedList.map((s) =>
                isLocalResult(s) ? (
                  <ProtectedThumb key={s.url} url={s.thumbnail_url} alt={s.title} compact />
                ) : (
                  <img
                    key={s.url}
                    src={`/api/v1/reference-library/proxy?url=${encodeURIComponent(s.thumbnail_url || s.url)}`}
                    alt={s.title}
                    referrerPolicy="no-referrer"
                    style={{
                      width: "76px",
                      height: "58px",
                      objectFit: "cover",
                      borderRadius: "6px",
                      border: "1px solid rgba(0,0,0,0.12)",
                    }}
                  />
                ),
              )}
            </div>

            <label style={{ margin: 0 }}>
              Primary tag (from your search)
              <input
                type="text"
                value={primaryTag}
                onChange={(e) => setPrimaryTag(e.target.value)}
                placeholder="e.g. Shirdi Sai Baba"
                required
              />
            </label>

            <label style={{ margin: 0 }}>
              Additional tags (optional, comma-separated)
              <input
                type="text"
                value={extraTags}
                onChange={(e) => setExtraTags(e.target.value)}
                placeholder="e.g. sai baba, shirdi, murti, samadhi mandir"
              />
              <small style={{ opacity: 0.75 }}>
                Production image generation automatically matches your deity name or theme against these tags.
              </small>
            </label>

            <ErrorNotice error={saveBatch.error} />

            <div style={{ display: "flex", justifyContent: "flex-end", gap: "0.5rem" }}>
              <Button variant="outline" onClick={() => setSaveModalOpen(false)}>
                Cancel
              </Button>
              <Button
                disabled={saveBatch.isPending || !primaryTag.trim()}
                onClick={() => {
                  const tags = [
                    primaryTag.trim(),
                    ...extraTags
                      .split(",")
                      .map((s) => s.trim())
                      .filter(Boolean),
                  ];
                  saveBatch.mutate({
                    items: selectedList.map((s) => ({
                      url: s.url,
                      title: s.title,
                      ...(s.asset_id ? { asset_id: s.asset_id } : {}),
                    })),
                    tags,
                    search_query: primaryTag.trim(),
                  });
                }}
              >
                <Save size={14} />
                {saveBatch.isPending ? "Downloading & saving..." : `Save ${selectedList.length} images`}
              </Button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
