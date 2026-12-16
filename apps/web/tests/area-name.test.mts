import assert from "node:assert/strict";
import { test } from "node:test";
import { areaName } from "../src/lib/format/area.ts";

test("area names show in title case; stored names are untouched", () => {
  const cases: Array<[string, string]> = [
    ["ANAMBRA", "Anambra"],
    ["ABIA CENTRAL", "Abia Central"],
    ["KANO MUNICIPAL", "Kano Municipal"],
    ["ABIA CENTRAL (ABIA)", "Abia Central (Abia)"],
    ["OGO-OLUWA/SURULERE", "Ogo-Oluwa/Surulere"],
    ["MIKANG/QUA'AN PAN/SHENDAM", "Mikang/Qua'an Pan/Shendam"],
    ["BARKIN LADI", "Barkin Ladi"],
    ["Garkawa Central", "Garkawa Central"],
  ];
  for (const [raw, shown] of cases) assert.equal(areaName(raw), shown, raw);
});

test("acronyms, Roman numerals and single letters stay as they are", () => {
  assert.equal(areaName("FCT"), "FCT");
  assert.equal(areaName("SOKOTO NORTH II"), "Sokoto North II");
  assert.equal(areaName("MAKURDI III (SOUTH EAST)"), "Makurdi III (South East)");
  assert.equal(areaName("BALOGUN I"), "Balogun I");
  assert.equal(areaName("FOBUR 'A'"), "Fobur 'A'");
  assert.equal(areaName("AMAC"), "AMAC");
  assert.equal(areaName("KUJE LGA"), "Kuje LGA");
  assert.equal(areaName(null), "");
});
