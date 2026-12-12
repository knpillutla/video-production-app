export type MediaClip = {
  id: string;
  production_id: string;
  kind: "image" | "video" | "audio";
  origin: string;
  status: string;
  asset_id: string | null;
  proxy_asset_id: string | null;
  poster_asset_id: string | null;
  details: {
    filename: string;
    camera_label?: string;
    license_evidence?: string;
    venue_release?: string;
    performer_release?: string;
    capture_notes?: string;
    resolution_origin?: string;
    generation_role?: string;
    member_ids?: string[];
    report?: {
      duration_seconds: number;
      width?: number;
      height?: number;
      fps?: number;
      has_audio: boolean;
      waveform: number[];
      embedded_timecode?: string;
    };
  };
};
export type Track = {
  id: string;
  name: string;
  kind: "video" | "audio" | "overlay" | "text" | "subtitle";
  muted: boolean;
};
export type Entry = {
  id: string;
  track_id: string;
  clip_id: string | null;
  start: number;
  source_in: number;
  source_out: number;
  speed: number;
  gain_db: number;
  opacity: number;
  x: number;
  y: number;
  width: number;
  height: number;
  brightness: number;
  contrast: number;
  saturation: number;
  transition: "cut" | "fade" | "dissolve";
  transition_seconds: number;
  text: string;
  color: string;
  font_size: number;
};
export type Marker = {
  seconds: number;
  kind: "scene" | "song" | "chapter";
  label: string;
};
export type Recipe = {
  duration_seconds: number;
  fps: 24 | 25 | 30;
  aspect: "16:9" | "9:16";
  target_resolution: "1080p" | "2160p";
  tracks: Track[];
  entries: Entry[];
  markers: Marker[];
  notes: string;
};
export type Edit = {
  id: string;
  version: number;
  status: string;
  content: Recipe;
  media?: Record<string, MediaClip>;
};
export const entryDuration = (e: Entry) =>
  (e.source_out - e.source_in) / (e.speed || 1);
export function emptyRecipe(): Recipe {
  return {
    duration_seconds: 180,
    fps: 25,
    aspect: "16:9",
    target_resolution: "1080p",
    tracks: [
      { id: crypto.randomUUID(), name: "Picture", kind: "video", muted: false },
      {
        id: crypto.randomUUID(),
        name: "Master audio",
        kind: "audio",
        muted: false,
      },
    ],
    entries: [],
    markers: [],
    notes: "",
  };
}
export function newEntry(
  track: string,
  clip: string | null,
  start: number,
  duration: number,
): Entry {
  return {
    id: crypto.randomUUID(),
    track_id: track,
    clip_id: clip,
    start,
    source_in: 0,
    source_out: duration,
    speed: 1,
    gain_db: 0,
    opacity: 1,
    x: 0,
    y: 0,
    width: 1,
    height: 1,
    brightness: 0,
    contrast: 1,
    saturation: 1,
    transition: "cut",
    transition_seconds: 0,
    text: "",
    color: "#ffffff",
    font_size: 48,
  };
}
