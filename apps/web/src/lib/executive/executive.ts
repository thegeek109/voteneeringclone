/**
 * The executive pages (spec 8.24): candidates and party leaders, read-only,
 * phone first. Pages under /room/executive; the API (GET /exec/*) checks the
 * executive's scope on every request and never returns an agent's name,
 * phone number or PIN.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

export const EXEC_HOME = "/room/executive";
export const EXEC_LEADERSHIP = "/room/executive/leadership";
/** Every executive page asks again this often (paused while the tab is hidden). */
export const POLL_MS = 10_000;
/** How long a new incident stays marked "New". */
export const NEW_FOR_MS = 60_000;
/** "Since you last looked": saved when the page is left, or after this long on screen. */
export const SNAPSHOT_AFTER_MS = 60_000;
export const FIGURES_NOTE =
  "Party-agent reported, approved by the situation room. Not official. Only INEC's declaration is final.";

// --- What the API returns --------------------------------------------------------------------------

export interface ExecRace {
  election_id: string;
  area_id: string;
  area_name: string;
  type_label: string;
  date: string;
  is_test: boolean;
}

export type Standing = "ahead" | "close" | "behind" | "none" | "unset";

export interface ExecLead {
  own: string;
  own_votes: number;
  rival: string | null;
  rival_votes: number;
  margin: number;
  standing: Standing;
  standing_label: string;
}

export interface ExecTrendPoint {
  at: string;
  margin: number;
  rival: string | null;
  our_votes: number;
  rival_votes: number;
  approved_units: number;
}

export interface ExecChild {
  id: string;
  area_name: string;
  our_votes: number;
  rival_votes: number;
  margin: number;
  approved: number;
  units: number;
  differs: number;
}

export interface ExecView {
  race: ExecRace;
  view_name: string;
  whole_race: boolean;
  our_party: string | null;
  parties: Array<{ code: string; party_name: string; votes: number }>;
  lead: ExecLead | null;
  others: number;
  units: number;
  approved: number;
  waiting: number;
  covering: string;
  inec_running: boolean;
  differs: number;
  change: number | null;
  change_since: string | null;
  trend: ExecTrendPoint[];
  trend_available: boolean;
  child_level: "lga" | "ward" | "polling_unit";
  child_title: string;
  children: ExecChild[];
}

export interface ExecDashboard {
  scope: string;
  note: string;
  leadership: boolean;
  updated_at: string;
  races: ExecRace[];
  view: ExecView | null;
}

export type Severity = "critical" | "serious" | "low";

export interface ExecIncident {
  id: string;
  ref: string;
  is_test: boolean;
  title: string;
  danger: boolean;
  severity: Severity;
  severity_label: string;
  status: "open" | "handling" | "resolved";
  received_at: string;
  lga: string;
  ward: string | null;
  pu_code: string | null;
  place: string;
  has_photo: boolean;
}

export interface ExecFeed {
  note: string;
  total: number;
  counts: Record<"critical" | "serious" | "low" | "open" | "resolved" | "critical_open", number>;
  items: ExecIncident[];
}

export interface ExecIncidentDetail extends ExecIncident {
  description: string | null;
  photo_ids: string[];
  steps: Array<{ text: string; at: string }>;
  photo_notice: string;
}

export interface ExecLeadershipRow {
  race: ExecRace;
  standing: Standing;
  standing_label: string;
  our_votes: number;
  rival: string | null;
  rival_votes: number;
  margin: number | null;
  approved: number;
  units: number;
}

export interface ExecLeadership {
  note: string;
  updated_at: string;
  headline: string;
  includes_test: boolean;
  ahead: number;
  close: number;
  behind: number;
  races: number;
  critical_open: number;
  groups: Array<{
    election_id: string;
    election_name: string;
    type_label: string;
    is_test: boolean;
    rows: ExecLeadershipRow[];
  }>;
  incidents: ExecFeed;
}

// --- Paths -----------------------------------------------------------------------------------------

/** Executives may open only their pages; any other room page sends them home. */
export function executiveMayOpen(pathname: string): boolean {
  return pathname === EXEC_HOME || pathname.startsWith(`${EXEC_HOME}/`);
}

/** The candidate view of one race. */
export function raceHref(race: Pick<ExecRace, "election_id" | "area_id">): string {
  const q = new URLSearchParams({ election: race.election_id, area: race.area_id });
  return `${EXEC_HOME}?${q.toString()}`;
}

export function incidentHref(id: string): string {
  return `${EXEC_HOME}/incidents/${encodeURIComponent(id)}`;
}

/** The query naming the race on screen ("": the first in scope). */
export function raceQuery(election: string | null, area: string | null): string {
  if (!election) return "";
  const q = new URLSearchParams({ election });
  if (area) q.set("area", area);
  return `?${q.toString()}`;
}

// --- Words and figures ----------------------------------------------------------------------------

const NUMBER = new Intl.NumberFormat("en-US");

export function count(n: number): string {
  return NUMBER.format(n);
}

/** "+6,305", "−557", "0". */
export function signed(n: number): string {
  return n > 0 ? `+${count(n)}` : n < 0 ? `−${count(-n)}` : "0";
}

/** "21:48", Lagos time (the election's clock, whatever the viewer's). */
export function lagosTime(iso: string): string {
  return new Date(iso).toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit", timeZone: "Africa/Lagos" });
}

/** "Sat 16 Jan". */
export function shortDate(isoDate: string): string {
  return new Date(`${isoDate}T12:00:00Z`).toLocaleDateString("en-GB", {
    weekday: "short",
    day: "numeric",
    month: "short",
    timeZone: "UTC",
  });
}

/** "Saturday 16 January 2027". */
export function longDate(isoDate: string): string {
  return new Date(`${isoDate}T12:00:00Z`).toLocaleDateString("en-GB", {
    weekday: "long",
    day: "numeric",
    month: "long",
    year: "numeric",
    timeZone: "UTC",
  });
}

/** The hero's label and figure: "Your lead" +6,305, or "Behind by" 557. */
export function leadLine(lead: Pick<ExecLead, "margin">): { label: string; figure: string } {
  if (lead.margin < 0) return { label: "Behind by", figure: count(-lead.margin) };
  return { label: "Your lead", figure: signed(lead.margin) };
}

/** Ours as a share of ours plus the rival's, to one decimal (53.5); null when both are 0. */
export function twoPartyShare(ours: number, rival: number): number | null {
  const both = ours + rival;
  if (both <= 0) return null;
  return Math.round((ours / both) * 1000) / 10;
}

/** "35%", whole numbers; "0%" with nothing to share. */
export function percent(part: number, whole: number): string {
  if (!whole) return "0%";
  return `${Math.round((part / whole) * 100)}%`;
}

/** An area's margin pill: "PDP +388" when we lead, "APC +412" when the rival does. */
export function marginPill(margin: number, own: string, rival: string | null): { text: string; ours: boolean } {
  if (margin >= 0 || !rival) return { text: `${own} ${signed(Math.max(margin, 0))}`, ours: true };
  return { text: `${rival} +${count(-margin)}`, ours: false };
}

/** A figure's label on a TEST election: every one says TEST (rehearsals with leadership). */
export function testLabel(label: string, isTest: boolean): string {
  return isTest ? `TEST · ${label}` : label;
}

export const SEVERITY_TONE: Record<Severity, { bg: string; fg: string }> = {
  critical: { bg: "#fde8e8", fg: "#b42318" },
  serious: { bg: "#fef3c7", fg: "#8a4b00" },
  low: { bg: "#eeede8", fg: "#4a5568" },
};

export const STANDING_TONE: Record<Standing, { bg: string; fg: string }> = {
  ahead: { bg: "#e3f3e9", fg: "#0a5a30" },
  close: { bg: "#fef3c7", fg: "#8a4b00" },
  behind: { bg: "#eeede8", fg: "#4a5568" },
  none: { bg: "#f2f0ea", fg: "#5b6576" },
  unset: { bg: "#f2f0ea", fg: "#5b6576" },
};

/** A severity's words, with "resolved" when it is. */
export function severityText(i: Pick<ExecIncident, "severity_label" | "status">): string {
  return i.status === "resolved" ? `${i.severity_label} · resolved` : i.severity_label;
}

// --- The diverging bar ----------------------------------------------------------------------------

/**
 * Each area's bar, as a percentage of its half: the rival's lead to the
 * left, ours to the right, scaled to the largest margin on the list (that
 * one fills its half). Areas with nothing approved have no bar.
 */
export function divergingBars(
  rows: ReadonlyArray<Pick<ExecChild, "margin" | "approved">>,
): Array<{ left: number; right: number }> {
  const most = Math.max(0, ...rows.filter((r) => r.approved > 0).map((r) => Math.abs(r.margin)));
  return rows.map((r) => {
    if (!most || r.approved === 0) return { left: 0, right: 0 };
    const width = Math.round((Math.abs(r.margin) / most) * 1000) / 10;
    return r.margin < 0 ? { left: width, right: 0 } : { left: 0, right: width };
  });
}

// --- Lead over the evening ------------------------------------------------------------------------

export interface TrendGeometry {
  line: string;
  area: string;
  zeroY: number;
  ticks: Array<{ y: number; label: string }>;
  times: Array<{ x: number; label: string }>;
  end: { x: number; y: number; label: string };
  /** The moment the rival led most, if they ever did. */
  low: { x: number; y: number; label: string } | null;
}

/** A round step for the y axis (1, 2 or 5 times a power of ten). */
function niceStep(span: number): number {
  const raw = span / 2 || 1;
  const power = 10 ** Math.floor(Math.log10(raw));
  const unit = raw / power;
  return (unit <= 1 ? 1 : unit <= 2 ? 2 : unit <= 5 ? 5 : 10) * power;
}

/** "+6k", "+500", "0", "−2.5k". */
export function axisLabel(n: number): string {
  const abs = Math.abs(n);
  const text = abs >= 1000 ? `${Math.round((abs / 1000) * 10) / 10}k` : `${abs}`;
  return n > 0 ? `+${text}` : n < 0 ? `−${text}` : "0";
}

/**
 * The chart's shapes in a ``width`` × ``height`` box (room on the left for
 * the axis, a strip below for times). Needs at least 2 points.
 */
export function trendGeometry(
  points: ReadonlyArray<Pick<ExecTrendPoint, "at" | "margin" | "rival">>,
  width: number,
  height: number,
): TrendGeometry | null {
  if (points.length < 2) return null;
  const left = 36;
  const right = width - 8;
  const top = 12;
  const bottom = height - 30;
  const times = points.map((p) => new Date(p.at).getTime());
  const t0 = times[0];
  const t1 = Math.max(times[times.length - 1], t0 + 1);
  const margins = points.map((p) => p.margin);
  const max = Math.max(...margins, 0);
  const min = Math.min(...margins, 0);
  const step = niceStep(max - min);
  const hi = Math.max(step, Math.ceil(max / step) * step);
  const lo = Math.floor(min / step) * step;
  const x = (t: number) => left + ((t - t0) / (t1 - t0)) * (right - left);
  const y = (m: number) => top + ((hi - m) / (hi - lo)) * (bottom - top);
  const xy = points.map((p, i) => [x(times[i]), y(p.margin)] as const);
  const line = xy.map(([px, py], i) => `${i ? "L" : "M"}${px.toFixed(1)} ${py.toFixed(1)}`).join(" ");
  const zeroY = y(0);
  const lastXY = xy[xy.length - 1];
  const area = `${line} L${lastXY[0].toFixed(1)} ${zeroY.toFixed(1)} L${xy[0][0].toFixed(1)} ${zeroY.toFixed(1)}Z`;
  const ticks: TrendGeometry["ticks"] = [];
  for (let m = hi; m >= lo - step / 2; m -= step) ticks.push({ y: y(m), label: axisLabel(m) });
  const mid = Math.floor((times.length - 1) / 2);
  const picks = [0, mid, times.length - 1].filter((v, i, all) => all.indexOf(v) === i);
  let worst = -1;
  points.forEach((p, i) => {
    if (p.margin < 0 && (worst < 0 || p.margin < points[worst].margin)) worst = i;
  });
  const last = points[points.length - 1];
  return {
    line,
    area,
    zeroY,
    ticks,
    times: picks.map((i) => ({ x: x(times[i]), label: lagosTime(points[i].at) })),
    end: { x: lastXY[0], y: lastXY[1], label: signed(last.margin) },
    low:
      worst < 0
        ? null
        : {
            x: xy[worst][0],
            y: xy[worst][1],
            label: `${points[worst].rival ?? "Rival"} ahead by ${count(-points[worst].margin)} at ${lagosTime(points[worst].at)}`,
          },
  };
}

/** The chart in words, for screen readers. */
export function trendSummary(points: ReadonlyArray<Pick<ExecTrendPoint, "at" | "margin" | "rival">>): string {
  if (points.length < 2) return "No trend yet.";
  const last = points[points.length - 1];
  const worst = points.reduce((a, p) => (p.margin < a.margin ? p : a), points[0]);
  const now = `${last.margin < 0 ? "Behind by" : "Lead of"} ${count(Math.abs(last.margin))} at ${lagosTime(last.at)}.`;
  return worst.margin < 0 ? `${worst.rival ?? "The rival"} led by ${count(-worst.margin)} at ${lagosTime(worst.at)}. ${now}` : now;
}

// --- Since you last looked ------------------------------------------------------------------------

export interface Snapshot {
  /** When it was taken (ms since 1970). */
  at: number;
  margin: number;
  approved: number;
  newestIncidentId: string | null;
  /** Each approved area's margin (and its name, for the words). */
  areas: Record<string, { name: string; margin: number }>;
}

export interface Change {
  icon: string;
  text: string;
  tone: "good" | "bad" | "watch";
}

export function takeSnapshot(
  view: Pick<ExecView, "lead" | "approved" | "children">,
  feed: Pick<ExecFeed, "items"> | null,
  now: number,
): Snapshot | null {
  if (!view.lead) return null;
  const areas: Snapshot["areas"] = {};
  for (const c of view.children) if (c.approved > 0) areas[c.id] = { name: c.area_name, margin: c.margin };
  return { at: now, margin: view.lead.margin, approved: view.approved, newestIncidentId: feed?.items[0]?.id ?? null, areas };
}

/** The area we lead by least. */
function closestLead(areas: Snapshot["areas"]): string | null {
  let best: string | null = null;
  for (const [id, a] of Object.entries(areas)) {
    if (a.margin > 0 && (best === null || a.margin < areas[best].margin)) best = id;
  }
  return best;
}

/** Incidents that arrived after the snapshot (newest first, as listed). */
function arrivedSince<T extends Pick<ExecIncident, "id" | "received_at">>(items: ReadonlyArray<T>, before: Snapshot): T[] {
  const out: T[] = [];
  for (const item of items) {
    if (item.id === before.newestIncidentId || new Date(item.received_at).getTime() <= before.at) break;
    out.push(item);
  }
  return out;
}

/**
 * Up to 3 changes since the last visit: units added and how the margin
 * moved; new critical or serious incidents; an area that flipped, or that
 * became our closest lead. Nothing on a first visit (no snapshot).
 */
export function sinceLastLooked(
  before: Snapshot | null,
  now: Snapshot | null,
  feed: Pick<ExecFeed, "items"> | null,
  rival: string | null,
): Change[] {
  if (!before || !now) return [];
  const out: Change[] = [];
  const added = now.approved - before.approved;
  const moved = now.margin - before.margin;
  if (added > 0 || moved !== 0) {
    const units = added > 0 ? `${count(added)} more ${added === 1 ? "unit" : "units"} approved. ` : "";
    const lead =
      moved === 0
        ? "Your lead is unchanged."
        : now.margin >= 0 && before.margin >= 0
          ? `Your lead ${moved > 0 ? "grew" : "shrank"} by ${count(Math.abs(moved))}.`
          : `The margin moved ${signed(moved)}, to ${signed(now.margin)}.`;
    out.push({ icon: added > 0 ? `+${count(added)}` : signed(moved), text: `${units}${lead}`, tone: moved >= 0 ? "good" : "watch" });
  }
  if (feed) {
    const serious = arrivedSince(feed.items, before).filter((i) => i.severity === "critical" || i.severity === "serious");
    if (serious.length === 1) {
      const i = serious[0];
      out.push({ icon: "!", text: `New ${i.severity_label.toLowerCase()} incident in ${i.lga}: ${i.title.toLowerCase()}.`, tone: "bad" });
    } else if (serious.length > 1) {
      out.push({ icon: "!", text: `${serious.length} new critical or serious incidents, the latest in ${serious[0].lga}.`, tone: "bad" });
    }
  }
  const flip = Object.entries(now.areas).find(([id, a]) => {
    const was = before.areas[id];
    return was !== undefined && was.margin !== 0 && a.margin !== 0 && Math.sign(was.margin) !== Math.sign(a.margin);
  });
  if (flip) {
    const [, a] = flip;
    out.push({
      icon: "⇄",
      text:
        a.margin > 0
          ? `${a.name} flipped: you now lead by ${count(a.margin)}.`
          : `${a.name} flipped: ${rival ?? "the rival"} now ahead by ${count(-a.margin)}.`,
      tone: a.margin > 0 ? "good" : "bad",
    });
  } else {
    const closest = closestLead(now.areas);
    if (closest && closest !== closestLead(before.areas)) {
      out.push({ icon: "=", text: `${now.areas[closest].name} is now your closest lead, at ${count(now.areas[closest].margin)} votes.`, tone: "watch" });
    }
  }
  return out.slice(0, 3);
}

/** Where the snapshot is kept, per user and race. */
export function snapshotKey(userId: string, race: Pick<ExecRace, "election_id" | "area_id">): string {
  return `exec-seen:${userId}:${race.election_id}:${race.area_id}`;
}

export function loadSnapshot(storage: Pick<Storage, "getItem"> | undefined, key: string): Snapshot | null {
  try {
    const raw = storage?.getItem(key);
    if (!raw) return null;
    const s = JSON.parse(raw) as Snapshot;
    return typeof s.at === "number" && typeof s.margin === "number" && typeof s.approved === "number" && s.areas ? s : null;
  } catch {
    return null;
  }
}

export function saveSnapshot(storage: Pick<Storage, "setItem"> | undefined, key: string, s: Snapshot | null): void {
  if (!s) return;
  try {
    storage?.setItem(key, JSON.stringify(s));
  } catch {
    // Private mode or a full store: the card just shows nothing next time.
  }
}

/** Incidents that arrived since the last visit (the "N new" on Incidents). */
export function newSince(items: ReadonlyArray<Pick<ExecIncident, "id" | "received_at">>, before: Snapshot | null): number {
  return before ? arrivedSince(items, before).length : 0;
}

/** "New" on an incident's page: reported within the last minute. */
export function reportedJustNow(receivedAt: string, now: number): boolean {
  return now - new Date(receivedAt).getTime() < NEW_FOR_MS;
}

/**
 * When each incident was first seen on this screen. The first load marks
 * nothing as new (everything was already there); later loads mark what
 * arrived since. Returns a new map; ids no longer listed are dropped.
 */
export function noteArrivals(
  seen: ReadonlyMap<string, number> | null,
  items: ReadonlyArray<Pick<ExecIncident, "id">>,
  now: number,
): Map<string, number> {
  const out = new Map<string, number>();
  for (const item of items) {
    const before = seen?.get(item.id);
    out.set(item.id, before ?? (seen === null ? 0 : now));
  }
  return out;
}

/** Marked "New": arrived after the first load, within the last minute. */
export function isNew(seen: ReadonlyMap<string, number>, id: string, now: number): boolean {
  const at = seen.get(id);
  return at !== undefined && at > 0 && now - at < NEW_FOR_MS;
}
