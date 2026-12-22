"use client";

import { BookOpen, Clock, GraduationCap, Pencil, Plus, Trash2, X } from "lucide-react";
import { useState, type FormEvent } from "react";

import { SectionError } from "@/components/planner/section-error";
import { TaskList, type TaskRowActions } from "@/components/planner/task-list";
import {
  createCourse,
  createStudySession,
  dayKey,
  DEFAULT_TIMEZONE,
  deleteCourse,
  deleteStudySession,
  fromField,
  inOrder,
  isSchoolTask,
  updateCourse,
  type PlannerCourse,
  type PlannerData,
  type PlannerSection,
} from "@/lib/planner";
import { createTask, type TaskPriority } from "@/lib/tasks";

const COURSE_COLORS = ["emerald", "teal", "lime", "mint", "amber", "sky"] as const;
type CourseColor = (typeof COURSE_COLORS)[number];

export function SchoolView({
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
  const [addingCourse, setAddingCourse] = useState(false);
  const [code, setCode] = useState("");
  const [courseName, setCourseName] = useState("");
  const [term, setTerm] = useState("Winter 2027");
  const [targetGrade, setTargetGrade] = useState("");
  const [color, setColor] = useState<CourseColor>("emerald");

  const [editingCourseId, setEditingCourseId] = useState<string | null>(null);
  const [editCode, setEditCode] = useState("");
  const [editName, setEditName] = useState("");
  const [editTerm, setEditTerm] = useState("");
  const [editTarget, setEditTarget] = useState("");
  const [editColor, setEditColor] = useState<CourseColor>("emerald");

  const [addingAssign, setAddingAssign] = useState(false);
  const [assignTitle, setAssignTitle] = useState("");
  const [assignCourse, setAssignCourse] = useState("");
  const [assignDue, setAssignDue] = useState("");
  const [assignPriority, setAssignPriority] = useState<TaskPriority>("high");

  const [addingStudy, setAddingStudy] = useState(false);
  const [studyTopic, setStudyTopic] = useState("");
  const [studyCourseId, setStudyCourseId] = useState("");
  const [studyMinutes, setStudyMinutes] = useState("45");
  const [studyDate, setStudyDate] = useState(() => dayKey(now, tz));

  const [formError, setFormError] = useState<string | null>(null);

  const schoolTasks = inOrder(data.tasks).filter((task) => isSchoolTask(task, data.state.courses));
  const totalStudyMin = data.state.study_sessions.reduce((acc, s) => acc + s.duration_minutes, 0);
  const courseById = new Map(data.state.courses.map((c) => [c.id, c]));

  const saveCourse = async (event: FormEvent) => {
    event.preventDefault();
    if (!code.trim() || !courseName.trim()) return;
    setFormError(null);
    try {
      await createCourse({
        code: code.trim().toUpperCase(),
        name: courseName.trim(),
        term: term.trim() || "Winter 2027",
        target_grade: targetGrade.trim(),
        color,
      });
      setCode("");
      setCourseName("");
      setTargetGrade("");
      setAddingCourse(false);
      await reload();
    } catch {
      setFormError("Could not save course. Try again.");
    }
  };

  const openEditCourse = (course: PlannerCourse) => {
    setEditingCourseId(course.id);
    setEditCode(course.code);
    setEditName(course.name);
    setEditTerm(course.term);
    setEditTarget(course.target_grade);
    setEditColor((COURSE_COLORS.includes(course.color as CourseColor) ? course.color : "emerald") as CourseColor);
    setFormError(null);
  };

  const saveCourseEdit = async (event: FormEvent, id: string) => {
    event.preventDefault();
    if (!editCode.trim() || !editName.trim()) return;
    setFormError(null);
    try {
      await updateCourse(id, {
        code: editCode.trim().toUpperCase(),
        name: editName.trim(),
        term: editTerm.trim() || "Winter 2027",
        target_grade: editTarget.trim(),
        color: editColor,
      });
      setEditingCourseId(null);
      await reload();
    } catch {
      setFormError("Could not update course.");
    }
  };

  const saveAssignment = async (event: FormEvent) => {
    event.preventDefault();
    if (!assignTitle.trim()) return;
    setFormError(null);
    const prefix = assignCourse ? `${assignCourse}: ` : "";
    try {
      await createTask({
        title: `${prefix}${assignTitle.trim()}`,
        description: "",
        status: "todo",
        priority: assignPriority,
        category: "school",
        deadline: assignDue ? fromField(assignDue, tz) : null,
      });
      setAssignTitle("");
      setAssignDue("");
      setAddingAssign(false);
      await reload();
    } catch {
      setFormError("Could not add assignment.");
    }
  };

  const saveStudy = async (event: FormEvent) => {
    event.preventDefault();
    if (!studyTopic.trim()) return;
    setFormError(null);
    try {
      await createStudySession({
        course_id: studyCourseId || null,
        topic: studyTopic.trim(),
        duration_minutes: Math.max(5, Math.min(720, Number(studyMinutes) || 45)),
        session_date: studyDate || dayKey(now, tz),
        notes: "",
      });
      setStudyTopic("");
      setAddingStudy(false);
      await reload();
    } catch {
      setFormError("Could not log study session.");
    }
  };

  return (
    <>
      <header className="pl-heading">
        <div>
          <h1>School</h1>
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

      {(data.errors.state || data.errors.tasks) && (
        <div className="pl-err-stack">
          {data.errors.state && (
            <SectionError
              message={data.errors.state}
              onRetry={() => void retrySection("state")}
              busy={retrying === "state"}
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

      <div className="pl-strip" aria-label="Study summary">
        <div>
          <small>Courses</small>
          <strong>{data.state.courses.length}</strong>
        </div>
        <div>
          <small>Upcoming</small>
          <strong>{schoolTasks.length}</strong>
        </div>
        <div>
          <small>Studied (35d)</small>
          <strong>{(totalStudyMin / 60).toFixed(1)}h</strong>
        </div>
        <div>
          <small>Sessions</small>
          <strong>{data.state.study_sessions.length}</strong>
        </div>
      </div>

      {addingCourse && (
        <form
          className="pl-card pl-form-banner"
          onSubmit={(e) => void saveCourse(e)}
          onKeyDown={(e) => {
            if (e.key === "Escape") setAddingCourse(false);
          }}
        >
          <div className="pl-card-bar">
            <h2>Add course</h2>
            <button
              type="button"
              className="pl-icon-ghost"
              aria-label="Close"
              onClick={() => setAddingCourse(false)}
            >
              <X aria-hidden="true" />
            </button>
          </div>
          <div className="pl-form-grid">
            <input
              id="course-code"
              name="course_code"
              aria-label="Course code"
              placeholder="Code (e.g. CS 246)"
              value={code}
              onChange={(e) => setCode(e.target.value)}
              autoFocus
            />
            <input
              id="course-name"
              name="course_name"
              aria-label="Course name"
              placeholder="Course name"
              value={courseName}
              onChange={(e) => setCourseName(e.target.value)}
            />
            <input
              id="course-term"
              name="course_term"
              aria-label="Term"
              placeholder="Term (e.g. Winter 2027)"
              value={term}
              onChange={(e) => setTerm(e.target.value)}
            />
            <input
              id="course-target"
              name="course_target"
              aria-label="Target grade (optional)"
              placeholder="Target (optional)"
              value={targetGrade}
              onChange={(e) => setTargetGrade(e.target.value)}
            />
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
            <button
              type="submit"
              className="pl-primary-sm"
              disabled={!code.trim() || !courseName.trim()}
            >
              Save course
            </button>
          </div>
        </form>
      )}

      {addingAssign && (
        <form
          className="pl-card pl-form-banner"
          onSubmit={(e) => void saveAssignment(e)}
          onKeyDown={(e) => {
            if (e.key === "Escape") setAddingAssign(false);
          }}
        >
          <div className="pl-card-bar">
            <h2>Add assignment</h2>
            <button
              type="button"
              className="pl-icon-ghost"
              aria-label="Close"
              onClick={() => setAddingAssign(false)}
            >
              <X aria-hidden="true" />
            </button>
          </div>
          <div className="pl-form-grid">
            <input
              id="assign-title"
              name="assign_title"
              aria-label="Assignment title"
              placeholder="Assignment 2, Midterm review…"
              value={assignTitle}
              onChange={(e) => setAssignTitle(e.target.value)}
              autoFocus
            />
            <select
              id="assign-course"
              name="assign_course"
              aria-label="Course"
              value={assignCourse}
              onChange={(e) => setAssignCourse(e.target.value)}
            >
              <option value="">General school</option>
              {data.state.courses.map((c) => (
                <option key={c.id} value={c.code}>
                  {c.code} — {c.name}
                </option>
              ))}
            </select>
            <input
              id="assign-due"
              name="assign_due"
              type="datetime-local"
              aria-label="Deadline"
              value={assignDue}
              onChange={(e) => setAssignDue(e.target.value)}
            />
            <select
              id="assign-priority"
              name="assign_priority"
              aria-label="Priority"
              value={assignPriority}
              onChange={(e) => setAssignPriority(e.target.value as TaskPriority)}
            >
              <option value="urgent">Urgent</option>
              <option value="high">Important</option>
              <option value="medium">Normal</option>
              <option value="low">Low</option>
            </select>
          </div>
          <div className="pl-form-actions">
            <button type="submit" className="pl-primary-sm" disabled={!assignTitle.trim()}>
              Add deadline
            </button>
          </div>
        </form>
      )}

      {addingStudy && (
        <form
          className="pl-card pl-form-banner"
          onSubmit={(e) => void saveStudy(e)}
          onKeyDown={(e) => {
            if (e.key === "Escape") setAddingStudy(false);
          }}
        >
          <div className="pl-card-bar">
            <h2>Log study session</h2>
            <button
              type="button"
              className="pl-icon-ghost"
              aria-label="Close"
              onClick={() => setAddingStudy(false)}
            >
              <X aria-hidden="true" />
            </button>
          </div>
          <div className="pl-form-grid">
            <input
              id="study-topic"
              name="study_topic"
              aria-label="Topic studied"
              placeholder="What did you study?"
              value={studyTopic}
              onChange={(e) => setStudyTopic(e.target.value)}
              autoFocus
            />
            <select
              id="study-course"
              name="study_course"
              aria-label="Course"
              value={studyCourseId}
              onChange={(e) => setStudyCourseId(e.target.value)}
            >
              <option value="">General study</option>
              {data.state.courses.map((c) => (
                <option key={c.id} value={c.id}>
                  {c.code} — {c.name}
                </option>
              ))}
            </select>
            <input
              id="study-minutes"
              name="study_minutes"
              type="number"
              min={5}
              max={720}
              aria-label="Minutes"
              placeholder="Minutes"
              value={studyMinutes}
              onChange={(e) => setStudyMinutes(e.target.value)}
            />
            <input
              id="study-date"
              name="study_date"
              type="date"
              aria-label="Date"
              value={studyDate}
              onChange={(e) => setStudyDate(e.target.value)}
            />
          </div>
          <div className="pl-form-actions">
            <button type="submit" className="pl-primary-sm" disabled={!studyTopic.trim()}>
              Save session
            </button>
          </div>
        </form>
      )}

      <div className="pl-grid">
        <section className="pl-card pl-span-12" aria-labelledby="courses-heading">
          <header className="pl-card-bar">
            <h2 id="courses-heading">Courses</h2>
          </header>
          {data.state.courses.length === 0 ? (
            <div className="pl-empty-box">
              <p>No courses added yet.</p>
              <button type="button" className="pl-soft-btn" onClick={() => setAddingCourse(true)}>
                <Plus aria-hidden="true" /> Add course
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

                if (editingCourseId === course.id) {
                  return (
                    <form
                      key={course.id}
                      className="pl-course-card"
                      data-color={editColor}
                      onSubmit={(e) => void saveCourseEdit(e, course.id)}
                    >
                      <div className="pl-form-grid">
                        <input
                          id={`course-edit-code-${course.id}`}
                          name="course_code"
                          aria-label="Course code"
                          value={editCode}
                          onChange={(e) => setEditCode(e.target.value)}
                        />
                        <input
                          id={`course-edit-name-${course.id}`}
                          name="course_name"
                          aria-label="Course name"
                          value={editName}
                          onChange={(e) => setEditName(e.target.value)}
                        />
                        <input
                          id={`course-edit-term-${course.id}`}
                          name="course_term"
                          aria-label="Term"
                          value={editTerm}
                          onChange={(e) => setEditTerm(e.target.value)}
                        />
                        <input
                          id={`course-edit-target-${course.id}`}
                          name="course_target"
                          aria-label="Target grade"
                          placeholder="Target"
                          value={editTarget}
                          onChange={(e) => setEditTarget(e.target.value)}
                        />
                      </div>
                      <div className="pl-form-actions">
                        <div className="pl-btn-group">
                          <button type="submit" className="pl-primary-sm">
                            Save
                          </button>
                          <button
                            type="button"
                            className="pl-quiet"
                            onClick={() => setEditingCourseId(null)}
                          >
                            Cancel
                          </button>
                        </div>
                      </div>
                    </form>
                  );
                }

                return (
                  <article key={course.id} className="pl-course-card" data-color={course.color}>
                    <div className="pl-course-top">
                      <span className="pl-course-code">{course.code}</span>
                      <span className="pl-course-term">{course.term}</span>
                      <button
                        type="button"
                        className="pl-icon-ghost"
                        aria-label={`Edit ${course.code}`}
                        onClick={() => openEditCourse(course)}
                      >
                        <Pencil aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className="pl-icon-ghost"
                        aria-label={`Remove ${course.code}`}
                        onClick={() =>
                          void deleteCourse(course.id)
                            .then(reload)
                            .catch(() => setFormError("Could not delete course."))
                        }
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
            <h2 id="assignments-heading">Coming up</h2>
            <button type="button" className="pl-soft-btn" onClick={() => setAddingAssign(true)}>
              <Plus aria-hidden="true" /> Assignment
            </button>
          </header>
          <TaskList
            tasks={schoolTasks}
            now={now}
            tz={tz}
            actions={taskActions}
            busy={busy}
            empty="No upcoming assignments or school deadlines."
          />
        </section>

        <section className="pl-card pl-span-5" aria-labelledby="study-log-heading">
          <header className="pl-card-bar">
            <h2 id="study-log-heading">Study sessions</h2>
            <button type="button" className="pl-soft-btn" onClick={() => setAddingStudy(true)}>
              <BookOpen aria-hidden="true" /> Log
            </button>
          </header>
          {data.state.study_sessions.length === 0 ? (
            <p className="pl-empty">No study sessions logged yet.</p>
          ) : (
            <ul className="pl-study-list">
              {data.state.study_sessions.slice(0, 12).map((session) => {
                const course = session.course_id ? courseById.get(session.course_id) : undefined;
                return (
                  <li key={session.id}>
                    <div>
                      <b>{session.topic}</b>
                      <small>
                        {course ? `${course.code} · ` : ""}
                        {session.duration_minutes}m · {session.session_date}
                      </small>
                    </div>
                    <button
                      type="button"
                      className="pl-icon-ghost"
                      aria-label={`Delete ${session.topic}`}
                      onClick={() =>
                        void deleteStudySession(session.id)
                          .then(reload)
                          .catch(() => setFormError("Could not delete study session."))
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
      </div>
    </>
  );
}
