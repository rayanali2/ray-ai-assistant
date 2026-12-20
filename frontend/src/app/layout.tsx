import type { Metadata, Viewport } from "next";

import { ChatSession } from "@/components/chat-session";
import { DesktopFrame } from "@/components/desktop-frame";

import "./globals.css";

export const viewport: Viewport = { themeColor: "#020a10", viewportFit: "cover" };

export const metadata: Metadata = {
  title: "Ray",
  description: "Personal AI assistant.",
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en">
      <body className="antialiased"><DesktopFrame /><ChatSession>{children}</ChatSession></body>
    </html>
  );
}
