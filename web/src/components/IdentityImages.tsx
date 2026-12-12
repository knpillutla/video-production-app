import { useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api, useStudio } from "../api";
import { Button, ErrorNotice } from "./ui";
import { OUTFIT_STYLE_OPTIONS } from "./InstrumentPicker";

type Plan = {
  id: string;
  status: string;
  identity_id: string | null;
  group_asset_id: string | null;
  estimate_microusd: number;
  error: string | null;
  provider: { platform: string; model: string };
  payload: {
    resolved_style?: string;
    quality?: string;
    image_estimates_microusd?: number[];
    character_count: number;
    image_count: number;
    solo_portrait_only?: boolean;
    unit_estimate_microusd: number;
    cost_note: string;
    request: { performance_style: string; instructions: string };
    context: {
      language_names: string[];
      culture: string;
      region: string;
      artist_instructions: string;
    };
    members: {
      member_id: string;
      name: string;
      role: string;
      instruments: string[];
    }[];
  };
  checkpoint: { completed?: { index: number; asset_id: string }[] };
};
const usd = (value: number) =>
  new Intl.NumberFormat("en-US", { style: "currency", currency: "USD", maximumFractionDigits: 4 }).format(
    value / 1e6,
  );

function MainImage({ plan }: { plan: Plan }) {
  const workspace = useStudio((s) => s.workspace);
  const [url, setUrl] = useState("");
  const [error, setError] = useState<unknown>();
  useEffect(() => {
    const controller = new AbortController();
    let local = "";
    fetch(`/api/v1/identity-image-plans/${plan.id}/preview`, {
      headers: { "X-Workspace-ID": workspace },
      signal: controller.signal,
    })
      .then((response) => {
        if (!response.ok) throw new Error("Main session preview unavailable");
        return response.blob();
      })
      .then((blob) => {
        local = URL.createObjectURL(blob);
        setUrl(local);
      })
      .catch((error) => {
        if (error.name !== "AbortError") setError(error);
      });
    return () => {
      controller.abort();
      if (local) URL.revokeObjectURL(local);
    };
  }, [plan.id, plan.group_asset_id, workspace]);
  return (
    <>
      <ErrorNotice error={error} />
      {url && (
        <img
          className="band-group-image"
          src={url}
          alt="Generated main jam-session image — review every character"
        />
      )}
    </>
  );
}

export function IdentityImages({
  performerId,
  count,
  locked,
  onUpdated,
  onBusy,
}: {
  performerId: string;
  count: number;
  locked: boolean;
  onUpdated: () => void;
  onBusy: (busy: boolean) => void;
}) {
  const cache = useQueryClient();
  const [offset, setOffset] = useState(0);
  const plans = useQuery({
    queryKey: ["identity-image-plans", performerId, offset],
    queryFn: () =>
      api<Plan[]>(`/performers/${performerId}/image-plans?offset=${offset}`),
    refetchInterval: 2000,
  });
  const funds = useQuery({
    queryKey: ["budget"],
    queryFn: () =>
      api<{
        limit_microusd: number;
        spent_microusd: number;
        reserved_microusd: number;
      }>("/budget"),
    refetchInterval: 5000,
  });
  const update = useMutation({
    mutationFn: ({
      path,
      body,
      method = "POST",
    }: {
      path: string;
      body: unknown;
      method?: string;
    }) =>
      api(path, {
        method,
        headers: { "Idempotency-Key": crypto.randomUUID() },
        body: JSON.stringify(body),
      }),
    onSuccess: () => {
      cache.invalidateQueries({
        queryKey: ["identity-image-plans", performerId],
      });
      cache.invalidateQueries({ queryKey: ["budget"] });
      onUpdated();
    },
  });
  const progress =
    plans.data
      ?.map(
        (row) =>
          `${row.id}:${row.status}:${row.checkpoint.completed?.length || 0}`,
      )
      .join(";") || "";
  useEffect(() => {
    if (progress) onUpdated();
    onBusy(
      !!plans.data?.some((row) => ["approved", "running"].includes(row.status)),
    );
  }, [progress]);
  const available = funds.data
    ? funds.data.limit_microusd -
      funds.data.spent_microusd -
      funds.data.reserved_microusd
    : 0;
  return (
    <section className="panel account-panel">
      <h2>
        {count === 1
          ? "Generate character image"
          : "Generate band & character images"}
      </h2>
      <p>
        {count === 1
          ? "Plan the character portrait here, review the cost, then approve generation: one individual master portrait (no jam-session group image). Your saved language, culture, gender and creative instructions are included."
          : "Creating a band saves its details. Plan the images here, review the cost, then approve generation: one main jam-session image and one individual portrait per character. Your saved language, culture and creative instructions are included."}
      </p>
      {!locked && (
        <form
          className="artist-form"
          onSubmit={(event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            setOffset(0);
            update.mutate({
              path: `/performers/${performerId}/image-plans`,
              body: {
                performance_style: form.get("style"),
                outfit_style: form.get("outfit_style"),
                instructions: form.get("instructions"),
              },
            });
          }}
        >
          <label>
            Session / song style
            <select name="style">
              {[
                "auto",
                "casual",
                "concert",
                "soulful",
                "romantic",
                "melody",
                "folk",
                "devotional",
                "energetic",
              ].map((style) => (
                <option key={style} value={style}>
                  {style === "auto" ? "From band instructions" : style}
                </option>
              ))}
            </select>
          </label>
          <label>
            Outfit style
            <select name="outfit_style" defaultValue="auto">
              {OUTFIT_STYLE_OPTIONS.map((o) => (
                <option key={o.value} value={o.value}>
                  {o.label}
                </option>
              ))}
            </select>
          </label>
          <label>
            Additional image instructions
            <textarea
              name="instructions"
              maxLength={6000}
              rows={3}
              placeholder="Clothing, setting, seating, mood or individual character details…"
            />
          </label>
          <Button
            disabled={
              update.isPending ||
              !count ||
              Boolean(
                plans.data?.some((p) =>
                  ["approved", "running"].includes(p.status),
                ),
              )
            }
          >
            {plans.data?.some((p) => ["approved", "running"].includes(p.status))
              ? "Image generation in progress..."
              : count === 1
                ? "Plan character portrait"
                : `Plan band images · ${count} characters`}
          </Button>
          <small>
            Planning makes no paid requests. Save any member-role or instrument
            changes before planning. Up to 16 characters per group image.
          </small>
        </form>
      )}
      {locked && (
        <p>
          Your identity is approved. Use a production's image generation to make
          new session scenes with these fixed characters.
        </p>
      )}
      <ErrorNotice error={plans.error || funds.error || update.error} />
      <p>
        Available workspace budget: <strong>{usd(available)}</strong>
      </p>
      <details>
        <summary>Set workspace spending limit</summary>
        <form
          onSubmit={(event) => {
            event.preventDefault();
            const form = new FormData(event.currentTarget);
            update.mutate({
              path: "/budget",
              method: "PUT",
              body: {
                limit_microusd: Math.round(Number(form.get("limit")) * 1e6),
              },
            });
          }}
        >
          <label>
            Workspace limit (USD)
            <input
              key={funds.data?.limit_microusd}
              type="number"
              name="limit"
              min={0}
              step="0.01"
              defaultValue={(funds.data?.limit_microusd || 0) / 1e6}
              required
            />
          </label>
          <Button variant="outline" disabled={update.isPending}>
            Save spending limit
          </Button>
        </form>
      </details>
      {plans.data?.filter((plan) => plan.status !== "superseded").map((plan) => (
        <article className="publish-card" key={plan.id}>
          <h3>
            {plan.payload.character_count} characters ·{" "}
            {plan.payload.image_count} images
          </h3>
          <span className="badge">{plan.status.replaceAll("_", " ")}</span>
          <p>
            {plan.payload.resolved_style ||
              plan.payload.request.performance_style}{" "}
            · {plan.payload.context.language_names.join(" / ")} ·{" "}
            {plan.payload.context.culture || "No culture specified"} ·{" "}
            {plan.payload.context.region}
          </p>
          <details>
            <summary>Review creative instructions</summary>
            <p>
              {plan.payload.context.artist_instructions ||
                "No saved artist instructions"}
            </p>
            <p>
              {plan.payload.request.instructions ||
                "No extra session instructions"}
            </p>
          </details>
          {plan.payload.solo_portrait_only ? (
            <>
              <p>1 individual character master portrait.</p>
              <p>
                Portrait {usd(plan.estimate_microusd)} ={" "}
                <strong>Budget reserve {usd(plan.estimate_microusd)}</strong>
              </p>
            </>
          ) : (
            <>
              <p>
                1 main jam-session image + {plan.payload.character_count}{" "}
                individual character portraits.
              </p>
              <p>
                Main image{" "}
                {usd(
                  plan.payload.image_estimates_microusd?.[0] ??
                    plan.payload.unit_estimate_microusd,
                )}{" "}
                + portraits{" "}
                {usd(
                  plan.payload.unit_estimate_microusd *
                    plan.payload.character_count,
                )}{" "}
                = <strong>Budget reserve {usd(plan.estimate_microusd)}</strong>
              </p>
            </>
          )}
          <small>
            {plan.provider.platform} · {plan.provider.model} · {plan.payload.quality || "high quality"}
          </small>
          <p>{plan.payload.cost_note}</p>
          <details>
            <summary>Review characters and positions</summary>
            <ol>
              {plan.payload.members.map((member) => (
                <li key={member.member_id}>
                  {member.name} · {member.role} ·{" "}
                  {member.instruments.join(", ") ||
                    "Instruments not set — refine member details if needed"}
                </li>
              ))}
            </ol>
          </details>
          {plan.error && <p role="alert">{plan.error}</p>}
          {plan.status === "proposed" && !locked && (
            <form
              onSubmit={(event) => {
                event.preventDefault();
                update.mutate({
                  path: `/identity-image-plans/${plan.id}/approve`,
                  body: {
                    acknowledge_paid_operation: true,
                    acknowledge_external_transfer: true,
                    fictional_character_rights_reviewed: true,
                  },
                });
              }}
            >
              <label>
                <input type="checkbox" required />I approve the displayed paid
                image-generation plan.
              </label>
              <label>
                <input type="checkbox" required />I approve sending the band
                details and generated main image to this provider for character
                portraits.
              </label>
              <label>
                <input type="checkbox" required />I reviewed the
                fictional-character instructions and rights.
              </label>
              <Button
                disabled={
                  update.isPending || available < plan.estimate_microusd
                }
              >
                Approve & create images
              </Button>
              {available < plan.estimate_microusd && (
                <p>
                  Increase the workspace spending limit above before approving.
                </p>
              )}
            </form>
          )}
          {["approved", "running"].includes(plan.status) && (
            <div
              role="status"
              style={{
                display: "grid",
                gap: "0.35rem",
                padding: "0.75rem",
                borderRadius: "8px",
                background: "var(--surface-2, #f5f5f0)",
                margin: "0.5rem 0",
              }}
            >
              <strong>
                Generating image{" "}
                {Math.min(
                  (plan.checkpoint.completed?.length || 0) + 1,
                  plan.payload.image_count,
                )}{" "}
                of {plan.payload.image_count}...
              </strong>
              <progress
                max={plan.payload.image_count}
                value={plan.checkpoint.completed?.length || undefined}
                style={{ width: "100%", height: "12px" }}
              />
              <small>
                Checking provider status automatically every few seconds. The
                generated image will appear right here as soon as it is ready.
              </small>
            </div>
          )}
          {plan.status !== "proposed" &&
            !["approved", "running"].includes(plan.status) && (
              <p>
                {plan.checkpoint.completed?.length || 0} /{" "}
                {plan.payload.image_count} images ready. Portraits appear in the
                identity version below.
              </p>
            )}
          {plan.group_asset_id && <MainImage plan={plan} />}
          {plan.status === "needs_review" && (
            <p>
              {plan.payload.solo_portrait_only
                ? "Character portrait is ready. Review it above and in the Identity version section below, then approve the identity."
                : "Images are ready. Check every portrait against the main image, refine member roles/instruments if needed, then approve the identity below. Matching is not guaranteed automatically."}
            </p>
          )}
          {plan.status === "needs_reconciliation" && (
            <div style={{ display: "flex", gap: "0.5rem", flexWrap: "wrap" }}>
              <Button
                variant="outline"
                disabled={update.isPending}
                onClick={() =>
                  update.mutate({
                    path: `/identity-image-plans/${plan.id}/resume`,
                    body: {},
                  })
                }
              >
                Resume approved images from saved response
              </Button>
              <Button
                variant="outline"
                disabled={update.isPending}
                onClick={() =>
                  update.mutate({
                    path: "/budget/reconcile",
                    body: {},
                  })
                }
              >
                Auto-reconcile balance
              </Button>
            </div>
          )}
        </article>
      ))}
      <div className="direction-actions">
        <Button
          variant="ghost"
          disabled={!offset}
          onClick={() => setOffset((value) => Math.max(0, value - 12))}
        >
          Newer image plans
        </Button>
        <Button
          variant="ghost"
          disabled={(plans.data?.length || 0) < 12}
          onClick={() => setOffset((value) => value + 12)}
        >
          Older image plans
        </Button>
      </div>
    </section>
  );
}
