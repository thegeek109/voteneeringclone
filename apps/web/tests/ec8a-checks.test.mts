import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { ownChecks, percent, type Figures } from "../src/lib/ec8a/checks.ts";

type Case = {
  name: string;
  fields: Partial<Figures["fields"]>;
  parties: Figures["parties"];
  context: { register_held?: number | null; settings?: Record<string, number> };
  expect: unknown[];
};

const vectors = JSON.parse(
  readFileSync(new URL("../../../packages/ec8a-checks/vectors.json", import.meta.url), "utf8"),
) as { base: Figures; cases: Case[] };

for (const c of vectors.cases) {
  test(`shared case: ${c.name}`, () => {
    const figures: Figures = {
      fields: { ...vectors.base.fields, ...c.fields },
      parties: { ...vectors.base.parties, ...c.parties },
    };
    const before = structuredClone(figures);
    const found = ownChecks(figures, {
      registerHeld: c.context.register_held ?? null,
      settings: c.context.settings,
    });
    assert.deepEqual(found, c.expect);
    assert.deepEqual(figures, before, "checks must never change a figure");
  });
}

test("percent rounds half up to one decimal, the same as the server", () => {
  assert.equal(percent(760, 812), "93.6");
  assert.equal(percent(720, 800), "90");
  assert.equal(percent(1, 8), "12.5");
  assert.equal(percent(1, 16), "6.3");
});
