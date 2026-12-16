import assert from "node:assert/strict";
import { test } from "node:test";
import {
  FOLLOW_UPS,
  WARD_FILTERS,
  followUpEmpty,
  followUpPath,
  followUpTitle,
  onList,
} from "../src/lib/agents/follow-up.ts";

test("the three follow-up lists, and the ward filter with All agents first", () => {
  assert.deepEqual(FOLLOW_UPS.map((f) => f.label), [
    "Not reached in the last 2 hours",
    "Never called",
    "Wrong number",
  ]);
  assert.deepEqual(WARD_FILTERS.map((f) => f.id), ["all", "not_reached_2h", "never_called", "wrong_number"]);
});

test("a list asks the server for the election's agents in the area, along its path", () => {
  const lga = new URL(`http://x/api/v1${followUpPath("e1", ["zone:z", "senatorial_district:sd", "lga:L"], "never_called")}`);
  assert.equal(lga.pathname, "/api/v1/agents");
  assert.equal(lga.searchParams.get("election"), "e1");
  assert.deepEqual(lga.searchParams.getAll("within"), ["zone:z", "senatorial_district:sd", "lga:L"]);
  assert.deepEqual([lga.searchParams.get("call"), lga.searchParams.get("assigned"), lga.searchParams.get("active"),
    lga.searchParams.get("limit")], ["never_called", "true", "true", "50"]);
  const ward = new URL(`http://x${followUpPath("e2", ["state:s", "state_constituency:c", "ward:W"], "not_reached_2h",
    { limit: 500, offset: 100 })}`);
  assert.deepEqual(ward.searchParams.getAll("within"), ["state:s", "state_constituency:c", "ward:W"]);
  assert.equal(ward.searchParams.get("limit"), "500");
  assert.equal(ward.searchParams.get("offset"), "100");
});

test("the ward table keeps only the agents the server put on the list, in its own order", () => {
  const rows = [{ agent: { id: "a" } }, { agent: { id: "b" } }, { agent: { id: "c" } }];
  assert.deepEqual(onList(rows, new Set(["c", "a"])).map((r) => r.agent.id), ["a", "c"]);
  assert.deepEqual(onList(rows, new Set()), []);
  assert.equal(onList(rows, null), rows);
});

test("titles and empty lists say what they mean", () => {
  assert.equal(followUpTitle("never_called", 1), "Never called · 1 agent");
  assert.equal(followUpTitle("wrong_number", 1200, (n) => n.toLocaleString("en-US")), "Wrong number · 1,200 agents");
  assert.equal(followUpEmpty("not_reached_2h"), "Every agent here who has been called was reached in the last 2 hours.");
  assert.equal(followUpEmpty("wrong_number"), "No agent here has a number marked wrong.");
});
