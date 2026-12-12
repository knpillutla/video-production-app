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

export default function CreateShortFilm() {
  const nav = useNavigate();
  const [formatMode, setFormatMode] = useState<"short_film" | "comedy_skit" | "webseries">("short_film");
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

      const isComedySkit = formatMode === "comedy_skit";
      const effectiveCulture = (customCulture.trim() || culture).trim();
      const isAutoDur = durationMinutes === 0;
      const targetSec = isAutoDur ? (isComedySkit ? 90 : 600) : Math.round(durationMinutes * 60);
      const computedShots = isAutoDur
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
        isComedySkit
          ? "THEATRICAL FEATURE-FILM COMEDY SKIT DNA (1–2 MIN — MANDATORY PURE COMEDY, ZERO ROMANCE): Craft a genuinely laugh-out-loud, commercial-movie-caliber comedy sequence channeling the sharpest big-screen comedy writing native to this language & culture! Drop straight into a bold absurd premise, ego clash, or escalating misunderstanding in the FIRST 3 SECONDS. Pack EVERY SINGLE SHOT with razor-sharp punch dialogues, witty satirical analogies, local wordplay, biting deadpan comebacks, expressive comic timing/double-takes, and Rule-of-Three escalation — ending in a devastating mic-drop twist punchline that makes viewers burst out laughing! STRICTLY NO love-confession speculation, cute café-date romance, or sentimental life-lesson filler unless the user explicitly asked for romance."
          : "FEEL-GOOD SHORT FILM / WEBSERIES DNA (MANDATORY): Craft an unforgettable, genuinely engaging screenplay blending warm comedy & natural laughter, sweet romance/chemistry, playful fun, heartfelt emotion, a deeply satisfying happy ending, and a thoughtful life message that stays with the viewer.",
        `CULTURAL & REGIONAL AUTHENTICITY: Ground all dialogue idioms, humor, family dynamics, names, locations, wardrobe, and everyday details organically in ${effectiveCulture} (${langObj.label}) with a ${settingObj.title} setting (${settingObj.subtitle}).`,
        "CAST & VOICE SEPARATION: Clearly identify `billing='lead'` protagonists (1-2 leads) vs `billing='supporting'` characters (friends, family, elders, comic relief) with distinct personalities and spoken `dialogue_line` + `dialogue_speaker` beats.",
        isComedySkit
          ? "EXPRESSIVE COMEDY CHARACTER-ACTOR CASTING & HILARIOUS FACIAL EXPRESSIONS: Do NOT cast generic identical fashion-model leads with polite smiles! Cast memorable, instantly funny theatrical character-actor archetypes (distinct quirky silhouettes, expressive faces, varied ages/builds/grooming — e.g. a puffed-up overconfident bluffer, a wide-eyed perpetually flustered sidekick, a razor-sharp deadpan realist, or a hilariously dramatic elder/boss) photographed in crisp bright cinema lighting with UNMISTAKABLE big-screen comic facial expressions (jaw-drop shock, smug overconfidence, dramatic side-eye, frantic panic grin, raised-eyebrow disbelief, comedic double-takes) in EVERY shot!"
          : "PHOTOGENIC CINEMA-LEAD CASTING & WARM BOKEH LIGHTING: Cast naturally handsome, beautiful, charismatic, photogenic cinema leads (warm expressive eyes, genuine candid smiles, sharp grooming, tasteful stylish modern/traditional/village wardrobe matching their culture) photographed with flattering soft warm key lighting, natural skin pores, and creamy shallow-DOF background bokeh (zero plastic AI sheen or harsh unflattering shadows).",
        "SCREENPLAY DISCIPLINE: Zero filler shots! Every scene must advance the story or comedy/emotion, using natural 1x real-time human movement and multi-angle coverage.",
        formatMode === "webseries"
          ? `WEBSERIES EPISODE FORMAT: ${seriesTitle.trim() ? `Series "${seriesTitle.trim()}"` : "Original Web Series"}, Episode ${episodeNumber}. Deliver a complete, joyful episode arc with recurring cast chemistry and a warm hook for the next episode.`
          : isComedySkit
            ? "1–2 MIN COMEDY SKIT FORMAT: Keep the entire skit tight, punchy, and between 60–120 seconds (setup in first 10s, escalating comedy beats in the middle, hilarious punchline payoff in the final 10s)."
            : "SINGLE SHORT FILM FORMAT: Deliver a complete, emotionally fulfilling 3-act short film with a memorable happy ending.",
      ];
      if (isAutoDur) {
        sfInstructions.push(
          isComedySkit
            ? "AUTONOMOUS SKIT RUNTIME: Set `recommended_duration_seconds` between 60 and 120 seconds (1–2 min) for tight viral comedy pacing."
            : "AUTONOMOUS SCREENPLAY RUNTIME (LLM DECIDES): Do NOT pad or rush — determine the exact natural runtime (between 3 and 25 minutes / 180–1500s) in `recommended_duration_seconds` based on your screenplay's scenes and Gemini Omni 1.2 Flash's natural 3s–15s real-time shot durations.",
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
          : isComedySkit
            ? `Create a 100% original, laugh-out-loud theatrical-movie-level ${settingObj.title.toLowerCase()} ${langObj.label} (${effectiveCulture}) comedy skit packed with razor-sharp punch dialogues, witty satirical wordplay, ego-clash / escalating misunderstanding, deadpan comebacks, snappy 5–8s comic timing, and a hilarious mic-drop twist payoff (pure comedy — NOT a romance or sentimental drama).`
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
              : formatMode === "comedy_skit"
                ? "movie_comedy_skit"
                : "movie_short_film",
          video_type: "motion_cinematic",
          title: title.trim(),
          language,
          culture: effectiveCulture,
          country: effectiveCulture,
          theme: isComedySkit ? "friendship" : "romance",
          world: settingObj.world,
          genre: isComedySkit ? "Upbeat Playful Comedy Skit Score" : "Cinematic Feel-Good Comedy Drama Score",
          mood: isComedySkit ? "energetic" : "romantic",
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
                if (durationMinutes === 1.5 || durationMinutes === 2) setDurationMinutes(0);
              }}
              style={{
                padding: "0.35rem 0.85rem",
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
                setFormatMode("comedy_skit");
                setDurationMinutes(1.5);
              }}
              style={{
                padding: "0.35rem 0.85rem",
                borderRadius: "999px",
                border: "none",
                cursor: "pointer",
                fontWeight: 700,
                fontSize: "0.82rem",
                background: formatMode === "comedy_skit" ? "#111827" : "transparent",
                color: formatMode === "comedy_skit" ? "#fff" : "#374151",
              }}
            >
              😂 Comedy Skit (1–2 min)
            </button>
            <button
              type="button"
              onClick={() => {
                setFormatMode("webseries");
                if (durationMinutes === 1.5 || durationMinutes === 2) setDurationMinutes(0);
              }}
              style={{
                padding: "0.35rem 0.85rem",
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

        {formatMode === "webseries" && (
          <div style={{ display: "grid", gridTemplateColumns: "1fr 140px", gap: "0.75rem", marginBottom: "0.85rem", padding: "0.75rem", borderRadius: "10px", background: "rgba(99,102,241,0.06)", border: "1px solid rgba(99,102,241,0.18)" }}>
            <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.85rem", position: "relative" }}>
              <strong>Series name (optional)</strong>
              <input
                value={seriesTitle}
                onChange={(e) => setSeriesTitle(e.target.value)}
                onFocus={() => setFocusedField("series")}
                onBlur={() => setTimeout(() => setFocusedField(""), 150)}
                placeholder="e.g., Godavari Express, Apartment 4B, Maple Street..."
              />
              <RecentDropdown items={seriesHist} open={focusedField === "series"} onSelect={(v) => { setSeriesTitle(v); setFocusedField(""); }} />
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
            {formatMode === "comedy_skit"
              ? "😂 Built-in DNA: Movie-Level Comedy · Punch Dialogues · Witty Wordplay · Deadpan Timing · Twist Payoff"
              : "✨ Built-in DNA: Comedy · Romance · Fun · Emotion · Happy Ending · Thoughtful Message"}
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
            {formatMode === "comedy_skit"
              ? "Comedy skit runtime (1–2 min audience test):"
              : formatMode === "webseries"
                ? "Episode runtime (max 25 min):"
                : "Short film runtime (max 25 min):"}
          </strong>
          {(formatMode === "comedy_skit"
            ? [
                { m: 0.5, lbl: "30 sec (Quick Test)" },
                { m: 1, lbl: "1 min (Punchy Skit)" },
                { m: 1.5, lbl: "1.5 min (Sweet Spot · Default)" },
                { m: 2, lbl: "2 min (Full Skit)" },
                { m: 0, lbl: "Auto (1–2 min · LLM Decides)" },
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
                <Clapperboard size={16} /> Create {formatMode === "comedy_skit" ? "Comedy Skit" : formatMode === "webseries" ? `Episode ${episodeNumber}` : "Short Film"}
              </>
            )}
          </Button>
        </div>
      </section>
    </div>
  );
}
