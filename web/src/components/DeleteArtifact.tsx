import { useState } from "react";
import { useQuery, useMutation, useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { Trash2 } from "lucide-react";
import { api } from "../api";
import { Button, Dialog, ErrorNotice } from "./ui";

type Preview = {
  name: string;
  counts: Record<string, number>;
  files: number;
  bytes: number;
  running_jobs: string[];
  note: string;
};

export function DeleteArtifact({
  kind,
  id,
  redirect,
  onDeleted,
  compact = false,
}: {
  kind: "artists" | "albums" | "songs" | "videos" | "song-videos";
  id: string;
  redirect?: string;
  onDeleted?: () => void;
  compact?: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const cache = useQueryClient();
  const nav = useNavigate();
  const preview = useQuery({
    queryKey: ["delete-preview", kind, id],
    queryFn: () => api<Preview>(`/artifacts/${kind}/${id}/deletion-preview`),
    enabled: open,
    staleTime: 0,
  });
  const remove = useMutation({
    mutationFn: () =>
      api<{ status: string; error: string | null }>(
        `/artifacts/${kind}/${id}`,
        { method: "DELETE", body: JSON.stringify({ confirm_name: name }) },
      ),
    onSuccess: (result) => {
      cache.invalidateQueries({
        predicate: (query) =>
          !["me", "auth", "workspaces", "current-user"].includes(
            String(query.queryKey[0]),
          ),
      });
      setOpen(false);
      onDeleted?.();
      if (redirect) nav(redirect);
      if (result.status !== "succeeded") nav("/model-inputs");
    },
  });

  const label =
    kind === "artists"
      ? "artist"
      : kind === "albums"
        ? "album"
        : kind === "videos" || kind === "song-videos"
          ? "video"
          : "song";

  return (
    <>
      {compact ? (
        <button
          type="button"
          title={`Delete ${label}`}
          aria-label={`Delete ${label}`}
          onClick={(e) => {
            e.stopPropagation();
            setName("");
            setOpen(true);
            preview.refetch();
          }}
          style={{
            border: "none",
            background: "transparent",
            padding: "0.35rem",
            borderRadius: "6px",
            cursor: "pointer",
            opacity: 0.55,
            color: "inherit",
            alignSelf: "flex-start",
          }}
        >
          <Trash2 size={15} />
        </button>
      ) : (
        <Button
          variant="outline"
          onClick={() => {
            setName("");
            setOpen(true);
            preview.refetch();
          }}
        >
          Delete {label}
        </Button>
      )}
      <Dialog
        open={open}
        onOpenChange={setOpen}
        title="Delete artifact and dependencies"
        description="Review what will be permanently removed before confirming."
      >
        <ErrorNotice error={preview.error || remove.error} />
        {preview.data && (
          <>
            <strong>{preview.data.name}</strong>
            <ul>
              {Object.entries(preview.data.counts).map(([key, count]) => (
                <li key={key}>
                  {key.replaceAll("_", " ")}: {count}
                </li>
              ))}
            </ul>
            <p>
              {preview.data.files} media/input files ·{" "}
              {(preview.data.bytes / 1024 / 1024).toFixed(2)} MiB of registered
              media
            </p>
            <p>{preview.data.note}</p>
            <form
              onSubmit={(e) => {
                e.preventDefault();
                remove.mutate();
              }}
            >
              <label>
                Type the exact name to delete
                <input
                  value={name}
                  onChange={(e) => setName(e.target.value)}
                  autoComplete="off"
                />
              </label>
              <Button
                disabled={remove.isPending || name !== preview.data.name}
              >
                Permanently delete all dependencies
              </Button>
            </form>
          </>
        )}
      </Dialog>
    </>
  );
}
