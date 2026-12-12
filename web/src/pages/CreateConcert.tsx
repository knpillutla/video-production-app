import { useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Music, Sparkles, Users } from "lucide-react";
import { api } from "../api";
import { Button, ErrorNotice, PageHeading } from "../components/ui";

type PlanResponse = {
  id: string;
  song_id?: string | null;
  status: string;
};

type PerformerRow = {
  id: string;
  name: string;
  performer_type: string;
  culture?: string;
  languages?: string[];
};

const LANGUAGES = [
  { code: "te", label: "Telugu", defaultCulture: "Andhra Pradesh / Telangana" },
  { code: "hi", label: "Hindi", defaultCulture: "Mumbai / North India" },
  { code: "ta", label: "Tamil", defaultCulture: "Chennai / Tamil Nadu" },
  { code: "pa", label: "Punjabi", defaultCulture: "Punjab" },
  { code: "kn", label: "Kannada", defaultCulture: "Bengaluru / Karnataka" },
  { code: "ml", label: "Malayalam", defaultCulture: "Kerala" },
  { code: "en", label: "English", defaultCulture: "USA / Global" },
  { code: "es", label: "Spanish", defaultCulture: "Latin America / Spain" },
];

const DURATIONS = [
  { mins: 0.5, label: "30s (Quick Test)" },
  { mins: 1, label: "1 min (Test)" },
  { mins: 2, label: "2 min" },
  { mins: 3, label: "3 min" },
  { mins: 5, label: "5 min (Full Concert)" },
];

const IMAGE_MODELS = [
  {
    id: "z_image",
    label: "Z-Image Turbo (Fast & Cheap Test · ~$0.01/img)",
    costPerImg: 0.01,
    hint: "Best for quickly testing your 1-min script, pacing & concert flow for pennies.",
  },
  {
    id: "gemini",
    label: "Nano Banana Pro (Best Band Collage Consistency · ~$0.03/img)",
    costPerImg: 0.03,
    hint: "Auto-generates 1 Master Band Collage and locks the exact same band members across every photo.",
  },
  {
    id: "openai",
    label: "OpenAI GPT-Image (Direct OpenAI · ~$0.05/img)",
    costPerImg: 0.05,
    hint: "Uses your Master Band Collage with OpenAI multi-reference image edits.",
  },
  {
    id: "flux_ultra",
    label: "Flux Pro 1.1 Ultra (~$0.06/img)",
    costPerImg: 0.06,
    hint: "High-detail concert photography look.",
  },
] as const;

const CONCERT_VENUES = [
  { id: "mega_arena_night", label: "Complete Indoor Arena · Neon Lights & Eccentric Atmosphere (Default)" },
  { id: "auto", label: "Auto-Rotate All 15 Innovative Venues (Best for YPP Anti-Repetition)" },
  { id: "beach_sunset", label: "Golden-Hour Coastal Beachfront Stage at Sunset" },
  { id: "street_daytime", label: "Sunlit Street Festival & Town Square (Daytime)" },
  { id: "street_night", label: "Electric Night Street Block Party & Urban Avenue" },
  { id: "heritage_fort_dusk", label: "Ancient Heritage Fort & Stone Courtyard at Dusk" },
  { id: "rooftop_skyline", label: "High-Rise Rooftop Skyline Stage at Blue Hour" },
  { id: "mountain_sunrise", label: "Misty Mountain Valley Amphitheatre at Sunrise" },
  { id: "waterfront_pier", label: "Lakeside Waterfront Pier Stage at Sunset" },
  { id: "desert_canyon_dusk", label: "Desert Dunes & Red-Rock Canyon Festival at Dusk" },
  { id: "rain_outdoor_festival", label: "Rain-Drenched Open-Air Stadium Festival at Night" },
  { id: "heritage_mill_loft", label: "Converted Heritage Brick Mill & Acoustic Loft" },
  { id: "botanical_glasshouse", label: "Botanical Glasshouse & Garden Pavilion at Golden Hour" },
  { id: "cliffside_amphitheatre", label: "Dramatic Coastal Cliffside Amphitheatre at Sunset" },
  { id: "riverfront_ghat_dusk", label: "Riverfront Steps & Cultural Promenade at Dusk" },
  { id: "drive_in_twilight", label: "Retro Open-Air Highway & Twilight Horizon Stage" },
] as const;

export default function CreateConcert() {
  const navigate = useNavigate();

  const [language, setLanguage] = useState("te");
  const [culture, setCulture] = useState("Andhra Pradesh / Telangana");
  const [bandMode, setBandMode] = useState<"auto" | "existing">("auto");
  const [selectedBandId, setSelectedBandId] = useState("");
  const [bandName, setBandName] = useState("");
  const [memberCount, setMemberCount] = useState(0); // 0 = Auto (LLM decides from language, song & culture)
  const [title, setTitle] = useState("");
  const [concertPrompt, setConcertPrompt] = useState("");
  const [durationMinutes, setDurationMinutes] = useState(1);
  const [photosPerMinute, setPhotosPerMinute] = useState(0); // 0 = Auto (LLM decides 10–15 photos/min based on motion & beat)
  const [imageEngine, setImageEngine] = useState<"z_image" | "gemini" | "openai" | "flux_ultra">("z_image");
  const [videoMode, setVideoMode] = useState<"still" | "motion_cinematic">("motion_cinematic");
  const [concertEditMode, setConcertEditMode] = useState<"standard" | "multicam_broadcast">("multicam_broadcast");
  const [concertVenue, setConcertVenue] = useState<string>("mega_arena_night");
  const [audioOutputFormat, setAudioOutputFormat] = useState<"wav" | "mp3">("wav");
  const [errorMsg, setErrorMsg] = useState("");

  const bandsQuery = useQuery({
    queryKey: ["concert-saved-bands"],
    queryFn: () => api<{ items?: PerformerRow[] } | PerformerRow[]>("/performers?limit=100"),
    staleTime: 0,
    refetchOnMount: "always",
  });

  const savedBands: PerformerRow[] = (() => {
    const raw = bandsQuery.data;
    const list = Array.isArray(raw) ? raw : Array.isArray(raw?.items) ? raw.items : [];
    return list.filter((p) => p.performer_type !== "solo");
  })();

  const langObj = LANGUAGES.find((l) => l.code === language) ?? LANGUAGES[0];
  const imgModelObj = IMAGE_MODELS.find((m) => m.id === imageEngine) ?? IMAGE_MODELS[0];
  const isAutoPace = photosPerMinute === 0;
  const minPhotos = durationMinutes <= 0.5 ? 5 : Math.max(10, Math.round(durationMinutes * 10));
  const maxPhotos = durationMinutes <= 0.5 ? 8 : Math.min(90, Math.round(durationMinutes * 15));
  const totalPhotos = isAutoPace
    ? Math.round((minPhotos + maxPhotos) / 2)
    : Math.max(8, Math.min(90, Math.round(durationMinutes * photosPerMinute)));
  const estImgCost = isAutoPace
    ? `${(minPhotos * imgModelObj.costPerImg).toFixed(2)}–$${(maxPhotos * imgModelObj.costPerImg).toFixed(2)}`
    : (totalPhotos * imgModelObj.costPerImg).toFixed(2);

  const createConcert = useMutation({
    mutationFn: async () => {
      const targetSec = Math.round(durationMinutes * 60);
      const chosenBand = bandMode === "existing" ? savedBands.find((b) => b.id === selectedBandId) : undefined;

      const selectedVenueLabel = CONCERT_VENUES.find((v) => v.id === concertVenue)?.label ?? "Live Concert Stage";
      const userIdea = concertPrompt.trim()
        ? concertPrompt.trim()
        : concertVenue === "mega_arena_night"
          ? `High-energy, original live ${langObj.label} (${culture}) concert performance with electric stage lights, pure abstract geometric neon LED light & equalizer backdrop (strictly NO text/letters on LED screens), dynamic crowd energy, authentic regional + modern fusion instrumentation, spark fountains, lasers, and an unforgettable confetti finale.`
          : `High-energy, original live ${langObj.label} (${culture}) concert performance set in: ${selectedVenueLabel}. Match the venue's natural time-of-day lighting, atmosphere, and authentic local crowd energy (strictly NO readable text/signage anywhere), with authentic regional + modern fusion instrumentation and an unforgettable finale.`;

      const bandLine = chosenBand
        ? `REUSE SAVED BAND: "${chosenBand.name}" — keep the exact saved band identity and members consistent across all ${totalPhotos} concert photos.`
        : `NEW BAND & MASTER COLLAGE: ${bandName.trim() ? `Band Name: "${bandName.trim()}". ` : "Invent a catchy, culturally authentic original band name. "}${
            memberCount > 0
              ? `Create ${memberCount} distinct, charismatic band members with iconic locked concert outfits & instruments`
              : "Autonomously decide the ideal number of band members (e.g. 2 to 6 members), genders, vocal/instrument roles, and iconic locked concert outfits purely from this language, culture, and song"
          }, and keep the EXACT same band members consistent across all ${totalPhotos} photos.`;

      const paceRule = isAutoPace
        ? `AUTONOMOUS CONCERT PACING (10–15 PHOTOS/MIN — LLM DECIDES): Choose the exact ideal number of concert shots between ${minPhotos} and ${maxPhotos} total shots (10 to 15 photos per minute for ${durationMinutes} min) based on the song's beat drops, tempo, and ${videoMode === "motion_cinematic" ? "AI motion clip rhythm" : "beat-synced 4K photo motion"} — slower/wider holds during builds and solos, faster rapid-fire cuts during high-voltage beat drops & confetti climax!`
        : `${totalPhotos} PHOTOS (~${photosPerMinute} PHOTOS/MIN)`;

      const concertInstructions = [
        durationMinutes <= 0.5
          ? `STRICT 30-SECOND QUICK-TEST SUNO SONG STRUCTURE (30s / ${targetSec}s · ${paceRule} — DO NOT write a full multi-verse song!): Write an ultra-compact, crystal-clear, high-voltage 30-second festival concert teaser for Suno (132 BPM driving bass drop + live regional percussion, razor-sharp clean lead vocals) using STRICTLY 3 short sections ONLY: [Short 3s Electric Intro], [Explosive Hook Chorus] (EXACTLY 4 short punchy sung lines total — NO Verse 1, NO Verse 2, NO bridge, NO breakdown!), and [Big Confetti Finish / End] so Suno finishes cleanly in ~28–38 seconds!`
          : `DURATION-SYNCED HIGH-VOLTAGE SUNO SONG & 5-ACT PROGRESSIVE CONCERT ARC (${durationMinutes} MIN / ${targetSec}s · ${paceRule}): Write BOTH a **crystal-clear, eccentric, high-voltage, punchy-beat festival concert anthem** for Suno (128–138 BPM driving electronic/DJ bass drops fused with explosive live regional percussion & electric riffs, razor-sharp clean lead vocals — NEVER muddy crowd noise drowning out vocals — with explicit [Intro - Electric Build], [Beat Drop], [High-Voltage Verse], [Explosive Hook Chorus], [Eccentric Percussion & Synth Breakdown], [Final High-Voltage Climax], [Outro] tags timed cleanly for ${durationMinutes} minute${durationMinutes > 1 ? "s" : ""}) AND the progressive 5-Act visual sequence scaled proportionally to ${targetSec}s: Act 1 (0–20%: Grand Entrance & Hype) -> Act 2 (20–40%: Beat Drop & Verse 1) -> Act 3 (40–65%: Chorus & Fusion/Instrumental Jam) -> Act 4 (65–82%: Breakdown Solo & Crowd Chemistry) -> Act 5 (82–100%: Peak Climax, Confetti Explosion, Lasers & Group Bow).`,
        bandLine,
        "STRICT BAND CONSISTENCY (ZERO HARDCODING): Never repeat a fixed 4-member template across different languages/concerts — organically invent fresh member counts, roles, instruments, and fashion matching this exact song & culture, then keep EVERY chosen member's face, hairstyle, outfit, and instrument 100% locked across every photo of THIS concert.",
        `CULTURAL AUTHENTICITY: Ground the music, lyrics, fashion, instruments, and crowd energy authentically in ${culture} (${langObj.label}). Keep stage LED screens pure abstract neon geometric light/equalizer visuals with strictly NO text or letters.`,
      ].join("\n\n");

      const created = await api<PlanResponse>("/creative-plans", {
        method: "POST",
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify({
          format_category: "music",
          production_format: "concert",
          production_type: videoMode === "motion_cinematic" ? "music_video_motion" : "music_video_still",
          video_type: videoMode,
          title: title.trim(),
          language,
          culture: culture.trim() || langObj.defaultCulture,
          country: culture.trim() || langObj.defaultCulture,
          theme: "celebration",
          world: "realistic",
          genre: `High-Voltage Eccentric ${langObj.label} DJ & Live Fusion Festival Anthem, Punchy 132 BPM Beats, Crystal-Clear Studio Vocals`,
          mood: "mass_beats",
          image_style: "realistic_grandeur",
          spiritual_image_engine: imageEngine,
          audio_output_format: audioOutputFormat,
          spiritual_visual_mode: "multi_scene",
          performer_id: chosenBand ? chosenBand.id : null,
          custom_theme: `CONCERT PRODUCTION (${langObj.label} · ${culture})\n\n${bandLine}\n\n${userIdea}`,
          additional_instructions: concertInstructions,
          duration_mode: "manual",
          target_duration_seconds: targetSec,
          image_count: totalPhotos,
          shot_seconds: 5,
          resolution: "4k",
          vfx_preset: "cinematic",
          vfx_intensity: "high",
          image_transition: "crossfade",
          prompt_enhance_mode: "auto",
          enable_lip_sync: false,
          concert_edit_mode: concertEditMode,
          concert_venue: concertVenue,
        }),
      });
      return created;
    },
    onSuccess: (created) => {
      if (created.song_id) {
        navigate(`/song-workflow?song=${created.song_id}&step=song`);
      } else {
        navigate("/song-workflow");
      }
    },
    onError: (err: unknown) => {
      setErrorMsg(err instanceof Error ? err.message : String(err));
    },
  });

  return (
    <div style={{ display: "grid", gap: "1.1rem", maxWidth: 960 }}>
      <PageHeading
        eyebrow="Live Concert Music Video Studio"
        title="Create concert"
        description="Build a Master Band Collage, auto-save the band & members, script a progressive 5-Act concert timeline (15 photos/min), and produce a beat-synced 4K concert video."
      />

      {errorMsg && <ErrorNotice error={new Error(errorMsg)} />}

      <section className="panel" style={{ padding: "1.2rem" }}>
        <div style={{ display: "grid", gap: "1rem" }}>
          {/* Row 1: Language & Culture */}
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr", gap: "0.85rem" }}>
            <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
              <strong>Language</strong>
              <select
                value={language}
                onChange={(e) => {
                  const code = e.target.value;
                  setLanguage(code);
                  const found = LANGUAGES.find((l) => l.code === code);
                  if (found) setCulture(found.defaultCulture);
                }}
              >
                {LANGUAGES.map((l) => (
                  <option key={l.code} value={l.code}>
                    {l.label}
                  </option>
                ))}
              </select>
            </label>
            <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
              <strong>Culture / Region</strong>
              <input
                value={culture}
                onChange={(e) => setCulture(e.target.value)}
                placeholder="e.g. Andhra Pradesh / Telangana, Mumbai, Punjab..."
              />
            </label>
          </div>

          {/* Row 2: Band Mode (Auto-create & save vs Reuse saved band) */}
          <div style={{ display: "grid", gap: "0.5rem" }}>
            <strong style={{ fontSize: "0.86rem" }}>Band &amp; Members (Auto-Saved to Bands)</strong>
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              <button
                type="button"
                onClick={() => setBandMode("auto")}
                style={{
                  padding: "0.45rem 0.9rem",
                  borderRadius: 8,
                  border: "1px solid #d1d5db",
                  background: bandMode === "auto" ? "#111827" : "#fff",
                  color: bandMode === "auto" ? "#fff" : "#374151",
                  fontWeight: 600,
                  cursor: "pointer",
                  fontSize: "0.84rem",
                }}
              >
                <Sparkles size={14} style={{ verticalAlign: "-2px", marginRight: 5 }} />
                Auto-Create New Band &amp; Collage
              </button>
              <button
                type="button"
                onClick={() => setBandMode("existing")}
                disabled={savedBands.length === 0}
                style={{
                  padding: "0.45rem 0.9rem",
                  borderRadius: 8,
                  border: "1px solid #d1d5db",
                  background: bandMode === "existing" ? "#111827" : "#fff",
                  color: bandMode === "existing" ? "#fff" : savedBands.length === 0 ? "#9ca3af" : "#374151",
                  fontWeight: 600,
                  cursor: savedBands.length === 0 ? "not-allowed" : "pointer",
                  fontSize: "0.84rem",
                }}
              >
                <Users size={14} style={{ verticalAlign: "-2px", marginRight: 5 }} />
                Reuse Saved Band ({savedBands.length})
              </button>
            </div>

            {bandMode === "auto" ? (
              <div style={{ display: "grid", gridTemplateColumns: "2fr 1fr", gap: "0.85rem", marginTop: "0.25rem" }}>
                <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.84rem" }}>
                  <span>Band Name (optional — leave blank to auto-name &amp; save)</span>
                  <input
                    value={bandName}
                    onChange={(e) => setBandName(e.target.value)}
                    placeholder="e.g. Dhoom Dhaam Beats, Deccan Pulse..."
                  />
                </label>
                <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.84rem" }}>
                  <span>Band Members</span>
                  <select value={memberCount} onChange={(e) => setMemberCount(Number(e.target.value))}>
                    <option value={0}>Auto (LLM decides from song &amp; culture)</option>
                    <option value={2}>2 Members (Duo)</option>
                    <option value={3}>3 Members (Trio)</option>
                    <option value={4}>4 Members</option>
                    <option value={5}>5 Members</option>
                    <option value={6}>6 Members</option>
                  </select>
                </label>
              </div>
            ) : (
              <select
                value={selectedBandId}
                onChange={(e) => setSelectedBandId(e.target.value)}
                style={{ marginTop: "0.25rem" }}
              >
                <option value="">-- Select a saved band --</option>
                {savedBands.map((b) => (
                  <option key={b.id} value={b.id}>
                    {b.name} {b.culture ? `(${b.culture})` : ""}
                  </option>
                ))}
              </select>
            )}
          </div>

          {/* Row 3: Concert Title & Prompt */}
          <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.86rem" }}>
            <strong>Concert Song Title (optional — auto-generated if blank)</strong>
            <input
              value={title}
              onChange={(e) => setTitle(e.target.value)}
              placeholder="Leave blank for an original high-energy concert title..."
            />
          </label>

          <label style={{ display: "grid", gap: "0.25rem", fontSize: "0.86rem" }}>
            <strong>Concert Vibe, Band Lineup &amp; Stage Idea (optional)</strong>
            <textarea
              rows={3}
              value={concertPrompt}
              onChange={(e) => setConcertPrompt(e.target.value)}
              placeholder="e.g. High-energy eccentric Telugu DJ + live dhol concert with South Indian men and women in their mid-20s, glowing LED stage, spark fountains, dhol breakdown jam, and massive confetti finale..."
            />
          </label>

          {/* Row 4: Duration (1 min test -> 5 min full) & Photos/min */}
          <div style={{ display: "grid", gridTemplateColumns: "1.6fr 1fr", gap: "0.85rem", alignItems: "start" }}>
            <div style={{ display: "grid", gap: "0.35rem" }}>
              <strong style={{ fontSize: "0.86rem" }}>Concert Duration (1 min for fast testing)</strong>
              <div style={{ display: "flex", gap: "0.45rem", flexWrap: "wrap" }}>
                {DURATIONS.map((d) => (
                  <button
                    key={d.mins}
                    type="button"
                    onClick={() => setDurationMinutes(d.mins)}
                    style={{
                      padding: "0.42rem 0.85rem",
                      borderRadius: 999,
                      border: "1px solid #d1d5db",
                      background: durationMinutes === d.mins ? "#111827" : "#f9fafb",
                      color: durationMinutes === d.mins ? "#fff" : "#374151",
                      fontWeight: 600,
                      cursor: "pointer",
                      fontSize: "0.83rem",
                    }}
                  >
                    {d.label}
                  </button>
                ))}
              </div>
            </div>

            <label style={{ display: "grid", gap: "0.35rem", fontSize: "0.86rem" }}>
              <strong>Pacing (Photos / Min)</strong>
              <select value={photosPerMinute} onChange={(e) => setPhotosPerMinute(Number(e.target.value))}>
                <option value={0}>Auto (LLM decides 10–15/min from motion)</option>
                <option value={10}>10 photos/min (~6s each)</option>
                <option value={12}>12 photos/min (~5s each)</option>
                <option value={15}>15 photos/min (~4s each)</option>
              </select>
            </label>
          </div>

          {/* Row 5: Image Model, Video Mode & Audio Mastering Format */}
          <div style={{ display: "grid", gridTemplateColumns: "1fr 1fr 1fr", gap: "0.85rem" }}>
            <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
              <strong>Image Model (Switch anytime in Images tab)</strong>
              <select
                value={imageEngine}
                onChange={(e) => setImageEngine(e.target.value as "z_image" | "gemini" | "openai" | "flux_ultra")}
              >
                {IMAGE_MODELS.map((m) => (
                  <option key={m.id} value={m.id}>
                    {m.label}
                  </option>
                ))}
              </select>
              <span style={{ fontSize: "0.78rem", color: "#6b7280" }}>{imgModelObj.hint}</span>
            </label>

            <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
              <strong>Video Style</strong>
              <select
                value={videoMode}
                onChange={(e) => setVideoMode(e.target.value as "still" | "motion_cinematic")}
              >
                <option value="still">Beat-Synced 4K Concert Photos ($0 video clips · Recommended)</option>
                <option value="motion_cinematic">Animated Motion Clips (Omni / Kling)</option>
              </select>
              <span style={{ fontSize: "0.78rem", color: "#6b7280" }}>
                {videoMode === "still"
                  ? "Smooth beat-synced 4K camera zoom/pan + stage polish on all photos with $0 video-clip cost."
                  : "Animates shots with AI video motion (higher cost on 75 shots; best for 1-min tests)."}
              </span>
            </label>

            <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
              <strong>Concert Editing Mode</strong>
              <select
                value={concertEditMode}
                onChange={(e) => {
                  const val = e.target.value as "standard" | "multicam_broadcast";
                  setConcertEditMode(val);
                  if (val === "multicam_broadcast") setVideoMode("motion_cinematic");
                }}
              >
                <option value="multicam_broadcast">Multi-Cam Broadcast (Default · 2–3s Cuts · ~70% Lower Cost)</option>
                <option value="standard">Standard (Unique Shot per Musical Moment)</option>
              </select>
              <span style={{ fontSize: "0.78rem", color: "#6b7280" }}>
                {concertEditMode === "multicam_broadcast"
                  ? "Generates unique Lead Vocal close-ups + 2–3 camera angles per instrumentalist & wide/crowd cameras, then cuts fresh 2–3s sub-slices right on every beat & solo."
                  : "Generates one dedicated image & motion clip for each 3s–12s musical window."}
              </span>
            </label>

            <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
              <strong>Concert Venue &amp; Setting (15 Locations + Auto)</strong>
              <select
                value={concertVenue}
                onChange={(e) => setConcertVenue(e.target.value)}
              >
                {CONCERT_VENUES.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
              </select>
              <span style={{ fontSize: "0.78rem", color: "#6b7280" }}>
                {concertVenue === "auto"
                  ? "Automatically rotates across all 15 outdoor, beach, street, rooftop, heritage & arena venues so consecutive uploads stay visually unique for YPP."
                  : concertVenue === "mega_arena_night"
                    ? "Classic night concert arena with lasers & confetti — great for baseline testing; switch to Auto or any outdoor venue for variety."
                    : "Locks the Stage Hero, Multi-Cam cameras, lighting, and crowd atmosphere to this exact venue & time of day."}
              </span>
            </label>

            <label style={{ display: "grid", gap: "0.3rem", fontSize: "0.86rem" }}>
              <strong>Audio Mastering Format</strong>
              <select
                value={audioOutputFormat}
                onChange={(e) => setAudioOutputFormat(e.target.value as "wav" | "mp3")}
              >
                <option value="wav">48 kHz Lossless WAV (Default · Best for 4K &amp; YouTube)</option>
                <option value="mp3">Compressed 320k MP3 (Smaller file)</option>
              </select>
              <span style={{ fontSize: "0.78rem", color: "#6b7280" }}>
                {audioOutputFormat === "wav"
                  ? "Uncompressed 48 kHz stereo PCM WAV — avoids extra MP3 compression before 4K video editing."
                  : "High-bitrate 320 kbps 48 kHz MP3 for smaller storage footprint."}
              </span>
            </label>
          </div>

          {/* Summary Strip + Create CTA */}
          <div
            style={{
              display: "flex",
              justifyContent: "space-between",
              alignItems: "center",
              flexWrap: "wrap",
              gap: "0.75rem",
              padding: "0.75rem 1rem",
              borderRadius: 10,
              background: "#f3f4f6",
              fontSize: "0.84rem",
            }}
          >
            <div>
              <strong>Plan summary:</strong> {durationMinutes} min ·{" "}
              <strong>{isAutoPace ? `${minPhotos}–${maxPhotos} photos (LLM decides)` : `${totalPhotos} concert photos`}</strong> · Est. images{" "}
              <strong>~${estImgCost}</strong>
              {imageEngine !== "z_image" ? " (+ 1 Master Band Collage lock)" : " (fast test mode)"}
            </div>
            <Button
              disabled={createConcert.isPending || (bandMode === "existing" && !selectedBandId)}
              onClick={() => {
                setErrorMsg("");
                createConcert.mutate();
              }}
            >
              <Music size={16} />
              {createConcert.isPending ? "Creating concert..." : `Create ${durationMinutes}-Min Concert`}
            </Button>
          </div>
        </div>
      </section>
    </div>
  );
}
