/**
 * Follow-up on the Agents screen, from the selected election's agent list:
 * "Not reached in the last 2 hours", "Never called" and "Wrong number". A
 * filter on the ward's agent table, lists at the level above the wards (an
 * LGA; a state constituency). The server decides who is on each
 * (GET /agents?call=&election=&within=level:id): "not reached" needs the
 * whole call history, not only the last call.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

import { CALL_FILTERS, type CallFilter } from "../calls/calls.ts";

export type FollowUp = Exclude<CallFilter, "all">;

/** The three lists, in the order they are shown. */
export const FOLLOW_UPS: Array<{ id: FollowUp; label: string }> = CALL_FILTERS.filter(
  (f): f is { value: FollowUp; label: string } => f.value !== "all",
).map((f) => ({ id: f.value, label: f.label }));

/** The ward table's filter: every agent, or one of the lists. */
export const WARD_FILTERS: Array<{ id: CallFilter; label: string }> = CALL_FILTERS.map((f) => ({
  id: f.value,
  label: f.label,
}));

export const FOLLOW_UP_PAGE = 50;
/** A ward has at most a few hundred polling units: one request holds them all. */
export const WARD_MAX = 500;

/** The election's agents in the area (its path, as level:id) on one list: active, with a polling unit. */
export function followUpPath(
  election: string,
  within: string[],
  list: FollowUp,
  { limit = FOLLOW_UP_PAGE, offset = 0 }: { limit?: number; offset?: number } = {},
): string {
  const q = new URLSearchParams({ election });
  for (const w of within) q.append("within", w);
  q.set("call", list);
  q.set("assigned", "true");
  q.set("active", "true");
  q.set("limit", String(limit));
  if (offset > 0) q.set("offset", String(offset));
  return `/agents?${q}`;
}

/** What an empty list says. */
export function followUpEmpty(list: FollowUp): string {
  if (list === "not_reached_2h") return "Every agent here who has been called was reached in the last 2 hours.";
  if (list === "never_called") return "Every agent here has been called at least once.";
  return "No agent here has a number marked wrong.";
}

/** The heading above a list: "Never called · 12 agents". */
export function followUpTitle(list: FollowUp, total: number, format: (n: number) => string = String): string {
  const label = FOLLOW_UPS.find((f) => f.id === list)?.label ?? list;
  return `${label} · ${format(total)} ${total === 1 ? "agent" : "agents"}`;
}

/** Keep only the ward rows the server put on the list, in the ward table's order. */
export function onList<T extends { agent: { id: string } }>(rows: T[], ids: ReadonlySet<string> | null): T[] {
  return ids === null ? rows : rows.filter((r) => ids.has(r.agent.id));
}
