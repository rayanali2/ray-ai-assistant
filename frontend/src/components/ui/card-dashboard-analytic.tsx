"use client";

import { Activity, BookOpen, CheckCircle2, Flame, Minus, TrendingDown, TrendingUp, X } from "lucide-react";
import { useCallback, useEffect, useId, useRef, useState, type CSSProperties } from "react";

import type { AnalyticBalanceCard } from "@/lib/planner";
import { compact, weekOverWeek, type Usage } from "@/lib/providers";
import { cn } from "@/lib/utils";

/*
 * Adapted from the analytic card dashboard. Its dot matrix, the metrics you switch
 * between and the wave on a changing number are kept. The sample metrics and the cards
 * are gone: every figure is summed from requests Ray actually made.
 */

const ROWS = 8;

type Metric = "tokens" | "calls";

function WaveText({ text }: { text: string }) {
  return (
    <span className="wave" key={text} aria-label={text} role="text">
      {[...text].map((character, index) => (
        <span key={index} aria-hidden="true" style={{ "--i": index } as CSSProperties}>{character}</span>
      ))}
    </span>
  );
}

/** Any use at all lights one dot, so a quiet day is not mistaken for an empty one. */
export function dotLevel(value: number, highest: number): number {
  if (value <= 0 || highest <= 0) return 0;
  return Math.max(1, Math.round((value / highest) * ROWS));
}

export function CardDashboardAnalytic({ usage, labels, className }: {
  /** Fourteen days: the last seven are shown and the rest are what they compare with. */
  usage: Usage;
  labels: Record<string, string>;
  className?: string;
}) {
  const [metric, setMetric] = useState<Metric>("tokens");
  const [only, setOnly] = useState<string | null>(null);
  const [hovered, setHovered] = useState<number | null>(null);

  const total = (counts: Record<string, number>) =>
    only !== null ? counts[only] ?? 0 : Object.values(counts).reduce((sum, value) => sum + value, 0);
  const series = (kind: Metric) => usage.days.map((day) => total(day[kind]));
  const sum = (values: number[]) => values.slice(-7).reduce((a, b) => a + b, 0);

  const values = series(metric).slice(-7);
  const highest = Math.max(...values);
  const week = usage.days.slice(-7);
  const change = weekOverWeek(series(metric));
  const used = usage.providers.filter((provider) => provider.calls > 0);
  const focus = hovered ?? values.length - 1;
  const name = (day: string, format: Intl.DateTimeFormatOptions) =>
    new Date(`${day}T12:00:00`).toLocaleDateString(undefined, format);

  return (
    <div className={cn("analytic", className)}>
      <div className="analytic-metrics" role="group" aria-label="What to count">
        {(["tokens", "calls"] as const).map((kind) => (
          <button key={kind} type="button" aria-pressed={metric === kind} onClick={() => setMetric(kind)}>
            <strong><WaveText text={compact(sum(series(kind)))} /></strong>
            {kind === "tokens" ? "tokens" : "requests"}
          </button>
        ))}
      </div>

      <div className="analytic-matrix" role="img"
        aria-label={`${metric === "tokens" ? "Tokens" : "Requests"} per day: ${week.map((day, i) => `${name(day.day, { weekday: "long" })} ${values[i]}`).join(", ")}`}
        onMouseLeave={() => setHovered(null)}>
        {week.map((day, column) => {
          const level = dotLevel(values[column], highest);
          return (
            <div key={day.day} className="analytic-day" data-focus={focus === column || undefined} onMouseEnter={() => setHovered(column)}>
              {Array.from({ length: ROWS }, (_, row) => (
                <i key={row} data-on={ROWS - row <= level || undefined} style={{ "--i": ROWS - row + column } as CSSProperties} />
              ))}
              <span>{name(day.day, { weekday: "narrow" })}</span>
            </div>
          );
        })}
      </div>
      <p className="analytic-caption">
        {week[focus] && <span><b>{values[focus].toLocaleString()}</b> {metric === "tokens" ? "tokens" : "requests"} on {name(week[focus].day, { weekday: "long", month: "short", day: "numeric" })}</span>}
        {change !== null && <span>{change >= 0 ? "Up" : "Down"} {Math.abs(change)}% on the week before</span>}
      </p>

      {used.length > 0 && (
        <table className="analytic-table">
          <thead><tr><th scope="col">Last 14 days</th><th scope="col">Requests</th><th scope="col">Tokens</th><th scope="col">Reused</th></tr></thead>
          <tbody>
            {used.map((provider) => {
              const tokens = provider.input_tokens + provider.output_tokens;
              const counted = tokens > 0;
              return (
                <tr key={provider.provider} data-selected={only === provider.provider || undefined}>
                  <th scope="row">
                    <button type="button" aria-pressed={only === provider.provider} onClick={() => setOnly(only === provider.provider ? null : provider.provider)}>
                      {labels[provider.provider] ?? provider.label}
                    </button>
                  </th>
                  <td>{provider.calls}{provider.failed > 0 && <small> {provider.failed} failed</small>}</td>
                  <td>{counted ? compact(tokens) : <small>{provider.calls > provider.failed ? "not reported" : "–"}</small>}</td>
                  <td>{counted && provider.input_tokens > 0 ? `${Math.round((provider.cached_tokens / provider.input_tokens) * 100)}%` : <small>–</small>}</td>
                </tr>
              );
            })}
          </tbody>
        </table>
      )}
    </div>
  );
}

/*
 * Adapted from 21st.dev @admin-pstzxid/card-dashboard-analytic (Appendix A).
 * Keeps the flush-left Liquid Matte SVG badge, staggered wave numeric transitions,
 * status trend pills, and interactive expandable 7-period dot-matrix Statistical
 * Balance panel, adapted to Ray's emerald-moss personal planner palette and real data.
 * Zero extra npm dependencies; uses local typography and respects prefers-reduced-motion.
 */

function LiquidMatteBadge({
  label,
  compactMode = false,
}: {
  label: string;
  compactMode?: boolean;
}) {
  const uid = useId().replaceAll(":", "");
  const badgeRef = useRef<HTMLSpanElement>(null);
  const [dims, setDims] = useState({ w: 168, h: 30 });

  const measure = useCallback(() => {
    if (!badgeRef.current) return;
    const { offsetWidth, offsetHeight } = badgeRef.current;
    if (offsetWidth > 0 && offsetHeight > 0) setDims({ w: offsetWidth, h: offsetHeight });
  }, []);

  useEffect(() => {
    measure();
    window.addEventListener("resize", measure);
    return () => window.removeEventListener("resize", measure);
  }, [measure, label, compactMode]);

  const flare = 14;
  const totalH = dims.h + flare * 2;
  const r = dims.h / 2;
  const gradId = `pl-lmb-grad-${uid}`;
  const sheenId = `pl-lmb-sheen-${uid}`;

  const pathD = [
    `M 0 0`,
    `Q 0 ${flare} ${flare} ${flare}`,
    `L ${Math.max(flare + 4, dims.w - r)} ${flare}`,
    `A ${r} ${r} 0 0 1 ${Math.max(flare + 4, dims.w - r)} ${flare + dims.h}`,
    `L ${flare} ${flare + dims.h}`,
    `Q 0 ${flare + dims.h} 0 ${totalH}`,
    `Z`,
  ].join(" ");

  return (
    <span
      ref={badgeRef}
      className={cn("pl-lmb", compactMode && "pl-lmb-compact")}
    >
      <svg
        className="pl-lmb-shape"
        viewBox={`0 0 ${dims.w} ${totalH}`}
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        <defs>
          <linearGradient id={gradId} x1="0%" y1="0%" x2="100%" y2="100%">
            <stop offset="0%" stopColor="#13261d" />
            <stop offset="52%" stopColor="#09130e" />
            <stop offset="100%" stopColor="#102018" />
          </linearGradient>
          <radialGradient id={sheenId} cx="22%" cy="22%" r="75%">
            <stop offset="0%" stopColor="rgba(95,220,150,0.18)" />
            <stop offset="48%" stopColor="rgba(95,220,150,0.03)" />
            <stop offset="100%" stopColor="rgba(95,220,150,0)" />
          </radialGradient>
        </defs>
        <path d={pathD} fill={`url(#${gradId})`} />
        <path d={pathD} fill={`url(#${sheenId})`} />
        <path
          d={pathD}
          fill="none"
          className="pl-lmb-stroke"
          strokeWidth="1"
          vectorEffect="non-scaling-stroke"
        />
      </svg>
      {label}
    </span>
  );
}

const DOT_ROWS = [4, 3, 2, 1, 0, -1, -2, -3, -4];

function cardIcon(id: string) {
  if (id === "consistency") return <Flame aria-hidden="true" />;
  if (id === "tasks") return <CheckCircle2 aria-hidden="true" />;
  if (id === "study") return <BookOpen aria-hidden="true" />;
  return <Activity aria-hidden="true" />;
}

export function AnalyticBalanceDeck({
  cards,
  className,
}: {
  cards: AnalyticBalanceCard[];
  className?: string;
}) {
  const [selected, setSelected] = useState<number | null>(0);
  const focus = selected !== null ? cards[selected] ?? null : null;

  return (
    <div className={cn("pl-ab-deck", className)}>
      <div className="pl-ab-grid" data-focused={selected !== null || undefined}>
        {cards.map((card, idx) => {
          const isSelected = selected === idx;
          const isDimmed = selected !== null && selected !== idx;
          return (
            <button
              key={card.id}
              type="button"
              aria-pressed={isSelected}
              onClick={() => setSelected(isSelected ? null : idx)}
              className={cn(
                "pl-ab-card",
                isSelected && "is-selected",
                isDimmed && "is-dimmed",
              )}
            >
              <div className="pl-ab-head">
                <LiquidMatteBadge label={card.label} compactMode={selected !== null} />
                <span className="pl-ab-icon">{cardIcon(card.id)}</span>
              </div>

              <div className="pl-ab-value">
                <strong className="pl-dot-num">
                  <WaveText text={card.value} />
                  {card.suffix && <span className="pl-ab-suffix">{card.suffix}</span>}
                </strong>
              </div>

              <div className="pl-ab-foot">
                <span className="pl-ab-trend" data-status={card.status}>
                  {card.status === "up" ? (
                    <TrendingUp aria-hidden="true" />
                  ) : card.status === "down" ? (
                    <TrendingDown aria-hidden="true" />
                  ) : (
                    <Minus aria-hidden="true" />
                  )}
                  <WaveText text={card.trend} />
                </span>
                <small>{card.comparison}</small>
              </div>
            </button>
          );
        })}
      </div>

      {focus && (
        <section
          key={focus.id}
          className="pl-ab-panel"
          aria-label={focus.balanceTitle}
        >
          <div className="pl-ab-panel-head">
            <div className="pl-ab-panel-title">
              <span className="pl-ab-led" aria-hidden="true" />
              <h3>{focus.balanceTitle}</h3>
            </div>
            <button
              type="button"
              className="pl-ab-close"
              aria-label="Close statistical balance"
              onClick={() => setSelected(null)}
            >
              <X aria-hidden="true" />
            </button>
          </div>

          <div className="pl-ab-matrix" role="img" aria-label={focus.balanceItems.map((item, i) => `${focus.periods[i]} ${item.number}`).join(", ")}>
            {focus.balanceItems.map((item, colIdx) => (
              <div key={colIdx} className="pl-ab-col">
                {DOT_ROWS.map((rowVal) => {
                  const isAxis = rowVal === 0;
                  const state =
                    item.level > 0 && rowVal > 0 && rowVal <= item.level
                      ? "surplus"
                      : item.level < 0 && rowVal < 0 && rowVal >= item.level
                        ? "deficit"
                        : item.level === 0 && isAxis
                          ? "neutral"
                          : isAxis
                            ? "axis"
                            : "off";
                  return <span key={rowVal} className="pl-ab-dot" data-state={state} />;
                })}
              </div>
            ))}
          </div>

          <div className="pl-ab-numbers">
            {focus.balanceItems.map((item, colIdx) => (
              <div key={colIdx} className="pl-ab-num-col" data-sign={item.level > 0 ? "pos" : item.level < 0 ? "neg" : "zero"}>
                <span className="pl-dot-num">{item.number}</span>
                <small>{focus.periods[colIdx]}</small>
              </div>
            ))}
          </div>
        </section>
      )}
    </div>
  );
}
