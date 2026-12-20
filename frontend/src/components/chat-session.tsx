"use client";

import { createContext, useCallback, useContext, useLayoutEffect, useState, type ReactNode } from "react";

import { DashboardProvider } from "@/components/dashboard-context";
import { Stage } from "@/components/stage";
import type { Health, RestoredConversation, User } from "@/lib/api";

interface Home {
  health: Health | null;
  user: User | null;
  restored: RestoredConversation | null;
  reading: boolean;
}

const MountHome = createContext<(home: Home | null) => void>(() => {});

/** The route supplies initial data. The root owns the stream, voice socket and approvals. */
export function ChatSession({ children }: { children: ReactNode }) {
  const [session, setSession] = useState<Home | null>(null);
  const [visible, setVisible] = useState(false);
  const mount = useCallback((home: Home | null) => {
    setVisible(home !== null);
    if (home) setSession(home);
  }, []);

  return (
    <MountHome.Provider value={mount}>
      {children}
      {session && (
        <DashboardProvider health={session.health} user={session.user}>
          <Stage restored={session.restored} reading={session.reading} visible={visible} />
        </DashboardProvider>
      )}
    </MountHome.Provider>
  );
}

export function HomeSession({ health, user, restored, reading }: Home) {
  const mount = useContext(MountHome);
  useLayoutEffect(() => {
    mount({ health, user, restored, reading });
    return () => mount(null);
  }, [mount, health, user, restored, reading]);
  return null;
}
