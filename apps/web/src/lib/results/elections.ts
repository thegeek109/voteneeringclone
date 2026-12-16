/**
 * Which election a room screen shows (from ?election=<id>). The picker
 * itself is components/election-picker.tsx (day dropdown and tabs).
 */
import type { StaffElection } from "../election-day/fixture.ts";
import { formatElectionDate } from "../election-day/day.ts";

export type { StaffElection };

/** The election asked for in the URL if it exists, else the current one, else the first real one (never a test election unless asked for). */
export function pickElection(list: StaffElection[], requested: string | null | undefined): StaffElection | null {
  const real = list.filter((e) => !e.is_test);
  return list.find((e) => e.id === requested) ?? real.find((e) => e.is_current) ?? real[0] ?? null;
}

/** The test election a room screen shows (from ?election=), for the TEST strip; null for a real one. */
export function shownTestElection(list: StaffElection[] | null, requested: string | null | undefined): StaffElection | null {
  if (!list || !requested) return null;
  return list.find((e) => e.id === requested && e.is_test) ?? null;
}

/** The same page for another election, keeping the other query parameters. */
export function withElection(pathname: string, search: string, electionId: string): string {
  const q = new URLSearchParams(search);
  q.set("election", electionId);
  return `${pathname}?${q.toString()}`;
}

/**
 * The room header's election line: the current election and its date, from
 * the server (never a fixed label). Null while unknown; a plain note if
 * there is no current election.
 */
export function headerElection(list: StaffElection[] | null): string | null {
  if (list === null) return null;
  const current = list.find((e) => e.is_current);
  if (!current) return "No current election";
  return `${current.label} · ${formatElectionDate(current.date)}`;
}

/** Sent on the window when an admin changes the current election, so the room header updates without a reload. */
export const ELECTIONS_CHANGED = "bi:elections-changed";

export function announceElectionsChanged(): void {
  if (typeof window !== "undefined") window.dispatchEvent(new Event(ELECTIONS_CHANGED));
}
