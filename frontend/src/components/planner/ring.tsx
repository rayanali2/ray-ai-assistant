import type { ReactNode } from "react";

/** A gauge. Without a share it is an empty track, because unknown is not zero. */
export function Ring({ share, label, children, size = 132 }: {
  share: number | null;
  label: string;
  children?: ReactNode;
  size?: number;
}) {
  return (
    <div className="pl-ring" style={{ width: size }} role="img" aria-label={label}>
      <svg viewBox="0 0 100 100" aria-hidden="true">
        <circle cx="50" cy="50" r="42" />
        {share !== null && share > 0 && (
          <circle cx="50" cy="50" r="42" pathLength="100" strokeDasharray={`${Math.min(1, share) * 100} 100`} data-value />
        )}
      </svg>
      <div aria-hidden="true">{children}</div>
    </div>
  );
}
