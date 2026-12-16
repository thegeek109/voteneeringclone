import assert from "node:assert/strict";
import { test } from "node:test";
import {
  electionHeading,
  formView,
  nextUnsent,
  onlyForm,
  tabStatus,
  todaysForms,
  type DayElection,
} from "../src/lib/election-day/day.ts";

const election = (id: string, type: string, short: string, area: string | null, more: Partial<DayElection> = {}): DayElection => ({
  id, type, label: `${short} 2027`, status: "not_sent", result_id: null, version_number: null, on_day: true,
  election_date: "2027-01-16", short_label: short, area_name: area, ...more,
});

const senate = election("s", "senate", "Senate", "PLATEAU NORTH");
const pres = election("p", "presidential", "Presidential", "Nigeria");
const reps = election("r", "house_of_reps", "House of Reps", "JOS NORTH/BASSA");

test("the header names the election and its area", () => {
  assert.equal(electionHeading(senate), "Senate · Plateau North");
  assert.equal(electionHeading(pres), "Presidential · Nigeria");
  assert.equal(electionHeading(reps), "House of Reps · Jos North/Bassa");
  assert.equal(electionHeading({ ...senate, area_name: null }), "Senate");
  assert.equal(electionHeading({ type: "senate", label: "Senate 2027" }), "Senate");
});

test("one election today: no tabs, straight to its form", () => {
  const one = [formView(senate, [])];
  assert.equal(onlyForm(one)?.election.id, "s");
  // An earlier election the phone still holds is not a second tab.
  const withEarlier = [formView(senate, []), formView(election("old", "governorship", "Governorship", "PLATEAU",
    { on_day: false }), [])];
  assert.equal(onlyForm(withEarlier)?.election.id, "s");
  assert.deepEqual(todaysForms(withEarlier).map((f) => f.election.id), ["s"]);
});

test("several elections: one tab each, with the status in words", () => {
  const forms = [
    formView(pres, []),
    formView({ ...senate, status: "awaiting_check", result_id: "x", version_number: 1 }, []),
    formView({ ...reps, status: "rejected", result_id: "y", version_number: 1 }, []),
  ];
  assert.equal(onlyForm(forms), null);
  assert.deepEqual(forms.map((f) => tabStatus(f).label), ["Not sent", "Sent", "Needs a fix"]);
  assert.equal(tabStatus(formView({ ...pres, status: "flagged", result_id: "z", version_number: 1 }, [])).label, "Needs a fix");
});

test("after a send, the next election not sent yet (after it, then from the top)", () => {
  const forms = [formView(pres, []), formView(senate, []), formView(reps, [])];
  assert.equal(nextUnsent(forms, "p")?.election.id, "s");
  assert.equal(nextUnsent(forms, "r")?.election.id, "p");
  const done = [formView({ ...pres, status: "checked", result_id: "a", version_number: 1 }, []), formView(senate, []),
    formView({ ...reps, status: "awaiting_check", result_id: "b", version_number: 1 }, [])];
  assert.equal(nextUnsent(done, "s"), null);
  assert.equal(nextUnsent([formView(senate, [])], "s"), null);
});
