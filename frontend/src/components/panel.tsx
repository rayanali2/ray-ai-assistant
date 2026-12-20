import type { ReactNode } from "react";

/** One titled group on a page that manages something, such as tasks or settings. */
export function Panel({
  title,
  badge,
  children,
  className = "",
}: {
  title: string;
  badge?: ReactNode;
  children: ReactNode;
  className?: string;
}) {
  return (
    <section
      className={`flex flex-col rounded-2xl bg-hud-panel ${className}`}
    >
      <header className="flex items-center justify-between px-5 pt-4">
        <h2 className="text-base font-semibold text-hud-text">
          {title}
        </h2>
        {badge}
      </header>
      <div className="flex-1 overflow-y-auto p-5">{children}</div>
    </section>
  );
}

export function EmptyState({ children }: { children: ReactNode }) {
  return <p className="py-6 text-center text-sm text-hud-muted">{children}</p>;
}

export function Count({ value, tone = "accent" }: { value: number; tone?: "accent" | "danger" }) {
  const color = tone === "danger" ? "text-hud-danger" : "text-hud-accent";
  return <span className={`text-sm tabular-nums ${color}`}>{value}</span>;
}
