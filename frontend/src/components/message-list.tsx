"use client";

import { useEffect, useRef } from "react";

import { AgentTrace } from "@/components/agent-trace";
import { Markdown } from "@/components/markdown";
import { PlanCard, plansIn } from "@/components/plan-card";
import type { ChatMessage } from "@/hooks/use-chat";

/** The written record of the conversation, newest at the bottom. */
export function MessageList({ messages, onRetry }: { messages: ChatMessage[]; onRetry: () => void }) {
  const endRef = useRef<HTMLDivElement>(null);
  const opened = useRef(false);
  const lastContent = messages[messages.length - 1]?.content;

  // Follow the stream, but only while the user is already at the bottom, so
  // scrolling up to read is not fought by every token.
  useEffect(() => {
    const container = endRef.current?.closest("dialog");
    if (!container) return;
    const distance = container.scrollHeight - container.scrollTop - container.clientHeight;
    if (!opened.current || distance < 120) endRef.current?.scrollIntoView({ block: "end" });
    opened.current = true;
  }, [messages.length, lastContent]);

  return (
    <div className="messages">
      {messages.length === 0 && <p className="quiet">Nothing said yet.</p>}
      {messages.map((message) => (
        <article key={message.id} data-role={message.role}>
          {message.role === "user" ? (
            <p>{message.content}</p>
          ) : (
            <>
              {message.content !== "" && <Markdown content={message.content} />}
              {message.content === "" && message.streaming && <p className="quiet">Thinking…</p>}
              {message.error !== undefined && (
                <p role="alert" className="note-error">
                  {message.error}{" "}
                  {message.retryable !== false && (
                    <button type="button" className="text-button" onClick={onRetry}>Try again</button>
                  )}
                </p>
              )}
              {plansIn(message.trace).map((plan) => <PlanCard key={plan.plan} plan={plan} />)}
              <AgentTrace trace={message.trace} durationMs={message.durationMs} />
            </>
          )}
        </article>
      ))}
      <div ref={endRef} />
    </div>
  );
}
