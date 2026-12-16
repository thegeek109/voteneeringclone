import assert from "node:assert/strict";
import { test } from "node:test";
import { areaSearchReady, lgaLabel, lgaSearchPath } from "../src/lib/areas/search.ts";

test("an LGA picker asks the API from 2 letters, at most 20, and always shows the state", () => {
  assert.equal(areaSearchReady("j"), false);
  assert.equal(areaSearchReady(" jo "), true);
  assert.equal(lgaSearchPath(" Jos South "), "/lgas?q=Jos%20South&limit=20");
  const title = (s: string) => s.toLowerCase().replace(/\b\w/g, (c) => c.toUpperCase());
  // Surulere is in Lagos and in Oyo: the state tells them apart.
  assert.equal(lgaLabel({ name: "SURULERE", state_name: "OYO" }, title), "Surulere · Oyo");
  assert.equal(lgaLabel({ name: "JOS SOUTH" }, title), "Jos South");
});
