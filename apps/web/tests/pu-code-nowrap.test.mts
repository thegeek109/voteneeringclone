import assert from "node:assert/strict";
import { test } from "node:test";
import { splitPuCodes } from "../src/lib/format/pu-code.ts";

const codes = (s: string) => splitPuCodes(s).filter((p) => p.code).map((p) => p.text);

test("PU codes inside server text are found so they can be kept on one line", () => {
  assert.deepEqual(splitPuCodes("Musa Bello at 19-21-01-012 · Chedi"), [
    { code: false, text: "Musa Bello at " },
    { code: true, text: "19-21-01-012" },
    { code: false, text: " · Chedi" },
  ]);
  assert.deepEqual(codes("From 031-12-02-006 to 31-12-02-007."), ["031-12-02-006", "31-12-02-007"]);
  assert.deepEqual(splitPuCodes("19-21-01-012"), [{ code: true, text: "19-21-01-012" }]);
});

test("text with no PU code is left whole; longer number runs are not codes", () => {
  assert.deepEqual(splitPuCodes("Amina Bello · phone ending 4567"), [{ code: false, text: "Amina Bello · phone ending 4567" }]);
  assert.deepEqual(codes("1-19-21-01-012 and 19-21-01-0123"), []);
  assert.deepEqual(splitPuCodes(""), []);
});
