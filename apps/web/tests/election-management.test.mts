import assert from "node:assert/strict";
import test from "node:test";

import {
  countLines,
  defaultPartySource,
  deleteHeadline,
  deleteProblem,
  filesText,
  previewText,
  statesChoice,
  tombstoneTitle,
  type DeletePlan,
  type ElectionCounts,
  type PathLevel,
  type Tombstone,
} from "../src/lib/elections/elections.ts";

const GOV_PATH: PathLevel[] = ["nigeria", "state", "lga", "ward", "polling_unit"].map((level) => ({ level, label: level }));
const SHA_PATH: PathLevel[] = ["nigeria", "state", "state_constituency", "ward", "polling_unit"].map((level) => ({ level, label: level }));

const counts: ElectionCounts = {
  election_id: "e1", areas: 1, left_out: 0, not_contested: 2, polling_units: 4989, polling_unit_agents: 1883,
  ward_agents: 207, lga_agents: 17, results: 12, collation_results: 3, photos: 15, received: true,
  party_lock: "The party list is locked.", tracked_lock: null,
};

test("counts say what the election covers and what has arrived, coalition levels only on its path", () => {
  assert.deepEqual(countLines(counts, GOV_PATH).map((l) => [l.label, l.value]), [
    ["Polling units covered", 4989],
    ["Polling-unit agents", 1883],
    ["Ward coalition agents", 207],
    ["Local government coalition agents", 17],
    ["Polling-unit results received", 12],
    ["Collation sheets received", 3],
    ["Photos received", 15],
  ]);
  // State House of Assembly has no LGA level: no LGA agents line.
  assert.ok(!countLines(counts, SHA_PATH).some((l) => l.label.startsWith("Local government")));
});

test("the party list is copied by default from the latest real day that has one", () => {
  const days = [
    { id: "jan", date: "2027-01-16", is_test: false, parties: [{ code: "A", name: "A", ballot_order: 1 }] },
    { id: "feb", date: "2027-02-06", is_test: false, parties: [{ code: "A", name: "A", ballot_order: 1 }] },
    { id: "test", date: "2027-03-01", is_test: true, parties: [{ code: "A", name: "A", ballot_order: 1 }] },
    { id: "empty", date: "2027-04-01", is_test: false, parties: [] },
  ];
  assert.equal(defaultPartySource(days)?.id, "feb");
  assert.equal(defaultPartySource(days, "feb")?.id, "jan");
  assert.equal(defaultPartySource([]), null);
});

test("states may be chosen for any test election, and for a real Governorship or Assembly election only", () => {
  assert.equal(statesChoice("presidential", true), "any");
  assert.equal(statesChoice("governorship", false), "states");
  assert.equal(statesChoice("state_assembly", false), "states");
  assert.equal(statesChoice("senate", false), null);
  assert.equal(statesChoice("", true), null);
});

test("the preview says what the election covers in words", () => {
  assert.equal(
    previewText({ name: "Governorship 2027", areas: 1, left_out: 27, not_contested: 9, polling_units: 4989 }, "states"),
    "Governorship 2027 covers 1 state and 4,989 polling units (27 left out; 9 with no election that day).",
  );
  assert.equal(
    previewText({ name: "Senate", areas: 109, left_out: 0, not_contested: 0, polling_units: 176844 }, "senatorial districts"),
    "Senate covers 109 senatorial districts and 176,844 polling units.",
  );
});

const plan: DeletePlan = {
  kind: "election", id: "e1", name: "TEST Governorship 2027", is_test: true, blocker: null,
  lines: [{ key: "results", label: "polling-unit results", count: 2 }], elections: [], files: 3, kept: [],
};

test("delete needs the exact name and a reason, and nothing blocking it", () => {
  assert.equal(deleteProblem(plan, "TEST Governorship 2027", "rehearsal over"), null);
  assert.match(deleteProblem(plan, "test governorship 2027", "rehearsal over")!, /Type the election's name exactly/);
  assert.equal(deleteProblem(plan, "TEST Governorship 2027", " a "), "Say why it is being deleted.");
  const live = { ...plan, blocker: "Its election day is in progress." };
  assert.equal(deleteProblem(live, "TEST Governorship 2027", "rehearsal over"), "Its election day is in progress.");
});

test("the dialog leads with the consequence, and says what happens to the files", () => {
  assert.equal(deleteHeadline(plan),
    "This permanently deletes the election “TEST Governorship 2027” (a test) and everything sent for it. It cannot be undone.");
  const day = { ...plan, kind: "day" as const, name: "TEST Rehearsal", elections: [{ id: "a", name: "x", blocker: null }, { id: "b", name: "y", blocker: null }] };
  assert.match(deleteHeadline(day), /the election day “TEST Rehearsal” and its 2 elections/);
  assert.equal(filesText(0), "No stored files.");
  assert.equal(filesText(1), "1 stored photo and INEC image are removed from storage right after the deletion.");
});

test("a deletion record names what was deleted", () => {
  const t = { kind: "day", name: "TEST Rehearsal", is_test: true } as Tombstone;
  assert.equal(tombstoneTitle(t), "Election day · TEST Rehearsal (test)");
  assert.equal(tombstoneTitle({ ...t, kind: "election", name: "Senate 2027", is_test: false }), "Election · Senate 2027");
});
