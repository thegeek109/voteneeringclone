import assert from "node:assert/strict";
import { test } from "node:test";
import { fixtureElections } from "../src/lib/election-day/fixture.ts";
import { pickElection, withElection } from "../src/lib/results/elections.ts";
import { fixtureGroupings, fixtureSummary } from "../src/lib/results/fixture.ts";
import {
  areaKey,
  areaKeyHref,
  areaOf,
  breadcrumb,
  childHref,
  coverageText,
  mismatchNote,
  ownLead,
  partyRows,
  puInTotals,
  puStatus,
  reportingPercent,
  reportingText,
  resultsHref,
  signed,
  statusCounts,
  summaryPath,
  type AreaRow,
  type PuRow,
} from "../src/lib/results/summary.ts";

const PARTIES = [
  { code: "ADC", name: "ADC" },
  { code: "APC", name: "APC" },
  { code: "PDP", name: "PDP" },
  { code: "OTHERS", name: "All other parties" },
];

test("coverage says how many polling units a total covers", () => {
  assert.equal(coverageText({ polling_units: 7000, reported: 1250, counted: 1200 }), "From 1,200 of 7,000 polling units");
  assert.equal(reportingText({ polling_units: 60, reported: 12, counted: 10 }), "12 of 60");
  assert.equal(coverageText({ polling_units: 0, reported: 0, counted: 0 }), "From 0 of 0 polling units");
});

test("reporting percent is safe with no polling units", () => {
  assert.equal(reportingPercent({ polling_units: 0, reported: 0, counted: 0 }), 0);
  assert.equal(reportingPercent({ polling_units: 3, reported: 1, counted: 1 }), 33);
});

test("parties keep the response's order, never a hard-coded one", () => {
  const rows = partyRows(PARTIES, { PDP: 300, APC: 100, OTHERS: 50 }, 450);
  assert.deepEqual(rows.map((r) => r.code), ["ADC", "APC", "PDP", "OTHERS"]);
  assert.deepEqual(rows.map((r) => r.votes), [0, 100, 300, 50]);
  assert.equal(rows[2].share, "66.6%");
  const reversed = partyRows([...PARTIES].reverse(), {}, 0);
  assert.deepEqual(reversed.map((r) => r.code), ["OTHERS", "PDP", "APC", "ADC"]);
  assert.equal(reversed[0].share, "—");
});

test("own lead is over the strongest other party", () => {
  const lead = ownLead(PARTIES, { PDP: 300, APC: 100, ADC: 120 }, "PDP");
  assert.equal(lead?.rival?.code, "ADC");
  assert.equal(lead?.lead, 180);
  assert.equal(ownLead([{ code: "APC", name: "APC" }], { APC: 1 }, "PDP"), null);
  assert.equal(signed(1204), "+1,204");
  assert.equal(signed(-87), "−87");
  assert.equal(signed(0), "0");
});

test("every status has a text label, in a fixed order", () => {
  const rows = statusCounts({ flagged: 2, checked: 5 });
  assert.deepEqual(rows.map((r) => r.label), ["Confirmed", "Awaiting check", "Flagged", "Rejected", "Not reported yet"]);
  assert.deepEqual(rows.map((r) => r.count), [5, 0, 2, 0, 0]);
  for (const r of rows) assert.ok(r.label.length > 0 && r.badgeClassName.length > 0);
});

test("a polling unit shows its dashboard label (Checked reads Confirmed), and an unknown status still has text", () => {
  const base = { level: "pu", code: "031-98-01-001", name: "X", result_id: null, version_number: null, totals: {}, total_valid_votes: 0 } as const;
  assert.equal(puStatus({ ...base, status: "flagged", status_label: "Flagged" } as PuRow).label, "Flagged");
  assert.equal(puStatus({ ...base, status: "checked", status_label: "" } as PuRow).label, "Confirmed");
  assert.equal(puStatus({ ...base, status: "mystery", status_label: "" } as PuRow).label, "mystery");
  assert.equal(puInTotals({ ...base, status: "checked", status_label: "" } as PuRow), true);
  assert.equal(puInTotals({ ...base, status: "flagged", status_label: "" } as PuRow), true);
  assert.equal(puInTotals({ ...base, status: "rejected", status_label: "" } as PuRow), false);
  assert.equal(puInTotals({ ...base, status: "not_reported", status_label: "" } as PuRow), false);
});

test("breadcrumb runs State › LGA › Ward with the last one current", () => {
  assert.deepEqual(breadcrumb("Plateau", {}), [{ label: "Plateau", href: null }]);
  assert.deepEqual(breadcrumb("Plateau", { lga: { id: "l1", name: "Jos North" } }), [
    { label: "Plateau", href: "/room/results" },
    { label: "Jos North", href: null },
  ]);
  assert.deepEqual(breadcrumb("Plateau", { lga: { id: "l1", name: "Jos North" }, ward: { id: "w1", name: "Tudun Wada" } }), [
    { label: "Plateau", href: "/room/results" },
    { label: "Jos North", href: "/room/results?lga=l1" },
    { label: "Tudun Wada", href: null },
  ]);
});

test("breadcrumb keeps the election and the roll-up the page came through", () => {
  const crumbs = breadcrumb("Plateau", {
    election: "e2",
    group: { level: "senatorial_district", id: "sd1", name: "Plateau North" },
    lga: { id: "l1", name: "Jos North" },
    ward: { id: "w1", name: "Tudun Wada" },
  });
  assert.deepEqual(crumbs, [
    { label: "Plateau", href: "/room/results?election=e2" },
    { label: "Plateau North", href: "/room/results?election=e2&senatorial_district=sd1" },
    { label: "Jos North", href: "/room/results?election=e2&senatorial_district=sd1&lga=l1" },
    { label: "Tudun Wada", href: null },
  ]);
});

test("links and API paths carry the election and area ids", () => {
  const lga = { level: "lga", id: "l 1" } as AreaRow;
  const ward = { level: "ward", id: "w1" } as AreaRow;
  assert.equal(childHref(lga, {}), "/room/results?lga=l%201");
  assert.equal(childHref(ward, { lga: "l1" }), "/room/results?lga=l1&ward=w1");
  assert.equal(childHref(lga, { election: "e1", federal_constituency: "fc1" }), "/room/results?election=e1&federal_constituency=fc1&lga=l%201");
  assert.equal(summaryPath({}), "/results/summary");
  assert.equal(summaryPath({ lga: "l1" }), "/results/summary?lga=l1");
  assert.equal(summaryPath({ lga: "l1", ward: "w1" }), "/results/summary?ward=w1");
  assert.equal(summaryPath({ election: "e1" }), "/results/summary?election=e1");
  assert.equal(summaryPath({ election: "e1", senatorial_district: "sd1" }), "/results/summary?election=e1&senatorial_district=sd1");
  assert.equal(summaryPath({ federal_constituency: "fc1" }), "/results/summary?federal_constituency=fc1");
  // The narrowest area wins; the roll-up only stays in the page's URL.
  assert.equal(summaryPath({ election: "e1", senatorial_district: "sd1", lga: "l1" }), "/results/summary?election=e1&lga=l1");
  assert.equal(resultsHref({ ward: "w1" }), "/room/results");
});

test("area selector values round-trip and keep the election", () => {
  assert.equal(areaKey({}), "state");
  assert.equal(areaKey({ lga: "l1", ward: "w1" }), "lga:l1");
  assert.equal(areaKey({ senatorial_district: "sd1" }), "senatorial_district:sd1");
  assert.equal(areaKey({ federal_constituency: "fc1", lga: "l2" }), "lga:l2");
  assert.equal(areaKeyHref("state", "e1"), "/room/results?election=e1");
  assert.equal(areaKeyHref("lga:l1", "e1"), "/room/results?election=e1&lga=l1");
  assert.equal(areaKeyHref("federal_constituency:fc1", null), "/room/results?federal_constituency=fc1");
  assert.equal(areaKeyHref("nonsense:x", "e1"), "/room/results?election=e1");
  assert.deepEqual(areaOf({ senatorial_district: "sd1" }), { level: "senatorial_district", id: "sd1" });
});

test("the election switcher picks from the URL, else the current election", () => {
  const list = fixtureElections(new Date("2027-01-10T12:00:00Z"));
  assert.equal(list.length, 5);
  assert.equal(pickElection(list, null)?.type, "presidential");
  assert.equal(pickElection(list, "fx-2027-senate")?.type, "senate");
  assert.equal(pickElection(list, "unknown")?.type, "presidential");
  assert.equal(pickElection([], "x"), null);
  assert.equal(pickElection(fixtureElections(new Date("2027-01-20T12:00:00Z")), null)?.type, "governorship");
  assert.equal(withElection("/room/results", "lga=l1&election=old", "e2"), "/room/results?lga=l1&election=e2");
});

test("the sample fixture keeps the contract: totals count each polling unit once", () => {
  const state = fixtureSummary({});
  assert.equal(state.area.level, "state");
  const lgas = state.children as AreaRow[];
  assert.equal(lgas.reduce((n, l) => n + l.coverage.polling_units, 0), state.coverage.polling_units);
  for (const p of state.parties) {
    assert.equal(lgas.reduce((n, l) => n + (l.totals[p.code] ?? 0), 0), state.totals[p.code]);
  }
  const ward = fixtureSummary({ ward: (fixtureSummary({ lga: lgas[0].id }).children[0] as AreaRow).id });
  assert.equal(ward.area.level, "ward");
  for (const pu of ward.children as PuRow[]) {
    assert.equal(typeof pu.code, "string");
    assert.match(pu.code, /^31-\d{2}-\d{2}-\d{3}$/); // the canonical form the API returns
  }
});

test("the sample fixture rolls LGAs up into districts and constituencies, per election", () => {
  const state = fixtureSummary({ election: "fx-2027-senate" });
  assert.equal(state.election.id, "fx-2027-senate");
  for (const level of ["senatorial_district", "federal_constituency"] as const) {
    const groups = fixtureGroupings(level);
    let pus = 0;
    for (const g of groups) {
      const s = fixtureSummary({ election: "fx-2027-senate", [level]: g.id });
      assert.equal(s.area.level, level);
      assert.equal(s.area.name, g.name);
      const lgas = s.children as AreaRow[];
      assert.ok(lgas.every((c) => c.level === "lga"));
      assert.equal(lgas.reduce((n, l) => n + l.coverage.polling_units, 0), s.coverage.polling_units);
      pus += s.coverage.polling_units;
    }
    // Every polling unit is in exactly one district and one constituency.
    assert.equal(pus, state.coverage.polling_units);
  }
  const other = fixtureSummary({ election: "fx-2027-presidential" });
  assert.notDeepEqual(other.totals, state.totals);
});

test("headline total is the party sum; sheet totals and mismatches add up at every level", () => {
  const check = (s: { totals: Record<string, number>; total_valid_votes: number; sheet_valid_votes: number;
                      sheet_total_mismatches: number; children: Array<{ sheet_valid_votes: number; sheet_total_mismatches: number }> }) => {
    assert.equal(s.total_valid_votes, Object.values(s.totals).reduce((a, b) => a + b, 0));
    assert.equal(s.children.reduce((n, c) => n + c.sheet_total_mismatches, 0), s.sheet_total_mismatches);
    assert.equal(s.children.reduce((n, c) => n + c.sheet_valid_votes, 0), s.sheet_valid_votes);
  };
  const state = fixtureSummary({});
  check(state);
  assert.ok(state.sheet_total_mismatches > 0, "the sample has at least one mismatched sheet");
  assert.equal(state.sheet_valid_votes - state.total_valid_votes, 4 * state.sheet_total_mismatches);
  for (const lga of state.children as AreaRow[]) {
    const l = fixtureSummary({ lga: lga.id });
    check(l);
    for (const ward of l.children as AreaRow[]) check(fixtureSummary({ ward: ward.id }));
  }
  check(fixtureSummary({ senatorial_district: "fx-sd-south" }));
});

test("the mismatch note is quiet and only there when needed", () => {
  assert.equal(mismatchNote(0), null);
  assert.equal(mismatchNote(undefined), null);
  assert.equal(mismatchNote(1), "1 sheet where the form's total differs from the party figures");
  assert.equal(mismatchNote(1204), "1,204 sheets where the form's total differs from the party figures");
});

test("no client party set: no lead line", () => {
  assert.equal(ownLead(PARTIES, { PDP: 300, APC: 100 }, null), null);
  assert.equal(ownLead(PARTIES, { PDP: 300, APC: 100 }, ""), null);
  assert.equal(ownLead(PARTIES, { PDP: 300, APC: 100 }, "XYZ"), null);
  assert.equal(ownLead(PARTIES, { PDP: 100, APC: 300 }, "APC")?.rival?.code, "PDP");
});
