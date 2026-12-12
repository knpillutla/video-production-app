import { useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api";
import { Button, ErrorNotice, PageHeading } from "../components/ui";
import { downloadFile } from "./Lyrics";
import {
  ReleaseList,
  thumbUrl,
  clipUrl,
  type Channel,
  type Pack,
  type Clip,
} from "./YouTube";
export default function Publishing() {
  const { productionId = "" } = useParams();
  const cache = useQueryClient();
  const [selected, setSelected] = useState("");
  const [packOffset, setPackOffset] = useState(0);
  const [finalOffset, setFinalOffset] = useState(0);
  const [clipOffset, setClipOffset] = useState(0);
  const [finalId, setFinalId] = useState("");
  const [title, setTitle] = useState("");
  const [error, setError] = useState<unknown>();
  const [suggestion, setSuggestion] = useState({
    start: 0,
    duration: 30,
    title: "Music highlight",
  });
  const finals = useQuery({
    queryKey: ["publish-finals", productionId, finalOffset],
    queryFn: () =>
      api<
        {
          id: string;
          version: number;
          status: string;
          report: { video?: { duration_seconds: number } };
        }[]
      >(`/productions/${productionId}/exports?offset=${finalOffset}`),
  });
  const packs = useQuery({
    queryKey: ["youtube-packages", productionId, packOffset],
    queryFn: () =>
      api<Pack[]>(
        `/productions/${productionId}/youtube/packages?offset=${packOffset}`,
      ),
    refetchInterval: 3000,
  });
  const pack = packs.data?.find((p) => p.id === selected) || packs.data?.[0];
  const channels = useQuery({
    queryKey: ["youtube-channels", 0],
    queryFn: () => api<Channel[]>("/youtube/channels"),
  });
  const clips = useQuery({
    queryKey: ["youtube-clips", productionId, clipOffset],
    queryFn: () =>
      api<Clip[]>(
        `/productions/${productionId}/youtube/clips?offset=${clipOffset}`,
      ),
    refetchInterval: 3000,
  });
  const selectedFinal =
    finalId ||
    pack?.final_export_id ||
    finals.data?.find((f) => f.status === "approved")?.id ||
    "";
  const duration =
    finals.data?.find((f) => f.id === selectedFinal)?.report.video
      ?.duration_seconds || 180;
  useEffect(() => {
    if (pack?.content.title) setTitle(pack.content.title);
  }, [pack?.id]);
  const change = useMutation({
    mutationFn: ({ path, body }: { path: string; body?: unknown }) =>
      api<{ id?: string }>(path, {
        method: "POST",
        ...(body ? { body: JSON.stringify(body) } : {}),
      }),
    onSuccess: (r, v) => {
      cache.invalidateQueries({ queryKey: ["youtube-packages", productionId] });
      cache.invalidateQueries({ queryKey: ["youtube-clips", productionId] });
      cache.invalidateQueries({ queryKey: ["youtube-releases"] });
      if (v.path.includes("/packages") && r.id) {
        setSelected(r.id);
        setPackOffset(0);
      }
    },
  });
  const mutate = (path: string, body?: unknown) =>
    change.mutate({ path, body });
  return (
    <>
      <PageHeading
        eyebrow="TITLE, THUMBNAIL & PUBLISHING STUDIO"
        title="Prepare your YouTube release"
        description="Build editorial candidates from an approved final export, review rights and disclosure, then approve an exact channel operation."
      />
      <div className="direction-actions">
        <Link to={`/productions/${productionId}`}>← Production</Link>
        <Link to={`/productions/${productionId}/finishing`}>
          Finishing & final exports
        </Link>
        <Link className="button button-outline" to="/youtube">
          Channels, calendar & analytics
        </Link>
      </div>
      <ErrorNotice
        error={
          finals.error ||
          packs.error ||
          channels.error ||
          clips.error ||
          change.error ||
          error
        }
      />
      <section className="panel direction-panel">
        <h2>Generate a publishing package</h2>
        <p>
          Create six local title suggestions and three thumbnail candidates
          using actual final-video frames and deterministic Unicode typography.
          Captions and chapter suggestions come from the approved edit. No paid
          generation is triggered.
        </p>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            mutate(`/productions/${productionId}/youtube/packages`, {
              final_export_id: selectedFinal,
              language: f.get("language"),
              song_type: f.get("song-type"),
              mood: f.get("mood"),
              theme: f.get("theme"),
              audience: f.get("audience"),
              genre: f.get("genre"),
              keywords: String(f.get("keywords") || "")
                .split(",")
                .map((v) => v.trim())
                .filter(Boolean),
              series: f.get("series"),
              episode: f.get("episode"),
              thumbnail_text: f.get("thumbnail-text") || "",
              thumbnail_style: f.get("thumbnail-style") || "artist",
              thumbnail_times: String(f.get("thumbnail-times") || "")
                .split(",")
                .filter((t) => t.trim())
                .map(Number),
            });
          }}
        >
          <div className="form-row">
            <label>
              Approved final export
              <select
                required
                value={selectedFinal}
                onChange={(e) => setFinalId(e.target.value)}
              >
                <option value="">Approve a final export first</option>
                {finals.data
                  ?.filter((f) => f.status === "approved")
                  .map((f) => (
                    <option key={f.id} value={f.id}>
                      Final v{f.version}
                    </option>
                  ))}
              </select>
            </label>
            <label>
              Editorial language
              <select name="language">
                <option value="en">English</option>
                <option value="te">తెలుగు</option>
                <option value="ta">தமிழ்</option>
                <option value="hi">हिन्दी</option>
              </select>
            </label>
            <label>
              Series name
              <input name="series" maxLength={100} />
            </label>
            <label>
              Episode label
              <input name="episode" maxLength={60} />
            </label>
          </div>
          <div className="form-row">
            <label>
              Song type
              <input
                name="song-type"
                maxLength={60}
                placeholder="Love song, melody, soulful, concert…"
              />
            </label>
            <label>
              Mood
              <input
                name="mood"
                maxLength={100}
                placeholder="Tender, uplifting, reflective…"
              />
            </label>
            <label>
              Theme
              <input
                name="theme"
                maxLength={240}
                placeholder="The story or meaning of this song"
              />
            </label>
            <label>
              Genre
              <input
                name="genre"
                maxLength={80}
                placeholder="Folk, orchestral, acoustic…"
              />
            </label>
            <label>
              Audience
              <input
                name="audience"
                maxLength={160}
                placeholder="Listeners who enjoy…"
              />
            </label>
            <label>
              Additional keywords
              <input
                name="keywords"
                placeholder="Up to 12 relevant keywords, comma separated"
              />
            </label>
          </div>
          <p>
            Song context shapes title angles, descriptions and tags. Six
            required language tags are always included. Review every suggestion
            for accuracy; click-through rates are not guaranteed.
          </p>
          <div className="form-row">
            <label>
              Thumbnail overlay text
              <input
                name="thumbnail-text"
                maxLength={120}
                placeholder="Production title by default"
              />
            </label>
            <label>
              Thumbnail brief
              <select name="thumbnail-style">
                {[
                  "artist",
                  "story",
                  "group",
                  "concert",
                  "festival",
                  "series",
                ].map((v) => (
                  <option key={v}>{v}</option>
                ))}
              </select>
            </label>
            <label>
              Thumbnail frame times (seconds, 3–5 comma separated)
              <input
                name="thumbnail-times"
                placeholder="Automatic three frames"
              />
            </label>
          </div>
          <Button disabled={!selectedFinal || change.isPending}>
            Generate titles & thumbnails
          </Button>
        </form>
        <div className="direction-actions">
          <Button
            variant="ghost"
            disabled={!finalOffset}
            onClick={() => setFinalOffset((v) => Math.max(0, v - 24))}
          >
            Newer finals
          </Button>
          <Button
            variant="ghost"
            disabled={(finals.data?.length || 0) < 24}
            onClick={() => setFinalOffset((v) => v + 24)}
          >
            Older finals
          </Button>
        </div>
      </section>
      <section className="panel direction-panel">
        <h2>Editorial versions & rights review</h2>
        <label>
          Publishing package version
          <select
            value={pack?.id || ""}
            onChange={(e) => setSelected(e.target.value)}
          >
            <option value="">No package yet</option>
            {packs.data?.map((p) => (
              <option key={p.id} value={p.id}>
                Package v{p.version} · {p.status}
              </option>
            ))}
          </select>
        </label>
        <div className="direction-actions">
          <Button
            variant="ghost"
            disabled={!packOffset}
            onClick={() => {
              setSelected("");
              setPackOffset((v) => Math.max(0, v - 24));
            }}
          >
            Newer packages
          </Button>
          <Button
            variant="ghost"
            disabled={(packs.data?.length || 0) < 24}
            onClick={() => {
              setSelected("");
              setPackOffset((v) => v + 24);
            }}
          >
            Older packages
          </Button>
        </div>
        {pack && (
          <p role="status">
            Package v{pack.version}: {pack.status}
          </p>
        )}
        {pack?.status === "processing" && (
          <p>
            Thumbnail rendering is queued.{" "}
            <Link to="/jobs">View worker jobs</Link>
          </p>
        )}
        {pack && ["draft", "approved"].includes(pack.status) && (
          <>
            <form
              key={pack.id}
              onSubmit={(e) => {
                e.preventDefault();
                const f = new FormData(e.currentTarget);
                try {
                  mutate(`/youtube/packages/${pack.id}/versions`, {
                    title_candidates: String(f.get("candidates"))
                      .split("\n")
                      .map((t) => t.trim())
                      .filter(Boolean),
                    title,
                    description: f.get("description"),
                    credits: f.get("credits"),
                    tags: String(f.get("tags"))
                      .split(",")
                      .map((t) => t.trim())
                      .filter(Boolean),
                    language: f.get("language"),
                    thumbnail_asset_ids: pack.content.thumbnail_asset_ids,
                    selected_thumbnail_id: f.get("thumbnail"),
                    captions: JSON.parse(String(f.get("captions"))),
                    playlist_recommendation: f.get("playlist"),
                    series: f.get("series"),
                    episode: f.get("episode"),
                    contains_synthetic_media: f.get("synthetic") === "on",
                    made_for_kids: f.get("kids") === "on",
                    rights_evidence: f.get("rights"),
                    disclosure_note: f.get("disclosure"),
                  });
                } catch (e) {
                  setError(e);
                }
              }}
            >
              <label>
                Title candidates (one per line, 5–10)
                <textarea
                  name="candidates"
                  defaultValue={pack.content.title_candidates.join("\n")}
                  rows={6}
                  required
                />
              </label>
              <label>
                Use a title suggestion
                <select
                  onChange={(e) => setTitle(e.target.value)}
                  value={title}
                >
                  {[...new Set([...pack.content.title_candidates, title])].map(
                    (t) => (
                      <option key={t}>{t}</option>
                    ),
                  )}
                </select>
              </label>
              <label>
                Chosen title
                <input
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  maxLength={100}
                  required
                />
              </label>
              <label>
                Description
                <textarea
                  name="description"
                  rows={7}
                  defaultValue={pack.content.description}
                  required
                />
              </label>
              <label>
                Artist, song & production credits
                <textarea
                  name="credits"
                  minLength={5}
                  defaultValue={pack.content.credits}
                  required
                />
              </label>
              <label>
                Tags (comma separated)
                <input
                  name="tags"
                  defaultValue={pack.content.tags.join(", ")}
                />
              </label>
              <div className="thumbnail-grid">
                {pack.content.thumbnail_asset_ids.map((id, i) => (
                  <label className="thumbnail-option" key={id}>
                    <img
                      src={thumbUrl(pack.id, id)}
                      alt={`Thumbnail candidate ${i + 1}`}
                    />
                    <span>
                      <input
                        name="thumbnail"
                        type="radio"
                        value={id}
                        defaultChecked={
                          pack.content.selected_thumbnail_id === id
                        }
                      />{" "}
                      Select thumbnail {i + 1}
                    </span>
                  </label>
                ))}
              </div>
              <div className="form-row">
                <label>
                  Metadata language
                  <select name="language" defaultValue={pack.content.language}>
                    <option value="en">English</option>
                    <option value="te">Telugu</option>
                    <option value="ta">Tamil</option>
                    <option value="hi">Hindi</option>
                  </select>
                </label>
                <label>
                  Playlist recommendation
                  <input
                    name="playlist"
                    defaultValue={pack.content.playlist_recommendation}
                  />
                </label>
                <label>
                  Series
                  <input name="series" defaultValue={pack.content.series} />
                </label>
                <label>
                  Episode
                  <input name="episode" defaultValue={pack.content.episode} />
                </label>
              </div>
              <details>
                <summary>Review subtitle cues</summary>
                <p>
                  JSON cues use start/end seconds and text, ordered without
                  overlaps. These are timing-preserving cues from the edit; no
                  automatic transcription ran.
                </p>
                <label>
                  Caption cues JSON
                  <textarea
                    name="captions"
                    rows={8}
                    defaultValue={JSON.stringify(
                      pack.content.captions,
                      null,
                      2,
                    )}
                    required
                  />
                </label>
              </details>
              <label className="check-label">
                <input
                  name="synthetic"
                  type="checkbox"
                  defaultChecked={pack.content.contains_synthetic_media}
                />
                Disclose realistic altered/synthetic content or AI-generated
                music
              </label>
              <label className="check-label">
                <input
                  name="kids"
                  type="checkbox"
                  defaultChecked={pack.content.made_for_kids}
                />
                This content is made for kids
              </label>
              <label>
                Rights and licensing evidence
                <textarea
                  name="rights"
                  minLength={10}
                  defaultValue={pack.content.rights_evidence}
                  required
                />
              </label>
              <label>
                Disclosure review note
                <textarea
                  name="disclosure"
                  minLength={5}
                  defaultValue={pack.content.disclosure_note}
                  required
                />
              </label>
              <p>
                <a
                  href="https://support.google.com/youtube/answer/14328491"
                  target="_blank"
                  rel="noreferrer"
                >
                  YouTube disclosure policy
                </a>{" "}
                ·{" "}
                <a
                  href="https://support.google.com/youtube/answer/1311392"
                  target="_blank"
                  rel="noreferrer"
                >
                  Monetization policy
                </a>
                . Eligibility and absence of claims are not guaranteed.
              </p>
              <Button disabled={change.isPending}>
                Save new editorial version
              </Button>
            </form>
            <div className="direction-actions">
              <Button
                variant="outline"
                onClick={() =>
                  downloadFile(
                    `/youtube/packages/${pack.id}/download`,
                    `youtube-package-v${pack.version}.zip`,
                  ).catch(setError)
                }
              >
                Download editorial package ZIP
              </Button>
              <p>
                The ZIP contains metadata, thumbnails, captions and reports.
                Download the approved final video separately from Finishing.
              </p>
            </div>
            {pack.status === "draft" && (
              <form
                onSubmit={(e) => {
                  e.preventDefault();
                  mutate(`/youtube/packages/${pack.id}/approve`, {
                    rights_reviewed: true,
                    disclosure_reviewed: true,
                    accurate_metadata_thumbnails: true,
                    captions_credits_reviewed: true,
                    note: new FormData(e.currentTarget).get("note"),
                  });
                }}
              >
                <h3>Approve saved package v{pack.version}</h3>
                <p>
                  Save edits as a new version before approving. This approval
                  applies to the saved package shown above.
                </p>
                <label className="check-label">
                  <input type="checkbox" required />I checked rights and
                  commercial licensing evidence.
                </label>
                <label className="check-label">
                  <input type="checkbox" required />I checked audience and
                  altered/synthetic disclosure.
                </label>
                <label className="check-label">
                  <input type="checkbox" required />
                  Titles and thumbnails accurately represent the video.
                </label>
                <label className="check-label">
                  <input type="checkbox" required />I checked credits and
                  caption timing.
                </label>
                <label>
                  Editorial approval note
                  <textarea name="note" minLength={10} required />
                </label>
                <Button disabled={change.isPending}>
                  Approve saved publishing package
                </Button>
              </form>
            )}
          </>
        )}
      </section>
      <section className="panel direction-panel">
        <h2>Shorts, song extracts & teasers</h2>
        <p>
          Promotional clips render from the approved final export. Shorts use a
          center crop to 720 × 1280; inspect performers, text, credits and audio
          before approval. YouTube determines classification and rights
          restrictions.
        </p>
        {pack?.content.shorts_suggestions?.map((s, i) => (
          <Button key={i} variant="ghost" onClick={() => setSuggestion(s)}>
            {s.title} · {s.start.toFixed(1)}s
          </Button>
        ))}
        <form
          key={JSON.stringify(suggestion) + selectedFinal}
          onSubmit={(e) => {
            e.preventDefault();
            const f = new FormData(e.currentTarget);
            mutate(`/exports/${selectedFinal}/youtube/clips`, {
              start: Number(f.get("start")),
              duration: Number(f.get("duration")),
              kind: f.get("kind"),
              title: f.get("title"),
            });
          }}
        >
          <div className="form-row">
            <label>
              Clip title
              <input
                name="title"
                required
                maxLength={100}
                defaultValue={suggestion.title}
              />
            </label>
            <label>
              Clip kind
              <select name="kind">
                <option value="short">Short · vertical, up to 180s</option>
                <option value="teaser">Teaser · up to 60s</option>
                <option value="song">Individual song · up to 30 minutes</option>
                <option value="highlight">Highlight · up to 180s</option>
              </select>
            </label>
            <label>
              Clip start (seconds)
              <input
                name="start"
                type="number"
                min="0"
                step="0.001"
                defaultValue={suggestion.start}
                required
              />
            </label>
            <label>
              Clip duration (seconds)
              <input
                name="duration"
                type="number"
                min="1"
                max="1800"
                step="0.001"
                defaultValue={Math.min(suggestion.duration, duration)}
                required
              />
            </label>
          </div>
          <Button disabled={!selectedFinal || change.isPending}>
            Render promotional clip
          </Button>
        </form>
        <div className="media-grid">
          {clips.data?.map((c) => (
            <article className="publish-card" key={c.id}>
              <h3>{c.settings.title}</h3>
              <span className="badge">
                {c.settings.kind} · {c.status}
              </span>
              {c.asset_id && (
                <>
                  <video
                    className="review-video"
                    controls
                    preload="metadata"
                    src={clipUrl(c.id)}
                    aria-label={`Promotional clip ${c.settings.title}`}
                  />
                  <a href={clipUrl(c.id, true)}>Download clip</a>
                  <p>
                    {c.report.width} × {c.report.height} ·{" "}
                    {c.report.duration_seconds.toFixed(2)}s
                  </p>
                </>
              )}
              {c.status === "draft" && (
                <form
                  onSubmit={(e) => {
                    e.preventDefault();
                    mutate(`/youtube/clips/${c.id}/approve`, {
                      framing_audio_rights_reviewed: true,
                      note: new FormData(e.currentTarget).get("note"),
                    });
                  }}
                >
                  <label className="check-label">
                    <input type="checkbox" required />I reviewed framing, audio,
                    text/credits and rights for this exact clip.
                  </label>
                  <label>
                    Clip review note
                    <input name="note" minLength={10} required />
                  </label>
                  <Button disabled={change.isPending}>
                    Approve promotional clip
                  </Button>
                </form>
              )}
            </article>
          ))}
        </div>
        <div className="direction-actions">
          <Button
            variant="ghost"
            disabled={!clipOffset}
            onClick={() => setClipOffset((v) => Math.max(0, v - 24))}
          >
            Newer clips
          </Button>
          <Button
            variant="ghost"
            disabled={(clips.data?.length || 0) < 24}
            onClick={() => setClipOffset((v) => v + 24)}
          >
            Older clips
          </Button>
        </div>
      </section>
      {pack?.status === "approved" && (
        <section className="panel direction-panel">
          <h2>Draft a channel operation</h2>
          <p>
            A draft performs no YouTube writes. Review its exact plan and
            explicitly approve the operation in the release calendar. Uploads
            always begin private; final visibility changes only after processing
            and approved attachments complete.
          </p>
          <form
            onSubmit={(e) => {
              e.preventDefault();
              const f = new FormData(e.currentTarget);
              const schedule = String(f.get("schedule") || "");
              mutate("/youtube/releases", {
                package_id: pack.id,
                channel_id: f.get("channel"),
                clip_id: f.get("clip") || null,
                action: f.get("action"),
                existing_video_id: f.get("video") || null,
                privacy: f.get("privacy"),
                publish_at: schedule ? new Date(schedule).toISOString() : null,
                playlist_id: f.get("playlist") || "",
                include_captions: f.get("captions") === "on",
              });
            }}
          >
            <div className="form-row">
              <label>
                Target authorized channel
                <select name="channel" required>
                  <option value="">Choose channel</option>
                  {channels.data
                    ?.filter((c) => c.status === "connected")
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.title}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                Operation
                <select name="action">
                  <option value="upload">Upload approved video</option>
                  <option value="update">Update an owned existing video</option>
                </select>
              </label>
              <label>
                Existing video ID (updates only)
                <input name="video" />
              </label>
              <label>
                Approved video selection
                <select name="clip">
                  <option value="">Full approved final export</option>
                  {clips.data
                    ?.filter(
                      (c) =>
                        c.status === "approved" &&
                        c.final_export_id === pack.final_export_id,
                    )
                    .map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.settings.title}
                      </option>
                    ))}
                </select>
              </label>
              <label>
                Visibility
                <select name="privacy">
                  <option value="private">Private</option>
                  <option value="unlisted">Unlisted</option>
                  <option value="public">Public</option>
                </select>
              </label>
              <label>
                Schedule public release (local time; private target only)
                <input name="schedule" type="datetime-local" />
              </label>
              <label>
                Owned playlist ID (optional)
                <input name="playlist" />
              </label>
            </div>
            <label className="check-label">
              <input name="captions" type="checkbox" defaultChecked />
              Include approved caption cues where present
            </label>
            <Button disabled={change.isPending}>Create draft release</Button>
          </form>
        </section>
      )}
      <ReleaseList productionId={productionId} channels={channels.data || []} />
    </>
  );
}
