"use client";

import { CheckCircle2, FolderPlus, Plus, Sparkles, Target, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { Ring } from "@/components/planner/ring";
import { SectionError } from "@/components/planner/section-error";
import { TaskList, type TaskRowActions } from "@/components/planner/task-list";
import { describeJob } from "@/lib/jobs";
import { deleteMemory } from "@/lib/memory";
import {
  activeAgentJobs,
  createGoal,
  DEFAULT_TIMEZONE,
  deliveredAgentJobs,
  inOrder,
  isGmiProject,
  type PlannerData,
  type PlannerSection,
} from "@/lib/planner";
import { createProject, updateProject } from "@/lib/projects";
import { createTask } from "@/lib/tasks";

export function ProjectsGoalsView({
  data,
  now,
  tz = DEFAULT_TIMEZONE,
  taskActions,
  busy,
  reload,
  retrySection,
  retrying,
}: {
  data: PlannerData;
  now: Date;
  tz?: string;
  taskActions: TaskRowActions;
  busy: string | null;
  reload: () => Promise<void>;
  retrySection: (section: PlannerSection) => Promise<void>;
  retrying: PlannerSection | null;
}) {
  const [filter, setFilter] = useState<"all" | "gmi">("all");
  const [addingProject, setAddingProject] = useState(false);
  const [projName, setProjName] = useState("");
  const [projDesc, setProjDesc] = useState("");
  const [projGmi, setProjGmi] = useState(true);

  const [addingGoal, setAddingGoal] = useState(false);
  const [goalText, setGoalText] = useState("");
  const [goalProjectId, setGoalProjectId] = useState("");

  const [quickTaskProj, setQuickTaskProj] = useState<string | null>(null);
  const [quickTaskTitle, setQuickTaskTitle] = useState("");
  const [formError, setFormError] = useState<string | null>(null);

  const activeProjects = data.projects.filter((project) => project.status !== "archived");
  const visibleProjects =
    filter === "gmi" ? activeProjects.filter((p) => isGmiProject(p)) : activeProjects;

  // Ray also keeps goals it picked up in conversation. Those are its notes, not milestones.
  const milestones = data.state.goals.filter((goal) => goal.source === "user");
  const noted = data.state.goals.length - milestones.length;
  const runningJobs = activeAgentJobs(data.jobs);
  const shippedJobs = deliveredAgentJobs(data.jobs);
  const recentlyDoneTasks = data.tasks
    .filter((t) => t.status === "done" && t.project_id !== null)
    .sort((a, b) => (b.completed_at ?? "").localeCompare(a.completed_at ?? ""))
    .slice(0, 6);
  const projectById = new Map(data.projects.map((p) => [p.id, p]));

  const saveProject = async (event: FormEvent) => {
    event.preventDefault();
    if (!projName.trim()) return;
    setFormError(null);
    try {
      await createProject({
        name: projName.trim(),
        description: projDesc.trim(),
        status: "active",
        technology_stack: projGmi ? ["GMI"] : [],
      });
      setProjName("");
      setProjDesc("");
      setAddingProject(false);
      await reload();
    } catch {
      setFormError("Could not create project.");
    }
  };

  const saveGoal = async (event: FormEvent) => {
    event.preventDefault();
    if (!goalText.trim()) return;
    setFormError(null);
    try {
      await createGoal({
        content: goalText.trim(),
        importance: 4,
        project_id: goalProjectId || null,
      });
      setGoalText("");
      setGoalProjectId("");
      setAddingGoal(false);
      await reload();
    } catch {
      setFormError("Could not save milestone.");
    }
  };

  const addTaskToProject = async (event: FormEvent, projectId: string) => {
    event.preventDefault();
    if (!quickTaskTitle.trim()) return;
    setFormError(null);
    try {
      await createTask({
        title: quickTaskTitle.trim(),
        description: "",
        project_id: projectId,
        status: "todo",
        priority: "medium",
        category: "gmi",
      });
      setQuickTaskTitle("");
      setQuickTaskProj(null);
      await reload();
    } catch {
      setFormError("Could not add task to project.");
    }
  };

  return (
    <>
      <header className="pl-heading">
        <div>
          <h1>Projects</h1>
        </div>
        <div className="pl-btn-group">
          <div className="pl-seg" role="tablist" aria-label="Filter projects">
            <button
              type="button"
              role="tab"
              aria-selected={filter === "all"}
              onClick={() => setFilter("all")}
            >
              All
            </button>
            <button
              type="button"
              role="tab"
              aria-selected={filter === "gmi"}
              onClick={() => setFilter("gmi")}
            >
              GMI
            </button>
          </div>
          <button type="button" className="pl-soft-btn" onClick={() => setAddingGoal((v) => !v)}>
            <Target aria-hidden="true" /> Milestone
          </button>
          <button
            type="button"
            className="pl-primary-sm"
            onClick={() => setAddingProject((v) => !v)}
          >
            <FolderPlus aria-hidden="true" /> Project
          </button>
        </div>
      </header>

      {(data.errors.projects || data.errors.jobs || data.errors.tasks) && (
        <div className="pl-err-stack">
          {data.errors.projects && (
            <SectionError
              message={data.errors.projects}
              onRetry={() => void retrySection("projects")}
              busy={retrying === "projects"}
            />
          )}
          {data.errors.jobs && (
            <SectionError
              message={data.errors.jobs}
              onRetry={() => void retrySection("jobs")}
              busy={retrying === "jobs"}
            />
          )}
          {data.errors.tasks && (
            <SectionError
              message={data.errors.tasks}
              onRetry={() => void retrySection("tasks")}
              busy={retrying === "tasks"}
            />
          )}
        </div>
      )}

      {formError && (
        <p className="pl-inline-err" role="alert">
          {formError}
        </p>
      )}

      {addingProject && (
        <form
          className="pl-card pl-form-banner"
          onSubmit={(e) => void saveProject(e)}
          onKeyDown={(e) => {
            if (e.key === "Escape") setAddingProject(false);
          }}
        >
          <div className="pl-card-bar">
            <h2>New project</h2>
            <button
              type="button"
              className="pl-icon-ghost"
              aria-label="Close"
              onClick={() => setAddingProject(false)}
            >
              <X aria-hidden="true" />
            </button>
          </div>
          <div className="pl-form-grid">
            <input
              id="project-name"
              name="project_name"
              aria-label="Project name"
              placeholder="Project name (e.g. GMI Launch)"
              value={projName}
              onChange={(e) => setProjName(e.target.value)}
              autoFocus
            />
            <input
              id="project-desc"
              name="project_description"
              aria-label="Short description"
              placeholder="What does done look like?"
              value={projDesc}
              onChange={(e) => setProjDesc(e.target.value)}
            />
          </div>
          <div className="pl-form-actions">
            <label className="pl-check-inline" htmlFor="project-gmi">
              <input
                id="project-gmi"
                name="project_gmi"
                type="checkbox"
                checked={projGmi}
                onChange={(e) => setProjGmi(e.target.checked)}
              />
              <span>Tag as GMI project</span>
            </label>
            <button type="submit" className="pl-primary-sm" disabled={!projName.trim()}>
              Create project
            </button>
          </div>
        </form>
      )}

      {addingGoal && (
        <form
          className="pl-card pl-form-banner"
          onSubmit={(e) => void saveGoal(e)}
          onKeyDown={(e) => {
            if (e.key === "Escape") setAddingGoal(false);
          }}
        >
          <div className="pl-card-bar">
            <h2>Add milestone</h2>
            <button
              type="button"
              className="pl-icon-ghost"
              aria-label="Close"
              onClick={() => setAddingGoal(false)}
            >
              <X aria-hidden="true" />
            </button>
          </div>
          <div className="pl-form-grid">
            <input
              id="goal-text"
              name="goal_content"
              aria-label="Milestone"
              placeholder="Write a concrete milestone…"
              value={goalText}
              onChange={(e) => setGoalText(e.target.value)}
              autoFocus
            />
            <select
              id="goal-project"
              name="goal_project"
              aria-label="Link to project (optional)"
              value={goalProjectId}
              onChange={(e) => setGoalProjectId(e.target.value)}
            >
              <option value="">General milestone</option>
              {activeProjects.map((p) => (
                <option key={p.id} value={p.id}>
                  {p.name}
                </option>
              ))}
            </select>
          </div>
          <div className="pl-form-actions">
            <button type="submit" className="pl-primary-sm" disabled={!goalText.trim()}>
              Save milestone
            </button>
          </div>
        </form>
      )}

      {/* Active agent work + delivered output from real jobs */}
      <div className="pl-grid pl-proj-work-row">
        <section className="pl-card pl-span-6" aria-labelledby="agent-work-heading">
          <header className="pl-card-bar">
            <h2 id="agent-work-heading">Agent work in progress</h2>
            {runningJobs.length > 0 && <span className="pl-tag">{runningJobs.length} active</span>}
          </header>
          {runningJobs.length === 0 ? (
            <p className="pl-empty">No agent jobs running right now.</p>
          ) : (
            <ul className="pl-jobs">
              {runningJobs.slice(0, 6).map((job) => {
                const info = describeJob(job);
                return (
                  <li key={job.id} data-state={job.state}>
                    <Link href={job.conversation_id ? `/?conversation=${job.conversation_id}` : "/"}>
                      <b>{job.title}</b>
                      <small>
                        {job.activity || info.state}
                        {info.facts ? ` · ${info.facts}` : ""}
                      </small>
                    </Link>
                  </li>
                );
              })}
            </ul>
          )}
        </section>

        <section className="pl-card pl-span-6" aria-labelledby="delivered-heading">
          <header className="pl-card-bar">
            <h2 id="delivered-heading">Delivered</h2>
            {shippedJobs.length + recentlyDoneTasks.length > 0 && (
              <span className="pl-tag">
                {shippedJobs.length} {shippedJobs.length === 1 ? "job" : "jobs"}
                {recentlyDoneTasks.length > 0 ? ` · ${recentlyDoneTasks.length} tasks` : ""}
              </span>
            )}
          </header>
          {shippedJobs.length === 0 && recentlyDoneTasks.length === 0 ? (
            <p className="pl-empty">Finished agent work and completed project tasks appear here.</p>
          ) : (
            <ul className="pl-delivered-list">
              {shippedJobs.slice(0, 5).map((job) => {
                const info = describeJob(job);
                return (
                  <li key={job.id}>
                    <CheckCircle2 className="pl-goal-icon" aria-hidden="true" />
                    <div>
                      <b>{job.title}</b>
                      <small>
                        {job.activity || info.state}
                        {info.facts ? ` · ${info.facts}` : ""}
                        {info.files.length > 0
                          ? ` · ${info.files.length} ${info.files.length === 1 ? "file" : "files"}`
                          : ""}
                        {info.checks.length > 0 ? ` · ${info.checks.join(", ")}` : ""}
                      </small>
                    </div>
                  </li>
                );
              })}
              {recentlyDoneTasks.map((task) => {
                const proj = task.project_id ? projectById.get(task.project_id) : undefined;
                return (
                  <li key={task.id}>
                    <CheckCircle2 className="pl-goal-icon" aria-hidden="true" />
                    <div>
                      <b>{task.title}</b>
                      <small>{proj ? proj.name : "Project task"} · done</small>
                    </div>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </div>

      <section className="pl-card pl-goals-card" aria-labelledby="goals-heading">
        <header className="pl-card-bar">
          <h2 id="goals-heading">Milestones</h2>
          {noted > 0 && (
            <Link className="pl-link" href="/memory">
              {noted === 1 ? "1 goal" : `${noted} goals`} Ray remembers
            </Link>
          )}
        </header>
        {milestones.length === 0 ? (
          <div className="pl-empty-box">
            <p>No milestones recorded yet.</p>
            <button type="button" className="pl-soft-btn" onClick={() => setAddingGoal(true)}>
              <Target aria-hidden="true" /> Add milestone
            </button>
          </div>
        ) : (
          <ul className="pl-goals-list">
            {milestones.map((goal) => {
              const linked = data.projects.find((p) => p.id === goal.project_id);
              return (
                <li key={goal.id}>
                  <Sparkles className="pl-goal-icon" aria-hidden="true" />
                  <div>
                    <b>{goal.content}</b>
                    {linked && <small>{linked.name}</small>}
                  </div>
                  <button
                    type="button"
                    className="pl-icon-ghost"
                    aria-label="Remove milestone"
                    onClick={() =>
                      void deleteMemory(goal.id)
                        .then(reload)
                        .catch(() => setFormError("Could not remove milestone."))
                    }
                  >
                    <Trash2 aria-hidden="true" />
                  </button>
                </li>
              );
            })}
          </ul>
        )}
      </section>

      <div className="pl-section-head">
        <h2>{filter === "gmi" ? "GMI Projects" : "Active Projects"}</h2>
        <Link className="pl-link" href="/projects">
          Project settings
        </Link>
      </div>

      {visibleProjects.length === 0 ? (
        <div className="pl-card pl-empty-box">
          <p>
            {filter === "gmi"
              ? "No GMI-tagged projects yet."
              : "No active projects yet."}
          </p>
          <button type="button" className="pl-soft-btn" onClick={() => setAddingProject(true)}>
            <FolderPlus aria-hidden="true" /> Create project
          </button>
        </div>
      ) : (
        <div className="pl-grid pl-projects">
          {visibleProjects.map((project) => {
            const all = data.tasks.filter(
              (task) => task.project_id === project.id && task.status !== "cancelled",
            );
            const open = inOrder(all);
            const share =
              project.progress !== null
                ? project.progress / 100
                : all.length
                  ? (all.length - open.length) / all.length
                  : null;
            const gmi = isGmiProject(project);
            const mems = data.state.project_memories.filter((m) => m.project_id === project.id);

            return (
              <section key={project.id} className="pl-card pl-project-card">
                <header className="pl-project">
                  <Ring
                    share={share}
                    size={72}
                    label={
                      share === null
                        ? "Progress not set"
                        : `${Math.round(share * 100)} percent done`
                    }
                  >
                    <span>{share === null ? "–" : `${Math.round(share * 100)}%`}</span>
                  </Ring>
                  <div className="pl-project-head-copy">
                    <div className="pl-project-badges">
                      {gmi && <span className="pl-gmi-badge">GMI</span>}
                      <span className="pl-tag">{project.status}</span>
                    </div>
                    <h3>{project.name}</h3>
                    {project.description && <p>{project.description}</p>}
                  </div>
                </header>

                <div className="pl-project-progress-row">
                  <label htmlFor={`proj-progress-${project.id}`}>
                    <small>Progress</small>
                    <input
                      id={`proj-progress-${project.id}`}
                      name={`progress_${project.id}`}
                      type="range"
                      min={0}
                      max={100}
                      step={5}
                      value={project.progress ?? (share !== null ? Math.round(share * 100) : 0)}
                      onChange={(e) =>
                        void updateProject(project.id, { progress: Number(e.target.value) })
                          .then(reload)
                          .catch(() => setFormError("Could not update progress."))
                      }
                    />
                  </label>
                </div>

                <TaskList
                  tasks={open.slice(0, 4)}
                  now={now}
                  tz={tz}
                  actions={taskActions}
                  busy={busy}
                  empty="No open tasks."
                  compact
                />

                {mems.length > 0 && (
                  <p className="pl-proj-note">
                    <Sparkles aria-hidden="true" /> {mems[0].content}
                  </p>
                )}

                {quickTaskProj === project.id ? (
                  <form
                    className="pl-inline-form"
                    onSubmit={(e) => void addTaskToProject(e, project.id)}
                    onKeyDown={(e) => {
                      if (e.key === "Escape") setQuickTaskProj(null);
                    }}
                  >
                    <input
                      id={`proj-task-${project.id}`}
                      name="project_task"
                      aria-label="New project task"
                      placeholder="Add task…"
                      value={quickTaskTitle}
                      onChange={(e) => setQuickTaskTitle(e.target.value)}
                      autoFocus
                    />
                    <button
                      type="submit"
                      className="pl-primary-sm"
                      disabled={!quickTaskTitle.trim()}
                    >
                      Add
                    </button>
                    <button
                      type="button"
                      className="pl-icon-ghost"
                      aria-label="Cancel"
                      onClick={() => setQuickTaskProj(null)}
                    >
                      <X aria-hidden="true" />
                    </button>
                  </form>
                ) : (
                  <div className="pl-project-foot">
                    <button
                      type="button"
                      className="pl-text-add"
                      onClick={() => setQuickTaskProj(project.id)}
                    >
                      <Plus aria-hidden="true" /> Add task
                    </button>
                    {open.length > 4 && (
                      <Link className="pl-link" href="/tasks">
                        {open.length - 4} more
                      </Link>
                    )}
                  </div>
                )}
              </section>
            );
          })}
        </div>
      )}
    </>
  );
}
