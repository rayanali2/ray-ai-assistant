"use client";

import { useCallback, useEffect, useState } from "react";

import type { Provider } from "@/lib/providers";

async function request<T>(path: string, init?: RequestInit): Promise<T> {
  const response = await fetch(path, { cache: "no-store", ...init });
  if (!response.ok) {
    const body = (await response.json().catch(() => null)) as { detail?: unknown } | null;
    throw new Error(typeof body?.detail === "string" ? body.detail : `Request failed (${response.status})`);
  }
  return (await response.json()) as T;
}

/** Every AI account Ray knows, as the backend last found it. */
export function useProviders() {
  const [providers, setProviders] = useState<Provider[]>([]);
  const [busy, setBusy] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);

  const replace = useCallback((changed: Provider) => {
    setProviders((current) => current.map((entry) => (entry.name === changed.name ? changed : entry)));
  }, []);

  const refresh = useCallback(async () => {
    try {
      setProviders(await request<Provider[]>("/api/providers"));
    } catch {
      // The backend may still be starting. What is on screen stays until it answers.
    }
  }, []);

  /** Ask the accounts what is left. This spends none of it. */
  const refreshLimits = useCallback(async () => {
    setBusy("limits");
    setError(null);
    try {
      setProviders(await request<Provider[]>("/api/providers/limits/refresh", { method: "POST" }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "Could not read the limits.");
    } finally {
      setBusy(null);
    }
  }, []);

  /** Send one small real request, so "connected" means it answered. */
  const verify = useCallback(async (name: string) => {
    setBusy(name);
    setError(null);
    try {
      replace(await request<Provider>(`/api/providers/${name}/verify`, { method: "POST" }));
    } catch (reason) {
      setError(reason instanceof Error ? reason.message : "The test did not finish.");
    } finally {
      setBusy(null);
    }
  }, [replace]);

  const setLimit = useCallback(async (name: string, usedPercent: number, resetsAt: string | null) => {
    replace(await request<Provider>(`/api/providers/${name}/limit`, {
      method: "PUT",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ used_percent: usedPercent, resets_at: resetsAt }),
    }));
  }, [replace]);

  useEffect(() => {
    void refresh().then(refreshLimits);
    const timer = setInterval(() => void refresh(), 60_000);
    return () => clearInterval(timer);
  }, [refresh, refreshLimits]);

  return { providers, busy, error, refresh, refreshLimits, verify, setLimit };
}
