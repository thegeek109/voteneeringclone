/**
 * The situation picture (GET /situation): types and the pure rules behind the
 * Overview, the State pages and the Wall screen. Every figure is
 * agent-reported; every total counts each polling unit once.
 */

export interface Counts {
  polling_units: number;
  with_agent: number;
  no_agent: number;
  arrived: number;
  accreditation: number;
  voting: number;
  /** A result is in (not rejected), approved or not. */
  reported: number;
  /** Approved (Checked): the only results whose votes count. */
  checked: number;
  /** In, waiting for approval (awaiting check or flagged). Older servers: missing. */
  waiting?: number;
  approved?: number;
  flagged: number;
  rejected: number;
  arrived_pct: number;
  reported_pct: number;
  checked_pct: number;
  voting_pct: number;
  votes: Record<string, number>;
}

export interface Stage {
  key: string;
  label: string;
  count: number;
}

export interface AreaRow {
  id: string;
  code: string;
  name: string;
  /** Geopolitical zone of a state ("North Central"); null where not known. */
  zone?: string | null;
  votes_here: boolean;
  counts: Counts;
  href: string | null;
  results_within?: string[];
  behind: boolean;
}

export interface Seats {
  level: string;
  unit: string;
  units: string;
  total: number;
  /** A constituency leads only once this share of its units have a result (0.5). */
  leading_share: number;
  /** Constituencies leading with at least that share; ties among them. */
  with_result: number;
  tied: number;
  /** Constituencies with some results, but under that share ("leading on partial results"). */
  on_partial: number;
  partial_tied: number;
  parties: Array<{ code: string; name: string; leading: number; partial: number }>;
}

export interface Bucket {
  at: string;
  count: number;
  filling: boolean;
}

export interface AttentionItem {
  kind: "danger" | "incident" | "act_now" | "flagged" | "behind" | "late_start" | "not_arrived" | "silent";
  tag: string;
  tone: "danger" | "warn" | "muted";
  title: string;
  where: string;
  minutes: number | null;
  action: string;
  href: string | null;
  pu_code?: string | null;
  case?: string;
}

export interface Situation {
  /** is_test: a test election (synthetic data): the screens say TEST. */
  election: { id: string; name: string; type: string; date: string; day_id: string | null; is_test?: boolean };
  area: { level: "nigeria" | "state"; id: string | null; code: string | null; name: string; zone?: string | null };
  phase: {
    key: "before" | "voting" | "results" | "closed";
    label: string;
    evening: boolean;
    opens_at: string;
    late_at: string;
    closes_at: string;
    results_close_at: string;
  };
  now: string;
  generated_at: string;
  build_ms: number;
  parties: Array<{ code: string; name: string }>;
  totals: Counts;
  national: Counts | null;
  stages: { morning: Stage[]; evening: Stage[] };
  child_level: "state" | "lga";
  children: AreaRow[];
  seats: Seats | null;
  timeline: { title: string; what: string; buckets: Bucket[]; peak_at: string | null };
  attention: AttentionItem[];
  /** Incidents on the election's day in the reader's scope (agent-reported): open, open critical, untaken danger alerts. */
  incidents?: { open: number; critical: number; danger: number };
  latest_result_at: string | null;
  notice: string;
}

export type Metric = "arrived" | "reported";

export function situationPath(election: string | null, state?: string | null): string {
  const q = new URLSearchParams();
  if (election) q.set("election", election);
  if (state) q.set("state", state);
  const s = q.toString();
  return `/situation${s ? `?${s}` : ""}`;
}

export const OTHERS = "OTHERS";

// --- Numbers in words a person reads -------------------------------------------------------

export function fmt(n: number | null | undefined): string {
  return n == null ? "—" : Math.round(n).toLocaleString("en-US");
}

export function pct(part: number, whole: number, digits = 0): string {
  if (!whole) return "0%";
  return `${(Math.round((1000 * part) / whole) / 10).toFixed(digits)}%`;
}

/** "2 min ago", "2 h 50 m" (how long something has been so), "" when unknown. */
export function ageText(minutes: number | null | undefined, ago = false): string {
  if (minutes == null) return "";
  if (minutes < 1) return ago ? "just now" : "under a minute";
  if (minutes < 60) return ago ? `${minutes} min ago` : `${minutes} min`;
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return `${h} h${m ? ` ${m} m` : ""}`;
}

/** "17:20" in Nigeria time. */
export function lagosClock(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "—";
  return new Intl.DateTimeFormat("en-GB", { hour: "2-digit", minute: "2-digit", hour12: false, timeZone: "Africa/Lagos" }).format(d);
}

/** "Sat 16 Jan 2027". */
export function dayText(isoDate: string): string {
  const d = new Date(`${isoDate}T12:00:00Z`);
  if (Number.isNaN(d.getTime())) return isoDate;
  return new Intl.DateTimeFormat("en-GB", { weekday: "short", day: "numeric", month: "short", year: "numeric", timeZone: "UTC" })
    .format(d)
    .replace(",", "");
}

// --- The hero number ---------------------------------------------------------------------------

export interface Hero {
  value: string;
  line: string;
  sub: string;
}

/** Morning: units with an agent checked in. After voting closes: units that sent a result. */
export function heroOf(s: Pick<Situation, "phase" | "totals">): Hero {
  const t = s.totals;
  if (s.phase.evening) {
    return { value: pct(t.reported, t.polling_units), line: "of polling units have sent a result", sub: `${fmt(t.reported)} of ${fmt(t.polling_units)} units` };
  }
  return { value: pct(t.arrived, t.polling_units), line: "of polling units have an agent checked in", sub: `${fmt(t.arrived)} of ${fmt(t.polling_units)} units` };
}

// --- The map's colour scale --------------------------------------------------------------------

/** Five steps, least to most complete (the bright palette's ramp). */
export const RAMP_STEPS = 5;
const THRESHOLDS: Record<Metric, number[]> = {
  arrived: [60, 75, 85, 95],
  reported: [35, 50, 65, 80],
};

export function rampIndex(percent: number, metric: Metric): number {
  const th = THRESHOLDS[metric];
  let i = 0;
  while (i < th.length && percent >= th[i]) i += 1;
  return i;
}

export function rampLabels(metric: Metric): string[] {
  const [a, b, c, d] = THRESHOLDS[metric];
  return [`under ${a}%`, `${a} to ${b}%`, `${b} to ${c}%`, `${c} to ${d}%`, `${d}% and over`];
}

export function metricPct(c: Counts, metric: Metric): number {
  return metric === "arrived" ? c.arrived_pct : c.reported_pct;
}

export function metricWords(metric: Metric): string {
  return metric === "arrived" ? "of agents arrived" : "of results in";
}

/** What one state shows on the map: its step, or "not voting", and the words for a screen reader. */
export function mapCell(row: AreaRow | undefined, name: string, metric: Metric): { step: number | null; text: string } {
  if (!row || !row.votes_here || row.counts.polling_units === 0) {
    return { step: null, text: `${name}: does not vote in this election` };
  }
  const p = metricPct(row.counts, metric);
  const behind = row.behind ? ", behind the national rate" : "";
  return { step: rampIndex(p, metric), text: `${name}: ${Math.round(p)}% ${metricWords(metric)}${behind}` };
}

// --- The dot chart (200 squares) ---------------------------------------------------------------

export const DOTS = 200;

/** Each square's stage index; squares are shared out by largest remainder so the total is exact. */
export function dotCells(stages: Stage[], n = DOTS): number[] {
  const total = stages.reduce((a, s) => a + s.count, 0);
  if (!total) return Array(n).fill(stages.length - 1);
  const raw = stages.map((s) => (n * s.count) / total);
  const base = raw.map(Math.floor);
  let left = n - base.reduce((a, b) => a + b, 0);
  raw
    .map((x, i) => [x - Math.floor(x), i] as const)
    .sort((a, b) => b[0] - a[0] || a[1] - b[1])
    .forEach(([, i]) => {
      if (left > 0) {
        base[i] += 1;
        left -= 1;
      }
    });
  return base.flatMap((count, i) => Array<number>(count).fill(i));
}

/** "Each square is about 900 polling units" (rounded to a readable number). */
export function dotUnit(total: number, n = DOTS): string {
  const per = total / n;
  if (per < 10) return per < 1 ? "less than 1" : fmt(Math.round(per));
  const step = per < 100 ? 5 : per < 500 ? 10 : 100;
  return fmt(Math.round(per / step) * step);
}

// --- The party chart ---------------------------------------------------------------------------

export interface PartyRow {
  code: string;
  name: string;
  value: number;
  share: string;
  colour: string; // a theme token name, never a raw colour
  /** Seats only: where this party leads on partial results (under the share needed), shown lighter. */
  partial?: number;
}

export interface PartyChart {
  title: string;
  note: string;
  /** Before any result: one line instead of the chart. */
  empty: string | null;
  main: string;
  /** The centre is words ("none at 50% yet"), set smaller than a number. */
  mainWords?: boolean;
  sub: string;
  rows: PartyRow[];
  /** One party code per dot (100), "<code>~" for a lighter dot (leading on partial results), or "" for an empty dot. */
  dots: string[];
  /** "12 senatorial districts leading on partial results", or "". */
  partial: string;
  foot: string;
  /** "Waiting for approval: 12 units", or "" when none: shown beside the total. */
  waiting: string;
}

/** Results in but not approved yet (older servers: in minus approved). */
export function waitingCount(t: Pick<Counts, "reported" | "checked" | "waiting">): number {
  return t.waiting ?? Math.max(0, t.reported - t.checked);
}

export function waitingText(n: number): string {
  return n > 0 ? `Waiting for approval: ${fmt(n)} ${n === 1 ? "unit" : "units"}` : "";
}

/** A short form for the middle of the half circle: 997, 997k, 32.7m. The table keeps the exact figure. */
export function compactNumber(n: number): string {
  if (n < 1000) return fmt(n);
  if (n < 1_000_000) {
    const k = n / 1000;
    return `${k < 10 ? (Math.floor(k * 10) / 10).toFixed(1).replace(/\.0$/, "") : Math.floor(k)}k`;
  }
  const m = n / 1_000_000;
  return `${m < 100 ? (Math.floor(m * 10) / 10).toFixed(1) : Math.floor(m)}m`;
}

/** The theme token for a party; parties come from the election, so unknown codes get a neutral shade. */
export function partyToken(code: string, index = 0): string {
  const known: Record<string, string> = {
    PDP: "party-pdp",
    APC: "party-apc",
    ADC: "party-adc",
    LP: "party-lp",
    NDC: "party-ndc",
    [OTHERS]: "party-others",
  };
  return known[code] ?? `party-extra-${index % 4}`;
}

/** Share out 100 dots in proportion (largest remainder); the rest stay empty. */
export function hundredDots(values: Array<{ code: string; value: number }>, of: number): string[] {
  if (of <= 0) return Array(100).fill("");
  const raw = values.map((v) => (100 * v.value) / of);
  const base = raw.map(Math.floor);
  const target = Math.min(100, Math.round(raw.reduce((a, b) => a + b, 0)));
  let left = target - base.reduce((a, b) => a + b, 0);
  raw
    .map((x, i) => [x - Math.floor(x), i] as const)
    .sort((a, b) => b[0] - a[0] || a[1] - b[1])
    .forEach(([, i]) => {
      if (left > 0) {
        base[i] += 1;
        left -= 1;
      }
    });
  const dots = base.flatMap((n, i) => Array<string>(n).fill(values[i].code));
  while (dots.length < 100) dots.push("");
  return dots.slice(0, 100);
}

export function partyChart(s: Pick<Situation, "parties" | "totals" | "seats" | "phase">): PartyChart {
  const t = s.totals;
  // Only approved results count: the totals say how many units they cover.
  const cover = `${fmt(t.checked)} of ${fmt(t.polling_units)} polling units approved`;
  const title = s.seats ? "Seats leading" : "Votes counted";
  const waiting = waitingText(waitingCount(t));
  if (t.reported === 0 || t.checked === 0) {
    // Nothing to chart yet: one line, no zeros, no empty half circle.
    const closes = lagosClock(s.phase.closes_at);
    const empty =
      t.reported > 0
        ? "No approved results yet."
        : s.phase.evening
          ? `No results yet. Voting closed at ${closes}.`
          : `Results start after voting closes at ${closes}.`;
    return { title, note: "agent-reported", empty, main: "", sub: "", rows: [], dots: [], partial: "", foot: "", waiting };
  }
  if (s.seats) {
    const seats = s.seats;
    const units = (n: number) => (n === 1 ? seats.unit : seats.units);
    const rows: PartyRow[] = seats.parties.map((p, i) => ({
      code: p.code,
      name: p.code,
      value: p.leading,
      share: pct(p.leading, seats.total, 1),
      colour: partyToken(p.code, i),
      partial: p.partial,
    }));
    if (seats.tied) rows.push({ code: "TIED", name: "Tied", value: seats.tied, share: pct(seats.tied, seats.total, 1), colour: "sr-tied" });
    if (seats.on_partial)
      rows.push({ code: "PARTIAL", name: "Leading on partial results", value: seats.on_partial, share: pct(seats.on_partial, seats.total, 1), colour: "partial" });
    const none = Math.max(0, seats.total - seats.with_result - seats.on_partial);
    rows.push({ code: "", name: "No result yet", value: none, share: pct(none, seats.total, 1), colour: "" });
    const share = Math.round(seats.leading_share * 100);
    return {
      title,
      note: "by party, agent-reported",
      empty: null,
      // Nothing at the share yet: say so in words rather than a bare 0.
      main: seats.with_result ? fmt(seats.with_result) : `none at ${share}% yet`,
      mainWords: !seats.with_result,
      sub: seats.with_result ? `of ${fmt(seats.total)} ${units(seats.total)} have a result` : `of ${fmt(seats.total)} ${units(seats.total)}`,
      rows,
      dots: hundredDots(
        [
          ...seats.parties.map((p) => ({ code: p.code, value: p.leading })),
          { code: "TIED", value: seats.tied },
          ...seats.parties.map((p) => ({ code: `${p.code}~`, value: p.partial })),
          { code: "TIED~", value: seats.partial_tied },
        ],
        seats.total,
      ),
      partial: seats.on_partial ? `${fmt(seats.on_partial)} ${units(seats.on_partial)} leading on partial results` : "",
      foot: `A ${seats.unit} is "leading" for the party with the most agent-reported, room-approved votes in it, each polling unit counted once, once at least ${share}% of its polling units have an approved result. Under ${share}% it shows as a lighter dot. Covers ${cover}.`,
      waiting,
    };
  }
  const total = s.parties.reduce((a, p) => a + (t.votes[p.code] ?? 0), 0);
  const rows = s.parties.map((p, i) => ({
    code: p.code,
    name: p.code === OTHERS ? "All others" : p.code,
    value: t.votes[p.code] ?? 0,
    share: pct(t.votes[p.code] ?? 0, total, 1),
    colour: partyToken(p.code, i),
  }));
  return {
    title,
    note: "agent-reported",
    empty: null,
    main: compactNumber(total),
    sub: "valid votes counted",
    rows,
    dots: hundredDots(rows.map((r) => ({ code: r.code, value: r.value })), total),
    partial: "",
    foot: `Share of valid votes in the ${cover}. Results waiting for approval are not counted. Not a final tally.`,
    waiting,
  };
}

/** Dot positions for a 100-dot half circle (4 rows), left to right; x and y in % of a 380×200 box. */
export function hemicyclePositions(): Array<{ x: number; y: number; size: number }> {
  const rows: Array<[number, number]> = [
    [170, 33],
    [142, 28],
    [114, 22],
    [86, 17],
  ];
  const pts: Array<{ a: number; r: number }> = [];
  for (const [r, n] of rows) for (let i = 0; i < n; i++) pts.push({ a: Math.PI - (Math.PI * i) / (n - 1), r });
  pts.sort((p, q) => q.a - p.a || q.r - p.r);
  return pts.map((p) => {
    const cx = 190 + p.r * Math.cos(p.a);
    const cy = 190 - p.r * Math.sin(p.a);
    return { x: (100 * (cx - 8)) / 380, y: (100 * (cy - 8)) / 200, size: (100 * 16) / 380 };
  });
}

// --- Over time ---------------------------------------------------------------------------------

export function timelineNote(t: Situation["timeline"]): string {
  if (!t.peak_at) return `No ${t.what} yet.`;
  const filling = t.buckets.some((b) => b.filling);
  return `Peak was ${lagosClock(t.peak_at)}.${filling ? " The last bar is still filling." : ""}`;
}

// --- Areas -------------------------------------------------------------------------------------

/** The LGA table and the "View as list" table: furthest behind first, then by name. */
export function sortBehind(rows: AreaRow[], metric: Metric): AreaRow[] {
  return [...rows].sort((a, b) => metricPct(a.counts, metric) - metricPct(b.counts, metric) || a.name.localeCompare(b.name));
}

export function areaStatus(row: AreaRow, metric: Metric): { label: string; tone: "danger" | "warn" | "ok" | "none" } {
  if (!row.votes_here || !row.counts.polling_units) return { label: "Not voting", tone: "none" };
  if (row.behind) return { label: "Behind", tone: "warn" };
  const p = metricPct(row.counts, metric);
  if (p >= (metric === "arrived" ? 95 : 80)) return { label: "Nearly all in", tone: "ok" };
  if (p === 0) return { label: metric === "arrived" ? "No arrivals yet" : "No results yet", tone: "none" };
  return { label: "In progress", tone: "none" };
}

export function stateHref(code: string, election: string | null): string {
  return `/room/states/${code}${election ? `?election=${election}` : ""}`;
}

export function wallHref(election: string | null): string {
  return `/wall${election ? `?election=${election}` : ""}`;
}

/** The 37 state codes (INEC order, FCT 37), for the State pages. */
export const STATE_CODES = Array.from({ length: 37 }, (_, i) => String(i + 1).padStart(2, "0"));

/** Wall rotation: ?rotate=<seconds> (30 to 600); off unless given. */
export function rotateSeconds(value: string | null): number | null {
  const n = Number(value);
  if (!value || !Number.isFinite(n)) return null;
  return Math.min(600, Math.max(30, Math.round(n)));
}
