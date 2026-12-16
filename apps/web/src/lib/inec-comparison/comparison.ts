/**
 * The INEC comparison pages: agent-reported figures against INEC's (IReV),
 * from Nigeria down to one polling unit. Pure helpers (routes, statuses,
 * sorting, the four-colour bar, the "Check INEC now" wording), tested in
 * tests/inec-comparison.test.mts.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

import { pickElection, type ResultsDay } from "../results/national.ts";

export type Status = "match" | "differs" | "waiting" | "no_agent";
/** Bar and tile order, as in the design: Match, Differs, Waiting, No agent result. */
export const STATUSES: Status[] = ["match", "differs", "waiting", "no_agent"];
export type Level =
  | "nigeria"
  | "zone"
  | "state"
  | "senatorial_district"
  | "federal_constituency"
  | "state_constituency"
  | "lga"
  | "ward";
export type Sort = "attention" | "az";

/**
 * Each election drills through its own path, the same as the result pages
 * (AREA_PATH in apps/api/app/services/election_days.py). An election with no
 * election day uses the older path (no zone level). Used to keep the page in
 * view when the election tab changes; the server's answer names the path too.
 */
/** Keyed as the election tabs name the type (results/days `type`). */
export const PATHS: Record<string, Array<Level | "polling_unit">> = {
  presidential: ["nigeria", "zone", "state", "lga", "ward", "polling_unit"],
  governorship: ["nigeria", "state", "lga", "ward", "polling_unit"],
  senate: ["nigeria", "zone", "senatorial_district", "lga", "ward", "polling_unit"],
  house_of_reps: ["nigeria", "zone", "state", "federal_constituency", "lga", "ward", "polling_unit"],
  state_assembly: ["nigeria", "state", "state_constituency", "ward", "polling_unit"],
};
/** The same types as the API's answers name them (election.type). */
const TYPE_KEY: Record<string, string> = {
  PRESIDENTIAL: "presidential",
  GUBERNATORIAL: "governorship",
  SENATORIAL: "senate",
  HOUSE_OF_REPRESENTATIVES: "house_of_reps",
  STATE_ASSEMBLY: "state_assembly",
};

/** Whether an area of this level can be shown for an election of this type (unknown types: only Nigeria). */
export function onPath(type: string | null | undefined, level: Level): boolean {
  if (level === "nigeria") return true;
  const key = TYPE_KEY[type ?? ""] ?? type ?? "";
  return (PATHS[key] ?? []).includes(level);
}

export const STATUS_LABEL: Record<Status, string> = {
  match: "Match",
  differs: "Differs",
  waiting: "Waiting for INEC",
  no_agent: "No agent result",
};

export const STATUS_NOTE: Record<Status, string> = {
  match: "Both sources agree on every figure",
  differs: "Both sources have it, figures differ",
  waiting: "Agent result in, INEC has not posted it yet",
  no_agent: "No agent confirmation for this unit yet",
};

/** Theme tokens (globals.css), never raw colours. */
export const STATUS_TOKEN: Record<Status, { bar: string; badgeBg: string; badgeFg: string }> = {
  match: { bar: "bg-cmp-match", badgeBg: "bg-cmp-match-bg", badgeFg: "text-cmp-match-fg" },
  differs: { bar: "bg-cmp-differs", badgeBg: "bg-cmp-differs-bg", badgeFg: "text-cmp-differs-fg" },
  waiting: { bar: "bg-cmp-waiting", badgeBg: "bg-cmp-waiting-bg", badgeFg: "text-cmp-waiting-fg" },
  no_agent: { bar: "bg-cmp-none", badgeBg: "bg-cmp-none-bg", badgeFg: "text-cmp-none-fg" },
};

export interface Counts {
  units: number;
  match: number;
  differs: number;
  waiting: number;
  no_agent: number;
  compared: number;
}

export interface AreaChild {
  level: Exclude<Level, "nigeria">;
  code: string;
  name: string;
  sub: string;
  counts: Counts;
  /** The state a district or constituency is in (cards are grouped by state at Nigeria and zone level). */
  state_name?: string | null;
  /** An LGA only partly inside the federal constituency in view. */
  partial?: boolean;
  /** An LGA under a federal constituency: that constituency's code (the link nests it). */
  within?: string | null;
}

/** An area the election holds here with nothing to count: left out, or no election on this day. */
export interface MutedArea {
  level: string;
  name: string;
  reason: string;
  state_name: string | null;
}

export interface UnitRow {
  level: "polling_unit";
  code: string;
  name: string;
  status: Status;
  status_label: string;
  agent_valid: number | null;
  inec_valid: number | null;
  gap: number;
}

export interface Crumb {
  level: Level | "polling_unit";
  code: string | null;
  name: string;
  within?: string | null;
}

export interface Check {
  scope: "election" | "state" | "polling_unit";
  code: string | null;
  label: string;
  can_press: boolean;
  blocked: "role" | "not_linked" | "off" | "admin_paused" | "paused" | "cooldown" | "running" | null;
  reason: string | null;
  last_checked_at: string | null;
  pressed_at: string | null;
  next_allowed_at: string | null;
}

export interface VoteLine {
  code: string;
  name: string;
  agent: number;
  inec: number;
  difference: number;
}

export interface Gap {
  level: string;
  code: string;
  name: string;
  text: string;
}

export interface AreaAnswer {
  election: { id: string; name: string; type: string; date: string };
  /** The election's path, from Nigeria down to polling units. */
  path: Array<Level | "polling_unit">;
  area: { level: Level; code: string | null; name: string; zone: string | null; state?: string | null; within?: string | null };
  crumbs: Crumb[];
  moved_home: boolean;
  child_level: Level | "polling_unit";
  child_title: string;
  counts: Counts;
  children: Array<AreaChild | UnitRow>;
  left_out: MutedArea[];
  not_contested: MutedArea[];
  parties: Array<{ code: string; name: string }>;
  votes: { units: number; parties: VoteLine[]; total: { agent: number; inec: number; difference: number } };
  gaps: Gap[];
  gaps_kind: "areas" | "units";
  notice: string;
  generated_at: string;
  check: Check;
}

export interface FigureLine {
  code: string;
  name: string;
  agent: number | null;
  inec: number | null;
  difference: number | null;
}

export interface UnitAnswer {
  election: { id: string; name: string; type: string; date: string };
  polling_unit: { code: string; name: string; ward: string; ward_code: string; lga: string; state: string; zone: string | null };
  crumbs: Crumb[];
  status: Status;
  status_label: string;
  message: string;
  lines: FigureLine[];
  total: FigureLine;
  agent: null | {
    result_id: string;
    version_number: number;
    received_at: string;
    status: string;
    photo: null | { url: string | null; expires_at: string | null; error: string | null };
  };
  inec: null | {
    found_at: string;
    inec_uploaded_at: string | null;
    read_at: string | null;
    read_by: "ocr" | "typed" | null;
    /** url null with an error: the image is not available from storage. */
    copy: null | { url: string | null; expires_at: string | null; content_type: string; error: string | null };
  };
  /** INEC has posted a form for this unit (seen on IReV), and whether we fetched its image. */
  inec_posted: null | { at: string; image_fetched: boolean };
  history: Array<{ at: string; action: string; text: string }>;
  ward_differences: { count: number; previous: string | null; next: string | null };
  review: { can_send: boolean; sent: null | { at: string; by: string } };
  notice: string;
  check: Check;
}

// --- Routes ----------------------------------------------------------------------------------

export const BASE = "/room/inec-comparison";
const SEGMENT: Record<Exclude<Level, "nigeria"> | "polling_unit", string> = {
  zone: "zone",
  state: "state",
  senatorial_district: "senatorial-district",
  federal_constituency: "federal-constituency",
  state_constituency: "state-constituency",
  lga: "lga",
  ward: "ward",
  polling_unit: "pu",
};
const LEVEL_OF: Record<string, Exclude<Level, "nigeria"> | "polling_unit"> = Object.fromEntries(
  Object.entries(SEGMENT).map(([level, segment]) => [segment, level as Exclude<Level, "nigeria"> | "polling_unit"]),
);
/** Codes as the server makes them: NC, 31, 31-12, 31-12-02, 31-12-02-006, 31-jos-north-bassa. */
const CODE = /^[A-Za-z0-9]+(?:-[A-Za-z0-9]+)*$/;

/**
 * Shareable paths: /room/inec-comparison, …/zone/NC, …/state/31,
 * …/senatorial-district/31-plateau-north, …/federal-constituency/31-jos-north-bassa,
 * …/state-constituency/31-jos-north-west, …/lga/31-12, …/ward/31-12-02, …/pu/31-12-02-006.
 * An LGA opened from a federal constituency (House of Reps; an LGA may be
 * split between two) nests under it: …/federal-constituency/31-jos-north-bassa/lga/31-12.
 */
export function routeFor(level: Level | "polling_unit", code: string | null, within?: string | null): string {
  if (level === "nigeria" || !code) return BASE;
  const own = `${SEGMENT[level]}/${encodeURIComponent(code)}`;
  if (level === "lga" && within) return `${BASE}/${SEGMENT.federal_constituency}/${encodeURIComponent(within)}/${own}`;
  return `${BASE}/${own}`;
}

/** The path with the election and the status filter kept in the query string. */
export function withQuery(path: string, q: { election?: string | null; show?: Status | null }): string {
  const s = new URLSearchParams();
  if (q.election) s.set("election", q.election);
  if (q.show) s.set("show", q.show);
  const text = s.toString();
  return text ? `${path}?${text}` : path;
}

/**
 * The "Election day" dropdown: another day opens that day's first election
 * (its current one, if it has one), as the room's other pickers do, at
 * Nigeria. Each day's elections have their own paths, so the area or unit
 * of the day left behind is not kept. The status filter stays. Null for a
 * day with no election (the picker never lists one).
 */
export function dayChoice(day: ResultsDay | undefined, show: Status | null): { election: string; path: string } | null {
  const tab = pickElection(day ?? null, null);
  return tab ? { election: tab.id, path: withQuery(BASE, { election: tab.id, show }) } : null;
}

export type Route =
  | { kind: "area"; level: Level; code: string | null; within: string | null }
  | { kind: "unit"; code: string };

function codeOf(raw: string): string | null {
  const code = raw.trim();
  return code.length <= 120 && CODE.test(code) ? code : null;
}

/** What the URL's segments after /room/inec-comparison name; null if nothing. */
export function parseRoute(segments: string[] | undefined): Route | null {
  let parts: string[];
  try {
    parts = (segments ?? []).map((p) => decodeURIComponent(p));
  } catch {
    return null;
  }
  if (parts.length === 0) return { kind: "area", level: "nigeria", code: null, within: null };
  if (parts.length === 4) {
    // An LGA opened from a federal constituency.
    if (parts[0] !== SEGMENT.federal_constituency || parts[2] !== SEGMENT.lga) return null;
    const within = codeOf(parts[1]);
    const code = codeOf(parts[3]);
    return within && code ? { kind: "area", level: "lga", code, within } : null;
  }
  if (parts.length !== 2) return null;
  const level = LEVEL_OF[parts[0]];
  const code = codeOf(parts[1]);
  if (!level || !code) return null;
  if (level === "polling_unit") return { kind: "unit", code };
  return { kind: "area", level, code: level === "zone" ? code.toUpperCase() : code, within: null };
}

export function areaApiPath(election: string | null, level: Level, code: string | null, within?: string | null): string {
  const s = new URLSearchParams();
  if (election) s.set("election", election);
  s.set("level", level);
  if (code) s.set("id", code);
  if (within) s.set("within", within);
  return `/inec-comparison?${s}`;
}

export function unitApiPath(code: string, election: string | null): string {
  return `/inec-comparison/units/${encodeURIComponent(code)}${election ? `?election=${encodeURIComponent(election)}` : ""}`;
}

export function parseShow(value: string | null | undefined): Status | null {
  return value && (STATUSES as string[]).includes(value) ? (value as Status) : null;
}

// --- Numbers and words ---------------------------------------------------------------------

export function fmt(n: number | null | undefined): string {
  return n === null || n === undefined ? "—" : n.toLocaleString("en-US");
}

/** "+12", "−3" (a real minus), "0". */
export function signed(n: number | null | undefined): string {
  if (n === null || n === undefined) return "—";
  if (n === 0) return "0";
  return n > 0 ? `+${fmt(n)}` : `−${fmt(-n)}`;
}

/** "93.4%" of compared units that match, or "—" when nothing is compared. */
export function matchShare(c: Counts): string {
  return c.compared ? `${((100 * c.match) / c.compared).toFixed(1)}%` : "—";
}

export function partyName(code: string): string {
  return code === "OTHERS" ? "All other parties" : code;
}

const NOUN: Record<Exclude<Level, "nigeria"> | "polling_unit", [string, string]> = {
  zone: ["geopolitical zone", "geopolitical zones"],
  state: ["state", "states"],
  senatorial_district: ["senatorial district", "senatorial districts"],
  federal_constituency: ["federal constituency", "federal constituencies"],
  state_constituency: ["state constituency", "state constituencies"],
  lga: ["local government", "local governments"],
  ward: ["ward", "wards"],
  polling_unit: ["polling unit", "polling units"],
};

export function count(n: number, level: Exclude<Level, "nigeria"> | "polling_unit"): string {
  const [one, many] = NOUN[level];
  return `${fmt(n)} ${n === 1 ? one : many}`;
}

/** A constituency reads "<name> constituency" in the title and the path bar, as on the result pages. */
export function displayName(level: Level | "polling_unit", name: string): string {
  return level === "federal_constituency" || level === "state_constituency" ? `${name} constituency` : name;
}

/** The card's marker for an LGA only partly inside the federal constituency in view. */
export const PART_OF_LGA = "part of LGA";

/** The line under an area's name, along the election's own path. */
export function areaSub(a: AreaAnswer): string {
  const n = a.children.length;
  if (a.area.level === "nigeria") {
    return "Agent-reported results compared with INEC’s IReV results, polling unit by polling unit.";
  }
  if (a.child_level === "polling_unit") return `${count(n, "polling_unit")}. Choose one to see both sheets side by side.`;
  const next = a.path[a.path.indexOf(a.child_level) + 1] ?? "polling_unit";
  const lead = `${count(n, a.child_level as Exclude<Level, "nigeria">)}`;
  if (a.area.level === "lga") {
    const where = [a.area.state, a.area.zone].filter(Boolean).join(", ");
    return `${lead}, ${count(a.counts.units, "polling_unit")}.${where ? ` ${where}.` : ""}`;
  }
  return `${lead}. Choose one to see its ${NOUN[next as Exclude<Level, "nigeria"> | "polling_unit"][1]}.`;
}

/**
 * District and constituency cards grouped by state (at Nigeria and zone level,
 * as on the result pages); one group with no heading when they are all in one
 * state, or for any other kind of card.
 */
export function groupByState<T extends { state_name?: string | null }>(rows: T[]): { state: string | null; rows: T[] }[] {
  const states = new Set(rows.map((r) => r.state_name ?? null));
  if (states.size <= 1 || states.has(null)) return [{ state: null, rows }];
  const groups = new Map<string, T[]>();
  for (const r of rows) groups.set(r.state_name as string, [...(groups.get(r.state_name as string) ?? []), r]);
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([state, rs]) => ({ state, rows: rs }));
}

/** The heading over the largest gaps: child areas by share at Nigeria and zones, units below. */
export function gapsTitle(a: AreaAnswer): string {
  if (a.gaps_kind === "areas") return `${a.child_title.replace(/ \(.*\)$/, "")} with the highest share of differences`;
  return `Largest gaps in ${displayName(a.area.level, a.area.name)}`;
}

/** "17:22" in Nigeria time. */
export function lagosClock(iso: string | null | undefined): string {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Africa/Lagos" }).format(d);
}

// --- The four-colour bar, badges and chips ---------------------------------------------------

export interface Segment {
  status: Status;
  width: string;
  dim: boolean;
}

/** One segment per status, in bar order; others dim while a status is picked. */
export function segments(c: Counts, picked: Status | null): Segment[] {
  const total = c.units || 1;
  return STATUSES.map((status) => ({
    status,
    width: `${((100 * c[status]) / total).toFixed(2)}%`,
    dim: picked !== null && picked !== status,
  }));
}

export function barLabel(c: Counts): string {
  return STATUSES.map((s) => `${STATUS_LABEL[s]} ${fmt(c[s])}`).join(", ");
}

/** The card badge: "12 differ", "All match" or "Nothing to compare", always in words. */
export function badge(c: Counts): { text: string; tone: Status } {
  if (c.differs > 0) return { text: `${fmt(c.differs)} differ`, tone: "differs" };
  if (c.compared > 0) return { text: "All match", tone: "match" };
  return { text: "Nothing to compare", tone: "no_agent" };
}

/** A card stands out when at least 6% of its compared units differ. */
export function standsOut(c: Counts): boolean {
  return c.compared > 0 && c.differs / c.compared >= 0.06;
}

// --- Sorting -----------------------------------------------------------------------------------

/** Cards: "Needs attention first" puts the most of the picked status (Differs if none) first; "A to Z" by name. */
export function sortAreas<T extends { name: string; counts: Counts }>(rows: T[], sort: Sort, picked: Status | null): T[] {
  const key = picked ?? "differs";
  return [...rows].sort((a, b) =>
    sort === "az" ? a.name.localeCompare(b.name) : b.counts[key] - a.counts[key] || a.name.localeCompare(b.name),
  );
}

const UNIT_ORDER: Record<Status, number> = { differs: 0, waiting: 1, no_agent: 2, match: 3 };

/** A ward's units: only the picked status if any, differences first, then by code. */
export function sortUnits(rows: UnitRow[], picked: Status | null): UnitRow[] {
  return rows
    .filter((r) => !picked || r.status === picked)
    .sort((a, b) => UNIT_ORDER[a.status] - UNIT_ORDER[b.status] || a.code.localeCompare(b.code));
}

export function sortNote(picked: Status | null): string {
  return picked ? `Showing: ${STATUS_LABEL[picked]}` : "Differences first";
}

// --- Votes in the compared units ---------------------------------------------------------------

export interface VoteBar extends VoteLine {
  agentWidth: string;
  inecWidth: string;
  delta: string;
}

export function voteBars(lines: VoteLine[]): VoteBar[] {
  const most = Math.max(1, ...lines.flatMap((l) => [l.agent, l.inec]));
  return lines.map((l) => ({
    ...l,
    name: partyName(l.code),
    agentWidth: `${Math.round((100 * l.agent) / most)}%`,
    inecWidth: `${Math.round((100 * l.inec) / most)}%`,
    delta: l.difference === 0 ? "no difference" : `${signed(l.difference)} at INEC`,
  }));
}

// --- "Check INEC now" --------------------------------------------------------------------------

export function checkButton(c: Check): string {
  if (c.blocked === "cooldown" && c.pressed_at) return `Checked at ${lagosClock(c.pressed_at)}`;
  return `Check INEC now: ${c.label}`;
}

/** The line under the button: why it waits, else when INEC was last checked here. */
export function checkNote(c: Check): string {
  if (c.blocked === "cooldown" && c.next_allowed_at) return `You can check again at ${lagosClock(c.next_allowed_at)}.`;
  if (c.reason && c.blocked !== "cooldown") return c.reason;
  return c.last_checked_at
    ? `INEC results last checked at ${lagosClock(c.last_checked_at)} WAT.`
    : "INEC has not been checked for this area yet.";
}

/** The body for POST /inec-comparison/check. */
export function checkBody(c: Check, election: string): { election_id: string; scope: Check["scope"]; code?: string } {
  return c.scope === "election" ? { election_id: election, scope: "election" } : { election_id: election, scope: c.scope, code: c.code ?? "" };
}

// --- The polling unit page ---------------------------------------------------------------------

/** "INEC's copy was not fetched" in words when there is no image, by status. */
export function noCopyText(status: Status, hasInec: boolean, posted = false): string {
  if (hasInec) return "";
  if (posted && status === "waiting") return "INEC has posted this unit. Its image is being fetched.";
  if (posted)
    return "INEC has posted this unit, but its image was not fetched: images are fetched for the watch states and for units with an agent result.";
  if (status === "waiting") return "INEC has not posted this unit yet, so there is no INEC copy to show.";
  return "INEC has not posted this unit, or it has not been seen on IReV yet.";
}

export function differenceNote(count: number, ward: string): string {
  if (count === 0) return "No other differences in this ward.";
  return `${count} other ${count === 1 ? "difference" : "differences"} in ${ward}.`;
}
