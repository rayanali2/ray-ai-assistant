"use client";

import { FolderPlus, Plus, Sparkles, Target, Trash2, X } from "lucide-react";
import Link from "next/link";
import { useState, type FormEvent } from "react";

import { Ring } from "@/components/planner/ring";
import { TaskList } from "@/components/planner/today-view";
import { deleteMemory } from "@/lib/memory";
import { createGoal, inOrder, type PlannerData } from "@/lib/planner";
import { createProject, updateProject } from "@/lib/projects";
import { createTask, type Task } from "@/lib/tasks";

export function ProjectsGoalsView({
  data,
  now,
  finish,
  busy,
  reload,
}: {
  data: PlannerData;
  now: Date;
  finish: (task: Task) => void;
  busy: string | null;
  reload: () => Promise<void>;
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

  const activeProjects = data.projects.filter((project) => project.status !== "archived");
  const isGmiProject = (name: string, desc: string, stack: string[]) =>
    /gmi/i.test(name) || /gmi/i.test(desc) || stack.some((s) => /gmi/i.test(s));
  const visibleProjects =
    filter === "gmi"
      ? activeProjects.filter((p) => isGmiProject(p.name, p.description, p.technology_stack))
      : activeProjects;

  const saveProject = async (event: FormEvent) => {
    event.preventDefault();
    if (!projName.trim()) return;
    await createProject({
      name: projName.trim(),
      description: projDesc.trim(),
      status: "active",
      technology_stack: projGmi ? ["GMI"] : [],
    }).catch(() => undefined);
    setProjName("");
    setProjDesc("");
    setAddingProject(false);
    await reload();
  };

  const saveGoal = async (event: FormEvent) => {
    event.preventDefault();
    if (!goalText.trim()) return;
    await createGoal({
      content: goalText.trim(),
      importance: 4,
      project_id: goalProjectId || null,
    }).catch(() => undefined);
    setGoalText("");
    setGoalProjectId("");
    setAddingGoal(false);
    await reload();
  };

  const addTaskToProject = async (event: FormEvent, projectId: string) => {
    event.preventDefault();
    if (!quickTaskTitle.trim()) return;
    await createTask({
      title: quickTaskTitle.trim(),
      description: "",
      project_id: projectId,
      status: "todo",
      priority: "medium",
      category: "gmi",
    }).catch(() => undefined);
    setQuickTaskTitle("");
    setQuickTaskProj(null);
    await reload();
  };

  return (
    <>
      <header className="pl-heading">
        <div>
          <span className="pl-eyebrow">GMI & 2027 Milestones</span>
          <h1>Projects & Goals</h1>
        </div>
        <div className="pl-btn-group">
          <div className="pl-seg" role="tablist" aria-label="Filter projects">
            <button type="button" role="tab" aria-selected={filter === "all"} onClick={() => setFilter("all")}>
              All
            </button>
            <button type="button" role="tab" aria-selected={filter === "gmi"} onClick={() => setFilter("gmi")}>
              GMI
            </button>
          </div>
          <button type="button" className="pl-soft-btn" onClick={() => setAddingGoal((v) => !v)}>
            <Target aria-hidden="true" /> Goal
          </button>
          <button type="button" className="pl-primary-sm" onClick={() => setAddingProject((v) => !v)}>
            <FolderPlus aria-hidden="true" /> Project
          </button>
        </div>
      </header>

      {addingProject && (
        <form className="pl-card pl-form-banner" onSubmit={(e) => void saveProject(e)}>
          <div className="pl-card-bar">
            <h2>New project</h2>
            <button type="button" className="pl-icon-ghost" aria-label="Close" onClick={() => setAddingProject(false)}>
              <X aria-hidden="true" />
            </button>
          </div>
          <div className="pl-form-grid">
            <input aria-label="Project name" placeholder="Project name (e.g. GMI Launch)" value={projName} onChange={(e) => setProjName(e.target.value)} autoFocus />
            <input aria-label="Short description" placeholder="What does done look like?" value={projDesc} onChange={(e) => setProjDesc(e.target.value)} />
          </div>
          <div className="pl-form-actions">
            <label className="pl-check-inline">
              <input type="checkbox" checked={projGmi} onChange={(e) => setProjGmi(e.target.checked)} />
              <span>Tag as GMI project</span>
            </label>
            <button type="submit" className="pl-primary-sm" disabled={!projName.trim()}>Create project</button>
          </div>
        </form>
      )}

      {addingGoal && (
        <form className="pl-card pl-form-banner" onSubmit={(e) => void saveGoal(e)}>
          <div className="pl-card-bar">
            <h2>Add a 2027 goal</h2>
            <button type="button" className="pl-icon-ghost" aria-label="Close" onClick={() => setAddingGoal(false)}>
              <X aria-hidden="true" />
            </button>
          </div>
          <p className="pl-empty">Saved directly into Ray&apos;s memory so Ray remembers it in conversations.</p>
          <div className="pl-form-grid">
            <input aria-label="Goal" placeholder="Write a concrete 2027 goal or milestone…" value={goalText} onChange={(e) => setGoalText(e.target.value)} autoFocus />
            <select aria-label="Link to project (optional)" value={goalProjectId} onChange={(e) => setGoalProjectId(e.target.value)}>
              <option value="">Personal / General 2027 goal</option>
              {activeProjects.map((p) => <option key={p.id} value={p.id}>{p.name}</option>)}
            </select>
          </div>
          <div className="pl-form-actions">
            <button type="submit" className="pl-primary-sm" disabled={!goalText.trim()}>Save to Ray memory</button>
          </div>
        </form>
      )}

      <section className="pl-card pl-goals-card" aria-labelledby="goals-heading">
        <header className="pl-card-bar">
          <div>
            <h2 id="goals-heading">2027 Goals</h2>
            <p>Synced with Ray&apos;s goal memories</p>
          </div>
          <Link className="pl-link" href="/memory">Manage memory</Link>
        </header>
        {data.state.goals.length === 0 ? (
          <div className="pl-empty-box">
            <p>No 2027 goals recorded yet. Add one here or tell Ray your goals in chat.</p>
            <button type="button" className="pl-soft-btn" onClick={() => setAddingGoal(true)}>
              <Target aria-hidden="true" /> Add first 2027 goal
            </button>
          </div>
        ) : (
          <ul className="pl-goals-list">
            {data.state.goals.map((goal) => {
              const linked = data.projects.find((p) => p.id === goal.project_id);
              return (
                <li key={goal.id}>
                  <Sparkles className="pl-goal-icon" aria-hidden="true" />
                  <div>
                    <b>{goal.content}</b>
                    <small>{linked ? `${linked.name} · ` : ""}Ray memory</small>
                  </div>
                  <button
                    type="button"
                    className="pl-icon-ghost"
                    aria-label="Remove goal"
                    onClick={() => void deleteMemory(goal.id).then(reload)}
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
        <Link className="pl-link" href="/projects">All project settings</Link>
      </div>

      {visibleProjects.length === 0 ? (
        <div className="pl-card pl-empty-box">
          <p>
            {filter === "gmi"
              ? "No GMI-tagged projects yet. Create one above or tag an existing project with GMI."
              : "No projects yet. Tell Ray about a project or create your first GMI project above."}
          </p>
          <button type="button" className="pl-soft-btn" onClick={() => setAddingProject(true)}>
            <FolderPlus aria-hidden="true" /> Create project
          </button>
        </div>
      ) : (
        <div className="pl-grid pl-projects">
          {visibleProjects.map((project) => {
            const all = data.tasks.filter((task) => task.project_id === project.id && task.status !== "cancelled");
            const open = inOrder(all);
            const share = project.progress !== null
              ? project.progress / 100
              : all.length
                ? (all.length - open.length) / all.length
                : null;
            const gmi = isGmiProject(project.name, project.description, project.technology_stack);
            const mems = data.state.project_memories.filter((m) => m.project_id === project.id);
            return (
              <section key={project.id} className="pl-card pl-project-card">
                <header className="pl-project">
                  <Ring
                    share={share}
                    size={72}
                    label={share === null ? "Progress is not known" : `${Math.round(share * 100)} percent done`}
                  >
                    <span>{share === null ? "–" : `${Math.round(share * 100)}%`}</span>
                  </Ring>
                  <div className="pl-project-head-copy">
                    <div className="pl-project-badges">
                      {gmi && <span className="pl-gmi-badge">GMI</span>}
                      <span className="pl-tag">{project.status}</span>
                    </div>
                    <h3>{project.name}</h3>
                    <p>{project.description || "No description yet."}</p>
                  </div>
                </header>

                <div className="pl-project-progress-row">
                  <label>
                    <small>Manual progress</small>
                    <input
                      type="range"
                      min={0}
                      max={100}
                      step={5}
                      value={project.progress ?? (share !== null ? Math.round(share * 100) : 0)}
                      onChange={(e) => void updateProject(project.id, { progress: Number(e.target.value) }).then(reload)}
                    />
                  </label>
                </div>

                <TaskList tasks={open.slice(0, 4)} now={now} finish={finish} busy={busy} empty="No open tasks." />

                {mems.length > 0 && (
                  <p className="pl-proj-note">
                    <Sparkles aria-hidden="true" /> {mems[0].content}
                  </p>
                )}

                {quickTaskProj === project.id ? (
                  <form className="pl-inline-form" onSubmit={(e) => void addTaskToProject(e, project.id)}>
                    <input
                      aria-label="New project task"
                      placeholder="Add task to project…"
                      value={quickTaskTitle}
                      onChange={(e) => setQuickTaskTitle(e.target.value)}
                      autoFocus
                    />
                    <button type="submit" className="pl-primary-sm" disabled={!quickTaskTitle.trim()}>Add</button>
                    <button type="button" className="pl-icon-ghost" aria-label="Cancel" onClick={() => setQuickTaskProj(null)}>
                      <X aria-hidden="true" />
                    </button>
                  </form>
                ) : (
                  <div className="pl-project-foot">
                    <button type="button" className="pl-text-add" onClick={() => setQuickTaskProj(project.id)}>
                      <Plus aria-hidden="true" /> Add task
                    </button>
                    {open.length > 4 && <Link className="pl-link" href="/tasks">{open.length - 4} more</Link>}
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
