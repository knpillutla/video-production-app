import type { SceneValues } from "./SceneFields";
import { useQuery } from "@tanstack/react-query";
import { api } from "../api";
export type CreativeContext = {
  plan: {
    id: string;
    lyrics_document_id: string;
    effective: {
      lyrics_brief: string;
      music_brief: string;
      image_brief: string;
    };
    selection: SceneValues & {
      vfx_preset?: string;
      vfx_intensity?: string;
      camera_motion?: string;
      image_transition?: string;
      theme: string;
      subject: string;
      world: string;
      genre: string;
      mood: string;
      culture: string;
      composer_style: string;
      image_style: string;
      image_count: number;
      visual_grandeur: string;
      resolution: string;
      target_duration_seconds: number;
    };
  } | null;
  approved_lyrics_version_id: string | null;
};
export function useCreativeContext(songId: string) {
  return useQuery({
    queryKey: ["creative-context", songId],
    queryFn: () => api<CreativeContext>(`/songs/${songId}/creative-context`),
    refetchInterval: 5000,
  });
}
