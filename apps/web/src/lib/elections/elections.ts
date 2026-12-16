/**
 * Admin > Elections (pure helpers; no React). Shapes match the API
 * (GET /election-days, GET /elections/{id}/areas).
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type ElectionTypeKey = "presidential" | "senate" | "house_of_reps" | "governorship" | "state_assembly";

export interface DayParty {
  code: string;
  name: string;
  ballot_order: number;
}

export interface PathLevel {
  level: string;
  label: string;
}

export interface DayElection {
  id: string;
  name: string;
  type: ElectionTypeKey;
  type_label: string;
  area_noun: string;
  area_noun_plural: string;
  seats_official: number | null;
  seat_label: string;
  areas: number;
  areas_set_up: number;
  areas_left_out: number;
  areas_not_contested: number;
  area_path: PathLevel[];
  tracked: string[];
  candidates: number;
  is_current: boolean;
  archived?: boolean;
  /** A test election (its day is a test day). */
  is_test?: boolean;
  /** A test election limited to these states; empty: every area of its type. */
  limited_to_states?: string[];
  /** The audited "Fetch from IReV for this test election" tick. */
  irev_test_allowed?: boolean;
  /** On the public live site since (spec 8.20); null: not published. */
  live_published_at?: string | null;
  /** The live site's status in words ("Not published on the live site.", ...). */
  live_status?: string;
  /** Its link below the live site ("2027-01-16/presidential") while published. */
  live_link?: string | null;
}

/** GET /elections: every election, with its day (null: an earlier election) and whether it is archived. */
export interface ListedElection {
  id: string;
  type: string;
  label: string;
  date: string;
  is_current: boolean;
  day_id: string | null;
  archived: boolean;
  archived_at: string | null;
  is_test?: boolean;
}

/** GET /elections/double-forms: two elections in use of one type on one date over the same polling units. */
export interface DoubleForm {
  date: string;
  type_label: string;
  first: string;
  second: string;
  polling_units: number;
}

/** What archiving does, for the confirm dialog. */
export function archiveConfirm(name: string, archive: boolean): string {
  return archive
    ? `Archive “${name}”?

It is hidden from the room's election pickers, agents get no form for it, and new ` +
        "check-ins, photos and results for it are refused. Everything already sent (results, photos, versions and " +
        "the audit log) is kept, and you can put it back."
    : `Put “${name}” back?

It shows in the pickers again and agents get its form on its date.`;
}

/** "Governorship on 2027-02-06: Governorship 2027 and TEST … both cover 4,989 polling units." */
export function doubleFormText(d: DoubleForm): string {
  const n = d.polling_units.toLocaleString("en-US");
  return `${d.type_label} on ${d.date}: “${d.first}” and “${d.second}” both cover ${n} polling unit${d.polling_units === 1 ? "" : "s"}.`;
}

export interface ElectionDay {
  id: string;
  name: string;
  label: string;
  date: string;
  starts_at: string;
  late_at: string;
  ends_at: string;
  is_current: boolean;
  /** A test day: set when created, never changed; never current. */
  is_test?: boolean;
  is_open_now: boolean;
  parties: DayParty[];
  elections: DayElection[];
  types_missing: ElectionTypeKey[];
}

export interface ElectionArea {
  id: string;
  code: string;
  name: string;
  no_election: boolean;
  no_election_reason: string | null;
  candidate_count: number | null;
  left_out: boolean;
  left_out_reason: string | null;
  left_out_at: string | null;
  left_out_by: string | null;
  candidates: Array<{ id: string; name: string; party: string | null }>;
}

export interface AreasPage {
  total: number;
  items: ElectionArea[];
  election_id: string;
  election_name: string;
  area_noun: string;
  area_noun_plural: string;
  left_out_total: number;
}

/** The order elections are offered and shown in (as on an INEC election day). */
export const ELECTION_TYPES: ReadonlyArray<{ key: ElectionTypeKey; label: string; areas: string }> = [
  { key: "presidential", label: "Presidential", areas: "The whole country" },
  { key: "senate", label: "Senate", areas: "Every senatorial district" },
  { key: "house_of_reps", label: "House of Representatives", areas: "Every federal constituency" },
  { key: "governorship", label: "Governorship", areas: "Every state with an election that day (not off-cycle, not the FCT)" },
  { key: "state_assembly", label: "State House of Assembly", areas: "Every state constituency (the FCT has none)" },
];

export const REASON_MAX = 500;
export const OTHERS = "OTHERS";

const timeFmt = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Lagos", hour: "2-digit", minute: "2-digit", hour12: false });
const dayFmt = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Lagos", weekday: "short", day: "numeric", month: "short" });
const dateKey = new Intl.DateTimeFormat("en-CA", { timeZone: "Africa/Lagos", year: "numeric", month: "2-digit", day: "2-digit" });

/** "07:00" on the day itself, else "Sun 17 Jan 12:00" (Lagos). */
export function windowTime(iso: string, dayDate: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "—";
  const time = timeFmt.format(at);
  return dateKey.format(at) === dayDate ? time : `${dayFmt.format(at).replace(",", "")} ${time}`;
}

/** The day's three times for people, in Lagos time. */
export function dayWindow(day: Pick<ElectionDay, "date" | "starts_at" | "late_at" | "ends_at">) {
  return {
    checkIn: windowTime(day.starts_at, day.date),
    late: windowTime(day.late_at, day.date),
    close: windowTime(day.ends_at, day.date),
  };
}

/** Every area status has a text label. */
export function areaStatus(a: Pick<ElectionArea, "no_election" | "left_out">): {
  label: string;
  tone: "ok" | "warning" | "none";
} {
  if (a.no_election) return { label: "No election on this day", tone: "none" };
  if (a.left_out) return { label: "Left out", tone: "warning" };
  return { label: "In the election", tone: "ok" };
}

/** "15 candidates", "1 candidate", or null when nobody has said. */
export function candidateText(count: number | null | undefined): string | null {
  if (count === null || count === undefined) return null;
  return `${count.toLocaleString("en-US")} ${count === 1 ? "candidate" : "candidates"}`;
}

export function reasonProblem(reason: string): string | null {
  const r = reason.trim();
  if (!r) return "Say why (e.g. INEC postponed the election there).";
  if (r.length > REASON_MAX) return `Keep the reason to ${REASON_MAX} characters.`;
  return null;
}

/** One party per line: "PDP Peoples Democratic Party" (or "PDP, ..." / "PDP - ..."), in ballot order. */
export function parsePartiesText(text: string): { parties: Array<{ code: string; name: string }>; problems: string[] } {
  const parties: Array<{ code: string; name: string }> = [];
  const problems: string[] = [];
  text.split(/\r?\n/).forEach((raw, i) => {
    const line = raw.trim();
    if (!line) return;
    const m = /^([A-Za-z0-9]{1,20})\s*[,\-–:]?\s+(.+)$/.exec(line);
    if (!m) {
      problems.push(`Line ${i + 1}: write the code, then the name (e.g. "PDP Peoples Democratic Party").`);
      return;
    }
    const code = m[1].toUpperCase();
    if (code === OTHERS) problems.push(`Line ${i + 1}: ${OTHERS} is kept for "All other parties".`);
    else if (parties.some((p) => p.code === code)) problems.push(`Line ${i + 1}: ${code} is listed twice.`);
    else parties.push({ code, name: m[2].replace(/\s+/g, " ").trim() });
  });
  if (parties.length < 2 && problems.length === 0) problems.push("A ballot needs at least two parties.");
  return { parties, problems };
}

export function partiesText(parties: Array<{ code: string; name: string }>): string {
  return parties.map((p) => `${p.code} ${p.name}`).join("\n");
}

/** ISO instant -> "2027-01-16T07:00" for a datetime-local input, in Lagos time. */
export function toLagosInput(iso: string): string {
  const at = new Date(iso);
  if (Number.isNaN(at.getTime())) return "";
  const lagos = new Date(at.getTime() + 60 * 60 * 1000); // UTC+1 all year
  return lagos.toISOString().slice(0, 16);
}

/** "2027-01-16T07:00" (Lagos) -> "2027-01-16T07:00:00+01:00". */
export function fromLagosInput(value: string): string | null {
  return /^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}$/.test(value) ? `${value}:00+01:00` : null;
}

export interface DayForm {
  name: string;
  date: string;
  startsAt: string; // datetime-local, Lagos; empty = the default (06:00)
  lateAt: string;
  endsAt: string;
}

export function dayFormProblem(f: DayForm): string | null {
  if (!f.name.trim()) return "Give the day a name.";
  if (!/^\d{4}-\d{2}-\d{2}$/.test(f.date)) return "Choose the date.";
  const [s, l, e] = [f.startsAt, f.lateAt, f.endsAt].map((v) => (v ? fromLagosInput(v) : null));
  if (s && e && Date.parse(s) >= Date.parse(e)) return "Results must close after check-in opens.";
  if (l && s && Date.parse(l) < Date.parse(s)) return "The late time must be after check-in opens.";
  if (l && e && Date.parse(l) > Date.parse(e)) return "The late time must be before results close.";
  return null;
}

/** Voting closes at 14:30 Lagos on the day unless an election says otherwise. */
export const VOTING_CLOSES = "14:30";

function nextDate(date: string): string {
  const d = new Date(`${date}T00:00:00Z`);
  d.setUTCDate(d.getUTCDate() + 1);
  return d.toISOString().slice(0, 10);
}

function hoursText(ms: number): string {
  const minutes = Math.round(ms / 60000);
  const h = Math.floor(minutes / 60);
  const m = minutes % 60;
  return m ? `${h} hours ${m} minutes` : h === 1 ? "1 hour" : `${h} hours`;
}

/**
 * Warnings about the day's hours, in plain words: shown while creating or
 * editing a day, never blocking the save. Empty times count as the defaults
 * (06:00, 09:00, next day 12:00). A late time before check-in is not here: it
 * is an error (dayFormProblem), and the server refuses it too.
 */
export function dayFormWarnings(f: DayForm, now: Date = new Date()): string[] {
  if (!/^\d{4}-\d{2}-\d{2}$/.test(f.date)) return [];
  const at = (v: string, fallback: string) => Date.parse((v ? fromLagosInput(v) : null) ?? fromLagosInput(fallback)!);
  const s = at(f.startsAt, `${f.date}T06:00`);
  const e = at(f.endsAt, `${nextDate(f.date)}T12:00`);
  const voting = Date.parse(fromLagosInput(`${f.date}T${VOTING_CLOSES}`)!);
  if ([s, e].some(Number.isNaN)) return [];
  const show = (ms: number) => windowTime(new Date(ms).toISOString(), f.date);
  const out: string[] = [];
  if (s > voting) {
    out.push(`Check-in opens at ${show(s)}, after voting closes (${VOTING_CLOSES}). Agents could not check in while the polls are open.`);
  }
  if (e < voting) {
    out.push(`Results close at ${show(e)}, before voting closes (${VOTING_CLOSES}). Every result would be marked "sent after the deadline".`);
  }
  if (e > s && e - s < 6 * 60 * 60 * 1000) {
    out.push(`Only ${hoursText(e - s)} from check-in to results close. A day usually needs at least 6 hours.`);
  }
  if (e <= now.getTime()) {
    out.push(`Results close at ${show(e)}, which has already passed. Results sent now would be marked "sent after the deadline".`);
  }
  return out;
}

export function dayBody(f: DayForm): Record<string, string | boolean> {
  const body: Record<string, string | boolean> = { name: f.name.trim(), date: f.date };
  const s = f.startsAt ? fromLagosInput(f.startsAt) : null;
  const l = f.lateAt ? fromLagosInput(f.lateAt) : null;
  const e = f.endsAt ? fromLagosInput(f.endsAt) : null;
  if (s) body.starts_at = s;
  if (l) body.late_at = l;
  if (e) body.ends_at = e;
  return body;
}

/** "Plateau, Kano" → ["Plateau", "Kano"]: the states a test election is limited to. */
export function parseStates(text: string): string[] {
  return [...new Set(text.split(/[,;\n]/).map((s) => s.trim()).filter(Boolean))];
}

/** What ticking "Fetch from IReV for this test election" does, for the confirm dialog. */
export function irevTestConfirm(name: string, allow: boolean): string {
  return allow
    ? `Fetch from INEC's IReV for the test election “${name}”?

Test elections are never fetched unless you allow it. Anything fetched is stored as test data. This is in the audit log.`
    : `Stop fetching from IReV for the test election “${name}”? This is in the audit log.`;
}

/** The confirm text for the live site's switch, naming the election. */
export function livePublishConfirm(name: string, publish: boolean): string {
  return publish
    ? `Publish “${name}” on the public live site?

Anyone can then see its checked party-agent figures beside INEC's, polling unit by polling unit (no names, phones or photos). This is in the audit log.`
    : `Take “${name}” off the public live site? It disappears at once. This is in the audit log.`;
}

/** "Nigeria › Zone › State › LGA › Ward › Polling unit". */
export function pathText(path: PathLevel[]): string {
  return path.map((p) => p.label).join(" › ");
}

// --- Managing an election's whole life (spec 8.18) -------------------------------------------------

/** GET /elections/{id}/counts */
export interface ElectionCounts {
  election_id: string;
  areas: number;
  left_out: number;
  not_contested: number;
  polling_units: number;
  polling_unit_agents: number;
  ward_agents: number;
  lga_agents: number;
  results: number;
  collation_results: number;
  photos: number;
  received: boolean;
  /** Why the day's party list can no longer change (null: it can). */
  party_lock: string | null;
  tracked_lock: string | null;
}

/** The counts shown for an election, each with its words; coalition levels only where the path has them. */
export function countLines(c: ElectionCounts, path: PathLevel[]): Array<{ label: string; value: number }> {
  const has = (level: string) => path.some((p) => p.level === level);
  return [
    { label: "Polling units covered", value: c.polling_units },
    { label: "Polling-unit agents", value: c.polling_unit_agents },
    ...(has("ward") ? [{ label: "Ward coalition agents", value: c.ward_agents }] : []),
    ...(has("lga") ? [{ label: "Local government coalition agents", value: c.lga_agents }] : []),
    { label: "Polling-unit results received", value: c.results },
    ...(has("ward") || has("lga") ? [{ label: "Collation sheets received", value: c.collation_results }] : []),
    { label: "Photos received", value: c.photos },
  ];
}

/** The day to copy a party list from by default: the latest real day that has one. */
export function defaultPartySource<T extends Pick<ElectionDay, "id" | "date" | "is_test" | "parties">>(
  days: T[],
  except?: string | null,
): T | null {
  return (
    [...days]
      .filter((d) => !d.is_test && d.parties.length > 0 && d.id !== except)
      .sort((a, b) => b.date.localeCompare(a.date))[0] ?? null
  );
}

/** Which elections may be limited to chosen states: any test election; a real Governorship or State House of Assembly one. */
export function statesChoice(type: ElectionTypeKey | "", isTest: boolean): "any" | "states" | null {
  if (!type) return null;
  if (isTest) return "any";
  return type === "governorship" || type === "state_assembly" ? "states" : null;
}

/** GET /election-days/{id}/elections/preview */
export interface ElectionPreview {
  name: string;
  areas: number;
  left_out: number;
  not_contested: number;
  polling_units: number;
}

/** "Covers 24 state constituencies and 4,989 polling units (986 left out)." */
export function previewText(p: ElectionPreview, areaNounPlural: string): string {
  const n = (v: number) => v.toLocaleString("en-US");
  const extra = [
    p.left_out ? `${n(p.left_out)} left out` : null,
    p.not_contested ? `${n(p.not_contested)} with no election that day` : null,
  ].filter(Boolean);
  const areas = p.areas === 1 ? (AREA_NOUN_SINGULAR[areaNounPlural] ?? areaNounPlural) : areaNounPlural;
  const units = p.polling_units === 1 ? "polling unit" : "polling units";
  return `${p.name} covers ${n(p.areas)} ${areas} and ${n(p.polling_units)} ${units}${
    extra.length ? ` (${extra.join("; ")})` : ""
  }.`;
}

/** "1 state", not "1 states". */
const AREA_NOUN_SINGULAR: Record<string, string> = {
  "national areas": "national area",
  "senatorial districts": "senatorial district",
  "federal constituencies": "federal constituency",
  states: "state",
  "state constituencies": "state constituency",
};

/** The plural area noun for a type, for the preview line. */
export const AREA_NOUN_PLURAL: Record<ElectionTypeKey, string> = {
  presidential: "national areas",
  senate: "senatorial districts",
  house_of_reps: "federal constituencies",
  governorship: "states",
  state_assembly: "state constituencies",
};

/** GET /elections/{id}/delete-plan and /election-days/{id}/delete-plan */
export interface DeletePlan {
  kind: "election" | "day";
  id: string;
  /** What must be typed to confirm, exactly. */
  name: string;
  is_test: boolean;
  blocker: string | null;
  lines: Array<{ key: string; label: string; count: number }>;
  elections: Array<{ id: string; name: string; blocker: string | null }>;
  files: number;
  kept: string[];
}

/** Whether "Delete permanently" may be pressed, and if not, why (in words). */
export function deleteProblem(plan: DeletePlan, typed: string, reason: string): string | null {
  if (plan.blocker) return plan.blocker;
  if (typed !== plan.name) return `Type the ${plan.kind === "day" ? "day's" : "election's"} name exactly: ${plan.name}`;
  if (reason.trim().length < 3) return "Say why it is being deleted.";
  return null;
}

/** The first line of the delete dialog: the consequence before anything else. */
export function deleteHeadline(plan: DeletePlan): string {
  const what = plan.kind === "day" ? `the election day “${plan.name}” and its ${plan.elections.length} election${
    plan.elections.length === 1 ? "" : "s"}` : `the election “${plan.name}”`;
  return `This permanently deletes ${what}${plan.is_test ? " (a test)" : ""} and everything sent for it. It cannot be undone.`;
}

/** The files line: "3 stored photos and INEC images are removed from storage after the deletion." */
export function filesText(files: number): string {
  if (files === 0) return "No stored files.";
  return `${files.toLocaleString("en-US")} stored photo${files === 1 ? "" : "s"} and INEC image${files === 1 ? "" : "s"} are removed from storage right after the deletion.`;
}

/** GET /election-tombstones */
export interface Tombstone {
  id: string;
  kind: "election" | "day";
  name: string;
  election_type: string | null;
  election_date: string;
  is_test: boolean;
  elections: Array<{ id: string; name: string; type: string }>;
  counts: Record<string, number>;
  reason: string;
  deleted_by: string;
  deleted_at: string;
  files: number;
  files_removed: number;
  files_failed: number;
  files_note: string;
}

/** "Election · TEST Governorship 2027 · deleted by Sola Super". */
export function tombstoneTitle(t: Tombstone): string {
  return `${t.kind === "day" ? "Election day" : "Election"} · ${t.name}${t.is_test ? " (test)" : ""}`;
}
