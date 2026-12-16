import assert from "node:assert/strict";
import test from "node:test";

import {
  agentTone,
  AGENT_TYPES,
  areaCodeProblem,
  attentionOrder,
  coalitionAgentsPath,
  collationHref,
  collationPath,
  comparisonTone,
  coverageLine,
  gap,
  matches,
  noLevelNote,
  parseAgentType,
  showCounts,
  statusTone,
  sumsLine,
  tiles,
  type CollationRow,
} from "../src/lib/collation/collation.ts";
import { FIELD_KEYS, ownChecks, type FieldValues } from "../src/lib/ec8a/checks.ts";
import { coalitionHeading, coalitionSheetsLine, isCoalitionAgent } from "../src/lib/election-day/coalition.ts";
import { isCoalitionDay, needsCheckIn, sheetForm, sheetName } from "../src/lib/election-day/day.ts";
import { currentItem, menuFor } from "../src/lib/room/menu.ts";

function row(over: Partial<CollationRow> = {}): CollationRow {
  return {
    level: "ward", code: "31-12-02", name: "GARKAWA CENTRAL", lga_name: "MIKANG", polling_units: 3, pu_reported: 2,
    status: "awaiting_check", status_label: "Awaiting check", result_id: "r1", version_number: 1,
    received_at: "2027-02-06T17:00:00Z", findings: [], photo_id: "p1", photo_state: "ok", agent_name: "Bisi",
    agent_phone: "+2348031230001", sent_by: "Bisi",
    lines: [{ key: "PDP", label: "PDP", reported: 60, pu_sum: 60, differs: false }],
    comparison: "partial", comparison_label: "Same as the polling units so far (2 of 3 in)", ...over,
  };
}

test("the pages keep the election, state and (ward page) LGA in their address", () => {
  assert.equal(collationPath("ward", "e1", "31", "12"), "/collation-results?election=e1&level=ward&state=31&lga=12");
  assert.equal(collationPath("lga", "e1", "31", "12"), "/collation-results?election=e1&level=lga&state=31");
  assert.equal(collationHref("ward", "e1"), "/room/ward-results?election=e1");
  assert.equal(collationHref("lga", "e1", "031"), "/room/lga-results?election=e1&state=031");
});

test("every status and comparison has a tone and keeps its words; a difference is amber, never alert red", () => {
  assert.equal(statusTone("flagged"), "flag");
  assert.equal(statusTone("awaiting_check"), "wait");
  assert.equal(statusTone("not_reported"), "none");
  assert.equal(comparisonTone("differs"), "flag");
  assert.equal(comparisonTone("matches"), "ok");
  assert.equal(comparisonTone("partial"), "wait");
});

test("the filter and its counts; differences come first", () => {
  const rows = [
    row({ code: "a", name: "A", status: "not_reported", comparison: "not_reported" }),
    row({ code: "b", name: "B", comparison: "differs" }),
    row({ code: "c", name: "C", status: "flagged" }),
    row({ code: "d", name: "D" }),
  ];
  assert.deepEqual(showCounts(rows), { all: 4, sent: 3, not_sent: 1, differs: 1, flagged: 1 });
  assert.ok(matches(rows[0], "not_sent") && !matches(rows[0], "sent"));
  assert.deepEqual(attentionOrder(rows).map((r) => r.code), ["b", "c", "d", "a"]);
});

test("the gap is the sheet minus the polling units' sum, with a real minus sign", () => {
  assert.equal(gap({ reported: 31, pu_sum: 30 }), "+1");
  assert.equal(gap({ reported: 0, pu_sum: 1 }), "−1");
  assert.equal(gap({ reported: 60, pu_sum: 60 }), "0");
  assert.equal(gap({ reported: null, pu_sum: 60 }), null);
  assert.equal(gap({ reported: 12_000, pu_sum: 0 }), "+12,000");
});

test("totals say how many polling units the sums cover", () => {
  assert.equal(coverageLine({ pu_reported: 2, polling_units: 3 }), "2 of 3 polling units have an approved result");
  assert.equal(coverageLine({ pu_reported: 0, polling_units: 1 }), "0 of 1 polling unit have an approved result");
  assert.match(sumsLine({ pu_reported: 1240, polling_units: 4989 }), /1,240 of 4,989 polling units \(approved results only, each counted once/);
  const t = tiles("lga", { areas: 17, with_agent: 15, reported: 9, flagged: 2, differs: 1, polling_units: 4989, pu_reported: 1240 });
  assert.deepEqual(t.map((x) => [x.label, x.value, x.note]), [
    ["Local governments with a sheet", 9, "of 17 local governments"],
    ["Coalition agents", 15, "2 local governments without one"],
    ["Differ from polling units", 1, "a figure is not the polling units' sum"],
    ["Flagged sheets", 2, "waiting for a person to check"],
  ]);
  assert.equal(t[2].tone, "flag");
});

test("the Agents screen: three types, polling unit by default", () => {
  assert.deepEqual(AGENT_TYPES.map((t) => t.label), ["Polling unit", "Ward coalition", "Local government coalition"]);
  assert.equal(parseAgentType(null), "polling_unit");
  assert.equal(parseAgentType("ward"), "ward");
  assert.equal(parseAgentType("state"), "polling_unit");
  assert.equal(coalitionAgentsPath("ward", "d1", " bisi ", 2), "/coalition-agents?level=ward&day=d1&q=bisi&page=2");
  assert.equal(coalitionAgentsPath("lga", null), "/coalition-agents?level=lga");
  assert.equal(agentTone("all_sent"), "ok");
  assert.equal(agentTone("no_pin"), "flag");
});

test("area codes are text: a ward is 31-12-02, an LGA 31-12 (leading zeros kept)", () => {
  assert.equal(areaCodeProblem("ward", "31-12-02"), null);
  assert.equal(areaCodeProblem("ward", "031-12-02"), null);
  assert.equal(areaCodeProblem("lga", "31-05"), null);
  assert.equal(areaCodeProblem("ward", "31-12"), "Enter a ward code like 31-12-02.");
  assert.equal(areaCodeProblem("lga", "31-5"), "Enter a local government code like 31-12.");
});

test("the menu lists Ward results and Local government results for staff, not for the legal team", () => {
  const monitor = menuFor("coordinator").find((g) => g.name === "Monitor")!.items.map((i) => i.label);
  assert.deepEqual(monitor, ["Overview", "Results", "Ward results", "Local government results", "Review queue", "Wrong uploads"]);
  assert.ok(!menuFor("legal").flatMap((g) => g.items).some((i) => i.label.includes("Ward")));
  assert.equal(currentItem(menuFor("admin"), "/room/ward-results"), "ward-results");
  assert.equal(currentItem(menuFor("admin"), "/room/lga-results"), "lga-results");
});

test("the phone: a coalition agent's day has no check-in and names its sheet", () => {
  const ward = { agent_type: "ward" as const, collation: { level: "ward" as const, form: "EC8B", form_title: "Ward collation sheet",
    code: "31-12-02", name: "GARKAWA CENTRAL", lga_name: "MIKANG", state_name: "PLATEAU" } };
  assert.ok(isCoalitionDay(ward) && !needsCheckIn(ward));
  assert.equal(sheetForm(ward), "EC8B");
  assert.equal(sheetName(ward), "Ward collation sheet (EC8B)");
  // A polling-unit agent's day, and an older server that sends no type: unchanged.
  for (const pu of [{ agent_type: "polling_unit" as const, collation: null }, {}]) {
    assert.ok(!isCoalitionDay(pu) && needsCheckIn(pu));
    assert.equal(sheetForm(pu), "EC8A");
    assert.equal(sheetName(pu), "result sheet (EC8A)");
  }
  assert.ok(isCoalitionAgent({ role: "agent", agent_type: "lga" }));
  assert.ok(!isCoalitionAgent({ role: "agent" }) && !isCoalitionAgent({ role: "admin", agent_type: "ward" }));
  const area = { ...ward.collation, level: "lga" as const, form: "EC8C", form_title: "Local government collation sheet",
                 code: "31-12", name: "MIKANG" };
  assert.equal(coalitionHeading({ agent_type: "lga", area }), "Mikang LGA");
  assert.equal(coalitionHeading({ agent_type: "ward", area: null }), "No ward yet");
  assert.equal(coalitionSheetsLine(area, ["Governorship"]),
    "You send the local government collation sheet (EC8C) for Governorship.");
  assert.equal(coalitionSheetsLine(ward.collation, ["Governorship", "State House of Assembly"]),
    "You send the ward collation sheet (EC8B) for Governorship and State House of Assembly.");
});

test("the phone's party-sum check on a collation sheet is the server's (same code and words)", () => {
  // Only total valid votes besides the parties: every other EC8A line is empty.
  const fields = Object.fromEntries(FIELD_KEYS.map((k) => [k, null])) as FieldValues;
  const parties = { ADC: 5, APC: 30, LP: 3, NDC: 1, PDP: 60, OTHERS: 1 };
  const bad = ownChecks({ fields: { ...fields, valid: 150 }, parties });
  assert.deepEqual(bad.map((f) => [f.code, f.message]), [
    ["C1_PARTY_SUM", "The party figures add up to 100, but total valid votes is 150."],
  ]);
  assert.deepEqual(ownChecks({ fields: { ...fields, valid: 100 }, parties }), []);
});

test("State House of Assembly has no LGA level: the LGA page says so in words, no figures asked for", () => {
  assert.match(noLevelNote("lga", "state_assembly", "State House of Assembly")!, /^State House of Assembly has no local government level/);
  assert.equal(noLevelNote("lga", "governorship", "Governorship"), null);
  assert.equal(noLevelNote("ward", "state_assembly", "State House of Assembly"), null);
});
