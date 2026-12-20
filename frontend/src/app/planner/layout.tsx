import type { Metadata, Viewport } from "next";

import "./planner.css";

export const metadata: Metadata = { title: "Planner" };
export const viewport: Viewport = { themeColor: "#0b110e", viewportFit: "cover" };

export default function PlannerLayout({ children }: { children: React.ReactNode }) {
  return children;
}
