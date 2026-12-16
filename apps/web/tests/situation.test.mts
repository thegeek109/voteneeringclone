import assert from "node:assert/strict";
import test from "node:test";

import {
  ageText,
  areaStatus,
  compactNumber,
  dotCells,
  dotUnit,
  heroOf,
  hundredDots,
  mapCell,
  partyChart,
  partyToken,
  pct,
  rampIndex,
  rampLabels,
  rotateSeconds,
  sortBehind,
  STATE_CODES,
  stateHref,
  timelineNote,
  type AreaRow,
  type Counts,
  type Situation,
} from "../src/lib/situation/situation.ts";

function counts(over: Partial<Counts> = {}): Counts {
  const c = {
    polling_units: 100, with_agent: 90, no_agent: 10, arrived: 80, accreditation: 70, voting: 60,
    reported: 40, checked: 30, flagged: 2, rejected: 1, votes: {},
    ...over,
  } as Counts;
  return {
    ...c,
    arrived_pct: c.polling_units ? (100 * c.arrived) / c.polling_units : 0,
    reported_pct: c.polling_units ? (100 * c.reported) / c.polling_units : 0,
    checked_pct: 0,
    voting_pct: 0,
  };
}

function row(name: string, over: Partial<Counts> = {}, extra: Partial<AreaRow> = {}): AreaRow {
  return { id: name, code: "31", name, votes_here: true, counts: counts(over), href: null, behind: false, ...extra };
}

test("the hero is arrivals in the morning and results after voting closes, with how many units it covers", () => {
  const totals = counts({ polling_units: 176844, arrived: 150000, reported: 90000 });
  const morning = heroOf({ phase: { evening: false } as Situation["phase"], totals });
  assert.deepEqual(morning, { value: "85%", line: "of polling units have an agent checked in", sub: "150,000 of 176,844 units" });
  const evening = heroOf({ phase: { evening: true } as Situation["phase"], totals });
  assert.equal(evening.value, "51%");
  assert.equal(evening.sub, "90,000 of 176,844 units");
  assert.equal(pct(0, 0), "0%");
});

test("the map scale has five steps per metric, and every state says its figure in words", () => {
  assert.deepEqual([0, 59.9, 60, 75, 85, 95, 100].map((p) => rampIndex(p, "arrived")), [0, 0, 1, 2, 3, 4, 4]);
  assert.deepEqual([34, 35, 50, 65, 80].map((p) => rampIndex(p, "reported")), [0, 1, 2, 3, 4]);
  assert.equal(rampLabels("reported")[0], "under 35%");
  assert.equal(rampLabels("arrived")[4], "95% and over");
  const behind = mapCell(row("Zamfara", { arrived: 58 }, { behind: true }), "Zamfara", "arrived");
  assert.deepEqual(behind, { step: 0, text: "Zamfara: 58% of agents arrived, behind the national rate" });
  assert.deepEqual(mapCell(undefined, "Lagos", "arrived"), { step: null, text: "Lagos: does not vote in this election" });
  const off = mapCell(row("FCT", {}, { votes_here: false }), "FCT", "reported");
  assert.equal(off.step, null);
});

test("the dot chart has exactly 200 squares, in stage order", () => {
  const stages = [
    { key: "a", label: "A", count: 1001 },
    { key: "b", label: "B", count: 1001 },
    { key: "c", label: "C", count: 998 },
  ];
  const cells = dotCells(stages);
  assert.equal(cells.length, 200);
  assert.deepEqual([...cells].sort((x, y) => x - y), cells);
  assert.equal(cells.filter((c) => c === 0).length + cells.filter((c) => c === 1).length + cells.filter((c) => c === 2).length, 200);
  assert.equal(dotCells([{ key: "x", label: "x", count: 0 }, { key: "y", label: "y", count: 0 }]).length, 200);
  assert.equal(dotUnit(176844), "900");
  assert.equal(dotUnit(4989), "25");
});

test("100 dots are shared in proportion; the rest stay empty", () => {
  const dots = hundredDots([{ code: "PDP", value: 50 }, { code: "APC", value: 25 }], 109);
  assert.equal(dots.length, 100);
  assert.equal(dots.filter((d) => d === "PDP").length, 46);
  assert.equal(dots.filter((d) => d === "APC").length, 23);
  assert.equal(dots.filter((d) => d === "").length, 31);
  assert.deepEqual(hundredDots([{ code: "PDP", value: 1 }], 0), Array(100).fill(""));
});

const parties = [
  { code: "ADC", name: "ADC" },
  { code: "APC", name: "APC" },
  { code: "PDP", name: "PDP" },
  { code: "OTHERS", name: "All other parties" },
];

const evening = { evening: true, closes_at: "2027-01-16T13:30:00Z" } as Situation["phase"];
const morning = { evening: false, closes_at: "2027-01-16T13:30:00Z" } as Situation["phase"];

test("presidential shows the share of valid votes, compact in the middle, exact in the table", () => {
  const chart = partyChart({
    parties,
    seats: null,
    phase: evening,
    totals: counts({ polling_units: 176844, reported: 1250, checked: 1200, waiting: 50, votes: { ADC: 100, APC: 300, PDP: 500, OTHERS: 100 } }),
  });
  assert.equal(chart.title, "Votes counted");
  assert.equal(chart.empty, null);
  assert.equal(chart.main, "1k");
  assert.deepEqual(chart.rows.map((r) => [r.name, r.value, r.share]), [
    ["ADC", 100, "10.0%"], ["APC", 300, "30.0%"], ["PDP", 500, "50.0%"], ["All others", 100, "10.0%"],
  ]);
  assert.match(chart.foot, /1,200 of 176,844 polling units approved/);
  assert.match(chart.foot, /waiting for approval are not counted/);
  assert.equal(chart.waiting, "Waiting for approval: 50 units");
  assert.equal(chart.dots.filter((d) => d === "PDP").length, 50);
});

test("before any result there is one line, never zeros or an empty half circle", () => {
  const t = counts({ reported: 0, votes: {} });
  const before = partyChart({ parties, seats: null, phase: morning, totals: t });
  assert.equal(before.empty, "Results start after voting closes at 14:30.");
  assert.deepEqual([before.rows, before.dots, before.main], [[], [], ""]);
  const seatsNone = { level: "state", unit: "state", units: "states", total: 28, leading_share: 0.5, with_result: 0, tied: 0, on_partial: 0, partial_tied: 0, parties: [] };
  assert.equal(partyChart({ parties, seats: seatsNone, phase: morning, totals: t }).title, "Seats leading");
  assert.equal(partyChart({ parties, seats: seatsNone, phase: evening, totals: t }).empty, "No results yet. Voting closed at 14:30.");
});

test("compact numbers fit in the middle of the half circle", () => {
  assert.deepEqual(
    [0, 997, 1000, 1500, 997398, 32_700_000, 32_749_999, 176_844].map(compactNumber),
    ["0", "997", "1k", "1.5k", "997k", "32.7m", "32.7m", "176k"],
  );
});

test("seats lead only at half their units in; partial ones are lighter and counted apart", () => {
  const chart = partyChart({
    parties,
    phase: evening,
    totals: counts({ polling_units: 176844, reported: 5000, checked: 5000 }),
    seats: {
      level: "senatorial_district", unit: "senatorial district", units: "senatorial districts", total: 109, leading_share: 0.5,
      with_result: 40, tied: 2, on_partial: 12, partial_tied: 1,
      parties: [
        { code: "ADC", name: "ADC", leading: 3, partial: 0 },
        { code: "APC", name: "APC", leading: 15, partial: 5 },
        { code: "PDP", name: "PDP", leading: 20, partial: 6 },
      ],
    },
  });
  assert.equal(chart.title, "Seats leading");
  // The headline counts only the districts at 50% and over.
  assert.equal(chart.main, "40");
  assert.equal(chart.sub, "of 109 senatorial districts have a result");
  assert.equal(chart.partial, "12 senatorial districts leading on partial results");
  assert.deepEqual(chart.rows.map((r) => [r.name, r.value]), [
    ["ADC", 3], ["APC", 15], ["PDP", 20], ["Tied", 2], ["Leading on partial results", 12], ["No result yet", 57],
  ]);
  assert.match(chart.foot, /at least 50% of its polling units/);
  assert.match(chart.foot, /5,000 of 176,844 polling units approved/);
  assert.equal(chart.waiting, "");
  const full = chart.dots.filter((d) => d && !d.endsWith("~")).length;
  const light = chart.dots.filter((d) => d.endsWith("~")).length;
  assert.equal(full, 37); // 40 of 109, as 100 dots
  assert.equal(light, 11); // 12 of 109
  // Each party's partial leaders sit beside its called seats, never added to them.
  assert.deepEqual(chart.rows.slice(0, 3).map((r) => [r.name, r.value, r.partial]), [["ADC", 3, 0], ["APC", 15, 5], ["PDP", 20, 6]]);
  assert.equal(chart.mainWords, false);
  const one = partyChart({
    parties, phase: evening, totals: counts({ reported: 10 }),
    seats: { level: "state", unit: "state", units: "states", total: 28, leading_share: 0.5, with_result: 0, tied: 0, on_partial: 1, partial_tied: 0,
             parties: [{ code: "PDP", name: "PDP", leading: 0, partial: 1 }] },
  });
  assert.equal(one.partial, "1 state leading on partial results");
  // None at 50% yet: words, not a bare 0.
  assert.equal(one.main, "none at 50% yet");
  assert.equal(one.mainWords, true);
  assert.equal(one.sub, "of 28 states");
  assert.equal(one.note, "by party, agent-reported");
});

test("party colours are theme tokens; parties not known get a neutral shade", () => {
  assert.equal(partyToken("PDP"), "party-pdp");
  assert.equal(partyToken("OTHERS"), "party-others");
  assert.equal(partyToken("YPP", 5), "party-extra-1");
});

test("areas sort furthest behind first and say their status in words", () => {
  const rows = [row("Bassa", { arrived: 50 }), row("Jos North", { arrived: 90 }), row("Barkin Ladi", { arrived: 50 })];
  assert.deepEqual(sortBehind(rows, "arrived").map((r) => r.name), ["Barkin Ladi", "Bassa", "Jos North"]);
  assert.equal(areaStatus(row("X", { arrived: 96 }), "arrived").label, "Nearly all in");
  assert.equal(areaStatus(row("X", {}, { behind: true }), "arrived").label, "Behind");
  assert.equal(areaStatus(row("X", { reported: 0 }), "reported").label, "No results yet");
  assert.equal(areaStatus(row("X", {}, { votes_here: false }), "arrived").label, "Not voting");
});

test("ages, state links, the 37 state codes and the wall rotation setting", () => {
  assert.equal(ageText(4, true), "4 min ago");
  assert.equal(ageText(170), "2 h 50 m");
  assert.equal(ageText(null), "");
  assert.equal(stateHref("31", "e1"), "/room/states/31?election=e1");
  assert.equal(STATE_CODES.length, 37);
  assert.equal(STATE_CODES[36], "37");
  assert.equal(rotateSeconds(null), null);
  assert.equal(rotateSeconds("10"), 30);
  assert.equal(rotateSeconds("90"), 90);
  assert.equal(rotateSeconds("nope"), null);
});

test("the timeline note names the peak in Nigeria time, or says nothing has come in", () => {
  const t = {
    title: "Results arriving, per 15 minutes",
    what: "first results",
    buckets: [{ at: "2027-01-16T14:15:00Z", count: 3, filling: false }, { at: "2027-01-16T14:30:00Z", count: 1, filling: true }],
    peak_at: "2027-01-16T14:15:00Z",
  };
  assert.equal(timelineNote(t), "Peak was 15:15. The last bar is still filling.");
  assert.equal(timelineNote({ ...t, peak_at: null }), "No first results yet.");
});

test("results in but none approved: one line, and the waiting count beside it", () => {
  const chart = partyChart({ parties, seats: null, phase: evening, totals: counts({ reported: 12, checked: 0, waiting: 12 }) });
  assert.equal(chart.empty, "No approved results yet.");
  assert.equal(chart.waiting, "Waiting for approval: 12 units");
  // An older server without "waiting": in minus approved.
  const old = partyChart({ parties, seats: null, phase: evening, totals: counts({ reported: 12, checked: 11 }) });
  assert.equal(old.waiting, "Waiting for approval: 1 unit");
});
