/**
 * INEC comparison, escalations and the legal desk: shapes from the API
 * (apps/api/app/api/v1/inec.py) and the rules the screens share.
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type ComparisonStatus =
  | "not_on_irev"
  | "no_agent_result"
  | "irev_unclear"
  | "reading_irev"
  | "leader_changes"
  | "differs"
  | "match";

export type Show =
  | "attention"
  | "leader_changes"
  | "differs"
  | "irev_unclear"
  | "reading_irev"
  | "not_on_irev"
  | "no_agent_result"
  | "match"
  | "explained"
  | "escalated"
  | "all";

export type EscalationStatus = "new" | "seen" | "handling" | "closed";
export type Urgency = "act_now" | "for_record";
export type EscShow = "open" | "act_now" | "handling" | "closed" | "all";

export interface ElectionRef {
  id: string;
  name: string;
  date: string;
}

export interface PuRef {
  code: string;
  name: string;
  ward_name: string;
  lga_name: string;
}

export interface EscalationRef {
  id: string;
  case: string;
  urgency: Urgency;
  urgency_label: string;
  status: EscalationStatus;
  status_label: string;
}

export interface ComparisonRow {
  polling_unit: PuRef;
  status: ComparisonStatus;
  status_label: string;
  explained: boolean;
  escalation: EscalationRef | null;
  summary: string;
  differing_lines: number;
  max_difference: number;
  parties: Record<string, { agent: number | null; irev: number | null }>;
  is_test_data: boolean;
  status_changed_at: string;
}

export interface PartyTotal {
  code: string;
  label: string;
  agent: number;
  irev: number;
}

export interface ComparisonList {
  election: ElectionRef;
  show: Show;
  counts: Record<Show, number>;
  coverage: {
    polling_units: number;
    compared: number;
    match: number;
    needs_a_person: number;
    leader_changes: number;
    reading_irev: number;
    not_on_irev: number;
    no_agent_result: number;
  };
  totals: { units: number; parties: PartyTotal[] };
  items: ComparisonRow[];
  total: number;
  page: number;
  page_size: number;
  test_data: boolean;
  notice: string;
  test_data_notice: string;
}

export interface Line {
  kind: "sn" | "field" | "party" | "table_total";
  key: string;
  label: string;
  number: number | null;
  agent: number | string | null;
  irev: number | string | null;
  differs: boolean;
  difference: number | null;
  missing: boolean;
  unsure: boolean;
  /** Typed by hand and marked "can't read". */
  cant_read?: boolean;
}

export interface PuComparison {
  election: ElectionRef;
  polling_unit: PuRef;
  status: ComparisonStatus | null;
  status_label: string;
  summary: string;
  lines: Line[];
  /** Every line in EC8A order, nothing filled in: the "Type IReV figures" form. */
  form_lines: Line[];
  differing_lines: number;
  leader_agent: string[];
  leader_irev: string[];
  explained: { reason: string; by: string; at: string } | null;
  escalations: EscalationRef[];
  agent: {
    version_number: number;
    received_at: string;
    photo_id: string | null;
    photo_sha256: string | null;
    photo_received_at: string | null;
    agent_name: string | null;
    /** Staff only; the API leaves it out for the legal team. */
    agent_phone?: string | null;
  } | null;
  document: {
    id: string;
    source_url: string;
    inec_uploaded_at: string | null;
    found_at: string;
    sha256: string;
    content_type: string;
    status: string;
    is_test_data: boolean;
  } | null;
  earlier_documents: number;
  reading: {
    id: string;
    number: number;
    source: "ocr" | "typed";
    by: string;
    at: string;
    unsure: string[];
    note: string | null;
    is_test_data: boolean;
  } | null;
  read_pending: boolean;
  timeline: Array<{ at: string; kind: string; text: string }>;
  can: { act: boolean; change_escalations: boolean };
  is_test_data: boolean;
  notice: string;
  test_data_notice: string;
}

export interface Escalation {
  id: string;
  case: string;
  election: ElectionRef;
  polling_unit: PuRef;
  urgency: Urgency;
  urgency_label: string;
  reason: string;
  status: EscalationStatus;
  status_label: string;
  by: string;
  at: string;
  handled_by: string | null;
  closing_note: string | null;
  comparison_status: ComparisonStatus | null;
  comparison_status_label: string | null;
  comparison_summary: string | null;
  current_status: ComparisonStatus | null;
  current_status_label: string | null;
  current_summary: string | null;
  explained: boolean;
  /** The unit's agent. The legal team gets the name only (escalated units). */
  agent_name: string | null;
  /** Staff only; the API leaves it out for the legal team. */
  agent_phone?: string | null;
  created: boolean;
}

export interface EscalationList {
  election: ElectionRef;
  show: EscShow;
  counts: Record<EscShow | "new" | "seen", number>;
  items: Escalation[];
  notice: string;
}

/** Colour family for a status chip. Every chip also carries its text label. */
export type Tone = "danger" | "flag" | "wait" | "none" | "ok" | "explained";

export const STATUS_LABEL: Record<ComparisonStatus, string> = {
  leader_changes: "Leader changes",
  differs: "Differs",
  irev_unclear: "IReV image unclear",
  reading_irev: "Reading INEC's image",
  not_on_irev: "Not on IReV yet",
  no_agent_result: "No agent result",
  match: "Match",
};

/** "Leader changes" is danger red; every other difference is amber. */
export function statusTone(status: ComparisonStatus | null, explained = false): Tone {
  if (explained) return "explained";
  switch (status) {
    case "leader_changes":
      return "danger";
    case "differs":
    case "irev_unclear":
      return "flag";
    case "not_on_irev":
      return "wait";
    case "reading_irev":
      // Neutral: the system is still reading; nothing to look at yet.
      return "none";
    case "match":
      return "ok";
    default:
      return "none";
  }
}

export const FILTERS: Array<{ id: Show; label: string }> = [
  { id: "attention", label: "Needs a person" },
  { id: "leader_changes", label: "Leader changes" },
  { id: "differs", label: "Differs" },
  { id: "irev_unclear", label: "IReV image unclear" },
  { id: "reading_irev", label: "Reading INEC's image" },
  { id: "not_on_irev", label: "Not on IReV yet" },
  { id: "no_agent_result", label: "No agent result" },
  { id: "match", label: "Match" },
  { id: "explained", label: "Explained" },
  { id: "escalated", label: "Escalated" },
];

export const LEGEND: Array<{ status: ComparisonStatus | "explained" | "escalated"; label: string; text: string }> = [
  { status: "leader_changes", label: "Leader changes", text: "The party in front is different on IReV. Check first." },
  { status: "differs", label: "Differs", text: "At least one figure or the S/N is different, even by 1." },
  { status: "irev_unclear", label: "IReV image unclear", text: "The system could not read INEC's image well enough. A person reads it." },
  { status: "reading_irev", label: "Reading INEC's image", text: "INEC's image is stored and the system is reading it. Not a flag." },
  { status: "not_on_irev", label: "Not on IReV yet", text: "Our agent has sent; INEC has not published this unit." },
  { status: "no_agent_result", label: "No agent result", text: "On IReV, but no current result from our agent." },
  { status: "match", label: "Match", text: "Every figure and the S/N agree." },
  { status: "explained", label: "Explained", text: "A reviewer checked the difference and recorded why. Cleared if either side changes." },
  { status: "escalated", label: "Escalated", text: "Sent to the legal team. Can sit alongside any status." },
];

export function isShow(value: string | null | undefined): value is Show {
  return FILTERS.some((f) => f.id === value) || value === "all";
}

export const ESC_FILTERS: Array<{ id: EscShow; label: string }> = [
  { id: "open", label: "Open" },
  { id: "act_now", label: "Act now" },
  { id: "handling", label: "Being handled" },
  { id: "closed", label: "Closed" },
  { id: "all", label: "All" },
];

export function isEscShow(value: string | null | undefined): value is EscShow {
  return ESC_FILTERS.some((f) => f.id === value);
}

export function escalationTone(status: EscalationStatus): Tone {
  return { new: "danger", seen: "wait", handling: "flag", closed: "ok" }[status] as Tone;
}

export function urgencyTone(urgency: Urgency): Tone {
  return urgency === "act_now" ? "danger" : "none";
}

/** What a legal-desk row offers next, by status. Closing always needs a note. */
export function nextMoves(status: EscalationStatus): Array<{ to: EscalationStatus; label: string; needsNote: boolean }> {
  switch (status) {
    case "new":
      return [
        { to: "handling", label: "I'm handling this", needsNote: false },
        { to: "seen", label: "Mark seen", needsNote: false },
      ];
    case "seen":
      return [{ to: "handling", label: "I'm handling this", needsNote: false }];
    case "handling":
      return [{ to: "closed", label: "Close case", needsNote: true }];
    case "closed":
      return [{ to: "handling", label: "Reopen", needsNote: true }];
  }
}

/** "+30", "−12", "0": IReV minus agent. */
export function signed(n: number | null | undefined): string {
  if (n === null || n === undefined) return "";
  if (n === 0) return "0";
  return `${n > 0 ? "+" : "−"}${Math.abs(n).toLocaleString("en-US")}`;
}

/** "48 · 18": agent, then IReV; a dash for a side that is missing. */
export function pair(agent: number | null | undefined, irev: number | null | undefined): string {
  const f = (v: number | null | undefined) => (v === null || v === undefined ? "—" : v.toLocaleString("en-US"));
  return `${f(agent)} · ${f(irev)}`;
}

/**
 * The two party columns on the list: the client's party (CLIENT_PARTY) and
 * its nearest rival by agent-reported votes; with no client party set, the
 * two parties with the most agent-reported votes.
 */
export function partyColumns(totals: PartyTotal[], own: string | null | undefined): string[] {
  const byVotes = totals.filter((p) => p.code !== "OTHERS").sort((a, b) => b.agent - a.agent);
  if (!own || !byVotes.some((p) => p.code === own)) return byVotes.slice(0, 2).map((p) => p.code);
  const rival = byVotes.find((p) => p.code !== own);
  return rival ? [own, rival.code] : [own];
}

/** The line's check label. A line not read or unsure says so; never colour alone. */
export function lineCheck(line: Line, typed: boolean): { label: string; tone: Tone } {
  if (line.missing) return { label: line.cant_read ? "Can't read" : "Not read", tone: "flag" };
  if (line.unsure && !typed) return { label: "Unsure", tone: "flag" };
  if (line.differs) return { label: "Differs", tone: "flag" };
  return { label: "Match", tone: "ok" };
}

export function comparisonHref(code: string, election?: string | null): string {
  const q = new URLSearchParams({ code });
  if (election) q.set("election", election);
  return `/room/inec/pu?${q.toString()}`;
}

export function listHref(show: Show, election?: string | null, page = 1): string {
  const q = new URLSearchParams();
  if (show !== "attention") q.set("show", show);
  if (election) q.set("election", election);
  if (page > 1) q.set("page", String(page));
  const s = q.toString();
  return `/room/inec${s ? `?${s}` : ""}`;
}

export function evidencePackUrl(code: string, election: string): string {
  return `/api/v1/inec/polling-units/${encodeURIComponent(code)}/evidence-pack?election=${encodeURIComponent(election)}`;
}

export const MAX_TEXT = 1000;

/** The reason a form cannot be sent yet, or null. */
export function textProblem(value: string, what: string): string | null {
  const t = value.trim();
  if (!t) return `Give ${what}.`;
  if (t.length > MAX_TEXT) return `Keep ${what} under ${MAX_TEXT} characters.`;
  return null;
}

/** Pages the legal team may open. Everything else in the room sends them to the legal desk. */
export const LEGAL_PAGES = ["/room/legal", "/room/incidents", "/room/inec", "/room/evidence"];

export function legalMayOpen(pathname: string): boolean {
  return LEGAL_PAGES.some((p) => pathname === p || pathname.startsWith(`${p}/`));
}

/** The key a line goes by in "can't read" (and unsure) lists. */
export function lineKey(line: Pick<Line, "kind" | "key">): string {
  return line.kind === "party" ? `party:${line.key}` : line.key;
}

/** The IReV fetcher's health (GET /inec/fetcher). */
export interface FetcherHealth {
  election_id: string;
  election_name: string;
  mapped: boolean;
  irev_election_id: string | null;
  irev_election_name: string | null;
  enabled: boolean;
  set_at: string | null;
  reachable: boolean | null;
  last_attempt_at: string | null;
  last_success_at: string | null;
  last_cycle_ms: number | null;
  wards_checked: number;
  pus_with_result: number;
  pus_published: number;
  documents_fetched: number;
  requests_made: number;
  last_error: string | null;
  last_error_at: string | null;
  paused_until: string | null;
  pause_reason: string | null;
  /** The admin's own pause switch (IReV's block-pause is paused_until). */
  paused_by_admin: boolean;
  admin_paused_at: string | null;
  admin_paused_by: string | null;
  admin_pause_note: string | null;
  fetch_every_minutes: number;
  max_requests_per_second: number;
  slow_pass_minutes: number;
  watch_states: Array<{ code: string; name: string }>;
  watch_wards: number;
  watch_wards_fresh: number;
  other_wards: number;
  other_wards_fresh: number;
  pus_posted: number;
}

/** One line for the panel: what the fetcher is doing, with a tone and a text label. */
export function fetcherState(h: FetcherHealth, nowMs: number): { label: string; tone: Tone; text: string } {
  if (!h.mapped) return { label: "Not set up", tone: "none", text: "No IReV election is set for this election, so nothing is fetched." };
  if (!h.enabled) return { label: "Off", tone: "none", text: "Fetching is off for this election." };
  if (h.paused_by_admin)
    return { label: "Paused by an admin", tone: "flag", text: `Nothing is fetched until an admin resumes it${h.admin_pause_note ? `: ${h.admin_pause_note}` : "."}` };
  if (h.paused_until && Date.parse(h.paused_until) > nowMs)
    return { label: "Stopped by IReV", tone: "danger", text: `IReV asked us to stop: ${h.pause_reason ?? "no reason given"}. We wait and try again later; we never work around a block.` };
  if (h.reachable === null) return { label: "Waiting", tone: "wait", text: "The first fetch has not run yet." };
  if (!h.reachable) return { label: "IReV not reachable", tone: "flag", text: h.last_error ?? "No answer from IReV." };
  if (h.last_error && (!h.last_success_at || (h.last_error_at && h.last_error_at > h.last_success_at)))
    return { label: "Reachable, last fetch had a problem", tone: "flag", text: h.last_error };
  const watched = h.watch_states.map((s) => s.name).join(", ") || "none";
  return {
    label: "IReV reachable",
    tone: "ok",
    text: `Watch states (${watched}) every ${h.fetch_every_minutes} min; the rest of the country about every ${h.slow_pass_minutes} min. At most ${h.max_requests_per_second} requests a second.`,
  };
}
