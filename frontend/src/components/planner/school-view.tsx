"use client";

import { BookOpen, Clock, GraduationCap, Plus, Trash2, X } from "lucide-react";
import { useState, type FormEvent } from "react";

import { TaskList } from "@/components/planner/today-view";
import {
  createCourse,
  createStudySession,
  dayKey,
  deleteCourse,
  deleteStudySession,
  inOrder,
  type PlannerData,
} from "@/lib/planner";
import { createTask, type Task, type TaskPriority } from "@/lib/tasks";

const COURSE_COLORS = ["emerald", "teal", "lime", "mint", "amber", "sky"] as const;

export function SchoolView({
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
  const [addingCourse, setAddingCourse] = useState(false);
  const [code, setCode] = useState("");
  const [courseName, setCourseName] = useState("");
  const [term, setTerm] = useState("Winter 2027");
  const [targetGrade, setTargetGrade] = useState("");
  const [color, setColor] = useState<(typeof COURSE_COLORS)[number]>("emerald");

  const [addingAssign, setAddingAssign] = useState(false);
  const [assignTitle, setAssignTitle] = useState("");
  const [assignCourse, setAssignCourse] = useState("");
  const [assignDue, setAssignDue] = useState("");
  const [assignPriority, setAssignPriority] = useState<TaskPriority>("high");

  const [addingStudy, setAddingStudy] = useState(false);
  const [studyTopic, setStudyTopic] = useState("");
  const [studyCourseId, setStudyCourseId] = useState("");
  const [studyMinutes, setStudyMinutes] = useState("45");
  const [studyDate, setStudyDate] = useState(() => dayKey(now));

  const schoolTasks = inOrder(data.tasks).filter((task) => {
    const cat = (task.category ?? "").toLowerCase();
    return cat === "school" || cat === "study" || data.state.courses.some((c) => task.title.toUpperCase().includes(c.code.toUpperCase()));
  });

  const totalStudyMin = data.state.study_sessions.reduce((acc, s) => acc + s.duration_minutes, 0);
  const courseById = new Map(data.state.courses.map((c) => [c.id, c]));

  const saveCourse = async (event: FormEvent) => {
    event.preventDefault();
    if (!code.trim() || !courseName.trim()) return;
    await createCourse({
      code: code.trim().toUpperCase(),
      name: courseName.trim(),
      term: term.trim() || "Winter 2027",
      target_grade: targetGrade.trim(),
      color,
    }).catch(() => undefined);
    setCode("");
    setCourseName("");
    setTargetGrade("");
    setAddingCourse(false);
    await reload();
  };

  const saveAssignment = async (event: FormEvent) => {
    event.preventDefault();
    if (!assignTitle.trim()) return;
    const prefix = assignCourse ? `${assignCourse}: ` : "";
    await createTask({
      title: `${prefix}${assignTitle.trim()}`,
      description: "",
      status: "todo",
      priority: assignPriority,
      category: "school",
      deadline: assignDue ? new Date(assignDue).toISOString() : null,
    }).catch(() => undefined);
    setAssignTitle("");
    setAssignDue("");
    setAddingAssign(false);
    await reload();
  };

  const saveStudy = async (event: FormEvent) => {
    event.preventDefault();
    if (!studyTopic.trim()) return;
    await createStudySession({
      course_id: studyCourseId || null,
      topic: studyTopic.trim(),
      duration_minutes: Math.max(5, Math.min(720, Number(studyMinutes) || 45)),
      session_date: studyDate || dayKey(now),
      notes: "",
    }).catch(() => undefined);
    setStudyTopic("");
    setAddingStudy(false);
    await reload();
  };

  return (
    <>
      <header className="pl-heading">
        <div>
          <span className="pl-eyebrow">2027 Academic Hub</span>
          <h1>School & Studying</h1>
        </div>
        <div className="pl-btn-group">
          <button type="button" className="pl-soft-btn" onClick={() => setAddingCourse((v) => !v)}>
            <GraduationCap aria-hidden="true" /> Course
          </button>
          <button type="button" className="pl-soft-btn" onClick={() => setAddingAssign((v) => !v)}>
            <Plus aria-hidden="true" /> Assignment
          </button>
          <button type="button" className="pl-primary-sm" onClick={() => setAddingStudy((v) => !v)}>
            <Clock aria-hidden="true" /> Log study
          </button>
        </div>
      </header>

      <div className="pl-strip" aria-label="Study summary">
        <div><small>Courses</small><strong>{data.state.courses.length}</strong></div>
        <div><small>Open deadlines</small><strong>{schoolTasks.length}</strong></div>
        <div><small>Study logged (35d)</small><strong>{(totalStudyMin / 60).toFixed(1)}h</strong></div>
        <div><small>Sessions</small><strong>{data.state.study_sessions.length}</strong></div>
      </div>

      {addingCourse && (
        <form className="pl-card pl-form-banner" onSubmit={(e) => void saveCourse(e)}>
          <div className="pl-card-bar">
            <h2>Add a course</h2>
            <button type="button" className="pl-icon-ghost" aria-label="Close" onClick={() => setAddingCourse(false)}>
              <X aria-hidden="true" />
            </button>
          </div>
          <div className="pl-form-grid">
            <input aria-label="Course code" placeholder="Code (e.g. CS 246)" value={code} onChange={(e) => setCode(e.target.value)} autoFocus />
            <input aria-label="Course name" placeholder="Course name" value={courseName} onChange={(e) => setCourseName(e.target.value)} />
            <input aria-label="Term" placeholder="Term (e.g. Winter 2027)" value={term} onChange={(e) => setTerm(e.target.value)} />
            <input aria-label="Target grade (optional)" placeholder="Target (optional)" value={targetGrade} onChange={(e) => setTargetGrade(e.target.value)} />
          </div>
          <div className="pl-form-actions">
            <div className="pl-swatches" role="group" aria-label="Course accent">
              {COURSE_COLORS.map((c) => (
                <button
                  key={c}
                  type="button"
                  aria-label={c}
                  aria-pressed={color === c}
                  data-color={c}
                  onClick={() => setColor(c)}
                />
              ))}
            </div>
            <button type="submit" className="pl-primary-sm" disabled={!code.trim() || !courseName.trim()}>Save course</button>
          </div>
        </form>
      )}

      {addingAssign && (
        <form className="pl-card pl-form-banner" onSubmit={(e) => void saveAssignment(e)}>
          <div className="pl-card-bar">
            <h2>Add assignment or exam deadline</h2>
            <button type="button" className="pl-icon-ghost" aria-label="Close" onClick={() => setAddingAssign(false)}>
              <X aria-hidden="true" />
            </button>
          </div>
          <div className="pl-form-grid">
            <input aria-label="Assignment title" placeholder="Assignment 2, Midterm review…" value={assignTitle} onChange={(e) => setAssignTitle(e.target.value)} autoFocus />
            <select aria-label="Course" value={assignCourse} onChange={(e) => setAssignCourse(e.target.value)}>
              <option value="">General school</option>
              {data.state.courses.map((c) => <option key={c.id} value={c.code}>{c.code} — {c.name}</option>)}
            </select>
            <input type="datetime-local" aria-label="Deadline" value={assignDue} onChange={(e) => setAssignDue(e.target.value)} />
            <select aria-label="Priority" value={assignPriority} onChange={(e) => setAssignPriority(e.target.value as TaskPriority)}>
              <option value="urgent">Urgent</option>
              <option value="high">Important</option>
              <option value="medium">Normal</option>
              <option value="low">Low</option>
            </select>
          </div>
          <div className="pl-form-actions">
            <button type="submit" className="pl-primary-sm" disabled={!assignTitle.trim()}>Add deadline</button>
          </div>
        </form>
      )}

      {addingStudy && (
        <form className="pl-card pl-form-banner" onSubmit={(e) => void saveStudy(e)}>
          <div className="pl-card-bar">
            <h2>Log a study session</h2>
            <button type="button" className="pl-icon-ghost" aria-label="Close" onClick={() => setAddingStudy(false)}>
              <X aria-hidden="true" />
            </button>
          </div>
          <div className="pl-form-grid">
            <input aria-label="Topic studied" placeholder="What did you work through?" value={studyTopic} onChange={(e) => setStudyTopic(e.target.value)} autoFocus />
            <select aria-label="Course" value={studyCourseId} onChange={(e) => setStudyCourseId(e.target.value)}>
              <option value="">Self-study / General</option>
              {data.state.courses.map((c) => <option key={c.id} value={c.id}>{c.code} — {c.name}</option>)}
            </select>
            <input type="number" min={5} max={720} aria-label="Minutes" placeholder="Minutes" value={studyMinutes} onChange={(e) => setStudyMinutes(e.target.value)} />
            <input type="date" aria-label="Date" value={studyDate} onChange={(e) => setStudyDate(e.target.value)} />
          </div>
          <div className="pl-form-actions">
            <button type="submit" className="pl-primary-sm" disabled={!studyTopic.trim()}>Save session</button>
          </div>
        </form>
      )}

      <div className="pl-grid">
        <section className="pl-card pl-span-12" aria-labelledby="courses-heading">
          <header className="pl-card-bar">
            <div>
              <h2 id="courses-heading">Courses</h2>
              <p>Your active 2027 terms and classes</p>
            </div>
          </header>
          {data.state.courses.length === 0 ? (
            <div className="pl-empty-box">
              <p>No courses added yet. Add your term classes to group assignments and study hours.</p>
              <button type="button" className="pl-soft-btn" onClick={() => setAddingCourse(true)}>
                <Plus aria-hidden="true" /> Add first course
              </button>
            </div>
          ) : (
            <div className="pl-course-grid">
              {data.state.courses.map((course) => {
                const courseMinutes = data.state.study_sessions
                  .filter((s) => s.course_id === course.id)
                  .reduce((acc, s) => acc + s.duration_minutes, 0);
                const openCount = schoolTasks.filter((t) =>
                  t.title.toUpperCase().includes(course.code.toUpperCase()),
                ).length;
                return (
                  <article key={course.id} className="pl-course-card" data-color={course.color}>
                    <div className="pl-course-top">
                      <span className="pl-course-code">{course.code}</span>
                      <span className="pl-course-term">{course.term}</span>
                      <button
                        type="button"
                        className="pl-icon-ghost"
                        aria-label={`Remove ${course.code}`}
                        onClick={() => void deleteCourse(course.id).then(reload)}
                      >
                        <Trash2 aria-hidden="true" />
                      </button>
                    </div>
                    <h3>{course.name}</h3>
                    <div className="pl-course-meta">
                      <span>{openCount} open</span>
                      <span>{(courseMinutes / 60).toFixed(1)}h studied</span>
                      {course.target_grade && <span>Goal {course.target_grade}</span>}
                    </div>
                  </article>
                );
              })}
            </div>
          )}
        </section>

        <section className="pl-card pl-span-7" aria-labelledby="assignments-heading">
          <header className="pl-card-bar">
            <div>
              <h2 id="assignments-heading">Assignments & Deadlines</h2>
              <p>Synced with Ray tasks (school)</p>
            </div>
            <button type="button" className="pl-soft-btn" onClick={() => setAddingAssign(true)}>
              <Plus aria-hidden="true" /> Add
            </button>
          </header>
          <TaskList
            tasks={schoolTasks}
            now={now}
            finish={finish}
            busy={busy}
            empty="No upcoming school deadlines. Add an assignment or mention one in a voice brain dump."
          />
        </section>

        <section className="pl-card pl-span-5" aria-labelledby="study-log-heading">
          <header className="pl-card-bar">
            <div>
              <h2 id="study-log-heading">Study log</h2>
              <p>Recent focus blocks</p>
            </div>
            <button type="button" className="pl-soft-btn" onClick={() => setAddingStudy(true)}>
              <BookOpen aria-hidden="true" /> Log
            </button>
          </header>
          {data.state.study_sessions.length === 0 ? (
            <p className="pl-empty">No study sessions logged yet. Record focus blocks to track your study pace.</p>
          ) : (
            <ul className="pl-study-list">
              {data.state.study_sessions.slice(0, 10).map((session) => {
                const course = session.course_id ? courseById.get(session.course_id) : undefined;
                return (
                  <li key={session.id}>
                    <div>
                      <b>{session.topic}</b>
                      <small>
                        {course ? `${course.code} · ` : ""}
                        {session.duration_minutes} min · {session.session_date}
                      </small>
                    </div>
                    <button
                      type="button"
                      className="pl-icon-ghost"
                      aria-label={`Delete ${session.topic}`}
                      onClick={() => void deleteStudySession(session.id).then(reload)}
                    >
                      <Trash2 aria-hidden="true" />
                    </button>
                  </li>
                );
              })}
            </ul>
          )}
        </section>
      </div>
    </>
  );
}
