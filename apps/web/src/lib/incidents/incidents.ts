/**
 * Incidents and "I am in danger" (spec 7, 8.3): the words and shapes shared by
 * the agent's phone and the situation room. Pure: no React, no browser.
 */
import type { ItemView } from "../outbox/outbox.ts";

/** What happened, in the order the agent sees them (the server's keys). */
export const CATEGORIES: { id: string; label: string }[] = [
  { id: "violence", label: "Violence or threats" },
  { id: "vote_buying", label: "Vote buying" },
  { id: "ballot_snatching", label: "Ballot snatching" },
  { id: "materials_late", label: "Materials late" },
  { id: "bvas_not_working", label: "BVAS not working" },
  { id: "agents_blocked", label: "Agents blocked" },
  { id: "result_sheet_problem", label: "Result sheet problem" },
  { id: "other", label: "Other" },
];

export const SEVERITIES: { id: string; label: string; hint: string }[] = [
  { id: "low", label: "Low", hint: "Note it" },
  { id: "serious", label: "Serious", hint: "Needs action" },
  { id: "critical", label: "Critical", hint: "Urgent / danger" },
];

export const DANGER_LABEL = "Danger alert";
export const MAX_DESCRIPTION = 1000;
/** How long "I am in danger" must be held. */
export const HOLD_MS = 2_000;
export const EMERGENCY_NUMBER = "112";

export function categoryLabel(id: string | null): string {
  return CATEGORIES.find((c) => c.id === id)?.label ?? "Incident";
}

/** "Keep holding… 1.2 s" while the danger button is held; null when it is not held. */
export function holdText(heldMs: number | null): string | null {
  if (heldMs === null) return null;
  const left = Math.max(0, HOLD_MS - heldMs) / 1000;
  return left <= 0 ? "Release to confirm" : `Keep holding… ${left.toFixed(1)} s`;
}

/** "Found · within 12 m", "Looking…" or "Not available" for the agent's position. */
export function positionText(
  position: { accuracy_m: number | null } | null | undefined,
  looking = false,
): string {
  if (position) return position.accuracy_m === null ? "Found" : `Found · within ${Math.round(position.accuracy_m)} m`;
  return looking ? "Looking…" : "Not available";
}

/** The phone's own word for a report: "Sent" once the server has it, else "Waiting to send". */
export function phoneStatus(item: Pick<ItemView, "status" | "needsRetry">): { label: string; tone: "ok" | "wait" | "error" } {
  if (item.status === "received") return { label: "Sent", tone: "ok" };
  if (item.needsRetry) return { label: "Not sent", tone: "error" };
  return { label: "Waiting to send", tone: "wait" };
}

/** What the agent's report looks like to them, from the server (GET /me/incidents). */
export interface MyIncident {
  id: string;
  ref: string;
  kind: "report" | "danger";
  title: string;
  severity: string;
  severity_label: string;
  status: string;
  status_label: string;
  text: string;
  reported_at: string;
  received_at: string;
  photos_expected: number;
  photos_received: number;
  is_test: boolean;
}

// --- The situation room --------------------------------------------------------------------

export type IncidentStatus = "open" | "handling" | "resolved";

export interface IncidentPhoto {
  id: string;
  status: string;
  captured_at: string;
  stored_at: string | null;
  shrunk: boolean;
}

export interface IncidentEvent {
  at: string;
  kind: string;
  text: string;
  by: string | null;
  note: string | null;
  escalation_ref: string | null;
}

export interface IncidentDay {
  id: string;
  label: string;
  is_test: boolean;
}

export interface Incident {
  id: string;
  ref: string;
  kind: "report" | "danger";
  title: string;
  category: string | null;
  severity: "low" | "serious" | "critical";
  severity_label: string;
  status: IncidentStatus;
  status_label: string;
  description: string | null;
  level: string;
  place: string;
  pu_code: string | null;
  pu_name: string | null;
  ward_name: string | null;
  lga_name: string;
  agent: { id: string; name: string; phone: string | null };
  reported_at: string;
  received_at: string;
  time_text: string;
  position: string;
  latitude: number | null;
  longitude: number | null;
  handled_by: string | null;
  handled_by_me: boolean;
  handled_at: string | null;
  resolved_at: string | null;
  photos_expected: number;
  photos: IncidentPhoto[];
  day: IncidentDay;
  is_test: boolean;
  clock_ahead: boolean;
  on_ended_assignment: boolean;
  can_act: boolean;
}

export interface IncidentDetail extends Incident {
  events: IncidentEvent[];
  escalations: string[];
}

export interface IncidentFilter {
  id: string;
  label: string;
  count: number;
}

export interface IncidentList {
  day: IncidentDay | null;
  show: string;
  filters: IncidentFilter[];
  total: number;
  page: number;
  page_size: number;
  items: Incident[];
  can_act: boolean;
  notice: string;
}

export interface DangerAlert {
  id: string;
  ref: string;
  agent: string;
  agent_id: string;
  agent_phone: string | null;
  place: string;
  pu_code: string | null;
  time_text: string;
  received_at: string;
  position: string;
  is_test: boolean;
  day_id: string;
  can_act: boolean;
}

export interface DangerAlerts {
  total: number;
  items: DangerAlert[];
}

export const INCIDENTS_PATH = "/room/incidents";
export const FILTER_IDS = ["open", "critical", "mine", "resolved", "all"] as const;

export function incidentsHref(opts: { show?: string | null; id?: string | null; day?: string | null } = {}): string {
  const q = new URLSearchParams();
  if (opts.show && opts.show !== "open") q.set("show", opts.show);
  if (opts.day) q.set("day", opts.day);
  if (opts.id) q.set("id", opts.id);
  const s = q.toString();
  return s ? `${INCIDENTS_PATH}?${s}` : INCIDENTS_PATH;
}

/** Badge tone for a severity or a danger alert (danger and critical: alert red; serious: amber). */
export function severityTone(i: Pick<Incident, "kind" | "severity">): "danger" | "warning" | "none" {
  if (i.kind === "danger" || i.severity === "critical") return "danger";
  if (i.severity === "serious") return "warning";
  return "none";
}

/** Badge tone for where it stands: New (alert), Being handled (amber), Resolved (green). */
export function statusTone(status: IncidentStatus): "danger" | "warning" | "ok" {
  return status === "open" ? "danger" : status === "handling" ? "warning" : "ok";
}

/** What the room may do next with an incident, as button ids, in screen order. */
export function actionsFor(i: Pick<Incident, "status" | "handled_by_me" | "can_act" | "level">): string[] {
  if (!i.can_act) return [];
  const out: string[] = [];
  if (i.status === "resolved") return ["reopen"];
  if (!(i.status === "handling" && i.handled_by_me)) out.push("take");
  out.push("note", "resolve");
  if (i.level === "polling_unit") out.push("legal");
  return out;
}

/** New danger alerts since the last look: those whose id was not in the last list (for the sound). */
export function newAlertIds(before: readonly string[], now: readonly { id: string }[]): string[] {
  const seen = new Set(before);
  return now.filter((a) => !seen.has(a.id)).map((a) => a.id);
}

/** The banner's line: "DANGER ALERT · Name · PU · place · 14:22 · Found · within 12 m". */
export function alertLine(a: DangerAlert): string {
  return [a.agent, a.place, a.time_text, a.position].filter(Boolean).join(" · ");
}
