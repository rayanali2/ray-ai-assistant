"use client";

import { CheckCircle2, Pencil, Play, Plus, Sparkles, Trash2, X } from "lucide-react";
import { useState, type FormEvent } from "react";

import { PlanCard } from "@/components/plan-card";
import { SectionError } from "@/components/planner/section-error";
import {
  approvePlan,
  DEFAULT_TIMEZONE,
  discardPlan,
  editPlan,
  fromField,
  reviewPlan,
  startPlan,
  toField,
  type PlannerData,
  type PlannerSection,
  type PlanReview,
  type SavedPlan,
} from "@/lib/planner";

interface DraftTask {
  key: string;
  title: string;
  detail: string;
  due: string;
  priority: "high" | "normal" | "low";
  owner: "you" | "firstmate" | "worker";
  project: string;
  provider: string;
  depends_on: string[];
  acceptance: string[];
}

export function PlansView({
  data,
  tz = DEFAULT_TIMEZONE,
  selectedPlanId,
  onSelectPlan,
  reload,
  retrySection,
  retrying,
}: {
  data: PlannerData;
  tz?: string;
  selectedPlanId: string | null;
  onSelectPlan: (id: string | null) => void;
  reload: () => Promise<void>;
  retrySection: (section: PlannerSection) => Promise<void>;
  retrying: PlannerSection | null;
}) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [draftGoals, setDraftGoals] = useState("");
  const [draftConstraints, setDraftConstraints] = useState("");
  const [draftTasks, setDraftTasks] = useState<DraftTask[]>([]);

  const [busyAction, setBusyAction] = useState<string | null>(null);
  // A change by voice meanwhile makes a newer version, which saving this one must not undo.
  const [editingVersion, setEditingVersion] = useState(1);
  const [confirmingId, setConfirmingId] = useState<string | null>(null);
  const [notice, setNotice] = useState<{ text: string; bad?: boolean } | null>(null);
  const [reviews, setReviews] = useState<Record<string, PlanReview>>({});

  const visiblePlans = selectedPlanId
    ? data.plans.filter((p) => p.plan === selectedPlanId)
    : data.plans;

  const startEditing = (plan: SavedPlan) => {
    setEditingVersion(plan.version);
    setNotice(null);
    setEditingId(plan.plan);
    setDraftTitle(plan.title);
    setDraftGoals((plan.goals ?? []).join("\n"));
    setDraftConstraints((plan.constraints ?? []).join("\n"));
    setDraftTasks(
      plan.tasks.map((task) => ({
        key: task.key,
        title: task.title,
        detail: task.detail ?? "",
        due: toField(task.due, tz),
        priority: task.priority ?? "normal",
        owner: task.owner ?? "you",
        project: task.project ?? "",
        provider: task.provider ?? "",
        depends_on: task.depends_on ?? [],
        acceptance: task.acceptance ?? [],
      })),
    );
  };

  const saveEdit = async (event: FormEvent, plan: SavedPlan) => {
    event.preventDefault();
    const cleanedTitle = draftTitle.trim();
    const cleanedTasks = draftTasks
      .map((t) => ({
        key: t.key || undefined,
        title: t.title.trim(),
        detail: t.detail.trim(),
        due: t.due ? fromField(t.due, tz) : null,
        priority: t.priority,
        owner: t.owner,
        project: t.project.trim(),
        provider: t.provider.trim(),
        depends_on: t.depends_on,
        acceptance: t.acceptance,
      }))
      .filter((t) => t.title.length >= 3);

    if (cleanedTitle.length < 3 || cleanedTasks.length === 0) {
      setNotice({ text: "Give the plan a title and at least one task (3+ characters).", bad: true });
      return;
    }

    setBusyAction(`edit:${plan.plan}`);
    setNotice(null);
    try {
      await editPlan(plan.plan, {
        title: cleanedTitle,
        goals: draftGoals
          .split("\n")
          .map((line) => line.trim())
          .filter(Boolean),
        constraints: draftConstraints
          .split("\n")
          .map((line) => line.trim())
          .filter(Boolean),
        decisions: plan.decisions ?? [],
        questions: plan.questions ?? [],
        tasks: cleanedTasks,
        version: editingVersion,
      });
      setEditingId(null);
      setNotice({ text: "Saved a new version of the plan." });
      await reload();
    } catch (reason) {
      setNotice({
        text: reason instanceof Error ? reason.message : "Could not save plan.",
        bad: true,
      });
    }
    setBusyAction(null);
  };

  const runReview = async (plan: SavedPlan) => {
    setBusyAction(`review:${plan.plan}`);
    setNotice(null);
    try {
      const result = await reviewPlan(plan.plan);
      setReviews((prev) => ({ ...prev, [plan.plan]: result }));
    } catch (reason) {
      setNotice({
        text: reason instanceof Error ? reason.message : "Could not review plan right now.",
        bad: true,
      });
    }
    setBusyAction(null);
  };

  const runDiscard = async (plan: SavedPlan) => {
    setBusyAction(`discard:${plan.plan}`);
    try {
      await discardPlan(plan.plan);
      setNotice({ text: `“${plan.title}” is put away. Workflows still has it.` });
      await reload();
    } catch (reason) {
      setNotice({
        text: reason instanceof Error ? reason.message : "Could not put the plan away.",
        bad: true,
      });
    }
    setBusyAction(null);
  };

  const runApprove = async (plan: SavedPlan) => {
    setBusyAction(`approve:${plan.plan}`);
    setNotice(null);
    try {
      await approvePlan(plan.plan);
      setNotice({ text: `Approved “${plan.title}”. Ready to start.` });
      await reload();
    } catch (reason) {
      setNotice({
        text: reason instanceof Error ? reason.message : "Could not approve plan.",
        bad: true,
      });
    }
    setBusyAction(null);
  };

  /** Tasks for agents use the owner's accounts, so the button says that before it does it. */
  const agentTasks = (plan: SavedPlan) => plan.tasks.filter((task) => task.owner !== "you").length;

  const runStart = async (plan: SavedPlan) => {
    const forAgents = agentTasks(plan);
    if (forAgents > 0 && confirmingId !== plan.plan) {
      setConfirmingId(plan.plan);
      setNotice({
        text: `This gives ${forAgents} ${forAgents === 1 ? "task" : "tasks"} to coding agents, which work on branches of their own and use your accounts. Press again to start.`,
      });
      return;
    }
    setConfirmingId(null);
    setBusyAction(`start:${plan.plan}`);
    setNotice(null);
    try {
      await startPlan(plan.plan, plan.version);
      setNotice({
        text: forAgents > 0
          ? `“${plan.title}” is started. Your tasks are in Planner, and Workflows shows when the agents begin.`
          : `“${plan.title}” is started. Its tasks are in Planner.`,
      });
      await reload();
    } catch (reason) {
      setNotice({
        text: reason instanceof Error ? reason.message : "Could not start plan.",
        bad: true,
      });
    }
    setBusyAction(null);
  };

  const updateDraftTask = (index: number, patch: Partial<DraftTask>) => {
    setDraftTasks((prev) => prev.map((item, idx) => (idx === index ? { ...item, ...patch } : item)));
  };

  const addDraftTask = () => {
    setDraftTasks((prev) => [
      ...prev,
      {
        key: "",
        title: "",
        detail: "",
        due: "",
        priority: "normal",
        owner: "you",
        project: "",
        provider: "",
        depends_on: [],
        acceptance: [],
      },
    ]);
  };

  const removeDraftTask = (index: number) => {
    setDraftTasks((prev) => prev.filter((_, idx) => idx !== index));
  };

  return (
    <>
      <header className="pl-heading">
        <div>
          <h1>Plans</h1>
        </div>
        {selectedPlanId && (
          <button type="button" className="pl-soft-btn" onClick={() => onSelectPlan(null)}>
            All plans
          </button>
        )}
      </header>

      {data.errors.plans && (
        <SectionError
          message={data.errors.plans}
          onRetry={() => void retrySection("plans")}
          busy={retrying === "plans"}
        />
      )}

      {notice && (
        <p className="pl-inline-note" role={notice.bad ? "alert" : "status"} data-bad={notice.bad || undefined}>
          {notice.text}
        </p>
      )}

      {!data.errors.plans && data.plans.length === 0 && (
        <div className="pl-card pl-empty-box">
          <p>No saved plans yet. Ask Ray in chat to draft a plan and it will appear here to edit, review, approve, and start.</p>
        </div>
      )}

      {!data.errors.plans && selectedPlanId && data.plans.length > 0 && visiblePlans.length === 0 && (
        <div className="pl-card pl-empty-box">
          <p>That plan could not be found.</p>
          <button type="button" className="pl-soft-btn" onClick={() => onSelectPlan(null)}>
            Show all plans
          </button>
        </div>
      )}

      <div className="pl-plans-stack">
        {visiblePlans.map((plan) => {
          const isOpen = selectedPlanId === plan.plan || visiblePlans.length === 1;
          const isEditing = editingId === plan.plan;
          const canEdit = plan.status === "draft" || plan.status === "approved";
          const canApprove = plan.status === "draft";
          const canStart = plan.status === "draft" || plan.status === "approved";
          const review = reviews[plan.plan];

          return (
            <article key={plan.plan} className="pl-card pl-plan-shell">
              {isEditing ? (
                <form
                  className="pl-plan-editor"
                  onSubmit={(e) => void saveEdit(e, plan)}
                  onKeyDown={(e) => {
                    if (e.key === "Escape") setEditingId(null);
                  }}
                >
                  <header className="pl-card-bar">
                    <h2>Edit plan</h2>
                    <button
                      type="button"
                      className="pl-icon-ghost"
                      aria-label="Cancel edit"
                      onClick={() => setEditingId(null)}
                    >
                      <X aria-hidden="true" />
                    </button>
                  </header>

                  <div className="pl-plan-fields">
                    <label htmlFor={`plan-title-${plan.plan}`}>
                      <span>Title</span>
                      <input
                        id={`plan-title-${plan.plan}`}
                        name="plan_title"
                        value={draftTitle}
                        onChange={(e) => setDraftTitle(e.target.value)}
                        autoFocus
                      />
                    </label>
                    <label htmlFor={`plan-goals-${plan.plan}`}>
                      <span>Goals (one per line)</span>
                      <textarea
                        id={`plan-goals-${plan.plan}`}
                        name="plan_goals"
                        rows={2}
                        value={draftGoals}
                        onChange={(e) => setDraftGoals(e.target.value)}
                      />
                    </label>
                    <label htmlFor={`plan-constraints-${plan.plan}`}>
                      <span>Constraints (one per line)</span>
                      <textarea
                        id={`plan-constraints-${plan.plan}`}
                        name="plan_constraints"
                        rows={2}
                        value={draftConstraints}
                        onChange={(e) => setDraftConstraints(e.target.value)}
                      />
                    </label>
                  </div>

                  <div className="pl-plan-task-list">
                    <div className="pl-card-bar">
                      <h3>Tasks</h3>
                      <button type="button" className="pl-soft-btn" onClick={addDraftTask}>
                        <Plus aria-hidden="true" /> Add task
                      </button>
                    </div>
                    {draftTasks.map((task, idx) => (
                      <div key={idx} className="pl-plan-task-row">
                        <div className="pl-form-grid">
                          <input
                            id={`plan-task-title-${plan.plan}-${idx}`}
                            name={`task_title_${idx}`}
                            aria-label={`Task ${idx + 1} title`}
                            placeholder="Task title…"
                            value={task.title}
                            onChange={(e) => updateDraftTask(idx, { title: e.target.value })}
                          />
                          <input
                            id={`plan-task-due-${plan.plan}-${idx}`}
                            name={`task_due_${idx}`}
                            type="datetime-local"
                            aria-label={`Task ${idx + 1} due date`}
                            value={task.due}
                            onChange={(e) => updateDraftTask(idx, { due: e.target.value })}
                          />
                          <select
                            id={`plan-task-prio-${plan.plan}-${idx}`}
                            name={`task_priority_${idx}`}
                            aria-label={`Task ${idx + 1} priority`}
                            value={task.priority}
                            onChange={(e) =>
                              updateDraftTask(idx, { priority: e.target.value as DraftTask["priority"] })
                            }
                          >
                            <option value="high">High priority</option>
                            <option value="normal">Normal priority</option>
                            <option value="low">Low priority</option>
                          </select>
                        </div>
                        <div className="pl-inline-form pl-inline-form-tight">
                          <input
                            id={`plan-task-detail-${plan.plan}-${idx}`}
                            name={`task_detail_${idx}`}
                            aria-label={`Task ${idx + 1} detail`}
                            placeholder="Notes or detail (optional)"
                            value={task.detail}
                            onChange={(e) => updateDraftTask(idx, { detail: e.target.value })}
                          />
                          {draftTasks.length > 1 && (
                            <button
                              type="button"
                              className="pl-icon-ghost"
                              aria-label={`Remove task ${idx + 1}`}
                              onClick={() => removeDraftTask(idx)}
                            >
                              <Trash2 aria-hidden="true" />
                            </button>
                          )}
                        </div>
                      </div>
                    ))}
                  </div>

                  <div className="pl-form-actions">
                    <div className="pl-btn-group">
                      <button
                        type="submit"
                        className="pl-primary-sm"
                        disabled={busyAction !== null}
                      >
                        {busyAction === `edit:${plan.plan}` ? "Saving…" : "Save version"}
                      </button>
                      <button type="button" className="pl-quiet" onClick={() => setEditingId(null)}>
                        Cancel
                      </button>
                    </div>
                  </div>
                </form>
              ) : (
                <>
                  <PlanCard
                    plan={plan}
                    full={isOpen}
                    tz={tz}
                    onOpen={!isOpen ? () => onSelectPlan(plan.plan) : undefined}
                  />

                  <div className="pl-plan-actions">
                    {!isOpen && (
                      <button
                        type="button"
                        className="pl-soft-btn"
                        onClick={() => onSelectPlan(plan.plan)}
                      >
                        Open
                      </button>
                    )}
                    {canEdit && (
                      <button
                        type="button"
                        className="pl-soft-btn"
                        disabled={busyAction !== null}
                        onClick={() => startEditing(plan)}
                      >
                        <Pencil aria-hidden="true" /> Edit
                      </button>
                    )}
                    <button
                      type="button"
                      className="pl-soft-btn"
                      disabled={busyAction !== null}
                      onClick={() => void runReview(plan)}
                    >
                      <Sparkles aria-hidden="true" />
                      {busyAction === `review:${plan.plan}` ? "Reviewing…" : "Review"}
                    </button>
                    {canApprove && (
                      <button
                        type="button"
                        className="pl-soft-btn"
                        disabled={busyAction !== null}
                        onClick={() => void runApprove(plan)}
                      >
                        <CheckCircle2 aria-hidden="true" />
                        {busyAction === `approve:${plan.plan}` ? "Approving…" : "Approve"}
                      </button>
                    )}
                    {canStart && (
                      <button
                        type="button"
                        className="pl-soft-btn"
                        disabled={busyAction !== null}
                        onClick={() => void runDiscard(plan)}
                      >
                        <Trash2 aria-hidden="true" />
                        {busyAction === `discard:${plan.plan}` ? "Putting away…" : "Discard"}
                      </button>
                    )}
                    {canStart && (
                      <button
                        type="button"
                        className="pl-primary-sm"
                        disabled={busyAction !== null}
                        onClick={() => void runStart(plan)}
                      >
                        <Play aria-hidden="true" />
                        {busyAction === `start:${plan.plan}` ? "Starting…" : confirmingId === plan.plan ? "Start with agents" : "Start plan"}
                      </button>
                    )}
                  </div>

                  {review && (
                    <div className="pl-plan-review" aria-label="Plan review">
                      <div className="pl-card-bar">
                        <b>Review (v{review.version})</b>
                        <small>{review.provider}</small>
                      </div>
                      <p>{review.feedback}</p>
                    </div>
                  )}
                </>
              )}
            </article>
          );
        })}
      </div>
    </>
  );
}
