"use client";

import { ArrowLeft, ArrowRight, CalendarDays, Check, ListChecks, FolderKanban, Plus, Sun, UserRound } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useState, type FormEvent } from "react";

import { PlanCard } from "@/components/plan-card";
import { BrainDump } from "@/components/planner/brain-dump";
import { Ring } from "@/components/planner/ring";
import { WeekMatrix } from "@/components/planner/week-matrix";
import { clock, dayKey, dueText, eventsOn, inOrder, isDueOn, isOpen, isOverdue, loadPlanner, progressOf, weekOf, type PlannerData } from "@/lib/planner";
import { describeJob } from "@/lib/jobs";
import { remaining, resetTime, STATE_TEXT, type Limit } from "@/lib/providers";
import { createTask, updateTask, type Task } from "@/lib/tasks";

const VIEWS = [
  { name: "Today", icon: Sun },
  { name: "My week", icon: CalendarDays },
  { name: "Plans", icon: ListChecks },
  { name: "Projects", icon: FolderKanban },
  { name: "Me", icon: UserRound },
] as const;
type View = (typeof VIEWS)[number]["name"];

interface Shared {
  data: PlannerData;
  now: Date;
  finish: (task: Task) => void;
  busy: string | null;
}

export default function PlannerPage() {
  return <Suspense><Planner /></Suspense>;
}

function Planner() {
  const planId = useSearchParams().get("plan");
  const [tab, setTab] = useState<View>("Today");
  const view = planId ? "Plans" : tab;
  const setView = (name: View) => {
    if (planId) window.history.replaceState(null, "", "/planner");
    setTab(name);
  };
  const [data, setData] = useState<PlannerData | null>(null);
  const [problem, setProblem] = useState<string | null>(null);
  const [busy, setBusy] = useState<string | null>(null);
  const [now, setNow] = useState<Date | null>(null);

  const load = useCallback(async () => {
    try {
      setData(await loadPlanner());
      setProblem(null);
    } catch {
      // What is on screen stays, and says that it may be old.
      setProblem("Ray did not answer, so this may be out of date.");
    }
    setNow(new Date());
  }, []);

  useEffect(() => {
    void load();
    const timer = window.setInterval(() => { if (!document.hidden) void load(); }, 60_000);
    return () => window.clearInterval(timer);
  }, [load]);

  const finish = async (task: Task) => {
    setBusy(task.id);
    try {
      await updateTask(task.id, { status: isOpen(task) ? "done" : "todo" });
      await load();
    } catch {
      setProblem("That change was not saved. Try again.");
    }
    setBusy(null);
  };

  const shared = data && now ? { data, now, finish: (task: Task) => void finish(task), busy } : null;
  return (
    <div className="pl">
      <nav className="pl-rail" aria-label="Planner">
        <Link href="/" className="pl-back"><ArrowLeft aria-hidden="true" /><span>Ray</span></Link>
        {VIEWS.map(({ name, icon: Icon }) => (
          <button key={name} type="button" aria-current={view === name ? "page" : undefined} onClick={() => setView(name)}>
            <Icon aria-hidden="true" /><span>{name}</span>
          </button>
        ))}
      </nav>
      <main key={view}>
        {problem && <p className="pl-problem" role="alert">{problem} <button type="button" onClick={() => void load()}>Try again</button></p>}
        {!shared && !problem && <p className="pl-loading" role="status">Getting your day</p>}
        {shared && view === "Today" && <Today {...shared} reload={load} />}
        {shared && view === "My week" && <Week {...shared} />}
        {shared && view === "Plans" && (
          <>
            <Heading title="Plans">
              {planId && <button type="button" className="pl-link" onClick={() => setView("Plans")}>All plans</button>}
            </Heading>
            {shared.data.plans.length === 0 && <p className="pl-empty">Ask Ray to save a plan. It will appear here.</p>}
            {planId && shared.data.plans.length > 0 && !shared.data.plans.some((p) => p.plan === planId) &&
              <p className="pl-empty">I couldn’t find that plan.</p>}
            {shared.data.plans.filter((plan) => !planId || plan.plan === planId).map((plan) =>
              <PlanCard key={plan.plan} plan={plan} full={!!planId} />
            )}
          </>
        )}
        {shared && view === "Projects" && <Projects {...shared} />}
        {shared && view === "Me" && <Me {...shared} />}
      </main>
    </div>
  );
}

function Heading({ title, children }: { title: string; children?: React.ReactNode }) {
  return <header className="pl-heading"><h1>{title}</h1>{children}</header>;
}

function Tasks({ tasks, now, finish, busy, empty }: Omit<Shared, "data"> & { tasks: Task[]; empty: string }) {
  if (tasks.length === 0) return <p className="pl-empty">{empty}</p>;
  return (
    <ul className="pl-tasks">
      {tasks.map((task) => (
        <li key={task.id}>
          <button type="button" role="checkbox" aria-checked={!isOpen(task)} aria-label={`Finish ${task.title}`} disabled={busy === task.id} onClick={() => finish(task)}>
            <Check aria-hidden="true" />
          </button>
          <div>
            <b>{task.title}</b>
            <small>
              {task.deadline && <span data-late={isOverdue(task, now) || undefined}>{isOverdue(task, now) ? "Late, was due " : "Due "}{dueText(task.deadline, now)}</span>}
              {(task.priority === "high" || task.priority === "urgent") && <span data-high>{task.priority === "urgent" ? "Urgent" : "Important"}</span>}
              {task.status === "blocked" && <span>Blocked</span>}
            </small>
          </div>
        </li>
      ))}
    </ul>
  );
}

function Today({ data, now, finish, busy, reload }: Shared & { reload: () => Promise<void> }) {
  const { done, total } = progressOf(data.tasks, now);
  const events = eventsOn(data.events, dayKey(now));
  const next = events.find((event) => new Date(event.end_time) > now);
  const jobs = data.jobs.filter((job) => ["running", "queued", "needs_you", "paused", "interrupted"].includes(job.state));
  const [title, setTitle] = useState("");
  const add = async (event: FormEvent) => {
    event.preventDefault();
    if (!title.trim()) return;
    await createTask({ title: title.trim(), description: "", status: "todo", priority: "medium" }).then(() => setTitle(""), () => undefined);
    await reload();
  };
  return (
    <>
      <Heading title={now.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })} />
      <div className="pl-grid">
        <section className="pl-card pl-lead" aria-label="Today so far">
          <Ring share={total ? done / total : null} label={total ? `${done} of ${total} done today` : "Nothing is due today"} size={150}>
            <strong>{total ? `${done}/${total}` : "–"}</strong>
          </Ring>
          <div>
            <h2>{total === 0 ? "Nothing is due today" : done === total ? "Today is done" : `${total - done} left for today`}</h2>
            <p>{next ? <>{new Date(next.start_time) <= now ? "Now" : `Next, ${clock(next.start_time)}`}: <b>{next.title}</b></> : "No more events today."}</p>
          </div>
        </section>

        <section className="pl-card" aria-label="This week"><WeekMatrix tasks={data.tasks} now={now} /></section>

        <section className="pl-card pl-tall" aria-labelledby="priorities">
          <header><h2 id="priorities">What to do next</h2></header>
          <Tasks tasks={inOrder(data.tasks).slice(0, 8)} now={now} finish={finish} busy={busy} empty="Your list is clear." />
          <form className="pl-add" onSubmit={(event) => void add(event)}>
            <input aria-label="New task" placeholder="Add a task" value={title} onChange={(event) => setTitle(event.target.value)} />
            <button type="submit" aria-label="Add" disabled={!title.trim()}><Plus /></button>
          </form>
        </section>

        <BrainDump onSaved={reload} />

        <section className="pl-card" aria-labelledby="schedule">
          <header><h2 id="schedule">Schedule</h2></header>
          {events.length === 0 ? <p className="pl-empty">No events today.</p> : (
            <ol className="pl-schedule">
              {events.map((event) => (
                <li key={event.id} data-past={new Date(event.end_time) < now || undefined}>
                  <time>{clock(event.start_time)}</time><div><b>{event.title}</b><small>until {clock(event.end_time)}{event.location ? `, ${event.location}` : ""}</small></div>
                </li>
              ))}
            </ol>
          )}
        </section>

        <section className="pl-card" aria-labelledby="working">
          <header><h2 id="working">Ray at work</h2></header>
          {jobs.length === 0 ? <p className="pl-empty">No work is under way.</p> : (
            <ul className="pl-jobs">
              {jobs.slice(0, 5).map((job) => (
                <li key={job.id} data-state={job.state}>
                  <Link href={job.kind === "plan" ? `/planner?plan=${job.id}` : job.conversation_id ? `/?conversation=${job.conversation_id}` : "/"}><b>{job.title}</b><small>{job.activity || describeJob(job).state}</small></Link>
                </li>
              ))}
            </ul>
          )}
          {data.approvals > 0 && <Link className="pl-link" href="/">{data.approvals} {data.approvals === 1 ? "request needs" : "requests need"} your answer</Link>}
        </section>
      </div>
    </>
  );
}

function Week({ data, now, finish, busy }: Shared) {
  const [offset, setOffset] = useState(0);
  const days = weekOf(now, offset);
  const short: Intl.DateTimeFormatOptions = { month: "short", day: "numeric" };
  return (
    <>
      <Heading title={offset === 0 ? "This week" : offset === 1 ? "Next week" : offset === -1 ? "Last week" : `${days[0].toLocaleDateString(undefined, short)} to ${days[6].toLocaleDateString(undefined, short)}`}>
        <div className="pl-steps">
          <button type="button" aria-label="The week before" onClick={() => setOffset(offset - 1)}><ArrowLeft /></button>
          {offset !== 0 && <button type="button" className="pl-quiet" onClick={() => setOffset(0)}>This week</button>}
          <button type="button" aria-label="The week after" onClick={() => setOffset(offset + 1)}><ArrowRight /></button>
        </div>
      </Heading>
      <div className="pl-week">
        {days.map((day) => {
          const key = dayKey(day);
          const events = eventsOn(data.events, key);
          const due = inOrder(data.tasks).filter((task) => isDueOn(task, key));
          return (
            <section key={key} data-today={key === dayKey(now) || undefined} aria-label={day.toLocaleDateString(undefined, { weekday: "long", month: "long", day: "numeric" })}>
              <h2>{day.toLocaleDateString(undefined, { weekday: "short" })} <b>{day.getDate()}</b></h2>
              {events.map((event) => <p key={event.id} className="pl-event"><small>{clock(event.start_time)}</small>{event.title}</p>)}
              {due.length > 0 && <Tasks tasks={due} now={now} finish={finish} busy={busy} empty="" />}
              {events.length + due.length === 0 && <p className="pl-empty">Free</p>}
            </section>
          );
        })}
      </div>
    </>
  );
}

function Projects({ data, now, finish, busy }: Shared) {
  const active = data.projects.filter((project) => project.status !== "archived");
  return (
    <>
      <Heading title="Projects"><Link className="pl-link" href="/projects">Edit projects</Link></Heading>
      {active.length === 0 && <p className="pl-empty">No projects yet. Tell Ray about one, or add it under Edit projects.</p>}
      <div className="pl-grid pl-projects">
        {active.map((project) => {
          const all = data.tasks.filter((task) => task.project_id === project.id && task.status !== "cancelled");
          const open = inOrder(all);
          // What was entered by hand comes first; otherwise it is the share of finished tasks.
          const share = project.progress !== null ? project.progress / 100 : all.length ? (all.length - open.length) / all.length : null;
          return (
            <section key={project.id} className="pl-card">
              <header className="pl-project">
                <Ring share={share} size={72} label={share === null ? "Progress is not known" : `${Math.round(share * 100)} percent done`}>
                  <span>{share === null ? "–" : `${Math.round(share * 100)}%`}</span>
                </Ring>
                <div><h2>{project.name}</h2><p>{project.description || project.status}</p></div>
              </header>
              <Tasks tasks={open.slice(0, 4)} now={now} finish={finish} busy={busy} empty="No open tasks." />
              {open.length > 4 && <Link className="pl-link" href="/tasks">{open.length - 4} more</Link>}
            </section>
          );
        })}
      </div>
    </>
  );
}

function Allowance({ name, limit }: { name: string; limit: Limit | null | undefined }) {
  const known = limit && !limit.expired ? limit : null;
  const left = known ? remaining(known) : null;
  return (
    <div className="pl-allowance">
      <Ring share={left === null ? null : left / 100} size={92} label={left === null ? `${name}: not known` : `${name}: ${left} percent left`}>
        <strong>{left === null ? "–" : `${left}%`}</strong>
      </Ring>
      <p>{name}<small>{known?.resets_at ? `Resets ${resetTime(known.resets_at)}` : "Not reported"}</small></p>
    </div>
  );
}

function Me({ data, now }: Shared) {
  const week = weekOf(now).map(dayKey);
  const finished = data.tasks.filter((task) => task.status === "done" && task.completed_at && week.includes(dayKey(new Date(task.completed_at))));
  const open = data.tasks.filter(isOpen);
  const late = open.filter((task) => isOverdue(task, now)).length;
  return (
    <>
      <Heading title="You, this week" />
      <dl className="pl-figures">
        <div><dt>finished this week</dt><dd>{finished.length}</dd></div>
        <div><dt>still open</dt><dd>{open.length}</dd></div>
        <div data-late={late > 0 || undefined}><dt>late</dt><dd>{late}</dd></div>
      </dl>
      <h2 className="pl-sub">What your AI accounts have left</h2>
      <div className="pl-grid pl-accounts">
        {data.accounts.map((account) => (
          <section key={account.name} className="pl-card">
            <header><h3>{account.label}</h3><p>{STATE_TEXT[account.state]}</p></header>
            {account.short || account.week
              ? <div className="pl-allowances"><Allowance name="Session" limit={account.short} /><Allowance name="Week" limit={account.week} /></div>
              : <p className="pl-empty">This account does not report what is left.</p>}
          </section>
        ))}
      </div>
    </>
  );
}
