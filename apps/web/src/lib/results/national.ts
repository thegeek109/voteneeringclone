/**
 * The national Results screen (pure helpers; no React). Shapes match the API
 * (GET /results/days, GET /elections/{id}/results?within=level:id).
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type Level =
  | "nigeria"
  | "zone"
  | "state"
  | "senatorial_district"
  | "federal_constituency"
  | "state_constituency"
  | "lga"
  | "ward"
  | "polling_unit";

export interface Tab {
  id: string;
  name: string;
  type: string;
  type_label: string;
  seat_label: string;
  is_current: boolean;
  /** Archived: hidden from the pickers unless "Show archived elections" is on. */
  archived?: boolean;
  /** A test election (synthetic data): labelled TEST; never opened unless asked for. */
  is_test?: boolean;
}

export interface ResultsDay {
  id: string | null;
  label: string;
  date: string;
  is_current: boolean;
  elections: Tab[];
  /** A test day: never the picker's default. */
  is_test?: boolean;
}

export interface Figures {
  polling_units: number;
  /** A current result is in (awaiting check, flagged or approved; not rejected). */
  reported: number;
  /** Approved (Checked): the only results whose votes count in the totals. */
  approved: number;
  /** In but not approved yet (awaiting check or flagged): not in the votes. */
  waiting: number;
  /** Sent but set aside by a reviewer: not reported and not in the votes. */
  rejected: number;
  flagged: number;
  act_now: number;
  totals: Record<string, number>;
}

export interface AreaRef {
  level: Level;
  id: string | null;
  name: string;
}

export interface ChildArea {
  level: Level;
  id: string;
  code: string;
  name: string;
  figures: Figures;
  below: number | null;
  states: number | null;
  state_name: string | null;
  partial: boolean;
  status: string | null;
  result_id: string | null;
  version_number: number | null;
  /** Polling units only: the approved result is on the live site. */
  published?: boolean | null;
}

export interface MutedArea {
  level: Level;
  id: string;
  name: string;
  reason: string;
  state_name: string | null;
}

export interface ResultsArea {
  election: Tab;
  election_date: string;
  areas_set_up: number;
  path: { level: Level; label: string }[];
  level: Level;
  child_level: Level;
  crumbs: AreaRef[];
  area: Figures;
  parties: { code: string; name: string }[];
  children: ChildArea[];
  left_out: MutedArea[];
  not_contested: MutedArea[];
  latest_result_at: string | null;
  home: AreaRef[] | null;
  moved_home: boolean;
}

// --- Where you are (kept in the URL) --------------------------------------------------------------

/** "zone:<id>" for each step below Nigeria, as the API's ?within= takes them. */
export function withinOf(crumbs: AreaRef[]): string[] {
  return crumbs.filter((c) => c.level !== "nigeria" && c.id).map((c) => `${c.level}:${c.id}`);
}

export function resultsPath(election: string, within: string[]): string {
  const q = new URLSearchParams();
  for (const w of within) q.append("within", w);
  const s = q.toString();
  return `/elections/${election}/results${s ? `?${s}` : ""}`;
}

export function resultsHref(election: string | null, within: string[] = []): string {
  const q = new URLSearchParams();
  if (election) q.set("election", election);
  for (const w of within) q.append("within", w);
  const s = q.toString();
  return `/room/results${s ? `?${s}` : ""}`;
}

/** The day holding this election, else the current day, else the first. */
export function pickDay(days: ResultsDay[], electionId: string | null): ResultsDay | null {
  // A test day opens only when one of its elections is asked for: the room
  // never falls back to a test election.
  const real = days.filter((d) => !d.is_test);
  return (
    (electionId ? days.find((d) => d.elections.some((e) => e.id === electionId)) : undefined) ??
    real.find((d) => d.is_current) ??
    real.find((d) => d.elections.some((e) => e.is_current)) ??
    real[0] ??
    null
  );
}

/** The picker's list: every election, archived ones marked (it hides them itself). */
export const DAYS_WITH_ARCHIVED = "/results/days?archived=true";

/** The days as the picker shows them: archived elections left out unless shown; empty days dropped. */
export function visibleDays(days: ResultsDay[], showArchived: boolean): ResultsDay[] {
  if (showArchived) return days;
  return days
    .map((d) => ({ ...d, elections: d.elections.filter((e) => !e.archived) }))
    .filter((d) => d.elections.length > 0);
}

/** The asked-for election is archived: the picker shows archived elections so a direct link still opens it. */
export function isArchivedElection(days: ResultsDay[], electionId: string | null): boolean {
  return Boolean(electionId) && days.some((d) => d.elections.some((e) => e.id === electionId && e.archived));
}

/** The day dropdown's line: "… (archived)" when every election in it is archived. */
export function dayOptionLabel(d: ResultsDay): string {
  const label = d.is_test && !d.label.toUpperCase().startsWith("TEST") ? `TEST ${d.label}` : d.label;
  const test = d.is_test ? `${label} (test, not real)` : label;
  return d.elections.length > 0 && d.elections.every((e) => e.archived) ? `${test} (archived)` : test;
}

export function pickElection(day: ResultsDay | null, electionId: string | null): Tab | null {
  if (!day) return null;
  const asked = day.elections.find((e) => e.id === electionId);
  if (asked) return asked;
  // A test day was chosen in the dropdown: its first election (the day itself says TEST).
  if (day.is_test) return day.elections[0] ?? null;
  const real = day.elections.filter((e) => !e.is_test);
  return real.find((e) => e.is_current) ?? real[0] ?? null;
}

// --- Status of an area (always with a text label) --------------------------------------------------

export type AreaStatusKey = "none" | "all_in" | "behind" | "reporting";

export interface AreaStatus {
  key: AreaStatusKey;
  label: string;
  tone: "ok" | "warning" | "none";
}

export function share(f: Pick<Figures, "reported" | "polling_units">): number {
  return f.polling_units > 0 ? f.reported / f.polling_units : 0;
}

/**
 * "No results yet" (nothing reported), "All in" (every polling unit), "Falling
 * behind" (its reporting share is under half the share of the area in view),
 * otherwise "Reporting".
 */
export function areaStatus(f: Pick<Figures, "reported" | "polling_units">, parentShare: number): AreaStatus {
  if (f.reported <= 0) return { key: "none", label: "No results yet", tone: "none" };
  if (f.polling_units > 0 && f.reported >= f.polling_units) return { key: "all_in", label: "All in", tone: "ok" };
  if (share(f) < parentShare / 2) return { key: "behind", label: "Falling behind", tone: "warning" };
  return { key: "reporting", label: "Reporting", tone: "ok" };
}

export type Order = "attention" | "az";

/**
 * "Needs attention first": open act-now escalations first (most first), then
 * Falling behind, then the lowest reporting share; "A–Z" by name.
 */
export function sortAreas<T extends { name: string; figures: Figures }>(rows: T[], order: Order, parentShare: number): T[] {
  const byName = (a: T, b: T) => a.name.localeCompare(b.name);
  if (order === "az") return [...rows].sort(byName);
  return [...rows].sort((a, b) => {
    const esc = Math.sign(b.figures.act_now) - Math.sign(a.figures.act_now) || b.figures.act_now - a.figures.act_now;
    if (esc) return esc;
    const behind = (r: T) => (areaStatus(r.figures, parentShare).key === "behind" ? 0 : 1);
    return behind(a) - behind(b) || share(a.figures) - share(b.figures) || byName(a, b);
  });
}

// --- Words --------------------------------------------------------------------------------------

const NOUN: Record<Level, [string, string]> = {
  nigeria: ["country", "country"],
  zone: ["geopolitical zone", "geopolitical zones"],
  state: ["state", "states"],
  senatorial_district: ["senatorial district", "senatorial districts"],
  federal_constituency: ["seat", "seats"],
  state_constituency: ["seat", "seats"],
  lga: ["LGA", "LGAs"],
  ward: ["ward", "wards"],
  polling_unit: ["polling unit", "polling units"],
};

export function count(n: number, level: Level): string {
  const [one, many] = NOUN[level];
  return `${n.toLocaleString("en-US")} ${n === 1 ? one : many}`;
}

export function percent(part: number, whole: number): string {
  if (whole <= 0) return "0.0%";
  return `${((part / whole) * 100).toFixed(1)}%`;
}

/** A constituency reads "<name> constituency" in the path bar and title. */
export function placeName(level: Level, name: string, show: (s: string) => string): string {
  const shown = show(name);
  return level === "federal_constituency" || level === "state_constituency" ? `${shown} constituency` : shown;
}

/** A card's sub-line: "13 senatorial districts · 6 states", "3 seats · 5,000 polling units". */
export function cardLine(c: ChildArea, path: Level[]): string {
  const next = path[path.indexOf(c.level) + 1];
  const pus = count(c.figures.polling_units, "polling_unit");
  if (!next || next === "polling_unit" || c.below === null) return pus;
  const below = count(c.below, next);
  if (c.level === "zone" && next !== "state" && c.states !== null) return `${below} · ${count(c.states, "state")}`;
  return `${below} · ${pus}`;
}

/**
 * The line under the title. A zone: "18 senatorial districts · 7 states ·
 * 25,668 polling units"; any other area names what it holds:
 * "Senate · 9 LGAs · 3,104 polling units".
 */
export function subtitle(v: ResultsArea, when: string): string {
  const pus = count(v.area.polling_units, "polling_unit");
  if (v.level === "zone") {
    const parts = [count(v.children.length, v.child_level)];
    if (v.child_level !== "state") parts.push(count(new Set(v.children.map((c) => c.state_name)).size, "state"));
    return [...parts, pus].join(" · ");
  }
  if (v.level !== "nigeria") {
    if (v.child_level === "polling_unit") return [v.election.type_label, pus].join(" · ");
    return [v.election.type_label, count(v.children.length, v.child_level), pus].join(" · ");
  }
  const zones = v.child_level === "zone" ? v.children.length : 0;
  const states = v.children.reduce((n, c) => n + (c.level === "zone" ? (c.states ?? 0) : 1), 0);
  switch (v.election.type) {
    case "senate":
      return `${count(v.areas_set_up, "senatorial_district")} in ${count(zones, "zone")}. Open a zone to see its districts.`;
    case "house_of_reps":
      return `${v.areas_set_up.toLocaleString("en-US")} federal constituencies in ${count(zones, "zone")}. Open a zone to see its states.`;
    case "governorship":
      return `${count(v.children.length + v.left_out.length, "state")} vote for a governor on ${when}. ${pus}.`;
    case "state_assembly":
      return `${v.areas_set_up.toLocaleString("en-US")} state constituencies in ${count(v.children.length, "state")}. Open a state to see its constituencies.`;
    default:
      return zones
        ? `${count(states, "state")} (with the FCT) in ${count(zones, "zone")}. ${pus}. Open a zone to see its states.`
        : `${count(v.children.length, v.child_level)}. ${pus}.`;
  }
}

/** Child areas grouped under state headings when they span several states (districts in a zone). */
export function groupByState<T extends { state_name: string | null }>(rows: T[]): { state: string | null; rows: T[] }[] {
  const states = new Set(rows.map((r) => r.state_name));
  if (states.size <= 1 || states.has(null)) return [{ state: null, rows }];
  const groups = new Map<string, T[]>();
  for (const r of rows) groups.set(r.state_name as string, [...(groups.get(r.state_name as string) ?? []), r]);
  return [...groups.entries()].sort(([a], [b]) => a.localeCompare(b)).map(([state, rs]) => ({ state, rows: rs }));
}

/** "Sat 6 Feb" from "2027-02-06". */
export function shortDate(iso: string): string {
  const d = new Date(`${iso}T12:00:00Z`);
  const day = d.toLocaleDateString("en-GB", { weekday: "short", timeZone: "UTC" });
  const month = d.toLocaleDateString("en-GB", { month: "short", timeZone: "UTC" });
  return `${day} ${d.getUTCDate()} ${month}`;
}

/** "14:05" in Lagos. */
export function lagosTime(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Africa/Lagos" });
}

/** Table rows sum to this; "N LGAs" with the totals. */
export function totalRow(rows: ChildArea[]): Figures {
  const t: Figures = { polling_units: 0, reported: 0, approved: 0, waiting: 0, rejected: 0, flagged: 0, act_now: 0, totals: {} };
  for (const r of rows) {
    t.polling_units += r.figures.polling_units;
    t.reported += r.figures.reported;
    t.approved += r.figures.approved ?? 0;
    t.waiting += r.figures.waiting ?? 0;
    t.rejected += r.figures.rejected;
    t.flagged += r.figures.flagged;
    t.act_now += r.figures.act_now;
    for (const [k, v] of Object.entries(r.figures.totals)) t.totals[k] = (t.totals[k] ?? 0) + v;
  }
  return t;
}

// --- Approval and publishing ------------------------------------------------------------------------

/** "Waiting for approval: 12 units". */
export function waitingLine(f: Pick<Figures, "waiting">): string {
  const n = f.waiting ?? 0;
  return `Waiting for approval: ${n.toLocaleString("en-US")} ${n === 1 ? "unit" : "units"}`;
}

/** "Covering 40 of 120 polling units (approved results only)". */
export function coveringLine(f: Pick<Figures, "approved" | "polling_units">): string {
  return `Covering ${(f.approved ?? 0).toLocaleString("en-US")} of ${f.polling_units.toLocaleString("en-US")} polling units (approved results only)`;
}

/** The review queue's address for the waiting results in the area in view (LGA or ward; else the whole election). */
export function waitingQueueHref(election: string, crumbs: AreaRef[]): string {
  const q = new URLSearchParams({ election });
  const last = crumbs[crumbs.length - 1];
  const lga = crumbs.find((c) => c.level === "lga");
  if (last?.level === "ward" && last.id) q.set("ward", last.id);
  else if (lga?.id) q.set("lga", lga.id);
  return `/room/flags?${q.toString()}`;
}

/** The area "Publish all approved here" acts on: the ward or LGA in view, else none. */
export function publishArea(v: Pick<ResultsArea, "crumbs">): { level: "ward" | "lga"; id: string; name: string } | null {
  const last = v.crumbs[v.crumbs.length - 1];
  if (!last?.id) return null;
  if (last.level === "ward" || last.level === "lga") return { level: last.level, id: last.id, name: last.name };
  return null;
}

// --- The same area in another election (spec 8.22) -------------------------------------------------

/** GET /elections/{id}/locate: where an area is in another election. */
export interface Located {
  election_id: string;
  level: Level;
  level_label: string;
  id: string | null;
  code: string;
  name: string;
  /** The asked-for area is in that election; otherwise this is the nearest level above it that is. */
  same: boolean;
  within: string[];
  pu_code: string | null;
}

export function locatePath(election: string, level: string, area: string): string {
  return `/elections/${election}/locate?${new URLSearchParams({ level, area }).toString()}`;
}

/** Where to open it: the polling-unit page when the unit is there, else Results at that area. */
export function locatedHref(l: Located): string {
  if (l.pu_code) return `/room/pu?${new URLSearchParams({ code: l.pu_code, election: l.election_id }).toString()}`;
  return resultsHref(l.election_id, l.within);
}

/** The deepest area in view on Results, as the locate API takes it; null at the top. */
export function areaInView(crumbs: AreaRef[]): { level: Level; id: string } | null {
  const last = crumbs[crumbs.length - 1];
  return last && last.level !== "nigeria" && last.id ? { level: last.level, id: last.id } : null;
}

/** Results for an area named by level and id (the screen finds its path): "/room/results?election=…&area=lga:…". */
export function areaResultsHref(election: string | null, level: string, id: string): string {
  const q = new URLSearchParams();
  if (election) q.set("election", election);
  q.set("area", `${level}:${id}`);
  return `/room/results?${q.toString()}`;
}

/** "Mikang LGA is not in Senate 2027: showing Plateau North." */
export function notInElectionLine(from: string, l: Located, electionName: string): string {
  return `${from} is not in ${electionName}: showing ${l.level === "nigeria" ? "the whole election" : `${l.name} (${l.level_label.toLowerCase()})`}.`;
}
