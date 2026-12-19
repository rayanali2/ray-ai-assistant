import type { Health } from "@/lib/api";

/**
 * The practice provider's replies are written in advance. Anyone who gets one has to be
 * told, and told why, or it passes for a real answer (ADR-0015).
 */
export function cannedWarning(health: Pick<Health, "llm_provider" | "diagnostics"> | null): string | null {
  if (health?.llm_provider !== "mock") return null;
  const quota = health.diagnostics?.gemini_quota;
  return `These are canned replies, not an AI. ${quota ? `${quota}.` : "Connect an AI account to get real answers."}`;
}
