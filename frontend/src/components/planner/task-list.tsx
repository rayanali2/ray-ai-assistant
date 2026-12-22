"use client";

import { CalendarClock, Check, Pencil, Trash2, X } from "lucide-react";
import { useState, type FormEvent, type KeyboardEvent } from "react";

import {
  addDaysToKey,
  dayKey,
  DEFAULT_TIMEZONE,
  dueText,
  isOpen,
  isOverdue,
} from "@/lib/planner";
import type { Task } from "@/lib/tasks";

export interface TaskRowActions {
  finish: (task: Task) => void;
  rename: (task: Task, title: string) => Promise<void>;
  reschedule: (task: Task, targetDayKey: string) => Promise<void>;
  remove: (task: Task) => Promise<void>;
}

export function TaskList({
  tasks,
  now,
  tz = DEFAULT_TIMEZONE,
  actions,
  busy,
  empty,
  compact = false,
}: {
  tasks: Task[];
  now: Date;
  tz?: string;
  actions: TaskRowActions;
  busy: string | null;
  empty: string;
  compact?: boolean;
}) {
  const [editingId, setEditingId] = useState<string | null>(null);
  const [draftTitle, setDraftTitle] = useState("");
  const [draftDay, setDraftDay] = useState("");
  const [rowError, setRowError] = useState<string | null>(null);

  const todayKey = dayKey(now, tz);
  const tomorrowKey = addDaysToKey(todayKey, 1);

  const openEditor = (task: Task) => {
    setRowError(null);
    setEditingId(task.id);
    setDraftTitle(task.title);
    setDraftDay(task.deadline ? dayKey(new Date(task.deadline), tz) : todayKey);
  };

  const closeEditor = () => {
    setEditingId(null);
    setRowError(null);
  };

  const handleKeyDown = (event: KeyboardEvent<HTMLFormElement>) => {
    if (event.key === "Escape") {
      event.preventDefault();
      closeEditor();
    }
  };

  const saveEdit = async (event: FormEvent, task: Task) => {
    event.preventDefault();
    const cleaned = draftTitle.trim();
    if (!cleaned) {
      setRowError("Enter a title.");
      return;
    }
    setRowError(null);
    try {
      if (cleaned !== task.title) {
        await actions.rename(task, cleaned);
      }
      const currentDay = task.deadline ? dayKey(new Date(task.deadline), tz) : "";
      if (draftDay && draftDay !== currentDay) {
        await actions.reschedule(task, draftDay);
      }
      setEditingId(null);
    } catch (reason) {
      setRowError(reason instanceof Error ? reason.message : "Could not save change.");
    }
  };

  const quickMove = async (task: Task, targetKey: string) => {
    setRowError(null);
    try {
      await actions.reschedule(task, targetKey);
      setEditingId(null);
    } catch (reason) {
      setRowError(reason instanceof Error ? reason.message : "Could not move task.");
    }
  };

  if (tasks.length === 0) return empty ? <p className="pl-empty">{empty}</p> : null;

  return (
    <ul className={compact ? "pl-tasks pl-tasks-compact" : "pl-tasks"}>
      {tasks.map((task) => {
        const isEditing = editingId === task.id;
        const isBusy = busy === task.id;
        const taskDay = task.deadline ? dayKey(new Date(task.deadline), tz) : null;
        const late = isOverdue(task, now);
        return (
          <li key={task.id} data-editing={isEditing || undefined}>
            <button
              type="button"
              role="checkbox"
              className="pl-task-check"
              aria-checked={!isOpen(task)}
              aria-label={`${isOpen(task) ? "Finish" : "Reopen"} ${task.title}`}
              disabled={isBusy}
              onClick={() => actions.finish(task)}
            >
              <Check aria-hidden="true" />
            </button>

            <div className="pl-task-body">
              {isEditing ? (
                <form
                  className="pl-task-edit"
                  onSubmit={(e) => void saveEdit(e, task)}
                  onKeyDown={handleKeyDown}
                >
                  <input
                    id={`task-title-${task.id}`}
                    name="title"
                    aria-label="Task title"
                    value={draftTitle}
                    onChange={(e) => setDraftTitle(e.target.value)}
                    autoFocus
                  />
                  <div className="pl-task-edit-row">
                    <label htmlFor={`task-day-${task.id}`}>
                      <span>Move to</span>
                      <input
                        id={`task-day-${task.id}`}
                        name="deadline_day"
                        type="date"
                        value={draftDay}
                        onChange={(e) => setDraftDay(e.target.value)}
                      />
                    </label>
                    <div className="pl-task-quick-days">
                      {taskDay !== todayKey && (
                        <button
                          type="button"
                          className="pl-chip-btn"
                          disabled={isBusy}
                          onClick={() => void quickMove(task, todayKey)}
                        >
                          Today
                        </button>
                      )}
                      {taskDay !== tomorrowKey && (
                        <button
                          type="button"
                          className="pl-chip-btn"
                          disabled={isBusy}
                          onClick={() => void quickMove(task, tomorrowKey)}
                        >
                          Tomorrow
                        </button>
                      )}
                      {taskDay && (
                        <button
                          type="button"
                          className="pl-chip-btn"
                          disabled={isBusy}
                          onClick={() => void quickMove(task, addDaysToKey(taskDay, 1))}
                        >
                          +1 day
                        </button>
                      )}
                    </div>
                  </div>
                  {rowError && (
                    <p className="pl-inline-err" role="alert">
                      {rowError}
                    </p>
                  )}
                  <div className="pl-task-edit-actions">
                    <button type="submit" className="pl-primary-sm" disabled={isBusy || !draftTitle.trim()}>
                      Save
                    </button>
                    <button type="button" className="pl-quiet" onClick={closeEditor}>
                      Cancel
                    </button>
                    <button
                      type="button"
                      className="pl-danger-ghost"
                      disabled={isBusy}
                      aria-label={`Delete ${task.title}`}
                      onClick={() => void actions.remove(task)}
                    >
                      <Trash2 aria-hidden="true" />
                      <span>Delete</span>
                    </button>
                  </div>
                </form>
              ) : (
                <>
                  <div className="pl-task-row-top">
                    <b className="pl-task-title">{task.title}</b>
                    <div className="pl-task-tools">
                      {isOpen(task) && taskDay !== tomorrowKey && (
                        <button
                          type="button"
                          className="pl-icon-ghost"
                          title="Move to tomorrow"
                          aria-label={`Move ${task.title} to tomorrow`}
                          disabled={isBusy}
                          onClick={() => void quickMove(task, tomorrowKey)}
                        >
                          <CalendarClock aria-hidden="true" />
                        </button>
                      )}
                      <button
                        type="button"
                        className="pl-icon-ghost"
                        title="Rename or reschedule"
                        aria-label={`Edit ${task.title}`}
                        disabled={isBusy}
                        onClick={() => openEditor(task)}
                      >
                        <Pencil aria-hidden="true" />
                      </button>
                      <button
                        type="button"
                        className="pl-icon-ghost"
                        title="Delete task"
                        aria-label={`Delete ${task.title}`}
                        disabled={isBusy}
                        onClick={() => void actions.remove(task)}
                      >
                        <Trash2 aria-hidden="true" />
                      </button>
                    </div>
                  </div>
                  <small>
                    {task.category && (
                      <span className="pl-tag">
                        {task.category.toLowerCase() === "gmi"
                          ? "GMI"
                          : task.category[0].toUpperCase() + task.category.slice(1)}
                      </span>
                    )}
                    {task.deadline && (
                      <span data-late={late || undefined}>
                        {late ? "Late · " : ""}
                        {dueText(task.deadline, now, tz)}
                      </span>
                    )}
                    {(task.priority === "high" || task.priority === "urgent") && (
                      <span data-high>{task.priority === "urgent" ? "Urgent" : "Important"}</span>
                    )}
                    {task.status === "blocked" && <span>Blocked</span>}
                  </small>
                </>
              )}
            </div>
            {isEditing && (
              <button
                type="button"
                className="pl-icon-ghost"
                aria-label="Close editor"
                onClick={closeEditor}
              >
                <X aria-hidden="true" />
              </button>
            )}
          </li>
        );
      })}
    </ul>
  );
}
