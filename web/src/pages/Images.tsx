import { useEffect, useMemo, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import {
  Image as ImageIcon,
  Maximize2,
  Plus,
  Search,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { api, useStudio, type Page, type Performer } from "../api";
import { Button, Dialog, ErrorNotice, PageHeading } from "../components/ui";
import { WorkspaceBudget } from "../components/WorkspaceBudget";
import { SearchableChoice } from "../components/SearchableChoice";
import { cultureChoices, languageChoices } from "../components/artistChoices";

export type StudioImage = {
  id: string;
  title: string;
  batch_id?: string | null;
  batch_name?: string;
  style: string;
  genre: string;
  language?: string;
  culture?: string;
  country?: string;
  region?: string;
  source: string;
  status: string;
  prompt: string;
  asset_id: string | null;
  performer_id: string | null;
  error: string | null;
  estimate_microusd: number;
  actual_microusd: number | null;
  preview_url: string | null;
  created_at: string;
};

export const STUDIO_IMAGE_STYLES = [
  { value: "realistic", label: "Realistic" },
  { value: "anime", label: "Anime" },
  { value: "cartoon", label: "Cartoon" },
  { value: "artistic", label: "Artistic / Painterly" },
  { value: "colorful", label: "Colorful / Vibrant" },
  { value: "watercolor", label: "Watercolor" },
  { value: "3d", label: "3D Render" },
  { value: "custom", label: "Custom" },
] as const;

export const STUDIO_IMAGE_GENRES = [
  { value: "romance", label: "Romance" },
  { value: "spiritual_devotional", label: "Spiritual / Devotional" },
  { value: "nature", label: "Nature" },
  { value: "celebration", label: "Celebration / Festive" },
  { value: "fantasy", label: "Fantasy" },
  { value: "melancholy", label: "Soulful / Melancholy" },
  { value: "inspirational", label: "Inspirational" },
  { value: "adventure", label: "Adventure" },
  { value: "family", label: "Family" },
  { value: "friendship", label: "Friendship" },
  { value: "custom", label: "Custom" },
] as const;

export const OVERLAY_POSITIONS = [
  { value: "bottom_right", label: "Bottom right" },
  { value: "bottom_left", label: "Bottom left" },
  { value: "bottom_center", label: "Bottom center" },
  { value: "top_right", label: "Top right" },
  { value: "top_left", label: "Top left" },
] as const;

export const OVERLAY_STYLES = [
  { value: "clean_modern", label: "Clean modern" },
  { value: "cinematic_gold", label: "Cinematic gold" },
  { value: "soft_glow", label: "Soft glow" },
] as const;

function labelOf(
  list: readonly { value: string; label: string }[],
  value: string,
) {
  return list.find((x) => x.value === value)?.label || value;
}

export function useStudioImageBlob(previewUrl?: string | null) {
  const workspace = useStudio((s) => s.workspace);
  const [url, setUrl] = useState("");
  useEffect(() => {
    if (!previewUrl) {
      setUrl("");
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
        setUrl(local);
      })
      .catch(() => {});
    return () => {
      controller.abort();
      if (local) URL.revokeObjectURL(local);
    };
  }, [previewUrl, workspace]);
  return url;
}

export function TitleOverlayPreview({
  src,
  alt,
  title,
  subtitle,
  position,
  style,
  onClick,
}: {
  src: string;
  alt: string;
  title: string;
  subtitle: string;
  position: string;
  style: string;
  onClick?: () => void;
}) {
  const posStyle: React.CSSProperties =
    position === "bottom_left"
      ? { bottom: "6%", left: "4%", textAlign: "left" }
      : position === "bottom_center"
        ? {
            bottom: "6%",
            left: "50%",
            transform: "translateX(-50%)",
            textAlign: "center",
          }
        : position === "top_right"
          ? { top: "6%", right: "4%", textAlign: "right" }
          : position === "top_left"
            ? { top: "6%", left: "4%", textAlign: "left" }
            : { bottom: "6%", right: "4%", textAlign: "right" };

  const titleColor =
    style === "cinematic_gold"
      ? "#F7D98A"
      : style === "soft_glow"
        ? "#FFFDF6"
        : "#FFFFFF";
  const textShadow =
    style === "soft_glow"
      ? "0 0 14px rgba(255,236,179,0.75), 0 2px 6px rgba(0,0,0,0.8)"
      : "0 2px 8px rgba(0,0,0,0.85)";

  return (
    <div
      onClick={onClick}
      style={{
        position: "relative",
        width: "100%",
        aspectRatio: "16 / 9",
        borderRadius: "10px",
        overflow: "hidden",
        background: "#121412",
        cursor: onClick ? "zoom-in" : "default",
      }}
    >
      <img
        src={src}
        alt={alt}
        style={{
          width: "100%",
          height: "100%",
          objectFit: "cover",
          display: "block",
        }}
      />
      {title.trim() && (
        <div
          style={{
            position: "absolute",
            ...posStyle,
            padding: "0.45rem 0.85rem",
            borderRadius: "10px",
            background: "rgba(8, 10, 14, 0.48)",
            backdropFilter: "blur(4px)",
            maxWidth: "85%",
            pointerEvents: "none",
          }}
        >
          <div
            style={{
              color: titleColor,
              fontWeight: 700,
              fontSize: "clamp(0.95rem, 2.2vw, 1.45rem)",
              lineHeight: 1.25,
              textShadow,
            }}
          >
            {title}
          </div>
          {subtitle.trim() && (
            <div
              style={{
                color: "rgba(240, 242, 246, 0.9)",
                fontSize: "clamp(0.72rem, 1.3vw, 0.92rem)",
                marginTop: "0.15rem",
                textShadow,
              }}
            >
              {subtitle}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

function ImageThumb({
  image,
  onPreview,
}: {
  image: StudioImage;
  onPreview: (title: string, url: string) => void;
}) {
  const blobUrl = useStudioImageBlob(image.preview_url);
  if (blobUrl) {
    return (
      <button
        type="button"
        title={`View ${image.title} full image`}
        onClick={(e) => {
          e.stopPropagation();
          onPreview(image.title, blobUrl);
        }}
        style={{
          width: "100%",
          aspectRatio: "16 / 9",
          padding: 0,
          border: "none",
          borderRadius: "8px",
          overflow: "hidden",
          cursor: "zoom-in",
          background: "#121412",
        }}
      >
        <img
          src={blobUrl}
          alt={image.title}
          style={{
            width: "100%",
            height: "100%",
            objectFit: "cover",
            display: "block",
          }}
        />
      </button>
    );
  }
  return (
    <div
      style={{
        width: "100%",
        aspectRatio: "16 / 9",
        borderRadius: "8px",
        background: "rgba(0,0,0,0.05)",
        display: "flex",
        flexDirection: "column",
        alignItems: "center",
        justifyContent: "center",
        gap: "0.35rem",
        fontSize: "0.8rem",
        padding: "0.5rem",
        textAlign: "center",
      }}
    >
      {image.status === "running" ? (
        <>
          <strong>Generating...</strong>
          <progress style={{ width: "80%" }} />
        </>
      ) : image.status === "failed" ? (
        <span style={{ color: "crimson" }}>Generation failed</span>
      ) : (
        <ImageIcon size={22} />
      )}
    </div>
  );
}

function ImageDetailPanel({
  image,
  onPreview,
  onRequestDelete,
}: {
  image: StudioImage | null;
  onPreview: (title: string, url: string) => void;
  onRequestDelete: (image: StudioImage) => void;
}) {
  const blobUrl = useStudioImageBlob(image?.preview_url);
  const [sampleTitle, setSampleTitle] = useState("");
  const [sampleSub, setSampleSub] = useState("");
  const [samplePos, setSamplePos] = useState("bottom_right");
  const [sampleStyle, setSampleStyle] = useState("clean_modern");

  if (!image) {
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
        <ImageIcon size={28} style={{ margin: "0 auto 0.5rem" }} />
        <h3 style={{ margin: "0 0 0.35rem" }}>Select an image</h3>
        <p style={{ margin: 0, fontSize: "0.9rem" }}>
          Click any image on the left to preview it, test native-language song
          title overlays, or reuse it across multiple still-image music videos.
        </p>
      </aside>
    );
  }

  return (
    <aside
      className="panel"
      style={{
        padding: "1.15rem",
        position: "sticky",
        top: "1rem",
        alignSelf: "start",
        display: "grid",
        gap: "0.85rem",
      }}
    >
      {blobUrl ? (
        <TitleOverlayPreview
          src={blobUrl}
          alt={image.title}
          title={sampleTitle}
          subtitle={sampleSub}
          position={samplePos}
          style={sampleStyle}
          onClick={() => onPreview(image.title, blobUrl)}
        />
      ) : (
        <ImageThumb image={image} onPreview={onPreview} />
      )}

      <div>
        <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", marginBottom: "0.3rem" }}>
          <span className="badge">{labelOf(STUDIO_IMAGE_STYLES, image.style)}</span>
          <span className="badge">{labelOf(STUDIO_IMAGE_GENRES, image.genre)}</span>
          <span className="badge">{image.source}</span>
          <span className="badge">{image.status}</span>
        </div>
        <h2 style={{ margin: "0 0 0.2rem", fontSize: "1.2rem" }}>{image.title}</h2>
        <small style={{ opacity: 0.75, display: "block" }}>
          {[
            (image.language || "te").toUpperCase(),
            image.culture,
            image.region,
            image.country,
          ]
            .filter(Boolean)
            .join(" ? ")}
        </small>
        {image.error && (
          <p role="alert" style={{ color: "crimson", fontSize: "0.85rem" }}>
            {image.error}
          </p>
        )}
      </div>

      {blobUrl && (
        <details>
          <summary style={{ cursor: "pointer", fontWeight: 600, fontSize: "0.88rem" }}>
            Preview song title overlay (Telugu, Hindi, English, etc.)
          </summary>
          <div style={{ display: "grid", gap: "0.5rem", marginTop: "0.6rem" }}>
            <label style={{ margin: 0 }}>
              Song title text
              <input
                value={sampleTitle}
                onChange={(e) => setSampleTitle(e.target.value)}
                placeholder="e.g. వెన్నెల రాత్రి / Moonlight"
              />
            </label>
            <label style={{ margin: 0 }}>
              Subtitle (optional)
              <input
                value={sampleSub}
                onChange={(e) => setSampleSub(e.target.value)}
                placeholder="e.g. Artist name"
              />
            </label>
            <div className="form-row">
              <label style={{ margin: 0 }}>
                Position
                <select
                  value={samplePos}
                  onChange={(e) => setSamplePos(e.target.value)}
                >
                  {OVERLAY_POSITIONS.map((p) => (
                    <option key={p.value} value={p.value}>
                      {p.label}
                    </option>
                  ))}
                </select>
              </label>
              <label style={{ margin: 0 }}>
                Typography style
                <select
                  value={sampleStyle}
                  onChange={(e) => setSampleStyle(e.target.value)}
                >
                  {OVERLAY_STYLES.map((s) => (
                    <option key={s.value} value={s.value}>
                      {s.label}
                    </option>
                  ))}
                </select>
              </label>
            </div>
          </div>
        </details>
      )}

      {image.prompt && (
        <details>
          <summary style={{ cursor: "pointer", fontSize: "0.85rem", opacity: 0.8 }}>
            View generation prompt
          </summary>
          <p style={{ fontSize: "0.8rem", opacity: 0.8, marginTop: "0.4rem" }}>
            {image.prompt}
          </p>
        </details>
      )}

      <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
        {blobUrl && (
          <Button
            type="button"
            variant="outline"
            onClick={() => onPreview(image.title, blobUrl)}
            style={{ flex: 1 }}
          >
            <Maximize2 size={15} />
            Full screen
          </Button>
        )}
        <Button
          type="button"
          variant="outline"
          onClick={() => onRequestDelete(image)}
        >
          <Trash2 size={15} />
          Delete
        </Button>
      </div>
    </aside>
  );
}

export default function ImagesPage() {
  const cache = useQueryClient();
  const [selectedId, setSelectedId] = useState("");
  const [genOpen, setGenOpen] = useState(false);
  const [uploadOpen, setUploadOpen] = useState(false);
  const [deleteTarget, setDeleteTarget] = useState<StudioImage | null>(null);
  const [lightbox, setLightbox] = useState<{ title: string; url: string } | null>(
    null,
  );
  const [fullScreen, setFullScreen] = useState(false);

  // Filters
  const [search, setSearch] = useState("");
  const [filterStyle, setFilterStyle] = useState("");
  const [filterGenre, setFilterGenre] = useState("");
  const [filterCulture, setFilterCulture] = useState("");
  const [filterCountry, setFilterCountry] = useState("");
  const [filterRegion, setFilterRegion] = useState("");

  // Generate form state
  const [title, setTitle] = useState("");
  const [style, setStyle] = useState("realistic");
  const [genre, setGenre] = useState("romance");
  const [count, setCount] = useState(3);
  const [language, setLanguage] = useState("te");
  const [culture, setCulture] = useState("");
  const [country, setCountry] = useState("");
  const [region, setRegion] = useState("");
  const [performerIds, setPerformerIds] = useState<string[]>([]);
  const [pickArtist, setPickArtist] = useState("");
  const [instructions, setInstructions] = useState("");

  // Upload form state
  const [upTitle, setUpTitle] = useState("");
  const [upStyle, setUpStyle] = useState("realistic");
  const [upGenre, setUpGenre] = useState("romance");
  const [upLanguage, setUpLanguage] = useState("te");
  const [upCulture, setUpCulture] = useState("");
  const [upCountry, setUpCountry] = useState("");
  const [upRegion, setUpRegion] = useState("");
  const [upFile, setUpFile] = useState<File | null>(null);
  const [upError, setUpError] = useState<string>("");

  useEffect(() => {
    if (!fullScreen) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") setFullScreen(false);
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [fullScreen]);

  const list = useQuery({
    queryKey: ["studio-images"],
    queryFn: () => api<StudioImage[]>("/studio-images"),
    refetchInterval: (q) =>
      q.state.data?.some((img) => img.status === "running") ? 2000 : false,
  });

  const artists = useQuery({
    queryKey: ["performers", "all"],
    queryFn: () => api<Page<Performer>>("/performers?limit=100"),
  });

  const generate = useMutation({
    mutationFn: () =>
      api<StudioImage[]>("/studio-images/generate", {
        method: "POST",
        body: JSON.stringify({
          title,
          style,
          genre,
          count,
          language,
          culture,
          country,
          region,
          performer_ids: performerIds,
          instructions,
        }),
      }),
    onSuccess: (created) => {
      cache.invalidateQueries({ queryKey: ["studio-images"] });
      cache.invalidateQueries({ queryKey: ["budget"] });
      setGenOpen(false);
      setTitle("");
      setInstructions("");
      setPerformerIds([]);
      setPickArtist("");
      if (created[0]) setSelectedId(created[0].id);
    },
  });

  const upload = useMutation({
    mutationFn: async () => {
      if (!upFile) throw new Error("Choose an image file first.");
      if (upFile.size > 10 * 1024 * 1024) {
        throw new Error("Image must be 10 MiB or smaller.");
      }
      const b64 = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result).split(",")[1]);
        reader.onerror = reject;
        reader.readAsDataURL(upFile);
      });
      return api<StudioImage>("/studio-images/upload", {
        method: "POST",
        body: JSON.stringify({
          title: upTitle.trim() || upFile.name.replace(/\.[^.]+$/, ""),
          style: upStyle,
          genre: upGenre,
          language: upLanguage,
          culture: upCulture,
          country: upCountry,
          region: upRegion,
          image_base64: b64,
        }),
      });
    },
    onSuccess: (created) => {
      cache.invalidateQueries({ queryKey: ["studio-images"] });
      setUploadOpen(false);
      setUpTitle("");
      setUpFile(null);
      setUpError("");
      setSelectedId(created.id);
    },
    onError: (e) => setUpError(e instanceof Error ? e.message : String(e)),
  });

  const remove = useMutation({
    mutationFn: (id: string) =>
      api(`/studio-images/${id}`, { method: "DELETE" }),
    onSuccess: (_, id) => {
      if (selectedId === id) setSelectedId("");
      setDeleteTarget(null);
      cache.invalidateQueries({ queryKey: ["studio-images"] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });

  const items = list.data || [];
  const cultures = useMemo(
    () => Array.from(new Set(items.map((i) => (i.culture || "").trim()).filter(Boolean))).sort(),
    [items],
  );
  const countries = useMemo(
    () => Array.from(new Set(items.map((i) => (i.country || "").trim()).filter(Boolean))).sort(),
    [items],
  );
  const regions = useMemo(
    () => Array.from(new Set(items.map((i) => (i.region || "").trim()).filter(Boolean))).sort(),
    [items],
  );
  const filtered = useMemo(() => {
    const q = search.trim().toLowerCase();
    return items.filter((img) => {
      if (
        q &&
        !img.title.toLowerCase().includes(q) &&
        !(img.batch_name || "").toLowerCase().includes(q)
      )
        return false;
      if (filterStyle && img.style !== filterStyle) return false;
      if (filterGenre && img.genre !== filterGenre) return false;
      if (filterCulture && (img.culture || "").trim() !== filterCulture) return false;
      if (filterCountry && (img.country || "").trim() !== filterCountry) return false;
      if (filterRegion && (img.region || "").trim() !== filterRegion) return false;
      return true;
    });
  }, [items, search, filterStyle, filterGenre, filterCulture, filterCountry, filterRegion]);

  const groupedBatches = useMemo(() => {
    type BatchGroup = {
      key: string;
      name: string;
      createdAt: string;
      images: StudioImage[];
    };
    const groups: BatchGroup[] = [];
    const byKey = new Map<string, BatchGroup>();

    const stripSuffix = (t: string) =>
      t
        .replace(/\s*\((Scene \d+|Realistic|Anime|3D|3d|Artistic|Colorful|Cartoon|Watercolor|Custom)\)\s*$/i, "")
        .trim();

    for (const img of filtered) {
      if (img.batch_id) {
        let g = byKey.get(img.batch_id);
        if (!g) {
          g = {
            key: img.batch_id,
            name: img.batch_name || stripSuffix(img.title) || "Generated Set",
            createdAt: img.created_at,
            images: [],
          };
          byKey.set(img.batch_id, g);
          groups.push(g);
        }
        g.images.push(img);
      } else {
        // Fallback grouping for older pre-migration images created together
        const base = stripSuffix(img.title);
        const ts = new Date(img.created_at).getTime();
        const existing = groups.find((g) => {
          if (g.key.startsWith("legacy:")) {
            const first = g.images[0];
            return (
              stripSuffix(first.title) === base &&
              first.genre === img.genre &&
              Math.abs(new Date(first.created_at).getTime() - ts) < 15000
            );
          }
          return false;
        });
        if (existing) {
          existing.images.push(img);
        } else {
          const fallbackName =
            base && base !== img.title
              ? `${base} · ${labelOf(STUDIO_IMAGE_GENRES, img.genre)}`
              : img.title;
          groups.push({
            key: `legacy:${img.id}`,
            name: fallbackName,
            createdAt: img.created_at,
            images: [img],
          });
        }
      }
    }

    for (const g of groups) {
      g.images.sort((a, b) =>
        a.title.localeCompare(b.title, undefined, { numeric: true }),
      );
    }
    return groups;
  }, [filtered]);

  const selected =
    filtered.find((img) => img.id === selectedId) || filtered[0] || null;
  const anyRunning = items.some((img) => img.status === "running");

  return (
    <>
      <PageHeading
        eyebrow="REUSABLE TITLE & BACKDROP ARTWORK"
        title="Images"
        description="Generate or upload 16:9 title images by style and genre, then reuse them across multiple still-image music videos with native-language song text overlays."
        action={
          <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
            <Button
              variant="outline"
              onClick={() => {
                setUpError("");
                setUploadOpen(true);
              }}
            >
              <Upload size={16} />
              Upload image
            </Button>
            <Button
              disabled={anyRunning}
              onClick={() => {
                generate.reset();
                setGenOpen(true);
              }}
            >
              <Sparkles size={16} />
              {anyRunning ? "Generating image..." : "Generate title image"}
            </Button>
          </div>
        }
      />

      {/* Filter Bar */}
      <section
        className="panel"
        style={{
          padding: "0.9rem 1rem",
          marginBottom: "1rem",
          display: "grid",
          gap: "0.65rem",
        }}
      >
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
            gap: "0.6rem",
            alignItems: "end",
          }}
        >
          <label style={{ margin: 0, minWidth: 0 }}>
            Search
            <div
              className="search"
              style={{ margin: 0, width: "100%", minWidth: 0, boxSizing: "border-box" }}
            >
              <Search size={15} />
              <input
                placeholder="Title..."
                value={search}
                onChange={(e) => setSearch(e.target.value)}
                style={{ width: "100%", minWidth: 0 }}
              />
            </div>
          </label>
          <label style={{ margin: 0 }}>
            Style
            <select
              value={filterStyle}
              onChange={(e) => setFilterStyle(e.target.value)}
            >
              <option value="">All styles</option>
              {STUDIO_IMAGE_STYLES.map((s) => (
                <option key={s.value} value={s.value}>
                  {s.label}
                </option>
              ))}
            </select>
          </label>
          <label style={{ margin: 0 }}>
            Genre
            <select
              value={filterGenre}
              onChange={(e) => setFilterGenre(e.target.value)}
            >
              <option value="">All genres</option>
              {STUDIO_IMAGE_GENRES.map((g) => (
                <option key={g.value} value={g.value}>
                  {g.label}
                </option>
              ))}
            </select>
          </label>
          <label style={{ margin: 0 }}>
            Culture
            <select value={filterCulture} onChange={(e) => setFilterCulture(e.target.value)}>
              <option value="">All cultures</option>
              {cultures.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </label>
          <label style={{ margin: 0 }}>
            Country
            <select value={filterCountry} onChange={(e) => setFilterCountry(e.target.value)}>
              <option value="">All countries</option>
              {countries.map((c) => (
                <option key={c} value={c}>{c}</option>
              ))}
            </select>
          </label>
          <label style={{ margin: 0 }}>
            Region
            <select value={filterRegion} onChange={(e) => setFilterRegion(e.target.value)}>
              <option value="">All regions</option>
              {regions.map((r) => (
                <option key={r} value={r}>{r}</option>
              ))}
            </select>
          </label>
        </div>
        <div style={{ display: "flex", justifyContent: "space-between", fontSize: "0.85rem" }}>
          <span>
            Showing <strong>{filtered.length}</strong> of {items.length} images
          </span>
          {(search || filterStyle || filterGenre || filterCulture || filterCountry || filterRegion) && (
            <Button
              type="button"
              variant="ghost"
              onClick={() => {
                setSearch("");
                setFilterStyle("");
                setFilterGenre("");
                setFilterCulture("");
                setFilterCountry("");
                setFilterRegion("");
              }}
            >
              Clear filters
            </Button>
          )}
        </div>
      </section>

      <ErrorNotice error={list.error || remove.error} />

      {list.isPending ? (
        <div role="status" className="loading">
          Loading images...
        </div>
      ) : filtered.length ? (
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "minmax(0, 1.45fr) minmax(320px, 1fr)",
            gap: "1.1rem",
            alignItems: "start",
          }}
        >
          <div style={{ display: "grid", gap: "1rem" }}>
            {groupedBatches.map((batch) => (
              <section
                key={batch.key}
                className="panel"
                style={{
                  padding: "0.85rem",
                  display: "grid",
                  gap: "0.7rem",
                }}
              >
                <div
                  style={{
                    display: "flex",
                    justifyContent: "space-between",
                    alignItems: "center",
                    gap: "0.5rem",
                    flexWrap: "wrap",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", minWidth: 0 }}>
                    <strong style={{ fontSize: "0.96rem" }}>{batch.name}</strong>
                    <span className="badge" style={{ fontSize: "0.74rem" }}>
                      {batch.images.length}{" "}
                      {batch.images.length === 1 ? "image" : "images"}
                    </span>
                  </div>
                  <small style={{ opacity: 0.65, fontSize: "0.78rem" }}>
                    {new Date(batch.createdAt).toLocaleString([], {
                      month: "short",
                      day: "numeric",
                      hour: "numeric",
                      minute: "2-digit",
                    })}
                  </small>
                </div>
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fill, minmax(200px, 1fr))",
                    gap: "0.7rem",
                  }}
                >
                  {batch.images.map((img) => {
                    const isSelected = selected?.id === img.id;
                    return (
                      <article
                        key={img.id}
                        className="artist-card"
                        onClick={() => setSelectedId(img.id)}
                        style={{
                          padding: "0.6rem",
                          display: "grid",
                          gap: "0.45rem",
                          cursor: "pointer",
                          border: isSelected
                            ? "2px solid var(--accent, #7da54b)"
                            : undefined,
                          boxShadow: isSelected
                            ? "0 0 0 2px rgba(125,165,75,0.18)"
                            : undefined,
                        }}
                      >
                        <ImageThumb
                          image={img}
                          onPreview={(t, u) => {
                            setFullScreen(false);
                            setLightbox({ title: t, url: u });
                          }}
                        />
                        <div
                          style={{
                            display: "flex",
                            justifyContent: "space-between",
                            alignItems: "start",
                            gap: "0.4rem",
                          }}
                        >
                          <div style={{ minWidth: 0 }}>
                            <strong
                              style={{
                                display: "block",
                                fontSize: "0.88rem",
                                whiteSpace: "nowrap",
                                overflow: "hidden",
                                textOverflow: "ellipsis",
                              }}
                            >
                              {img.title}
                            </strong>
                            <small style={{ opacity: 0.72 }}>
                              {labelOf(STUDIO_IMAGE_STYLES, img.style)} ·{" "}
                              {labelOf(STUDIO_IMAGE_GENRES, img.genre)}
                            </small>
                          </div>
                          <button
                            type="button"
                            title={`Delete ${img.title}`}
                            aria-label={`Delete ${img.title}`}
                            onClick={(e) => {
                              e.stopPropagation();
                              setDeleteTarget(img);
                            }}
                            style={{
                              border: "none",
                              background: "transparent",
                              padding: "0.25rem",
                              cursor: "pointer",
                              opacity: 0.55,
                              color: "inherit",
                            }}
                          >
                            <Trash2 size={14} />
                          </button>
                        </div>
                      </article>
                    );
                  })}
                </div>
              </section>
            ))}
          </div>

          <ImageDetailPanel
            image={selected}
            onPreview={(t, u) => {
              setFullScreen(false);
              setLightbox({ title: t, url: u });
            }}
            onRequestDelete={(img) => setDeleteTarget(img)}
          />
        </div>
      ) : (
        <div className="empty panel">
          <ImageIcon size={36} />
          <h2>No title images yet</h2>
          <p>
            Generate a 16:9 anime, cartoon, realistic, artistic, or colorful
            title image (or upload your own) to reuse across still-image music
            videos.
          </p>
          <div style={{ display: "flex", gap: "0.5rem" }}>
            <Button onClick={() => setGenOpen(true)}>
              <Plus size={16} />
              Generate title image
            </Button>
            <Button variant="outline" onClick={() => setUploadOpen(true)}>
              <Upload size={16} />
              Upload image
            </Button>
          </div>
        </div>
      )}

      {/* Generate Dialog */}
      <Dialog
        open={genOpen}
        onOpenChange={setGenOpen}
        title="Generate reusable title image"
        description="Generates 3 different visual styles in parallel by default (~$0.03 total on fal Z-Image Turbo) with clean space for song title overlays."
      >
        <form
          className="artist-form"
          onSubmit={(e) => {
            e.preventDefault();
            generate.mutate();
          }}
        >
          <label>
            Image title (optional)
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              maxLength={160}
              placeholder="e.g. Moonlight Romantic Horizon"
            />
          </label>
          <div className="form-row">
            <label>
              Variations
              <select
                value={count}
                onChange={(e) => setCount(Number(e.target.value))}
              >
                <option value={3}>3 images ? 3 different styles</option>
                <option value={1}>1 image ? selected style only</option>
              </select>
            </label>
            <label>
              Primary visual style
              <select value={style} onChange={(e) => setStyle(e.target.value)}>
                {STUDIO_IMAGE_STYLES.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Genre / theme
              <select value={genre} onChange={(e) => setGenre(e.target.value)}>
                {STUDIO_IMAGE_GENRES.map((g) => (
                  <option key={g.value} value={g.value}>
                    {g.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="form-row">
            <SearchableChoice
              label="Language"
              name="language"
              value={language}
              options={languageChoices}
              onChange={setLanguage}
              placeholder="Select language..."
            />
            <SearchableChoice
              label="Culture"
              name="culture"
              value={culture}
              options={cultureChoices}
              onChange={setCulture}
              custom
              placeholder="e.g. Telugu, South Indian..."
            />
          </div>
          <div className="form-row">
            <label>
              Country
              <input
                value={country}
                onChange={(e) => setCountry(e.target.value)}
                maxLength={100}
                placeholder="e.g. India, USA"
              />
            </label>
            <label>
              Region
              <input
                value={region}
                onChange={(e) => setRegion(e.target.value)}
                maxLength={100}
                placeholder="e.g. South Indian, Punjab"
              />
            </label>
          </div>
          <div style={{ display: "grid", gap: "0.45rem" }}>
            <label style={{ margin: 0 }}>
              Feature actual saved artist(s) in the image (optional ? uses their saved reference portraits)
              <select
                value={pickArtist}
                disabled={performerIds.length >= 4}
                onChange={(e) => {
                  const id = e.target.value;
                  if (id && !performerIds.includes(id)) {
                    setPerformerIds((prev) => [...prev, id]);
                  }
                  setPickArtist("");
                }}
              >
                <option value="">
                  {performerIds.length
                    ? "Add another artist..."
                    : "None (scenery / theme artwork only) ? or pick artist(s)"}
                </option>
                {artists.data?.items
                  .filter((a) => !performerIds.includes(a.id))
                  .map((a) => (
                    <option key={a.id} value={a.id}>
                      {a.name} ({a.culture || a.languages.join("/")})
                    </option>
                  ))}
              </select>
            </label>
            {performerIds.length > 0 && (
              <div style={{ display: "flex", flexWrap: "wrap", gap: "0.4rem" }}>
                {performerIds.map((pid) => {
                  const found = artists.data?.items.find((a) => a.id === pid);
                  return (
                    <span
                      key={pid}
                      className="badge"
                      style={{
                        display: "inline-flex",
                        alignItems: "center",
                        gap: "0.35rem",
                      }}
                    >
                      {found?.name || pid.slice(0, 8)}
                      <button
                        type="button"
                        aria-label={`Remove ${found?.name || "artist"}`}
                        onClick={() =>
                          setPerformerIds((prev) => prev.filter((x) => x !== pid))
                        }
                        style={{
                          border: "none",
                          background: "transparent",
                          padding: 0,
                          cursor: "pointer",
                          display: "inline-flex",
                          color: "inherit",
                        }}
                      >
                        <X size={13} />
                      </button>
                    </span>
                  );
                })}
              </div>
            )}
          </div>
          <label>
            Visual instructions (optional)
            <textarea
              value={instructions}
              onChange={(e) => setInstructions(e.target.value)}
              rows={3}
              maxLength={4000}
              placeholder="Describe the scene, colors, mood, or setting..."
            />
          </label>
          <WorkspaceBudget compact />
          <ErrorNotice error={generate.error} />
          <div className="form-actions">
            <Button
              type="button"
              variant="outline"
              onClick={() => setGenOpen(false)}
            >
              Cancel
            </Button>
            <Button disabled={generate.isPending || anyRunning}>
              {generate.isPending ? "Starting..." : count === 3 ? "Generate 3 style variations" : "Generate image"}
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Upload Dialog */}
      <Dialog
        open={uploadOpen}
        onOpenChange={setUploadOpen}
        title="Upload title image"
        description="Upload a PNG, JPEG, or WebP image (up to 10 MiB) to reuse in still-image music videos."
      >
        <form
          className="artist-form"
          onSubmit={(e) => {
            e.preventDefault();
            upload.mutate();
          }}
        >
          <label>
            Image title
            <input
              value={upTitle}
              onChange={(e) => setUpTitle(e.target.value)}
              required
              maxLength={160}
              placeholder="e.g. Temple Sunset Backdrop"
            />
          </label>
          <div className="form-row">
            <label>
              Visual style
              <select
                value={upStyle}
                onChange={(e) => setUpStyle(e.target.value)}
              >
                {STUDIO_IMAGE_STYLES.map((s) => (
                  <option key={s.value} value={s.value}>
                    {s.label}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Genre / theme
              <select
                value={upGenre}
                onChange={(e) => setUpGenre(e.target.value)}
              >
                {STUDIO_IMAGE_GENRES.map((g) => (
                  <option key={g.value} value={g.value}>
                    {g.label}
                  </option>
                ))}
              </select>
            </label>
          </div>
          <div className="form-row">
            <SearchableChoice
              label="Language"
              name="up_language"
              value={upLanguage}
              options={languageChoices}
              onChange={setUpLanguage}
              placeholder="Select language..."
            />
            <SearchableChoice
              label="Culture"
              name="up_culture"
              value={upCulture}
              options={cultureChoices}
              onChange={setUpCulture}
              custom
              placeholder="e.g. Telugu, South Indian..."
            />
          </div>
          <div className="form-row">
            <label>
              Country
              <input
                value={upCountry}
                onChange={(e) => setUpCountry(e.target.value)}
                maxLength={100}
                placeholder="e.g. India, USA"
              />
            </label>
            <label>
              Region
              <input
                value={upRegion}
                onChange={(e) => setUpRegion(e.target.value)}
                maxLength={100}
                placeholder="e.g. South Indian, Punjab"
              />
            </label>
          </div>
          <label>
            Image file (PNG, JPEG, WebP)
            <input
              type="file"
              accept="image/png,image/jpeg,image/webp"
              required
              onChange={(e) => setUpFile(e.target.files?.[0] || null)}
            />
          </label>
          {upError && <p role="alert" style={{ color: "crimson" }}>{upError}</p>}
          <div className="form-actions">
            <Button
              type="button"
              variant="outline"
              onClick={() => setUploadOpen(false)}
            >
              Cancel
            </Button>
            <Button disabled={upload.isPending || !upFile}>
              {upload.isPending ? "Uploading..." : "Upload image"}
            </Button>
          </div>
        </form>
      </Dialog>

      {/* Delete Confirmation Dialog */}
      <Dialog
        open={!!deleteTarget}
        onOpenChange={(next) => {
          if (!next) setDeleteTarget(null);
        }}
        title="Delete title image"
        description="Confirm removing this image from your Images library."
      >
        {deleteTarget && (
          <div style={{ display: "grid", gap: "0.75rem" }}>
            <p>
              Are you sure you want to delete{" "}
              <strong>{deleteTarget.title}</strong>?
            </p>
            <div className="form-actions">
              <Button
                type="button"
                variant="outline"
                onClick={() => setDeleteTarget(null)}
              >
                Cancel
              </Button>
              <Button
                disabled={remove.isPending}
                onClick={() => remove.mutate(deleteTarget.id)}
              >
                {remove.isPending ? "Deleting..." : "Delete image"}
              </Button>
            </div>
          </div>
        )}
      </Dialog>

      {/* Lightbox + Full Screen */}
      <Dialog
        open={!!lightbox && !fullScreen}
        onOpenChange={(next) => {
          if (!next) {
            setFullScreen(false);
            setLightbox(null);
          }
        }}
        title={lightbox?.title || "Title image"}
        description="16:9 title artwork preview."
      >
        {lightbox && (
          <div style={{ display: "grid", gap: "0.75rem" }}>
            <img
              src={lightbox.url}
              alt={lightbox.title}
              style={{
                width: "100%",
                maxHeight: "72vh",
                objectFit: "contain",
                borderRadius: "10px",
              }}
            />
            <div style={{ display: "flex", justifyContent: "flex-end" }}>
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

      {lightbox && fullScreen && (
        <div
          role="dialog"
          aria-label={`${lightbox.title} full screen`}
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
            alt={lightbox.title}
            onClick={(e) => e.stopPropagation()}
            style={{
              maxWidth: "96vw",
              maxHeight: "94vh",
              objectFit: "contain",
              borderRadius: "8px",
              cursor: "default",
            }}
          />
        </div>
      )}
    </>
  );
}

