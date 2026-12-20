"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";

import { useDashboard } from "@/components/dashboard-context";
import type { components } from "@/lib/api-types";
import { describeOutcome, describeRequest } from "@/lib/approvals";

type Invocation = components["schemas"]["ToolInvocationRead"];

/**
 * Pending tool approvals that need a human decision (ADR-0014).
 *
 * The list is fetched once by the dashboard context and refreshed after every
 * decision, so the core stays in sync with the queue.
 */
export function ApprovalQueue({ items }: { items: Invocation[] }) {
  const router = useRouter();
  const { refreshApprovals, setDelegate, setOutcome } = useDashboard();
  const [acting, setActing] = useState<Set<string>>(new Set());
  const [failure, setFailure] = useState<string | null>(null);

  if (items.length === 0) return null;

  async function decide(id: string, action: "approve" | "reject", alwaysAllow = false) {
    setActing((prev) => new Set(prev).add(id));
    const provider = items.find((item) => String(item.id) === id)?.payload.provider;
    if (action === "approve" && typeof provider === "string") setDelegate(provider);
    try {
      const response = await fetch(`/api/approvals/${id}/${action}`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ always_allow: alwaysAllow }),
      });
      if (!response.ok) {
        const error = await response.json().catch(() => ({ detail: "It did not work." }));
        setFailure(String(error.detail ?? "It did not work."));
      } else {
        setFailure(null);
        if (action === "approve") setOutcome(describeOutcome(await response.json()));
        router.refresh();
      }
      await refreshApprovals();
    } finally {
      setDelegate(null);
      setActing((prev) => {
        const next = new Set(prev);
        next.delete(id);
        return next;
      });
    }
  }

  return (
    <section className="approvals" aria-label="Waiting for your approval">
      {typeof failure === "string" && <p role="alert" className="note-error">{failure}</p>}
      <ul>
        {items.map((item) => (
          <ApprovalItem key={String(item.id)} item={item} acting={acting} onDecide={decide} />
        ))}
      </ul>
    </section>
  );
}

function ApprovalItem({
  item,
  acting,
  onDecide,
}: {
  item: Invocation;
  acting: Set<string>;
  onDecide: (id: string, action: "approve" | "reject", alwaysAllow?: boolean) => void;
}) {
  const id = String(item.id);
  const busy = acting.has(id);
  const { title, details } = describeRequest(item.tool_name, item.payload, item.names);
  return (
    <li>
      <h3>{title}</h3>
      {/* Exactly what will run, so nothing is approved unseen. */}
      <dl>
        {details.map(([name, value]) => (
          <div key={name}><dt>{name}</dt><dd>{value}</dd></div>
        ))}
      </dl>
      <div className="approval-actions">
        <button type="button" className="button" disabled={busy} onClick={() => onDecide(id, "approve")}>
          {busy ? "Working…" : "Approve"}
        </button>
        <button type="button" className="button button-quiet" disabled={busy} onClick={() => onDecide(id, "reject")}>
          Reject
        </button>
        {item.side_effect && !item.tool_name.startsWith("providers.") && (
          <button type="button" className="text-button" disabled={busy} onClick={() => onDecide(id, "approve", true)}>
            Always allow
          </button>
        )}
      </div>
    </li>
  );
}
