import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Clapperboard, Compass, Globe, Sparkles } from "lucide-react";
import { api } from "../api";
import { Button, ErrorNotice } from "../components/ui";

type DocType = {
  id:
    | "doc_historical_wonders"
    | "doc_science_tech"
    | "doc_nature_earth"
    | "doc_top_10"
    | "spiritual_places_by_country"
    | "doc_country_region"
    | "doc_biography_history"
    | "doc_cities_culture_art";
  title: string;
  subtitle: string;
  example: string;
  defaultWorld: "realistic" | "mythological";
};

const DOC_TYPES: DocType[] = [
  {
    id: "doc_historical_wonders",
    title: "Ancient Wonders & Lost Civilizations",
    subtitle: "Monumental engineering, archaeology & unsolved ancient feats",
    example: "e.g. How 400,000 tons of solid basalt were carved top-down at Kailasa Temple",
    defaultWorld: "realistic",
  },
  {
    id: "doc_science_tech",
    title: "Science, Space & Mega-Engineering",
    subtitle: "Cosmic discoveries, physics, impossible bridges & future tech",
    example: "e.g. How the James Webb Telescope sees 13.5 billion years back in time",
    defaultWorld: "realistic",
  },
  {
    id: "doc_nature_earth",
    title: "Nature, Earth & Wildlife",
    subtitle: "BBC Planet Earth scale — oceans, monsoons, migrations & ecosystems",
    example: "e.g. How the Himalayan mountain wall controls Asia's monsoon climate",
    defaultWorld: "realistic",
  },
  {
    id: "doc_top_10",
    title: "Top 10 Countdown (#10 → #1)",
    subtitle: "High-retention countdown building wonder from #10 to #1",
    example: "e.g. Top 10 impossible ancient stone structures engineers still study",
    defaultWorld: "realistic",
  },
  {
    id: "spiritual_places_by_country",
    title: "Sacred Places & Faith Heritage",
    subtitle: "Timeless temples, shrines, pilgrimages & sacred architecture",
    example: "e.g. Architecture & living history of Brihadeeswarar Temple, Thanjavur",
    defaultWorld: "realistic",
  },
  {
    id: "doc_country_region",
    title: "Countries, Cities & Travel",
    subtitle: "Geography, daily life, hidden history & cultural identity of a region",
    example: "e.g. Kyoto's 1,000-year-old wooden joinery temples that survive earthquakes",
    defaultWorld: "realistic",
  },
  {
    id: "doc_biography_history",
    title: "Untold Biographies & Turning Points",
    subtitle: "Extraordinary minds, historical figures & pivotal moments",
    example: "e.g. Srinivasa Ramanujan — the self-taught genius who reshaped mathematics",
    defaultWorld: "realistic",
  },
  {
    id: "doc_cities_culture_art",
    title: "Culture, Art & Craft Heritage",
    subtitle: "Ancient music, culinary traditions, architecture & master crafts",
    example: "e.g. The 3,000-year science and emotion behind Indian classical ragas",
    defaultWorld: "realistic",
  },
];

const DOC_LANGUAGES: Array<[string, string]> = [
  ["en", "English (International · Highest RPM)"],
  ["hi", "Hindi (हिन्दी)"],
  ["te", "Telugu (తెలుగు)"],
  ["ta", "Tamil (தமிழ்)"],
  ["kn", "Kannada (ಕನ್ನಡ)"],
  ["ml", "Malayalam (മലയാളം)"],
  ["es", "Spanish (Español)"],
  ["fr", "French (Français)"],
  ["de", "German (Deutsch)"],
  ["pt", "Portuguese (Português)"],
  ["ja", "Japanese (日本語)"],
  ["ko", "Korean (한국어)"],
  ["ar", "Arabic (العربية)"],
];

type DiscoveryBrief = {
  topic_title: string;
  opening_hook: string;
  untold_detail: string;
  storytelling_device: string;
  cliches_to_avoid: string[];
  core_moral_or_takeaway: string;
  why_viewers_will_watch: string;
};

type PlanResponse = {
  id: string;
  song_id?: string | null;
  status: string;
};

function readHistory(key: string): string[] {
  try {
    const raw = window.localStorage.getItem(key);
    const parsed = raw ? JSON.parse(raw) : [];
    return Array.isArray(parsed) ? parsed.filter((x): x is string => typeof x === "string" && x.trim().length > 0).slice(0, 4) : [];
  } catch {
    return [];
  }
}

function pushHistory(key: string, val: string): string[] {
  const clean = val.trim();
  if (!clean) return readHistory(key);
  const next = [clean, ...readHistory(key).filter((x) => x !== clean)].slice(0, 4);
  try {
    window.localStorage.setItem(key, JSON.stringify(next));
  } catch {
    // ignore storage quota errors
  }
  return next;
}

function RecentDropdown({
  items,
  visible,
  onSelect,
}: {
  items: string[];
  visible: boolean;
  onSelect: (val: string) => void;
}) {
  if (!visible || items.length === 0) return null;
  return (
    <div
      style={{
        position: "absolute",
        top: "100%",
        left: 0,
        right: 0,
        zIndex: 30,
        marginTop: "0.2rem",
        background: "#fff",
        border: "1px solid rgba(0,0,0,0.16)",
        borderRadius: "8px",
        boxShadow: "0 8px 20px rgba(0,0,0,0.12)",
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

export default function CreateDocumentary() {
  const nav = useNavigate();
  const [docType, setDocType] = useState<DocType["id"]>("doc_historical_wonders");
  const [locationArea, setLocationArea] = useState("");
  const [title, setTitle] = useState("");
  const [topicPrompt, setTopicPrompt] = useState("");
  const [referenceSources, setReferenceSources] = useState("");
  const [language, setLanguage] = useState("en");
  const [audioMode, setAudioMode] = useState<"tts_builtin_bgm" | "suno_bgm_tts" | "suno_pure_bgm">("tts_builtin_bgm");
  const [voiceGender, setVoiceGender] = useState<"male" | "female">("male");
  const [durationMinutes, setDurationMinutes] = useState<number>(9);
  const [visualVariety, setVisualVariety] = useState<"rich" | "medium">("rich");
  const [imageStyle, setImageStyle] = useState<"realistic_grandeur" | "mythological_vfx" | "realistic">("realistic_grandeur");
  const [includeFactCallouts, setIncludeFactCallouts] = useState(true);
  const [includeLocationCards, setIncludeLocationCards] = useState(true);
  const [includeSourcesNote, setIncludeSourcesNote] = useState(true);
  const [discoveryBrief, setDiscoveryBrief] = useState<DiscoveryBrief | null>(null);
  const [discoverBusy, setDiscoverBusy] = useState(false);
  const [discoverErr, setDiscoverErr] = useState<string | null>(null);
  const [locHist, setLocHist] = useState<string[]>(() => readHistory("studio_doc_hist_location"));
  const [titleHist, setTitleHist] = useState<string[]>(() => readHistory("studio_doc_hist_title"));
  const [promptHist, setPromptHist] = useState<string[]>(() => readHistory("studio_doc_hist_prompt"));
  const [focusedField, setFocusedField] = useState<"" | "location" | "title" | "prompt">("");

  const saveAllFieldHistory = () => {
    setLocHist(pushHistory("studio_doc_hist_location", locationArea));
    setTitleHist(pushHistory("studio_doc_hist_title", title));
    setPromptHist(pushHistory("studio_doc_hist_prompt", topicPrompt));
  };

  const selectedDoc = DOC_TYPES.find((d) => d.id === docType) || DOC_TYPES[0];

  const runDiscovery = async () => {
    saveAllFieldHistory();
    setDiscoverBusy(true);
    setDiscoverErr(null);
    try {
      const res = await api<DiscoveryBrief>("/creative-plans/discover", {
        method: "POST",
        body: JSON.stringify({
          format_category: "documentary",
          production_format: docType,
          custom_theme: topicPrompt.trim() || `${selectedDoc.title}${locationArea.trim() ? ` in ${locationArea.trim()}` : ""}`,
          country: locationArea.trim(),
          language,
          deity_name: "",
        }),
      });
      setDiscoveryBrief(res);
    } catch (e) {
      setDiscoverErr((e as Error).message || "Discovery failed");
    } finally {
      setDiscoverBusy(false);
    }
  };

  const produce = useMutation({
    mutationFn: async () => {
      saveAllFieldHistory();
      const targetSec = durationMinutes * 60;
      const computedShots =
        durationMinutes === 1
          ? visualVariety === "rich"
            ? 10
            : 7
          : durationMinutes === 3
            ? visualVariety === "rich"
              ? 18
              : 12
            : durationMinutes === 5
              ? visualVariety === "rich"
                ? 24
                : 16
              : visualVariety === "rich"
                ? 36
                : 24;
      const docInstructionsParts: string[] = [
        "DOCUMENTARY JOURNALISM STANDARD (YPP-SAFE ORIGINAL VALUE): Structure around Geography -> Why & How Mechanics -> Untold Human Story -> Modern Significance. Zero generic Wikipedia intros.",
      ];
      if (includeLocationCards) {
        docInstructionsParts.push(
          "Include crisp NatGeo-style Location · Region/Country · Era anchors in chapter_label for every chapter.",
        );
      }
      if (includeFactCallouts) {
        docInstructionsParts.push(
          "Include 1 concise, verifiable educational measurement, date, or historical/scientific stat in fact_callout for every chapter.",
        );
      }
      if (includeSourcesNote) {
        docInstructionsParts.push(
          "Reference authentic historical periods, real geographical names, and verifiable architectural/scientific facts suitable for educational citation.",
        );
      }
      if (durationMinutes === 9) {
        docInstructionsParts.push(
          "AUTONOMOUS RUNTIME GUIDANCE: Choose the natural optimal documentary runtime between 8 and 13 minutes (480–780s) in recommended_duration_seconds based on topic depth — zero filler, zero rushing.",
        );
      }
      const composedTheme = [
        locationArea.trim() ? `TARGET LOCATION / AREA TO EXPLORE: ${locationArea.trim()}.` : "",
        topicPrompt.trim(),
      ]
        .filter(Boolean)
        .join("\n\n");

      const created = await api<PlanResponse>("/creative-plans", {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          format_category: "documentary",
          production_format: docType,
          video_type: "motion_cinematic",
          title: title.trim(),
          language,
          theme: "nature",
          world: selectedDoc.defaultWorld,
          genre: "Cinematic Documentary Film Score",
          mood: "soulful",
          country: locationArea.trim(),
          documentary_focus: selectedDoc.title,
          custom_theme: composedTheme,
          prompt_enhance_mode: topicPrompt.trim().length > 200 ? "manual" : "auto",
          discovery_brief: discoveryBrief || undefined,
          spiritual_image_engine: "gemini",
          spiritual_visual_mode: "multi_scene",
          storytelling_audio_mode: audioMode,
          storytelling_voice_gender: voiceGender,
          enable_lip_sync: false,
          duration_mode: durationMinutes === 9 ? "auto" : "manual",
          target_duration_seconds: targetSec,
          image_count: computedShots,
          image_style: imageStyle,
          visual_grandeur: "epic",
          resolution: "4k",
          additional_instructions: docInstructionsParts.join(" "),
          reference_sources: referenceSources.trim(),
        }),
      });
      if (created.status === "proposed") {
        await api(`/creative-plans/${created.id}/approve`, {
          method: "POST",
          body: JSON.stringify({
            acknowledge_paid_operation: true,
            acknowledge_external_transfer: true,
          }),
        }).catch(() => {});
      }
      return created;
    },
    onSuccess: (plan) => {
      if (plan.song_id) {
        nav(`/song-workflow?song=${plan.song_id}&step=song`);
      } else {
        nav("/song-workflow");
      }
    },
  });

  return (
    <div style={{ display: "grid", gap: "1.1rem", maxWidth: "1080px" }}>
      <div>
        <div className="eyebrow">4K EDUCATIONAL &amp; LOCATION STUDIO</div>
        <h1 style={{ margin: "0.2rem 0 0.35rem" }}>Create documentary</h1>
        <p style={{ margin: 0, opacity: 0.78, maxWidth: "780px" }}>
          Dedicated documentary workflow built for YouTube monetization — original non-repeating topics, NatGeo
          location &amp; era cards, educational fact callouts, expressive multilingual narration, and 4K cached assembly.
          Clicking <strong>Produce documentary</strong> opens the same step-by-step workflow tracker.
        </p>
      </div>

      {/* 1. Documentary Type */}
      <section className="panel" style={{ padding: "1.1rem 1.25rem", borderRadius: "14px", background: "#fff", border: "1px solid rgba(0,0,0,0.08)" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", marginBottom: "0.7rem" }}>
          <Clapperboard size={18} />
          <h2 style={{ margin: 0, fontSize: "1.05rem" }}>1. Choose documentary type</h2>
        </div>
        <div
          style={{
            display: "grid",
            gridTemplateColumns: "repeat(auto-fill, minmax(230px, 1fr))",
            gap: "0.6rem",
          }}
        >
          {DOC_TYPES.map((dt) => {
            const active = dt.id === docType;
            return (
              <button
                key={dt.id}
                type="button"
                onClick={() => {
                  setDocType(dt.id);
                  setDiscoveryBrief(null);
                }}
                style={{
                  textAlign: "left",
                  padding: "0.75rem 0.85rem",
                  borderRadius: "10px",
                  border: active ? "2px solid #65a30d" : "1px solid rgba(0,0,0,0.12)",
                  background: active ? "rgba(101, 163, 13, 0.08)" : "#fff",
                  cursor: "pointer",
                  display: "flex",
                  flexDirection: "column",
                  gap: "0.25rem",
                }}
              >
                <strong style={{ fontSize: "0.9rem", color: "#111827" }}>{dt.title}</strong>
                <span style={{ fontSize: "0.76rem", color: "#4b5563", lineHeight: 1.35 }}>{dt.subtitle}</span>
              </button>
            );
          })}
        </div>
      </section>

      {/* 2. Location, Topic & Original Angle */}
      <section className="panel" style={{ padding: "1.1rem 1.25rem", borderRadius: "14px", background: "#fff", border: "1px solid rgba(0,0,0,0.08)" }}>
        <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", flexWrap: "wrap", gap: "0.5rem", marginBottom: "0.7rem" }}>
          <div style={{ display: "flex", alignItems: "center", gap: "0.5rem" }}>
            <Globe size={18} />
            <h2 style={{ margin: 0, fontSize: "1.05rem" }}>2. Location, topic &amp; original angle</h2>
          </div>
          <Button variant="outline" type="button" disabled={discoverBusy} onClick={runDiscovery}>
            <Compass size={14} />
            {discoverBusy ? "Researching untold angle..." : "Research & suggest untold angle"}
          </Button>
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "0.75rem" }}>
          <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem", position: "relative" }}>
            <span>
              <strong>Country, city, or area to explore</strong>{" "}
              <small style={{ opacity: 0.65 }}>(optional — leave blank for non-repeating auto-pick)</small>
            </span>
            <input
              value={locationArea}
              onChange={(e) => setLocationArea(e.target.value)}
              onFocus={() => setFocusedField("location")}
              onBlur={() => setTimeout(() => setFocusedField((f) => (f === "location" ? "" : f)), 120)}
              maxLength={120}
              placeholder="e.g. Ellora Caves, India · Kyoto, Japan · Petra, Jordan · Iceland"
            />
            <RecentDropdown
              items={locHist}
              visible={focusedField === "location"}
              onSelect={(v) => {
                setLocationArea(v);
                setFocusedField("");
              }}
            />
          </label>

          <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem", position: "relative" }}>
            <span>
              <strong>Documentary title</strong> <small style={{ opacity: 0.65 }}>(optional — auto-generated if blank)</small>
            </span>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              onFocus={() => setFocusedField("title")}
              onBlur={() => setTimeout(() => setFocusedField((f) => (f === "title" ? "" : f)), 120)}
              maxLength={160}
              placeholder="Leave blank for an engaging documentary title"
            />
            <RecentDropdown
              items={titleHist}
              visible={focusedField === "title"}
              onSelect={(v) => {
                setTitle(v);
                setFocusedField("");
              }}
            />
          </label>
        </div>

        <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem", marginTop: "0.75rem", position: "relative" }}>
          <span>
            <strong>Topic, thesis, or custom prompt</strong>{" "}
            <small style={{ opacity: 0.65 }}>(optional · up to 6,000 chars — or leave blank to auto-discover)</small>
          </span>
          <textarea
            rows={4}
            value={topicPrompt}
            onChange={(e) => setTopicPrompt(e.target.value)}
            onFocus={() => setFocusedField("prompt")}
            onBlur={() => setTimeout(() => setFocusedField((f) => (f === "prompt" ? "" : f)), 120)}
            maxLength={6000}
            placeholder={selectedDoc.example}
          />
          <RecentDropdown
            items={promptHist}
            visible={focusedField === "prompt"}
            onSelect={(v) => {
              setTopicPrompt(v);
              setFocusedField("");
            }}
          />
        </label>

        {discoverErr && <div style={{ color: "#b91c1c", fontSize: "0.82rem", marginTop: "0.5rem" }}>{discoverErr}</div>}

        {discoveryBrief && (
          <div
            style={{
              marginTop: "0.75rem",
              padding: "0.75rem 0.9rem",
              borderRadius: "10px",
              background: "rgba(101, 163, 13, 0.07)",
              border: "1px solid rgba(101, 163, 13, 0.25)",
              fontSize: "0.83rem",
              display: "grid",
              gap: "0.35rem",
            }}
          >
            <div style={{ fontWeight: 700, color: "#365314" }}>
              Discovered Original Angle: {discoveryBrief.topic_title}
            </div>
            <div>
              <strong>Opening Hook:</strong> {discoveryBrief.opening_hook}
            </div>
            <div>
              <strong>Untold Detail:</strong> {discoveryBrief.untold_detail}
            </div>
            <div>
              <strong>Storytelling Style:</strong> {discoveryBrief.storytelling_device}
            </div>
            <div>
              <strong>Key Takeaway:</strong> {discoveryBrief.core_moral_or_takeaway}
            </div>
          </div>
        )}

        <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem", marginTop: "0.75rem" }}>
          <span>
            <strong>Primary sources / historical notes</strong>{" "}
            <span style={{ fontWeight: 400, opacity: 0.72 }}>
              (optional — auto-researched via primary archival/UNESCO/academic search + 15-format narrative rotation if left blank; strictly NO Wikipedia)
            </span>
          </span>
          <textarea
            rows={2}
            value={referenceSources}
            onChange={(e) => setReferenceSources(e.target.value)}
            placeholder="Paste specific archival facts, dates, inscriptions, book excerpts, or local history notes to anchor this episode..."
            style={{ width: "100%", fontFamily: "inherit", fontSize: "0.85rem", padding: "0.5rem 0.65rem", borderRadius: 8, border: "1px solid rgba(0,0,0,0.16)" }}
          />
        </label>
      </section>

      {/* 3. Narration, Language & Runtime */}
      <section className="panel" style={{ padding: "1.1rem 1.25rem", borderRadius: "14px", background: "#fff", border: "1px solid rgba(0,0,0,0.08)" }}>
        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", marginBottom: "0.7rem" }}>
          <Sparkles size={18} />
          <h2 style={{ margin: 0, fontSize: "1.05rem" }}>3. Narration, language, runtime &amp; YPP overlays</h2>
        </div>

        <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))", gap: "0.75rem" }}>
          <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
            <strong>Narration language</strong>
            <select value={language} onChange={(e) => setLanguage(e.target.value)}>
              {DOC_LANGUAGES.map(([code, label]) => (
                <option key={code} value={code}>
                  {label}
                </option>
              ))}
            </select>
          </label>

          <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
            <strong>Audio &amp; narration mode</strong>
            <select
              value={audioMode}
              onChange={(e) => setAudioMode(e.target.value as "tts_builtin_bgm" | "suno_bgm_tts" | "suno_pure_bgm")}
            >
              <option value="tts_builtin_bgm">Expressive Neural Narrator + Built-in BGM (Fastest)</option>
              <option value="suno_bgm_tts">Expressive Neural Narrator + Custom Instrumental Score</option>
              <option value="suno_pure_bgm">Pure Instrumental Visual Essay (No Narration)</option>
            </select>
          </label>

          <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
            <strong>Narrator voice</strong>
            <select
              value={voiceGender}
              onChange={(e) => setVoiceGender(e.target.value as "male" | "female")}
              disabled={audioMode === "suno_pure_bgm"}
            >
              <option value="male">Male · Deep Documentary Voice</option>
              <option value="female">Female · Warm Documentary Voice</option>
            </select>
          </label>

          <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
            <strong>Visual cinema look</strong>
            <select
              value={imageStyle}
              onChange={(e) => setImageStyle(e.target.value as "realistic_grandeur" | "mythological_vfx" | "realistic")}
            >
              <option value="realistic_grandeur">70mm IMAX Realistic Grandeur (Default)</option>
              <option value="mythological_vfx">Historical / Mythological VFX</option>
              <option value="realistic">Natural Documentary Photorealism</option>
            </select>
          </label>

          <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem", gridColumn: "1 / -1" }}>
            <strong>Visual variety (unique 4K scenes &amp; avg cost)</strong>
            <select
              value={visualVariety}
              onChange={(e) => setVisualVariety(e.target.value as "rich" | "medium")}
            >
              <option value="rich">
                Rich Visual Variety · 36 scenes (Default) — Avg ~$10–$16 total ($3.60–$5 imgs + $5.85–$11.70 video)
              </option>
              <option value="medium">
                Medium Visual Variety · 24 scenes — Avg ~$6–$11 total ($2.40–$3.30 imgs + $3.90–$7.80 video)
              </option>
            </select>
          </label>
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "0.5rem", flexWrap: "wrap", marginTop: "0.85rem" }}>
          <strong style={{ fontSize: "0.86rem", marginRight: "0.3rem" }}>Target runtime:</strong>
          {[
            { m: 1, lbl: "1 min (Fast Test)" },
            { m: 3, lbl: "3 min" },
            { m: 5, lbl: "5 min" },
            { m: 9, lbl: "Auto · 8–13 min (LLM Decides · Sweet Spot)" },
            { m: 12, lbl: "12 min" },
          ].map(({ m, lbl }) => (
            <button
              key={m}
              type="button"
              onClick={() => setDurationMinutes(m)}
              style={{
                padding: "0.35rem 0.75rem",
                borderRadius: "999px",
                border: durationMinutes === m ? "2px solid #65a30d" : "1px solid rgba(0,0,0,0.16)",
                background: durationMinutes === m ? "rgba(101, 163, 13, 0.12)" : "#fff",
                fontWeight: durationMinutes === m ? 700 : 500,
                cursor: "pointer",
                fontSize: "0.82rem",
              }}
            >
              {lbl}
            </button>
          ))}
        </div>

        <div style={{ display: "flex", alignItems: "center", gap: "1rem", flexWrap: "wrap", marginTop: "0.85rem", fontSize: "0.83rem" }}>
          <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={includeLocationCards}
              onChange={(e) => setIncludeLocationCards(e.target.checked)}
              style={{ width: "auto", margin: 0 }}
            />
            NatGeo Location &amp; Era Lower-Thirds
          </label>
          <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={includeFactCallouts}
              onChange={(e) => setIncludeFactCallouts(e.target.checked)}
              style={{ width: "auto", margin: 0 }}
            />
            Educational Fact / Stat Callout Cards
          </label>
          <label style={{ display: "inline-flex", alignItems: "center", gap: "0.35rem", cursor: "pointer" }}>
            <input
              type="checkbox"
              checked={includeSourcesNote}
              onChange={(e) => setIncludeSourcesNote(e.target.checked)}
              style={{ width: "auto", margin: 0 }}
            />
            Verified Historical &amp; Geographic Depth
          </label>
        </div>

        <p style={{ margin: "0.75rem 0 0", fontSize: "0.78rem", opacity: 0.7 }}>
          Uses Nano Banana Pro (+ Image QA), Gemini Omni 1.2 Flash + $0 3D Drone (+ Clip QA), Strict Forward-Only
          Non-Repeating Timeline, and 4K Cached Assembly. You can also upload your own human voiceover MP3/WAV on the
          workflow screen anytime.
        </p>

        {produce.error && <ErrorNotice error={produce.error} />}

        <div style={{ marginTop: "0.95rem", display: "flex", justifyContent: "flex-end" }}>
          <Button
            type="button"
            disabled={produce.isPending}
            onClick={() => produce.mutate()}
          >
            <Clapperboard size={15} />
            {produce.isPending ? "Creating documentary..." : "Produce documentary"}
          </Button>
        </div>
      </section>
    </div>
  );
}
