import assert from "node:assert/strict";
import { test } from "node:test";
import { isPuCodeShaped, PU_CODE_PATTERN } from "../src/lib/format/pu-code.ts";

test("the PU code box accepts the form it shows, and the 031- form", () => {
  assert.equal(isPuCodeShaped("31-12-02-006"), true);
  assert.equal(isPuCodeShaped("031-12-02-006"), true);
});

test("it refuses codes without leading zeros, other separators or extra text", () => {
  for (const bad of ["31-12-2-6", "31-5-1-1", "31/12/02/006", "31 12 02 006", "3112020006", "31-12-02-006x", "0031-12-02-006"]) {
    assert.equal(isPuCodeShaped(bad), false, bad);
  }
});

test("the pattern compiles the way browsers compile `pattern` (v flag)", () => {
  assert.doesNotThrow(() => new RegExp(`^(?:${PU_CODE_PATTERN})$`, "v"));
});
