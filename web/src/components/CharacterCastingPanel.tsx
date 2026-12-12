import { useEffect, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, ChevronDown, ChevronLeft, ChevronRight, RefreshCw, Sparkles, Trash2, Upload, UserCheck, X } from "lucide-react";
import { api, useStudio } from "../api";
import { Button } from "./ui";

type CastingCandidate = {
  id: string;
  label: string;
  preview_url: string;
  recommended?: boolean;
  recommendation_reason?: string;
};

type CastingLibraryItem = {
  id: string;
  title: string;
  tags: string[];
  image_style?: string;
  style_matched?: boolean;
  preview_url: string;
};

type CastingCharacterTab = {
  name: string;
  approved: boolean;
  approved_asset_id?: string;
  preview_url?: string;
};

type CastingLibraryActor = {
  actor_name: string;
  asset_id: string;
  preview_url: string;
  turnaround_count: number;
  voice_label?: string;
  voice_id?: string;
};

type CastingState = {
  character_name: string;
  alias_of?: string;
  characters?: CastingCharacterTab[];
  all_approved?: boolean;
  is_concert?: boolean;
  band_name?: string;
  concert_collage_approved?: boolean;
  concert_collage_url?: string | null;
  concert_collage_candidates?: { id: string; label: string; engine: string; preview_url: string }[];
  concert_band_members?: {
    name: string;
    role: string;
    asset_id: string;
    preview_url: string;
    turnaround_asset_id?: string;
    turnaround_preview_url?: string;
    reused_from_library?: boolean;
  }[];
  image_style: string;
  recommended_engine?: "gemini" | "z_image";
  character_likeness_type?: "real_historical_figure" | "mythological_or_fictional";
  requires_manual_casting?: boolean;
  protagonist_visual_bible: string;
  library_match: CastingLibraryItem | null;
  library_matches?: CastingLibraryItem[];
  library_actors?: CastingLibraryActor[];
  approved: CastingLibraryItem | null;
  turnaround_ids?: string[];
  candidates: CastingCandidate[];
};

function AuthImg({
  url,
  alt,
  onClick,
  style,
}: {
  url: string;
  alt: string;
  onClick?: () => void;
  style?: import("react").CSSProperties;
}) {
  const workspace = useStudio((s) => s.workspace);
  const [src, setSrc] = useState<string>("");
  const [loadedUrl, setLoadedUrl] = useState<string>("");

  if (url && url !== loadedUrl) {
    setLoadedUrl(url);
    fetch(url, {
      headers: workspace ? { "X-Workspace-ID": workspace } : undefined,
      credentials: "include",
    })
      .then((r) => (r.ok ? r.blob() : null))
      .then((b) => {
        if (b) setSrc(URL.createObjectURL(b));
      })
      .catch(() => { });
  }

  return src ? (
    <img
      src={src}
      alt={alt}
      onClick={onClick}
      style={{
        width: "100%",
        aspectRatio: "1 / 1",
        objectFit: "cover",
        borderRadius: "8px",
        cursor: onClick ? "zoom-in" : "default",
        display: "block",
        ...style,
      }}
    />
  ) : (
    <div
      style={{
        width: "100%",
        aspectRatio: "1 / 1",
        borderRadius: "8px",
        background: "rgba(0,0,0,0.06)",
        display: "grid",
        placeItems: "center",
        fontSize: "0.78rem",
        opacity: 0.6,
      }}
    >
      Loading...
    </div>
  );
}

function CastingLightbox({
  items,
  activeUrl,
  onSelectUrl,
  onClose,
}: {
  items: { url: string; label: string }[];
  activeUrl: string | null;
  onSelectUrl: (url: string) => void;
  onClose: () => void;
}) {
  const curIdx = activeUrl ? items.findIndex((it) => it.url === activeUrl) : -1;
  const total = items.length;
  const current = curIdx >= 0 ? items[curIdx] : activeUrl ? { url: activeUrl, label: "Preview" } : null;
  const hasNav = total > 1 && curIdx >= 0;
  const goPrev = () => {
    if (!hasNav) return;
    onSelectUrl(items[(curIdx - 1 + total) % total].url);
  };
  const goNext = () => {
    if (!hasNav) return;
    onSelectUrl(items[(curIdx + 1) % total].url);
  };

  useEffect(() => {
    if (!activeUrl) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") onClose();
      else if (e.key === "ArrowLeft") goPrev();
      else if (e.key === "ArrowRight") goNext();
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  });

  if (!activeUrl || !current) return null;

  return (
    <div
      onClick={onClose}
      style={{
        position: "fixed",
        inset: 0,
        zIndex: 9999,
        background: "rgba(9, 13, 22, 0.88)",
        display: "flex",
        alignItems: "center",
        justifyContent: "center",
        padding: "1.25rem",
      }}
    >
      <div
        onClick={(e) => e.stopPropagation()}
        style={{
          width: "min(1260px, 95vw)",
          maxHeight: "92vh",
          background: "#0f172a",
          borderRadius: "14px",
          border: "1px solid rgba(255,255,255,0.14)",
          boxShadow: "0 24px 70px rgba(0,0,0,0.65)",
          display: "grid",
          gridTemplateRows: "auto 1fr",
          overflow: "hidden",
        }}
      >
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            padding: "0.85rem 1.15rem",
            borderBottom: "1px solid rgba(255,255,255,0.1)",
            color: "#f8fafc",
            flexWrap: "wrap",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "0.6rem", flexWrap: "wrap" }}>
            <strong style={{ fontSize: "0.98rem" }}>{current.label}</strong>
            {hasNav && (
              <span
                style={{
                  fontSize: "0.78rem",
                  padding: "0.15rem 0.55rem",
                  borderRadius: "999px",
                  background: "rgba(255,255,255,0.12)",
                  color: "#e2e8f0",
                }}
              >
                {curIdx + 1} / {total}
              </span>
            )}
          </div>
          <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
            {hasNav && (
              <>
                <button
                  type="button"
                  onClick={goPrev}
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "0.25rem",
                    padding: "0.42rem 0.8rem",
                    borderRadius: "8px",
                    border: "1px solid rgba(255,255,255,0.2)",
                    background: "#fff",
                    color: "#0f172a",
                    fontWeight: 600,
                    fontSize: "0.84rem",
                    cursor: "pointer",
                  }}
                >
                  <ChevronLeft size={15} /> Prev
                </button>
                <button
                  type="button"
                  onClick={goNext}
                  style={{
                    display: "inline-flex",
                    alignItems: "center",
                    gap: "0.25rem",
                    padding: "0.42rem 0.8rem",
                    borderRadius: "8px",
                    border: "1px solid rgba(255,255,255,0.2)",
                    background: "#fff",
                    color: "#0f172a",
                    fontWeight: 600,
                    fontSize: "0.84rem",
                    cursor: "pointer",
                  }}
                >
                  Next <ChevronRight size={15} />
                </button>
              </>
            )}
            <button
              type="button"
              onClick={onClose}
              style={{
                display: "inline-flex",
                alignItems: "center",
                gap: "0.25rem",
                padding: "0.42rem 0.8rem",
                borderRadius: "8px",
                border: "1px solid rgba(255,255,255,0.2)",
                background: "#fff",
                color: "#0f172a",
                fontWeight: 600,
                fontSize: "0.84rem",
                cursor: "pointer",
              }}
            >
              <X size={15} /> Close
            </button>
          </div>
        </div>
        <div
          style={{
            position: "relative",
            display: "flex",
            alignItems: "center",
            justifyContent: "center",
            padding: "1rem 3.75rem",
            background: "#020617",
            minHeight: "min(72vh, 660px)",
            maxHeight: "82vh",
          }}
        >
          {hasNav && (
            <button
              type="button"
              aria-label="Previous image"
              onClick={goPrev}
              style={{
                position: "absolute",
                left: "0.9rem",
                top: "50%",
                transform: "translateY(-50%)",
                width: 44,
                height: 44,
                borderRadius: "999px",
                border: "1px solid rgba(255,255,255,0.28)",
                background: "rgba(15, 23, 42, 0.78)",
                color: "#fff",
                display: "grid",
                placeItems: "center",
                cursor: "pointer",
                zIndex: 2,
              }}
            >
              <ChevronLeft size={22} />
            </button>
          )}
          <AuthImg
            url={current.url}
            alt={current.label}
            style={{
              maxWidth: "100%",
              maxHeight: "78vh",
              width: "auto",
              height: "auto",
              aspectRatio: "auto",
              objectFit: "contain",
              borderRadius: "10px",
              cursor: "default",
              display: "block",
            }}
          />
          {hasNav && (
            <button
              type="button"
              aria-label="Next image"
              onClick={goNext}
              style={{
                position: "absolute",
                right: "0.9rem",
                top: "50%",
                transform: "translateY(-50%)",
                width: 44,
                height: 44,
                borderRadius: "999px",
                border: "1px solid rgba(255,255,255,0.28)",
                background: "rgba(15, 23, 42, 0.78)",
                color: "#fff",
                display: "grid",
                placeItems: "center",
                cursor: "pointer",
                zIndex: 2,
              }}
            >
              <ChevronRight size={22} />
            </button>
          )}
        </div>
      </div>
    </div>
  );
}

export function CharacterCastingPanel({
  songId,
  selectedStyle,
  onApproved,
}: {
  songId: string;
  selectedStyle?: string;
  onApproved?: (assetId: string) => void;
}) {
  const cache = useQueryClient();
  const [tweakNotes, setTweakNotes] = useState("");
  const [extraTags, setExtraTags] = useState("");
  const [castingEngine, setCastingEngine] = useState<string>("");
  const [selectedChar, setSelectedChar] = useState<string>("");
  const [zoomUrl, setZoomUrl] = useState<string | null>(null);
  const [isOpen, setIsOpen] = useState<boolean | null>(null);
  const [membersExpanded, setMembersExpanded] = useState<boolean | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    setIsOpen(null);
    setMembersExpanded(null);
    setSelectedChar("");
    setTurnaroundBanner(null);
  }, [songId]);

  const casting = useQuery({
    queryKey: ["character-casting", songId, selectedStyle || "", selectedChar],
    queryFn: () => {
      const qs = new URLSearchParams();
      if (selectedStyle) qs.set("image_style", selectedStyle);
      if (selectedChar) qs.set("character", selectedChar);
      const qstr = qs.toString();
      return api<CastingState>(`/songs/${songId}/workflow/character-casting${qstr ? `?${qstr}` : ""}`);
    },
    placeholderData: (prev) => prev,
    enabled: !!songId,
  });

  const activeEngine = castingEngine || casting.data?.recommended_engine || "gemini";
  const activeChar = selectedChar || casting.data?.character_name || "";

  const generate3 = useMutation({
    mutationFn: () =>
      api<CastingState>(`/songs/${songId}/workflow/character-casting/generate`, {
        method: "POST",
        body: JSON.stringify({
          tweak_notes: tweakNotes.trim(),
          image_style: selectedStyle || casting.data?.image_style || "",
          image_engine: activeEngine,
          character: activeChar,
        }),
      }),
    onSuccess: (data) => {
      cache.setQueryData(["character-casting", songId, selectedStyle || "", selectedChar], data);
    },
  });

  const charVoices = useQuery({
    queryKey: ["character-voices", songId],
    queryFn: () =>
      api<{
        language: string;
        characters: {
          name: string;
          billing: string;
          gender: string;
          role: string;
          voice_id: string;
          voice: string;
          rate: string;
          pitch: string;
          label: string;
        }[];
        voice_options: {
          id: string;
          voice: string;
          rate: string;
          pitch: string;
          label: string;
          gender: string;
        }[];
      }>(`/songs/${songId}/workflow/character-voices`),
    enabled: !!songId,
  });

  const saveCharVoice = useMutation({
    mutationFn: (payload: { name: string; opt: { id: string; voice: string; rate: string; pitch: string; label: string } }) =>
      api(`/songs/${songId}/workflow/character-voices`, {
        method: "PATCH",
        body: JSON.stringify({
          voices: {
            [payload.name]: {
              voice_id: payload.opt.id,
              voice: payload.opt.voice,
              rate: payload.opt.rate,
              pitch: payload.opt.pitch,
              label: payload.opt.label,
            },
          },
        }),
      }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["character-voices", songId] });
    },
  });

  const [turnaroundBanner, setTurnaroundBanner] = useState<{
    charName: string;
    status: "running" | "done" | "error";
    views?: { key: string; label: string; preview_url: string }[];
  } | null>(null);

  const selectPortrait = useMutation({
    mutationFn: (payload: { candidate_id?: string; library_asset_id?: string; alias_actor_name?: string }) => {
      const charForSel = activeChar || casting.data?.character_name || "";
      return api<{ approved: CastingLibraryItem; turnaround_count?: number; copied_voice_label?: string }>(
        `/songs/${songId}/workflow/character-casting/select`,
        {
          method: "POST",
          body: JSON.stringify({
            ...payload,
            tags: extraTags.trim(),
            image_style: selectedStyle || casting.data?.image_style || "",
            character: charForSel,
          }),
        },
      ).then((res) => ({ ...res, _charName: charForSel }));
    },
    onSuccess: (res) => {
      // Clear selectedChar so GET /character-casting automatically advances to the next unapproved character!
      setSelectedChar("");
      cache.invalidateQueries({ queryKey: ["character-casting", songId] });
      cache.invalidateQueries({ queryKey: ["character-voices", songId] });
      cache.invalidateQueries({ queryKey: ["deity-references"] });
      if (res.approved?.id && onApproved) {
        onApproved(res.approved.id);
      }
      // Auto-generate 4-angle studio turnaround ONLY if the alias/portrait doesn't already have >= 2 turnaround angles!
      if (
        res.approved?.id &&
        (res.turnaround_count || 0) < 2 &&
        !(res.approved.tags || []).includes("studio-portrait")
      ) {
        extractStudioPortrait.mutate({ character: res._charName, asset_id: res.approved.id });
      }
    },
  });

  const uploadReference = useMutation({
    mutationFn: async (file: File) => {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result || ""));
        reader.onerror = () => reject(new Error("Could not read image file"));
        reader.readAsDataURL(file);
      });
      return api<{ approved: CastingLibraryItem }>(`/songs/${songId}/workflow/character-casting/upload`, {
        method: "POST",
        body: JSON.stringify({
          image_data_url: dataUrl,
          tags: extraTags.trim(),
          image_style: selectedStyle || casting.data?.image_style || "",
          character: activeChar,
        }),
      });
    },
    onSuccess: (res) => {
      setSelectedChar("");
      cache.invalidateQueries({ queryKey: ["character-casting", songId] });
      cache.invalidateQueries({ queryKey: ["deity-references"] });
      if (res.approved?.id && onApproved) {
        onApproved(res.approved.id);
      }
    },
  });

  const clearCandidates = useMutation({
    mutationFn: () =>
      api<{ cleared: number }>(
        `/songs/${songId}/workflow/character-casting/candidates${activeChar ? `?character=${encodeURIComponent(activeChar)}` : ""}`,
        {
          method: "DELETE",
        },
      ),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["character-casting", songId] });
    },
  });

  const extractStudioPortrait = useMutation({
    mutationFn: (opts?: { character?: string; asset_id?: string }) => {
      const cName = opts?.character || activeChar || casting.data?.character_name || "Character";
      const qs = new URLSearchParams();
      if (cName) qs.set("character", cName);
      if (opts?.asset_id) qs.set("asset_id", opts.asset_id);
      setTurnaroundBanner({ charName: cName, status: "running" });
      return api<{ approved: CastingLibraryItem; turnaround?: Record<string, CastingLibraryItem> }>(
        `/songs/${songId}/workflow/character-casting/extract-portrait${qs.toString() ? `?${qs.toString()}` : ""}`,
        { method: "POST" },
      ).then((res) => ({ ...res, _charName: cName }));
    },
    onSuccess: (res) => {
      const labels: Record<string, string> = {
        closeup: "Front Face",
        side_profile: "90° Side Profile",
        standing: "Full-Body Front",
        back_full: "Full-Body Back",
      };
      const views = Object.entries(res.turnaround || {}).map(([k, item]) => ({
        key: k,
        label: labels[k] || k,
        preview_url: item.preview_url,
      }));
      setTurnaroundBanner({ charName: res._charName, status: "done", views });
      cache.invalidateQueries({ queryKey: ["character-casting", songId] });
      cache.invalidateQueries({ queryKey: ["deity-references"] });
      if (res.approved?.id && onApproved) {
        onApproved(res.approved.id);
      }
    },
    onError: (_err, vars) => {
      setTurnaroundBanner({ charName: vars?.character || "Character", status: "error" });
    },
  });

  const [ccCastEngine, setCcCastEngine] = useState<"z_image" | "gemini" | "gemini_pro" | "openai">("gemini");
  const [ccEngine, setCcEngine] = useState<"gemini" | "gemini_pro" | "openai">("gemini");
  const [ccTweak, setCcTweak] = useState("");
  const [ccMsg, setCcMsg] = useState("");

  const autoCastConcertBand = useMutation({
    mutationFn: (opts?: { forceMember?: string }) =>
      api<{ band_name: string; members: { name: string; role: string }[]; reused_count: number; created_count: number }>(
        `/songs/${songId}/workflow/concert-band/auto-cast`,
        {
          method: "POST",
          body: JSON.stringify({
            engine: ccCastEngine,
            force_regenerate_member: opts?.forceMember || "",
            tweak: ccTweak.trim(),
          }),
        },
      ),
    onSuccess: (res) => {
      const msg =
        res.reused_count > 0 && res.created_count === 0
          ? `Loaded ${res.reused_count} saved '${res.band_name}' band members + 3-angle poses from Reference Library ($0)! Now generate this concert's Stage Hero Shot below.`
          : `Auto-cast ${res.members.length} '${res.band_name}' members with solid-background portraits + 3-angle turnarounds and saved to Reference Library! Now generate this concert's Stage Hero Shot below.`;
      setCcMsg(msg);
      cache.invalidateQueries({ queryKey: ["character-casting", songId] });
      cache.invalidateQueries({ queryKey: ["deity-references"] });
    },
    onError: (err: unknown) => {
      setCcMsg(err instanceof Error ? err.message : String(err));
    },
  });

  const generateStageHero = useMutation({
    mutationFn: () =>
      api<{ candidate: { id: string; preview_url: string }; band_name: string }>(
        `/songs/${songId}/workflow/concert-band/stage-hero`,
        {
          method: "POST",
          body: JSON.stringify({ engine: ccEngine, tweak: ccTweak.trim() }),
        },
      ),
    onSuccess: () => {
      setCcMsg("Concert Stage Hero Shot generated! Review it below, regenerate with tweaks, or click 'Use as Concert Stage Reference'.");
      cache.invalidateQueries({ queryKey: ["character-casting", songId] });
    },
    onError: (err: unknown) => {
      setCcMsg(err instanceof Error ? err.message : String(err));
    },
  });

  const approveConcertCollage = useMutation({
    mutationFn: (candidateId: string) =>
      api<{ approved_collage_id: string; band_name: string; members: { name: string; role: string }[] }>(
        `/songs/${songId}/workflow/concert-collage/approve`,
        {
          method: "POST",
          body: JSON.stringify({ candidate_id: candidateId, engine: ccEngine }),
        },
      ),
    onSuccess: (res) => {
      setCcMsg(
        `Locked '${res.band_name}' Stage Hero + ${res.members.length} band member 3-angle references! Click 'Start / run Images step' below to generate all concert photos.`,
      );
      cache.invalidateQueries({ queryKey: ["character-casting", songId] });
      cache.invalidateQueries({ queryKey: ["deity-references"] });
      if (res.approved_collage_id && onApproved) {
        onApproved(res.approved_collage_id);
      }
    },
    onError: (err: unknown) => {
      setCcMsg(err instanceof Error ? err.message : String(err));
    },
  });

  const deleteConcertCollage = useMutation({
    mutationFn: (candidateId: string) =>
      api<{ deleted: string }>(
        `/songs/${songId}/workflow/concert-collage/candidates/${encodeURIComponent(candidateId)}`,
        { method: "DELETE" },
      ),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["character-casting", songId] });
    },
  });

  const data = casting.data;
  if (!data) return null;

  if (data.is_concert) {
    const cands = data.concert_collage_candidates || [];
    const members = data.concert_band_members || [];
    const hasMembers = members.length > 0;
    const allReusedMembers = hasMembers && members.every((m) => m.reused_from_library);
    const showMembersGrid = membersExpanded !== null ? membersExpanded : !allReusedMembers;
    const hasBandRef = Boolean(data.concert_collage_approved) && hasMembers;
    const concertExpanded = isOpen !== null ? isOpen : !hasBandRef;
    const busyAny = autoCastConcertBand.isPending || generateStageHero.isPending || approveConcertCollage.isPending;
    return (
      <div
        style={{
          border: `1px solid ${hasBandRef ? "#86efac" : "#fcd34d"}`,
          background: hasBandRef ? "#f0fdf4" : "#fffbeb",
          borderRadius: 12,
          padding: concertExpanded ? "0.95rem 1.1rem" : "0.65rem 1.05rem",
          display: "grid",
          gap: concertExpanded ? "0.85rem" : 0,
        }}
      >
        <div
          role="button"
          tabIndex={0}
          onClick={() => setIsOpen(!concertExpanded)}
          onKeyDown={(e) => {
            if (e.key === "Enter" || e.key === " ") {
              e.preventDefault();
              setIsOpen(!concertExpanded);
            }
          }}
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            gap: "0.75rem",
            flexWrap: "wrap",
            cursor: "pointer",
            userSelect: "none",
          }}
        >
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
            {concertExpanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
            <strong style={{ fontSize: "0.92rem", color: hasBandRef ? "#14532d" : "#78350f" }}>
              🎸 Concert Band Cast &amp; Stage Hero{data.band_name ? ` · ${data.band_name}` : ""}
            </strong>
            {hasBandRef && (
              <span
                style={{
                  background: "#15803d",
                  color: "#fff",
                  fontSize: "0.73rem",
                  fontWeight: 700,
                  padding: "0.18rem 0.6rem",
                  borderRadius: 999,
                }}
              >
                Locked · {members.length} members + Stage Hero
              </span>
            )}
          </div>
          <span style={{ fontSize: "0.78rem", color: hasBandRef ? "#166534" : "#92400e", fontWeight: 600 }}>
            {concertExpanded ? "Hide" : "Show cast & stage"}
          </span>
        </div>

        {concertExpanded && (
          <>
            {/* STEP 1: Band Member Solid-Background Portraits + 3-Angle Turnarounds (reusable across all concerts!) */}
            <div style={{ display: "grid", gap: "0.55rem", padding: "0.7rem", borderRadius: 10, background: "rgba(255,255,255,0.72)", border: "1px solid rgba(15,23,42,0.1)" }}>
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                <div>
                  <strong style={{ fontSize: "0.85rem", color: "#111827" }}>
                    Step 1 · Band Members (1 Unified 4-Pose Studio Sheet Each)
                  </strong>
                  <div style={{ fontSize: "0.76rem", color: "#4b5563" }}>
                    Saved permanently under <strong>{data.band_name || "Band"}</strong> in Reference Library — future concerts with this band reuse these for $0!
                  </div>
                </div>
                <div style={{ display: "flex", gap: "0.45rem", alignItems: "center", flexWrap: "wrap" }}>
                  {hasMembers && (
                    <button
                      type="button"
                      onClick={() => setMembersExpanded(!showMembersGrid)}
                      style={{
                        display: "inline-flex",
                        alignItems: "center",
                        gap: "0.28rem",
                        border: "1px solid #cbd5e1",
                        background: "#fff",
                        color: "#0f172a",
                        borderRadius: 8,
                        padding: "0.38rem 0.65rem",
                        fontSize: "0.78rem",
                        fontWeight: 600,
                        cursor: "pointer",
                      }}
                    >
                      {showMembersGrid ? <ChevronDown size={14} /> : <ChevronRight size={14} />}
                      {showMembersGrid ? `Hide ${members.length} members` : `Expand ${members.length} members`}
                    </button>
                  )}
                  <select
                    aria-label="Member casting model"
                    value={ccCastEngine}
                    onChange={(e) => setCcCastEngine(e.target.value as "z_image" | "gemini" | "gemini_pro" | "openai")}
                    style={{ width: "auto", margin: 0, fontSize: "0.8rem" }}
                  >
                    <option value="gemini">Nano Banana Standard (~$0.04 · Default)</option>
                    <option value="gemini_pro">Nano Banana Pro (~$0.15)</option>
                    <option value="z_image">Z-Image Turbo (Fast Studio · ~$0.01)</option>
                    <option value="openai">OpenAI GPT-Image</option>
                  </select>
                  <Button
                    disabled={busyAny}
                    onClick={() => {
                      setCcMsg("Auto-casting 4-pose band sheets (~15–25s)...");
                      autoCastConcertBand.mutate({});
                    }}
                  >
                    {autoCastConcertBand.isPending ? <RefreshCw size={14} /> : <Sparkles size={14} />}
                    {autoCastConcertBand.isPending
                      ? "Casting 4-pose sheets..."
                      : hasMembers
                        ? "Refresh / Load Saved Cast"
                        : "Auto-Cast Band (4-Pose Sheets)"}
                  </Button>
                </div>
              </div>

              {hasMembers && showMembersGrid && (
                <div style={{ display: "flex", gap: "0.65rem", flexWrap: "wrap", alignItems: "flex-start" }}>
                  {members.map((m) => {
                    const isUnifiedSheet = !m.turnaround_preview_url || m.turnaround_preview_url === m.preview_url;
                    return (
                      <div
                        key={`${m.name}-${m.asset_id}`}
                        style={{
                          width: 248,
                          background: "#fff",
                          borderRadius: 9,
                          border: "1px solid #d1d5db",
                          padding: "0.45rem",
                          display: "grid",
                          gap: "0.35rem",
                        }}
                      >
                        <div style={{ display: "flex", gap: "0.35rem", alignItems: "stretch" }}>
                          {m.preview_url && (
                            <AuthImg
                              url={m.preview_url}
                              alt={m.name}
                              onClick={() => setZoomUrl(m.preview_url)}
                              style={
                                isUnifiedSheet
                                  ? { width: "100%", height: 118, objectFit: "cover", borderRadius: 6, display: "block", cursor: "zoom-in" }
                                  : { width: 84, height: 84, objectFit: "cover", borderRadius: 6, display: "block", cursor: "zoom-in", flexShrink: 0 }
                              }
                            />
                          )}
                          {!isUnifiedSheet && m.turnaround_preview_url && (
                            <AuthImg
                              url={m.turnaround_preview_url}
                              alt={`${m.name} 3-angle turnaround`}
                              onClick={() => setZoomUrl(m.turnaround_preview_url || null)}
                              style={{ flex: 1, height: 84, objectFit: "cover", borderRadius: 6, display: "block", cursor: "zoom-in" }}
                            />
                          )}
                        </div>
                        <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.3rem" }}>
                          <div>
                            <div style={{ fontSize: "0.76rem", fontWeight: 700, color: "#111827" }}>{m.name}</div>
                            <div style={{ fontSize: "0.67rem", color: "#4b5563" }}>
                              {m.role}{m.turnaround_preview_url ? " · 4-pose ✓" : ""}
                            </div>
                          </div>
                          <button
                            type="button"
                            title={`Regenerate ${m.name} 4-pose sheet`}
                            disabled={busyAny}
                            onClick={() => {
                              setCcMsg(`Regenerating ${m.name}'s 4-pose studio sheet...`);
                              autoCastConcertBand.mutate({ forceMember: m.name });
                            }}
                            style={{
                              border: "1px solid #d1d5db",
                              background: "#f9fafb",
                              color: "#374151",
                              borderRadius: 6,
                              padding: "0.2rem 0.4rem",
                              fontSize: "0.68rem",
                              fontWeight: 600,
                              cursor: "pointer",
                            }}
                          >
                            ↻ Redo
                          </button>
                        </div>
                      </div>
                    );
                  })}
                </div>
              )}
            </div>

                {/* STEP 2: Per-Concert Arena & Band Stage Hero Shot */}
                <div style={{ display: "grid", gap: "0.55rem", padding: "0.7rem", borderRadius: 10, background: "rgba(255,255,255,0.72)", border: "1px solid rgba(15,23,42,0.1)" }}>
                  <div>
                    <strong style={{ fontSize: "0.85rem", color: "#111827" }}>
                      Step 2 · This Concert&apos;s Arena &amp; Stage Hero Shot (Locks Outfits &amp; Venue)
                    </strong>
                    <div style={{ fontSize: "0.76rem", color: "#4b5563" }}>
                      Places your locked band members on <strong>this concert&apos;s</strong> stage with their exact studio outfits &amp; instruments (zero collage frames).
                    </div>
                  </div>
                  <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}>
                    <select
                      aria-label="Stage hero image model"
                      value={ccEngine}
                      onChange={(e) => setCcEngine(e.target.value as "gemini" | "gemini_pro" | "openai")}
                      style={{ width: "auto", margin: 0, fontSize: "0.83rem" }}
                    >
                      <option value="gemini">Nano Banana Standard (~$0.04 · Default)</option>
                      <option value="gemini_pro">Nano Banana Pro (~$0.15 · Ultra)</option>
                      <option value="openai">OpenAI GPT-Image (Direct OpenAI)</option>
                    </select>
                    <input
                      value={ccTweak}
                      onChange={(e) => setCcTweak(e.target.value)}
                      placeholder="Optional arena/stage tweak (e.g. outdoor Hyderabad stadium night, neon cyan/gold lasers)..."
                      style={{ flex: 1, minWidth: 220, margin: 0, fontSize: "0.83rem" }}
                    />
                    <Button
                      disabled={busyAny || !hasMembers}
                      onClick={() => {
                        setCcMsg("Generating clean 16:9 Concert Stage Hero Shot with your locked band members...");
                        generateStageHero.mutate();
                      }}
                    >
                      {generateStageHero.isPending ? <RefreshCw size={14} /> : <Sparkles size={14} />}
                      {generateStageHero.isPending
                        ? "Generating stage hero..."
                        : cands.length > 0 || data.concert_collage_approved
                          ? "Regenerate Stage Hero"
                          : "Generate Stage Hero"}
                    </Button>
                  </div>
                </div>
                {ccMsg && (
                  <div style={{ fontSize: "0.78rem", color: "#166534", fontWeight: 600 }}>
                    {ccMsg}
                  </div>
                )}

              {cands.length > 0 && (
                <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(220px, 1fr))", gap: "0.7rem" }}>
                  {cands.map((cand) => (
                    <div
                      key={cand.id}
                      style={{
                        background: "#fff",
                        borderRadius: 10,
                        border: "1px solid #d1d5db",
                        padding: "0.5rem",
                        display: "grid",
                        gap: "0.45rem",
                      }}
                    >
                      <AuthImg
                        url={cand.preview_url}
                        alt={cand.label}
                        onClick={() => setZoomUrl(cand.preview_url)}
                        style={{ width: "100%", aspectRatio: "16/9", objectFit: "cover", borderRadius: 7, display: "block", cursor: "zoom-in" }}
                      />
                      <div style={{ fontSize: "0.75rem", color: "#374151", fontWeight: 600 }}>
                        {cand.label} ({cand.engine})
                      </div>
                      <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
                        <Button
                          variant="outline"
                          disabled={busyAny || deleteConcertCollage.isPending}
                          onClick={() => deleteConcertCollage.mutate(cand.id)}
                          style={{ padding: "0.35rem 0.5rem", color: "#b91c1c", borderColor: "#fca5a5" }}
                        >
                          <Trash2 size={13} />
                        </Button>
                        <Button
                          disabled={busyAny}
                          onClick={() => {
                            setCcMsg("Locking this Concert Stage Hero for all shots...");
                            approveConcertCollage.mutate(cand.id);
                          }}
                          style={{ flex: 1, fontSize: "0.76rem", padding: "0.35rem 0.55rem" }}
                        >
                          <Check size={13} />
                          Use as Concert Stage Reference
                        </Button>
                      </div>
                    </div>
                  ))}
                </div>
              )}

              {/* Active Locked Stage Hero preview */}
              {data.concert_collage_approved && data.concert_collage_url && (
                <div style={{ display: "flex", gap: "0.75rem", alignItems: "center", paddingTop: "0.4rem", borderTop: "1px solid #bbf7d0" }}>
                  <div style={{ width: 176, background: "#fff", borderRadius: 8, border: "2px solid #16a34a", padding: 4, flexShrink: 0 }}>
                    <AuthImg
                      url={data.concert_collage_url}
                      alt="Approved Concert Stage Hero"
                      onClick={() => setZoomUrl(data.concert_collage_url || null)}
                      style={{ width: "100%", aspectRatio: "16/9", objectFit: "cover", borderRadius: 6, display: "block", cursor: "zoom-in" }}
                    />
                  </div>
                  <div style={{ fontSize: "0.8rem", color: "#14532d" }}>
                    <strong>✅ Active Concert Stage Reference Locked</strong>
                    <div>Every concert photo below uses this Stage Hero + your band&apos;s locked 3-angle turnarounds.</div>
                  </div>
                </div>
              )}
            </>
        )}
            {zoomUrl && (() => {
              const concertGallery: { url: string; label: string }[] = [];
              const seen = new Set<string>();
              const pushItem = (url?: string | null, label?: string) => {
                if (!url || seen.has(url)) return;
                seen.add(url);
                concertGallery.push({ url, label: label || "Preview" });
              };
              for (const m of data.concert_band_members || []) {
                pushItem(m.preview_url, `${m.name} · ${m.role} (Studio Portrait)`);
                if (m.turnaround_preview_url) {
                  pushItem(m.turnaround_preview_url, `${m.name} · ${m.role} (3-Angle Pose)`);
                }
              }
              for (const cand of data.concert_collage_candidates || []) {
                pushItem(cand.preview_url, `Stage Hero · ${cand.label}`);
              }
              if (data.concert_collage_url) {
                pushItem(data.concert_collage_url, "Active Locked Concert Stage Hero");
              }
              return (
                <CastingLightbox
                  items={concertGallery}
                  activeUrl={zoomUrl}
                  onSelectUrl={(u) => setZoomUrl(u)}
                  onClose={() => setZoomUrl(null)}
                />
              );
            })()}
          </div>
        );
  }

  const hasReferences = Boolean(data.approved) || Boolean(data.library_matches && data.library_matches.length > 0);
        const autoOpen = Boolean(data.requires_manual_casting);
        const expanded = isOpen !== null ? isOpen : autoOpen;

        return (
        <div
          style={{
            padding: "0.7rem 0.95rem",
            borderRadius: "10px",
            border: "1px solid rgba(180, 125, 25, 0.3)",
            background: "rgba(255, 245, 220, 0.25)",
            display: "grid",
            gap: expanded ? "0.65rem" : "0",
            marginBottom: "0.85rem",
          }}
        >
          <div
            role="button"
            tabIndex={0}
            onClick={() => setIsOpen(!expanded)}
            onKeyDown={(e) => {
              if (e.key === "Enter" || e.key === " ") {
                e.preventDefault();
                setIsOpen(!expanded);
              }
            }}
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: "0.5rem",
              cursor: "pointer",
              userSelect: "none",
            }}
          >
            <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
              {expanded ? <ChevronDown size={16} /> : <ChevronRight size={16} />}
              <div>
                <strong style={{ fontSize: "0.92rem", display: "inline-flex", alignItems: "center", gap: "0.35rem" }}>
                  <UserCheck size={16} />
                  Character Casting &amp; Reference Lock ({activeChar || data.character_name || "Main Character"} · {selectedStyle || data.image_style})
                </strong>
                {expanded ? (
                  <small style={{ display: "block", opacity: 0.78 }}>
                    Approve 1 portrait first (or reuse a portrait from your Reference Library) so every generated scene keeps the exact same face, sacred adornments &amp; wardrobe.
                  </small>
                ) : (
                  <small style={{ display: "block", opacity: 0.75 }}>
                    {data.approved
                      ? `Active reference: ${data.approved.title} — click to change or upload`
                      : hasReferences
                        ? `${data.library_matches?.length || 0} matching reference image(s) in library — click to choose or generate`
                        : "Auto-cast enabled: a grand epic character reference will be generated & saved to your Reference Library automatically — click to customize"}
                  </small>
                )}
              </div>
            </div>
            <div style={{ display: "flex", alignItems: "center", gap: "0.45rem" }}>
              {data.approved && (
                <span
                  className="badge"
                  style={{ background: "#2e7d32", color: "#fff", fontSize: "0.75rem", padding: "0.25rem 0.55rem" }}
                >
                  Locked for all scenes
                </span>
              )}
              <small style={{ opacity: 0.65, fontSize: "0.76rem" }}>{expanded ? "Hide" : "Expand"}</small>
            </div>
          </div>

          {expanded && (
            <>
              {/* Multi-Character Stepper Pills (loops through Jatayu -> Ravana -> Goddess Sita etc.) */}
              {data.characters && data.characters.length > 1 && (
                <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap", alignItems: "center" }}>
                  <small style={{ opacity: 0.72, fontWeight: 600 }}>Characters:</small>
                  {data.characters.map((ch, idx) => {
                    const isCurrent = ch.name.toLowerCase() === (activeChar || data.character_name || "").toLowerCase();
                    return (
                      <button
                        key={ch.name}
                        type="button"
                        onClick={(e) => {
                          e.stopPropagation();
                          setSelectedChar(ch.name);
                          setTurnaroundBanner(null);
                        }}
                        style={{
                          display: "inline-flex",
                          alignItems: "center",
                          gap: "0.3rem",
                          padding: "0.28rem 0.65rem",
                          borderRadius: "999px",
                          fontSize: "0.78rem",
                          fontWeight: isCurrent ? 700 : 500,
                          cursor: "pointer",
                          border: isCurrent
                            ? "2px solid #8a5a00"
                            : ch.approved
                              ? "1px solid rgba(46,125,50,0.45)"
                              : "1px solid rgba(0,0,0,0.18)",
                          background: isCurrent
                            ? "#fff3cd"
                            : ch.approved
                              ? "rgba(46,125,50,0.12)"
                              : "#fff",
                          color: ch.approved ? "#1b5e20" : "#222",
                        }}
                      >
                        <span>{ch.approved ? "✓" : `${idx + 1}.`}</span>
                        <span>{ch.name}</span>
                      </button>
                    );
                  })}
                  <small style={{ opacity: 0.72, marginLeft: "0.25rem" }}>
                    ({data.characters.filter((c) => c.approved).length}/{data.characters.length} locked)
                  </small>
                </div>
              )}

              {/* Auto 4-Angle Turnaround Live Status & Thumbnails */}
              {turnaroundBanner &&
                turnaroundBanner.charName.trim().toLowerCase() === (data.character_name || "").trim().toLowerCase() && (
                  <div
                    style={{
                      padding: "0.55rem 0.75rem",
                      borderRadius: "8px",
                      background: turnaroundBanner.status === "done" ? "rgba(46, 125, 50, 0.08)" : "rgba(99, 102, 241, 0.08)",
                      border: `1px solid ${turnaroundBanner.status === "done" ? "rgba(46, 125, 50, 0.28)" : "rgba(99, 102, 241, 0.25)"}`,
                      display: "grid",
                      gap: "0.45rem",
                    }}
                  >
                    <div style={{ fontSize: "0.82rem", fontWeight: 600 }}>
                      {turnaroundBanner.status === "running"
                        ? `✨ Auto-generating 4-angle turnaround sheet for ${turnaroundBanner.charName} (Front Face · 90° Side Profile · Full-Body Front · Full-Body Back)...`
                        : turnaroundBanner.status === "done"
                          ? `✓ 4-angle studio turnaround saved for ${turnaroundBanner.charName} (Front · Side · Full · Back)`
                          : `⚠️ Could not auto-extract turnaround for ${turnaroundBanner.charName} — you can retry from their pill above.`}
                    </div>
                    {turnaroundBanner.status === "done" && (turnaroundBanner.views?.length || 0) > 0 && (
                      <div
                        style={{
                          display: "grid",
                          gridTemplateColumns:
                            turnaroundBanner.views!.length === 1
                              ? "minmax(220px, 460px)"
                              : "repeat(4, minmax(90px, 130px))",
                          gap: "0.5rem",
                        }}
                      >
                        {turnaroundBanner.views!.map((v) => (
                          <div key={v.key} style={{ display: "grid", gap: "0.2rem", textAlign: "center" }}>
                            <AuthImg url={v.preview_url} alt={v.label} onClick={() => setZoomUrl(v.preview_url)} />
                            <small style={{ fontSize: "0.72rem", fontWeight: 600 }}>
                              {v.key === "sheet" ? "Unified 4-Pose Reference Sheet" : v.label}
                            </small>
                          </div>
                        ))}
                      </div>
                    )}
                  </div>
                )}

              {/* Approved Portrait Banner */}
              {data.approved && (
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    gap: "0.75rem",
                    padding: "0.55rem 0.7rem",
                    borderRadius: "8px",
                    background: "rgba(46, 125, 50, 0.08)",
                    border: "1px solid rgba(46, 125, 50, 0.28)",
                  }}
                >
                  <div style={{ width: "64px", flexShrink: 0 }}>
                    <AuthImg url={data.approved.preview_url} alt={data.approved.title} onClick={() => setZoomUrl(data.approved!.preview_url)} />
                  </div>
                  <div style={{ flex: 1, fontSize: "0.84rem" }}>
                    <strong>Active Character Reference:</strong> {data.approved.title}
                    <div style={{ opacity: 0.75, fontSize: "0.76rem", marginTop: "0.15rem" }}>
                      Tags: {(data.approved.tags || []).join(", ")} — Saved in Reference Library &amp; ready for image generation.
                    </div>
                  </div>
                  {!(data.approved.tags || []).includes("studio-portrait") && (
                    <Button
                      variant="ghost"
                      disabled={extractStudioPortrait.isPending}
                      onClick={() => extractStudioPortrait.mutate({ character: activeChar || data.character_name, asset_id: data.approved?.id })}
                      title="Creates 4 clean neutral-gray studio turnaround references (Front Face · 90° Side Profile · Full-Body Front · Full-Body Back) preserving 100% of this exact likeness and wardrobe from every angle"
                    >
                      <Sparkles size={14} />
                      {extractStudioPortrait.isPending ? "Generating 4-angle turnaround (~15s)..." : "Extract 4-angle turnaround (Front · Side · Full · Back)"}
                    </Button>
                  )}
                </div>
              )}

              {/* Matching Portraits in Reference Library */}
              {(data.library_matches && data.library_matches.length > 0) && (
                <div
                  style={{
                    padding: "0.6rem 0.75rem",
                    borderRadius: "8px",
                    background: "rgba(33, 150, 243, 0.06)",
                    border: "1px solid rgba(33, 150, 243, 0.24)",
                    display: "grid",
                    gap: "0.5rem",
                  }}
                >
                  <strong style={{ fontSize: "0.84rem" }}>
                    Reference Library matches for {data.character_name} ({data.library_matches.length})
                  </strong>
                  <div style={{ display: "flex", gap: "0.65rem", overflowX: "auto", paddingBottom: "0.2rem" }}>
                    {data.library_matches.map((item) => {
                      const isTurnaround = (data.turnaround_ids || []).includes(item.id);
                      const isLocked = data.approved?.id === item.id || isTurnaround;
                      return (
                        <div
                          key={item.id}
                          style={{
                            width: "140px",
                            flexShrink: 0,
                            padding: "0.4rem",
                            borderRadius: "8px",
                            background: "#fff",
                            border: isLocked ? "2px solid #2e7d32" : "1px solid rgba(0,0,0,0.12)",
                            display: "grid",
                            gap: "0.35rem",
                          }}
                        >
                          <AuthImg url={item.preview_url} alt={item.title} onClick={() => setZoomUrl(item.preview_url)} />
                          <small style={{ fontSize: "0.72rem", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={item.title}>
                            {item.title}
                          </small>
                          <Button
                            disabled={selectPortrait.isPending || isLocked}
                            onClick={() => selectPortrait.mutate({ library_asset_id: item.id })}
                            style={{ width: "100%", justifyContent: "center", fontSize: "0.74rem", padding: "0.28rem 0.4rem" }}
                          >
                            <Check size={12} />
                            {isTurnaround ? "Locked (4-Angle)" : isLocked ? "Active" : "Use reference"}
                          </Button>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Cast Existing Actor (Alias · $0) — reuse any saved actor's 4-angle portraits & voice for this character name! */}
              {data.library_actors && data.library_actors.length > 0 && (
                <div
                  style={{
                    padding: "0.6rem 0.75rem",
                    borderRadius: "10px",
                    background: "rgba(16, 185, 129, 0.06)",
                    border: "1px solid rgba(16, 185, 129, 0.28)",
                    display: "grid",
                    gap: "0.45rem",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "0.4rem" }}>
                    <strong style={{ fontSize: "0.82rem", color: "#065f46" }}>
                      🎭 Cast Existing Actor as &ldquo;{data.character_name}&rdquo; (Alias · $0 — reuses 4-angle portraits &amp; voice)
                    </strong>
                    {data.alias_of && (
                      <span style={{ fontSize: "0.74rem", fontWeight: 700, padding: "0.12rem 0.5rem", borderRadius: "999px", background: "#059669", color: "#fff" }}>
                        Alias of {data.alias_of}
                      </span>
                    )}
                  </div>
                  <div style={{ display: "flex", gap: "0.55rem", overflowX: "auto", paddingBottom: "0.15rem" }}>
                    {data.library_actors.map((actor) => {
                      const isCurrentAlias =
                        data.approved?.id === actor.asset_id ||
                        (data.alias_of || "").toLowerCase() === actor.actor_name.toLowerCase();
                      return (
                        <div
                          key={`${actor.actor_name}-${actor.asset_id}`}
                          style={{
                            width: "132px",
                            flexShrink: 0,
                            padding: "0.35rem",
                            borderRadius: "8px",
                            background: "#fff",
                            border: isCurrentAlias ? "2px solid #059669" : "1px solid rgba(0,0,0,0.12)",
                            display: "grid",
                            gap: "0.28rem",
                          }}
                        >
                          <AuthImg url={actor.preview_url} alt={actor.actor_name} onClick={() => setZoomUrl(actor.preview_url)} />
                          <div style={{ fontSize: "0.74rem", fontWeight: 700, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={actor.actor_name}>
                            {actor.actor_name}
                          </div>
                          <div style={{ fontSize: "0.66rem", color: "#4b5563", overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }} title={actor.voice_label || ""}>
                            {actor.turnaround_count > 0 ? `${actor.turnaround_count} angles` : "1 portrait"}
                            {actor.voice_label ? ` · ${actor.voice_label.split("(")[0].trim()}` : ""}
                          </div>
                          <Button
                            disabled={selectPortrait.isPending || isCurrentAlias}
                            onClick={() =>
                              selectPortrait.mutate({
                                library_asset_id: actor.asset_id,
                                alias_actor_name: actor.actor_name,
                              })
                            }
                            style={{ width: "100%", justifyContent: "center", fontSize: "0.7rem", padding: "0.24rem 0.35rem" }}
                          >
                            <Check size={11} />
                            {isCurrentAlias ? "Active Alias" : "Use ($0)"}
                          </Button>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}

              {/* Controls: engine selector + optional styling tweak + Generate / Regenerate 3 versions */}
              <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap", alignItems: "center" }}>
                <select
                  aria-label="Character casting engine"
                  value={activeEngine}
                  onChange={(e) => setCastingEngine(e.target.value)}
                  style={{ width: "auto", margin: 0, fontSize: "0.84rem" }}
                >
                  <option value="z_image">Z-Image Turbo (Best for Humans · $0.01)</option>
                  <option value="gemini">Nano Banana (Best for Deities &amp; Sacred Art)</option>
                  <option value="openai">OpenAI GPT-Image (Direct OpenAI · No fal.ai)</option>
                </select>
                <input
                  value={tweakNotes}
                  onChange={(e) => setTweakNotes(e.target.value)}
                  placeholder="Optional look tweak (e.g. brighter kumkum tilak, rudraksha mala, saffron silk shawl, warm radiant smile)"
                  style={{ flex: 2, minWidth: "240px", margin: 0, fontSize: "0.84rem" }}
                />
                <input
                  value={extraTags}
                  onChange={(e) => setExtraTags(e.target.value)}
                  placeholder="Optional tags for library"
                  style={{ flex: 0.8, minWidth: "150px", margin: 0, fontSize: "0.84rem" }}
                />
                <Button
                  disabled={generate3.isPending}
                  onClick={() => generate3.mutate()}
                >
                  {data.candidates.length > 0 ? <RefreshCw size={14} /> : <Sparkles size={14} />}
                  {generate3.isPending
                    ? "Generating 3 portraits (~8s)..."
                    : data.candidates.length > 0
                      ? "Regenerate 3 more versions"
                      : "Generate 3 character versions"}
                </Button>
                <input
                  ref={fileInputRef}
                  type="file"
                  accept="image/png,image/jpeg,image/webp"
                  style={{ display: "none" }}
                  onChange={(e) => {
                    const f = e.target.files?.[0];
                    if (f) {
                      uploadReference.mutate(f);
                      e.target.value = "";
                    }
                  }}
                />
                <Button
                  variant="ghost"
                  disabled={uploadReference.isPending}
                  onClick={() => fileInputRef.current?.click()}
                >
                  <Upload size={14} />
                  {uploadReference.isPending ? "Uploading..." : "Upload reference image"}
                </Button>
                {data.candidates.length > 0 && (
                  <Button
                    variant="ghost"
                    disabled={clearCandidates.isPending}
                    onClick={() => clearCandidates.mutate()}
                  >
                    <Trash2 size={14} />
                    {clearCandidates.isPending ? "Clearing..." : "Clear generated images"}
                  </Button>
                )}
              </div>

              {(generate3.error || selectPortrait.error || uploadReference.error || extractStudioPortrait.error) && (
                <small style={{ color: "#b71c1c" }}>
                  {String(
                    (generate3.error || selectPortrait.error || uploadReference.error || extractStudioPortrait.error) instanceof Error
                      ? (generate3.error || selectPortrait.error || uploadReference.error || extractStudioPortrait.error)?.message
                      : "Action failed",
                  )}
                </small>
              )}

              {/* 3 Side-by-Side Candidates */}
              {casting.isPlaceholderData ? (
                <div style={{ padding: "0.75rem", fontSize: "0.84rem", opacity: 0.72 }}>
                  Loading {activeChar} casting state…
                </div>
              ) : data.candidates.length > 0 && (
                <div
                  style={{
                    display: "grid",
                    gridTemplateColumns: "repeat(auto-fit, minmax(170px, 1fr))",
                    gap: "0.75rem",
                  }}
                >
                  {data.candidates.map((cand, idx) => (
                    <div
                      key={cand.id}
                      style={{
                        padding: "0.5rem",
                        borderRadius: "9px",
                        background: cand.recommended ? "rgba(46, 125, 50, 0.06)" : "#fff",
                        border: cand.recommended ? "2px solid #2e7d32" : "1px solid rgba(0,0,0,0.12)",
                        display: "grid",
                        gap: "0.45rem",
                        alignContent: "start",
                      }}
                    >
                      {cand.recommended && (
                        <div
                          style={{
                            display: "inline-flex",
                            alignItems: "center",
                            gap: "0.3rem",
                            background: "#2e7d32",
                            color: "#fff",
                            fontSize: "0.72rem",
                            fontWeight: 600,
                            padding: "0.2rem 0.5rem",
                            borderRadius: "6px",
                            width: "fit-content",
                          }}
                        >
                          ★ AI Recommended (Most Authentic)
                        </div>
                      )}
                      <AuthImg url={cand.preview_url} alt={cand.label} onClick={() => setZoomUrl(cand.preview_url)} />
                      <div style={{ fontSize: "0.8rem", fontWeight: 600 }}>
                        Version {idx + 1} · {cand.label}
                      </div>
                      {cand.recommended && cand.recommendation_reason && (
                        <small style={{ fontSize: "0.74rem", lineHeight: 1.35, color: "#1b5e20" }}>
                          {cand.recommendation_reason}
                        </small>
                      )}
                      <Button
                        disabled={selectPortrait.isPending}
                        onClick={() => selectPortrait.mutate({ candidate_id: cand.id })}
                      >
                        <Check size={14} />
                        {selectPortrait.isPending ? "Saving..." : "Select & Save to Library"}
                      </Button>
                    </div>
                  ))}
                </div>
              )}
              {/* Character Voice Mapping (Lead vs Supporting — Distinct Auto-Assigned Voices) */}
              {(charVoices.data?.characters?.length || 0) > 0 && (
                <div
                  style={{
                    marginTop: "0.4rem",
                    padding: "0.7rem 0.85rem",
                    borderRadius: "10px",
                    background: "rgba(99, 102, 241, 0.05)",
                    border: "1px solid rgba(99, 102, 241, 0.2)",
                    display: "grid",
                    gap: "0.45rem",
                  }}
                >
                  <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "0.4rem" }}>
                    <strong style={{ fontSize: "0.84rem" }}>
                      🎙️ Character Voice Mapping ({charVoices.data!.language.toUpperCase()} · Lead vs Supporting)
                    </strong>
                    <small style={{ opacity: 0.75, fontSize: "0.74rem" }}>
                      Auto-assigned distinct voices by gender &amp; role — switch any character below
                    </small>
                  </div>
                  <div style={{ display: "grid", gap: "0.4rem" }}>
                    {charVoices.data!.characters.map((ch) => {
                      const isLead = ch.billing === "lead";
                      return (
                        <div
                          key={ch.name}
                          style={{
                            display: "flex",
                            alignItems: "center",
                            justifyContent: "space-between",
                            gap: "0.6rem",
                            flexWrap: "wrap",
                            padding: "0.4rem 0.55rem",
                            borderRadius: "8px",
                            background: "#fff",
                            border: "1px solid rgba(0,0,0,0.08)",
                          }}
                        >
                          <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
                            <span
                              style={{
                                fontSize: "0.68rem",
                                fontWeight: 700,
                                textTransform: "uppercase",
                                padding: "0.14rem 0.45rem",
                                borderRadius: "999px",
                                background: isLead ? "#fef3c7" : "#e5e7eb",
                                color: isLead ? "#92400e" : "#374151",
                              }}
                            >
                              {isLead ? "★ Lead" : ch.billing || "Supporting"}
                            </span>
                            <strong style={{ fontSize: "0.83rem" }}>{ch.name}</strong>
                            <small style={{ opacity: 0.68, fontSize: "0.74rem" }}>
                              ({ch.gender}{ch.role ? ` · ${ch.role}` : ""})
                            </small>
                          </div>
                          <select
                            value={ch.voice_id}
                            disabled={saveCharVoice.isPending}
                            onChange={(e) => {
                              const picked = (charVoices.data?.voice_options || []).find((o) => o.id === e.target.value);
                              if (picked) {
                                saveCharVoice.mutate({ name: ch.name, opt: picked });
                              }
                            }}
                            style={{ width: "auto", minWidth: "240px", fontSize: "0.8rem", padding: "0.28rem 0.45rem" }}
                          >
                            {(charVoices.data?.voice_options || []).map((opt) => (
                              <option key={opt.id} value={opt.id}>
                                {opt.gender === "female" ? "♀ " : "♂ "}{opt.label}
                              </option>
                            ))}
                          </select>
                        </div>
                      );
                    })}
                  </div>
                </div>
              )}
            </>
          )}

          {/* Click-to-zoom full-size lightbox with Prev/Next navigation */}
          {zoomUrl && (() => {
            const castGallery: { url: string; label: string }[] = [];
            const seen = new Set<string>();
            const pushItem = (url?: string | null, label?: string) => {
              if (!url || seen.has(url)) return;
              seen.add(url);
              castGallery.push({ url, label: label || "Character Preview" });
            };
            if (data.approved?.preview_url) {
              pushItem(data.approved.preview_url, data.approved.title);
            }
            for (const cand of data.candidates || []) {
              pushItem(cand.preview_url, cand.label);
            }
            for (const item of data.library_matches || []) {
              pushItem(item.preview_url, item.title);
            }
            for (const actor of data.library_actors || []) {
              pushItem(actor.preview_url, actor.actor_name);
            }
            return (
              <CastingLightbox
                items={castGallery}
                activeUrl={zoomUrl}
                onSelectUrl={(u) => setZoomUrl(u)}
                onClose={() => setZoomUrl(null)}
              />
            );
          })()}
        </div>
        );
  }
