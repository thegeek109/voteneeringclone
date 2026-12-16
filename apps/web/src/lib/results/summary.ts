/**
 * The results summary (GET /api/v1/results/summary): types and the pure
 * helpers the Overview and Results screens use. Every figure is
 * agent-reported; each polling unit counts once; every total says how many
 * polling units it covers.
 */
import { formatCount, formatShare } from "../format/number.ts";
import { parseResultStatus, RESULT_STATUSES, STATUS_META, type ResultStatus } from "../domain/status.ts";

/** Roll-up levels: a senatorial district or federal constituency is a group of LGAs. */
export type GroupLevel = "senatorial_district" | "federal_constituency";
export const GROUP_LEVELS: readonly GroupLevel[] = ["senatorial_district", "federal_constituency"];

export type AreaLevel = "state" | GroupLevel | "lga" | "ward";

export interface Party {
  code: string;
  name: string;
}

export interface Coverage {
  /** Polling units in the area. */
  polling_units: number;
  /** Polling units that have sent a result. */
  reported: number;
  /** Polling units whose figures are in the totals. */
  counted: number;
}

export type StatusCounts = Record<ResultStatus, number>;

export interface AreaRow {
  level: "lga" | "ward";
  id: string;
  code: string;
  name: string;
  coverage: Coverage;
  statuses: StatusCounts;
  totals: Record<string, number>;
  /** Sum of the counted party figures (the headline). */
  total_valid_votes: number;
  /** Sum of each counted sheet's own line 7 ("total valid votes"). */
  sheet_valid_votes: number;
  /** Counted sheets whose line 7 differs from the sum of their party figures. */
  sheet_total_mismatches: number;
}

export interface PuRow {
  level: "pu";
  code: string;
  name: string;
  status: string;
  status_label: string;
  result_id: string | null;
  version_number: number | null;
  totals: Record<string, number>;
  total_valid_votes: number;
  sheet_valid_votes: number;
  /** 1 when this sheet's line 7 differs from its party figures. */
  sheet_total_mismatches: number;
}

export interface ResultsSummary {
  as_of: string;
  election: { id: string; name: string };
  area: { level: AreaLevel; id: string | null; code: string; name: string };
  parties: Party[];
  coverage: Coverage;
  statuses: StatusCounts;
  totals: Record<string, number>;
  /** Sum of the counted party figures: the headline total. */
  total_valid_votes: number;
  /** Sum of each counted sheet's own line 7. */
  sheet_valid_votes: number;
  /** Counted sheets whose line 7 differs from the sum of their party figures. */
  sheet_total_mismatches: number;
  children: Array<AreaRow | PuRow>;
}


/** What the Results screen shows: one election and one area. Also its URL. */
export interface Where {
  election?: string | null;
  senatorial_district?: string | null;
  federal_constituency?: string | null;
  lga?: string | null;
  ward?: string | null;
}

/** The area asked for: the narrowest one given wins (ward, then LGA, then a roll-up). */
export function areaOf(where: Where): { level: AreaLevel; id: string | null } {
  if (where.ward) return { level: "ward", id: where.ward };
  if (where.lga) return { level: "lga", id: where.lga };
  for (const g of GROUP_LEVELS) if (where[g]) return { level: g, id: where[g]! };
  return { level: "state", id: null };
}

/** The roll-up (district or constituency) the page came through, if any. */
export function groupOf(where: Where): { level: GroupLevel; id: string } | null {
  for (const g of GROUP_LEVELS) if (where[g]) return { level: g, id: where[g]! };
  return null;
}

function query(pairs: Array<[string, string | null | undefined]>): string {
  const q = pairs.filter((p): p is [string, string] => Boolean(p[1])).map(([k, v]) => `${k}=${encodeURIComponent(v)}`);
  return q.length ? `?${q.join("&")}` : "";
}

/** GET /results/summary for one election and the narrowest area only. */
export function summaryPath(where: Where): string {
  const area = areaOf(where);
  return `/results/summary${query([["election", where.election], [area.level === "state" ? "" : area.level, area.id]])}`;
}

/** The Results screen's URL. Keeps the election and the roll-up the page came through. */
export function resultsHref(where: Where): string {
  const group = groupOf(where);
  return `/room/results${query([
    ["election", where.election],
    [group?.level ?? "", group?.id],
    ["lga", where.lga],
    ["ward", where.lga ? where.ward : null],
  ])}`;
}

/** "From 12 of 60 polling units": what a total covers. */
export function coverageText(c: Coverage): string {
  return `From ${formatCount(c.counted)} of ${formatCount(c.polling_units)} polling units`;
}

/** "12 of 60": reporting progress. */
export function reportingText(c: Coverage): string {
  return `${formatCount(c.reported)} of ${formatCount(c.polling_units)}`;
}

/** Share of polling units that have reported, 0–100, for a progress bar. */
export function reportingPercent(c: Coverage): number {
  return c.polling_units > 0 ? Math.min(100, Math.round((c.reported / c.polling_units) * 100)) : 0;
}

/** Parties in the order the response gives (ballot order), each with its votes and share. */
export function partyRows(
  parties: Party[],
  totals: Record<string, number>,
  totalValid: number,
): Array<Party & { votes: number; share: string }> {
  return parties.map((p) => {
    const votes = totals[p.code] ?? 0;
    return { ...p, votes, share: formatShare(votes, totalValid) };
  });
}

/**
 * The client's party (CLIENT_PARTY, from /auth/me) and its lead over the
 * strongest other party; null when no party is set or it is not on the list.
 * The one rule, shared with the API (app/services/lead.py) and run on
 * packages/lead/vectors.json by both: a tie goes to the earlier party on the
 * ballot, and "All other parties" (OTHERS) is never the rival.
 */
export function ownLead(
  parties: Party[],
  totals: Record<string, number>,
  ownParty: string | null | undefined,
): { own: Party; rival: Party | null; lead: number } | null {
  if (!ownParty || ownParty === "OTHERS") return null;
  const own = parties.find((p) => p.code === ownParty);
  if (!own) return null;
  let rival: Party | null = null;
  for (const p of parties) {
    if (p.code === own.code || p.code === "OTHERS") continue;
    if (!rival || (totals[p.code] ?? 0) > (totals[rival.code] ?? 0)) rival = p;
  }
  return { own, rival, lead: (totals[own.code] ?? 0) - (rival ? totals[rival.code] ?? 0 : 0) };
}

/** A quiet note when some sheets' own total differs from their party figures, else null. */
export function mismatchNote(count: number | null | undefined): string | null {
  if (!count || count <= 0) return null;
  return count === 1
    ? "1 sheet where the form's total differs from the party figures"
    : `${formatCount(count)} sheets where the form's total differs from the party figures`;
}

/** "+1,204" or "−87". */
export function signed(n: number): string {
  return n > 0 ? `+${formatCount(n)}` : n < 0 ? `−${formatCount(-n)}` : "0";
}

export interface StatusCount {
  key: ResultStatus;
  label: string;
  count: number;
  badgeClassName: string;
}

/** Status counts in a fixed order, each with its text label. */
export function statusCounts(s: Partial<StatusCounts>): StatusCount[] {
  const order: ResultStatus[] = ["checked", "awaiting_check", "flagged", "rejected", "not_reported"];
  return order.map((key) => ({
    key,
    label: key === "not_reported" ? "Not reported yet" : STATUS_META[key].dashboardLabel,
    count: s[key] ?? 0,
    badgeClassName: STATUS_META[key].badgeClassName,
  }));
}

/** A polling unit's status on a dashboard table ("Checked" shows as "Confirmed"), with its badge colour. */
export function puStatus(row: PuRow): { label: string; badgeClassName: string } {
  const key = parseResultStatus(row.status);
  return {
    label: key ? STATUS_META[key].dashboardLabel : row.status_label || row.status,
    badgeClassName: key ? STATUS_META[key].badgeClassName : STATUS_META.not_reported.badgeClassName,
  };
}

/** True when the row's figures are in the totals (not "Not reported", not "Rejected"). */
export function puInTotals(row: PuRow): boolean {
  const key = parseResultStatus(row.status);
  return key !== null && STATUS_META[key].countsInTotals;
}

export interface Crumb {
  label: string;
  /** Null for the current page. */
  href: string | null;
}

type Named = { id: string; name: string };

/**
 * State › (district or constituency) › LGA › Ward, the last one current.
 * Names come from the caller (the summary does not name its parents).
 * Every link keeps the election.
 */
export function breadcrumb(
  stateName: string,
  parts: { election?: string | null; group?: (Named & { level: GroupLevel }) | null; lga?: Named | null; ward?: Named | null },
): Crumb[] {
  const e = parts.election ?? null;
  const crumbs: Crumb[] = [{ label: stateName, href: resultsHref({ election: e }) }];
  const g = parts.group ?? null;
  if (g) crumbs.push({ label: g.name, href: resultsHref({ election: e, [g.level]: g.id }) });
  if (parts.lga) {
    crumbs.push({ label: parts.lga.name, href: resultsHref({ election: e, ...(g ? { [g.level]: g.id } : {}), lga: parts.lga.id }) });
  }
  if (parts.lga && parts.ward) crumbs.push({ label: parts.ward.name, href: null });
  crumbs[crumbs.length - 1] = { ...crumbs[crumbs.length - 1], href: null };
  return crumbs;
}

/** Where a child row leads (an LGA to its wards, a ward to its polling units), keeping the election and roll-up. */
export function childHref(row: AreaRow, here: Where): string {
  return row.level === "lga"
    ? resultsHref({ ...here, lga: row.id, ward: null })
    : resultsHref({ ...here, ward: row.id });
}

export const LEVEL_LABEL: Record<AreaLevel, string> = {
  state: "State",
  senatorial_district: "Senatorial district",
  federal_constituency: "Federal constituency",
  lga: "LGA",
  ward: "Ward",
};

export const CHILD_LABEL: Record<AreaLevel, string> = {
  state: "local government",
  senatorial_district: "local government",
  federal_constituency: "local government",
  lga: "ward",
  ward: "polling unit",
};

/** A senatorial district or federal constituency (GET /senatorial-districts, /federal-constituencies). */
export interface Grouping {
  id: string;
  code: string;
  name: string;
}

export const GROUP_PATH: Record<GroupLevel, string> = {
  senatorial_district: "/senatorial-districts",
  federal_constituency: "/federal-constituencies",
};

/** The area selector's value for an area: "state", "lga:<id>", "senatorial_district:<id>" ... */
export function areaKey(where: Where): string {
  const a = areaOf({ ...where, ward: null });
  return a.level === "state" ? "state" : `${a.level}:${a.id}`;
}

/** Where the area selector leads: that area, for the same election. */
export function areaKeyHref(key: string, election: string | null | undefined): string {
  const i = key.indexOf(":");
  if (i < 0) return resultsHref({ election });
  const level = key.slice(0, i);
  const id = key.slice(i + 1);
  if (level === "lga") return resultsHref({ election, lga: id });
  if ((GROUP_LEVELS as readonly string[]).includes(level)) return resultsHref({ election, [level]: id });
  return resultsHref({ election });
}

export { RESULT_STATUSES };
