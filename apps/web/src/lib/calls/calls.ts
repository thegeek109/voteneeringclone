/**
 * Calling agents from the situation room (pure helpers; no React).
 *
 * The Call button is a tel: link: a phone dials straight away and a laptop
 * hands it to the linked phone (e.g. Windows Phone Link). Pressing it records
 * the call; the caller then says how it went, once.
 */

export type CallOutcome = "reached" | "no_answer" | "switched_off" | "busy" | "wrong_number";

/** A call as the API sends it (CallOut). Times are UTC ISO strings. */
export interface CallRecord {
  id: string;
  agent_id: string;
  agent_name: string;
  caller_name: string;
  started_at: string;
  outcome: CallOutcome | null;
  outcome_label: string;
  note: string | null;
  pu_code: string | null;
}

export const NO_OUTCOME = "No outcome recorded";
export const NOTE_MAX = 280;

/** The one-tap choices, in the order shown. Tone for the outcome's badge. */
export const OUTCOMES: ReadonlyArray<{ value: CallOutcome; label: string; tone: "ok" | "warning" | "none" }> = [
  { value: "reached", label: "Reached", tone: "ok" },
  { value: "no_answer", label: "No answer", tone: "warning" },
  { value: "switched_off", label: "Switched off", tone: "warning" },
  { value: "busy", label: "Busy", tone: "none" },
  { value: "wrong_number", label: "Wrong number", tone: "warning" },
];

export function outcomeLabel(outcome: CallOutcome | null): string {
  return OUTCOMES.find((o) => o.value === outcome)?.label ?? NO_OUTCOME;
}

export function outcomeTone(outcome: CallOutcome | null): "ok" | "warning" | "none" {
  return OUTCOMES.find((o) => o.value === outcome)?.tone ?? "none";
}

/** Who may call: coordinators (in their area), admins and super admins. */
export function canCall(role: string): boolean {
  return role === "coordinator" || role === "admin" || role === "super_admin";
}

/** "tel:+2348031234567": the full international number, so any phone dials it. */
export function telHref(phone: string): string {
  return `tel:${phone.replace(/[^\d+]/g, "")}`;
}

const lagosDay = new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Lagos", year: "numeric", month: "2-digit", day: "2-digit" });
const lagosTime = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Lagos", hour: "2-digit", minute: "2-digit", hour12: false });
const lagosDate = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Lagos", day: "numeric", month: "short" });

/** "23:41" today (Lagos), else "21 Nov 23:41". */
export function callTime(iso: string, nowMs: number = Date.now()): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "—";
  const time = lagosTime.format(at);
  return lagosDay.format(at) === lagosDay.format(new Date(nowMs)) ? time : `${lagosDate.format(at)} ${time}`;
}

/** "Last call 23:41 · Bestman · No answer", or "Never called". */
export function lastCallText(call: CallRecord | null | undefined, nowMs: number = Date.now()): string {
  if (!call) return "Never called";
  return `Last call ${callTime(call.started_at, nowMs)} · ${call.caller_name} · ${outcomeLabel(call.outcome)}`;
}

export function noteProblem(note: string): string | null {
  return note.trim().length > NOTE_MAX ? `Keep the note to ${NOTE_MAX} characters.` : null;
}

/** Setup > Agents follow-up filters. */
export type CallFilter = "all" | "not_reached_2h" | "never_called" | "wrong_number";
export const CALL_FILTERS: ReadonlyArray<{ value: CallFilter; label: string }> = [
  { value: "all", label: "All agents" },
  { value: "not_reached_2h", label: "Not reached in the last 2 hours" },
  { value: "never_called", label: "Never called" },
  { value: "wrong_number", label: "Wrong number" },
];

export const PHONE_MAY_BE_WRONG = "Phone may be wrong";

/** Why a quick-find result matched (FoundAgentOut.matched). */
export const MATCHED_LABEL: Record<string, string> = {
  name: "Name",
  pu_name: "Polling unit name",
  pu_code: "PU code",
  phone: "Phone (last digits)",
};

/** The "/" shortcut opens quick find, except while typing in a field. */
export function isQuickFindKey(e: {
  key: string;
  ctrlKey?: boolean;
  metaKey?: boolean;
  altKey?: boolean;
  target?: { tagName?: string; isContentEditable?: boolean } | null;
}): boolean {
  if (e.key !== "/" || e.ctrlKey || e.metaKey || e.altKey) return false;
  const tag = e.target?.tagName?.toUpperCase();
  if (tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT") return false;
  return !e.target?.isContentEditable;
}

/** Quick find asks the server once the text is worth searching. */
export function quickFindReady(text: string): boolean {
  return text.trim().length >= 2;
}
