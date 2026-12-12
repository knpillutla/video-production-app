import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { CheckCircle2, Sparkles, Trash2 } from "lucide-react";
import { api } from "../api";
import { Button, ErrorNotice } from "./ui";

export type PerformerLora = {
  id: string;
  performer_id: string;
  status: string;
  base_model: "z-image-turbo" | "flux-dev" | string;
  trigger_word: string;
  lora_url: string;
  steps: number;
  image_count: number;
  estimate_microusd: number;
  actual_microusd: number;
  error: string | null;
  created_at: string;
};

const MODEL_LABELS: Record<string, string> = {
  "z-image-turbo": "Z-Image Turbo ($0.01/img)",
  "flux-dev": "Flux Dev ($0.035/img)",
};

export function ArtistLora({ performerId }: { performerId: string }) {
  const client = useQueryClient();
  const [baseModel, setBaseModel] = useState<"z-image-turbo" | "flux-dev">(
    "z-image-turbo"
  );

  const loras = useQuery({
    queryKey: ["performer-loras", performerId],
    queryFn: () => api<PerformerLora[]>(`/performers/${performerId}/loras`),
    enabled: !!performerId,
    refetchInterval: (q) =>
      q.state.data?.some((l) => l.status === "running") ? 5000 : false,
  });

  const train = useMutation({
    mutationFn: () =>
      api<PerformerLora>(`/performers/${performerId}/loras/train`, {
        method: "POST",
        body: JSON.stringify({ base_model: baseModel }),
      }),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["performer-loras", performerId] });
      client.invalidateQueries({ queryKey: ["budget"] });
    },
  });

  const remove = useMutation({
    mutationFn: (loraId: string) =>
      api(`/loras/${loraId}`, { method: "DELETE" }),
    onSuccess: () => {
      client.invalidateQueries({ queryKey: ["performer-loras", performerId] });
      client.invalidateQueries({ queryKey: ["budget"] });
    },
  });

  const rows = loras.data ?? [];
  const activeReady = rows.find((l) => l.status === "ready");
  const isRunning = rows.some((l) => l.status === "running");

  return (
    <section className="panel account-panel">
      <div className="section-heading">
        <h2>Character LoRA (face consistency)</h2>
        {activeReady && (
          <span
            className="badge"
            style={{
              background: "rgba(34, 139, 34, 0.14)",
              color: "#1b5e20",
              display: "inline-flex",
              alignItems: "center",
              gap: "0.3rem",
            }}
          >
            <CheckCircle2 size={13} />
            LoRA ready
          </span>
        )}
      </div>
      <p>
        Train a reusable Character LoRA once (~$2.00, 2-4 min) from this artist&apos;s
        saved portrait(s). Every solo image generated with a{" "}
        <strong>Z-Image Turbo LoRA</strong> costs only <strong>~$0.01/image</strong>{" "}
        with zero extra LoRA fee.
      </p>

      <div style={{ display: "flex", gap: "0.65rem", alignItems: "center", flexWrap: "wrap" }}>
        <select
          aria-label="LoRA base model"
          value={baseModel}
          disabled={train.isPending || isRunning}
          onChange={(e) =>
            setBaseModel(e.target.value as "z-image-turbo" | "flux-dev")
          }
          style={{
            padding: "0.48rem 0.7rem",
            borderRadius: "8px",
            border: "1px solid var(--line, rgba(0,0,0,0.18))",
            background: "var(--panel, #fff)",
            fontSize: "0.88rem",
          }}
        >
          <option value="z-image-turbo">
            Z-Image Turbo LoRA — $0.01/image (Recommended)
          </option>
          <option value="flux-dev">
            Flux Dev LoRA — $0.035/image
          </option>
        </select>

        <Button
          disabled={train.isPending || isRunning}
          onClick={() => train.mutate()}
        >
          <Sparkles size={15} />
          {isRunning
            ? "Training Character LoRA..."
            : activeReady
              ? "Retrain Character LoRA ($2.00)"
              : "Train Character LoRA ($2.00)"}
        </Button>
        {activeReady && (
          <small className="muted">
            Trigger word: <code className="mono">{activeReady.trigger_word}</code>{" "}
            &middot; {MODEL_LABELS[activeReady.base_model] ?? activeReady.base_model}{" "}
            &middot; {activeReady.steps} steps &middot; {activeReady.image_count}{" "}
            reference image(s)
          </small>
        )}
      </div>

      <ErrorNotice error={train.error || remove.error} />

      {isRunning && (
        <div
          style={{
            marginTop: "0.75rem",
            padding: "0.75rem",
            borderRadius: "8px",
            background: "rgba(0,0,0,0.035)",
            display: "flex",
            flexDirection: "column",
            gap: "0.4rem",
          }}
        >
          <strong>
            Training {MODEL_LABELS[baseModel] ?? baseModel} LoRA on fal.ai (1000 steps, ~2-4 min)...
          </strong>
          <progress style={{ width: "100%" }} />
          <small className="muted">
            You can keep working in other tabs. Status updates automatically.
          </small>
        </div>
      )}

      {rows.length > 0 && (
        <div style={{ marginTop: "0.75rem", display: "grid", gap: "0.5rem" }}>
          {rows.map((lora) => (
            <div
              key={lora.id}
              style={{
                display: "flex",
                justifyContent: "space-between",
                alignItems: "center",
                gap: "0.75rem",
                padding: "0.55rem 0.75rem",
                border: "1px solid var(--line, rgba(0,0,0,0.1))",
                borderRadius: "8px",
                fontSize: "0.86rem",
              }}
            >
              <div style={{ display: "grid", gap: "0.15rem" }}>
                <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap" }}>
                  <strong className="mono">{lora.trigger_word}</strong>
                  <span className="badge">{lora.status}</span>
                  <span className="badge">
                    {MODEL_LABELS[lora.base_model] ?? lora.base_model}
                  </span>
                  <small className="muted">
                    {lora.steps} steps &middot; {lora.image_count} img(s)
                  </small>
                </div>
                {lora.error && (
                  <small style={{ color: "crimson" }}>{lora.error}</small>
                )}
              </div>
              <Button
                variant="outline"
                disabled={remove.isPending}
                onClick={() => remove.mutate(lora.id)}
                title="Delete LoRA record"
              >
                <Trash2 size={14} />
              </Button>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
