/** Every decision the companion makes, as plain functions. Nothing here touches Electron. */

const STATES = ["queued", "running", "paused", "interrupted", "needs_you", "done", "failed", "cancelled"];
const ACTIONS = ["pause", "resume", "cancel"];
const ACCOUNT_STATES = { connected: "Connected", failing: "Last request failed", untested: "Signed in, not tested yet", not_set_up: "Not set up" };
const STATE_WORDS = {
  queued: "Waiting to start", running: "Working", paused: "Paused", interrupted: "Interrupted",
  needs_you: "Needs you", done: "Done", failed: "Failed", cancelled: "Cancelled",
};
/** How far outside work is. An older server does not say, and then the state above is used. */
const STAGE_WORDS = { waiting: "Needs you", submitted: "Sent, not read yet", acknowledged: "Read, nobody working", draft: "Not started", approved: "Approved, not started" };
const ID = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

const MINUTE = 60_000;
const HOUR = 60 * MINUTE;
const DAY = 24 * HOUR;
/** The backend stops trusting a reading after this long, so the companion says it is old. */
const OLD_READING = 6 * HOUR;
/** Longer than the slowest normal refresh, so only a real gap counts. */
const STALE_AFTER = 150_000;

const WIDTH = 380;
const HEIGHT = 640;
const MARGIN = 44;

function vendorOf(name) {
  if (name === "claude_cli" || name.startsWith("claude_")) return "claude";
  if (name === "codex_cli") return "openai";
  if (name === "grok_cli") return "grok";
  if (name === "devin_cli") return "devin";
  if (name === "gemini") return "gemini";
  if (name === "antigravity_cli") return "antigravity";
  if (name === "ollama") return "ollama";
  return "other";
}

/** A short tag for the compact rail so two Claude accounts read apart at a glance. */
function shortLabelOf(name, label) {
  if (name === "claude_cli") return "Claude";
  if (name.startsWith("claude_")) {
    const trimmed = label.replace(/\s*claude\s*/i, "").trim();
    if (trimmed) return trimmed.split(/\s+/)[0].slice(0, 10);
    const slug = name.replace(/^claude_/, "").replace(/_cli$/, "").replace(/_/g, " ").trim();
    return slug ? slug[0].toUpperCase() + slug.slice(1, 10) : "Claude";
  }
  if (name === "codex_cli") return "ChatGPT";
  if (name === "antigravity_cli" && /^antigravity$/i.test(label.trim())) return "Neon";
  const first = label.trim().split(/\s+/)[0] || label.trim();
  return first.slice(0, 10);
}

const CANCEL_CONSEQUENCE = "Any files it changed are kept on its branch. It cannot be started again.";

// -- what the backend sent ----------------------------------------------------

function line(value, limit = 200) {
  return typeof value === "string" ? value.replace(/\s+/g, " ").trim().slice(0, limit) : "";
}

function when(value) {
  const at = typeof value === "string" ? Date.parse(value) : NaN;
  return Number.isFinite(at) ? at : null;
}

function readLimit(value) {
  if (!value || typeof value !== "object" || !Number.isFinite(value.used_percent)) return null;
  return { used: value.used_percent, resetsAt: when(value.resets_at), observedAt: when(value.observed_at), expired: value.expired !== false, manual: value.source === "manual" };
}

/**
 * Keep only the fields the companion shows. Anything else in the reply, such as a job's
 * request, stops here. Null means the reply was not one this version understands.
 */
function readPayload(value) {
  if (!value || typeof value !== "object" || ![value.accounts, value.jobs, value.approvals].every(Array.isArray)) return null;
  const rows = (list, read) => list.slice(0, 50).map((item) => (item && typeof item === "object" ? read(item) : null)).filter(Boolean);
  return {
    accounts: rows(value.accounts, (item) => line(item.name) && ACCOUNT_STATES[item.state]
      ? { name: line(item.name, 60), label: line(item.label, 60) || line(item.name, 60), state: item.state, short: readLimit(item.short), week: readLimit(item.week) } : null),
    jobs: rows(value.jobs, (item) => ID.test(item.id) && STATES.includes(item.state)
      ? { id: item.id, title: line(item.title) || "Untitled job", provider: line(item.provider, 60), state: item.state, stage: line(item.stage, 20), activity: line(item.activity), updatedAt: when(item.updated_at), actions: ACTIONS.filter((action) => Array.isArray(item.actions) && item.actions.includes(action)), conversation: ID.test(item.conversation_id) ? item.conversation_id : null } : null),
    approvals: rows(value.approvals, (item) => ID.test(item.id)
      ? { id: item.id, summary: line(item.summary) || "A request", consequence: line(item.consequence, 400) || "Open Ray to read exactly what it would do.", createdAt: when(item.created_at), decideHere: item.decide_here === true } : null),
    workspace: line(value.workspace, 60),
  };
}

// -- saying it in words -------------------------------------------------------

function ago(at, now) {
  if (at === null) return "at an unknown time";
  const passed = Math.max(0, now - at);
  if (passed < MINUTE) return "just now";
  if (passed < HOUR) return `${Math.floor(passed / MINUTE)} min ago`;
  if (passed < DAY) return `${Math.floor(passed / HOUR)} h ago`;
  const days = Math.floor(passed / DAY);
  return days === 1 ? "1 day ago" : `${days} days ago`;
}

/** "6:50 AM" today, "Wed 2:01 PM" this week, "Jan 4" after that, as in Ray itself. */
function resetTime(at, now, locale) {
  const date = new Date(at);
  const time = date.toLocaleTimeString(locale, { hour: "numeric", minute: "2-digit" });
  if (date.toDateString() === new Date(now).toDateString()) return time;
  return at - now < 7 * DAY
    ? `${date.toLocaleDateString(locale, { weekday: "short" })} ${time}`
    : date.toLocaleDateString(locale, { month: "short", day: "numeric" });
}

/** One allowance. A window that has reset since it was read says nothing about now. */
function allowance(limit, now, locale) {
  if (!limit) return { known: false, left: null, text: "Not known", reset: "", age: "No reading yet" };
  const age = `${limit.manual ? "You entered this" : "Read"} ${ago(limit.observedAt, now)}`;
  if (limit.expired || (limit.resetsAt !== null && limit.resetsAt <= now)) {
    return { known: false, left: null, text: "Not known", reset: "It has reset since the last reading", age };
  }
  const left = Math.min(100, Math.max(0, Math.round(100 - limit.used)));
  const old = limit.observedAt === null || now - limit.observedAt > OLD_READING;
  return {
    known: true, left, text: `${left}% left`, old,
    reset: limit.resetsAt === null ? "Reset time not known" : `Resets ${resetTime(limit.resetsAt, now, locale)}`,
    age: old ? `${age}, so it may have changed` : age,
  };
}

// -- state --------------------------------------------------------------------

const isActive = (job) => job.state === "running" || job.state === "queued";

/** What the dot shows. Offline wins, because nothing older can be trusted as current. */
function signalOf(snapshot, failure) {
  if (failure || !snapshot) return "offline";
  if (snapshot.approvals.length > 0 || snapshot.jobs.some((job) => job.state === "needs_you")) return "needs_you";
  return snapshot.jobs.some(isActive) ? "working" : "idle";
}

const FAILURES = {
  unreachable: "Ray is not running, or is still starting",
  backend: "Ray is open, but its backend is not answering",
  unreadable: "Ray answered in a way this version does not understand",
};

/** Everything the companion draws, already in words. */
function viewOf({ snapshot = null, fetchedAt = null, failure = null, acting = {}, outcome = null, checking = false }, now, locale) {
  const signal = signalOf(snapshot, failure);
  const stale = Boolean(failure) || fetchedAt === null || now - fetchedAt > STALE_AFTER;
  const approvals = (snapshot?.approvals ?? []).map((item) => ({ id: item.id, summary: item.summary, consequence: item.consequence, decideHere: item.decideHere, age: `Asked ${ago(item.createdAt, now)}`, acting: acting[item.id] ?? null }));
  const jobs = (snapshot?.jobs ?? []).map((job) => ({ id: job.id, title: job.title, provider: job.provider, state: job.state, word: STAGE_WORDS[job.stage] ?? STATE_WORDS[job.state], activity: job.activity, age: ago(job.updatedAt, now), actions: job.actions, opens: job.conversation !== null, acting: acting[job.id] ?? null }));
  const accounts = (snapshot?.accounts ?? []).map((account) => {
    const short = allowance(account.short, now, locale);
    const week = allowance(account.week, now, locale);
    const known = [short, week].filter((item) => item.known);
    const secondary = account.name.startsWith("claude_") && account.name !== "claude_cli";
    return {
      name: account.name,
      label: account.label,
      shortLabel: shortLabelOf(account.name, account.label),
      vendor: vendorOf(account.name),
      secondary,
      state: account.state,
      word: ACCOUNT_STATES[account.state],
      short,
      week,
      tightest: known.length ? Math.min(...known.map((item) => item.left)) : null,
      tightestOld: known.length > 0 && known.every((item) => item.old),
    };
  });
  const waiting = [...approvals.map((item) => item.summary), ...jobs.filter((job) => job.state === "needs_you").map((job) => job.title)];
  const active = jobs.filter((job) => job.state === "running" || job.state === "queued");
  const more = (count) => (count > 1 ? `, and ${count - 1} more` : "");
  const headline = signal === "offline" ? (failure ? "Ray is offline" : "Connecting to Ray")
    : signal === "needs_you" ? waiting[0]
    : signal === "working" ? `${active[0].title}${more(active.length)}`
    : "Nothing running";
  return {
    signal, stale, headline, accounts, jobs, approvals, outcome, checking,
    needs: waiting.length, active: active.length, failed: jobs.filter((job) => job.state === "failed").length,
    problem: failure ? FAILURES[failure] : stale ? "Connecting to Ray" : "",
    heard: fetchedAt === null ? "" : `Last heard from ${ago(fetchedAt, now)}`,
    workspace: snapshot?.workspace ?? "",
    cancelConsequence: CANCEL_CONSEQUENCE,
  };
}

// -- when to look again -------------------------------------------------------

/** Milliseconds until the next look, or null for not at all. */
function refreshDelay({ visible, awake, expanded, working, failures }) {
  if (!visible || !awake) return null;
  if (failures > 0) return Math.min(5_000 * 2 ** Math.min(failures - 1, 10), expanded ? 30_000 : 120_000);
  return expanded ? 5_000 : working ? 30_000 : 60_000;
}

// -- where it sits ------------------------------------------------------------

const clamp = (value, low, high) => Math.min(Math.max(value, low), Math.max(low, high));

function displayFor(id, displays) {
  return displays.find((display) => display.id === id) ?? displays[0];
}

/** The side edge nearest to a point, on the display that holds it or is closest to it. */
function snap(point, displays) {
  const away = ({ workArea: area }) => Math.hypot(point.x - clamp(point.x, area.x, area.x + area.width), point.y - clamp(point.y, area.y, area.y + area.height));
  const display = displays.reduce((best, item) => (away(item) < away(best) ? item : best));
  const { x, y, width, height } = display.workArea;
  return { display: display.id, edge: point.x < x + width / 2 ? "left" : "right", along: clamp((point.y - y) / height, 0, 1) };
}

function nudge(place, direction, displays) {
  const display = displayFor(place.display, displays);
  if (direction === "left" || direction === "right") return { ...place, display: display.id, edge: direction };
  const step = (direction === "up" ? -24 : 24) / display.workArea.height;
  return { ...place, display: display.id, along: clamp(place.along + step, 0, 1) };
}

/**
 * The window for a place. It never leaves the display: near a corner the window stops and
 * ``anchor``, the height of the dot inside it, moves instead. ``displays`` starts with the
 * main one, which is where the companion goes when its own display is gone.
 */
function companionBounds(place, displays) {
  const { x, y, width, height } = displayFor(place.display, displays).workArea;
  const size = { width: Math.min(WIDTH, width), height: Math.min(HEIGHT, height) };
  const dot = clamp(y + place.along * height, y + MARGIN, y + height - MARGIN);
  const top = clamp(Math.round(dot - size.height / 2), y, y + height - size.height);
  return { x: place.edge === "left" ? x : x + width - size.width, y: top, ...size, anchor: Math.round(dot - top) };
}

// -- what may be asked of the main process ------------------------------------

function readPrefs(value) {
  const saved = value && typeof value === "object" ? value : {};
  const place = saved.place && typeof saved.place === "object" ? saved.place : {};
  return {
    enabled: saved.enabled !== false,
    onTop: saved.onTop !== false,
    fullscreen: saved.fullscreen === true,
    place: {
      display: Number.isFinite(place.display) ? place.display : null,
      edge: place.edge === "left" ? "left" : "right",
      along: Number.isFinite(place.along) ? clamp(place.along, 0, 1) : 0.4,
    },
  };
}

/** A message from the companion's page, rebuilt from checked parts, or null. */
function readMessage(value) {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const { type } = value;
  const number = (item) => Number.isFinite(item) && Math.abs(item) < 100_000;
  const flag = (item) => typeof item === "boolean";
  switch (type) {
    case "ready": case "talk": case "retry": case "limits": return { type };
    case "open": return typeof value.id === "string" && ID.test(value.id) ? { type, id: value.id } : { type };
    case "inside": return flag(value.inside) ? { type, inside: value.inside } : null;
    case "expanded": return flag(value.expanded) ? { type, expanded: value.expanded } : null;
    case "menu": return number(value.x) && number(value.y) ? { type, x: Math.round(value.x), y: Math.round(value.y) } : null;
    case "move": return number(value.x) && number(value.y) && flag(value.done) ? { type, x: value.x, y: value.y, done: value.done } : null;
    case "nudge": return ["up", "down", "left", "right"].includes(value.direction) ? { type, direction: value.direction } : null;
    case "shape": {
      const rects = Array.isArray(value.rects) && value.rects.length <= 4 ? value.rects : [];
      const read = rects.filter((rect) => rect && [rect.x, rect.y, rect.width, rect.height].every((item) => Number.isInteger(item) && item >= 0 && item < 10_000));
      return read.length > 0 && read.length === rects.length ? { type, rects: read.map(({ x, y, width, height }) => ({ x, y, width, height })) } : null;
    }
    case "job": return typeof value.id === "string" && ID.test(value.id) && ACTIONS.includes(value.action) && (value.action !== "cancel" || value.confirmed === true) ? { type, id: value.id, action: value.action } : null;
    case "approval": return typeof value.id === "string" && ID.test(value.id) && (value.action === "reject" || (value.action === "approve" && value.confirmed === true)) ? { type, id: value.id, action: value.action } : null;
    default: return null;
  }
}

/** Whether what was shown still allows it. An old picture is never acted on. */
function permitted(message, { snapshot, fetchedAt, failure, acting }, now) {
  if (!snapshot || failure || fetchedAt === null || now - fetchedAt > STALE_AFTER || acting[message.id]) return false;
  if (message.type === "approval") return snapshot.approvals.some((item) => item.id === message.id && (message.action === "reject" || item.decideHere));
  return snapshot.jobs.some((job) => job.id === message.id && job.actions.includes(message.action));
}

/**
 * What came of an action. ``status`` is null when no answer came, which is not the same as
 * failing: an approved job can run for a long time. The backend's own text is not shown.
 */
function outcomeOf(message, status) {
  const approval = message.type === "approval";
  if (status === null || status === 504) return { tone: "unsure", text: "No answer yet. It may still be going on. Open Ray to see." };
  if (status >= 200 && status < 300) {
    return { tone: "ok", text: { approve: "Approved and done.", reject: "Rejected. It did not run.", pause: "Paused. Its files are kept.", resume: "Going on with it.", cancel: "Cancelled. Its files are kept on its branch." }[message.action] };
  }
  if (status === 404) return { tone: "bad", text: approval ? "That request was already decided." : "That job is no longer there." };
  if (status === 409) return { tone: "bad", text: "The job has moved on, so that did not happen." };
  if (message.action === "approve" && status === 500) return { tone: "bad", text: "Approved, but it ran into a problem. Open Ray to see what." };
  return { tone: "bad", text: "That did not work. Open Ray to see why." };
}

module.exports = {
  CANCEL_CONSEQUENCE, STALE_AFTER, ago, allowance, companionBounds, nudge, outcomeOf, permitted,
  readMessage, readPayload, readPrefs, refreshDelay, resetTime, shortLabelOf, signalOf, snap, vendorOf, viewOf,
};
