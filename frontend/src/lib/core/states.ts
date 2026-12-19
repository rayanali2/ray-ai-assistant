import type { VoiceState } from "@/hooks/use-voice";

/** Every look the core can have. The first five are the voice pipeline's own states. */
export type CoreState = VoiceState | "approval" | "offline";

export interface CoreLook {
  /** Colour of a resting path, and of a signal travelling along it. */
  path: [number, number, number];
  signal: [number, number, number];
  /** Backdrop glow. */
  aura: [number, number, number];
  energy: number;
  /** How fast signals travel and how many are in flight. */
  speed: number;
  density: number;
  spin: number;
  /** Size of the dotted shell: it opens to listen and closes to think. */
  shell: number;
  /** How far sound moves the surface. */
  response: number;
}

const CYAN: [number, number, number] = [0.12, 0.62, 0.88];
const ION: [number, number, number] = [0.62, 0.95, 1];
const GREEN: [number, number, number] = [0.12, 0.74, 0.6];

export const LOOKS: Record<CoreState, CoreLook> = {
  idle: { path: CYAN, signal: ION, aura: [0.008, 0.125, 0.18], energy: 1.12, speed: 0.26, density: 0.5, spin: 0.09, shell: 1.5, response: 0.2 },
  armed: { path: [0.14, 0.68, 0.74], signal: ION, aura: [0.01, 0.13, 0.13], energy: 1, speed: 0.3, density: 0.7, spin: 0.11, shell: 1.54, response: 0.5 },
  listening: { path: GREEN, signal: [0.72, 1, 0.86], aura: [0.01, 0.17, 0.13], energy: 1.12, speed: 0.42, density: 0.9, spin: 0.07, shell: 1.68, response: 1 },
  thinking: { path: [0.12, 0.5, 0.82], signal: [0.85, 0.98, 1], aura: [0.01, 0.1, 0.19], energy: 1.2, speed: 1.35, density: 1.9, spin: 0.34, shell: 1.36, response: 0.1 },
  speaking: { path: [0.2, 0.78, 0.74], signal: [0.94, 1, 0.94], aura: [0.02, 0.19, 0.17], energy: 1.08, speed: 0.6, density: 1.2, spin: 0.12, shell: 1.56, response: 1.15 },
  approval: { path: [0.82, 0.47, 0.14], signal: [1, 0.86, 0.6], aura: [0.16, 0.08, 0.02], energy: 1.05, speed: 0.3, density: 0.7, spin: 0.05, shell: 1.5, response: 0.2 },
  offline: { path: [0.2, 0.28, 0.31], signal: [0.34, 0.42, 0.45], aura: [0.02, 0.04, 0.05], energy: 0.3, speed: 0.04, density: 0.2, spin: 0.02, shell: 1.46, response: 0 },
};

/** Frame-rate independent approach, so a 120 Hz display does not change state faster. */
export function approach(current: number, target: number, rate: number, dt: number): number {
  return target + (current - target) * Math.exp(-rate * dt);
}

export function blendLook(from: CoreLook, to: CoreLook, rate: number, dt: number): CoreLook {
  const mix = (a: number, b: number) => approach(a, b, rate, dt);
  const rgb = (a: [number, number, number], b: [number, number, number]): [number, number, number] =>
    [mix(a[0], b[0]), mix(a[1], b[1]), mix(a[2], b[2])];
  return {
    path: rgb(from.path, to.path),
    signal: rgb(from.signal, to.signal),
    aura: rgb(from.aura, to.aura),
    energy: mix(from.energy, to.energy),
    speed: mix(from.speed, to.speed),
    density: mix(from.density, to.density),
    spin: mix(from.spin, to.spin),
    shell: mix(from.shell, to.shell),
    response: mix(from.response, to.response),
  };
}
