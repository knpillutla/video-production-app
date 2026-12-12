import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { api } from "../api";
import { Button, ErrorNotice } from "./ui";

export type Budget = {
  limit_microusd: number;
  spent_microusd: number;
  reserved_microusd: number;
};

const usd = (microusd: number) =>
  new Intl.NumberFormat("en-US", {
    style: "currency",
    currency: "USD",
    minimumFractionDigits: 2,
    maximumFractionDigits: 6,
  }).format(microusd / 1e6);

export function WorkspaceBudget({
  requiredMicrousd,
  compact = false,
  onUpdated,
}: {
  requiredMicrousd?: number;
  compact?: boolean;
  onUpdated?: () => void;
}) {
  const cache = useQueryClient();
  const [saved, setSaved] = useState("");
  const [providerBalances, setProviderBalances] = useState<
    Record<string, Record<string, unknown>>
  >({});
  const funds = useQuery({
    queryKey: ["budget"],
    queryFn: () => api<Budget>("/budget"),
  });

  const update = useMutation({
    mutationFn: (limit_microusd: number) =>
      api<Budget>("/budget", {
        method: "PUT",
        body: JSON.stringify({ limit_microusd }),
      }),
    onSuccess: (next) => {
      cache.setQueryData(["budget"], next);
      cache.invalidateQueries({ queryKey: ["budget"] });
      setSaved(`Workspace limit updated to ${usd(next.limit_microusd)}.`);
      onUpdated?.();
    },
  });

  const sync = useMutation({
    mutationFn: () =>
      api<{
        reconciled_count: number;
        budget: Budget;
        provider_balances?: Record<string, Record<string, unknown>>;
      }>("/budget/reconcile", { method: "POST" }),
    onSuccess: (res) => {
      cache.setQueryData(["budget"], res.budget);
      cache.invalidateQueries({ queryKey: ["budget"] });
      cache.invalidateQueries({ queryKey: ["creative-plans"] });
      cache.invalidateQueries({ queryKey: ["creative-plan"] });
      if (res.provider_balances) setProviderBalances(res.provider_balances);
      setSaved(
        res.reconciled_count > 0
          ? `Auto-reconciled ${res.reconciled_count} item(s) and updated balance.`
          : "Balance synced with provider APIs.",
      );
      onUpdated?.();
    },
  });

  const limit = funds.data?.limit_microusd ?? 0;
  const spent = funds.data?.spent_microusd ?? 0;
  const reserved = funds.data?.reserved_microusd ?? 0;
  const available = Math.max(0, limit - spent - reserved);
  const insufficient =
    funds.isSuccess &&
    typeof requiredMicrousd === "number" &&
    requiredMicrousd > available;

  const form = (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        setSaved("");
        const value = Number(new FormData(e.currentTarget).get("limit"));
        update.mutate(Math.round(value * 1e6));
      }}
    >
      <label>
        Workspace limit (USD, administrator)
        <input
          key={limit}
          name="limit"
          type="number"
          min="0"
          max="1000000"
          step="0.01"
          defaultValue={limit / 1e6}
          required
        />
      </label>
      <Button
        variant={compact ? "outline" : "default"}
        disabled={update.isPending}
      >
        Save spending limit
      </Button>
    </form>
  );

  const syncControl = (
    <div style={{ display: "flex", gap: "0.5rem", alignItems: "center", flexWrap: "wrap", marginTop: "0.35rem" }}>
      <Button
        type="button"
        variant="outline"
        disabled={sync.isPending}
        onClick={() => sync.mutate()}
      >
        {sync.isPending ? "Syncing…" : "Sync & auto-reconcile balance"}
      </Button>
      {Object.entries(providerBalances).map(([platform, info]) => (
        <span key={platform} className="badge">
          {platform}:{" "}
          {Object.entries(info)
            .filter(([, v]) => v !== null && v !== undefined)
            .map(([k, v]) => `${k.replaceAll("_", " ")} ${v}`)
            .join(" · ")}
        </span>
      ))}
    </div>
  );

  if (compact) {
    return (
      <div className="workspace-budget-inline">
        <ErrorNotice error={funds.error || update.error || sync.error} />
        {saved && (
          <p role="status" className="success">
            {saved}
          </p>
        )}
        <p>
          Available workspace budget: <strong>{usd(available)}</strong> (Limit{" "}
          {usd(limit)} · Spent {usd(spent)} · Reserved {usd(reserved)})
        </p>
        {syncControl}
        {insufficient && (
          <p role="alert">
            Insufficient workspace budget for this step (needs{" "}
            <strong>{usd(requiredMicrousd)}</strong>). Increase the spending
            limit below before approving.
          </p>
        )}
        <details open={insufficient}>
          <summary>Set workspace spending limit</summary>
          {form}
        </details>
      </div>
    );
  }

  return (
    <section className="panel account-panel">
      <h2>Workspace generation budget</h2>
      <ErrorNotice error={funds.error || update.error || sync.error} />
      {saved && (
        <div role="status" className="success mono">
          {saved}
        </div>
      )}
      <p>
        Available <strong>{usd(available)}</strong> · Limit {usd(limit)} · Spent{" "}
        {usd(spent)} · Reserved {usd(reserved)}
      </p>
      {syncControl}
      {form}
    </section>
  );
}

