import { CastSelector, SceneFields, readScenes } from "../components/SceneFields";
import { VFXFields, readVFX } from "../components/VFXFields";
import { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { api, useStudio, type Page, type Performer } from "../api";
import { Button, ErrorNotice, PageHeading } from "../components/ui";
import { ComposerStyle } from "../components/ComposerStyle";
import { SearchableChoice } from "../components/SearchableChoice";
import { WorkspaceBudget } from "../components/WorkspaceBudget";
import {
  OVERLAY_POSITIONS,
  OVERLAY_STYLES,
  TitleOverlayPreview,
  useStudioImageBlob,
  type StudioImage,
} from "./Images";
import { languageChoices, cultureChoices } from "../components/artistChoices";
import {
  FORMAT_CATEGORIES,
  SUB_FORMAT_BY_KEY,
  subFormatsForCategory,
  type FormatCategory,
  type SubFormatKey,
  type SubFormatSpec,
} from "../components/formatCatalog";

type ShotModelPlan = {
  shot_type: string;
  image_model?: string;
  image_prompt?: string;
  video_model?: string;
  video_prompt?: string;
  fal_model?: string;
  choreography: string;
  reason: string;
};
type Briefs = {
  suggested_title?: string;
  chosen_story_theme?: string;
  protagonist_visual_bible?: string;
  story_summary?: string;
  lyrics_brief: string;
  music_brief: string;
  image_brief: string;
  choreography_plan?: ShotModelPlan[];
};
type Plan = {
  id: string;
  status: string;
  selection: Record<string, unknown>;
  generated: Partial<Briefs>;
  effective: Partial<Briefs>;
  estimate_microusd: number;
  actual_microusd: number | null;
  provider: { platform?: string; model?: string };
  error: string | null;
  song_id: string | null;
  lyrics_document_id: string | null;
};
const money = (n: number) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    maximumFractionDigits: 6,
  }).format(n / 1e6);
function BriefReview({
  plan,
  onStart,
  pending,
}: {
  plan: Plan;
  onStart: (title: string, briefs: Briefs) => void;
  pending: boolean;
}) {
  const defaultTitle = String(
    plan.selection.title || plan.effective.suggested_title || "",
  );
  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        const f = new FormData(e.currentTarget);
        const title = String(f.get("title") || "").trim();
        onStart(title, {
          suggested_title: title,
          lyrics_brief: String(f.get("lyrics_brief")),
          music_brief: String(f.get("music_brief")),
          image_brief: String(f.get("image_brief")),
          choreography_plan: plan.effective.choreography_plan,
        });
      }}
    >
      <p>
        Review or edit the generated song title and briefs. The exact text saved
        here takes priority in the following steps.
      </p>
      <label>
        Song name (auto-populated by LLM — editable)
        <input
          name="title"
          defaultValue={defaultTitle}
          maxLength={160}
          placeholder="Song title"
        />
      </label>
      {(["lyrics_brief", "music_brief", "image_brief"] as const).map((key) => (
        <label key={key}>
          {key === "lyrics_brief"
            ? "Lyrics brief — user override"
            : key === "music_brief"
              ? "Music brief — user override"
              : "Image brief — user override"}
          <textarea
            name={key}
            defaultValue={plan.effective[key] || ""}
            required
            minLength={5}
            maxLength={key === "music_brief" ? 600 : 6000}
            rows={5}
          />
        </label>
      ))}
      {plan.effective.choreography_plan && plan.effective.choreography_plan.length > 0 && (
        <div
          style={{
            padding: "0.85rem",
            borderRadius: "10px",
            border: "1px solid rgba(0,0,0,0.08)",
            background: "rgba(0,0,0,0.02)",
            display: "grid",
            gap: "0.5rem",
          }}
        >
          <strong style={{ fontSize: "0.92rem" }}>
            Choreography &amp; fal.ai motion model plan (auto-routed per shot)
          </strong>
          <div style={{ display: "grid", gap: "0.45rem" }}>
            {plan.effective.choreography_plan.map((item, idx) => (
              <div
                key={idx}
                style={{
                  padding: "0.55rem 0.7rem",
                  borderRadius: "8px",
                  background: "var(--surface, #fff)",
                  border: "1px solid rgba(0,0,0,0.08)",
                  display: "grid",
                  gap: "0.2rem",
                  fontSize: "0.85rem",
                }}
              >
                <div style={{ display: "flex", justifyContent: "space-between", gap: "0.5rem", flexWrap: "wrap" }}>
                  <strong>{item.shot_type}</strong>
                  <div style={{ display: "flex", gap: "0.35rem", flexWrap: "wrap" }}>
                    {item.image_model && (
                      <span className="badge mono" style={{ fontSize: "0.72rem" }}>
                        img: {item.image_model}
                      </span>
                    )}
                    <span className="badge mono" style={{ fontSize: "0.72rem" }}>
                      vid: {item.video_model || item.fal_model}
                    </span>
                  </div>
                </div>
                <span>{item.choreography}</span>
                <small style={{ opacity: 0.72 }}>{item.reason}</small>
              </div>
            ))}
          </div>
        </div>
      )}
      <Button disabled={pending}>Use reviewed briefs & start song flow</Button>
      <small>
        Creates the song and a priced lyrics proposal. Lyrics, music and images
        retain their normal review and paid approvals.
      </small>
    </form>
  );
}

const musicalGenreChoices = [
  { value: "Cinematic melody", label: "Cinematic melody" },
  { value: "Romantic melody", label: "Romantic melody" },
  { value: "Mass beats / Dance anthem", label: "Mass beats / Dance anthem" },
  { value: "Folk / Regional folk", label: "Folk / Regional folk" },
  { value: "Folk dance / Teenmaar / Kuthu", label: "Folk dance / Teenmaar / Kuthu" },
  { value: "Carnatic fusion", label: "Carnatic fusion" },
  { value: "Hindustani classical fusion", label: "Hindustani classical fusion" },
  { value: "Retro / 90s film melody", label: "Retro / 90s film melody" },
  { value: "Spiritual / Devotional / Bhajan / Keerthana", label: "Spiritual / Devotional / Bhajan / Keerthana" },
  { value: "Spiritual / Meditative / Sacred Chant", label: "Spiritual / Meditative / Sacred Chant" },
  { value: "High-Energy Spiritual / Tandava Devotional Chant", label: "High-Energy Spiritual / Tandava Devotional Chant" },
  { value: "Sufi / Qawwali fusion", label: "Sufi / Qawwali fusion" },
  { value: "Bollywood pop / Filmi", label: "Bollywood pop / Filmi" },
  { value: "Punjabi pop / Bhangra", label: "Punjabi pop / Bhangra" },
  { value: "Acoustic unplugged / Indie folk", label: "Acoustic unplugged / Indie folk" },
  { value: "Pop / Modern Pop", label: "Pop / Modern Pop" },
  { value: "Synth-pop / Electronic dance (EDM)", label: "Synth-pop / Electronic dance (EDM)" },
  { value: "R&B / Soul / Neo-Soul", label: "R&B / Soul / Neo-Soul" },
  { value: "Hip-Hop / Rap / Trap", label: "Hip-Hop / Rap / Trap" },
  { value: "Rock / Pop-Rock / Arena Rock", label: "Rock / Pop-Rock / Arena Rock" },
  { value: "Indie Rock / Alternative", label: "Indie Rock / Alternative" },
  { value: "Jazz / Blues / Lounge", label: "Jazz / Blues / Lounge" },
  { value: "Lo-fi chill / Ambient", label: "Lo-fi chill / Ambient" },
  { value: "Cinematic orchestral / Epic score", label: "Cinematic orchestral / Epic score" },
  { value: "Acoustic ballad / Piano ballad", label: "Acoustic ballad / Piano ballad" },
  { value: "Country / Americana", label: "Country / Americana" },
  { value: "Latin / Salsa / Reggaeton", label: "Latin / Salsa / Reggaeton" },
  { value: "Afrobeats / Dancehall", label: "Afrobeats / Dancehall" },
  { value: "K-Pop / J-Pop", label: "K-Pop / J-Pop" },
  { value: "Ghazal / Semi-classical", label: "Ghazal / Semi-classical" },
  { value: "Live studio jam / Fusion band", label: "Live studio jam / Fusion band" },
  { value: "Live concert / Stadium anthem", label: "Live concert / Stadium anthem" },
];

const danceStyleChoices = [
  { value: "auto", label: "Auto (match culture, region & mood)" },
  { value: "High-energetic song with catchy viral hook step", label: "High-energetic song with catchy viral hook step" },
  { value: "Slow walking & hand-in-hand stroll", label: "Slow walking & hand-in-hand stroll" },
  { value: "Slow romantic movements & gentle twirls", label: "Slow romantic movements & gentle twirls" },
  { value: "Light romantic couple swaying", label: "Light romantic couple swaying" },
  { value: "Expressive acting & subtle gestures (Abhinaya)", label: "Expressive acting & subtle gestures (Abhinaya)" },
  { value: "Spiritual / Devotional / soulful meditative poise", label: "Spiritual / Devotional / soulful meditative poise" },
  { value: "South Indian romantic movie choreography (Tollywood / Kollywood)", label: "South Indian romantic movie choreography (Tollywood / Kollywood)" },
  { value: "South Indian mass beats & energetic footwork", label: "South Indian mass beats & energetic footwork" },
  { value: "Telugu / South Indian item song (high-energy mass special dance)", label: "Telugu / South Indian item song (high-energy mass special dance)" },
  { value: "South Indian folk (Teenmaar / Kuthu / Dappu)", label: "South Indian folk (Teenmaar / Kuthu / Dappu)" },
  { value: "Bharatanatyam classical / fusion", label: "Bharatanatyam classical / fusion" },
  { value: "Kuchipudi classical / fusion", label: "Kuchipudi classical / fusion" },
  { value: "Kathakali / Mohiniyattam grace", label: "Kathakali / Mohiniyattam grace" },
  { value: "North Indian Bhangra / Giddha / Punjabi", label: "North Indian Bhangra / Giddha / Punjabi" },
  { value: "North Indian Kathak classical & spins", label: "North Indian Kathak classical & spins" },
  { value: "West Indian Garba / Dandiya Raas", label: "West Indian Garba / Dandiya Raas" },
  { value: "West Indian Lavani / Marathi folk", label: "West Indian Lavani / Marathi folk" },
  { value: "East Indian Bihu / Assamese folk", label: "East Indian Bihu / Assamese folk" },
  { value: "East Indian Odissi / Manipuri / Bengali folk", label: "East Indian Odissi / Manipuri / Bengali folk" },
  { value: "Bollywood romantic film choreography", label: "Bollywood romantic film choreography" },
  { value: "Bollywood energetic / Sangeet dance", label: "Bollywood energetic / Sangeet dance" },
  { value: "Hollywood cinematic musical / jazz", label: "Hollywood cinematic musical / jazz" },
  { value: "Hip-hop & urban street dance", label: "Hip-hop & urban street dance" },
  { value: "Pop / K-Pop synchronized choreography", label: "Pop / K-Pop synchronized choreography" },
  { value: "Contemporary & lyrical modern dance", label: "Contemporary & lyrical modern dance" },
  { value: "Salsa / Bachata / Latin partner dance", label: "Salsa / Bachata / Latin partner dance" },
  { value: "Waltz / Ballroom / Tango", label: "Waltz / Ballroom / Tango" },
  { value: "Ballet / Neoclassical", label: "Ballet / Neoclassical" },
  { value: "Breakdance / Popping / Locking", label: "Breakdance / Popping / Locking" },
  { value: "Afrobeats / Dancehall groove", label: "Afrobeats / Dancehall groove" },
  { value: "Flamenco / Spanish expressive dance", label: "Flamenco / Spanish expressive dance" },
  { value: "Freestyle party / club dance", label: "Freestyle party / club dance" },
];

function LibraryImageThumb({
  img,
  order,
  onToggle,
}: {
  img: StudioImage;
  order: number;
  onToggle: () => void;
}) {
  const blob = useStudioImageBlob(img.preview_url);
  const selected = order > 0;
  return (
    <button
      type="button"
      onClick={onToggle}
      style={{
        position: "relative",
        padding: "0.3rem",
        borderRadius: "8px",
        border: selected ? "2px solid #4f772d" : "1px solid rgba(0,0,0,0.14)",
        background: selected ? "rgba(79,119,45,0.1)" : "#fff",
        cursor: "pointer",
        textAlign: "left",
        width: "148px",
        display: "grid",
        gap: "0.25rem",
      }}
      title={img.title}
    >
      {selected && (
        <span
          style={{
            position: "absolute",
            top: "6px",
            right: "6px",
            background: "#4f772d",
            color: "#fff",
            borderRadius: "999px",
            fontSize: "0.72rem",
            fontWeight: 700,
            padding: "0.1rem 0.42rem",
            zIndex: 2,
          }}
        >
          #{order}
        </span>
      )}
      <div
        style={{
          width: "100%",
          aspectRatio: "16 / 9",
          borderRadius: "5px",
          overflow: "hidden",
          background: "rgba(0,0,0,0.06)",
        }}
      >
        {blob && (
          <img
            src={blob}
            alt={img.title}
            style={{ width: "100%", height: "100%", objectFit: "cover", display: "block" }}
          />
        )}
      </div>
      <span
        style={{
          fontSize: "0.75rem",
          fontWeight: selected ? 600 : 500,
          whiteSpace: "nowrap",
          overflow: "hidden",
          textOverflow: "ellipsis",
          color: "#222",
        }}
      >
        {img.title}
      </span>
    </button>
  );
}

export default function CreativeSetup() {
  const [params, setParams] = useSearchParams();
  const nav = useNavigate();
  const cache = useQueryClient();
  const [language, setLanguage] = useState("sa");
  const [culture, setCulture] = useState("");
  const [genre, setGenre] = useState("Cinematic melody");
  const [danceStyle, setDanceStyle] = useState("auto");
  const [notice, setNotice] = useState("");
  const [studioImageIds, setStudioImageIds] = useState<string[]>([]);
  const [overlayText, setOverlayText] = useState("");
  const [overlaySubtitle, setOverlaySubtitle] = useState("");
  const [overlayPosition, setOverlayPosition] = useState("bottom_right");
  const [overlayStyle, setOverlayStyle] = useState("clean_modern");
  type ProductionFormat = SubFormatKey;
  const initialFormat: ProductionFormat =
    params.get("type") === "music_video_motion"
      ? "cinematic_dance"
      : "cinematic_still";
  const initialVideoType =
    initialFormat === "cinematic_still" ? "still" : "motion_cinematic";
  const [formatCategory, setFormatCategory] = useState<FormatCategory>("music");
  const [productionFormat, setProductionFormat] =
    useState<ProductionFormat>(initialFormat);
  const [documentaryFocus, setDocumentaryFocus] = useState("");
  const activeSpec: SubFormatSpec =
    SUB_FORMAT_BY_KEY[productionFormat] ?? SUB_FORMAT_BY_KEY.cinematic_dance;
  const disabledWrapStyle = (isDisabled: boolean) =>
    isDisabled
      ? {
          opacity: 0.45,
          filter: "grayscale(0.7)",
          pointerEvents: "none" as const,
          background: "rgba(120, 120, 120, 0.08)",
          borderRadius: "6px",
          padding: "0.25rem 0.4rem",
        }
      : undefined;
  const [duration, setDuration] = useState(180);
  const [durationUnit, setDurationUnit] = useState<"auto" | "sec" | "min">("min");
  const [durationText, setDurationText] = useState("3");
  useEffect(() => {
    const isStorytelling =
      productionFormat === "spiritual_storytelling" ||
      productionFormat.startsWith("story_") ||
      formatCategory === "storytelling";
    setDurationUnit(isStorytelling ? "auto" : "min");
  }, [productionFormat, formatCategory]);
  useEffect(() => {
    if (durationUnit === "auto") return;
    setDurationText(durationUnit === "min" ? String(Number((duration / 60).toFixed(2))) : String(duration));
  }, [duration, durationUnit]);
  const [videoType, setVideoType] = useState(initialVideoType);
  const [theme, setTheme] = useState("romance");
  const [castMode, setCastMode] = useState(initialFormat === "cinematic_dance" ? "duet" : "scenery");
  const [selectedPerformerId, setSelectedPerformerId] = useState("");
  const [songMood, setSongMood] = useState("auto");
  const [world, setWorld] = useState("realistic");
  const [imageStyle, setImageStyle] = useState("realistic");
  const [visualGrandeur, setVisualGrandeur] = useState("epic");
  const [deityName, setDeityName] = useState("");
  const [religion, setReligion] = useState("");
  const [country, setCountry] = useState("");
  const [mantraText, setMantraText] = useState("");
  const [mantraRepetitions, setMantraRepetitions] = useState(108);
  const [mantraStyle, setMantraStyle] = useState("energetic_rhythmic");
  const [spiritualImageEngine, setSpiritualImageEngine] = useState<"z_image" | "gemini" | "imagen4" | "openai" | "flux_ultra">("gemini");
  const [spiritualVisualMode, setSpiritualVisualMode] = useState<"multi_scene" | "single_image_motion" | "single_image_360" | "single_image_3d_orbit" | "single_image_local_vfx">("multi_scene");
  const [storytellingAudioMode, setStorytellingAudioMode] = useState<"tts_builtin_bgm" | "suno_bgm" | "suno_bgm_tts" | "suno_pure_bgm">("tts_builtin_bgm");
  const [storytellingVoiceGender, setStorytellingVoiceGender] = useState<"male" | "female">("male");
  const [deityRefAssetId, setDeityRefAssetId] = useState("");
  const computeMantraCycle = (totalReps: number) => {
    const reps = Math.max(1, Math.min(108, Math.round(totalReps || 1)));
    if (reps <= 27) return { cycleReps: reps, loopFactor: 1 };
    for (let d = 27; d >= 12; d -= 1) {
      if (reps % d === 0) return { cycleReps: d, loopFactor: reps / d };
    }
    const loops = Math.ceil(reps / 27);
    return { cycleReps: Math.max(1, Math.round(reps / loops)), loopFactor: loops };
  };
  const mantraCycle = computeMantraCycle(mantraRepetitions);
  const [enableLipSync, setEnableLipSync] = useState(true);
  const [extendedBroadcastEnabled, setExtendedBroadcastEnabled] = useState(false);
  const [extendedBroadcastMinutes, setExtendedBroadcastMinutes] = useState(15);
  const [imageCount, setImageCount] = useState(
    initialVideoType === "motion_cinematic" ? Math.ceil(30 / 5) : 1,
  );
  const isCinematicFormat =
    productionFormat === "cinematic_still" ||
    productionFormat === "cinematic_dance";
  const isLiveFormat =
    productionFormat === "jam_session" || productionFormat === "concert";
  const isMusicFormat = productionFormat === "music";
  const isDocumentaryFormat =
    productionFormat === "spiritual_places_by_religion" ||
    productionFormat === "spiritual_places_by_country" ||
    productionFormat === "spiritual_miracles";
  const isSpiritual =
    productionFormat === "spiritual_devotional" ||
    productionFormat === "spiritual_energetic_song" ||
    productionFormat === "spiritual_bhajan" ||
    productionFormat === "spiritual_storyboard" ||
    productionFormat === "spiritual_storytelling" ||
    isDocumentaryFormat ||
    productionFormat === "spiritual_mantra" ||
    productionFormat === "spiritual_energetic_mantra" ||
    productionFormat === "spiritual_progressive_mantra" ||
    theme === "spiritual_devotional" ||
    theme === "spiritual_mantra";
  const isMantra =
    productionFormat === "spiritual_mantra" ||
    productionFormat === "spiritual_energetic_mantra" ||
    productionFormat === "spiritual_progressive_mantra" ||
    theme === "spiritual_mantra";
  const [customTheme, setCustomTheme] = useState("");
  const [promptEnhanceMode, setPromptEnhanceMode] = useState<"auto" | "manual">("auto");
  const [enhancingPrompt, setEnhancingPrompt] = useState(false);
  const [enhanceError, setEnhanceError] = useState("");
  const [discoverBusy, setDiscoverBusy] = useState(false);
  const [discoverError, setDiscoverError] = useState("");
  const [discoverReport, setDiscoverReport] = useState<{
    topic_summary: string;
    authenticity_notes: string;
    cliches_to_avoid: string;
    recommended_angle_index: number;
    angles: Array<{
      title: string;
      angle_type: string;
      storytelling_device?: string;
      untold_detail: string;
      opening_hook: string;
      core_moral_or_takeaway: string;
      enriched_angle_prompt: string;
      youtube_value_add: string;
    }>;
  } | null>(null);
  const [selectedDiscoveryBrief, setSelectedDiscoveryBrief] = useState<Record<string, unknown> | null>(null);

  const handleDiscoverAngles = async () => {
    const raw = customTheme.trim() || deityName.trim();
    if (raw.length < 3) {
      setDiscoverError("Type a short story idea, topic, or character first (at least 3 characters).");
      return;
    }
    setDiscoverBusy(true);
    setDiscoverError("");
    try {
      const res = await api<NonNullable<typeof discoverReport>>("/creative-plans/discover", {
        method: "POST",
        body: JSON.stringify({
          idea: raw,
          deity_name: deityName.trim(),
          format_category: formatCategory,
          production_format: productionFormat,
          image_style: imageStyle,
          world,
          culture,
          language,
        }),
      });
      if (res?.angles?.length) {
        setDiscoverReport(res);
      }
    } catch (err) {
      setDiscoverError(err instanceof Error ? err.message : "Could not run Discovery");
    } finally {
      setDiscoverBusy(false);
    }
  };
  const handleEnhanceIdea = async () => {
    const idea = customTheme.trim();
    if (idea.length < 3 || enhancingPrompt) return;
    setEnhancingPrompt(true);
    setEnhanceError("");
    try {
      const res = await api<{ enhanced_prompt: string; suggested_characters?: string }>(
        "/creative-plans/enhance-prompt",
        {
          method: "POST",
          body: JSON.stringify({
            idea,
            deity_name: deityName.trim(),
            format_category: formatCategory,
            production_format: productionFormat,
            image_style: imageStyle,
            world,
            culture,
            language,
          }),
        }
      );
      if (res?.enhanced_prompt) {
        setCustomTheme(res.enhanced_prompt);
        setPromptEnhanceMode("manual");
      }
      if (!deityName.trim() && res?.suggested_characters && activeSpec.allowDeity) {
        setDeityName(res.suggested_characters);
      }
    } catch (err) {
      setEnhanceError(err instanceof Error ? err.message : "Could not enhance prompt");
    } finally {
      setEnhancingPrompt(false);
    }
  };
  const [seriesParentPlanId, setSeriesParentPlanId] = useState("");
  const [sourceAudioSongId, setSourceAudioSongId] = useState(() => params.get("sourceAudio") || "");
  const savedAudioTracksQuery = useQuery({
    queryKey: ["audio-studio-tracks"],
    queryFn: () =>
      api<{
        tracks: {
          song_id: string;
          title: string;
          language: string;
          music_brief: string;
          lyrics: string;
          status: string;
          active_version_id: string | null;
          duration_seconds: number | null;
        }[];
      }>("/audio-studio/tracks"),
  });
  const readySavedAudioTracks = (savedAudioTracksQuery.data?.tracks || []).filter(
    (t) => t.status === "ready" && t.active_version_id,
  );
  const selectedSavedAudio = readySavedAudioTracks.find((t) => t.song_id === sourceAudioSongId);
  useEffect(() => {
    if (!selectedSavedAudio) return;
    if (!customTheme.trim() && (selectedSavedAudio.lyrics || selectedSavedAudio.music_brief)) {
      const parts = [
        selectedSavedAudio.music_brief ? `Music Style: ${selectedSavedAudio.music_brief}` : "",
        selectedSavedAudio.lyrics ? `Exact Lyrics:\n${selectedSavedAudio.lyrics}` : "",
      ].filter(Boolean);
      setCustomTheme(parts.join("\n\n"));
    }
  }, [selectedSavedAudio?.song_id]);
  const deityRefs = useQuery({
    queryKey: ["deity-references"],
    queryFn: () => api<{ id: string; filename: string; preview_url: string }[]>("/workflow/deity-references"),
  });
  const uploadDeityRef = useMutation({
    mutationFn: async (file: File) => {
      const st = useStudio.getState();
      const res = await fetch(
        `/api/v1/workflow/deity-references?filename=${encodeURIComponent(file.name || "deity-ref.png")}`,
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
      if (!res.ok) throw new Error("Failed to upload deity reference image");
      return res.json() as Promise<{ id: string; filename: string }>;
    },
    onSuccess: (created) => {
      cache.invalidateQueries({ queryKey: ["deity-references"] });
      setDeityRefAssetId(created.id);
    },
  });
  const libraryImages = useQuery({
    queryKey: ["studio-images", "ready"],
    queryFn: () => api<StudioImage[]>("/studio-images?status=ready"),
  });
  const chosenLibImg = libraryImages.data?.find((i) => i.id === studioImageIds[0]) || null;
  const chosenLibBlob = useStudioImageBlob(chosenLibImg?.preview_url);
  const id = params.get("plan");
  const artists = useQuery({
    queryKey: ["creative-artists"],
    queryFn: () => api<Page<Performer>>("/performers?limit=100"),
  });
  const plans = useQuery({
    queryKey: ["creative-plans"],
    queryFn: () => api<Plan[]>("/creative-plans"),
    refetchInterval: 4000,
  });
  const detail = useQuery({
    queryKey: ["creative-plan", id],
    queryFn: () => api<Plan>(`/creative-plans/${id}`),
    enabled: !!id,
    refetchInterval: 4000,
  });
  const propose = useMutation({
    mutationFn: (body: unknown) => {
      const payload =
        selectedSavedAudio && body && typeof body === "object"
          ? {
              ...(body as Record<string, unknown>),
              title: (body as Record<string, unknown>).title || selectedSavedAudio.title,
              source_audio_song_id: selectedSavedAudio.song_id,
              source_audio_version_id: selectedSavedAudio.active_version_id,
            }
          : body;
      return api<Plan>("/creative-plans", {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify(payload),
      });
    },
    onSuccess: (plan) => {
      cache.invalidateQueries({ queryKey: ["creative-plans"] });
      cache.invalidateQueries({ queryKey: ["workflow-songs"] });
      if (plan.song_id) {
        nav(`/song-workflow?song=${plan.song_id}&step=song`);
      } else {
        setParams({ plan: plan.id });
      }
    },
  });
  const approve = useMutation({
    mutationFn: () =>
      api(`/creative-plans/${id}/approve`, {
        method: "POST",
        body: JSON.stringify({
          acknowledge_paid_operation: true,
          acknowledge_external_transfer: true,
        }),
      }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["creative-plan", id] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const start = useMutation({
    mutationFn: ({ title, briefs }: { title: string; briefs: Briefs }) =>
      api<{ next_url: string; notice: string | null }>(
        `/creative-plans/${id}/start`,
        { method: "POST", body: JSON.stringify({ title, briefs }) },
      ),
    onSuccess: (result) => {
      if (result.notice) setNotice(result.notice);
      cache.invalidateQueries({ queryKey: ["songs"] });
      cache.invalidateQueries({ queryKey: ["lyrics"] });
      nav(
        result.next_url +
        (result.notice ? "?setup=lyrics-provider-disabled" : ""),
      );
    },
  });
  const reconcile = useMutation({
    mutationFn: () => api("/budget/reconcile", { method: "POST" }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["creative-plan", id] });
      cache.invalidateQueries({ queryKey: ["creative-plans"] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const retry = useMutation({
    mutationFn: () => api(`/creative-plans/${id}/retry`, { method: "POST" }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["creative-plan", id] });
      cache.invalidateQueries({ queryKey: ["creative-plans"] });
      cache.invalidateQueries({ queryKey: ["budget"] });
    },
  });
  const plan = detail.data;
  return (
    <>
      <PageHeading
        eyebrow="SELECTION-DRIVEN CREATION"
        title="Create a song from selections"
        description="Choose the context. An LLM builds coherent lyrics, music and image briefs. Your edits take priority."
      />
      <section
        className="panel"
        style={{
          marginBottom: "0.85rem",
          padding: "0.8rem 1rem",
          border: selectedSavedAudio ? "1.5px solid #4f772d" : undefined,
          background: selectedSavedAudio ? "rgba(79,119,45,0.07)" : undefined,
          display: "grid",
          gap: "0.35rem",
        }}
      >
        <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem", margin: 0 }}>
          <strong>Reuse Saved Audio Track from Audio Studio (Optional · Skip Suno · $0)</strong>
          <select
            value={sourceAudioSongId}
            onChange={(e) => {
              const nextId = e.target.value;
              setSourceAudioSongId(nextId);
              const found = readySavedAudioTracks.find((t) => t.song_id === nextId);
              if (found) {
                const parts = [
                  found.music_brief ? `Music Style: ${found.music_brief}` : "",
                  found.lyrics ? `Exact Lyrics:\n${found.lyrics}` : "",
                ].filter(Boolean);
                if (parts.length) setCustomTheme(parts.join("\n\n"));
              }
            }}
            style={{ margin: 0 }}
          >
            <option value="">Generate fresh Suno audio in this production (~$0.25)</option>
            {readySavedAudioTracks.map((t) => (
              <option key={t.song_id} value={t.song_id}>
                {t.title} ({t.language.toUpperCase()}
                {t.duration_seconds ? ` · ${Math.floor(t.duration_seconds / 60)}:${String(Math.round(t.duration_seconds % 60)).padStart(2, "0")}` : ""}
                ) — Skip Suno ($0)
              </option>
            ))}
          </select>
        </label>
        {selectedSavedAudio && (
          <small style={{ color: "#1b4332", fontWeight: 600 }}>
            ✓ Reusing "{selectedSavedAudio.title}" MP3 + lyrics — Music / MP3 will be Completed automatically ($0 Suno spend)!
          </small>
        )}
      </section>
      <ErrorNotice
        error={
          artists.error ||
          plans.error ||
          detail.error ||
          propose.error ||
          approve.error ||
          start.error ||
          reconcile.error || retry.error
        }
      />
      {notice && <p>{notice}</p>}
      <section className="panel direction-panel">
        <h2>Song context</h2>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            propose.mutate({
              ...readVFX(f),
              ...readScenes(f),
              title: f.get("title"),
              similar_to: String(f.get("similar_to") || "").trim(),
              production_type:
                videoType === "still"
                  ? "music_video_still"
                  : isLiveFormat
                    ? "cinematic_music_video"
                    : "music_video_motion",
              format_category: formatCategory,
              production_format: productionFormat,
              video_type: videoType,
              language,
              performer_id: selectedPerformerId || null,
              theme: f.get("theme"),
              custom_theme: customTheme.trim(),
              prompt_enhance_mode: promptEnhanceMode,
              discovery_brief: selectedDiscoveryBrief,
              deity_name: activeSpec.allowDeity ? deityName.trim() : "",
              religion: activeSpec.requireReligion ? religion.trim() : "",
              country: activeSpec.allowCountryRegion ? country.trim() : "",
              documentary_focus: activeSpec.allowDocFocus ? documentaryFocus.trim() : "",
              mantra_text: activeSpec.allowMantra ? mantraText.trim() : "",
              mantra_repetitions: activeSpec.allowMantra ? mantraRepetitions : 108,
              mantra_style: activeSpec.allowMantra ? mantraStyle : "energetic_rhythmic",
              spiritual_image_engine: isSpiritual ? spiritualImageEngine : "gemini",
              spiritual_visual_mode:
                isSpiritual || activeSpec.allowLivingWindowToggle
                  ? spiritualVisualMode
                  : "multi_scene",
              storytelling_audio_mode:
                activeSpec.audioEngine === "tts_only"
                  ? "tts_builtin_bgm"
                  : activeSpec.audioEngine === "tts_or_suno"
                    ? storytellingAudioMode
                    : "suno_bgm",
              storytelling_voice_gender:
                activeSpec.audioEngine === "tts_only" || activeSpec.audioEngine === "tts_or_suno"
                  ? storytellingVoiceGender
                  : "male",
              deity_reference_asset_id: isSpiritual && deityRefAssetId ? deityRefAssetId : null,
              subject: "",
              world,
              genre,
              mood: (productionFormat === "spiritual_energetic_song" || productionFormat === "spiritual_energetic_mantra") ? "energetic" : isSpiritual ? "devotional" : isCinematicFormat ? "auto" : songMood,
              culture,
              dance_style: isSpiritual ? "none" : isCinematicFormat ? danceStyle : "auto",
              enable_lip_sync: !isSpiritual && videoType !== "still" && enableLipSync,
              composer_style: f.get("composer_style"),
              duration_mode: !isMantra && durationUnit === "auto" ? "auto" : "manual",
              target_duration_seconds: duration,
              image_style: imageStyle,
              image_count:
                (isSpiritual || activeSpec.allowLivingWindowToggle) &&
                (spiritualVisualMode === "single_image_motion" || spiritualVisualMode === "single_image_3d_orbit" || spiritualVisualMode === "single_image_local_vfx")
                  ? 1
                  : isSpiritual && spiritualVisualMode === "single_image_360"
                    ? 8
                    : isSpiritual && videoType === "motion_cinematic" && productionFormat !== "spiritual_storytelling" && productionFormat !== "spiritual_storyboard" && !isDocumentaryFormat
                      ? Math.min(20, Math.max(6, Math.round(duration / 12)))
                      : imageCount,
              visual_grandeur: visualGrandeur,
              lighting_style: "auto",
              resolution: "4k",
              additional_instructions: f.get("instructions"),
              brief_override: f.get("brief_override"),
              studio_image_id: videoType === "still" ? (studioImageIds[0] || null) : null,
              studio_image_ids: videoType === "still" ? studioImageIds : [],
              title_overlay_text: overlayText,
              title_overlay_subtitle: overlaySubtitle,
              title_overlay_position: overlayPosition,
              title_overlay_style: overlayStyle,
              extended_broadcast_enabled: extendedBroadcastEnabled,
              extended_broadcast_minutes: extendedBroadcastMinutes,
              series_parent_plan_id: seriesParentPlanId || null,
            });
          }}
        >
          <div
            style={{
              marginBottom: "1rem",
              padding: "0.95rem 1rem",
              borderRadius: "10px",
              border: "1px solid rgba(0,0,0,0.1)",
              background: "rgba(0,0,0,0.02)",
              display: "grid",
              gap: "0.75rem",
            }}
          >
            <input type="hidden" name="video_type" value={videoType} />
            <div className="form-row" style={{ marginBottom: 0 }}>
              <label style={{ margin: 0 }}>
                <strong>1. Format</strong>
                <select
                  aria-label="Production format category"
                  name="format_category"
                  value={formatCategory}
                  onChange={(e) => {
                    const nextCat = e.target.value as FormatCategory;
                    setFormatCategory(nextCat);
                    const list = subFormatsForCategory(nextCat);
                    const first = list[0];
                    if (first) {
                      setProductionFormat(first.key);
                      setVideoType(first.videoType);
                      setDuration(first.defaultDuration);
                      setImageStyle(first.defaultImageStyle);
                      setWorld(first.defaultWorld);
                      setTheme(first.defaultTheme);
                      setGenre(first.defaultGenre);
                      setSongMood(first.defaultMood);
                      setVisualGrandeur("epic");
                      setEnableLipSync(first.allowLipSync);
                      setCastMode(first.allowCast && first.key === "cinematic_dance" ? "duet" : "scenery");
                      setSpiritualVisualMode(first.defaultVisualMode ?? "multi_scene");
                      if (first.audioEngine === "tts_only" || first.audioEngine === "tts_or_suno") {
                        setStorytellingAudioMode("tts_builtin_bgm");
                      }
                      setDanceStyle(first.category === "spiritual" ? "Spiritual / Devotional / soulful meditative poise" : "auto");
                    }
                  }}
                >
                  {FORMAT_CATEGORIES.map((c) => (
                    <option key={c.key} value={c.key}>
                      {c.label}
                    </option>
                  ))}
                </select>
                <small style={{ display: "block", marginTop: "0.3rem", opacity: 0.78 }}>
                  Choose the studio category; sub-formats and optimal defaults update automatically.
                </small>
              </label>

              <label style={{ margin: 0 }}>
                <strong>2. Sub-format</strong>
                <select
                  aria-label="Production sub-format"
                  name="production_format"
                  value={productionFormat}
                  onChange={(e) => {
                    const next = e.target.value as ProductionFormat;
                    setProductionFormat(next);
                    const spec = SUB_FORMAT_BY_KEY[next];
                    if (spec) {
                      setFormatCategory(spec.category);
                      setVideoType(spec.videoType);
                      setDuration(spec.defaultDuration);
                      setImageStyle(spec.defaultImageStyle);
                      setWorld(spec.defaultWorld);
                      setTheme(spec.defaultTheme);
                      setGenre(spec.defaultGenre);
                      setSongMood(spec.defaultMood);
                      setVisualGrandeur("epic");
                      setEnableLipSync(spec.allowLipSync);
                      setCastMode(spec.allowCast && spec.key === "cinematic_dance" ? "duet" : "scenery");
                      setSpiritualVisualMode(spec.defaultVisualMode ?? "multi_scene");
                      if (spec.audioEngine === "tts_only" || spec.audioEngine === "tts_or_suno") {
                        setStorytellingAudioMode("tts_builtin_bgm");
                      }
                      setDanceStyle(spec.category === "spiritual" ? "Spiritual / Devotional / soulful meditative poise" : "auto");
                    }
                  }}
                >
                  {subFormatsForCategory(formatCategory).map((sf) => (
                    <option key={sf.key} value={sf.key}>
                      {sf.label}
                    </option>
                  ))}
                </select>
                <small style={{ display: "block", marginTop: "0.3rem", opacity: 0.78 }}>
                  {activeSpec.description}
                </small>
              </label>

              <label style={{ margin: 0 }}>
                <strong>Theme / purpose</strong>
                <select
                  name="theme"
                  value={theme}
                  onChange={(e) => {
                    const nextTheme = e.target.value;
                    setTheme(nextTheme);
                    if (nextTheme === "spiritual_devotional" || nextTheme === "spiritual_mantra") {
                      setCastMode("scenery");
                      setEnableLipSync(false);
                      setGenre(
                        nextTheme === "spiritual_mantra"
                          ? "Spiritual / Meditative / Sacred Chant"
                          : "Spiritual / Devotional / Bhajan / Keerthana",
                      );
                      setSongMood("devotional");
                      setWorld("mythological");
                      setImageStyle("mythological_vfx");
                      setDuration(60);
                      setVisualGrandeur("epic");
                      setDanceStyle("Spiritual / Devotional / soulful meditative poise");
                    } else if (productionFormat === "cinematic_dance" && nextTheme === "romance" && castMode === "scenery") {
                      setCastMode("duet");
                    }
                  }}
                >
                  {[
                    ["romance", "Romance / love"],
                    ["spiritual_devotional", "Spiritual / devotional"],
                    ["spiritual_mantra", "Spiritual / devotional — Mantra chant"],
                    ["friendship", "Friendship"],
                    ["family", "Family"],
                    ["celebration", "Celebration"],
                    ["inspirational", "Inspirational"],
                    ["adventure", "Adventure"],
                    ["nature", "Nature"],
                    ["custom", "Custom (use optional instructions)"],
                  ].map(([k, v]) => (
                    <option value={k} key={k}>
                      {v}
                    </option>
                  ))}
                </select>
              </label>

              <label style={{ margin: 0 }}>
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "0.5rem",
                    flexWrap: "wrap",
                    marginBottom: "0.25rem",
                  }}
                >
                  <strong>
                    {isSpiritual
                      ? "Story idea in plain English (optional)"
                      : "Optional theme / idea in plain English"}
                  </strong>
                  <div style={{ display: "inline-flex", gap: "0.25rem", alignItems: "center" }}>
                    <button
                      type="button"
                      className={promptEnhanceMode === "auto" ? "primary" : "ghost"}
                      onClick={() => setPromptEnhanceMode("auto")}
                      style={{ padding: "0.2rem 0.55rem", fontSize: "0.75rem", margin: 0 }}
                      title="Just type your idea in plain English — AI automatically turns it into an epic cinematic prompt"
                    >
                      Auto-enhance (Default)
                    </button>
                    <button
                      type="button"
                      className={promptEnhanceMode === "manual" ? "primary" : "ghost"}
                      onClick={() => setPromptEnhanceMode("manual")}
                      style={{ padding: "0.2rem 0.55rem", fontSize: "0.75rem", margin: 0 }}
                      title="Preview and edit the AI-enhanced prompt before generating"
                    >
                      Preview &amp; edit
                    </button>
                  </div>
                </div>
                {isSpiritual || promptEnhanceMode === "manual" ? (
                  <textarea
                    name="custom_theme"
                    rows={promptEnhanceMode === "manual" ? 4 : 3}
                    value={customTheme}
                    onChange={(e) => setCustomTheme(e.target.value)}
                    maxLength={6000}
                    placeholder="e.g. jatayu fight with ravana in the sky when he is taking sita with him"
                  />
                ) : (
                  <textarea
                    name="custom_theme"
                    rows={3}
                    value={customTheme}
                    onChange={(e) => setCustomTheme(e.target.value)}
                    maxLength={6000}
                    placeholder="e.g. hummable energetic Telugu mass song in Hyderabad with stylish outfits"
                  />
                )}
                <div
                  style={{
                    display: "flex",
                    alignItems: "center",
                    justifyContent: "space-between",
                    gap: "0.5rem",
                    flexWrap: "wrap",
                    marginTop: "0.3rem",
                  }}
                >
                  <small style={{ opacity: 0.72 }}>
                    {selectedDiscoveryBrief
                      ? `Selected Discovery angle: ${String(selectedDiscoveryBrief.title || "")}`
                      : promptEnhanceMode === "auto"
                        ? "Auto-Discovery & Auto-Enhance run automatically by default — or click Discover Angles to preview 3 original hooks & morals."
                        : "Click Enhance or Discover Angles to preview & edit before creating."}
                  </small>
                  <div style={{ display: "inline-flex", gap: "0.35rem", alignItems: "center", flexWrap: "wrap" }}>
                    <button
                      type="button"
                      className="ghost"
                      disabled={discoverBusy}
                      onClick={handleDiscoverAngles}
                      style={{ padding: "0.24rem 0.6rem", fontSize: "0.78rem", margin: 0, border: "1px solid rgba(79,119,45,0.45)" }}
                      title="Research untold details, opening hooks, and unique morals for YouTube originality"
                    >
                      {discoverBusy ? "Discovering..." : "Discover Unique Angles"}
                    </button>
                    {selectedDiscoveryBrief && (
                      <button
                        type="button"
                        className="ghost"
                        onClick={() => setSelectedDiscoveryBrief(null)}
                        style={{ padding: "0.24rem 0.45rem", fontSize: "0.75rem", margin: 0 }}
                      >
                        Clear angle
                      </button>
                    )}
                  </div>
                  {discoverError && (
                    <div style={{ width: "100%", fontSize: "0.78rem", color: "#b91c1c" }}>{discoverError}</div>
                  )}
                  {discoverReport && (
                    <div
                      style={{
                        width: "100%",
                        marginTop: "0.45rem",
                        padding: "0.65rem",
                        borderRadius: "10px",
                        border: "1px solid rgba(79,119,45,0.32)",
                        background: "rgba(79,119,45,0.05)",
                        display: "grid",
                        gap: "0.5rem",
                      }}
                    >
                      <div style={{ fontSize: "0.8rem", fontWeight: 700 }}>
                        Step 0 Discovery · Pick a Unique High-Retention Angle (or leave automatic)
                      </div>
                      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "0.5rem" }}>
                        {discoverReport.angles.map((ang, idx) => {
                          const isPicked = selectedDiscoveryBrief?.title === ang.title;
                          const isRec = idx === discoverReport.recommended_angle_index;
                          return (
                            <button
                              key={ang.title}
                              type="button"
                              onClick={() => {
                                const brief = {
                                  topic_summary: discoverReport.topic_summary,
                                  authenticity_notes: discoverReport.authenticity_notes,
                                  cliches_to_avoid: discoverReport.cliches_to_avoid,
                                  ...ang,
                                };
                                setSelectedDiscoveryBrief(brief);
                                setCustomTheme(ang.enriched_angle_prompt);
                              }}
                              style={{
                                textAlign: "left",
                                padding: "0.55rem 0.65rem",
                                borderRadius: "8px",
                                border: isPicked ? "2px solid #4f772d" : "1px solid rgba(15,23,42,0.14)",
                                background: isPicked ? "rgba(79,119,45,0.12)" : "#fff",
                                cursor: "pointer",
                                display: "grid",
                                gap: "0.3rem",
                                fontSize: "0.76rem",
                              }}
                            >
                              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.3rem" }}>
                                <strong style={{ fontSize: "0.82rem" }}>{ang.title}</strong>
                                {isRec && (
                                  <span style={{ fontSize: "0.66rem", padding: "0.1rem 0.35rem", borderRadius: "999px", background: "#4f772d", color: "#fff" }}>
                                    Recommended
                                  </span>
                                )}
                              </div>
                              {ang.storytelling_device && (
                                <div style={{ color: "#1d4ed8" }}><strong>Storytelling style:</strong> {ang.storytelling_device}</div>
                              )}
                              <div><strong>Untold insight:</strong> {ang.untold_detail}</div>
                              <div><strong>5s hook:</strong> {ang.opening_hook}</div>
                              <div style={{ color: "#1b5e20" }}><strong>Moral / Takeaway:</strong> {ang.core_moral_or_takeaway}</div>
                            </button>
                          );
                        })}
                      </div>
                    </div>
                  )}
                  {promptEnhanceMode === "manual" && (
                    <button
                      type="button"
                      className="secondary"
                      disabled={enhancingPrompt || customTheme.trim().length < 3}
                      onClick={() => void handleEnhanceIdea()}
                      style={{ padding: "0.28rem 0.7rem", fontSize: "0.78rem", margin: 0 }}
                    >
                      {enhancingPrompt ? "Enhancing…" : "✨ Enhance my idea"}
                    </button>
                  )}
                </div>
                {enhanceError && (
                  <small style={{ color: "var(--danger, #c62828)", display: "block", marginTop: "0.25rem" }}>
                    {enhanceError}
                  </small>
                )}
              </label>
            </div>
            <div className="form-row" style={{ marginBottom: 0 }}>
              <label style={{ margin: 0 }}>
                <strong>
                  {isLiveFormat
                    ? "Artist / Band performing"
                    : "Artist / Band (optional)"}
                </strong>
                <select
                  name="artist"
                  aria-label="Artist or Band"
                  value={selectedPerformerId}
                  onChange={(e) => {
                    const nextId = e.target.value;
                    setSelectedPerformerId(nextId);
                    const picked = artists.data?.items.find((a) => a.id === nextId);
                    if (picked && isLiveFormat && !overlaySubtitle) {
                      setOverlaySubtitle(picked.name);
                    }
                  }}
                >
                  <option value="">
                    {isLiveFormat ? "Select a band or artist" : "Standalone song"}
                  </option>
                  {(artists.data?.items.filter((a) => a.performer_type !== "solo")
                    .length ?? 0) > 0 && (
                      <optgroup label="Bands & Ensembles">
                        {artists.data?.items
                          .filter((a) => a.performer_type !== "solo")
                          .map((b) => (
                            <option key={b.id} value={b.id}>
                              {b.name} ({b.performer_type}
                              {b.members?.length ? ` · ${b.members.length} members` : ""})
                            </option>
                          ))}
                      </optgroup>
                    )}
                  <optgroup label="Solo Artists">
                    {artists.data?.items
                      .filter((a) => a.performer_type === "solo")
                      .map((a) => (
                        <option key={a.id} value={a.id}>
                          {a.name}
                        </option>
                      ))}
                  </optgroup>
                </select>
                {(() => {
                  const picked = artists.data?.items.find(
                    (a) => a.id === selectedPerformerId,
                  );
                  if (picked && isLiveFormat) {
                    const memberNames = (picked.members ?? [])
                      .map((m) => m.name)
                      .filter(Boolean)
                      .join(", ");
                    return (
                      <small style={{ display: "block", marginTop: "0.3rem", opacity: 0.85 }}>
                        Featuring <strong>{picked.name}</strong>
                        {memberNames ? ` (${memberNames})` : ""} in{" "}
                        {productionFormat === "jam_session"
                          ? "studio jam session"
                          : "live concert"}
                        .
                      </small>
                    );
                  }
                  return (
                    <small style={{ display: "block", marginTop: "0.3rem", opacity: 0.78 }}>
                      Link a Band or Artist name for musical identity, jam sessions &amp; concerts.
                    </small>
                  );
                })()}
              </label>

              <label style={{ margin: 0, ...disabledWrapStyle(!activeSpec.allowCast) }}>
                <strong>On-screen cast arrangement</strong>{" "}
                {!activeSpec.allowCast && <small style={{ opacity: 0.7 }}>(Not used for this sub-format)</small>}
                <select
                  name="cast_mode"
                  aria-label="On-screen cast arrangement"
                  value={activeSpec.allowCast ? castMode : "scenery"}
                  disabled={!activeSpec.allowCast}
                  onChange={(e) => setCastMode(e.target.value)}
                >
                  <option value="scenery">Scenery / stage only</option>
                  <option value="male_solo">Male solo</option>
                  <option value="female_solo">Female solo</option>
                  <option value="duet">Male &amp; female duet</option>
                </select>
                <small style={{ display: "block", marginTop: "0.3rem", opacity: 0.78 }}>
                  Attach solo or duet portraits &amp; Character LoRAs for on-screen faces.
                </small>
              </label>
            </div>
            {!isSpiritual &&
              (activeSpec.allowCountryRegion ||
                activeSpec.allowDocFocus ||
                activeSpec.allowLivingWindowToggle ||
                activeSpec.audioEngine === "tts_only" ||
                activeSpec.audioEngine === "tts_or_suno") && (
                <div
                  style={{
                    padding: "0.75rem 0.85rem",
                    borderRadius: "8px",
                    border: "1px solid rgba(40, 110, 180, 0.28)",
                    background: "rgba(220, 238, 255, 0.18)",
                    display: "grid",
                    gap: "0.55rem",
                  }}
                >
                  <strong style={{ fontSize: "0.88rem" }}>
                    {activeSpec.label} — Production Settings{" "}
                    {activeSpec.allowLivingWindowToggle
                      ? "(100% Instrumental · Zero Vocals)"
                      : "(Balanced AI Motion + 4K Drone)"}
                  </strong>
                  <div className="form-row" style={{ marginBottom: 0 }}>
                    {activeSpec.allowLivingWindowToggle && (
                      <label style={{ margin: 0, flex: 1.2 }}>
                        Visual style (1 Living Window vs. Multi-Scene Journey)
                        <select
                          aria-label="Relaxation or retreat visual mode"
                          value={spiritualVisualMode}
                          onChange={(e) => {
                            const nextM = e.target.value as "multi_scene" | "single_image_motion";
                            setSpiritualVisualMode(nextM);
                            setImageCount(nextM === "single_image_motion" ? 1 : Math.max(6, Math.round(duration / 10)));
                          }}
                        >
                          <option value="single_image_motion">
                            1 Living Scene Window — 1 Hero 4K Image + Seamless Living Motion (Default · Best for 1–3 hr loop)
                          </option>
                          <option value="multi_scene">
                            Multi-Scene Calming Journey — Flowing 4K Vistas with Silky Cross-Dissolves
                          </option>
                        </select>
                      </label>
                    )}
                    {activeSpec.allowCountryRegion && (
                      <label style={{ margin: 0, flex: 1.2 }}>
                        Country, Continent, Region, or Place (optional — LLM picks a fresh iconic subject if blank)
                        <input
                          name="country"
                          list="country-suggestions-doc"
                          value={country}
                          onChange={(e) => setCountry(e.target.value)}
                          maxLength={120}
                          placeholder="e.g. India, Europe, Pacific Ocean, Japan, Egypt, Himalayas, Top 10 Cities..."
                        />
                        <datalist id="country-suggestions-doc">
                          {[
                            "India",
                            "Europe",
                            "Asia",
                            "Africa",
                            "South America",
                            "Japan",
                            "Italy",
                            "Egypt",
                            "Pacific Ocean",
                            "Amazon Rainforest",
                            "Himalayas",
                            "World Wonders",
                          ].map((c) => (
                            <option key={c} value={c} />
                          ))}
                        </datalist>
                      </label>
                    )}
                    {activeSpec.allowDocFocus && (
                      <label style={{ margin: 0, flex: 1 }}>
                        Focus angle (optional — Famous Places, Nature, Culture, Art, Tech...)
                        <input
                          name="documentary_focus"
                          list="doc-focus-suggestions"
                          value={documentaryFocus}
                          onChange={(e) => setDocumentaryFocus(e.target.value)}
                          maxLength={200}
                          placeholder="e.g. Famous places & attractions, Nature & wildlife, Culture & art, Ancient history, Technology..."
                        />
                        <datalist id="doc-focus-suggestions">
                          {[
                            "Famous places & iconic attractions",
                            "Nature, oceans & wildlife",
                            "Culture, festivals & heritage art",
                            "Ancient history & architecture",
                            "Science, engineering & technology",
                            "Famous cities & modern wonders",
                          ].map((f) => (
                            <option key={f} value={f} />
                          ))}
                        </datalist>
                      </label>
                    )}
                    {activeSpec.audioEngine === "tts_or_suno" && (
                      <label style={{ margin: 0 }}>
                        Audio mode
                        <select
                          aria-label="Narration or music mode"
                          value={storytellingAudioMode}
                          onChange={(e) =>
                            setStorytellingAudioMode(
                              e.target.value as "tts_builtin_bgm" | "suno_bgm" | "suno_bgm_tts" | "suno_pure_bgm",
                            )
                          }
                        >
                          <option value="suno_pure_bgm">
                            Pure Epic Instrumental BGM (Suno Score + Cinema SFX · No Narration)
                          </option>
                          <option value="suno_bgm_tts">
                            Suno Epic Instrumental BGM + Auto-Ducked Narration / Dialogue
                          </option>
                          <option value="tts_builtin_bgm">
                            Free Azure Neural TTS Narration + Soft Drone BGM ($0)
                          </option>
                          <option value="suno_bgm">Suno Original Musical Score / Sung Song</option>
                        </select>
                      </label>
                    )}
                    {(activeSpec.audioEngine === "tts_only" ||
                      (activeSpec.audioEngine === "tts_or_suno" &&
                        (storytellingAudioMode === "tts_builtin_bgm" || storytellingAudioMode === "suno_bgm_tts"))) && (
                      <label style={{ margin: 0 }}>
                        Narrator voice (TTS · No Song)
                        <select
                          aria-label="Documentary narrator voice"
                          value={storytellingVoiceGender}
                          onChange={(e) =>
                            setStorytellingVoiceGender(e.target.value as "male" | "female")
                          }
                        >
                          <option value="male">Warm Male Narrator (Azure Neural · Free)</option>
                          <option value="female">Warm Female Narrator (Azure Neural · Free)</option>
                        </select>
                      </label>
                    )}
                  </div>
                </div>
              )}
            {isSpiritual && (
              <div
                style={{
                  padding: "0.75rem 0.85rem",
                  borderRadius: "8px",
                  border: "1px solid rgba(180, 120, 20, 0.28)",
                  background: "rgba(255, 236, 179, 0.16)",
                  display: "grid",
                  gap: "0.55rem",
                }}
              >
                <strong style={{ fontSize: "0.88rem" }}>
                  {isDocumentaryFormat
                    ? "IMAX Spiritual Documentary Settings (TTS Narration · No Song)"
                    : `Mantra chant for Suno ${isMantra ? "(required)" : "(optional)"}`}
                </strong>
                {productionFormat === "spiritual_places_by_religion" && (
                  <div className="form-row" style={{ marginBottom: 0 }}>
                    <label style={{ margin: 0, flex: 1 }}>
                      Religion (required — LLM autonomously picks a sacred place from this religion)
                      <input
                        name="religion"
                        list="religion-suggestions"
                        value={religion}
                        onChange={(e) => setReligion(e.target.value)}
                        maxLength={120}
                        required
                        placeholder="e.g. Hinduism, Buddhism, Christianity, Islam, Sikhism, Shinto, Jainism, Judaism..."
                      />
                      <datalist id="religion-suggestions">
                        {["Hinduism", "Buddhism", "Christianity", "Islam", "Sikhism", "Jainism", "Shinto", "Judaism", "Taoism", "Zoroastrianism"].map((r) => (
                          <option key={r} value={r} />
                        ))}
                      </datalist>
                    </label>
                  </div>
                )}
                {productionFormat === "spiritual_places_by_country" && (
                  <div className="form-row" style={{ marginBottom: 0 }}>
                    <label style={{ margin: 0, flex: 1 }}>
                      Country (required — LLM autonomously picks an iconic temple or sacred site in this country)
                      <input
                        name="country"
                        list="country-suggestions"
                        value={country}
                        onChange={(e) => setCountry(e.target.value)}
                        maxLength={120}
                        required
                        placeholder="e.g. India, Japan, Cambodia, Italy, Egypt, Israel, Turkey, Nepal, Peru, Greece..."
                      />
                      <datalist id="country-suggestions">
                        {["India", "Japan", "Cambodia", "Italy", "Egypt", "Israel", "Turkey", "Nepal", "Peru", "Greece", "Thailand", "Indonesia", "Mexico", "Spain", "Saudi Arabia"].map((c) => (
                          <option key={c} value={c} />
                        ))}
                      </datalist>
                    </label>
                  </div>
                )}
                <div className="form-row" style={{ marginBottom: 0 }}>
                  <label style={{ margin: 0, flex: 1.4, ...disabledWrapStyle(!activeSpec.allowDeity) }}>
                    {!activeSpec.allowDeity
                      ? "God / Goddess / Saint name(s) (Not used for this sub-format)"
                      : productionFormat === "spiritual_miracles"
                        ? "God / Goddess / Deity / Saint (required — LLM autonomously picks a celebrated miracle)"
                        : "God / Goddess / Saint name(s) — comma-separated (optional — auto-picks from scriptures if blank)"}
                    <input
                      name="deity_name"
                      list="deity-suggestions"
                      value={activeSpec.allowDeity ? deityName : ""}
                      disabled={!activeSpec.allowDeity}
                      onChange={(e) => setDeityName(e.target.value)}
                      maxLength={400}
                      required={Boolean(activeSpec.requireDeity)}
                      placeholder="e.g. Shri Shirdi Sai Baba, Lord Ganesha, Goddess Durga, Jesus Christ..."
                    />
                    <datalist id="deity-suggestions">
                      {[
                        "Shri Shirdi Sai Baba",
                        "Lord Shiva",
                        "Lord Ganesha",
                        "Lord Venkateswara",
                        "Goddess Lakshmi",
                        "Goddess Durga",
                        "Goddess Saraswati",
                        "Lord Hanuman",
                        "Lord Krishna",
                        "Lord Rama",
                        "Lord Subrahmanya",
                        "Jesus Christ",
                        "Prophet Muhammad (PBUH) — Symbolic Light & Sacred Stories",
                        "Gautama Buddha",
                        "Guru Nanak Dev Ji",
                      ].map((d) => (
                        <option key={d} value={d} />
                      ))}
                    </datalist>
                    <small style={{ display: "block", marginTop: "0.25rem", opacity: 0.78 }}>
                      Generates multiple blessing-form scenes symbolizing obstacle removal, peace &amp; happiness.
                    </small>
                  </label>
                  <label style={{ margin: 0, flex: 2, ...disabledWrapStyle(!activeSpec.allowMantra) }}>
                    {activeSpec.allowMantra
                      ? "Exact mantra / chant (optional — auto-picks unique scripture chant if blank)"
                      : "Exact mantra / chant (Only used for Mantra sub-formats)"}
                    <input
                      name="mantra_text"
                      value={activeSpec.allowMantra ? mantraText : ""}
                      disabled={!activeSpec.allowMantra}
                      onChange={(e) => setMantraText(e.target.value)}
                      maxLength={600}
                      placeholder="Leave blank to auto-pick from scriptures, or enter e.g. Om Sri Sainathaya Namaha"
                    />
                  </label>
                  <label style={{ margin: 0, maxWidth: "150px", ...disabledWrapStyle(!activeSpec.allowMantra) }}>
                    {activeSpec.allowMantra ? "Repetitions" : "Repetitions (Mantra only)"}
                    <input
                      name="mantra_repetitions"
                      type="number"
                      min={1}
                      max={108}
                      value={mantraRepetitions}
                      disabled={!activeSpec.allowMantra}
                      onChange={(e) => {
                        const nextReps = Math.max(1, Math.min(108, Number(e.target.value) || 10));
                        setMantraRepetitions(nextReps);
                        if (isMantra) {
                          const { cycleReps, loopFactor } = computeMantraCycle(nextReps);
                          const isFast =
                            productionFormat === "spiritual_energetic_mantra" ||
                            mantraStyle === "energetic_rhythmic";
                          const nextDur = Math.min(
                            120,
                            Math.max(30, Math.round(cycleReps * (isFast ? 3.5 : 4.5) + 8)),
                          );
                          setDuration(nextDur);
                          if (videoType === "motion_cinematic") {
                            setImageCount(
                              loopFactor > 1 ? 10 : Math.max(1, Math.ceil(nextDur / 5)),
                            );
                          }
                        }
                      }}
                    />
                  </label>
                  <label style={{ margin: 0, ...disabledWrapStyle(!activeSpec.allowMantra) }}>
                    {activeSpec.allowMantra ? "Chanting style" : "Chanting style (Mantra only)"}
                    <select
                      name="mantra_style"
                      value={mantraStyle}
                      disabled={!activeSpec.allowMantra}
                      onChange={(e) => setMantraStyle(e.target.value)}
                    >
                      <option value="energetic_rhythmic">
                        Energetic rhythmic (Shiva-mantra drums &amp; chorus)
                      </option>
                      <option value="vedic_chorus">
                        Powerful Vedic group chorus
                      </option>
                      <option value="meditative_temple">
                        Soulful meditative temple chant
                      </option>
                      <option value="bhajan_kirtan">
                        Bhajan / Kirtan call-and-response
                      </option>
                    </select>
                  </label>
                  <label style={{ margin: 0 }}>
                    Devotional artwork style
                    <select
                      aria-label="Devotional artwork style"
                      value={imageStyle}
                      onChange={(e) => setImageStyle(e.target.value)}
                    >
                      <option value="auto">
                        Auto — Let LLM Director choose the most EPIC visual style
                      </option>
                      <option value="digital_art">
                        Digital painting — Luminous Celestial
                      </option>
                      <option value="realistic_grandeur">
                        Realistic Grandeur — Photorealistic Cinema (Natural Skin &amp; Living Motion)
                      </option>
                      <option value="mythological_vfx">
                        Live-Action Epic Mythological Realism (IMAX VFX)
                      </option>
                      <option value="oil_painting">
                        Oil painting — Classical Devotional / Tanjore
                      </option>
                      <option value="watercolor">
                        Watercolor — Soft Sacred Wash
                      </option>
                      <option value="3d">
                        3D / Sacred Temple Murti
                      </option>
                    </select>
                  </label>
                  <label style={{ margin: 0 }}>
                    Spiritual image engine
                    <select
                      aria-label="Spiritual image engine"
                      name="spiritual_image_engine"
                      value={spiritualImageEngine}
                      onChange={(e) => setSpiritualImageEngine(e.target.value as "z_image" | "gemini" | "imagen4" | "openai" | "flux_ultra")}
                    >
                      <option value="gemini">
                        Nano Banana Pro (Google Gemini Image · fal.ai) — Default
                      </option>
                      <option value="imagen4">
                        Google Imagen 4 (fal.ai)
                      </option>
                      <option value="z_image">
                        Z-Image Turbo (fal.ai) — Fast &amp; $0.01/image
                      </option>
                      <option value="openai">
                        ChatGPT (chatgpt-image-latest)
                      </option>
                      <option value="flux_ultra">
                        Flux 1.1 Pro Ultra (fal.ai) — Ultra-crisp 2K scenery
                      </option>
                    </select>
                  </label>
                  {(productionFormat === "spiritual_storytelling" || isDocumentaryFormat) && (
                    <>
                      {!isDocumentaryFormat && (
                        <label style={{ margin: 0 }}>
                          Storytelling audio &amp; BGM
                          <select
                            aria-label="Storytelling audio mode"
                            value={storytellingAudioMode}
                            onChange={(e) =>
                              setStorytellingAudioMode(
                                e.target.value as "tts_builtin_bgm" | "suno_bgm" | "suno_bgm_tts" | "suno_pure_bgm",
                              )
                            }
                          >
                            <option value="suno_pure_bgm">
                              Pure Epic Instrumental BGM (Suno Score + Cinema SFX · No Narration)
                            </option>
                            <option value="suno_bgm_tts">
                              Suno Epic Instrumental BGM + Auto-Ducked Narration / Dialogue
                            </option>
                            <option value="tts_builtin_bgm">
                              Free Azure Neural TTS Narration + Soft Drone BGM ($0)
                            </option>
                            <option value="suno_bgm">
                              Suno Epic Devotional Musical Katha (Sung Vocals + Orchestra)
                            </option>
                          </select>
                        </label>
                      )}
                      {(isDocumentaryFormat ||
                        storytellingAudioMode === "tts_builtin_bgm" ||
                        storytellingAudioMode === "suno_bgm_tts") && (
                        <label style={{ margin: 0 }}>
                          Narrator voice (TTS Documentary · No Song)
                          <select
                            aria-label="Narrator voice gender"
                            value={storytellingVoiceGender}
                            onChange={(e) => setStorytellingVoiceGender(e.target.value as "male" | "female")}
                          >
                            <option value="male">Warm Male Narrator (Azure Neural · Free)</option>
                            <option value="female">Warm Female Narrator (Azure Neural · Free)</option>
                          </select>
                        </label>
                      )}
                    </>
                  )}
                  <label style={{ margin: 0 }}>
                    Visual production mode
                    <select
                      aria-label="Spiritual visual production mode"
                      name="spiritual_visual_mode"
                      value={spiritualVisualMode}
                      onChange={(e) => {
                        const nextMode = e.target.value as "multi_scene" | "single_image_motion" | "single_image_360" | "single_image_3d_orbit" | "single_image_local_vfx";
                        setSpiritualVisualMode(nextMode);
                        if (nextMode === "single_image_motion" || nextMode === "single_image_3d_orbit" || nextMode === "single_image_local_vfx") {
                          setImageCount(1);
                        } else if (nextMode === "single_image_360") {
                          setImageCount(8);
                        } else if (videoType === "motion_cinematic") {
                          setImageCount(
                            isMantra && mantraCycle.loopFactor > 1 ? 10 : Math.max(1, Math.ceil(duration / 5)),
                          );
                        }
                      }}
                    >
                      <option value="multi_scene">
                        Multi-Scene Storyboard — Unique sacred scenes per shot (Default)
                      </option>
                      <option value="single_image_360">
                        1 Hero Image → 360° Camera Rig — Same deity &amp; locked environment, 8 angles
                      </option>
                      <option value="single_image_3d_orbit">
                        1 Hero Image → 3D Kling Orbit — 1 exact image ($0 extra images) + 6 true 3D camera sweeps
                      </option>
                      <option value="single_image_motion">
                        1 Hero Image → Multi-Motion — 1 exact image ($0 extra images) + elemental VFX
                      </option>
                      <option value="single_image_local_vfx">
                        1 Hero Image → Local Drone VFX ($0 video cost · Calm still + petals/stars/aura)
                      </option>
                    </select>
                  </label>
                  <label style={{ margin: 0 }}>
                    Deity / Hero image (optional — exact likeness or 1-image anchor)
                    <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
                      <select
                        aria-label="Saved deity reference photo"
                        value={deityRefAssetId}
                        onChange={(e) => setDeityRefAssetId(e.target.value)}
                        style={{ flex: 1, margin: 0 }}
                      >
                        <option value="">None (generate from text)</option>
                        {(deityRefs.data ?? []).map((r) => (
                          <option key={r.id} value={r.id}>
                            {r.filename}
                          </option>
                        ))}
                      </select>
                      <label
                        className="button button-outline"
                        style={{ cursor: "pointer", margin: 0, whiteSpace: "nowrap", fontSize: "0.82rem", padding: "0.45rem 0.65rem" }}
                      >
                        {uploadDeityRef.isPending ? "Uploading..." : "Upload photo"}
                        <input
                          type="file"
                          accept=".png,.jpg,.jpeg,.webp,image/*"
                          style={{ display: "none" }}
                          disabled={uploadDeityRef.isPending}
                          onChange={(e) => {
                            const f = e.target.files?.[0];
                            if (f) uploadDeityRef.mutate(f);
                            e.target.value = "";
                          }}
                        />
                      </label>
                    </div>
                  </label>
                </div>
                {isMantra && (
                  <small style={{ display: "block", opacity: 0.85 }}>
                    {mantraCycle.loopFactor > 1
                      ? `${mantraRepetitions}× chant mode: Suno generates a ${mantraCycle.cycleReps}-chant cycle (~${duration}s), and 4K assembly seamlessly crossfade-loops it ${mantraCycle.loopFactor}× → exact ${mantraCycle.cycleReps * mantraCycle.loopFactor} chants (~${((duration * mantraCycle.loopFactor) / 60).toFixed(1)} min) at $0 extra Suno cost.`
                      : `Single-pass mode: Suno generates all ${mantraRepetitions} chants in one ~${duration}s track.`}
                  </small>
                )}
              </div>
            )}
            {videoType !== "still" && (
              <label
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "0.5rem",
                  margin: 0,
                  cursor: activeSpec.allowLipSync ? "pointer" : "not-allowed",
                  fontSize: "0.9rem",
                  ...disabledWrapStyle(!activeSpec.allowLipSync),
                }}
              >
                <input
                  type="checkbox"
                  name="enable_lip_sync"
                  checked={activeSpec.allowLipSync && enableLipSync}
                  disabled={!activeSpec.allowLipSync}
                  onChange={(e) => setEnableLipSync(e.target.checked)}
                  style={{ width: "auto", margin: 0 }}
                />
                <span>
                  <strong>Include Lip-Sync</strong>{" "}
                  <span style={{ opacity: 0.72 }}>
                    {!activeSpec.allowLipSync
                      ? "(automatically disabled for this sub-format)"
                      : "(unchecked skips lip-sync completely and goes straight from Video Clips to 4K assembly)"}
                  </span>
                </span>
              </label>
            )}
            <div
              style={{
                display: "flex",
                alignItems: "center",
                gap: "0.75rem",
                flexWrap: "wrap",
              }}
            >
              <label
                style={{
                  display: "inline-flex",
                  alignItems: "center",
                  gap: "0.5rem",
                  margin: 0,
                  cursor: "pointer",
                  fontSize: "0.9rem",
                }}
              >
                <input
                  type="checkbox"
                  name="extended_broadcast_enabled"
                  checked={extendedBroadcastEnabled}
                  onChange={(e) => setExtendedBroadcastEnabled(e.target.checked)}
                  style={{ width: "auto", margin: 0 }}
                />
                <span>
                  <strong>Create extended broadcast</strong>{" "}
                  <span style={{ opacity: 0.72 }}>
                    (after 4K assembly, smoothly crossfade-loops with 2.5s video &amp; audio transition)
                  </span>
                </span>
              </label>
              {extendedBroadcastEnabled && (
                <select
                  aria-label="Extended broadcast duration"
                  name="extended_broadcast_minutes"
                  value={extendedBroadcastMinutes}
                  onChange={(e) => setExtendedBroadcastMinutes(Number(e.target.value) || 15)}
                  style={{ width: "auto", margin: 0 }}
                >
                  <option value={10}>10 minutes</option>
                  <option value={15}>15 minutes</option>
                  <option value={30}>30 minutes</option>
                  <option value={60}>1 hour</option>
                  <option value={180}>3 hours</option>
                </select>
              )}
            </div>
            {castMode !== "scenery" && (
              <div className="identity-members">
                {["male_solo", "duet"].includes(castMode) && (
                  <CastSelector role="male" />
                )}
                {["female_solo", "duet"].includes(castMode) && (
                  <CastSelector role="female" />
                )}
              </div>
            )}
          </div>
          <div className="form-row">
            <label>
              Series / Sequel Mode (optional — continue world, hero &amp; saga from a previous episode)
              <select
                aria-label="Continue from previous episode"
                value={seriesParentPlanId}
                onChange={(e) => setSeriesParentPlanId(e.target.value)}
              >
                <option value="">Standalone new production (fresh story &amp; world)</option>
                {(plans.data ?? [])
                  .filter((p) => p.status === "ready" || p.status === "started")
                  .slice(0, 25)
                  .map((p) => {
                    const pTitle =
                      (p.effective?.suggested_title as string | undefined) ||
                      (p.selection?.title as string | undefined) ||
                      `Production ${p.id.slice(0, 8)}`;
                    const pTheme =
                      (p.effective?.chosen_story_theme as string | undefined) ||
                      (p.selection?.custom_theme as string | undefined) ||
                      "";
                    return (
                      <option key={p.id} value={p.id}>
                        Continue from: {pTitle}
                        {pTheme ? ` — ${pTheme.slice(0, 55)}` : ""}
                      </option>
                    );
                  })}
              </select>
            </label>
            <label>
              Song name (optional — auto-populated by LLM if blank)
              <input
                name="title"
                maxLength={160}
                placeholder="Leave blank to let the LLM name the song"
              />
            </label>
            <label>
              Similar to (optional — song name or YouTube URL)
              <input
                name="similar_to"
                maxLength={500}
                placeholder="Song name or YouTube URL (e.g. https://youtu.be/... or Shiva Tandava Stotram)"
              />
            </label>
            <SearchableChoice
              label="Song language"
              name="language"
              value={language}
              options={languageChoices}
              onChange={setLanguage}
              required
              custom
            />



            <label>
              World / setting
              <select
                name="world"
                value={world}
                onChange={(e) => setWorld(e.target.value)}
              >
                {[
                  ["realistic", "Realistic"],
                  ["fantasy", "Fantasy"],
                  ["mythological", "Mythological"],
                  ["fairy_tale", "Fairy tale"],
                  ["cosmic", "Cosmic / celestial"],
                  ["custom", "Custom (use optional instructions)"],
                ].map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <div style={disabledWrapStyle(!activeSpec.allowMusicGenre)}>
              <SearchableChoice
                label={
                  activeSpec.allowMusicGenre
                    ? "Musical genre"
                    : "Musical genre (Auto-locked for this sub-format)"
                }
                name="genre"
                value={genre}
                options={musicalGenreChoices}
                onChange={setGenre}
                required
                custom
              />
            </div>
            <SearchableChoice
              label="Cultural aesthetics"
              name="culture"
              value={culture}
              options={cultureChoices}
              onChange={setCulture}
              custom
            />
            {isCinematicFormat && !isSpiritual ? (
              <SearchableChoice
                label={
                  productionFormat === "cinematic_still"
                    ? "Dance & pose movement style"
                    : "Dance & movement style"
                }
                name="dance_style"
                value={danceStyle}
                options={danceStyleChoices}
                onChange={setDanceStyle}
                custom
              />
            ) : (
              <label>
                {isSpiritual
                  ? "Spiritual / Devotional mood"
                  : isMusicFormat
                    ? "Song mood"
                    : productionFormat === "jam_session"
                      ? "Jam session mood"
                      : "Concert mood"}
                <select
                  name="mood"
                  value={songMood}
                  onChange={(e) => setSongMood(e.target.value)}
                >
                  {[
                    ["auto", "Interpret from context"],
                    ["melody", "Melody"],
                    ["mass_beats", "Mass beats"],
                    ["folk", "Folk"],
                    ["folk_dance", "Folk dance"],
                    ["romantic", "Romantic"],
                    ["soulful", "Soulful"],
                    ["carnatic", "Carnatic / Classical"],
                    ["retro", "Retro melody"],
                    ["devotional", "Spiritual / Devotional"],
                    ["energetic", "Energetic"],
                    ["concert", "Concert"],
                    ["casual", "Casual / Unplugged"],
                  ].map(([m, label]) => (
                    <option value={m} key={m}>
                      {label}
                    </option>
                  ))}
                </select>
              </label>
            )}
            <label>
              Target song duration ({durationUnit === "min" ? "minutes, max 10m" : "seconds, max 600s"})
              <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
                <input
                  name="duration"
                  type={durationUnit === "auto" ? "text" : "number"}
                  step="any"
                  value={durationUnit === "auto" ? "Auto (LLM Director)" : durationText}
                  disabled={isMantra || durationUnit === "auto"}
                  onChange={(e) => {
                    const raw = e.target.value;
                    setDurationText(raw);
                    const parsed = Number(raw);
                    if (raw.trim() !== "" && Number.isFinite(parsed) && parsed > 0) {
                      const secs = Math.round(durationUnit === "min" ? parsed * 60 : parsed);
                      if (secs >= 15 && secs <= 600) {
                        setDuration(secs);
                        if (videoType === "motion_cinematic") {
                          setImageCount(
                            isSpiritual
                              ? Math.min(20, Math.max(6, Math.round(secs / 12)))
                              : Math.max(1, Math.ceil(secs / 5)),
                          );
                        }
                      }
                    }
                  }}
                  onBlur={() => {
                    if (durationUnit === "auto") return;
                    const parsed = Number(durationText);
                    const rawSecs = Number.isFinite(parsed) && parsed > 0 ? (durationUnit === "min" ? parsed * 60 : parsed) : duration || 30;
                    const clamped = Math.max(15, Math.min(600, Math.round(rawSecs)));
                    setDuration(clamped);
                    setDurationText(durationUnit === "min" ? String(Number((clamped / 60).toFixed(2))) : String(clamped));
                  }}
                  min={durationUnit === "min" ? 0.25 : 15}
                  max={durationUnit === "min" ? 10 : 600}
                  style={{ flex: 1, margin: 0 }}
                  required={durationUnit !== "auto"}
                />
                <select
                  aria-label="Duration unit"
                  value={isMantra ? "min" : durationUnit}
                  disabled={isMantra}
                  onChange={(e) => {
                    const v = e.target.value;
                    setDurationUnit(v === "auto" ? "auto" : v === "min" ? "min" : "sec");
                  }}
                  style={{ width: "auto", margin: 0 }}
                >
                  <option value="auto">Auto (LLM)</option>
                  <option value="min">Minutes</option>
                  <option value="sec">Seconds</option>
                </select>
              </div>
              {!isMantra && durationUnit === "auto" && (
                <small style={{ opacity: 0.72 }}>
                  LLM Director automatically chooses the ideal duration &amp; scene count for your story (typically 2–5 min).
                </small>
              )}
              {!isMantra && durationUnit !== "auto" && (
                <small style={{ opacity: 0.72 }}>
                  {durationUnit === "min"
                    ? `= ${duration} seconds (max 10 min / 600 sec)`
                    : `= ${(duration / 60).toFixed(1)} min (max 600 sec / 10 min)`}
                </small>
              )}
              {isMantra ? (
                <small style={{ opacity: 0.72 }}>
                  Auto-derived from {mantraRepetitions}× chants (
                  {mantraCycle.loopFactor > 1
                    ? `${mantraCycle.cycleReps}×${mantraCycle.loopFactor} seamless loop ≈ ${((duration * mantraCycle.loopFactor) / 60).toFixed(1)} min`
                    : `~${duration}s`}
                  ) — use Extended Broadcast in Song Workflow to extend up to 3 hrs.
                </small>
              ) : null}
            </label>
            <label>
              Image style
              <select
                name="image_style"
                value={imageStyle}
                onChange={(e) => setImageStyle(e.target.value)}
              >
                {[
                  ["auto", "Auto — Let LLM Director choose the most EPIC style"],
                  ["realistic", "Realistic"],
                  ["realistic_grandeur", "Realistic Grandeur (Photorealistic Cinema)"],
                  ["mythological_vfx", "Live-Action Epic Mythological Realism (IMAX VFX)"],
                  ["animated", "Animated / cartoon still"],
                  ["anime", "Anime"],
                  ["3d", "3D render"],
                  ["watercolor", "Watercolor"],
                  ["oil_painting", "Oil painting"],
                  ["digital_art", "Digital painting / art"],
                  ["custom", "Custom style"],
                ].map(([k, v]) => (
                  <option key={k} value={k}>
                    {v}
                  </option>
                ))}
              </select>
            </label>
            <label>
              Image count
              <input
                name="image_count"
                type="number"
                min={1}
                max={videoType === "motion_cinematic" ? 180 : 12}
                value={
                  isSpiritual && (spiritualVisualMode === "single_image_motion" || spiritualVisualMode === "single_image_3d_orbit" || spiritualVisualMode === "single_image_local_vfx")
                    ? 1
                    : isSpiritual && spiritualVisualMode === "single_image_360"
                      ? 8
                      : (productionFormat === "spiritual_storytelling" || isDocumentaryFormat)
                        ? Math.min(14, Math.max(8, Math.round(duration / 14)))
                        : productionFormat === "spiritual_storyboard"
                          ? Math.min(12, Math.max(6, Math.round(duration / 15)))
                          : isSpiritual && videoType === "motion_cinematic"
                            ? Math.min(20, Math.max(6, Math.round(duration / 12)))
                            : imageCount
                }
                disabled={
                  (isSpiritual && (spiritualVisualMode === "single_image_motion" || spiritualVisualMode === "single_image_3d_orbit" || spiritualVisualMode === "single_image_local_vfx" || spiritualVisualMode === "single_image_360")) ||
                  productionFormat === "spiritual_storyboard" ||
                  productionFormat === "spiritual_storytelling" ||
                  isDocumentaryFormat
                }
                onChange={(e) => setImageCount(Math.max(1, Number(e.target.value) || 1))}
                required
              />
              {(productionFormat === "spiritual_storytelling" || isDocumentaryFormat) ? (
                <small style={{ opacity: 0.72 }}>
                  Auto-decided by LLM Director from the narrated documentary chapters &amp; {duration}s duration (~{Math.min(14, Math.max(8, Math.round(duration / 14)))} epic scenes)
                </small>
              ) : productionFormat === "spiritual_storyboard" ? (
                <small style={{ opacity: 0.72 }}>
                  Auto-decided by LLM Director from the deity&apos;s storyboard &amp; {duration}s duration (~{Math.min(12, Math.max(6, Math.round(duration / 15)))} scenes)
                </small>
              ) : isSpiritual && spiritualVisualMode === "single_image_local_vfx" ? (
                <small style={{ opacity: 0.72 }}>
                  Locked to 1 hero image with local drone VFX + deity-matched petals/stars/aura ($0 video cost, zero eye fatigue)
                </small>
              ) : isSpiritual && spiritualVisualMode === "single_image_3d_orbit" ? (
                <small style={{ opacity: 0.72 }}>
                  Locked to 1 hero image → drives 6 true 3D Kling front-arc camera orbit sweeps with 100% locked environment ($0 extra image cost)
                </small>
              ) : isSpiritual && spiritualVisualMode === "single_image_motion" ? (
                <small style={{ opacity: 0.72 }}>
                  Locked to 1 hero image (reused across multiple elemental motion clips at $0 extra image cost)
                </small>
              ) : isSpiritual && spiritualVisualMode === "single_image_360" ? (
                <small style={{ opacity: 0.72 }}>
                  1 Hero anchor + 360° camera angles with locked environment (recommended: 8)
                </small>
              ) : isSpiritual && videoType === "motion_cinematic" ? (
                <small style={{ opacity: 0.72 }}>
                  Balanced Smart Director (~12s/shot with slow-mo, local 3D drone, Kling AI motion &amp; $0 reverse-frame holds = {Math.min(20, Math.max(6, Math.round(duration / 12)))} shots)
                </small>
              ) : videoType === "motion_cinematic" ? (
                <small style={{ opacity: 0.72 }}>
                  Auto-set from duration ({duration}s / 5s = {Math.ceil(duration / 5)} shots)
                </small>
              ) : null}
            </label>
            <label>
              Visual grandeur
              <select
                name="visual_grandeur"
                value={visualGrandeur}
                onChange={(e) => setVisualGrandeur(e.target.value)}
              >
                {["intimate", "cinematic", "grand", "epic"].map((v) => (
                  <option key={v} value={v}>
                    {v}
                  </option>
                ))}
              </select>
            </label>

          </div>
          {videoType === "still" && (
            <div
              style={{
                padding: "0.85rem",
                borderRadius: "10px",
                border: "1px solid rgba(0,0,0,0.08)",
                background: "rgba(0,0,0,0.02)",
                display: "grid",
                gap: "0.65rem",
                marginBottom: "0.85rem",
              }}
            >
              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.5rem", flexWrap: "wrap" }}>
                <strong style={{ fontSize: "0.92rem" }}>
                  Still-image artwork &amp; native-language title overlay (optional)
                </strong>
                {studioImageIds.length > 0 && (
                  <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
                    <span className="badge" style={{ background: "rgba(79,119,45,0.14)", color: "#2d4f16" }}>
                      {studioImageIds.length} image{studioImageIds.length > 1 ? "s" : ""} selected ($0 image cost)
                    </span>
                    <Button
                      type="button"
                      variant="outline"
                      onClick={() => {
                        setStudioImageIds([]);
                        setImageCount(1);
                      }}
                    >
                      Clear selection
                    </Button>
                  </div>
                )}
              </div>
              <div>
                <small style={{ display: "block", marginBottom: "0.45rem", opacity: 0.78 }}>
                  Click one or multiple saved images from your <strong>Images</strong> library to rotate across this still-image video at $0 image cost (up to 12), or leave none selected to generate fresh artwork:
                </small>
                {(libraryImages.data?.length ?? 0) > 0 ? (
                  <div style={{ display: "flex", flexWrap: "wrap", gap: "0.55rem", maxHeight: "260px", overflowY: "auto", padding: "0.25rem 0" }}>
                    {libraryImages.data!.map((img) => {
                      const idx = studioImageIds.indexOf(img.id);
                      return (
                        <LibraryImageThumb
                          key={img.id}
                          img={img}
                          order={idx >= 0 ? idx + 1 : 0}
                          onToggle={() => {
                            setStudioImageIds((prev) => {
                              const next = prev.includes(img.id)
                                ? prev.filter((x) => x !== img.id)
                                : prev.length < 12
                                  ? [...prev, img.id]
                                  : prev;
                              setImageCount(Math.max(1, next.length || 1));
                              return next;
                            });
                          }}
                        />
                      );
                    })}
                  </div>
                ) : (
                  <small style={{ opacity: 0.7 }}>No saved library images yet — fresh artwork will be generated.</small>
                )}
              </div>
              <div className="form-row">
                <label>
                  Song title overlay text (leave blank to use song name)
                  <input
                    value={overlayText}
                    onChange={(e) => setOverlayText(e.target.value)}
                    maxLength={200}
                    placeholder="e.g. Neetho Prathi Daari"
                  />
                </label>
              </div>
              <div className="form-row">
                <label>
                  Overlay subtitle (optional)
                  <input
                    value={overlaySubtitle}
                    onChange={(e) => setOverlaySubtitle(e.target.value)}
                    maxLength={200}
                    placeholder="e.g. Artist name"
                  />
                </label>
                <label>
                  Text placement
                  <select
                    value={overlayPosition}
                    onChange={(e) => setOverlayPosition(e.target.value)}
                  >
                    {OVERLAY_POSITIONS.map((pos) => (
                      <option key={pos.value} value={pos.value}>
                        {pos.label}
                      </option>
                    ))}
                  </select>
                </label>
                <label>
                  Typography style
                  <select
                    value={overlayStyle}
                    onChange={(e) => setOverlayStyle(e.target.value)}
                  >
                    {OVERLAY_STYLES.map((st) => (
                      <option key={st.value} value={st.value}>
                        {st.label}
                      </option>
                    ))}
                  </select>
                </label>
              </div>
              {chosenLibBlob && (
                <div style={{ maxWidth: "520px" }}>
                  <TitleOverlayPreview
                    src={chosenLibBlob}
                    alt={chosenLibImg?.title || "Selected title image"}
                    title={overlayText}
                    subtitle={overlaySubtitle}
                    position={overlayPosition}
                    style={overlayStyle}
                  />
                </div>
              )}
            </div>
          )}
          <SceneFields
            defaultType={initialVideoType}
            videoType={videoType}
            hideVideoFormat
            hideCast
          />
          <VFXFields />
          <div style={disabledWrapStyle(!activeSpec.allowComposer)}>
            <ComposerStyle />
          </div>
          <label>
            Additional creative instructions (optional)
            <textarea
              name="instructions"
              maxLength={6000}
              placeholder="Only add details you want beyond the selections."
            />
          </label>
          <details>
            <summary>Provide my own brief override</summary>
            <label>
              Brief override (optional)
              <textarea
                name="brief_override"
                maxLength={600}
                placeholder="Replaces auto briefs and skips the brief-building LLM call. You can edit the three stage briefs before starting."
              />
            </label>
          </details>
          <Button disabled={propose.isPending}>Prepare brief plan</Button>
        </form>
        <p>
          Planning selections is free. The next step shows the LLM cost before
          approval. A supplied complete override skips the brief-building call.
        </p>
        {!plan && <WorkspaceBudget compact />}
        <Link to="/lyrics">Workspace spending limit</Link> ·{" "}
        <Link to="/providers">Provider configuration</Link>
      </section>
      {plan && (
        <section className="panel direction-panel">
          <h2>
            {String(plan.selection.title || "Untitled song (auto-title pending)")} ·{" "}
            {plan.status.replaceAll("_", " ")}
          </h2>
          <p>
            Brief generation reserve:{" "}
            <strong>{money(plan.estimate_microusd)}</strong>
            {plan.provider.platform &&
              ` · ${plan.provider.platform} · ${plan.provider.model}`}
          </p>
          <WorkspaceBudget
            compact
            requiredMicrousd={
              plan.status === "proposed" ? plan.estimate_microusd : undefined
            }
            onUpdated={() => approve.reset()}
          />
          <details>
            <summary>Review selected values</summary>
            <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
              {JSON.stringify(plan.selection, null, 2)}
            </pre>
          </details>
          {plan.error && (
            <div
              role="alert"
              style={{
                padding: "0.75rem",
                borderRadius: "8px",
                border: "1px solid rgba(200, 40, 40, 0.35)",
                background: "rgba(200, 40, 40, 0.06)",
                display: "grid",
                gap: "0.45rem",
              }}
            >
              <strong style={{ color: "#9c1f1f" }}>Full error details</strong>
              <pre
                style={{
                  margin: 0,
                  whiteSpace: "pre-wrap",
                  overflowWrap: "anywhere",
                  fontSize: "0.84rem",
                  maxHeight: "220px",
                  overflowY: "auto",
                }}
              >
                {plan.error}
              </pre>
            </div>
          )}
          {["failed", "needs_reconciliation", "reconciled"].includes(plan.status) && (
            <div style={{ display: "flex", gap: "0.6rem", alignItems: "center", flexWrap: "wrap" }}>
              <Button disabled={retry.isPending} onClick={() => retry.mutate()}>
                {retry.isPending ? "Resuming..." : "Retry brief generation"}
              </Button>
              <small style={{ opacity: 0.72 }}>
                Resumes this brief plan with the current provider configuration.
              </small>
            </div>
          )}
          {plan.status === "proposed" && (
            <form
              onSubmit={(e) => {
                e.preventDefault();
                approve.mutate();
              }}
            >
              <label>
                <input type="checkbox" required />I approve the displayed paid
                LLM brief-generation request.
              </label>
              <label>
                <input type="checkbox" required />I approve sending these
                creative selections to the configured LLM.
              </label>
              <Button disabled={approve.isPending}>
                Approve LLM & build briefs
              </Button>
            </form>
          )}
          {["approved", "sent"].includes(plan.status) && (
            <div
              role="status"
              style={{
                padding: "0.75rem",
                borderRadius: "8px",
                background: "rgba(0,0,0,0.035)",
                display: "grid",
                gap: "0.4rem",
              }}
            >
              <strong>Building your coherent creative briefs...</strong>
              <progress style={{ width: "100%" }} />
              <small style={{ opacity: 0.72 }}>
                Generating song title, lyrics brief, Suno music brief, and image brief.
              </small>
            </div>
          )}
          {plan.status === "ready" && (
            <BriefReview
              key={plan.id}
              plan={plan}
              pending={start.isPending}
              onStart={(title, briefs) => start.mutate({ title, briefs })}
            />
          )}{" "}
          {plan.status === "started" && (
            <p>
              <Link to={`/lyrics/${plan.lyrics_document_id}`}>
                Review lyrics
              </Link>{" "}
              ·{" "}
              <Link to={`/songs/${plan.song_id}`}>Continue music & images</Link>{" "}
              ·{" "}
              <Link to={`/song-workflow?song=${plan.song_id}`}>
                Open song workflow
              </Link>
            </p>
          )}
          {Object.keys(plan.generated).length > 0 && (
            <details>
              <summary>Original LLM-generated briefs</summary>
              <pre style={{ whiteSpace: "pre-wrap", overflowWrap: "anywhere" }}>
                {JSON.stringify(plan.generated, null, 2)}
              </pre>
            </details>
          )}
          {plan.status === "needs_reconciliation" && (
            <Button
              variant="outline"
              disabled={reconcile.isPending}
              onClick={() => reconcile.mutate()}
            >
              {reconcile.isPending
                ? "Auto-reconciling…"
                : "Auto-reconcile with provider API"}
            </Button>
          )}
        </section>
      )}
      <section className="panel direction-panel">
        <h2>Creative plans</h2>
        {plans.data?.map((p) => (
          <Button
            key={p.id}
            variant="ghost"
            onClick={() => setParams({ plan: p.id })}
          >
            {String(p.selection.title)} · {p.status.replaceAll("_", " ")}
          </Button>
        ))}
      </section>
    </>
  );
}
