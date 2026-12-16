/**
 * The Agents screen: coverage for one election along its Results path
 * (Presidential: zone > state > LGA > ward; Senate: zone > senatorial district
 * > LGA > ward; House of Reps: zone > state > federal constituency > LGA >
 * ward; Governorship: state > LGA > ward; State House of Assembly: state >
 * state constituency > ward), then the ward's agent table. Shapes match the
 * API (GET /agent-coverage?election=&within=level:id).
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type CoverageLevel =
  | "nigeria"
  | "zone"
  | "state"
  | "senatorial_district"
  | "federal_constituency"
  | "state_constituency"
  | "lga"
  | "ward"
  | "polling_unit";

export type ElectionKey = "presidential" | "senate" | "house_of_reps" | "governorship" | "state_assembly" | string;

export interface CoverageElection {
  id: string;
  name: string;
  type: ElectionKey;
  short_label: string;
  day_id: string | null;
  day_label: string | null;
  in_progress: boolean;
}

export interface CoverageCounts {
  polling_units: number;
  with_agent: number;
  without_agent: number;
  pin_issued: number;
  signed_in: number;
  /** Called at least once, but no Reached call in the last 2 hours; null when the day is not open. */
  not_reached: number | null;
  /** Nobody has called them yet (their own list); null when the day is not open. */
  never_called?: number | null;
}

export interface CoverageCrumb {
  level: CoverageLevel;
  id: string | null;
  name: string;
}

export interface CoverageChild {
  level: CoverageLevel;
  id: string;
  code: string;
  name: string;
  counts: CoverageCounts;
  below: number;
  /** Districts and constituencies: their state (the cards are grouped by it). */
  state_name: string | null;
  /** An LGA only partly inside the constituency in view. */
  partial: boolean;
}

export interface CoverageMuted {
  level: CoverageLevel;
  id: string;
  name: string;
  reason: string;
  state_name: string | null;
}

export interface CoverageArea<A = unknown, P = unknown> {
  election: CoverageElection;
  path: CoverageLevel[];
  level: CoverageLevel;
  child_level: CoverageLevel;
  child_label: string;
  crumbs: CoverageCrumb[];
  area: CoverageCounts;
  children: CoverageChild[];
  left_out: CoverageMuted[];
  not_contested: CoverageMuted[];
  /** Ward level: the election's agents; everyone on the day's lists there; PUs with no agent for it. */
  agents: A[] | null;
  day_agents: A[] | null;
  no_agent: P[] | null;
  home: CoverageCrumb[] | null;
  moved_home: boolean;
}

export type CoverageStatusKey = "none" | "short" | "partly" | "covered";

export interface CoverageStatus {
  key: CoverageStatusKey;
  label: string;
  tone: "ok" | "warning" | "danger" | "none";
}

/**
 * The status rule, always shown with its text: no agent at all, under half
 * covered, some but not all, every polling unit.
 */
export function coverageStatus(c: Pick<CoverageCounts, "with_agent" | "polling_units">): CoverageStatus {
  if (c.with_agent <= 0) return { key: "none", label: "No agents yet", tone: "danger" };
  if (c.polling_units > 0 && c.with_agent >= c.polling_units) return { key: "covered", label: "Covered", tone: "ok" };
  if (c.with_agent / c.polling_units < 0.5) return { key: "short", label: "Short of agents", tone: "warning" };
  return { key: "partly", label: "Partly covered", tone: "none" };
}

export function coverageShare(c: Pick<CoverageCounts, "with_agent" | "polling_units">): number {
  return c.polling_units > 0 ? c.with_agent / c.polling_units : 0;
}

export type CoverageOrder = "least" | "az";

/** "Least covered first" (lowest share, then most PUs without an agent), or A–Z. */
export function sortCoverage(children: CoverageChild[], order: CoverageOrder): CoverageChild[] {
  const out = [...children];
  if (order === "az") return out.sort((a, b) => a.name.localeCompare(b.name));
  return out.sort(
    (a, b) =>
      coverageShare(a.counts) - coverageShare(b.counts) ||
      b.counts.without_agent - a.counts.without_agent ||
      a.name.localeCompare(b.name),
  );
}

export function coverageWithin(crumbs: CoverageCrumb[]): string[] {
  return crumbs.filter((c) => c.level !== "nigeria" && c.id).map((c) => `${c.level}:${c.id}`);
}

function query(election: string | null, within: string[], extra: Record<string, string> = {}): string {
  const q = new URLSearchParams();
  if (election) q.set("election", election);
  for (const w of within) q.append("within", w);
  for (const [k, v] of Object.entries(extra)) q.set(k, v);
  const s = q.toString();
  return s ? `?${s}` : "";
}

/** The API path for one area of an election's coverage. */
export function coveragePath(election: string | null, within: string[]): string {
  return `/agent-coverage${query(election, within)}`;
}

/** The screen's own URL: the election and the area, so a link or refresh lands on the same view. */
export function agentsHref(election: string | null, within: string[] = []): string {
  return `/room/agents${query(election, within)}`;
}

export function downloadHref(
  election: string,
  within: string[],
  only: "agents" | "uncovered" | "all" = "agents",
): string {
  return `/api/v1/agent-coverage/download.csv${query(election, within, { only })}`;
}

const NOUN: Record<string, [string, string]> = {
  zone: ["geopolitical zone", "geopolitical zones"],
  state: ["state", "states"],
  senatorial_district: ["senatorial district", "senatorial districts"],
  federal_constituency: ["federal constituency", "federal constituencies"],
  state_constituency: ["state constituency", "state constituencies"],
  lga: ["LGA", "LGAs"],
  ward: ["ward", "wards"],
  polling_unit: ["polling unit", "polling units"],
};

export function levelNoun(level: CoverageLevel, plural = false): string {
  const [one, many] = NOUN[level] ?? [level, level];
  return plural ? many : one;
}

export function countOf(n: number, level: CoverageLevel, format: (n: number) => string = String): string {
  return `${format(n)} ${levelNoun(level, n !== 1)}`;
}

/** A card's sub-line along the election's path: "3 states · 1,240 polling units". */
export function coverageCardLine(
  c: CoverageChild,
  path: CoverageLevel[],
  format: (n: number) => string = String,
): string {
  const pus = countOf(c.counts.polling_units, "polling_unit", format);
  const next = path[path.indexOf(c.level) + 1];
  const line = next && next !== "polling_unit" ? `${countOf(c.below, next, format)} · ${pus}` : pus;
  return c.partial ? `Part of the LGA · ${line}` : line;
}

/** The kind of area an agent list can also be uploaded for, by election (besides a state). */
export const OWN_AREA: Record<string, CoverageLevel> = {
  senate: "senatorial_district",
  house_of_reps: "federal_constituency",
  state_assembly: "state_constituency",
};

/**
 * Where "Import agents for this …" shows on the drill-down: at a state, and
 * at the election's own kind of area (a senatorial district for the Senate,
 * a federal constituency for the House of Reps, a state constituency for the
 * State House of Assembly). Null elsewhere.
 */
export function importArea(
  v: Pick<CoverageArea, "level" | "crumbs" | "election">,
): { level: CoverageLevel; id: string; noun: string } | null {
  const own = OWN_AREA[v.election.type];
  if (v.level !== "state" && v.level !== own) return null;
  const crumb = v.crumbs.find((c) => c.level === v.level);
  return crumb?.id ? { level: v.level, id: crumb.id, noun: levelNoun(v.level) } : null;
}

/** The follow-up lists sit at the level whose areas are wards (an LGA; a state constituency). */
export function showsFollowUp(v: Pick<CoverageArea, "child_level">): boolean {
  return v.child_level === "ward";
}

/** The Setup link that opens the upload form with the day, election and area chosen. */
export function importHref(dayId: string, electionId: string, level: CoverageLevel, areaId: string): string {
  const q = new URLSearchParams({ tab: "agents", day: dayId, elections: electionId, level, area: areaId });
  return `/room/setup?${q}`;
}
