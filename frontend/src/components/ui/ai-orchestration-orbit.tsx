"use client";

import { NotebookText } from "lucide-react";
import { useEffect, useId, useRef, useState, type ComponentType, type CSSProperties, type RefObject } from "react";

import { cn } from "@/lib/utils";

/*
 * Adapted from the AI orchestration orbit component. The rings, revolving dots, threads
 * and lit nodes are its own. What changed: the nodes are Ray's real connections, the
 * centre is the living core instead of a button, and a thread only lights when the
 * backend reports that a request is really travelling along it.
 */

function OpenAI() {
  return (
    <svg viewBox="0 0 60 60" fill="none" stroke="currentColor" strokeWidth="3.8" strokeLinejoin="round">
      {Array.from({ length: 6 }, (_, i) => (
        <path key={i} transform={`rotate(${60 * i} 30 30)`} d="M30 38.78 14.8 30V16A13 13 0 0 1 38.5 8.6" />
      ))}
    </svg>
  );
}

function Claude() {
  return (
    <svg viewBox="0 0 60 60" fill="currentColor">
      {Array.from({ length: 14 }, (_, i) => (
        <path
          key={i}
          transform={`rotate(${i * 25.715 + (i % 3) * 2} 30 30)`}
          d={i % 2 ? "M28 31 27 7Q29 2 33 5L31 31Z" : "M28 31 28 2Q29 0 32 2L32 31Z"}
        />
      ))}
    </svg>
  );
}

function Gemini() {
  return (
    <svg viewBox="0 0 60 60" fill="currentColor">
      <path d="M30 0Q34 26 60 30Q34 34 30 60Q26 34 0 30Q26 26 30 0" />
    </svg>
  );
}

function Grok() {
  return (
    <svg viewBox="0 0 60 60" fill="none" stroke="currentColor" strokeWidth="5">
      <path d="M47 17A21 21 0 1 0 51 32M13 50 54 8" />
    </svg>
  );
}

function Devin() {
  return (
    <svg viewBox="0 0 60 60" fill="currentColor">
      <path d="m19 4 11 6.4v12.8l-11 6.4-11-6.4V10.4ZM41 17l11 6.4v12.8l-11 6.4-11-6.4V23.4ZM19 30.5l11 6.4v12.8l-11 6.4-11-6.4V36.9Z" />
    </svg>
  );
}

function Antigravity() {
  return (
    <svg viewBox="0 0 60 60" fill="none" stroke="currentColor" strokeWidth="6" strokeLinecap="round">
      <path d="M7 51C16 47 19 10 30 10S44 47 53 51M22 51c3-9 13-9 16 0" />
    </svg>
  );
}

function Ollama() {
  return (
    <svg viewBox="0 0 60 60" fill="none" stroke="currentColor" strokeWidth="4.4" strokeLinejoin="round">
      <path d="M18 22V8q5-3 7 9h10q2-12 7-9v14q8 8 3 18 3 8-1 14H16q-4-6-1-14-5-10 3-18Z" />
      <path d="M24 37q6 5 12 0" strokeLinecap="round" />
    </svg>
  );
}

const MARKS: Record<string, ComponentType> = {
  claude_cli: Claude,
  codex_cli: OpenAI,
  grok_cli: Grok,
  devin_cli: Devin,
  gemini: Gemini,
  antigravity_cli: Antigravity,
  ollama: Ollama,
  notes: () => <NotebookText strokeWidth={1.5} />,
};

/** Another account with a vendor carries that vendor's mark. */
function markOf(name: string): ComponentType | undefined {
  return MARKS[name] ?? (name.startsWith("claude_") ? Claude : undefined);
}

export interface OrbitNode {
  name: string;
  label: string;
  status: "ready" | "untested" | "failing" | "off";
  /** Percent of the tightest allowance left, or null when nobody has said. */
  remaining: number | null;
  /** The person typed the number in, so it is drawn dashed. */
  estimated?: boolean;
  /** `out` carries a request to this node and `back` carries the answer. */
  flow?: "out" | "back" | "done" | "failed";
  hint: string;
}

/** The gap left open at the bottom, where Ray's words go. */
const OPENING = 104;

export function AiOrchestrationOrbit({
  nodes,
  selected,
  onSelect,
  anchor,
  className,
}: {
  nodes: OrbitNode[];
  selected: string | null;
  onSelect: (name: string | null) => void;
  /** Marks where the core is drawn. */
  anchor: RefObject<HTMLDivElement | null>;
  className?: string;
}) {
  const id = useId().replaceAll(":", "");
  const plane = useRef<HTMLDivElement>(null);
  const [size, setSize] = useState({ w: 0, h: 0, core: 0 });

  useEffect(() => {
    const measure = () => {
      if (!plane.current || !anchor.current) return;
      setSize({ w: plane.current.clientWidth, h: plane.current.clientHeight, core: anchor.current.clientWidth / 2 });
    };
    const observer = new ResizeObserver(measure);
    if (plane.current) observer.observe(plane.current);
    measure();
    return () => observer.disconnect();
  }, [anchor]);

  const { w, h, core } = size;
  const rx = Math.min(w / 2 - 40, h * 0.82);
  const ry = h / 2 - 36;
  const step = nodes.length > 1 ? (360 - OPENING) / (nodes.length - 1) : 0;
  const placed = nodes.map((node, index) => {
    const angle = ((-90 + (index - (nodes.length - 1) / 2) * step) * Math.PI) / 180;
    return { ...node, x: w / 2 + Math.cos(angle) * rx, y: h / 2 + Math.sin(angle) * ry, angle };
  });

  return (
    <div
      ref={plane}
      role="group"
      aria-label="Connected AI"
      className={cn("orbit", className)}
      onKeyDown={(event) => {
        if (event.key === "Escape" && selected !== null) {
          event.stopPropagation();
          onSelect(null);
        }
      }}
    >
      <div ref={anchor} className="orbit-core" aria-hidden="true" />
      {w > 0 && rx > 0 && (
        <svg className="orbit-paths" viewBox={`0 0 ${w} ${h}`} aria-hidden="true">
          <ellipse className="orbit-ring" cx={w / 2} cy={h / 2} rx={rx} ry={ry} />
          <g key={`${w}x${h}`} className="orbit-dots">
            {[0, 1, 2].map((dot) => (
              <circle key={dot} r="1.8">
                <animateMotion
                  dur="96s"
                  begin={`${-dot * 32}s`}
                  repeatCount="indefinite"
                  path={`M${w / 2 - rx} ${h / 2}a${rx} ${ry} 0 1 1 ${rx * 2} 0a${rx} ${ry} 0 1 1 ${-rx * 2} 0`}
                />
              </circle>
            ))}
          </g>
          {placed.map((node, index) => {
            // From the surface of the core to the node, bowed a little like a nerve.
            const reach = core * 1.02;
            const sx = w / 2 + Math.cos(node.angle) * reach;
            const sy = h / 2 + Math.sin(node.angle) * reach;
            const bend = (index % 2 ? 1 : -1) * 0.12;
            const mx = (sx + node.x) / 2 - (node.y - sy) * bend;
            const my = (sy + node.y) / 2 + (node.x - sx) * bend;
            const path = `M${sx} ${sy}Q${mx} ${my} ${node.x} ${node.y}`;
            const moving = node.flow === "out" || node.flow === "back";
            return (
              <g key={node.name} className="orbit-thread" data-status={node.status} data-flow={node.flow} data-selected={selected === node.name || undefined}>
                <path id={`${id}-${index}`} d={path} />
                {moving && [0, 1, 2].map((pulse) => (
                  <circle key={`${node.flow}-${pulse}`} r={3.2 - pulse * 0.7} opacity={1 - pulse * 0.28}>
                    <animateMotion
                      dur="1.15s"
                      begin={`${pulse * 0.07}s`}
                      repeatCount="indefinite"
                      calcMode="linear"
                      keyTimes="0;1"
                      keyPoints={node.flow === "out" ? "0;1" : "1;0"}
                    >
                      <mpath href={`#${id}-${index}`} />
                    </animateMotion>
                  </circle>
                ))}
              </g>
            );
          })}
        </svg>
      )}
      {w > 0 && placed.map((node) => {
        const Mark = markOf(node.name) ?? Ollama;
        const low = node.remaining !== null && node.remaining <= 10;
        return (
          <button
            key={node.name}
            type="button"
            className="orbit-node"
            data-status={node.status}
            data-flow={node.flow}
            data-low={low || undefined}
            aria-pressed={selected === node.name}
            aria-label={`${node.label}. ${node.hint}`}
            style={{ left: node.x, top: node.y } as CSSProperties}
            onClick={() => onSelect(selected === node.name ? null : node.name)}
          >
            <svg className="orbit-gauge" viewBox="0 0 48 48" aria-hidden="true">
              <circle className="orbit-gauge-track" cx="24" cy="24" r="22.5" />
              {node.remaining !== null && (
                <circle
                  className="orbit-gauge-left"
                  cx="24" cy="24" r="22.5"
                  pathLength="100"
                  strokeDasharray={node.estimated ? dashes(node.remaining) : `${node.remaining} 100`}
                />
              )}
            </svg>
            <span className="orbit-mark" aria-hidden="true"><Mark /></span>
            <span className="orbit-label" aria-hidden="true" data-below={Math.sin(node.angle) < -0.6 || undefined}>
              {node.label}
              <small>{node.hint}</small>
            </span>
          </button>
        );
      })}
    </div>
  );
}

/** An arc of the same length, broken up, for a number somebody entered by hand. */
function dashes(percent: number): string {
  const whole = Math.max(1, Math.round(percent / 4));
  return `${Array.from({ length: whole }, () => "2 2").join(" ")} 0 100`;
}
