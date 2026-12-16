import assert from "node:assert/strict";
import { test } from "node:test";
import { arrivalLines } from "../src/lib/agents/arrival.ts";

test("an agent who arrived shows the time, then the taps", () => {
  assert.deepEqual(arrivalLines({ arrived_at: "2027-01-16T06:42:00Z", accreditation_started_at: "2027-01-16T06:55:00Z",
    voting_started_at: "2027-01-16T07:10:00Z" }).map((l) => l.text),
  ["Arrived 07:42", "Accreditation started 07:55", "Voting started 08:10"]);
});

test("not arrived once check-in has opened; nothing before", () => {
  assert.deepEqual(arrivalLines({ arrived_at: null, accreditation_started_at: null, voting_started_at: null }),
    [{ text: "Not arrived", arrived: false }]);
  assert.deepEqual(arrivalLines(null), []);
  assert.deepEqual(arrivalLines(undefined), []);
});
