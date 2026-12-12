import { create } from "zustand";
export const useStudio = create<{
  workspace: string;
  csrf: string;
  sessionExpired: boolean;
  setWorkspace: (v: string) => void;
  setCsrf: (v: string) => void;
  setExpired: (v: boolean) => void;
}>((set) => ({
  workspace: "",
  csrf: "",
  sessionExpired: false,
  setWorkspace: (workspace) => set({ workspace }),
  setCsrf: (csrf) => set({ csrf }),
  setExpired: (sessionExpired) => set({ sessionExpired }),
}));
// Remove credentials left by pre-session local releases.
sessionStorage.removeItem("studio-token");
export type Me = {
  id: string;
  display_name: string;
  email: string;
  provider: string;
  csrf_token: string;
  platform_admin: boolean;
};
export type Workspace = {
  id: string;
  name: string;
  type: string;
  role: string;
};
export type Performer = {
  id: string;
  name: string;
  performer_type: string;
  languages: string[];
  culture: string;
  region: string;
  country?: string;
  ethnicity?: string;
  status: string;
  preview_url?: string | null;
  members: {
    id: string;
    name: string;
    role: string;
    gender?: string;
    age?: number | null;
    performance_mode?: string;
    instruments?: string[];
  }[];
};
export type Job = {
  id: string;
  kind: string;
  queue: string;
  status: string;
  attempts: number;
  result: Record<string, unknown>;
  error: string | null;
  created_at: string;
};
export type Asset = {
  media_type: string;
  id: string;
  logical_key: string;
  checksum: string;
  size: number;
  source: string;
  created_at: string;
};
export type Page<T> = {
  items: T[];
  total: number;
  offset: number;
  limit: number;
};
export async function api<T>(path: string, init: RequestInit = {}): Promise<T> {
  const response = await fetch("/api/v1" + path, {
    ...init,
    headers: {
      "Content-Type": "application/json",
      ...(useStudio.getState().workspace
        ? { "X-Workspace-ID": useStudio.getState().workspace }
        : {}),
      "X-CSRF-Token": useStudio.getState().csrf,
      ...init.headers,
    },
  });
  if (!response.ok) {
    if (response.status === 401) useStudio.getState().setExpired(true);
    const rawText = await response.text().catch(() => "");
    let msg = "";
    try {
      const parsed = rawText ? JSON.parse(rawText) : null;
      const d = parsed?.detail ?? parsed?.message ?? parsed?.error;
      msg = typeof d === "string" ? d : d ? JSON.stringify(d) : "";
    } catch {
      msg = "";
    }
    if (!msg) {
      msg = rawText.trim()
        ? `HTTP ${response.status}: ${rawText.trim().slice(0, 260)}`
        : `HTTP ${response.status} ${response.statusText || "Request failed"}`;
    }
    throw new Error(msg);
  }
  return response.json();
}
export async function downloadAsset(id: string) {
  const r = await fetch(`/api/v1/assets/${id}/download`, {
    headers: { "X-Workspace-ID": useStudio.getState().workspace },
  });
  if (!r.ok) throw new Error("Could not download asset");
  const url = URL.createObjectURL(await r.blob());
  const a = document.createElement("a");
  a.href = url;
  a.download =
    r.headers.get("Content-Disposition")?.match(/filename="([^"\\/]+)"/)?.[1] ||
    `${id}.bin`;
  a.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}
