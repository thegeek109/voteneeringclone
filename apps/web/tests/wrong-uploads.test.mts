import assert from "node:assert/strict";
import { test } from "node:test";
import { menuFor } from "../src/lib/room/menu.ts";
import { OUTCOME_FILTERS, outcomeTone, parseOutcome, wrongUploadsHref, wrongUploadsPath } from "../src/lib/calls/wrong-uploads.ts";

test("the API path and the page address carry the filters", () => {
  assert.equal(wrongUploadsPath({ election: "e1" }), "/sheet-warnings?election=e1");
  assert.equal(wrongUploadsPath({ election: "e1", lga: "l1", outcome: "sent_anyway", page: 2 }),
    "/sheet-warnings?election=e1&lga=l1&outcome=sent_anyway&page=2");
  assert.equal(wrongUploadsHref({ election: null, outcome: "none", page: 1 }), "/room/wrong-uploads?outcome=none");
  assert.equal(wrongUploadsHref({ election: null }), "/room/wrong-uploads");
});

test("outcomes: only known ones, all four plus All, sent anyway stands out", () => {
  assert.equal(parseOutcome("left"), "left");
  assert.equal(parseOutcome("nonsense"), null);
  assert.deepEqual(OUTCOME_FILTERS.map((f) => f.key), [null, "sent_anyway", "retook", "left", "none"]);
  assert.equal(outcomeTone("sent_anyway"), "warning");
  assert.equal(outcomeTone("retook"), "ok");
  assert.equal(outcomeTone(null), "none");
});

test("Wrong uploads is in Monitor for coordinators and admins, never for the legal team", () => {
  for (const role of ["coordinator", "admin", "super_admin"] as const) {
    const monitor = menuFor(role).find((g) => g.name === "Monitor");
    assert.ok(monitor?.items.some((i) => i.href === "/room/wrong-uploads"), role);
  }
  assert.ok(!menuFor("legal").flatMap((g) => g.items).some((i) => i.href === "/room/wrong-uploads"));
});
