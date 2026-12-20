"use client";

import { useEffect, useState } from "react";

import { Panel } from "@/components/panel";
import type { components } from "@/lib/api-types";
import type { Provider } from "@/lib/providers";

type Policy = components["schemas"]["Policy"];
type Route = components["schemas"]["Route"];
type Effort = NonNullable<Route["effort"]>;

const KINDS: Record<string, string> = {
  chat: "Conversation",
  act: "Using apps on this Mac",
  plan: "Planning",
  design: "Hard design and debugging",
  code: "Implementation",
  repair: "Fixing Ray",
  research: "Live research",
};
const EFFORTS: Effort[] = ["low", "medium", "high", "xhigh"];
const FIELD = "rounded border border-hud-border bg-hud-bg px-2 py-1 text-sm text-hud-text";

/** Who does which kind of work, and what is kept back. Naming someone always wins over this. */
export function PolicyPanel() {
  const [policy, setPolicy] = useState<Policy | null>(null);
  const [providers, setProviders] = useState<Provider[]>([]);
  const [note, setNote] = useState("");

  useEffect(() => {
    const read = async (path: string) => {
      const response = await fetch(path, { cache: "no-store" }).catch(() => null);
      return response?.ok ? ((await response.json()) as unknown) : null;
    };
    void read("/api/policy").then((rules) => setPolicy(rules as Policy | null));
    void read("/api/providers").then((accounts) =>
      setProviders(((accounts ?? []) as Provider[]).filter((provider) => provider.state !== "not_set_up")),
    );
  }, []);

  if (policy === null) return null;
  const routes = (policy.routes ?? {}) as Record<string, Route | undefined>;
  const reserves = policy.reserves ?? {};
  const alternates = policy.alternates ?? {};

  async function save(change: Partial<Policy>) {
    if (policy === null) return;
    const before = policy;
    const next = { ...before, ...change };
    setPolicy(next);
    const response = await fetch("/api/policy", {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(next),
    }).catch(() => null);
    if (response?.ok) return setNote("Saved.");
    const problem = (await response?.json().catch(() => null)) as { detail?: unknown } | null;
    setPolicy(before);
    setNote(typeof problem?.detail === "string" ? problem.detail : "That could not be saved.");
  }

  const change = (kind: string, route: Route | undefined) => void save({ routes: { ...routes, [kind]: route } as Policy["routes"] });

  return (
    <Panel title="Who does what">
      <p className="mb-4 text-sm text-hud-muted">Ray follows this unless you name someone, choose one on the main screen, or set a preference for a workspace.</p>
      <ul className="space-y-2">
        {Object.entries(KINDS).map(([kind, label]) => {
          const route = routes[kind];
          return (
            <li key={kind} className="flex flex-wrap items-center gap-2">
              <span className="w-52 text-sm text-hud-text">{label}</span>
              <select
                className={FIELD}
                aria-label={`${label}: who`}
                value={route?.provider ?? ""}
                onChange={(event) => change(kind, event.target.value === "" ? undefined : { provider: event.target.value, model: "", effort: route?.effort ?? "low" })}
              >
                {kind === "chat" && <option value="">Ray&apos;s usual provider</option>}
                {providers.map((provider) => <option key={provider.name} value={provider.name}>{provider.label}</option>)}
              </select>
              {route && (
                <>
                  <input
                    key={`${route.provider}-${route.model}`}
                    className={`${FIELD} w-32`}
                    aria-label={`${label}: model`}
                    placeholder="Its default"
                    defaultValue={route.model}
                    onBlur={(event) => { if (event.target.value.trim() !== route.model) change(kind, { ...route, model: event.target.value.trim() }); }}
                  />
                  <select className={FIELD} aria-label={`${label}: effort`} value={route.effort} onChange={(event) => change(kind, { ...route, effort: event.target.value as Effort })}>
                    {EFFORTS.map((effort) => <option key={effort}>{effort}</option>)}
                  </select>
                </>
              )}
            </li>
          );
        })}
      </ul>
      <h3 className="mb-2 mt-5 text-sm font-medium text-hud-text">Percent of the week that background work leaves for you</h3>
      <div className="flex flex-wrap gap-4">
        {providers.filter((provider) => provider.reports_limits).map(({ name, label }) => (
          <label key={name} className="flex items-center gap-2 text-sm text-hud-muted">
            {label}
            <input
              key={String(reserves[name])}
              type="number"
              min={0}
              max={100}
              className={`${FIELD} w-16`}
              defaultValue={reserves[name] ?? 0}
              onBlur={(event) => { if (Number(event.target.value) !== (reserves[name] ?? 0)) void save({ reserves: { ...reserves, [name]: Number(event.target.value) } }); }}
            />
          </label>
        ))}
      </div>
      <h3 className="mb-1 mt-5 text-sm font-medium text-hud-text">Who may take over when an allowance runs out</h3>
      <p className="mb-2 text-sm text-hud-muted">Never used when you named the account yourself.</p>
      <div className="flex flex-wrap gap-4">
        {providers.map(({ name, label }) => (
          <label key={name} className="flex items-center gap-2 text-sm text-hud-muted">
            {label}
            <select
              className={FIELD}
              value={alternates[name]?.[0] ?? ""}
              aria-label={`If ${label} runs out`}
              onChange={(event) => {
                const rest = (alternates[name] ?? []).filter((other) => other !== event.target.value).slice(1);
                const next = event.target.value === "" ? [] : [event.target.value, ...rest];
                void save({ alternates: { ...alternates, [name]: next } });
              }}
            >
              <option value="">Nobody</option>
              {providers.filter((other) => other.name !== name).map((other) => <option key={other.name} value={other.name}>{other.label}</option>)}
            </select>
          </label>
        ))}
      </div>
      <p role="status" className="mt-3 min-h-5 text-sm text-hud-muted">{note}</p>
    </Panel>
  );
}
