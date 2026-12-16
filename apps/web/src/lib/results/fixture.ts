/**
 * Built-in sample summary used only while GET /results/summary is not
 * available (404). Same shape as the API. TEST names; agent-reported.
 */
import { fixtureElections } from "../election-day/fixture.ts";
import {
  areaOf,
  type AreaRow,
  type Coverage,
  type GroupLevel,
  type Grouping,
  type PuRow,
  type ResultsSummary,
  type StatusCounts,
  type Where,
} from "./summary.ts";

const PARTIES = [
  { code: "ADC", name: "African Democratic Congress" },
  { code: "APC", name: "All Progressives Congress" },
  { code: "LP", name: "Labour Party" },
  { code: "NDC", name: "National Democratic Congress" },
  { code: "PDP", name: "Peoples Democratic Party" },
  { code: "OTHERS", name: "All other parties" },
];

const STATUS_LABEL: Record<string, string> = {
  not_reported: "Not reported",
  awaiting_check: "Awaiting check",
  flagged: "Flagged",
  checked: "Checked",
  rejected: "Rejected",
};
const CYCLE = ["checked", "checked", "awaiting_check", "flagged", "checked", "not_reported", "awaiting_check", "rejected"];

const LGAS = [
  { id: "fx-lga-1", code: "97", name: "TEST LGA North", wards: ["TEST Ward Hill", "TEST Ward Market"] },
  { id: "fx-lga-2", code: "98", name: "TEST LGA Alpha", wards: ["TEST Ward Alpha One", "TEST Ward Alpha Two"] },
  { id: "fx-lga-3", code: "99", name: "TEST LGA Beta", wards: ["TEST Ward Beta One"] },
];

/** Roll-ups over the sample LGAs (indexes into LGAS). */
const GROUPS: Record<GroupLevel, Array<Grouping & { lgas: number[] }>> = {
  senatorial_district: [
    { id: "fx-sd-north", code: "N", name: "TEST Plateau North", lgas: [0] },
    { id: "fx-sd-south", code: "S", name: "TEST Plateau South", lgas: [1, 2] },
  ],
  federal_constituency: [
    { id: "fx-fc-1", code: "01", name: "TEST North Federal Constituency", lgas: [0] },
    { id: "fx-fc-2", code: "02", name: "TEST Alpha/Beta Federal Constituency", lgas: [1, 2] },
  ],
};

/** GET /senatorial-districts or /federal-constituencies, sample version. */
export function fixtureGroupings(level: GroupLevel): Grouping[] {
  return GROUPS[level].map(({ id, code, name }) => ({ id, code, name }));
}

/** Each sample election gets its own figures, so switching visibly changes them. */
function electionShift(electionId: string | null | undefined): number {
  return Math.max(0, fixtureElections().findIndex((e) => e.id === electionId)) * 3;
}

function pus(lgaIdx: number, wardIdx: number, shift = 0): PuRow[] {
  const lga = LGAS[lgaIdx];
  return Array.from({ length: 6 }, (_, i) => {
    const seed = lgaIdx * 31 + wardIdx * 7 + i + shift;
    const status = CYCLE[seed % CYCLE.length];
    const code = `31-${lga.code}-${String(wardIdx + 1).padStart(2, "0")}-${String(i + 1).padStart(3, "0")}`;
    const reported = status !== "not_reported";
    const totals: Record<string, number> = {};
    if (reported) {
      const v = [12 + (seed % 9), 80 + ((seed * 13) % 60), 9 + (seed % 5), 4 + (seed % 3), 110 + ((seed * 17) % 70), 6 + (seed % 4)];
      PARTIES.forEach((p, k) => (totals[p.code] = v[k]));
    }
    const partySum = Object.values(totals).reduce((a, b) => a + b, 0);
    const mismatch = seed % 4 === 1;
    const counts = reported && status !== "rejected";
    return {
      level: "pu",
      code,
      name: `TEST PU ${lga.wards[wardIdx]} ${String.fromCharCode(65 + i)}`,
      status,
      status_label: STATUS_LABEL[status],
      result_id: reported ? `fx-result-${code}` : null,
      version_number: reported ? (seed % 11 === 0 ? 2 : 1) : null,
      totals,
      // Like the API: a row's figures count only when the result counts (not rejected).
      total_valid_votes: counts ? partySum : 0,
      // Some sample sheets have a line 7 that differs from their party figures.
      sheet_valid_votes: counts ? partySum + (mismatch ? 4 : 0) : 0,
      sheet_total_mismatches: counts && mismatch ? 1 : 0,
    };
  });
}

function roll(rows: PuRow[]): {
  coverage: Coverage;
  statuses: StatusCounts;
  totals: Record<string, number>;
  total_valid_votes: number;
  sheet_valid_votes: number;
  sheet_total_mismatches: number;
} {
  const statuses: StatusCounts = { not_reported: 0, awaiting_check: 0, flagged: 0, checked: 0, rejected: 0 };
  const totals: Record<string, number> = Object.fromEntries(PARTIES.map((p) => [p.code, 0]));
  const counted: PuRow[] = [];
  for (const r of rows) {
    statuses[r.status as keyof StatusCounts] += 1;
    if (r.status === "not_reported" || r.status === "rejected") continue;
    counted.push(r);
    for (const p of PARTIES) totals[p.code] += r.totals[p.code] ?? 0;
  }
  return {
    coverage: { polling_units: rows.length, reported: rows.length - statuses.not_reported, counted: counted.length },
    statuses,
    totals,
    total_valid_votes: Object.values(totals).reduce((a, b) => a + b, 0),
    sheet_valid_votes: counted.reduce((n, r) => n + r.sheet_valid_votes, 0),
    sheet_total_mismatches: counted.reduce((n, r) => n + r.sheet_total_mismatches, 0),
  };
}

function areaRow(level: "lga" | "ward", id: string, code: string, name: string, rows: PuRow[]): AreaRow {
  return { level, id, code, name, ...roll(rows) };
}

export function fixtureSummary(where: Where): ResultsSummary {
  const election = fixtureElections().find((e) => e.id === where.election);
  const shift = electionShift(where.election);
  const base = {
    as_of: new Date().toISOString(),
    election: election ? { id: election.id, name: election.label } : { id: "fixture", name: "TEST Plateau Governorship 2027" },
    parties: PARTIES,
  };
  const lgaPus = (li: number) => LGAS[li].wards.flatMap((_, wi) => pus(li, wi, shift));
  const lgaRow = (li: number) => areaRow("lga", LGAS[li].id, LGAS[li].code, LGAS[li].name, lgaPus(li));
  const area = areaOf(where);

  const wardMatch = area.level === "ward" ? where.ward?.match(/^fx-ward-(\d)-(\d)$/) : null;
  if (wardMatch) {
    const [li, wi] = [Number(wardMatch[1]), Number(wardMatch[2])];
    const rows = pus(li, wi, shift);
    return { ...base, area: { level: "ward", id: where.ward!, code: String(wi + 1).padStart(2, "0"), name: LGAS[li].wards[wi] }, ...roll(rows), children: rows };
  }
  const li = area.level === "lga" ? LGAS.findIndex((l) => l.id === where.lga) : -1;
  if (li >= 0) {
    const lga = LGAS[li];
    const children = lga.wards.map((w, wi) => areaRow("ward", `fx-ward-${li}-${wi}`, String(wi + 1).padStart(2, "0"), w, pus(li, wi, shift)));
    return { ...base, area: { level: "lga", id: lga.id, code: lga.code, name: lga.name }, ...roll(lgaPus(li)), children };
  }
  if (area.level === "senatorial_district" || area.level === "federal_constituency") {
    const group = GROUPS[area.level].find((g) => g.id === area.id);
    if (group) {
      return {
        ...base,
        area: { level: area.level, id: group.id, code: group.code, name: group.name },
        ...roll(group.lgas.flatMap(lgaPus)),
        children: group.lgas.map(lgaRow),
      };
    }
  }
  const all = LGAS.flatMap((_, i) => lgaPus(i));
  return { ...base, area: { level: "state", id: null, code: "31", name: "Plateau" }, ...roll(all), children: LGAS.map((_, i) => lgaRow(i)) };
}

/** LGA names for the breadcrumb when the fixture is in use. */
export const FIXTURE_LGAS = LGAS.map((l) => ({ id: l.id, name: l.name }));
