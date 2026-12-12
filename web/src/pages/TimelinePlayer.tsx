import { useEffect, useRef } from "react";
import { mediaUrl } from "./Media";
import {
  entryDuration,
  type Entry,
  type MediaClip,
  type Recipe,
} from "../studio-media-types";
function Layer({
  entry,
  clip,
  time,
  playing,
  context,
  opacity,
  audioOnly,
}: {
  entry: Entry;
  clip: MediaClip;
  time: number;
  playing: boolean;
  context: AudioContext | null;
  opacity: number;
  audioOnly: boolean;
}) {
  const ref = useRef<HTMLVideoElement & HTMLAudioElement>(null);
  const graph = useRef<{
    source: MediaElementAudioSourceNode;
    gain: GainNode;
  } | null>(null);
  useEffect(() => {
    const el = ref.current;
    if (!el || !context) return;
    const source = context.createMediaElementSource(el);
    const gain = context.createGain();
    source.connect(gain);
    gain.connect(context.destination);
    graph.current = { source, gain };
    return () => {
      el.pause();
      source.disconnect();
      gain.disconnect();
      graph.current = null;
    };
  }, [clip.id, context]);
  useEffect(() => {
    const el = ref.current;
    if (!el) return;
    const desired =
      entry.source_in + Math.max(0, time - entry.start) * entry.speed;
    if (
      Number.isFinite(el.duration) &&
      Math.abs(el.currentTime - desired) > 0.18
    )
      el.currentTime = Math.min(
        Math.max(0, desired),
        Math.max(0, el.duration - 0.001),
      );
    el.playbackRate = entry.speed;
    el.muted = !context || entry.gain_db <= -60;
    el.volume = 1;
    if (graph.current)
      graph.current.gain.gain.setTargetAtTime(
        entry.gain_db <= -60 ? 0 : 10 ** (entry.gain_db / 20) * opacity,
        context!.currentTime,
        0.02,
      );
    if (playing) el.play().catch(() => {});
    else el.pause();
  }, [time, playing, entry, context, opacity]);
  const style = {
    position: "absolute" as const,
    left: `${entry.x * 100}%`,
    top: `${entry.y * 100}%`,
    width: `${entry.width * 100}%`,
    height: `${entry.height * 100}%`,
    opacity,
    filter: `brightness(${1 + entry.brightness}) contrast(${entry.contrast}) saturate(${entry.saturation})`,
    objectFit: "contain" as const,
  };
  return clip.kind === "image" ? (
    <img style={style} src={mediaUrl(clip.id)} alt={clip.details.filename} />
  ) : clip.kind === "video" && !audioOnly ? (
    <video
      ref={ref}
      style={style}
      src={mediaUrl(clip.id)}
      preload="auto"
      playsInline
    />
  ) : (
    <audio ref={ref} src={mediaUrl(clip.id)} preload="auto" />
  );
}
export default function TimelinePlayer({
  recipe,
  bank,
  time,
  setTime,
  playing,
  setPlaying,
  context,
}: {
  recipe: Recipe;
  bank: Record<string, MediaClip>;
  time: number;
  setTime: (v: number) => void;
  playing: boolean;
  setPlaying: (v: boolean) => void;
  context: AudioContext | null;
}) {
  const clock = useRef({ started: 0, time: 0 });
  useEffect(() => {
    if (!playing) return;
    clock.current = { started: performance.now(), time };
    let handle = 0;
    const tick = () => {
      const next =
        clock.current.time + (performance.now() - clock.current.started) / 1000;
      if (next >= recipe.duration_seconds) {
        setTime(recipe.duration_seconds);
        setPlaying(false);
        return;
      }
      setTime(next);
      handle = requestAnimationFrame(tick);
    };
    handle = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(handle);
  }, [playing, recipe.duration_seconds]);
  const active = recipe.entries
    .filter((e) => e.start <= time && time < e.start + entryDuration(e))
    .sort(
      (a, b) =>
        recipe.tracks.findIndex((t) => t.id === a.track_id) -
          recipe.tracks.findIndex((t) => t.id === b.track_id) ||
        a.start - b.start,
    );
  return (
    <div
      className="timeline-player"
      style={{ aspectRatio: recipe.aspect.replace(":", "/") }}
      aria-label="Nondestructive proxy timeline preview"
    >
      {active.map((e) => {
        const track = recipe.tracks.find((t) => t.id === e.track_id);
        if (!track || track.muted) return null;
        let opacity = e.opacity;
        if (e.transition !== "cut" && e.transition_seconds > 0)
          opacity *= Math.max(
            0,
            Math.min(
              1,
              (time - e.start) / e.transition_seconds,
              (e.start + entryDuration(e) - time) / e.transition_seconds,
            ),
          );
        if (e.clip_id && bank[e.clip_id])
          return (
            <Layer
              key={e.id + "-" + e.clip_id}
              entry={e}
              clip={bank[e.clip_id]}
              time={time}
              playing={playing}
              context={context}
              opacity={opacity}
              audioOnly={track.kind === "audio"}
            />
          );
        return (
          <div
            key={e.id}
            className="timeline-text-layer"
            style={{
              left: `${e.x * 100}%`,
              top: `${e.y * 100}%`,
              width: `${e.width * 100}%`,
              height: `${e.height * 100}%`,
              opacity,
              color: e.color,
              fontSize: `${(e.font_size / 1080) * 100}cqh`,
            }}
          >
            {e.text}
          </div>
        );
      })}
    </div>
  );
}
