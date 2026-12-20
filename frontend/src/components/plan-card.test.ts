import React from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, expect, it, vi } from "vitest";

import type { SavedPlan } from "@/lib/planner";
import { PlanCard, plansIn } from "./plan-card";

const plan: SavedPlan = {
  plan: "p1", link: "/planner?plan=p1", title: "Winter break", version: 2, status: "approved",
  tasks: [
    { key: "cs-exam", title: "Study", detail: "Chapter 5", priority: "high", due: "2026-12-22T23:59:00-05:00", owner: "you", project: "", provider: "" },
    { key: "ray", title: "Finish setup", detail: "", priority: "normal", owner: "you", project: "", provider: "", depends_on: ["cs-exam"] },
  ],
};

afterEach(() => vi.unstubAllGlobals());

it("renders the plan from a tool trace and links the stable id", () => {
  vi.stubGlobal("React", React);
  const cards = plansIn([{ stage: "tool", detail: { plans: [plan] } }]);
  const html = renderToStaticMarkup(React.createElement(PlanCard, { plan: cards[0] }));
  for (const text of [plan.link, plan.title, "approved", "Study", "Due ", "high", "normal", "No due date"]) {
    expect(html).toContain(text);
  }
  expect(plansIn([{ stage: "agent", detail: { plans: [plan] } }])).toEqual([]);
  expect(plansIn([{ stage: "tool", detail: { statuses: ["failed"] } }])).toEqual([]);
});

it("shows details and resolves dependency names in Planner", () => {
  vi.stubGlobal("React", React);
  const html = renderToStaticMarkup(React.createElement(PlanCard, { plan, full: true }));
  expect(html).toContain("Chapter 5");
  expect(html).toContain("After Study");
  expect(html).toContain("Version 2");
});
