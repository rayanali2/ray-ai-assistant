"use client";

import { RefreshCw } from "lucide-react";
import { useEffect, useState, type FormEvent } from "react";

import { Sheet } from "@/components/sheet";
import { CardDashboardAnalytic } from "@/components/ui/card-dashboard-analytic";
import type { useProviders } from "@/hooks/use-providers";
import { remaining, resetTime, type Limit, type Provider, type Usage } from "@/lib/providers";

const DOTS = 20;

export function UsageSheet({ accounts, onClose }: { accounts: ReturnType<typeof useProviders>; onClose: () => void }) {
  const [usage, setUsage] = useState<Usage | null>(null);
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    void fetch("/api/providers/usage?days=14", { cache: "no-store" })
      .then(async (response) => {
        if (!response.ok) throw new Error();
        setUsage((await response.json()) as Usage);
      })
      .catch(() => setFailed(true));
  }, []);

  const set = accounts.providers.filter((provider) => provider.state !== "not_set_up");
  const reported = set.filter((provider) => provider.reports_limits);
  const manual = set.filter((provider) => !provider.reports_limits && provider.name !== "ollama");
  const spent = usage?.providers.some((provider) => provider.calls > 0) ?? false;

  return (
    <Sheet
      title="Usage"
      onClose={onClose}
      actions={
        <button type="button" className="icon-button" onClick={() => void accounts.refreshLimits()} disabled={accounts.busy === "limits"} aria-label="Check the limits again">
          <RefreshCw data-spinning={accounts.busy === "limits" || undefined} />
        </button>
      }
    >
      {accounts.error !== null && <p role="alert" className="note-error">{accounts.error}</p>}
      <section aria-labelledby="left-heading">
        <h3 id="left-heading">What is left</h3>
        {reported.map((provider) => <Account key={provider.name} provider={provider} />)}
        {manual.length > 0 && (
          <div className="manual">
            <p>Ray cannot read what is left on these accounts. If you look it up, you can note it here.</p>
            {manual.map((provider) => <ManualAccount key={provider.name} provider={provider} save={accounts.setLimit} />)}
          </div>
        )}
      </section>
      <section aria-labelledby="used-heading">
        <h3 id="used-heading">What Ray has used</h3>
        {failed && <p role="alert" className="note-error">Ray could not load its usage records.</p>}
        {usage !== null && !spent && <p className="quiet">Nothing yet. Every request Ray makes is counted here.</p>}
        {usage !== null && spent && (
          <CardDashboardAnalytic usage={usage} labels={Object.fromEntries(accounts.providers.map((p) => [p.name, p.label]))} />
        )}
        {spent && <p className="quiet">Counts come from each provider’s own reply. “Reused” is input served from a provider’s cache, which costs less of your allowance. Use outside Ray only shows in the limits above.</p>}
      </section>
    </Sheet>
  );
}

function Account({ provider }: { provider: Provider }) {
  return (
    <div className="account">
      <h4>{provider.label}</h4>
      {provider.limits.length === 0
        ? <p className="quiet">No reading yet.</p>
        : soonest(provider.limits).map((limit) => <Gauge key={limit.key} limit={limit} />)}
      {provider.allowance !== "" && (
        <p className="quiet">
          {provider.allowance}{" "}
          {provider.allowance_url !== "" && <a href={provider.allowance_url} target="_blank" rel="noreferrer">Details</a>}
        </p>
      )}
    </div>
  );
}

function soonest(limits: Limit[]): Limit[] {
  return [...limits].sort((a, b) => (a.resets_at ?? "~").localeCompare(b.resets_at ?? "~"));
}

function Gauge({ limit }: { limit: Limit }) {
  const left = remaining(limit);
  const on = Math.ceil((left / 100) * DOTS);
  if (limit.expired) {
    return <p className="gauge"><span>{limit.label}</span><em>Has reset since the last reading. Check again to see what is left.</em></p>;
  }
  return (
    <div className="gauge" data-low={left <= 10 || undefined}>
      <span>{limit.label}</span>
      <b>{left}% left</b>
      <div className="gauge-dots" role="meter" aria-valuenow={left} aria-valuemin={0} aria-valuemax={100} aria-label={`${limit.label}, percent left`}>
        {Array.from({ length: DOTS }, (_, dot) => <i key={dot} data-on={dot < on || undefined} />)}
      </div>
      <em>
        {limit.resets_at !== null && `Resets ${resetTime(limit.resets_at)}`}
        {limit.source === "manual" && `${limit.resets_at !== null ? ". " : ""}You entered this ${resetTime(limit.observed_at)}`}
      </em>
    </div>
  );
}

function ManualAccount({ provider, save }: { provider: Provider; save: ReturnType<typeof useProviders>["setLimit"] }) {
  const [editing, setEditing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const form = new FormData(event.currentTarget);
    const resets = String(form.get("resets") ?? "");
    try {
      await save(provider.name, 100 - Number(form.get("left")), resets === "" ? null : new Date(resets).toISOString());
      setEditing(false);
      setError(null);
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not save it.");
    }
  }

  return (
    <div className="account">
      <h4>
        {provider.label}
        {!editing && <button type="button" className="text-button" onClick={() => setEditing(true)}>{provider.limits.length > 0 ? "Change" : "Add a limit"}</button>}
      </h4>
      <p className="quiet">
        {provider.plan}. {provider.allowance}{" "}
        {provider.allowance_url !== "" && <a href={provider.allowance_url} target="_blank" rel="noreferrer">Details</a>}
      </p>
      {provider.limits.map((limit) => <Gauge key={limit.key} limit={limit} />)}
      {editing && (
        <form className="limit-form" onSubmit={(event) => void submit(event)}>
          <label>Percent left<input name="left" type="number" min="0" max="100" required autoFocus /></label>
          <label>Resets<input name="resets" type="datetime-local" /></label>
          <button type="submit" className="button">Save</button>
          <button type="button" className="text-button" onClick={() => setEditing(false)}>Cancel</button>
          {error !== null && <p role="alert" className="note-error">{error}</p>}
        </form>
      )}
    </div>
  );
}
