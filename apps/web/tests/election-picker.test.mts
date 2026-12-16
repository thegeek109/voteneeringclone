import assert from "node:assert/strict";
import { test } from "node:test";
import { archiveConfirm, doubleFormText } from "../src/lib/elections/elections.ts";
import { dayOptionLabel, isArchivedElection, pickDay, pickElection, visibleDays, type ResultsDay } from "../src/lib/results/national.ts";

const tab = (id: string, more: { archived?: boolean; is_current?: boolean } = {}) => ({
  id, name: id, type: "governorship", type_label: id, seat_label: "", is_current: false, ...more,
});
const DAYS: ResultsDay[] = [
  { id: "d1", label: "Presidential & National Assembly · Sat 16 Jan 2027", date: "2027-01-16", is_current: true,
    elections: [tab("pres", { is_current: true }), tab("senate"), tab("reps")] },
  { id: null, label: "TEST Real-agent rehearsal 22 Nov 2026 · Sun 22 Nov 2026", date: "2026-11-22", is_current: false,
    elections: [tab("reh22", { archived: true })] },
  { id: null, label: "TEST Plateau Governorship 2027 · Sat 6 Feb 2027", date: "2027-02-06", is_current: false,
    elections: [tab("tpg", { archived: true })] },
];

test("the picker hides archived elections, and the days left with none", () => {
  assert.deepEqual(visibleDays(DAYS, false).map((d) => d.label), [DAYS[0].label]);
  assert.equal(visibleDays(DAYS, true).length, 3);
  const mixed: ResultsDay = { ...DAYS[0], elections: [tab("pres"), tab("senate", { archived: true })] };
  assert.deepEqual(visibleDays([mixed], false)[0].elections.map((e) => e.id), ["pres"]);
});

test("a direct link to an archived election still opens it (the picker shows archived ones)", () => {
  assert.equal(isArchivedElection(DAYS, "reh22"), true);
  assert.equal(isArchivedElection(DAYS, "pres"), false);
  assert.equal(isArchivedElection(DAYS, null), false);
  const shown = visibleDays(DAYS, isArchivedElection(DAYS, "reh22"));
  assert.equal(pickElection(pickDay(shown, "reh22"), "reh22")?.id, "reh22");
  // No election asked for: the current day and election.
  assert.equal(pickElection(pickDay(visibleDays(DAYS, false), null), null)?.id, "pres");
});

test("a day whose elections are all archived says so in the dropdown", () => {
  assert.equal(dayOptionLabel(DAYS[1]), "TEST Real-agent rehearsal 22 Nov 2026 · Sun 22 Nov 2026 (archived)");
  assert.equal(dayOptionLabel(DAYS[0]), DAYS[0].label);
});

test("archiving is explained before it is done; double forms say which and how many", () => {
  const text = archiveConfirm("TEST Plateau Governorship 2027", true);
  assert.match(text, /hidden from the room's election pickers/);
  assert.match(text, /agents get no form/);
  assert.match(text, /is kept, and you can put it back/);
  assert.match(archiveConfirm("X", false), /^Put “X” back\?/);
  assert.equal(
    doubleFormText({ date: "2027-02-06", type_label: "Governorship", first: "Governorship 2027",
                     second: "TEST Plateau Governorship 2027", polling_units: 4989 }),
    "Governorship on 2027-02-06: “Governorship 2027” and “TEST Plateau Governorship 2027” both cover 4,989 polling units.",
  );
});
