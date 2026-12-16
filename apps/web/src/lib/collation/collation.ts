/**
 * Ward and local government results: the coalition agents' collation sheets
 * (EC8B / EC8C totals) beside the sum of the polling units' agent results.
 * Pure helpers for the two room pages (/room/ward-results, /room/lga-results)
 * and the Agents screen's coalition lists, tested in tests/collation.test.mts.
 *
 * Every figure is agent-reported, never official. A difference from the
 * polling units is a flag for a person; it never changes a figure.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type CollationLevel = "ward" | "lga";

export interface FigureLine {
  /** Party code, or "valid" for total valid votes. */
  key: string;
  label: string;
  /** The coalition agent's figure; null while nothing is sent. */
  reported: number | null;
  /** The sum of the polling units' approved results beneath it (each once). */
  pu_sum: number;
  differs: boolean;
}

export interface Finding {
  code: string;
  kind: string;
  fields: string[];
  message: string;
}

export interface CollationRow {
  level: CollationLevel;
  code: string;
  name: string;
  lga_name: string;
  polling_units: number;
  pu_reported: number;
  /** not_reported | awaiting_check | flagged | checked | rejected */
  status: string;
  status_label: string;
  result_id: string | null;
  version_number: number | null;
  received_at: string | null;
  findings: Finding[];
  photo_id: string | null;
  photo_state: string | null;
  agent_name: string | null;
  agent_phone: string | null;
  sent_by: string | null;
  lines: FigureLine[];
  /** not_reported | matches | differs | partial */
  comparison: string;
  comparison_label: string;
}

export interface CollationTotals {
  areas: number;
  with_agent: number;
  reported: number;
  flagged: number;
  differs: number;
  polling_units: number;
  pu_reported: number;
}

/** GET /api/v1/collation-results */
export interface CollationPage {
  election_id: string;
  level: CollationLevel;
  form: string;
  figures_source: string;
  notice: string;
  states: { code: string; name: string }[];
  state_code: string | null;
  lgas: { code: string; name: string }[];
  lga_code: string | null;
  parties: { code: string; name: string }[];
  rows: CollationRow[];
  totals: CollationTotals;
}

export const PAGE_PATH: Record<CollationLevel, string> = {
  ward: "/room/ward-results",
  lga: "/room/lga-results",
};

export const PAGE_TITLE: Record<CollationLevel, string> = {
  ward: "Ward results",
  lga: "Local government results",
};

export const FORM: Record<CollationLevel, string> = { ward: "EC8B", lga: "EC8C" };

export const NOUN: Record<CollationLevel, [string, string]> = {
  ward: ["ward", "wards"],
  lga: ["local government", "local governments"],
};

/**
 * An election whose results path has no such level (State House of Assembly
 * has no LGA level): no sheet of this kind exists for it. Said in words on the
 * page; the API is not asked.
 */
export function noLevelNote(level: CollationLevel, electionType: string | null | undefined, label: string): string | null {
  if (level === "lga" && electionType === "state_assembly") {
    return `${label} has no local government level, so there are no local government collation sheets (EC8C) for it. Choose another election.`;
  }
  return null;
}

/** The API path for a page. */
export function collationPath(level: CollationLevel, election: string, state?: string | null, lga?: string | null): string {
  const q = new URLSearchParams({ election, level });
  if (state) q.set("state", state);
  if (lga && level === "ward") q.set("lga", lga);
  return `/collation-results?${q.toString()}`;
}

/** The page's address: the election, state and (ward page) LGA stay in the URL. */
export function collationHref(level: CollationLevel, election: string, state?: string | null, lga?: string | null): string {
  const q = new URLSearchParams({ election });
  if (state) q.set("state", state);
  if (lga && level === "ward") q.set("lga", lga);
  return `${PAGE_PATH[level]}?${q.toString()}`;
}

export type Tone = "ok" | "flag" | "wait" | "none" | "danger";

/** A sheet's status chip: the status's tone (always shown with its words). */
export function statusTone(status: string): Tone {
  if (status === "flagged") return "flag";
  if (status === "awaiting_check") return "wait";
  if (status === "checked") return "ok";
  if (status === "rejected") return "danger";
  return "none";
}

/** The comparison with the polling units' sum: differs is amber (a flag), never alert red. */
export function comparisonTone(comparison: string): Tone {
  if (comparison === "differs") return "flag";
  if (comparison === "matches") return "ok";
  if (comparison === "partial") return "wait";
  return "none";
}

export type Show = "all" | "sent" | "not_sent" | "differs" | "flagged";

export const SHOW_OPTIONS: Array<{ id: Show; label: string }> = [
  { id: "all", label: "All" },
  { id: "differs", label: "Differs from polling units" },
  { id: "flagged", label: "Flagged" },
  { id: "sent", label: "Sent" },
  { id: "not_sent", label: "Not sent" },
];

export function matches(row: Pick<CollationRow, "status" | "comparison">, show: Show): boolean {
  switch (show) {
    case "sent":
      return row.status !== "not_reported";
    case "not_sent":
      return row.status === "not_reported";
    case "differs":
      return row.comparison === "differs";
    case "flagged":
      return row.status === "flagged";
    default:
      return true;
  }
}

export function showCounts(rows: Pick<CollationRow, "status" | "comparison">[]): Record<Show, number> {
  const out = { all: 0, sent: 0, not_sent: 0, differs: 0, flagged: 0 } as Record<Show, number>;
  for (const r of rows) for (const s of SHOW_OPTIONS) if (matches(r, s.id)) out[s.id] += 1;
  return out;
}

/** Sort: differences first, then flagged, then sent, then the rest; by name within. */
export function attentionOrder(rows: CollationRow[]): CollationRow[] {
  const rank = (r: CollationRow) =>
    r.comparison === "differs" ? 0 : r.status === "flagged" ? 1 : r.status !== "not_reported" ? 2 : 3;
  return [...rows].sort((a, b) => rank(a) - rank(b) || a.lga_name.localeCompare(b.lga_name) || a.name.localeCompare(b.name));
}

/** "−3" / "+12" / "0": the sheet minus the polling units' sum, with a real minus sign. */
export function gap(line: Pick<FigureLine, "reported" | "pu_sum">): string | null {
  if (line.reported === null) return null;
  const d = line.reported - line.pu_sum;
  if (d === 0) return "0";
  return d > 0 ? `+${d.toLocaleString("en-NG")}` : `−${Math.abs(d).toLocaleString("en-NG")}`;
}

/** "2 of 3 polling units have an approved result": what the sums cover (spec 8.21). */
export function coverageLine(row: Pick<CollationRow, "pu_reported" | "polling_units">): string {
  const n = row.polling_units;
  return `${row.pu_reported.toLocaleString("en-NG")} of ${n.toLocaleString("en-NG")} polling unit${n === 1 ? "" : "s"} have an approved result`;
}

/** The tiles above the list, each with its words. */
export function tiles(level: CollationLevel, t: CollationTotals): { label: string; value: number; note: string; tone: Tone }[] {
  const [one, many] = NOUN[level];
  return [
    { label: `${cap(many)} with a sheet`, value: t.reported, note: `of ${t.areas.toLocaleString("en-NG")} ${t.areas === 1 ? one : many}`, tone: "none" },
    { label: "Coalition agents", value: t.with_agent, note: `${t.areas - t.with_agent} ${many} without one`, tone: "none" },
    { label: "Differ from polling units", value: t.differs, note: "a figure is not the polling units' sum", tone: t.differs > 0 ? "flag" : "none" },
    { label: "Flagged sheets", value: t.flagged, note: "waiting for a person to check", tone: t.flagged > 0 ? "flag" : "none" },
  ];
}

/** "Sums cover 1,240 of 4,989 polling units." */
export function sumsLine(t: Pick<CollationTotals, "pu_reported" | "polling_units">): string {
  return `The polling-unit sums cover ${t.pu_reported.toLocaleString("en-NG")} of ${t.polling_units.toLocaleString("en-NG")} polling units (approved results only, each counted once).`;
}

function cap(s: string): string {
  return s.charAt(0).toUpperCase() + s.slice(1);
}

// --- The Agents screen's coalition lists ---------------------------------------------------------

export type AgentType = "polling_unit" | "ward" | "lga";

export const AGENT_TYPES: Array<{ id: AgentType; label: string }> = [
  { id: "polling_unit", label: "Polling unit" },
  { id: "ward", label: "Ward coalition" },
  { id: "lga", label: "Local government coalition" },
];

/** The type in the Agents screen's URL (?type=); anything else is the polling-unit view. */
export function parseAgentType(raw: string | null): AgentType {
  return raw === "ward" || raw === "lga" ? raw : "polling_unit";
}

export interface CoalitionAgent {
  agent_id: string;
  name: string;
  phone: string | null;
  level: CollationLevel;
  area_code: string;
  area_name: string;
  lga_name: string;
  state_name: string;
  pin_issued: boolean;
  signed_in: boolean;
  sent: number;
  elections: number;
  /** no_pin | not_signed_in | signed_in | some_sent | all_sent */
  status: string;
  status_label: string;
}

export interface CoalitionAgents {
  level: CollationLevel;
  election_day_id: string;
  total: number;
  page: number;
  page_size: number;
  counts: { agents: number; pin_issued: number; signed_in: number; all_sent: number; none_sent: number };
  items: CoalitionAgent[];
}

export function coalitionAgentsPath(level: CollationLevel, day: string | null, q = "", page = 1): string {
  const s = new URLSearchParams({ level });
  if (day) s.set("day", day);
  if (q.trim()) s.set("q", q.trim());
  if (page > 1) s.set("page", String(page));
  return `/coalition-agents?${s.toString()}`;
}

export function agentTone(status: string): Tone {
  if (status === "all_sent") return "ok";
  if (status === "some_sent" || status === "signed_in") return "wait";
  if (status === "no_pin") return "flag";
  return "none";
}

/** A ward code is "31-12-02", an LGA code "31-12" (text, leading zeros kept). */
export function areaCodeProblem(level: CollationLevel, raw: string): string | null {
  const code = raw.trim();
  const ok = level === "ward" ? /^0?\d{2}-\d{2}-\d{2}$/.test(code) : /^0?\d{2}-\d{2}$/.test(code);
  if (ok) return null;
  return level === "ward" ? "Enter a ward code like 31-12-02." : "Enter a local government code like 31-12.";
}
