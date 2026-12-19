"use client";

import { useEffect } from "react";

import type { DesktopBridge } from "@/lib/desktop";

/** Tells the styles they are inside the desktop window, which draws its own buttons. */
export function DesktopFrame() {
  useEffect(() => {
    const desktop = (window as Window & { rayDesktop?: DesktopBridge }).rayDesktop !== undefined;
    document.documentElement.toggleAttribute("data-desktop", desktop && navigator.platform.startsWith("Mac"));
  }, []);
  return null;
}
