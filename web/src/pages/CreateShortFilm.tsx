import { useState } from "react";
import { useNavigate } from "react-router-dom";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Clapperboard,
  Film,
  Globe,
  Heart,
  Loader2,
  Sparkles,
  Tv,
  Users,
} from "lucide-react";
import { api } from "../api";
import { Button, ErrorNotice, PageHeading } from "../components/ui";

type SettingOption = {
  id: string;
  title: string;
  subtitle: string;
  emoji: string;
  world: string;
};

const SETTINGS: SettingOption[] = [
  { id: "modern", title: "Modern", subtitle: "Contemporary city, cafes, offices, startups & everyday humor", emoji: "🏙️", world: "realistic" },
  { id: "traditional", title: "Traditional", subtitle: "Heritage homes, joint families, festivals & timeless warmth", emoji: "🏡", world: "realistic" },
  { id: "village", title: "Village", subtitle: "Lush countryside, paddy fields, courtyard laughter & pure heart", emoji: "🌾", world: "realistic" },
  { id: "retro", title: "Period / Retro", subtitle: "Nostalgic 80s–90s charm, handwritten letters, bicycles & romance", emoji: "📻", world: "realistic" },
  { id: "nri", title: "NRI / Cross-Cultural", subtitle: "Diaspora life bridging cultural roots with Western everyday life", emoji: "✈️", world: "realistic" },
  { id: "auto", title: "Smart Mix (LLM Decides)", subtitle: "Let the director choose the freshest setting for your story", emoji: "✨", world: "realistic" },
];

const LANGUAGES_WITH_CULTURES: {
  code: string;
  label: string;
  cultures: string[];
}[] = [
  {
    code: "te",
    label: "Telugu",
    cultures: ["Andhra Pradesh", "Telangana", "Godavari / Coastal Village", "Modern Hyderabad", "Telugu NRI (USA/Global)"],
  },
  {
    code: "en",
    label: "Western English",
    cultures: ["USA", "Canada", "Australia", "UK / Europe", "Modern Global"],
  },
  {
    code: "hi",
    label: "Hindi",
    cultures: ["North India / Heartlands", "Modern Mumbai / Delhi", "Traditional Village", "Indian NRI"],
  },
  {
    code: "ta",
    label: "Tamil",
    cultures: ["Chennai / Modern Tamil Nadu", "Madurai / Heritage Village", "Global Tamil"],
  },
  {
    code: "kn",
    label: "Kannada",
    cultures: ["Bengaluru / Modern", "Mysuru / Malnad Village", "Coastal Karnataka"],
  },
  {
    code: "ml",
    label: "Malayalam",
    cultures: ["Kerala Backwaters & Village", "Modern Kochi", "Global Malayali"],
  },
  {
    code: "es",
    label: "Spanish",
    cultures: ["Mexico / Latin America", "Spain", "US Hispanic"],
  },
  {
    code: "fr",
    label: "French",
    cultures: ["France / Paris", "Quebec / Canada", "French Countryside"],
  },
  {
    code: "ja",
    label: "Japanese",
    cultures: ["Modern Tokyo", "Traditional Kyoto / Countryside"],
  },
  {
    code: "ko",
    label: "Korean",
    cultures: ["Modern Seoul", "Coastal / Village Korea"],
  },
];

const COMPANION_LANGUAGES: [string, string][] = [
  ["en", "Western English (USA / Global)"],
  ["te", "Telugu"],
  ["hi", "Hindi"],
  ["ta", "Tamil"],
  ["kn", "Kannada"],
  ["ml", "Malayalam"],
  ["es", "Spanish"],
  ["fr", "French"],
];

type SavedRef = {
  id: string;
  title: string;
  asset_id?: string;
  image_url?: string;
  tags?: string[];
};

type PlanResponse = {
  id: string;
  status?: string;
  song_id?: string | null;
};

const MAX_HIST = 4;
function readHistory(key: string): string[] {
  try {
    const raw = localStorage.getItem(key);
    const arr = raw ? JSON.parse(raw) : [];
    return Array.isArray(arr) ? arr.filter((x) => typeof x === "string" && x.trim()).slice(0, MAX_HIST) : [];
  } catch {
    return [];
  }
}
function pushHistory(key: string, val: string): string[] {
  const v = val.trim();
  const prev = readHistory(key);
  if (!v) return prev;
  const next = [v, ...prev.filter((x) => x !== v)].slice(0, MAX_HIST);
  try {
    localStorage.setItem(key, JSON.stringify(next));
  } catch {
    // ignore
  }
  return next;
}

function RecentDropdown({
  items,
  open,
  onSelect,
}: {
  items: string[];
  open: boolean;
  onSelect: (val: string) => void;
}) {
  if (!open || items.length === 0) return null;
  return (
    <div
      style={{
        position: "absolute",
        left: 0,
        right: 0,
        top: "100%",
        marginTop: "0.2rem",
        background: "#fff",
        border: "1px solid rgba(0,0,0,0.16)",
        borderRadius: "10px",
        boxShadow: "0 10px 24px rgba(0,0,0,0.12)",
        zIndex: 50,
        overflow: "hidden",
      }}
    >
      <div style={{ padding: "0.3rem 0.6rem", fontSize: "0.7rem", fontWeight: 700, color: "#6b7280", background: "#f9fafb", borderBottom: "1px solid rgba(0,0,0,0.06)" }}>
        RECENT (LAST 4) — CLICK TO USE
      </div>
      {items.map((item, i) => (
        <button
          key={i}
          type="button"
          onMouseDown={(e) => {
            e.preventDefault();
            onSelect(item);
          }}
          title={item}
          style={{
            display: "block",
            width: "100%",
            textAlign: "left",
            padding: "0.45rem 0.65rem",
            border: "none",
            borderBottom: i < items.length - 1 ? "1px solid rgba(0,0,0,0.06)" : "none",
            background: "#fff",
            cursor: "pointer",
            fontSize: "0.82rem",
            color: "#111827",
            whiteSpace: "nowrap",
            overflow: "hidden",
            textOverflow: "ellipsis",
          }}
        >
          {item}
        </button>
      ))}
    </div>
  );
}

type StoryGenreId = "comedy" | "romance" | "thriller" | "scifi" | "devotional" | "action";

const STORY_GENRES: {
  id: StoryGenreId;
  icon: string;
  label: string;
  subtitle: string;
  dnaBadge: string;
  theme: string;
  scoreGenre: string;
  mood: string;
  dnaPrompt: string;
}[] = [
  {
    id: "comedy",
    icon: "😂",
    label: "Comedy / Skit",
    subtitle: "Raw regional slang, Straight Man vs. Confident Idiot, slapstick cues & twist payoff",
    dnaBadge: "😂 Built-in DNA: Raw Regional Slang · Straight Man vs. Confident Idiot · Slapstick Cues · Twist Payoff",
    theme: "friendship",
    scoreGenre: "Upbeat Playful Comedy Skit Score",
    mood: "energetic",
    dnaPrompt:
      "THEATRICAL FEATURE-FILM COMEDY DNA (MANDATORY PURE COMEDY, ZERO ROMANCE): Craft a genuinely laugh-out-loud, commercial-movie-caliber comedy sequence channeling the sharpest big-screen comedy writing native to this language & culture! Drop straight into a bold absurd premise, ego clash, or escalating misunderstanding in the FIRST 3 SECONDS. Pack EVERY SINGLE SHOT with razor-sharp punch dialogues, raw regional slang, biting deadpan comebacks, expressive comic timing/double-takes, and Rule-of-Three escalation — ending in a devastating twist or slapstick payoff! STRICTLY NO sentimental life-lesson filler unless explicitly requested.",
  },
  {
    id: "romance",
    icon: "💛",
    label: "Romance & Family",
    subtitle: "Warm chemistry, heartfelt emotion, playful humor & satisfying happy ending",
    dnaBadge: "💛 Built-in DNA: Warm Romance · Family Humor · Heartfelt Emotion · Happy Ending",
    theme: "romance",
    scoreGenre: "Cinematic Feel-Good Romance Drama Score",
    mood: "romantic",
    dnaPrompt:
      "FEEL-GOOD ROMANCE & FAMILY DRAMA DNA: Craft an unforgettable, genuinely engaging screenplay blending warm comedy & natural laughter, sweet romance/chemistry, playful fun, heartfelt emotion, and a deeply satisfying happy ending.",
  },
  {
    id: "thriller",
    icon: "🕵️",
    label: "Thriller / Mystery",
    subtitle: "Tight suspense, clues, red herrings, atmospheric tension & jaw-drop reveal",
    dnaBadge: "🕵️ Built-in DNA: High-Tension Suspense · Clues & Red Herrings · Atmospheric Mood · Jaw-Drop Reveal",
    theme: "mystery",
    scoreGenre: "Tense Cinematic Psychological Thriller Score",
    mood: "dramatic",
    dnaPrompt:
      "TIGHT CINEMATIC THRILLER / MYSTERY DNA: Open on an immediate unsettling hook or mystery within the first 5 seconds. Build relentless suspense through crisp visual clues, sharp interrogative dialogue, clever misdirection, moody shadow-and-rim lighting, and an unforgettable jaw-dropping twist reveal at the climax!",
  },
  {
    id: "scifi",
    icon: "🚀",
    label: "Sci-Fi / Futuristic",
    subtitle: "High-concept sci-fi premise, sleek futuristic worldbuilding & mind-bending twist",
    dnaBadge: "🚀 Built-in DNA: High-Concept Sci-Fi · Sleek Futuristic Worldbuilding · Visual Awe · Mind-Bending Twist",
    theme: "adventure",
    scoreGenre: "Epic Futuristic Sci-Fi Synth Orchestral Score",
    mood: "energetic",
    dnaPrompt:
      "HIGH-CONCEPT SCI-FI CINEMA DNA: Anchor the story in one grounded, mind-bending sci-fi premise (AI, time-loop, space frontier, memory tech, or futuristic city) with tactile grounded production design, crisp intelligent dialogue, escalating high-concept stakes, and a memorable sci-fi twist ending!",
  },
  {
    id: "devotional",
    icon: "🕉️",
    label: "Devotional / Mythic",
    subtitle: "Reverent sacred storytelling, divine grandeur, emotional faith & timeless awe",
    dnaBadge: "🕉️ Built-in DNA: Sacred Storytelling · Divine Grandeur · Emotional Devotion · Timeless Awe",
    theme: "devotion",
    scoreGenre: "Majestic Sacred Orchestral Devotional Score",
    mood: "devotional",
    dnaPrompt:
      "REVERENT DEVOTIONAL / MYTHOLOGICAL CINEMA DNA: Craft deeply respectful, awe-inspiring sacred storytelling rooted in authentic spiritual heritage — luminous divine cinematography, heartfelt human faith tested by adversity, and a goosebump-inducing moment of grace and triumph!",
  },
  {
    id: "action",
    icon: "🎬",
    label: "Action / Feature Film",
    subtitle: "High-stakes heroic conflict, kinetic visual set-pieces & blockbuster pacing",
    dnaBadge: "🎬 Built-in DNA: High-Stakes Conflict · Kinetic Set-Pieces · Sharp Dialogue · Blockbuster Payoff",
    theme: "adventure",
    scoreGenre: "High-Octane Blockbuster Action Orchestral Score",
    mood: "energetic",
    dnaPrompt:
      "BLOCKBUSTER ACTION / FEATURE FILM DNA: Establish high-stakes personal conflict immediately, escalate through kinetic real-time physical set-pieces, sharp punchy dialogue, bold low-angle hero cinematography, and an electrifying crowd-pleasing climax!",
  },
];

type SavedWebSeries = {
  series_title: string;
  latest_plan_id: string;
  episode_count: number;
  max_episode_number: number;
  next_episode_number: number;
  story_genre: StoryGenreId;
  comedy_track: boolean;
  language: string;
  culture: string;
  characters: string[];
};

export default function CreateShortFilm() {
  const nav = useNavigate();
  const [formatMode, setFormatMode] = useState<"short_film" | "webseries">("short_film");
  const [deliveryFormat, setDeliveryFormat] = useState<"long" | "short">("long");
  const [storyGenre, setStoryGenre] = useState<StoryGenreId>("comedy");
  const [selectedSeriesKey, setSelectedSeriesKey] = useState<string>("__new__");
  const [seriesParentPlanId, setSeriesParentPlanId] = useState<string>("");
  const [seriesTitle, setSeriesTitle] = useState("");
  const [episodeNumber, setEpisodeNumber] = useState<number>(1);
  const [language, setLanguage] = useState("te");
  const [culture, setCulture] = useState("Andhra Pradesh");
  const [customCulture, setCustomCulture] = useState("");
  const [enableCompanion, setEnableCompanion] = useState(true);
  const [companionLang, setCompanionLang] = useState("en");
  const [dialogueAudioMode, setDialogueAudioMode] = useState<"native_omni" | "locked_tts_lipsync">("native_omni");
  const [setting, setSetting] = useState<string>("modern");
  const [durationMinutes, setDurationMinutes] = useState<number>(0);
  const [title, setTitle] = useState("");
  const [storyPrompt, setStoryPrompt] = useState("");
  const [sceneBeatsOutline, setSceneBeatsOutline] = useState("");
  const [castMode, setCastMode] = useState<"new" | "reuse">("new");
  const [selectedRefIds, setSelectedRefIds] = useState<string[]>([]);
  const [focusedField, setFocusedField] = useState<"" | "title" | "series" | "prompt" | "culture">("");
  const [titleHist, setTitleHist] = useState<string[]>(() => readHistory("studio_sf_hist_title"));
  const [seriesHist, setSeriesHist] = useState<string[]>(() => readHistory("studio_sf_hist_series"));
  const [promptHist, setPromptHist] = useState<string[]>(() => readHistory("studio_sf_hist_prompt"));
  const [cultureHist, setCultureHist] = useState<string[]>(() => readHistory("studio_sf_hist_culture"));

  const refsQuery = useQuery({
    queryKey: ["reference-library-cast"],
    queryFn: () => api<{ items: SavedRef[]; tags: string[] }>("/reference-library"),
  });

  const webseriesQuery = useQuery({
    queryKey: ["saved-webseries-list"],
    queryFn: () => api<{ items: SavedWebSeries[] }>("/creative-plans/webseries"),
  });
  const savedWebSeries = webseriesQuery.data?.items || [];
  const activeSavedSeries = savedWebSeries.find((s) => s.series_title.toLowerCase() === selectedSeriesKey.toLowerCase());

  const langObj = LANGUAGES_WITH_CULTURES.find((l) => l.code === language) || LANGUAGES_WITH_CULTURES[0];
  const settingObj = SETTINGS.find((s) => s.id === setting) || SETTINGS[0];

  const handleLanguageChange = (nextLang: string) => {
    setLanguage(nextLang);
    const obj = LANGUAGES_WITH_CULTURES.find((l) => l.code === nextLang);
    if (obj && obj.cultures.length) {
      setCulture(obj.cultures[0]);
    }
    if (nextLang === "en") {
      setCompanionLang("te");
    } else {
      setCompanionLang("en");
    }
  };

  const toggleRefId = (id: string) => {
    setSelectedRefIds((prev) =>
      prev.includes(id) ? prev.filter((x) => x !== id) : prev.length < 12 ? [...prev, id] : prev,
    );
  };

  const produce = useMutation({
    mutationFn: async () => {
      setTitleHist(pushHistory("studio_sf_hist_title", title));
      setSeriesHist(pushHistory("studio_sf_hist_series", seriesTitle));
      setPromptHist(pushHistory("studio_sf_hist_prompt", storyPrompt));
      setCultureHist(pushHistory("studio_sf_hist_culture", customCulture));

      const genreObj = STORY_GENRES.find((g) => g.id === storyGenre) ?? STORY_GENRES[0];
      const isComedy = storyGenre === "comedy";
      const isShortDelivery = deliveryFormat === "short";
      const isComedySkit = formatMode === "short_film" && isComedy;
      const effectiveCulture = (customCulture.trim() || culture).trim();
      const isAutoDur = durationMinutes === 0;
      const targetSec = isShortDelivery
        ? isAutoDur
          ? 50
          : Math.min(58, Math.max(15, Math.round(durationMinutes * 60)))
        : isAutoDur
          ? isComedySkit
            ? 90
            : 600
          : Math.round(durationMinutes * 60);
      const computedShots = isShortDelivery
        ? targetSec <= 32
          ? 6
          : targetSec <= 48
            ? 8
            : 10
        : isAutoDur
          ? (isComedySkit ? 10 : 1)
          : durationMinutes <= 0.5
            ? 6
            : durationMinutes <= 1
              ? 8
              : durationMinutes <= 1.5
                ? 11
                : durationMinutes <= 2
                  ? 14
                  : durationMinutes <= 5
                    ? 20
                    : durationMinutes <= 15
                      ? 36
                      : 48;

      const sfInstructions = [
        genreObj.dnaPrompt,
        `CULTURAL & REGIONAL AUTHENTICITY: Ground all dialogue idioms, humor, family dynamics, names, locations, wardrobe, and everyday details organically in ${effectiveCulture} (${langObj.label}) with a ${settingObj.title} setting (${settingObj.subtitle}).`,
        "CAST & VOICE SEPARATION: Clearly identify `billing='lead'` protagonists (1-2 leads) vs `billing='supporting'` characters (friends, family, elders, comic relief) with distinct personalities and spoken `dialogue_line` + `dialogue_speaker` beats.",
        isComedy
          ? "EXPRESSIVE COMEDY CHARACTER-ACTOR CASTING & HILARIOUS FACIAL EXPRESSIONS: Do NOT cast generic identical fashion-model leads with polite smiles! Cast memorable, instantly funny theatrical character-actor archetypes (distinct quirky silhouettes, expressive faces, varied ages/builds/grooming — e.g. a puffed-up overconfident bluffer, a wide-eyed perpetually flustered sidekick, a razor-sharp deadpan realist, or a hilariously dramatic elder/boss) photographed in crisp bright cinema lighting with UNMISTAKABLE big-screen comic facial expressions (jaw-drop shock, smug overconfidence, dramatic side-eye, frantic panic grin, raised-eyebrow disbelief, comedic double-takes) in EVERY shot!"
          : "PHOTOGENIC CINEMA-LEAD CASTING & WARM BOKEH LIGHTING: Cast naturally handsome, beautiful, charismatic, photogenic cinema leads (warm expressive eyes, genuine candid smiles, sharp grooming, tasteful stylish modern/traditional/village wardrobe matching their culture) photographed with flattering soft warm key lighting, natural skin pores, and creamy shallow-DOF background bokeh (zero plastic AI sheen or harsh unflattering shadows).",
        "SCREENPLAY DISCIPLINE: Zero filler shots! Every scene must advance the story or comedy/emotion, using natural 1x real-time human movement and multi-angle coverage.",
        formatMode === "webseries"
          ? isComedy
            ? `COMEDY WEBSERIES EPISODE FORMAT: ${seriesTitle.trim() ? `Series "${seriesTitle.trim()}"` : "Original Comedy Web Series"}, Episode ${episodeNumber}. Reuse locked Reference Library character names & personalities verbatim (never rename them!), allow adding new recurring/guest characters naturally, and end on a punchy comedic twist/slapstick payoff with a funny hook for the next episode.`
            : `WEBSERIES EPISODE FORMAT (${genreObj.label}): ${seriesTitle.trim() ? `Series "${seriesTitle.trim()}"` : "Original Web Series"}, Episode ${episodeNumber}. Reuse locked Reference Library character names & personalities verbatim (never rename them!), deliver a complete episode arc, and end with a compelling hook for the next episode.`
          : isComedySkit
            ? "1–2 MIN COMEDY SKIT FORMAT: Keep the entire skit tight, punchy, and between 60–120 seconds (setup in first 10s, escalating comedy beats in the middle, hilarious punchline payoff in the final 10s)."
            : `SINGLE SHORT FILM FORMAT (${genreObj.label}): Deliver a complete, gripping 3-act ${genreObj.label.toLowerCase()} short film.`,
      ];
      if (isShortDelivery) {
        sfInstructions.push(
          "YOUTUBE SHORTS VERTICAL (9:16) FORMAT & FRAMING: This episode/film is produced EXCLUSIVELY for YouTube Shorts (vertical 9:16, strictly <= 58 seconds total). Start with an immediate visual/verbal hook in the FIRST 2 SECONDS, keep pacing razor-sharp with zero dead air, and end with an instant punchline/cliffhanger twist. CRITICAL 9:16 CENTER-SAFE COMPOSITION: Keep all speaking characters, faces, and key action tightly centered in the middle vertical column (center 56% of frame width) — never place subjects far left or far right at the frame edges so vertical 1080x1920 Shorts framing keeps every face razor-sharp and never cropped!",
        );
      }
      if (isAutoDur) {
        sfInstructions.push(
          isShortDelivery
            ? "AUTONOMOUS YOUTUBE SHORT RUNTIME: Set `recommended_duration_seconds` strictly between 35 and 56 seconds (under 60s) so it publishes natively as a YouTube Short."
            : isComedySkit
              ? "AUTONOMOUS SKIT RUNTIME: Set `recommended_duration_seconds` between 60 and 120 seconds (1–2 min) for tight viral comedy pacing."
              : "AUTONOMOUS SCREENPLAY RUNTIME (LLM DECIDES): Do NOT pad or rush — determine the exact natural runtime (between 3 and 25 minutes / 180–1500s) in `recommended_duration_seconds` based on your screenplay's scenes and natural 3s–12s real-time shot durations.",
        );
      }
      if (enableCompanion && companionLang && companionLang !== language) {
        sfInstructions.push(
          `DUAL-LANGUAGE READY: Write crisp, culturally vivid dialogue that also adapts cleanly into a companion ${companionLang.toUpperCase()} edition (you can generate the companion language 4K edition right after Assemble 4K in Production Studio!).`,
        );
      }

      const composedTheme = [
        formatMode === "webseries" && seriesTitle.trim()
          ? `WEB SERIES: ${seriesTitle.trim()} — Episode ${episodeNumber}`
          : "",
        `CULTURE / REGION: ${effectiveCulture} (${langObj.label}) · SETTING: ${settingObj.title}`,
        storyPrompt.trim()
          ? `USER STORY / THEME / SCRIPT:\n${storyPrompt.trim()}`
          : isComedy
            ? `Create a 100% original, laugh-out-loud theatrical-movie-level ${settingObj.title.toLowerCase()} ${langObj.label} (${effectiveCulture}) ${formatMode === "webseries" ? "comedy web series episode" : "comedy skit"} packed with razor-sharp punch dialogues, raw regional slang, ego-clash / escalating misunderstanding, deadpan comebacks, snappy comic timing, and a hilarious mic-drop twist payoff (pure comedy — NOT a romance or sentimental drama).`
            : `Create a 100% original, fresh ${settingObj.title.toLowerCase()} ${langObj.label} (${effectiveCulture}) ${formatMode === "webseries" ? "web series episode" : "short film"} packed with laughter, romance, fun, heartfelt emotion, a happy ending, and a thoughtful message.`,
      ]
        .filter(Boolean)
        .join("\n\n");

      const created = await api<PlanResponse>("/creative-plans", {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          format_category: formatMode === "webseries" ? "webseries" : "movies",
          production_format:
            formatMode === "webseries"
              ? episodeNumber > 1
                ? "webseries_sequel"
                : "webseries_pilot"
              : isComedySkit
                ? "movie_comedy_skit"
                : "movie_short_film",
          video_type: "motion_cinematic",
          title: title.trim(),
          language,
          culture: effectiveCulture,
          country: effectiveCulture,
          theme: genreObj.theme,
          world: storyGenre === "devotional" ? "mythological" : storyGenre === "scifi" ? "futuristic" : settingObj.world,
          genre: genreObj.scoreGenre,
          mood: genreObj.mood,
          story_genre: storyGenre,
          comedy_track: isComedy,
          delivery_format: deliveryFormat,
          aspect_ratio: isShortDelivery ? "9:16" : "16:9",
          custom_theme: composedTheme,
          prompt_enhance_mode: storyPrompt.trim().length > 200 ? "manual" : "auto",
          spiritual_image_engine: "gemini",
          spiritual_visual_mode: "multi_scene",
          storytelling_audio_mode: "suno_pure_bgm",
          storytelling_voice_gender: "male",
          enable_lip_sync: dialogueAudioMode === "locked_tts_lipsync",
          dialogue_audio_mode: dialogueAudioMode,
          duration_mode: isAutoDur ? "auto" : "manual",
          target_duration_seconds: targetSec,
          image_count: computedShots,
          image_style: "realistic_grandeur",
          visual_grandeur: "cinematic",
          resolution: "4k",
          companion_language: enableCompanion && companionLang !== language ? companionLang : "",
          series_title: formatMode === "webseries" ? seriesTitle.trim() : "",
          series_parent_plan_id: formatMode === "webseries" && seriesParentPlanId ? seriesParentPlanId : undefined,
          episode_number: formatMode === "webseries" ? episodeNumber : undefined,
          studio_image_ids: castMode === "reuse" ? selectedRefIds : [],
          additional_instructions: sfInstructions.join(" "),
          scene_beats_outline: sceneBeatsOutline.trim() || undefined,
        }),
      });
      if (created.status === "proposed") {
        await api(`/creative-plans/${created.id}/approve`, {
          method: "POST",
          body: JSON.stringify({
            acknowledge_paid_operation: true,
            acknowledge_external_transfer: true,
          }),
        });
      }
      return created;
    },
    onSuccess: (created) => {
      if (created.song_id) {
        nav(`/song-workflow?song=${created.song_id}`);
      } else {
        nav("/song-workflow");
      }
    },
  });

  return (
    <div style={{ display: "grid", gap: "1.15rem", maxWidth: "1100px" }}>
      <PageHeading
        eyebrow="CINEMA SHORT FILM & WEBSERIES STUDIO"
        title="Create short film"
        description="Minimal-click studio for feel-good Short Films & multi-episode Web Series — comedy, romance, fun, emotion, happy endings, authentic regional culture, distinct Lead/Supporting voices, and dual-language editions."
      />

      <ErrorNotice error={produce.error} />

      {/* 1. Format Mode & Language / Culture */}
      <section className="panel" style={{ padding: "1.1rem 1.25rem", borderRadius: "14px", background: "#fff", border: "1px solid rgba(0,0,0,0.08)" }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "0.75rem", marginBottom: "0.85rem" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
            <Film size={18} />
            <h2 style={{ margin: 0, fontSize: "1.05rem" }}>1. Format, language &amp; cultural world</h2>
          </div>
          <div style={{ display: "inline-flex", gap: "0.4rem", background: "#f3f4f6", padding: "0.25rem", borderRadius: "999px", flexWrap: "wrap" }}>
            <button
              type="button"
              onClick={() => {
                setFormatMode("short_film");
                if (storyGenre === "comedy" && durationMinutes === 0) setDurationMinutes(1.5);
              }}
              style={{
                padding: "0.35rem 0.95rem",
                borderRadius: "999px",
                border: "none",
                cursor: "pointer",
                fontWeight: 700,
                fontSize: "0.82rem",
                background: formatMode === "short_film" ? "#111827" : "transparent",
                color: formatMode === "short_film" ? "#fff" : "#374151",
              }}
            >
              🎬 Single Short Film
            </button>
            <button
              type="button"
              onClick={() => {
                setFormatMode("webseries");
              }}
              style={{
                padding: "0.35rem 0.95rem",
                borderRadius: "999px",
                border: "none",
                cursor: "pointer",
                fontWeight: 700,
                fontSize: "0.82rem",
                background: formatMode === "webseries" ? "#111827" : "transparent",
                color: formatMode === "webseries" ? "#fff" : "#374151",
                display: "inline-flex",
                alignItems: "center",
                gap: "0.3rem",
              }}
            >
              <Tv size={14} /> Web Series (Multi-Episode)
            </button>
          </div>
        </div>

        {/* Delivery Format Sub-Option: Long (16:9) vs Short (9:16 YouTube Shorts) */}
        <div
          style={{
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: "0.6rem",
            marginBottom: "0.85rem",
            padding: "0.55rem 0.75rem",
            borderRadius: "10px",
            background: deliveryFormat === "short" ? "rgba(220,38,38,0.06)" : "#f9fafb",
            border: deliveryFormat === "short" ? "1px solid rgba(220,38,38,0.24)" : "1px solid rgba(0,0,0,0.08)",
          }}
        >
          <div style={{ display: "grid", gap: "0.1rem" }}>
            <strong style={{ fontSize: "0.84rem" }}>
              Delivery Format ({formatMode === "webseries" ? "Episode Format" : "Film Format"})
            </strong>
            <span style={{ fontSize: "0.73rem", color: "#4b5563" }}>
              {deliveryFormat === "short"
                ? "📱 Vertical 9:16 (1080×1920) · ≤58s punchy pacing · Uploads directly as a YouTube Short (#Shorts)"
                : "🖥️ Widescreen 16:9 (4K Master) · Standard long-form YouTube video"}
            </span>
          </div>
          <div style={{ display: "inline-flex", gap: "0.35rem", background: "#fff", padding: "0.22rem", borderRadius: "999px", border: "1px solid rgba(0,0,0,0.12)" }}>
            <button
              type="button"
              onClick={() => {
                setDeliveryFormat("long");
                if (durationMinutes === 0.75 || durationMinutes === 0.96) setDurationMinutes(storyGenre === "comedy" ? 1.5 : 0);
              }}
              style={{
                padding: "0.3rem 0.85rem",
                borderRadius: "999px",
                border: "none",
                cursor: "pointer",
                fontWeight: 700,
                fontSize: "0.8rem",
                background: deliveryFormat === "long" ? "#111827" : "transparent",
                color: deliveryFormat === "long" ? "#fff" : "#374151",
              }}
            >
              🖥️ Long (16:9)
            </button>
            <button
              type="button"
              onClick={() => {
                setDeliveryFormat("short");
                if (durationMinutes === 0 || durationMinutes > 1) setDurationMinutes(0.75);
              }}
              style={{
                padding: "0.3rem 0.85rem",
                borderRadius: "999px",
                border: "none",
                cursor: "pointer",
                fontWeight: 700,
                fontSize: "0.8rem",
                background: deliveryFormat === "short" ? "#dc2626" : "transparent",
                color: deliveryFormat === "short" ? "#fff" : "#374151",
              }}
            >
              📱 Short (9:16 YouTube Shorts)
            </button>
          </div>
        </div>

        {/* Genre / Directorial Track selector (applies cleanly to BOTH Short Film and Web Series!) */}
        <div style={{ marginBottom: "0.85rem" }}>
          <strong style={{ display: "block", fontSize: "0.85rem", marginBottom: "0.4rem" }}>
            Genre &amp; Directorial Track
          </strong>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(165px, 1fr))", gap: "0.5rem" }}>
            {STORY_GENRES.map((g) => {
              const active = storyGenre === g.id;
              return (
                <button
                  key={g.id}
                  type="button"
                  onClick={() => {
                    setStoryGenre(g.id);
                    if (g.id === "comedy" && formatMode === "short_film" && durationMinutes === 0) {
                      setDurationMinutes(1.5);
                    }
                  }}
                  style={{
                    textAlign: "left",
                    padding: "0.55rem 0.7rem",
                    borderRadius: "10px",
                    border: active ? "2px solid #65a30d" : "1px solid rgba(0,0,0,0.12)",
                    background: active ? "rgba(101,163,13,0.09)" : "#fafafa",
                    cursor: "pointer",
                    display: "grid",
                    gap: "0.18rem",
                  }}
                >
                  <span style={{ fontWeight: 700, fontSize: "0.84rem" }}>
                    {g.icon} {g.label}
                  </span>
                  <span style={{ fontSize: "0.72rem", color: "#4b5563", lineHeight: 1.3 }}>{g.subtitle}</span>
                </button>
              );
            })}
          </div>
        </div>

        {formatMode === "webseries" && (
          <div style={{ display: "grid", gap: "0.65rem", marginBottom: "0.85rem", padding: "0.8rem", borderRadius: "10px", background: "rgba(99,102,241,0.06)", border: "1px solid rgba(99,102,241,0.18)" }}>
            <div style={{ display: "grid", gridTemplateColumns: "1fr 140px", gap: "0.75rem" }}>
              <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.85rem" }}>
                <strong>Select Web Series (or start a new series)</strong>
                <select
                  value={selectedSeriesKey}
                  onChange={(e) => {
                    const v = e.target.value;
                    setSelectedSeriesKey(v);
                    if (v === "__new__") {
                      setSeriesParentPlanId("");
                      setSeriesTitle("");
                      setEpisodeNumber(1);
                    } else {
                      const found = savedWebSeries.find((s) => s.series_title.toLowerCase() === v.toLowerCase());
                      if (found) {
                        setSeriesTitle(found.series_title);
                        setSeriesParentPlanId(found.latest_plan_id);
                        setEpisodeNumber(found.next_episode_number);
                        if (STORY_GENRES.some((g) => g.id === found.story_genre)) {
                          setStoryGenre(found.story_genre);
                        }
                        if (found.language) {
                          handleLanguageChange(found.language);
                        }
                        if (found.culture) {
                          setCulture(found.culture);
                        }
                      }
                    }
                  }}
                >
                  <option value="__new__">✨ + Start New Web Series</option>
                  {savedWebSeries.map((ws) => (
                    <option key={ws.latest_plan_id} value={ws.series_title}>
                      📺 {ws.series_title} · {ws.story_genre.toUpperCase()} · {ws.episode_count} ep (Next: Ep {ws.next_episode_number})
                      {ws.characters.length > 0 ? ` · Cast: ${ws.characters.slice(0, 4).join(", ")}` : ""}
                    </option>
                  ))}
                </select>
              </label>
              <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.85rem" }}>
                <strong>Episode #</strong>
                <input
                  type="number"
                  min={1}
                  max={99}
                  value={episodeNumber}
                  onChange={(e) => setEpisodeNumber(Math.max(1, Math.min(99, Number(e.target.value) || 1)))}
                />
              </label>
            </div>
            {selectedSeriesKey === "__new__" ? (
              <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.85rem", position: "relative" }}>
                <strong>New series name (auto-locks character names, genre &amp; portraits for future episodes)</strong>
                <input
                  value={seriesTitle}
                  onChange={(e) => setSeriesTitle(e.target.value)}
                  onFocus={() => setFocusedField("series")}
                  onBlur={() => setTimeout(() => setFocusedField(""), 150)}
                  placeholder="e.g., Nanna vs. Nenu (నాన్న vs నేను), Godavari Express, Apartment 4B..."
                />
                <RecentDropdown items={seriesHist} open={focusedField === "series"} onSelect={(v) => { setSeriesTitle(v); setFocusedField(""); }} />
              </label>
            ) : (
              activeSavedSeries && (
                <div style={{ fontSize: "0.8rem", color: "#3730a3", background: "rgba(99,102,241,0.1)", padding: "0.45rem 0.65rem", borderRadius: "8px" }}>
                  <strong>Continuity Locked:</strong> Continuing <em>{activeSavedSeries.series_title}</em> (Genre: <strong>{activeSavedSeries.story_genre}</strong> · Next: <strong>Ep {activeSavedSeries.next_episode_number}</strong>)
                  {activeSavedSeries.characters.length > 0 && (
                    <> · Locked Cast: <strong>{activeSavedSeries.characters.join(", ")}</strong> (portraits &amp; names auto-reused; you can freely add new guest characters!)</>
                  )}
                </div>
              )
            )}
          </div>
        )}

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "0.75rem" }}>
          <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.86rem" }}>
            <strong>Primary language</strong>
            <select value={language} onChange={(e) => handleLanguageChange(e.target.value)}>
              {LANGUAGES_WITH_CULTURES.map((l) => (
                <option key={l.code} value={l.code}>
                  {l.label}
                </option>
              ))}
            </select>
          </label>

          <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.86rem" }}>
            <strong>Culture / region</strong>
            <select value={culture} onChange={(e) => setCulture(e.target.value)}>
              {langObj.cultures.map((c) => (
                <option key={c} value={c}>
                  {c}
                </option>
              ))}
            </select>
          </label>

          <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.86rem", position: "relative" }}>
            <strong>Custom culture / city (optional)</strong>
            <input
              value={customCulture}
              onChange={(e) => setCustomCulture(e.target.value)}
              onFocus={() => setFocusedField("culture")}
              onBlur={() => setTimeout(() => setFocusedField(""), 150)}
              placeholder="e.g., Vijayawada, Warangal, Austin TX, Toronto..."
            />
            <RecentDropdown items={cultureHist} open={focusedField === "culture"} onSelect={(v) => { setCustomCulture(v); setFocusedField(""); }} />
          </label>
          <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.86rem" }}>
            <strong>Dialogue &amp; lip-sync engine</strong>
            <select
              value={dialogueAudioMode}
              onChange={(e) => setDialogueAudioMode(e.target.value as "native_omni" | "locked_tts_lipsync")}
            >
              <option value="native_omni">Native Omni 1.2 Flash Acting &amp; Lip-Sync ($0 extra · Default)</option>
              <option value="locked_tts_lipsync">Locked Character Voices (TTS + Lip-Sync · Web Series)</option>
            </select>
          </label>
        </div>

        {/* Dual-language companion edition */}
        <div
          style={{
            marginTop: "0.85rem",
            padding: "0.7rem 0.9rem",
            borderRadius: "10px",
            background: "rgba(101,163,13,0.08)",
            border: "1px solid rgba(101,163,13,0.28)",
            display: "flex",
            alignItems: "center",
            justifyContent: "space-between",
            flexWrap: "wrap",
            gap: "0.75rem",
          }}
        >
          <label style={{ display: "inline-flex", alignItems: "center", gap: "0.45rem", margin: 0, cursor: "pointer", fontSize: "0.86rem" }}>
            <input
              type="checkbox"
              checked={enableCompanion}
              onChange={(e) => setEnableCompanion(e.target.checked)}
              style={{ width: "auto", margin: 0 }}
            />
            <Globe size={15} />
            <strong>Also prepare companion language edition</strong>
            <span style={{ color: "#4b5563" }}>(compare &amp; publish either or both!)</span>
          </label>
          {enableCompanion && (
            <select
              value={companionLang}
              onChange={(e) => setCompanionLang(e.target.value)}
              style={{ width: "auto", minWidth: "210px", fontSize: "0.84rem" }}
            >
              {COMPANION_LANGUAGES.filter(([c]) => c !== language).map(([code, lbl]) => (
                <option key={code} value={code}>
                  {lbl}
                </option>
              ))}
            </select>
          )}
        </div>

        {/* Setting cards */}
        <div style={{ marginTop: "0.9rem" }}>
          <strong style={{ fontSize: "0.86rem", display: "block", marginBottom: "0.45rem" }}>Story setting / lifestyle</strong>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(170px, 1fr))", gap: "0.55rem" }}>
            {SETTINGS.map((s) => {
              const active = setting === s.id;
              return (
                <button
                  key={s.id}
                  type="button"
                  onClick={() => setSetting(s.id)}
                  style={{
                    textAlign: "left",
                    padding: "0.65rem 0.75rem",
                    borderRadius: "10px",
                    border: active ? "2px solid #65a30d" : "1px solid rgba(0,0,0,0.12)",
                    background: active ? "rgba(101,163,13,0.1)" : "#fff",
                    cursor: "pointer",
                    display: "grid",
                    gap: "0.2rem",
                  }}
                >
                  <strong style={{ fontSize: "0.86rem" }}>
                    {s.emoji} {s.title}
                  </strong>
                  <span style={{ fontSize: "0.74rem", color: "#4b5563", lineHeight: 1.3 }}>{s.subtitle}</span>
                </button>
              );
            })}
          </div>
        </div>
      </section>

      {/* 2. Optional Story Prompt, Cast Reuse & Runtime */}
      <section className="panel" style={{ padding: "1.1rem 1.25rem", borderRadius: "14px", background: "#fff", border: "1px solid rgba(0,0,0,0.08)" }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem", marginBottom: "0.7rem" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
            <Heart size={18} />
            <h2 style={{ margin: 0, fontSize: "1.05rem" }}>2. Story idea (optional), cast &amp; runtime</h2>
          </div>
          <span
            style={{
              fontSize: "0.76rem",
              fontWeight: 600,
              padding: "0.22rem 0.6rem",
              borderRadius: "999px",
              background: "rgba(236,72,153,0.1)",
              color: "#9d174d",
            }}
          >
            {(STORY_GENRES.find((g) => g.id === storyGenre) ?? STORY_GENRES[0]).dnaBadge}
          </span>
        </div>

        <div style={{ display: "grid", gap: "0.75rem" }}>
          <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.86rem", position: "relative" }}>
            <strong>Title (optional — leave blank for auto high-CTR title)</strong>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              onFocus={() => setFocusedField("title")}
              onBlur={() => setTimeout(() => setFocusedField(""), 150)}
              placeholder="Leave blank and our LLM director will craft an engaging title..."
            />
            <RecentDropdown items={titleHist} open={focusedField === "title"} onSelect={(v) => { setTitle(v); setFocusedField(""); }} />
          </label>

          <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.86rem", position: "relative" }}>
            <strong>Story theme, idea, or script (optional — leave blank for a 100% original cultural story)</strong>
            <textarea
              rows={4}
              maxLength={6000}
              value={storyPrompt}
              onChange={(e) => setStoryPrompt(e.target.value)}
              onFocus={() => setFocusedField("prompt")}
              onBlur={() => setTimeout(() => setFocusedField(""), 150)}
              placeholder="Optional: paste your theme, characters, or script (up to 6,000 chars). Or leave blank and let the LLM invent a fresh, funny, romantic, heartfelt story for your chosen culture!"
            />
            <RecentDropdown items={promptHist} open={focusedField === "prompt"} onSelect={(v) => { setStoryPrompt(v); setFocusedField(""); }} />
          </label>

          <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.86rem" }}>
            <strong>Scene-by-Scene Beats, Character Stakes &amp; Twist Notes (optional — strengthens YPP authorship; auto-rotates 15 plot formulas if blank)</strong>
            <textarea
              rows={3}
              maxLength={4000}
              value={sceneBeatsOutline}
              onChange={(e) => setSceneBeatsOutline(e.target.value)}
              placeholder="Optional: e.g. Scene 1: Ramesh hides the broken heirloom before his mother arrives. Scene 2: Neighbor accidentally exposes the glue. Scene 3: Twist — his mother already knew and swaps it with a funnier gift..."
            />
          </label>
        </div>

        {/* Cast Selection: New vs Reference Library */}
        <div style={{ marginTop: "0.95rem", padding: "0.8rem 0.95rem", borderRadius: "10px", background: "#f9fafb", border: "1px solid rgba(0,0,0,0.08)" }}>
          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem" }}>
            <strong style={{ fontSize: "0.86rem", display: "inline-flex", alignItems: "center", gap: "0.35rem" }}>
              <Users size={16} /> Cast &amp; Character Voices
            </strong>
            <div style={{ display: "inline-flex", gap: "0.4rem" }}>
              <button
                type="button"
                onClick={() => setCastMode("new")}
                style={{
                  padding: "0.28rem 0.65rem",
                  borderRadius: "999px",
                  border: castMode === "new" ? "2px solid #65a30d" : "1px solid rgba(0,0,0,0.16)",
                  background: castMode === "new" ? "rgba(101,163,13,0.12)" : "#fff",
                  fontWeight: 600,
                  fontSize: "0.8rem",
                  cursor: "pointer",
                }}
              >
                ✨ Create New Cast (Auto Lead + Supporting Voices)
              </button>
              <button
                type="button"
                onClick={() => setCastMode("reuse")}
                style={{
                  padding: "0.28rem 0.65rem",
                  borderRadius: "999px",
                  border: castMode === "reuse" ? "2px solid #65a30d" : "1px solid rgba(0,0,0,0.16)",
                  background: castMode === "reuse" ? "rgba(101,163,13,0.12)" : "#fff",
                  fontWeight: 600,
                  fontSize: "0.8rem",
                  cursor: "pointer",
                }}
              >
                🎭 Reuse Cast from Reference Library ({selectedRefIds.length} selected)
              </button>
            </div>
          </div>
          <p style={{ margin: "0.35rem 0 0", fontSize: "0.78rem", color: "#4b5563" }}>
            Lead &amp; Supporting characters automatically receive distinct gender-matched neural voices — and you can fine-tune every character&apos;s voice or swap portraits in <strong>Production studio</strong> right after the screenplay is drafted.
          </p>

          {castMode === "reuse" && (
            <div style={{ marginTop: "0.65rem", display: "grid", gridTemplateColumns: "repeat(auto-fill, minmax(110px, 1fr))", gap: "0.5rem", maxHeight: "220px", overflowY: "auto" }}>
              {(refsQuery.data?.items || []).length === 0 ? (
                <span style={{ fontSize: "0.8rem", color: "#6b7280", gridColumn: "1 / -1" }}>
                  No saved characters in Reference Library yet — switch to Create New Cast or save portraits in Reference Library first.
                </span>
              ) : (
                (refsQuery.data?.items || []).map((ref) => {
                  const picked = selectedRefIds.includes(ref.id);
                  return (
                    <button
                      key={ref.id}
                      type="button"
                      onClick={() => toggleRefId(ref.id)}
                      style={{
                        padding: "0.3rem",
                        borderRadius: "8px",
                        border: picked ? "2px solid #65a30d" : "1px solid rgba(0,0,0,0.14)",
                        background: picked ? "rgba(101,163,13,0.12)" : "#fff",
                        cursor: "pointer",
                        textAlign: "left",
                        display: "grid",
                        gap: "0.2rem",
                      }}
                    >
                      {ref.image_url && (
                        <img
                          src={ref.image_url}
                          alt={ref.title}
                          style={{ width: "100%", height: "72px", objectFit: "cover", borderRadius: "6px" }}
                        />
                      )}
                      <span style={{ fontSize: "0.72rem", fontWeight: 600, overflow: "hidden", textOverflow: "ellipsis", whiteSpace: "nowrap" }}>
                        {picked ? "✓ " : ""}{ref.title}
                      </span>
                    </button>
                  );
                })
              )}
            </div>
          )}
        </div>

        {/* Runtime selector */}
        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap", marginTop: "0.9rem" }}>
          <strong style={{ fontSize: "0.86rem", marginRight: "0.3rem" }}>
            {deliveryFormat === "short"
              ? "YouTube Short runtime (strictly ≤ 60s · 9:16):"
              : storyGenre === "comedy" && formatMode === "short_film"
                ? "Comedy skit runtime (1–2 min audience test):"
                : formatMode === "webseries"
                  ? "Episode runtime (max 25 min):"
                  : "Short film runtime (max 25 min):"}
          </strong>
          {(deliveryFormat === "short"
            ? [
                { m: 0.5, lbl: "30 sec (Snappy Short)" },
                { m: 0.75, lbl: "45 sec (Sweet Spot)" },
                { m: 0.96, lbl: "58 sec (Max Short)" },
                { m: 0, lbl: "Auto (45–56s)" },
              ]
            : storyGenre === "comedy"
              ? [
                  { m: 0.5, lbl: "30 sec (Quick Test)" },
                  { m: 1, lbl: "1 min (Punchy Skit)" },
                  { m: 1.5, lbl: "1.5 min (Sweet Spot)" },
                  { m: 2, lbl: "2 min (Full Skit)" },
                  { m: 5, lbl: "5 min (Extended)" },
                  { m: 0, lbl: "Auto (LLM Decides)" },
                ]
              : [
                  { m: 0, lbl: "Auto · LLM Decides (Smart Runtime · Default)" },
                  { m: 0.5, lbl: "30 sec (Ultra-Fast Test)" },
                  { m: 1, lbl: "1 min (Fast Test)" },
                  { m: 2, lbl: "2 min (Quick Short)" },
                  { m: 5, lbl: "5 min (Test)" },
                  { m: 12, lbl: "10–15 min" },
                  { m: 22, lbl: "20–25 min (Max)" },
                ]
          ).map(({ m, lbl }) => (
            <button
              key={m}
              type="button"
              onClick={() => setDurationMinutes(m)}
              style={{
                padding: "0.35rem 0.75rem",
                borderRadius: "999px",
                border: durationMinutes === m ? "2px solid #65a30d" : "1px solid rgba(0,0,0,0.16)",
                background: durationMinutes === m ? "rgba(101,163,13,0.12)" : "#fff",
                fontWeight: durationMinutes === m ? 700 : 500,
                cursor: "pointer",
                fontSize: "0.82rem",
              }}
            >
              {lbl}
            </button>
          ))}
        </div>

        <div style={{ marginTop: "1rem", display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "0.75rem" }}>
          <span style={{ fontSize: "0.8rem", color: "#4b5563" }}>
            <Sparkles size={13} style={{ verticalAlign: "-2px" }} /> Clean cinema cuts · WGM Studios Intro + Title Frame · Toggleable English YouTube CC · 1-click companion language edition.
          </span>
          <Button onClick={() => produce.mutate()} disabled={produce.isPending}>
            {produce.isPending ? (
              <>
                <Loader2 size={16} className="spin" /> Drafting screenplay...
              </>
            ) : (
              <>
                <Clapperboard size={16} /> Create {formatMode === "webseries" ? `Episode ${episodeNumber}` : `${(STORY_GENRES.find((g) => g.id === storyGenre) ?? STORY_GENRES[0]).label} Short Film`}{deliveryFormat === "short" ? " · YouTube Short (9:16)" : formatMode === "webseries" ? ` (${(STORY_GENRES.find((g) => g.id === storyGenre) ?? STORY_GENRES[0]).label})` : ""}
              </>
            )}
          </Button>
        </div>
      </section>
    </div>
  );
}
