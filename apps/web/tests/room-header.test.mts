import assert from "node:assert/strict";
import test from "node:test";

import { headerElection } from "../src/lib/results/elections.ts";

test("the room header names the current election and its date, from the server", () => {
  const list = [
    { id: "a", type: "presidential", label: "Presidential 2027", date: "2027-01-16", is_current: false },
    { id: "b", type: "governorship", label: "Plateau Governorship 2027", date: "2027-02-06", is_current: true },
  ];
  assert.equal(headerElection(list), "Plateau Governorship 2027 · Sat 6 Feb 2027");
  assert.equal(headerElection([{ ...list[0] }]), "No current election");
  assert.equal(headerElection(null), null);
});
