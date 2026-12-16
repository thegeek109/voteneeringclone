/**
 * Review screens (spec 6, 7, 8.4): PU detail, the review queue and review
 * actions. Types match the API (GET /results, GET /results/{id},
 * GET /polling-units/{code}). Every figure is agent-reported; OCR readings are
 * a separate block, labelled as read by the system, never the agent's figures.
 * Reviewers never edit figures.
 *
 * Relative imports only: the Node test runner loads this file directly.
 */
import type { CallRecord } from "../calls/calls.ts";
import { FIELD_KEYS, partyKey, type FieldKey } from "../ec8a/checks.ts";
import { parseResultStatus, STATUS_META, type ResultStatus } from "../domain/status.ts";

// --- API shapes ---------------------------------------------------------------------

export type FindingKind = "check_failed" | "red_flag" | "ocr_difference" | "info";

export interface Finding {
  code: string;
  kind: FindingKind | string;
  fields: string[];
  message: string;
  details: Record<string, unknown>;
  related_pu_code: string | null;
}

export interface FindingDecision {
  decision: "fine" | "escalate";
  label: string;
  note: string | null;
  by: string;
  at: string;
}

export interface StaffFinding extends Finding {
  needs_human: boolean;
  decision: FindingDecision | null;
}

export interface Version {
  id: string;
  version_number: number;
  status: string;
  status_label: string;
  figures_source: string;
  figures: { fields: Record<string, number>; parties: Array<{ code: string; votes: number }> };
  sn: string | null;
  photo_id: string | null;
  ocr_reading_id: string | null;
  findings: Finding[];
  submitted_by: string;
  submitted_at: string;
  received_at: string;
  change_reason: string | null;
  on_ended_assignment: boolean;
  /** "agent", or "room_correction" (then submitted_by is the staff user and change_reason their reason). Older servers: missing. */
  source?: "agent" | "room_correction" | string;
  source_label?: string;
}

export interface OcrReading {
  id: string;
  source: "ocr";
  label: string;
  model: string;
  model_version: string;
  read_at: string;
  fields: Record<string, number | null>;
  parties: Array<{ code: string; votes: number | null }>;
  table_total: number | null;
  sn: string | null;
  pu_code: string | null;
  unsure: string[];
}

export type ReviewActionKey = "checked" | "rejected" | "reopen" | "finding_fine" | "finding_escalate";

export interface Review {
  id: string;
  version_id: string;
  version_number: number;
  action: ReviewActionKey;
  action_label: string;
  finding_code: string | null;
  note: string | null;
  status_before: string;
  status_after: string;
  by: string;
  by_role: string;
  at: string;
}

export interface AuditEntry {
  at: string;
  action: string;
  by: string;
  details: Record<string, unknown>;
}

export interface Actions {
  check: boolean;
  reject: boolean;
  reopen: boolean;
  review_findings: boolean;
  /** Change the figures (a new version from the room). Older servers: missing. */
  edit?: boolean;
  publish?: boolean;
  unpublish?: boolean;
}

export interface LiveState {
  published: boolean;
  published_at: string | null;
  published_by: string | null;
  label: string;
}

export interface AreaRef {
  id: string;
  code: string;
  name: string;
}

export interface StaffResult {
  id: string;
  pu_code: string;
  pu_name: string;
  status: string;
  status_label: string;
  figures_source: string;
  notice: string;
  current_version: Version;
  versions: Version[];
  election_id: string;
  ward: AreaRef;
  lga: AreaRef;
  registered_voters_held: number | null;
  current_findings: StaffFinding[];
  ocr: OcrReading | null;
  reviewed_by: string | null;
  reviewed_at: string | null;
  /** Codes of findings a re-check added after the reviewer acted (the status stayed). */
  new_findings_since_check: string[];
  reviews: Review[];
  audit: AuditEntry[];
  can: Actions;
  /** Whether the live site shows it (older servers: missing). */
  live?: LiveState | null;
}

export interface PuDetail {
  code: string;
  name: string;
  ward: AreaRef;
  lga: AreaRef;
  registered_voters_held: number | null;
  election_date: string;
  selected_election_id: string;
  /** The polling unit's state (for the breadcrumb). */
  state?: AreaRef | null;
  agent: {
    id: string;
    name: string;
    phone: string | null;
    assigned_at: string;
    phone_may_be_wrong: boolean;
    last_call: CallRecord | null;
  } | null;
  /** Calls about this PU, newest first (at most 10). */
  calls: CallRecord[];
  check_in: {
    agent: string;
    at: string;
    received_at: string;
    position: string;
    position_note: string;
    distance_m: number | null;
    taps: Array<{ kind: string; label: string; at: string; received_at: string }>;
  } | null;
  elections: Array<{
    id: string;
    name: string;
    election_type: string;
    status: string;
    status_label: string;
    result: StaffResult | null;
    /** The polling unit votes in this election (older servers: missing, read as yes). */
    in_election?: boolean;
  }>;
  figures_source: string;
  notice: string;
  /** Incidents reported at this polling unit on the day, worst first. */
  incidents?: PuIncident[];
}

export interface PuIncident {
  id: string;
  ref: string;
  kind: "report" | "danger";
  title: string;
  severity: string;
  severity_label: string;
  status: "open" | "handling" | "resolved";
  status_label: string;
  description: string | null;
  agent: string;
  received_at: string;
  time_text: string;
  handled_by: string | null;
  photos: number;
  is_test: boolean;
}

export interface QueueItem {
  result_id: string;
  version_id: string;
  version_number: number;
  pu_code: string;
  pu_name: string;
  ward: string;
  lga: string;
  agent: string;
  status: string;
  status_label: string;
  received_at: string;
  red_flags: number;
  flags: Array<{ code: string; kind: string; message: string; decision: "fine" | "escalate" | null }>;
  /** Findings a re-check added after the reviewer acted (the status stayed). */
  new_findings_since_check?: string[];
  /** Notes that the sheet's header could not be checked (older servers: missing). */
  sheet_notes?: Array<{ code: string; kind: string; message: string }>;
  figures_source: string;
}

export interface Queue {
  election_id: string;
  total: number;
  page: number;
  page_size: number;
  counts: Record<"awaiting_check" | "flagged" | "checked" | "rejected" | "red_flags", number> & {
    /** Reviewed results a re-check has added findings to since (older servers: missing). */
    new_since_check?: number;
    /** Results whose sheet header could not be checked (older servers: missing). */
    sheet_not_verified?: number;
  };
  items: QueueItem[];
  notice: string;
}

export interface Reviewed {
  review: Review;
  result: StaffResult;
}

// --- EC8A order and labels ----------------------------------------------------------------

/** The eight numbered fields as printed on Form EC8A. */
export const FIELD_LABELS: Record<FieldKey, string> = {
  registered: "Voters on the register",
  accredited: "Accredited voters",
  issued: "Ballot papers issued",
  unused: "Unused ballot papers",
  spoiled: "Spoiled ballot papers",
  rejected: "Rejected ballots",
  valid: "Total valid votes",
  used: "Total used ballot papers",
};

export interface ComparisonRow {
  /** "1".."8" for the numbered fields, "" for party rows. */
  number: string;
  key: string;
  label: string;
  agent: number | null;
  ocr: number | null;
  /** The system was unsure of its reading. */
  unsure: boolean;
  /** The system read a figure and it differs from the agent's. */
  differs: boolean;
}

function row(number: string, key: string, label: string, agent: number | null, ocr: OcrReading | null, ocrValue: number | null | undefined): ComparisonRow {
  const read = ocrValue ?? null;
  return {
    number,
    key,
    label,
    agent,
    ocr: read,
    unsure: Boolean(ocr?.unsure.includes(key)),
    differs: ocr !== null && read !== null && agent !== null && read !== agent,
  };
}

/** The agent's figures in EC8A order (8 fields, then parties), each beside the OCR reading. */
export function comparisonRows(version: Version, ocr: OcrReading | null, partyNames: Record<string, string> = {}): {
  fields: ComparisonRow[];
  parties: ComparisonRow[];
} {
  const fields = FIELD_KEYS.map((k, i) =>
    row(String(i + 1), k, FIELD_LABELS[k], version.figures.fields[k] ?? null, ocr, ocr?.fields[k]),
  );
  const ocrParties = new Map((ocr?.parties ?? []).map((p) => [p.code, p.votes]));
  const parties = version.figures.parties.map((p) =>
    row("", partyKey(p.code), partyNames[p.code] ?? partyLabel(p.code), p.votes, ocr, ocrParties.get(p.code)),
  );
  return { fields, parties };
}

export function partyLabel(code: string): string {
  return code === "OTHERS" ? "All other parties" : code;
}

/** "1 Register, 2 Accredited" for a finding's fields. */
export function fieldNames(fields: string[]): string {
  return fields
    .map((f) => {
      const i = (FIELD_KEYS as readonly string[]).indexOf(f);
      if (i >= 0) return `${i + 1} ${FIELD_LABELS[f as FieldKey]}`;
      if (f.startsWith("party:")) return partyLabel(f.slice(6));
      return f;
    })
    .join(", ");
}

// --- Findings ----------------------------------------------------------------------------------

export const KIND_LABEL: Record<string, string> = {
  red_flag: "Red flag",
  check_failed: "Check failed",
  ocr_difference: "Differs from the system's reading",
  info: "Note",
};

const KIND_ORDER: Record<string, number> = { red_flag: 0, check_failed: 1, ocr_difference: 2, info: 3 };

/** Red flags first, then failed checks, OCR differences, notes. */
export function sortFindings<T extends { kind: string }>(findings: T[]): T[] {
  return [...findings].sort((a, b) => (KIND_ORDER[a.kind] ?? 9) - (KIND_ORDER[b.kind] ?? 9));
}

/**
 * Notes that the sheet's header (polling unit code, election) could not be
 * checked: the photo was not read, the code boxes could not be read, or the
 * title does not say which election. Notes only, never a flag on their own.
 * The same codes as SHEET_NOT_VERIFIED_CODES in the API's checks.
 */
export const SHEET_NOT_VERIFIED_CODES = ["C8_PU_CODE_UNREAD", "C8_ELECTION_TYPE_UNREAD", "SHEET_NOT_READ"] as const;
export const SHEET_NOT_VERIFIED_LABEL = "Sheet not verified";

export function isSheetNote(f: { code: string }): boolean {
  return (SHEET_NOT_VERIFIED_CODES as readonly string[]).includes(f.code);
}

/** The badge text for a finding: its kind, or "Sheet not verified". */
export function findingLabel(f: { code: string; kind: string }): string {
  return isSheetNote(f) ? SHEET_NOT_VERIFIED_LABEL : KIND_LABEL[f.kind] ?? f.kind;
}

export function kindTone(kind: string): "danger" | "warning" | "none" {
  return kind === "red_flag" ? "danger" : kind === "info" ? "none" : "warning";
}

// --- Statuses -------------------------------------------------------------------------------------

/** Detail screens say "Checked"; dashboards say "Confirmed" (STATUS_META). */
export function statusBadge(status: string, label?: string): { label: string; className: string } {
  const key = parseResultStatus(status);
  return {
    label: label || (key ? STATUS_META[key].label : status),
    className: key ? STATUS_META[key].badgeClassName : STATUS_META.not_reported.badgeClassName,
  };
}

// --- Review actions ---------------------------------------------------------------------------------

/** Set reasons for a rejection (the note is still required). */
export const REJECT_REASONS = [
  "The photo is not a result sheet",
  "The photo is too blurry or cut off to read",
  "This is the sheet for a different polling unit",
  "The figures are not from the sheet",
  "Duplicate of a result already sent",
  "Other (explain below)",
] as const;

export const MAX_REASON = 500;

/** The reason sent to the API: the chosen set reason (if any) and the note. */
export function rejectionReason(choice: string | null, note: string): string {
  const n = note.trim().replace(/\s+/g, " ");
  if (!choice || choice.startsWith("Other")) return n;
  return n ? `${choice}. ${n}` : choice;
}

/** Why the dialog's Confirm button is off, or null when it may be pressed. */
export function reasonProblem(action: "rejected" | "reopen", choice: string | null, note: string): string | null {
  if (action === "rejected" && !choice) return "Choose why you are rejecting it.";
  if (!note.trim()) return action === "rejected" ? "Add a note for the agent and the log." : "Say why you are reopening it.";
  if (rejectionReason(choice, note).length > MAX_REASON) return `Keep it under ${MAX_REASON} characters.`;
  return null;
}

const AUDIT_LABEL: Record<string, string> = {
  "result.submitted": "Agent sent the result",
  "result.corrected": "Agent sent a correction",
  "result.rechecked": "Checks ran again",
  "result.accepted_on_ended_assignment": "Accepted from the agent's previous polling unit",
  "result.checked": "Marked checked",
  "result.rejected": "Rejected",
  "result.reopened": "Reopened",
  "result.finding_reviewed": "Flag reviewed",
  "result.room_corrected": "Corrected by the situation room",
  "result.published": "Published on the live site",
  "result.published_area": "Published with its ward or LGA",
  "result.unpublished": "Taken off the live site",
  "result.new_findings_since_check": "New findings since check",
  "result.viewed": "Opened in the room",
  "photo.registered": "Photo registered",
  "photo.stored": "Photo received",
  "photo.viewed": "Photo viewed",
  "photo.hash_mismatch": "Photo did not match its fingerprint",
  "photo.missing": "Photo file missing from storage",
  "photo.restored": "Photo file back in storage",
};

export function auditLabel(action: string): string {
  return AUDIT_LABEL[action] ?? action;
}

// --- Links ------------------------------------------------------------------------------------------

export function puHref(code: string, election?: string | null): string {
  const q = new URLSearchParams({ code });
  if (election) q.set("election", election);
  return `/room/pu?${q.toString()}`;
}

export type QueueView = "needs_review" | "flagged" | "awaiting_check" | "checked" | "rejected" | "all";

export const QUEUE_VIEWS: Array<{ key: QueueView; label: string }> = [
  { key: "needs_review", label: "Needs a person" },
  { key: "flagged", label: "Flagged" },
  { key: "awaiting_check", label: "Awaiting check" },
  { key: "checked", label: "Checked" },
  { key: "rejected", label: "Rejected" },
  { key: "all", label: "All" },
];

export function parseQueueView(raw: string | null): QueueView {
  return QUEUE_VIEWS.some((v) => v.key === raw) ? (raw as QueueView) : "needs_review";
}

/** GET /results path for the queue's filters. */
export function queuePath(f: {
  election?: string | null;
  view: QueueView;
  redFlags: boolean;
  /** Only reviewed results with findings added since the review (any status). */
  newSinceCheck?: boolean;
  /** Only results whose sheet header could not be checked. */
  sheetNotVerified?: boolean;
  lga?: string | null;
  ward?: string | null;
  page?: number;
}): string {
  const q = new URLSearchParams();
  if (f.election) q.set("election", f.election);
  if (f.newSinceCheck) {
    // Reviewed results are Checked or Rejected: the status tabs do not apply.
    q.set("new_since_check", "true");
    if (f.redFlags) q.set("red_flags", "true");
    if (f.sheetNotVerified) q.set("sheet_not_verified", "true");
    if (f.page && f.page > 1) q.set("page", String(f.page));
    return `/results?${q.toString()}`;
  }
  const statuses: Record<QueueView, ResultStatus[] | null> = {
    needs_review: ["flagged", "awaiting_check"],
    flagged: ["flagged"],
    awaiting_check: ["awaiting_check"],
    checked: ["checked"],
    rejected: ["rejected"],
    all: null,
  };
  const s = statuses[f.view];
  if (s) q.set("status", s.join(","));
  if (f.redFlags) q.set("red_flags", "true");
  if (f.sheetNotVerified) q.set("sheet_not_verified", "true");
  if (f.lga) q.set("lga", f.lga);
  if (f.ward) q.set("ward", f.ward);
  if (f.page && f.page > 1) q.set("page", String(f.page));
  return `/results?${q.toString()}`;
}

/** The queue page's own URL (what the filters write to the address bar). */
export function queueHref(f: {
  election?: string | null;
  view: QueueView;
  redFlags: boolean;
  newSinceCheck?: boolean;
  sheetNotVerified?: boolean;
  lga?: string | null;
  ward?: string | null;
  page?: number;
}): string {
  const q = new URLSearchParams();
  if (f.election) q.set("election", f.election);
  if (f.view !== "needs_review") q.set("view", f.view);
  if (f.lga) q.set("lga", f.lga);
  if (f.ward) q.set("ward", f.ward);
  if (f.redFlags) q.set("red_flags", "1");
  if (f.newSinceCheck) q.set("new", "1");
  if (f.sheetNotVerified) q.set("sheet", "1");
  if (f.page && f.page > 1) q.set("page", String(f.page));
  const s = q.toString();
  return s ? `/room/flags?${s}` : "/room/flags";
}

/** "12 min", "1 h 04" since the result arrived. */
export function waitingFor(iso: string, nowMs: number): string {
  const t = Date.parse(iso);
  if (!Number.isFinite(t)) return "—";
  const minutes = Math.max(0, Math.floor((nowMs - t) / 60000));
  if (minutes < 60) return `${minutes} min`;
  const h = Math.floor(minutes / 60);
  return h < 48 ? `${h} h ${String(minutes % 60).padStart(2, "0")}` : `${Math.floor(h / 24)} d`;
}

// --- Room corrections and publishing -------------------------------------------------------------

export const ROOM_CORRECTED_LABEL = "Corrected by situation room";

export function isRoomCorrection(v: Pick<Version, "source">): boolean {
  return v.source === "room_correction";
}

/** "Corrected by situation room · Ada Musa · 6 Feb 2027, 14:02", or null for an agent's version. */
export function correctedNote(v: Version, formatAt: (iso: string) => string): string | null {
  if (!isRoomCorrection(v)) return null;
  return `${v.source_label || ROOM_CORRECTED_LABEL} · ${v.submitted_by} · ${formatAt(v.received_at)}`;
}

/** The newest version the agent sent (the original under a room correction). */
export function latestAgentVersion(r: Pick<StaffResult, "versions">): Version | null {
  const own = r.versions.filter((v) => !isRoomCorrection(v));
  return own.length ? own.reduce((a, b) => (b.version_number > a.version_number ? b : a)) : null;
}

/** The edit screen's boxes: text so the room can clear and retype them. */
export interface EditDraft {
  fields: Record<string, string>;
  parties: Record<string, string>;
  sn: string;
  reason: string;
}

export function draftFrom(v: Version): EditDraft {
  return {
    fields: Object.fromEntries(FIELD_KEYS.map((k) => [k, v.figures.fields[k] == null ? "" : String(v.figures.fields[k])])),
    parties: Object.fromEntries(v.figures.parties.map((p) => [p.code, String(p.votes)])),
    sn: v.sn ?? "",
    reason: "",
  };
}

/** A box's whole number, or null while it is empty or not a figure. */
export function boxValue(raw: string): number | null {
  const t = raw.trim();
  if (!/^\d{1,7}$/.test(t)) return null;
  const n = Number(t);
  return n <= 1_000_000 ? n : null;
}

/** Keys of boxes that differ from the version being edited. */
export function changedKeys(v: Version, d: EditDraft): string[] {
  const out: string[] = [];
  for (const k of FIELD_KEYS) if (boxValue(d.fields[k] ?? "") !== (v.figures.fields[k] ?? null)) out.push(k);
  for (const p of v.figures.parties) if (boxValue(d.parties[p.code] ?? "") !== p.votes) out.push(partyKey(p.code));
  if (d.sn.trim() !== (v.sn ?? "")) out.push("sn");
  return out;
}

/** Why Save is off, or null when it may be pressed. Failed checks never block. */
export function editProblem(v: Version, d: EditDraft): string | null {
  const bad = [...FIELD_KEYS.map((k) => d.fields[k] ?? ""), ...v.figures.parties.map((p) => d.parties[p.code] ?? "")].some(
    (raw) => boxValue(raw) === null,
  );
  if (bad) return "Every box needs a whole number from 0 to 1,000,000.";
  if (changedKeys(v, d).length === 0) return "Nothing has changed yet.";
  if (!d.reason.trim()) return "Say why you are changing the figures.";
  if (d.reason.trim().length > MAX_REASON) return `Keep the reason under ${MAX_REASON} characters.`;
  return null;
}

/** The POST /results/{id}/room-correction body. Call only when editProblem is null. */
export function editBody(v: Version, d: EditDraft, idempotencyKey: string) {
  return {
    version_id: v.id,
    idempotency_key: idempotencyKey,
    fields: Object.fromEntries(FIELD_KEYS.map((k) => [k, boxValue(d.fields[k] ?? "")])),
    parties: Object.fromEntries(v.figures.parties.map((p) => [p.code, boxValue(d.parties[p.code] ?? "")])),
    sn: d.sn.trim() || null,
    reason: d.reason.trim().replace(/\s+/g, " "),
  };
}

/** Who may edit a result's figures: admins and super admins only (spec 8.21,
 * changed 15 Dec 2026). The API refuses everyone else; coordinators approve. */
export function mayEditResults(role: string): boolean {
  return role === "admin" || role === "super_admin";
}

export function editHref(resultId: string): string {
  return `/room/flags/edit?result=${encodeURIComponent(resultId)}`;
}

export interface AreaPublish {
  election_id: string;
  area_level: "ward" | "lga";
  area_id: string;
  area_name: string;
  /** Approved results in the area. */
  approved: number;
  /** Approved results not yet on the live site (what Publish all would publish). */
  unpublished: number;
  published_now: number;
}

export function areaPublishPath(election: string, level: "ward" | "lga", area: string): string {
  return `/results-publishing/area?${new URLSearchParams({ election, level, area }).toString()}`;
}
