/**
 * "Wrong uploads" (spec 8.23): every "wrong sheet?" warning an agent's phone
 * showed before Send, for the room to follow up. GET /sheet-warnings.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type WrongUploadOutcome = "retook" | "sent_anyway" | "left";

export interface WrongUpload {
  id: string;
  shown_at: string;
  received_at: string;
  received_at_text: string;
  agent: { id: string; full_name: string; phone: string | null };
  polling_unit: { id: string; code: string; name: string; ward_name: string; lga_id: string; lga_name: string };
  sent_as: string | null;
  looked_like: string;
  looks_like: string[];
  sheet_pu_code: string | null;
  message: string;
  outcome: WrongUploadOutcome | null;
  outcome_label: string;
  outcome_at: string | null;
}

export interface WrongUploads {
  election_id: string;
  counts: { total: number; retook: number; sent_anyway: number; left: number; none: number };
  count: number;
  page: number;
  page_size: number;
  lgas: { id: string; name: string }[];
  items: WrongUpload[];
}

export type OutcomeFilter = WrongUploadOutcome | "none" | null;

/** The outcome filter's choices, in the order shown; null: every outcome. */
export const OUTCOME_FILTERS: { key: OutcomeFilter; label: string; count: keyof WrongUploads["counts"] }[] = [
  { key: null, label: "All", count: "total" },
  { key: "sent_anyway", label: "Sent anyway", count: "sent_anyway" },
  { key: "retook", label: "Retook the photo", count: "retook" },
  { key: "left", label: "Left the screen", count: "left" },
  { key: "none", label: "No answer yet", count: "none" },
];

export function parseOutcome(raw: string | null): OutcomeFilter {
  return raw === "retook" || raw === "sent_anyway" || raw === "left" || raw === "none" ? raw : null;
}

export interface WrongUploadsQuery {
  election: string | null;
  lga?: string | null;
  outcome?: OutcomeFilter;
  page?: number;
}

function query(q: WrongUploadsQuery): string {
  const s = new URLSearchParams();
  if (q.election) s.set("election", q.election);
  if (q.lga) s.set("lga", q.lga);
  if (q.outcome) s.set("outcome", q.outcome);
  if (q.page && q.page > 1) s.set("page", String(q.page));
  const text = s.toString();
  return text ? `?${text}` : "";
}

/** The API path. */
export function wrongUploadsPath(q: WrongUploadsQuery): string {
  return `/sheet-warnings${query(q)}`;
}

/** The page's own address with these filters. */
export function wrongUploadsHref(q: WrongUploadsQuery): string {
  return `/room/wrong-uploads${query(q)}`;
}

/** Badge tone per outcome: sent anyway needs a look; a retake is the good end. */
export function outcomeTone(outcome: WrongUploadOutcome | null): "warning" | "ok" | "none" {
  if (outcome === "sent_anyway") return "warning";
  if (outcome === "retook") return "ok";
  return "none";
}
