/**
 * The public live results site (spec 8.20): links, host routing and
 * formatting. Pure functions only, no "@/" imports: the Node test runner
 * loads this file directly.
 *
 * Addresses. On the live host (LIVE_HOSTS) the site sits at the root:
 *   /                                         the default election, or "Not published yet"
 *   /2027-01-16/presidential                  the election, whole country
 *   /2027-01-16/presidential/state/31         an area (also lga/, ward/, zone/, ...)
 *   /2027-01-16/presidential/pu/31-12-02-006  a polling unit
 * On the room's own host the same pages sit under /live.
 */

export const LIVE_PREFIX = "/live";
export const LIVE_API = "/api/v1/live";

export type LiveStatus = "match" | "differs" | "waiting" | "inec_only" | "not_in";
export const STATUSES: LiveStatus[] = ["match", "differs", "waiting", "inec_only", "not_in"];

export const STATUS_TEXT: Record<LiveStatus, { label: string; short: string; explain: string }> = {
  match: { label: "Match", short: "Match", explain: "Same figures on both sheets" },
  differs: { label: "Differs", short: "Differs", explain: "At least one figure differs" },
  waiting: { label: "Waiting for INEC", short: "Waiting", explain: "Party agents only, so far" },
  inec_only: { label: "INEC only", short: "INEC only", explain: "No checked agent figure yet" },
  not_in: { label: "Not in yet", short: "Not in yet", explain: "Neither side yet" },
};

export type Counts = Record<LiveStatus, number>;

export type VersusRow = { code: string; label: string; inec: number; agent: number; difference: number };

export type Crumb = { name: string; rest: string };

export type AreaChild = {
  name: string;
  rest: string;
  units: number;
  counts: Counts;
  inec_in: number;
  agents_in: number;
  partial: boolean;
};

export type WardUnit = {
  code: string;
  name: string;
  status: LiveStatus;
  inec_valid: number | null;
  agent_valid: number | null;
};

type AreaBase = {
  level: string;
  level_name: string;
  name: string;
  rest: string;
  partial: boolean;
  crumbs: Crumb[];
  units: number;
  counts: Counts;
  inec_in: number;
  agents_in: number;
  versus: { units: number; parties: VersusRow[]; total: Omit<VersusRow, "code" | "label"> };
};

export type AreaPage = AreaBase & {
  kind: "area";
  child_level: string;
  child_title: string;
  child_noun: [string, string];
  children: AreaChild[];
  /** One child only (an election in one state): open on it. */
  skip_to?: string;
};

export type WardPage = AreaBase & { kind: "ward"; polling_units: WardUnit[] };

export type UnitLine = {
  kind: "field" | "party" | "total";
  key: string;
  label: string;
  inec: number | null;
  agent: number | null;
  difference: number | null;
  differs: boolean;
};

export type UnitPage = WardUnit & {
  kind: "unit";
  lines: UnitLine[];
  differs_on: string[];
  agent_checked_at: string | null;
  inec_read_at: string | null;
  irev_url: string | null;
  crumbs: Crumb[];
};

export type Tab = { link: string; type: string; label: string; long_label: string; name: string; published: boolean };

export type LiveDay = { name: string; label: string; date: string; is_current: boolean; elections: Tab[] };

export type LiveIndex = { days: LiveDay[]; default: string | null };

/** Another election day with something published: where the band's "Also:" link goes. */
export type OtherDay = { name: string; date: string; link: string };

export type LiveEnvelope = {
  built_at: string | null;
  election: Tab & { day: { name: string; label: string; date: string }; tabs: Tab[]; also?: OtherDay[] };
  page: AreaPage | WardPage | UnitPage;
};

/** Where a browser path points on the site. */
export type LiveTarget = {
  /** "" on the live host, "/live" on the room's host. */
  base: string;
  /** "2027-01-16/presidential", or null for the site's front page. */
  link: string | null;
  /** "nigeria", "state/31", "pu/31-12-02-006", ... */
  rest: string;
};

const DAY_RE = /^\d{4}-\d{2}-\d{2}$/;
const TYPE_RE = /^[a-z-]{3,24}$/;
const SEGMENT_RE = /^[A-Za-z0-9-]{1,80}$/;

/** Read a browser path. null: not a page of the site. */
export function parseLivePath(pathname: string): LiveTarget | null {
  let path = pathname.replace(/\/+$/, "") || "/";
  let base = "";
  if (path === LIVE_PREFIX || path.startsWith(`${LIVE_PREFIX}/`)) {
    base = LIVE_PREFIX;
    path = path.slice(LIVE_PREFIX.length) || "/";
  }
  if (path === "/") return { base, link: null, rest: "nigeria" };
  const parts = path.slice(1).split("/");
  if (parts.length < 2 || !DAY_RE.test(parts[0]) || !TYPE_RE.test(parts[1])) return null;
  const tail = parts.slice(2);
  if (tail.length !== 0 && tail.length !== 2 && tail.length !== 4) return null;
  if (!tail.every((p) => SEGMENT_RE.test(p))) return null;
  return { base, link: `${parts[0]}/${parts[1]}`, rest: tail.length ? tail.join("/") : "nigeria" };
}

/** The browser address of a page. */
export function livePageHref(base: string, link: string, rest = "nigeria"): string {
  return rest === "nigeria" ? `${base}/${link}` : `${base}/${link}/${rest}`;
}

/** The API address of a page's data. */
export function livePageApi(link: string, rest = "nigeria"): string {
  return rest === "nigeria" ? `${LIVE_API}/pages/${link}` : `${LIVE_API}/pages/${link}/${rest}`;
}

export type HostDecision = { action: "next" } | { action: "rewrite"; to: string } | { action: "not_found" };

/** The hosts that serve only the live site, from LIVE_HOSTS ("live.voteneering.ng, ..."). */
export function liveHosts(value: string | undefined): Set<string> {
  return new Set(
    (value ?? "")
      .split(",")
      .map((h) => h.trim().toLowerCase())
      .filter(Boolean),
  );
}

const ASSET_RE = /^\/(?:_next\/|favicon\.ico$|icon\.svg$|apple-icon\.png$|robots\.txt$)/;

/**
 * What the live host does with a request: its pages are rewritten to /live,
 * its data and the app's static files pass, everything else (the room, the
 * agent app, every other API route) is not there.
 */
export function routeLiveHost(pathname: string): HostDecision {
  if (ASSET_RE.test(pathname)) return { action: "next" };
  if (pathname === LIVE_API || pathname.startsWith(`${LIVE_API}/`)) return { action: "next" };
  const target = parseLivePath(pathname);
  if (target === null || target.base !== "") return { action: "not_found" };
  return { action: "rewrite", to: LIVE_PREFIX + (pathname === "/" ? "" : pathname.replace(/\/+$/, "")) };
}

/** Hostname without the port, lower case. */
export function hostName(host: string | null): string {
  return (host ?? "").split(":")[0].trim().toLowerCase();
}

// --- Formatting -------------------------------------------------------------

const numberFormatter = new Intl.NumberFormat("en-NG");
export const MINUS = "−";
export const DASH = "—";

export function count(n: number | null | undefined): string {
  return n == null || !Number.isFinite(n) ? DASH : numberFormatter.format(n);
}

/** "+722", "−475" (a real minus sign), "0". */
export function signed(n: number): string {
  if (n > 0) return `+${numberFormatter.format(n)}`;
  if (n < 0) return `${MINUS}${numberFormatter.format(-n)}`;
  return "0";
}

/** Whole per cent, floored so 99.6% never shows as 100%. */
export function percent(part: number, whole: number): string {
  if (whole <= 0) return "0%";
  return `${Math.floor((part * 100) / whole)}%`;
}

/** Bar width as a CSS percentage, at most 100. */
export function share(part: number, whole: number): string {
  if (whole <= 0 || part <= 0) return "0%";
  return `${Math.min(100, (part * 100) / whole).toFixed(1)}%`;
}

const watTime = new Intl.DateTimeFormat("en-GB", {
  timeZone: "Africa/Lagos",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});

/** "21:42" in Lagos time (the page adds "WAT"). */
export function watClock(iso: string | null | undefined): string | null {
  if (!iso) return null;
  const d = new Date(iso);
  return Number.isNaN(d.getTime()) ? null : watTime.format(d);
}

const longDate = new Intl.DateTimeFormat("en-GB", {
  timeZone: "UTC",
  weekday: "long",
  day: "numeric",
  month: "long",
  year: "numeric",
});

const shortDate = new Intl.DateTimeFormat("en-GB", { timeZone: "UTC", day: "numeric", month: "short" });

/** "Presidential & National Assembly · 16 Jan": the band's link to another election day. */
export function otherDayLabel(day: { name: string; date: string }): string {
  const d = new Date(`${day.date}T00:00:00Z`);
  return Number.isNaN(d.getTime()) ? day.name : `${day.name} · ${shortDate.format(d)}`;
}

/** "Saturday 16 January 2027" from "2027-01-16". */
export function dayDate(isoDate: string): string {
  const d = new Date(`${isoDate}T00:00:00Z`);
  return Number.isNaN(d.getTime()) ? isoDate : longDate.format(d).replace(",", "");
}

/** "PDP, accredited voters and total valid votes". */
export function listWords(labels: string[]): string {
  const words = labels.map((l, i) => (i === 0 || /^[A-Z]{2,}$/.test(l) ? l : l.charAt(0).toLowerCase() + l.slice(1)));
  if (words.length <= 1) return words.join("");
  return `${words.slice(0, -1).join(", ")} and ${words[words.length - 1]}`;
}

/** The orange banner's sentence on a unit's page. */
export function differsSentence(labels: string[]): string {
  const subject = listWords(labels);
  const first = subject.charAt(0).toUpperCase() + subject.slice(1);
  return `${first} ${labels.length === 1 ? "is" : "are"} not the same on the two sheets.`;
}

export type ChildSort = "differences" | "name";

/** Areas with most differences first (then A to Z), or A to Z. */
export function sortChildren(children: AreaChild[], by: ChildSort): AreaChild[] {
  const byName = (a: AreaChild, b: AreaChild) => a.name.localeCompare(b.name);
  return [...children].sort(by === "name" ? byName : (a, b) => b.counts.differs - a.counts.differs || byName(a, b));
}

export type UnitFilter = "all" | "differs" | "waiting";

export function filterUnits(units: WardUnit[], by: UnitFilter): WardUnit[] {
  return by === "all" ? units : units.filter((u) => u.status === by);
}

/** The numbers on a unit's card: "valid 412 · 435", "party agents 301", "INEC 276", or none. */
export function unitCardFigures(unit: WardUnit): { lead: string; inec: string | null; agent: string | null } | null {
  switch (unit.status) {
    case "match":
    case "differs":
      return { lead: "valid", inec: count(unit.inec_valid), agent: count(unit.agent_valid) };
    case "waiting":
      return { lead: "party agents", inec: null, agent: count(unit.agent_valid) };
    case "inec_only":
      return { lead: "INEC", inec: count(unit.inec_valid), agent: null };
    default:
      return null;
  }
}

/** The five counts add up to every unit in the area. */
export function countsAddUp(counts: Counts, units: number): boolean {
  return STATUSES.reduce((sum, s) => sum + counts[s], 0) === units;
}

/** The plain words for the room: is this election on the live site? */
export function livePublishLabel(published: boolean): string {
  return published ? "On the live site" : "Not on the live site";
}

/**
 * Where an election tab leads: the same area in the other election, else the
 * nearest area above it that the other election has, else its front page.
 * The first entry is tried first; the rest, in order, if it is not there.
 */
export function sameAreaRests(page: { kind?: string; rest?: string; code?: string; crumbs?: Crumb[] }): string[] {
  const out: string[] = [];
  const add = (r: string | undefined) => {
    if (r && !out.includes(r)) out.push(r);
  };
  add(page.kind === "unit" && page.code ? `pu/${page.code}` : page.rest);
  for (const c of [...(page.crumbs ?? [])].reverse()) add(c.rest);
  add("nigeria");
  return out;
}
