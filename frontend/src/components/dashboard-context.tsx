"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";

import type { components } from "@/lib/api-types";
import type { Health, User } from "@/lib/api";

type Invocation = components["schemas"]["ToolInvocationRead"];

interface DashboardContextValue {
  health: Health | null;
  user: User | null;
  pendingApprovals: number;
  approvals: Invocation[];
  refreshApprovals: () => Promise<void>;
  /** The provider carrying out something that was just approved. */
  delegate: string | null;
  setDelegate: (provider: string | null) => void;
  /** What came of it, until the next request. */
  outcome: string | null;
  setOutcome: (text: string | null) => void;
}

const DashboardContext = createContext<DashboardContextValue | null>(null);

export function useDashboard() {
  const value = useContext(DashboardContext);
  if (value === null) throw new Error("useDashboard must be used within DashboardProvider");
  return value;
}

interface DashboardProviderProps {
  health: Health | null;
  user: User | null;
  children: ReactNode;
}

export function DashboardProvider({ health: initialHealth, user, children }: DashboardProviderProps) {
  const [delegate, setDelegate] = useState<string | null>(null);
  const [outcome, setOutcome] = useState<string | null>(null);
  const [approvals, setApprovals] = useState<Invocation[]>([]);

  const [health, setHealth] = useState(initialHealth);

  // The core goes dark when the backend does, and comes back with it.
  useEffect(() => {
    const check = async () => {
      try {
        const response = await fetch("/api/health", { cache: "no-store" });
        setHealth(response.ok ? ((await response.json()) as Health) : null);
      } catch {
        setHealth(null);
      }
    };
    const timer = setInterval(() => void check(), 15_000);
    return () => clearInterval(timer);
  }, []);

  const refreshApprovals = useCallback(async () => {
    try {
      const response = await fetch("/api/approvals", { cache: "no-store" });
      if (!response.ok) return;
      const data = (await response.json()) as Invocation[];
      setApprovals(data);
    } catch {
      // Backend may still be starting; the next interval will retry.
    }
  }, []);

  useEffect(() => {
    void refreshApprovals();
    const interval = setInterval(() => void refreshApprovals(), 3000);
    return () => clearInterval(interval);
  }, [refreshApprovals]);

  const value = useMemo(
    () => ({
      health,
      user,
      pendingApprovals: approvals.length,
      approvals,
      refreshApprovals,
      delegate,
      setDelegate,
      outcome,
      setOutcome,
    }),
    [health, user, approvals, refreshApprovals, delegate, outcome],
  );

  return <DashboardContext.Provider value={value}>{children}</DashboardContext.Provider>;
}
