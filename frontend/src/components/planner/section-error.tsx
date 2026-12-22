"use client";

import { RotateCw } from "lucide-react";

export function SectionError({
  message,
  onRetry,
  busy = false,
}: {
  message: string;
  onRetry: () => void;
  busy?: boolean;
}) {
  return (
    <div className="pl-section-err" role="alert">
      <p>{message}</p>
      <button type="button" className="pl-soft-btn" disabled={busy} onClick={onRetry}>
        <RotateCw aria-hidden="true" />
        <span>{busy ? "Retrying…" : "Try again"}</span>
      </button>
    </div>
  );
}
