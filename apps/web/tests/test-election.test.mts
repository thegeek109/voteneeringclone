import assert from "node:assert/strict";
import { test } from "node:test";
import { dayBody, irevTestConfirm, parseStates } from "../src/lib/elections/elections.ts";
import { electionHeading } from "../src/lib/election-day/day.ts";
import { pickElection as pickListed, shownTestElection } from "../src/lib/results/elections.ts";
import { dayOptionLabel, pickDay, pickElection, type ResultsDay } from "../src/lib/results/national.ts";

const tab = (id: string, more: { is_current?: boolean; is_test?: boolean } = {}) => ({
  id, name: id, type: "presidential", type_label: "Presidential", seat_label: "National", is_current: false, ...more,
});
// A test day comes first by date (2 Dec 2026), before the real days.
const TEST_DAY: ResultsDay = {
  id: "t", label: "TEST Rehearsal · Wed 2 Dec 2026", date: "2026-12-02", is_current: false, is_test: true,
  elections: [tab("test-pres", { is_test: true })],
};
const REAL_DAY: ResultsDay = {
  id: "d1", label: "Presidential & National Assembly · Sat 16 Jan 2027", date: "2027-01-16", is_current: false,
  elections: [tab("pres"), tab("senate")],
};

test("the room never falls back to a test day, even when it comes first", () => {
  assert.equal(pickDay([TEST_DAY, REAL_DAY], null)?.id, "d1");
  assert.equal(pickElection(pickDay([TEST_DAY, REAL_DAY], null), null)?.id, "pres");
  // Asked for by id, it opens.
  assert.equal(pickDay([TEST_DAY, REAL_DAY], "test-pres")?.id, "t");
  assert.equal(pickElection(TEST_DAY, "test-pres")?.id, "test-pres");
  // Chosen in the day dropdown, its first election.
  assert.equal(pickElection(TEST_DAY, null)?.id, "test-pres");
  // Only test days: nothing is opened by itself; the picker asks.
  assert.equal(pickDay([TEST_DAY], null), null);
});

test("the day dropdown says a test day is a test", () => {
  assert.equal(dayOptionLabel(TEST_DAY), "TEST Rehearsal · Wed 2 Dec 2026 (test, not real)");
  assert.equal(dayOptionLabel({ ...TEST_DAY, label: "Rehearsal · Wed 2 Dec 2026" }),
    "TEST Rehearsal · Wed 2 Dec 2026 (test, not real)");
  assert.equal(dayOptionLabel(REAL_DAY), REAL_DAY.label);
});

test("the room's election list skips test elections unless asked for, and the strip finds them", () => {
  const list = [
    { id: "t", type: "presidential", label: "TEST Presidential", date: "2026-12-02", is_current: false, is_test: true },
    { id: "r", type: "presidential", label: "Presidential 2027", date: "2027-01-16", is_current: false },
  ];
  assert.equal(pickListed(list, null)?.id, "r");
  assert.equal(pickListed(list, "t")?.id, "t");
  assert.equal(shownTestElection(list, "t")?.label, "TEST Presidential");
  assert.equal(shownTestElection(list, "r"), null);
  assert.equal(shownTestElection(list, null), null);
  assert.equal(shownTestElection(null, "t"), null);
});

test("the agent's header says TEST on a test election", () => {
  assert.equal(electionHeading({ type: "presidential", label: "TEST Presidential", short_label: "Presidential",
    area_name: "Nigeria", is_test: true }), "TEST Presidential · Nigeria");
  assert.equal(electionHeading({ type: "presidential", label: "Presidential 2027", short_label: "Presidential",
    area_name: "Nigeria" }), "Presidential · Nigeria");
});

test("Admin > Elections: the test tick, the states and the IReV confirm", () => {
  const body = { ...dayBody({ name: "Rehearsal", date: "2026-12-02", startsAt: "", lateAt: "", endsAt: "" }), is_test: true };
  assert.deepEqual(body, { name: "Rehearsal", date: "2026-12-02", is_test: true });
  assert.deepEqual(parseStates(" Plateau, Kano;Plateau\n31 "), ["Plateau", "Kano", "31"]);
  assert.deepEqual(parseStates(""), []);
  assert.match(irevTestConfirm("TEST Presidential", true), /never fetched unless you allow it/);
  assert.match(irevTestConfirm("TEST Presidential", false), /Stop fetching/);
});
