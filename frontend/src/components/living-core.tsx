"use client";

import { useEffect, useRef, useState, type RefObject } from "react";

import { CoreRenderer } from "@/lib/core/renderer";
import type { CoreState } from "@/lib/core/states";

/**
 * The full-window canvas behind everything. It follows `anchor`, an ordinary element
 * in the layout, so where the brain sits is decided by CSS and nothing else.
 */
export function LivingCore({
  state,
  level,
  anchor,
}: {
  state: CoreState;
  level: RefObject<number>;
  anchor: RefObject<HTMLElement | null>;
}) {
  const canvasRef = useRef<HTMLCanvasElement>(null);
  const stateRef = useRef(state);
  stateRef.current = state;
  const [failed, setFailed] = useState(false);

  useEffect(() => {
    const canvas = canvasRef.current;
    if (!canvas) return;
    let renderer: CoreRenderer | null = null;
    let frame = 0;
    let stopped = false;
    const reduced = window.matchMedia("(prefers-reduced-motion: reduce)");

    const tick = (now: number) => {
      if (stopped || !renderer) return;
      frame = requestAnimationFrame(tick);
      const box = anchor.current?.getBoundingClientRect();
      if (!box || box.width === 0) return;
      renderer.resize(canvas.clientWidth, canvas.clientHeight, Math.min(2, window.devicePixelRatio || 1));
      renderer.draw(now, {
        state: stateRef.current,
        level: level.current ?? 0,
        centre: { x: box.left + box.width / 2, y: box.top + box.height / 2 },
        radius: box.width / 2,
      }, reduced.matches);
    };

    const start = () => {
      try {
        renderer = new CoreRenderer(canvas);
        setFailed(false);
        frame = requestAnimationFrame(tick);
      } catch (error) {
        console.error("Ray's core could not start", error);
        setFailed(true);
      }
    };
    const lost = (event: Event) => { event.preventDefault(); cancelAnimationFrame(frame); renderer = null; };
    canvas.addEventListener("webglcontextlost", lost);
    canvas.addEventListener("webglcontextrestored", start);
    start();
    return () => {
      stopped = true;
      cancelAnimationFrame(frame);
      canvas.removeEventListener("webglcontextlost", lost);
      canvas.removeEventListener("webglcontextrestored", start);
    };
  }, [anchor, level]);

  return (
    <>
      <canvas ref={canvasRef} aria-hidden="true" data-core-state={state} className="core-canvas" />
      {failed && <div aria-hidden="true" className="core-fallback" data-core-state={state} />}
    </>
  );
}
