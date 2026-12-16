/**
 * Built-in sample election days, used only while the API does not have
 * GET /me/election-day or GET /elections yet (404). TEST names only.
 *
 * Day 1 (Sat 16 Jan 2027): Presidential, Senate, House of Reps.
 * Day 2 (Sat 6 Feb 2027): Governorship, State House of Assembly.
 */
import type { ElectionCopy } from "../outbox/types.ts";
import { ELECTION_TYPE_LABEL, NOT_SENT, type DayElection, type ElectionDay, type ElectionType } from "./day.ts";

export const DAY_1 = "2027-01-16";
export const DAY_2 = "2027-02-06";

/** GET /api/v1/elections: the staff list. */
export interface StaffElection {
  id: string;
  type: string;
  label: string;
  /** YYYY-MM-DD */
  date: string;
  is_current: boolean;
  /** A test election (synthetic data): labelled TEST everywhere, never the default. */
  is_test?: boolean;
}

const PLAN: Array<{ type: ElectionType; date: string }> = [
  { type: "presidential", date: DAY_1 },
  { type: "senate", date: DAY_1 },
  { type: "house_of_reps", date: DAY_1 },
  { type: "governorship", date: DAY_2 },
  { type: "state_assembly", date: DAY_2 },
];

export const fixtureElectionId = (type: ElectionType) => `fx-2027-${type}`;

/** Which sample day applies: day 1 until it is over, then day 2. */
export function fixtureDate(now: Date = new Date()): string {
  return now.toISOString().slice(0, 10) <= DAY_1 ? DAY_1 : DAY_2;
}

export function fixtureElections(now: Date = new Date()): StaffElection[] {
  const day = fixtureDate(now);
  const current = PLAN.find((p) => p.date === day)!.type;
  return PLAN.map((p) => ({
    id: fixtureElectionId(p.type),
    type: p.type,
    label: `TEST ${ELECTION_TYPE_LABEL[p.type]} 2027`,
    date: p.date,
    is_current: p.type === current,
  }));
}

export function fixtureElectionDay(now: Date = new Date()): ElectionDay {
  const date = fixtureDate(now);
  const elections: DayElection[] = PLAN.filter((p) => p.date === date).map((p) => ({
    id: fixtureElectionId(p.type),
    type: p.type,
    label: ELECTION_TYPE_LABEL[p.type],
    status: NOT_SENT,
    result_id: null,
    version_number: null,
  }));
  return { date, checked_in: false, elections };
}

/** The eight numbered EC8A fields, in form order. */
export const EC8A_FIELDS: ElectionCopy["fields"] = [
  { number: 1, key: "registered", label: "Voters on the register" },
  { number: 2, key: "accredited", label: "Accredited voters" },
  { number: 3, key: "issued", label: "Ballot papers issued" },
  { number: 4, key: "unused", label: "Unused ballot papers" },
  { number: 5, key: "spoiled", label: "Spoiled ballot papers" },
  { number: 6, key: "rejected", label: "Rejected ballots" },
  { number: 7, key: "valid", label: "Total valid votes" },
  { number: 8, key: "used", label: "Total used ballot papers" },
];

const SAMPLE_PARTIES: ElectionCopy["result_parties"] = [
  { code: "ADC", name: "African Democratic Congress" },
  { code: "APC", name: "All Progressives Congress" },
  { code: "LP", name: "Labour Party" },
  { code: "NDC", name: "National Democratic Congress" },
  { code: "PDP", name: "Peoples Democratic Party" },
  { code: "OTHERS", name: "All other parties" },
];

/**
 * A sample form set-up for one of the sample day's elections, built on the
 * current election's real set-up when the phone has it (same fields, parties,
 * photo rules and polling unit). Marked sample: never sent.
 */
export function sampleElectionCopy(base: ElectionCopy | null, election: DayElection, puCode: string | null): ElectionCopy {
  return {
    id: election.id,
    name: election.label,
    sample: true,
    settings: base?.settings ?? { photo_max_bytes: 20_000_000, photo_max_long_edge_px: 4000, allow_no_photo: false },
    photo_content_types: base?.photo_content_types ?? ["image/jpeg"],
    fields: base?.fields ?? EC8A_FIELDS,
    result_parties: base?.result_parties ?? SAMPLE_PARTIES,
    polling_unit: base?.polling_unit ?? (puCode ? { code: puCode } : null),
  };
}
