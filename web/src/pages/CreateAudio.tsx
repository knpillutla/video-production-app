import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Check, Copy, Disc3, Headphones, Music, Play, Sparkles, Trash2 } from "lucide-react";
import { api, useStudio } from "../api";
import { Button, ErrorNotice, PageHeading } from "../components/ui";

type AudioVersionRow = {
  id: string;
  version: number;
  status: string;
  role: string;
  asset_id: string;
  duration_seconds: number | null;
  audio_url: string;
};

type AudioTrackRow = {
  song_id: string;
  title: string;
  language: string;
  music_brief: string;
  lyrics: string;
  created_at: string | null;
  status: "ready" | "generating" | "failed" | "pending";
  error: string;
  is_audio_only: boolean;
  active_version_id: string | null;
  duration_seconds: number | null;
  versions: AudioVersionRow[];
};

const LANGUAGES = [
  { code: "te", label: "Telugu" },
  { code: "hi", label: "Hindi" },
  { code: "ta", label: "Tamil" },
  { code: "kn", label: "Kannada" },
  { code: "ml", label: "Malayalam" },
  { code: "pa", label: "Punjabi" },
  { code: "sa", label: "Sanskrit" },
  { code: "en", label: "English" },
  { code: "es", label: "Spanish" },
];

const VOCAL_MODES = [
  { id: "duet", label: "Male & Female Duet" },
  { id: "male", label: "Male Lead" },
  { id: "female", label: "Female Lead" },
  { id: "instrumental", label: "Instrumental Only (No Vocals)" },
] as const;

const DURATIONS = [
  { sec: 60, label: "1 min" },
  { sec: 120, label: "2 min" },
  { sec: 180, label: "3 min" },
  { sec: 240, label: "4 min" },
  { sec: 300, label: "5 min" },
];

function AuthAudio({ url }: { url: string }) {
  const [blobUrl, setBlobUrl] = useState<string>("");
  const workspace = useStudio((s) => s.workspace);
  useEffect(() => {
    let active = true;
    let objUrl = "";
    const headers: Record<string, string> = {};
    if (workspace) headers["X-Workspace-Id"] = workspace;
    fetch(url, {
      headers,
      credentials: "include",
    })
      .then((r) => (r.ok ? r.blob() : Promise.reject(new Error(`HTTP ${r.status}`))))
      .then((blob) => {
        if (!active) return;
        objUrl = URL.createObjectURL(blob);
        setBlobUrl(objUrl);
      })
      .catch(() => {});
    return () => {
      active = false;
      if (objUrl) URL.revokeObjectURL(objUrl);
    };
  }, [url, workspace]);

  if (!blobUrl) {
    return <span style={{ fontSize: "0.78rem", opacity: 0.65 }}>Loading audio...</span>;
  }
  return <audio controls src={blobUrl} style={{ width: "100%", height: "34px" }} />;
}

export default function CreateAudio() {
  const navigate = useNavigate();
  const cache = useQueryClient();

  const [activeTab, setActiveTab] = useState<"generate" | "library">("generate");
  const [title, setTitle] = useState("");
  const [language, setLanguage] = useState("te");
  const [vocalGender, setVocalGender] = useState<"duet" | "male" | "female" | "instrumental">("duet");
  const [genreHint, setGenreHint] = useState("");
  const [durationSeconds, setDurationSeconds] = useState(180);
  const [themePrompt, setThemePrompt] = useState("");
  const [lyrics, setLyrics] = useState("");
  const [filterMode, setFilterMode] = useState<"all" | "audio_only">("all");
  const [searchText, setSearchText] = useState("");
  const [expandedLyricsId, setExpandedLyricsId] = useState<string | null>(null);
  const [copiedId, setCopiedId] = useState<string | null>(null);
  const [statusNotice, setStatusNotice] = useState<string>("");

  const tracksQuery = useQuery({
    queryKey: ["audio-studio-tracks"],
    queryFn: () => api<{ tracks: AudioTrackRow[] }>("/audio-studio/tracks"),
    refetchInterval: (q) => {
      const rows = q.state.data?.tracks || [];
      return rows.some((t) => t.status === "generating") ? 4000 : 15000;
    },
  });

  const generateMutation = useMutation({
    mutationFn: () =>
      api<{
        song_id: string;
        title: string;
        music_brief: string;
        lyrics: string;
        status: string;
      }>("/audio-studio/generate", {
        method: "POST",
        body: JSON.stringify({
          title: title.trim(),
          theme_prompt: themePrompt.trim(),
          lyrics: vocalGender === "instrumental" ? "" : lyrics.trim(),
          language,
          vocal_gender: vocalGender,
          genre_hint: genreHint.trim(),
          duration_seconds: durationSeconds,
        }),
      }),
    onSuccess: (res) => {
      setStatusNotice(`Queued "${res.title}" on Suno! Generating 2 studio MP3 takes (~45s)...`);
      cache.invalidateQueries({ queryKey: ["audio-studio-tracks"] });
      setActiveTab("library");
    },
  });

  const selectVersionMutation = useMutation({
    mutationFn: ({ songId, versionId }: { songId: string; versionId: string }) =>
      api(`/audio-studio/tracks/${songId}/select-version/${versionId}`, { method: "POST" }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["audio-studio-tracks"] });
    },
  });

  const deleteMutation = useMutation({
    mutationFn: (songId: string) => api(`/audio-studio/tracks/${songId}`, { method: "DELETE" }),
    onSuccess: () => {
      cache.invalidateQueries({ queryKey: ["audio-studio-tracks"] });
    },
  });

  const allTracks = tracksQuery.data?.tracks || [];
  const filteredTracks = allTracks.filter((t) => {
    if (filterMode === "audio_only" && !t.is_audio_only) return false;
    if (searchText.trim()) {
      const q = searchText.trim().toLowerCase();
      return (
        t.title.toLowerCase().includes(q) ||
        t.music_brief.toLowerCase().includes(q) ||
        t.language.toLowerCase().includes(q)
      );
    }
    return true;
  });

  const canSubmit =
    vocalGender === "instrumental"
      ? Boolean(themePrompt.trim() || genreHint.trim())
      : Boolean(themePrompt.trim() || lyrics.trim());

  const formatDuration = (sec: number | null) => {
    if (!sec) return "";
    const m = Math.floor(sec / 60);
    const s = Math.round(sec % 60);
    return `${m}:${String(s).padStart(2, "0")}`;
  };

  return (
    <div style={{ display: "grid", gap: "1rem", maxWidth: "1060px" }}>
      <PageHeading
        eyebrow="RAPID AUDIO STUDIO · SUNO V6"
        title="Create audio"
        description="Generate standalone songs or instrumentals fast with LLM + Suno (~$0.25), audition both takes, and reuse any saved track directly in Concerts or Music Videos with $0 Suno re-generation."
      />

      {/* Tabs */}
      <div style={{ display: "flex", gap: "0.5rem", borderBottom: "1px solid rgba(0,0,0,0.1)", paddingBottom: "0.65rem" }}>
        <button
          type="button"
          onClick={() => setActiveTab("generate")}
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "0.4rem",
            padding: "0.5rem 0.95rem",
            borderRadius: "8px",
            border: activeTab === "generate" ? "1.5px solid #4f772d" : "1px solid rgba(0,0,0,0.14)",
            background: activeTab === "generate" ? "#4f772d" : "#fff",
            color: activeTab === "generate" ? "#fff" : "#1f2937",
            fontWeight: 600,
            fontSize: "0.86rem",
            cursor: "pointer",
          }}
        >
          <Sparkles size={15} />
          Generate Audio
        </button>
        <button
          type="button"
          onClick={() => setActiveTab("library")}
          style={{
            display: "inline-flex",
            alignItems: "center",
            gap: "0.4rem",
            padding: "0.5rem 0.95rem",
            borderRadius: "8px",
            border: activeTab === "library" ? "1.5px solid #4f772d" : "1px solid rgba(0,0,0,0.14)",
            background: activeTab === "library" ? "#4f772d" : "#fff",
            color: activeTab === "library" ? "#fff" : "#1f2937",
            fontWeight: 600,
            fontSize: "0.86rem",
            cursor: "pointer",
          }}
        >
          <Headphones size={15} />
          Audio Library ({allTracks.length})
        </button>
      </div>

      <ErrorNotice error={generateMutation.error || deleteMutation.error || selectVersionMutation.error || tracksQuery.error} />

      {statusNotice && (
        <div
          style={{
            padding: "0.65rem 0.9rem",
            borderRadius: "8px",
            background: "rgba(79, 119, 45, 0.1)",
            border: "1px solid rgba(79, 119, 45, 0.35)",
            color: "#1b4332",
            fontSize: "0.86rem",
            display: "flex",
            justifyContent: "space-between",
            alignItems: "center",
          }}
        >
          <span>{statusNotice}</span>
          <button
            type="button"
            onClick={() => setStatusNotice("")}
            style={{ background: "none", border: "none", cursor: "pointer", fontWeight: 700, color: "#1b4332" }}
          >
            ✕
          </button>
        </div>
      )}

      {activeTab === "generate" ? (
        <section className="panel" style={{ display: "grid", gap: "0.95rem" }}>
          <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(210px, 1fr))", gap: "0.75rem" }}>
            <label style={{ margin: 0 }}>
              <span style={{ display: "block", fontSize: "0.82rem", fontWeight: 600, marginBottom: "0.25rem" }}>
                Song Title (optional — LLM auto-names if blank)
              </span>
              <input
                type="text"
                value={title}
                onChange={(e) => setTitle(e.target.value)}
                placeholder="e.g. Gaali Pataala"
                style={{ margin: 0 }}
              />
            </label>

            <label style={{ margin: 0 }}>
              <span style={{ display: "block", fontSize: "0.82rem", fontWeight: 600, marginBottom: "0.25rem" }}>
                Language
              </span>
              <select value={language} onChange={(e) => setLanguage(e.target.value)} style={{ margin: 0 }}>
                {LANGUAGES.map((l) => (
                  <option key={l.code} value={l.code}>
                    {l.label}
                  </option>
                ))}
              </select>
            </label>

            <label style={{ margin: 0 }}>
              <span style={{ display: "block", fontSize: "0.82rem", fontWeight: 600, marginBottom: "0.25rem" }}>
                Vocals / Mode
              </span>
              <select
                value={vocalGender}
                onChange={(e) => setVocalGender(e.target.value as "duet" | "male" | "female" | "instrumental")}
                style={{ margin: 0 }}
              >
                {VOCAL_MODES.map((v) => (
                  <option key={v.id} value={v.id}>
                    {v.label}
                  </option>
                ))}
              </select>
            </label>

            <label style={{ margin: 0 }}>
              <span style={{ display: "block", fontSize: "0.82rem", fontWeight: 600, marginBottom: "0.25rem" }}>
                Genre / Ragam / Vibe (optional)
              </span>
              <input
                type="text"
                value={genreHint}
                onChange={(e) => setGenreHint(e.target.value)}
                placeholder="e.g. Kalyani ragam, Psytrance, Folk mass beat"
                style={{ margin: 0 }}
              />
            </label>
          </div>

          <div>
            <span style={{ display: "block", fontSize: "0.82rem", fontWeight: 600, marginBottom: "0.3rem" }}>
              Target Length
            </span>
            <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap" }}>
              {DURATIONS.map((d) => (
                <button
                  key={d.sec}
                  type="button"
                  onClick={() => setDurationSeconds(d.sec)}
                  style={{
                    padding: "0.32rem 0.7rem",
                    borderRadius: "999px",
                    border: durationSeconds === d.sec ? "1.5px solid #4f772d" : "1px solid rgba(0,0,0,0.16)",
                    background: durationSeconds === d.sec ? "rgba(79,119,45,0.14)" : "#fff",
                    color: durationSeconds === d.sec ? "#1b4332" : "#374151",
                    fontSize: "0.8rem",
                    fontWeight: 600,
                    cursor: "pointer",
                  }}
                >
                  {d.label}
                </button>
              ))}
            </div>
          </div>

          <label style={{ margin: 0 }}>
            <span style={{ display: "block", fontSize: "0.82rem", fontWeight: 600, marginBottom: "0.25rem" }}>
              Theme, Idea, or Music Prompt (optional if Lyrics provided)
            </span>
            <textarea
              rows={3}
              value={themePrompt}
              onChange={(e) => setThemePrompt(e.target.value)}
              placeholder="Describe the vibe, story idea, instruments, tempo, or mood — e.g. 'Eccentric high-energy Telugu concert anthem in Kalyani ragam with syncopated bass, crisp percussion, playful male & soaring female duet'"
              style={{ margin: 0 }}
            />
          </label>

          {vocalGender !== "instrumental" && (
            <label style={{ margin: 0 }}>
              <span style={{ display: "block", fontSize: "0.82rem", fontWeight: 600, marginBottom: "0.25rem" }}>
                Custom Lyrics (optional — paste your own to keep verbatim, or leave blank for LLM natural spoken slang)
              </span>
              <textarea
                rows={7}
                value={lyrics}
                onChange={(e) => setLyrics(e.target.value)}
                placeholder="[Verse 1]&#10;Paste your exact lyrics here (Telugu, Hindi, English, etc.)...&#10;Or leave blank and the LLM will write catchy everyday spoken-slang lyrics from your theme!"
                style={{ margin: 0, fontFamily: "inherit" }}
              />
            </label>
          )}

          <div style={{ display: "flex", alignItems: "center", justifyContent: "space-between", gap: "0.75rem", flexWrap: "wrap" }}>
            <small style={{ opacity: 0.75 }}>
              Generates 2 studio MP3 takes via Suno (~$0.25) · Zero image/video spend · Reusable in Concerts &amp; Music Videos.
            </small>
            <Button
              disabled={!canSubmit || generateMutation.isPending}
              onClick={() => generateMutation.mutate()}
            >
              {generateMutation.isPending ? "Generating Brief & Submitting to Suno..." : "Generate Audio (~$0.25)"}
            </Button>
          </div>
        </section>
      ) : (
        <section className="panel" style={{ display: "grid", gap: "0.85rem" }}>
          <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", gap: "0.6rem", flexWrap: "wrap" }}>
            <div style={{ display: "flex", gap: "0.4rem", alignItems: "center" }}>
              <button
                type="button"
                onClick={() => setFilterMode("all")}
                style={{
                  padding: "0.3rem 0.7rem",
                  borderRadius: "999px",
                  border: filterMode === "all" ? "1.5px solid #4f772d" : "1px solid rgba(0,0,0,0.16)",
                  background: filterMode === "all" ? "rgba(79,119,45,0.12)" : "#fff",
                  fontSize: "0.8rem",
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                All Tracks ({allTracks.length})
              </button>
              <button
                type="button"
                onClick={() => setFilterMode("audio_only")}
                style={{
                  padding: "0.3rem 0.7rem",
                  borderRadius: "999px",
                  border: filterMode === "audio_only" ? "1.5px solid #4f772d" : "1px solid rgba(0,0,0,0.16)",
                  background: filterMode === "audio_only" ? "rgba(79,119,45,0.12)" : "#fff",
                  fontSize: "0.8rem",
                  fontWeight: 600,
                  cursor: "pointer",
                }}
              >
                Audio-Only ({allTracks.filter((t) => t.is_audio_only).length})
              </button>
            </div>
            <input
              type="text"
              value={searchText}
              onChange={(e) => setSearchText(e.target.value)}
              placeholder="Search tracks by title, language, or style..."
              style={{ margin: 0, width: "260px", fontSize: "0.84rem" }}
            />
          </div>

          {tracksQuery.isLoading ? (
            <p style={{ opacity: 0.7 }}>Loading audio library...</p>
          ) : filteredTracks.length === 0 ? (
            <div style={{ padding: "1.5rem", textAlign: "center", opacity: 0.75 }}>
              No audio tracks yet. Switch to <strong>Generate Audio</strong> to create your first track!
            </div>
          ) : (
            <div style={{ display: "grid", gap: "0.75rem" }}>
              {filteredTracks.map((tr) => {
                const isExp = expandedLyricsId === tr.song_id;
                return (
                  <div
                    key={tr.song_id}
                    style={{
                      padding: "0.85rem 1rem",
                      borderRadius: "10px",
                      border: "1px solid rgba(0,0,0,0.12)",
                      background: "#fff",
                      display: "grid",
                      gap: "0.6rem",
                    }}
                  >
                    <div style={{ display: "flex", justifyContent: "space-between", alignItems: "flex-start", gap: "0.6rem", flexWrap: "wrap" }}>
                      <div>
                        <div style={{ display: "flex", alignItems: "center", gap: "0.45rem", flexWrap: "wrap" }}>
                          <Disc3 size={16} color="#4f772d" />
                          <strong style={{ fontSize: "0.96rem" }}>{tr.title}</strong>
                          <span
                            className="badge"
                            style={{
                              fontSize: "0.72rem",
                              background:
                                tr.status === "ready"
                                  ? "rgba(46,125,50,0.14)"
                                  : tr.status === "generating"
                                    ? "rgba(234,179,8,0.18)"
                                    : "rgba(220,38,38,0.14)",
                              color:
                                tr.status === "ready" ? "#1b5e20" : tr.status === "generating" ? "#854d0e" : "#991b1b",
                            }}
                          >
                            {tr.status === "ready"
                              ? `Ready${tr.duration_seconds ? ` · ${formatDuration(tr.duration_seconds)}` : ""}`
                              : tr.status === "generating"
                                ? "Generating on Suno..."
                                : tr.status}
                          </span>
                          <span className="badge" style={{ fontSize: "0.72rem" }}>
                            {tr.language.toUpperCase()}
                          </span>
                          {tr.is_audio_only ? (
                            <span className="badge" style={{ fontSize: "0.72rem", background: "rgba(79,70,229,0.1)", color: "#3730a3" }}>
                              Audio Only
                            </span>
                          ) : (
                            <span className="badge" style={{ fontSize: "0.72rem" }}>
                              In Production
                            </span>
                          )}
                        </div>
                        {tr.music_brief && (
                          <small style={{ display: "block", opacity: 0.72, marginTop: "0.2rem" }}>
                            {tr.music_brief.slice(0, 180)}
                            {tr.music_brief.length > 180 ? "..." : ""}
                          </small>
                        )}
                        {tr.error && (
                          <small style={{ display: "block", color: "#b91c1c", marginTop: "0.2rem" }}>{tr.error}</small>
                        )}
                      </div>

                      <div style={{ display: "flex", gap: "0.4rem", flexWrap: "wrap", alignItems: "center" }}>
                        {tr.status === "ready" && (
                          <>
                            <Button
                              variant="outline"
                              onClick={() => navigate(`/create-concert?sourceAudio=${tr.song_id}`)}
                              style={{ fontSize: "0.78rem", padding: "0.32rem 0.6rem" }}
                            >
                              <Music size={13} style={{ marginRight: "0.25rem" }} />
                              Use in Concert →
                            </Button>
                            <Button
                              variant="outline"
                              onClick={() => navigate(`/create-song?sourceAudio=${tr.song_id}`)}
                              style={{ fontSize: "0.78rem", padding: "0.32rem 0.6rem" }}
                            >
                              <Play size={13} style={{ marginRight: "0.25rem" }} />
                              Use in Music Video →
                            </Button>
                          </>
                        )}
                        {tr.lyrics && (
                          <Button
                            variant="outline"
                            onClick={() => setExpandedLyricsId(isExp ? null : tr.song_id)}
                            style={{ fontSize: "0.78rem", padding: "0.32rem 0.6rem" }}
                          >
                            {isExp ? "Hide Lyrics" : "Lyrics"}
                          </Button>
                        )}
                        {tr.is_audio_only && (
                          <Button
                            variant="outline"
                            disabled={deleteMutation.isPending}
                            onClick={() => {
                              if (window.confirm(`Delete audio track "${tr.title}" and its generated MP3 takes?`)) {
                                deleteMutation.mutate(tr.song_id);
                              }
                            }}
                            style={{ fontSize: "0.78rem", padding: "0.32rem 0.55rem", color: "#b91c1c", borderColor: "rgba(185,28,28,0.35)" }}
                            title="Delete audio track"
                          >
                            <Trash2 size={14} />
                          </Button>
                        )}
                      </div>
                    </div>

                    {/* Takes / Audio players */}
                    {tr.versions.length > 0 && (
                      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fit, minmax(260px, 1fr))", gap: "0.55rem" }}>
                        {tr.versions.map((v, idx) => {
                          const isActive = v.id === tr.active_version_id;
                          return (
                            <div
                              key={v.id}
                              style={{
                                padding: "0.5rem 0.65rem",
                                borderRadius: "8px",
                                border: isActive ? "1.5px solid #4f772d" : "1px solid rgba(0,0,0,0.1)",
                                background: isActive ? "rgba(79,119,45,0.06)" : "#fafafa",
                                display: "grid",
                                gap: "0.35rem",
                              }}
                            >
                              <div style={{ display: "flex", justifyContent: "space-between", alignItems: "center", fontSize: "0.78rem" }}>
                                <strong>
                                  Take {idx + 1} (v{v.version})
                                  {v.duration_seconds ? ` · ${formatDuration(v.duration_seconds)}` : ""}
                                </strong>
                                {isActive ? (
                                  <span style={{ color: "#1b5e20", fontWeight: 700, display: "inline-flex", alignItems: "center", gap: "0.2rem" }}>
                                    <Check size={13} /> Master
                                  </span>
                                ) : (
                                  <button
                                    type="button"
                                    onClick={() => selectVersionMutation.mutate({ songId: tr.song_id, versionId: v.id })}
                                    style={{
                                      fontSize: "0.74rem",
                                      padding: "0.15rem 0.45rem",
                                      borderRadius: "6px",
                                      border: "1px solid rgba(0,0,0,0.2)",
                                      background: "#fff",
                                      cursor: "pointer",
                                    }}
                                  >
                                    Use as Master
                                  </button>
                                )}
                              </div>
                              <AuthAudio url={v.audio_url} />
                            </div>
                          );
                        })}
                      </div>
                    )}

                    {/* Expandable Lyrics */}
                    {isExp && tr.lyrics && (
                      <div
                        style={{
                          padding: "0.65rem 0.8rem",
                          borderRadius: "8px",
                          background: "#f8fafc",
                          border: "1px solid rgba(0,0,0,0.08)",
                          fontSize: "0.82rem",
                          whiteSpace: "pre-wrap",
                          position: "relative",
                        }}
                      >
                        <button
                          type="button"
                          onClick={() => {
                            navigator.clipboard?.writeText(tr.lyrics);
                            setCopiedId(tr.song_id);
                            setTimeout(() => setCopiedId(null), 1500);
                          }}
                          style={{
                            position: "absolute",
                            top: "0.45rem",
                            right: "0.55rem",
                            display: "inline-flex",
                            alignItems: "center",
                            gap: "0.25rem",
                            fontSize: "0.74rem",
                            padding: "0.2rem 0.5rem",
                            borderRadius: "6px",
                            border: "1px solid rgba(0,0,0,0.16)",
                            background: "#fff",
                            cursor: "pointer",
                          }}
                        >
                          {copiedId === tr.song_id ? <Check size={12} /> : <Copy size={12} />}
                          {copiedId === tr.song_id ? "Copied" : "Copy"}
                        </button>
                        {tr.lyrics}
                      </div>
                    )}
                  </div>
                );
              })}
            </div>
          )}
        </section>
      )}
    </div>
  );
}
