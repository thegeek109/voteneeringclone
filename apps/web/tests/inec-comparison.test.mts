import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

import {
  areaApiPath,
  areaSub,
  count,
  displayName,
  gapsTitle,
  groupByState,
  onPath,
  PART_OF_LGA,
  PATHS,
  badge,
  barLabel,
  checkBody,
  checkButton,
  checkNote,
  dayChoice,
  differenceNote,
  matchShare,
  noCopyText,
  parseRoute,
  parseShow,
  routeFor,
  segments,
  signed,
  sortAreas,
  sortUnits,
  standsOut,
  unitApiPath,
  voteBars,
  withQuery,
  type AreaAnswer,
  type Check,
  type Counts,
  type UnitRow,
} from "../src/lib/inec-comparison/comparison.ts";
import { dayOptionLabel, pickDay, visibleDays, type ResultsDay, type Tab } from "../src/lib/results/national.ts";

function counts(over: Partial<Counts> = {}): Counts {
  const c = { match: 80, differs: 5, waiting: 10, no_agent: 5, ...over };
  return { ...c, units: c.match + c.differs + c.waiting + c.no_agent, compared: c.match + c.differs };
}

test("every level has a shareable path, and the path reads back", () => {
  assert.equal(routeFor("nigeria", null), "/room/inec-comparison");
  assert.equal(routeFor("zone", "NC"), "/room/inec-comparison/zone/NC");
  assert.equal(routeFor("ward", "31-12-02"), "/room/inec-comparison/ward/31-12-02");
  assert.equal(routeFor("polling_unit", "31-12-02-006"), "/room/inec-comparison/pu/31-12-02-006");
  assert.deepEqual(parseRoute([]), { kind: "area", level: "nigeria", code: null, within: null });
  assert.deepEqual(parseRoute(["zone", "nc"]), { kind: "area", level: "zone", code: "NC", within: null });
  // Polling-unit codes stay strings, leading zeros kept.
  assert.deepEqual(parseRoute(["pu", "031-05-01-001"]), { kind: "unit", code: "031-05-01-001" });
  assert.deepEqual(parseRoute(["lga", "31-05"]), { kind: "area", level: "lga", code: "31-05", within: null });
  assert.equal(parseRoute(["town", "x"]), null);
  assert.equal(parseRoute(["state"]), null);
  assert.equal(parseRoute(["state", "31;drop"]), null);
});

test("districts and constituencies have joined codes in the link, and read back", () => {
  const cases: Array<[Parameters<typeof routeFor>[0], string, string]> = [
    ["senatorial_district", "31-plateau-north", "/room/inec-comparison/senatorial-district/31-plateau-north"],
    ["federal_constituency", "31-jos-north-bassa", "/room/inec-comparison/federal-constituency/31-jos-north-bassa"],
    ["state_constituency", "31-jos-north-west", "/room/inec-comparison/state-constituency/31-jos-north-west"],
  ];
  for (const [level, code, path] of cases) {
    assert.equal(routeFor(level, code), path);
    const segments = path.replace("/room/inec-comparison/", "").split("/");
    assert.deepEqual(parseRoute(segments), { kind: "area", level, code, within: null });
  }
  // A House of Reps LGA nests under the constituency it is opened from.
  const nested = routeFor("lga", "31-12", "31-jos-north-bassa");
  assert.equal(nested, "/room/inec-comparison/federal-constituency/31-jos-north-bassa/lga/31-12");
  assert.deepEqual(parseRoute(["federal-constituency", "31-jos-north-bassa", "lga", "31-12"]), {
    kind: "area",
    level: "lga",
    code: "31-12",
    within: "31-jos-north-bassa",
  });
  // Only an LGA nests, and only under a federal constituency.
  assert.equal(routeFor("ward", "31-12-02", "31-jos-north-bassa"), "/room/inec-comparison/ward/31-12-02");
  assert.equal(parseRoute(["state-constituency", "31-x", "lga", "31-12"]), null);
  assert.equal(parseRoute(["federal-constituency", "31-x", "ward", "31-12-02"]), null);
  assert.equal(parseRoute(["federal-constituency", "31-x/../y", "lga", "31-12"]), null);
  assert.equal(parseRoute(["senatorial-district", "-plateau"]), null);
  // The API is asked for the same area, with the constituency.
  assert.equal(
    areaApiPath("e1", "lga", "31-12", "31-jos-north-bassa"),
    "/inec-comparison?election=e1&level=lga&id=31-12&within=31-jos-north-bassa",
  );
  assert.equal(areaApiPath(null, "senatorial_district", "31-plateau-north"), "/inec-comparison?level=senatorial_district&id=31-plateau-north");
});

test("each election type drills its own path, as the result pages", () => {
  assert.deepEqual(PATHS.governorship, ["nigeria", "state", "lga", "ward", "polling_unit"]);
  assert.deepEqual(PATHS.state_assembly, ["nigeria", "state", "state_constituency", "ward", "polling_unit"]);
  // The tabs' type keys.
  assert.equal(onPath("governorship", "zone"), false); // Governorship has no zone level
  assert.equal(onPath("governorship", "state"), true);
  assert.equal(onPath("state_assembly", "state"), true);
  assert.equal(onPath("state_assembly", "lga"), false); // nor State Assembly an LGA level
  assert.equal(onPath("senate", "state"), false);
  assert.equal(onPath("house_of_reps", "federal_constituency"), true);
  // The API's names for the same types.
  assert.equal(onPath("HOUSE_OF_REPRESENTATIVES", "federal_constituency"), true);
  assert.equal(onPath("GUBERNATORIAL", "zone"), false);
  assert.equal(onPath("PRESIDENTIAL", "zone"), true);
  assert.equal(onPath("ANYTHING", "nigeria"), true);
  assert.equal(onPath(undefined, "state"), false);
});

function areaAnswer(over: Partial<AreaAnswer>): AreaAnswer {
  return {
    election: { id: "e1", name: "Senate", type: "SENATORIAL", date: "2027-01-16" },
    path: PATHS.senate,
    area: { level: "zone", code: "NC", name: "North Central", zone: "North Central", state: null, within: null },
    crumbs: [],
    moved_home: false,
    child_level: "senatorial_district",
    child_title: "Senatorial districts",
    counts: counts(),
    children: [],
    left_out: [],
    not_contested: [],
    parties: [],
    votes: { units: 0, parties: [], total: { agent: 0, inec: 0, difference: 0 } },
    gaps: [],
    gaps_kind: "areas",
    notice: "",
    generated_at: "",
    check: {} as Check,
    ...over,
  };
}

test("district cards are grouped under their state; other cards are not", () => {
  const rows = [
    { name: "Plateau North", state_name: "Plateau" },
    { name: "Kogi East", state_name: "Kogi" },
    { name: "Plateau South", state_name: "Plateau" },
  ];
  assert.deepEqual(
    groupByState(rows).map((g) => [g.state, g.rows.map((r) => r.name)]),
    [
      ["Kogi", ["Kogi East"]],
      ["Plateau", ["Plateau North", "Plateau South"]],
    ],
  );
  // All in one state, or cards with no state (zones, states, LGAs): one group, no heading.
  assert.deepEqual(groupByState(rows.slice(0, 1)).map((g) => g.state), [null]);
  assert.deepEqual(groupByState([{ name: "Bassa", state_name: null }]).map((g) => g.state), [null]);
});

test("the sub-line, title and gaps heading follow the election's path", () => {
  const child = { level: "senatorial_district" as const, code: "31-plateau-north", name: "Plateau North", sub: "3 local governments", counts: counts() };
  const zone = areaAnswer({ children: [child, { ...child, code: "22-kogi-east", name: "Kogi East" }] });
  assert.equal(areaSub(zone), "2 senatorial districts. Choose one to see its local governments.");
  assert.equal(gapsTitle(zone), "Senatorial districts with the highest share of differences");
  const reps = areaAnswer({
    path: PATHS.house_of_reps,
    area: { level: "state", code: "31", name: "Plateau", zone: "North Central", state: "Plateau", within: null },
    child_level: "federal_constituency",
    child_title: "Federal constituencies (House of Reps)",
    children: [{ ...child, level: "federal_constituency" }],
    gaps_kind: "units",
  });
  assert.equal(areaSub(reps), "1 federal constituency. Choose one to see its local governments.");
  assert.equal(gapsTitle(reps), "Largest gaps in Plateau");
  const sha = areaAnswer({
    path: PATHS.state_assembly,
    area: { level: "state_constituency", code: "31-jos-north-north", name: "Jos North North", zone: "North Central", state: "Plateau", within: null },
    child_level: "ward",
    child_title: "Wards",
    children: [{ ...child, level: "ward" }],
    gaps_kind: "units",
  });
  assert.equal(areaSub(sha), "1 ward. Choose one to see its polling units.");
  assert.equal(gapsTitle(sha), "Largest gaps in Jos North North constituency");
  assert.equal(displayName("federal_constituency", "Jos North/Bassa"), "Jos North/Bassa constituency");
  assert.equal(displayName("senatorial_district", "Plateau North"), "Plateau North");
  const gov = areaAnswer({
    election: { id: "e2", name: "Governorship", type: "GUBERNATORIAL", date: "2027-02-06" },
    path: PATHS.governorship,
    area: { level: "nigeria", code: null, name: "Nigeria", zone: null, state: null, within: null },
    child_level: "state",
    child_title: "States",
  });
  assert.equal(gapsTitle(gov), "States with the highest share of differences");
});

test("an LGA only partly inside a federal constituency says so in words", () => {
  assert.equal(PART_OF_LGA, "part of LGA");
  assert.equal(count(1, "federal_constituency"), "1 federal constituency");
  assert.equal(count(1200, "polling_unit"), "1,200 polling units");
});

test("the election and the status filter stay in the query string", () => {
  assert.equal(withQuery("/room/inec-comparison/state/31", { election: "e1", show: "differs" }),
    "/room/inec-comparison/state/31?election=e1&show=differs");
  assert.equal(withQuery("/room/inec-comparison", {}), "/room/inec-comparison");
  assert.equal(parseShow("waiting"), "waiting");
  assert.equal(parseShow("official"), null);
  assert.equal(areaApiPath("e1", "ward", "31-12-02"), "/inec-comparison?election=e1&level=ward&id=31-12-02");
  assert.equal(areaApiPath(null, "nigeria", null), "/inec-comparison?level=nigeria");
  assert.equal(unitApiPath("31-12-02-006", "e1"), "/inec-comparison/units/31-12-02-006?election=e1");
});

test("the four-colour bar adds up and dims the statuses not picked", () => {
  const c = counts();
  const segs = segments(c, null);
  assert.deepEqual(segs.map((s) => s.status), ["match", "differs", "waiting", "no_agent"]);
  assert.equal(segs.reduce((a, s) => a + Number.parseFloat(s.width), 0), 100);
  assert.deepEqual(segments(c, "differs").map((s) => s.dim), [true, false, true, true]);
  assert.equal(segments(counts({ match: 0, differs: 0, waiting: 0, no_agent: 0 }), null)[0].width, "0.00%");
  assert.equal(barLabel(c), "Match 80, Differs 5, Waiting for INEC 10, No agent result 5");
});

test("cards say their status in words", () => {
  assert.deepEqual(badge(counts()), { text: "5 differ", tone: "differs" });
  assert.deepEqual(badge(counts({ differs: 0 })), { text: "All match", tone: "match" });
  assert.deepEqual(badge(counts({ match: 0, differs: 0 })), { text: "Nothing to compare", tone: "no_agent" });
  assert.equal(matchShare(counts()), "94.1%");
  assert.equal(matchShare(counts({ match: 0, differs: 0 })), "—");
  assert.equal(standsOut(counts({ match: 94, differs: 6 })), true);
  assert.equal(standsOut(counts({ match: 95, differs: 5 })), false);
});

test("needs attention first sorts by the picked status; A to Z by name", () => {
  const rows = [
    { name: "Bassa", counts: counts({ differs: 2, waiting: 30 }) },
    { name: "Jos North", counts: counts({ differs: 9, waiting: 1 }) },
    { name: "Bokkos", counts: counts({ differs: 9, waiting: 5 }) },
  ];
  assert.deepEqual(sortAreas(rows, "attention", null).map((r) => r.name), ["Bokkos", "Jos North", "Bassa"]);
  assert.deepEqual(sortAreas(rows, "attention", "waiting").map((r) => r.name), ["Bassa", "Bokkos", "Jos North"]);
  assert.deepEqual(sortAreas(rows, "az", "waiting").map((r) => r.name), ["Bassa", "Bokkos", "Jos North"]);
});

test("a ward's units: differences first, or only the picked status", () => {
  const unit = (code: string, status: UnitRow["status"]): UnitRow => ({
    level: "polling_unit", code, name: code, status, status_label: status, agent_valid: 1, inec_valid: 1, gap: 0,
  });
  const rows = [unit("31-12-02-003", "match"), unit("31-12-02-001", "no_agent"), unit("31-12-02-004", "differs"), unit("31-12-02-002", "waiting")];
  assert.deepEqual(sortUnits(rows, null).map((r) => r.code), ["31-12-02-004", "31-12-02-002", "31-12-02-001", "31-12-02-003"]);
  assert.deepEqual(sortUnits(rows, "match").map((r) => r.code), ["31-12-02-003"]);
  assert.deepEqual(sortUnits(rows, "differs").length, 1);
});

test("differences are signed with a real minus", () => {
  assert.equal(signed(12), "+12");
  assert.equal(signed(-1500), "−1,500");
  assert.equal(signed(0), "0");
  assert.equal(signed(null), "—");
  const bars = voteBars([
    { code: "PDP", name: "Peoples Democratic Party", agent: 200, inec: 212, difference: 12 },
    { code: "OTHERS", name: "Others", agent: 50, inec: 50, difference: 0 },
  ]);
  assert.deepEqual(bars.map((b) => [b.name, b.agentWidth, b.inecWidth, b.delta]), [
    ["PDP", "94%", "100%", "+12 at INEC"],
    ["All other parties", "24%", "24%", "no difference"],
  ]);
});

const check: Check = {
  scope: "state", code: "31", label: "Plateau", can_press: true, blocked: null, reason: null,
  last_checked_at: "2027-01-16T16:14:00Z", pressed_at: null, next_allowed_at: null,
};

test("Check INEC now names its scope and says when it can be pressed again", () => {
  assert.equal(checkButton(check), "Check INEC now: Plateau");
  assert.equal(checkNote(check), "INEC results last checked at 17:14 WAT.");
  const cooling = { ...check, can_press: false, blocked: "cooldown" as const, reason: "Checked at 17:22. You can check again at 17:24.",
    pressed_at: "2027-01-16T16:22:00Z", next_allowed_at: "2027-01-16T16:24:00Z" };
  assert.equal(checkButton(cooling), "Checked at 17:22");
  assert.equal(checkNote(cooling), "You can check again at 17:24.");
  const paused = { ...check, can_press: false, blocked: "paused" as const, reason: "IReV asked us to wait. Checking resumes at 18:00." };
  assert.equal(checkNote(paused), "IReV asked us to wait. Checking resumes at 18:00.");
  assert.equal(checkNote({ ...check, last_checked_at: null }), "INEC has not been checked for this area yet.");
  assert.deepEqual(checkBody(check, "e1"), { election_id: "e1", scope: "state", code: "31" });
  assert.deepEqual(checkBody({ ...check, scope: "election", code: null }, "e1"), { election_id: "e1", scope: "election" });
});

test("a unit without INEC's image says so in words", () => {
  assert.match(noCopyText("waiting", false), /INEC has not posted this unit yet/);
  assert.match(noCopyText("no_agent", false), /INEC has not posted this unit/);
  assert.match(noCopyText("no_agent", false, true), /its image was not fetched: images are fetched for the watch states/);
  assert.equal(noCopyText("waiting", false, true), "INEC has posted this unit. Its image is being fetched.");
  assert.equal(noCopyText("differs", true), "");
  assert.equal(differenceNote(0, "Garkawa Central"), "No other differences in this ward.");
  assert.equal(differenceNote(2, "Garkawa Central"), "2 other differences in Garkawa Central.");
});

// --- The "Election day" dropdown -----------------------------------------------------------------

const tab = (id: string, type: string, over: Partial<Tab> = {}): Tab =>
  ({ id, name: id, type, type_label: type, seat_label: "", is_current: false, ...over });
// As staging lists them (GET /results/days?archived=true): the two 2027 days, an archived rehearsal.
const DAYS: ResultsDay[] = [
  { id: "d1", label: "Presidential & National Assembly · Sat 16 Jan 2027", date: "2027-01-16", is_current: true,
    elections: [tab("pres", "presidential", { is_current: true }), tab("sen", "senate"), tab("reps", "house_of_reps")] },
  { id: "d2", label: "Governorship & State House of Assembly · Sat 6 Feb 2027", date: "2027-02-06", is_current: false,
    elections: [tab("gov", "governorship"), tab("sha", "state_assembly")] },
  { id: null, label: "TEST Staging rehearsal · Thu 19 Nov 2026", date: "2026-11-19", is_current: false,
    elections: [tab("test", "governorship", { archived: true })] },
];

test("the Election day dropdown lists both days, archived ones left out as on Results", () => {
  const days = visibleDays(DAYS, false);
  assert.deepEqual(days.map(dayOptionLabel), [
    "Presidential & National Assembly · Sat 16 Jan 2027",
    "Governorship & State House of Assembly · Sat 6 Feb 2027",
  ]);
  // With no ?election= the page opens on the current day; a link to a 6 Feb election opens that day.
  assert.equal(pickDay(days, null)?.id, "d1");
  assert.equal(pickDay(days, "sha")?.id, "d2");
});

test("another day opens its first election at Nigeria, keeping the status filter", () => {
  const days = visibleDays(DAYS, false);
  assert.deepEqual(dayChoice(days[1], null), { election: "gov", path: "/room/inec-comparison?election=gov" });
  assert.deepEqual(dayChoice(days[1], "differs"), { election: "gov", path: "/room/inec-comparison?election=gov&show=differs" });
  // Back to 16 Jan: its current election (Presidential), not whichever tab was open before.
  assert.equal(dayChoice(days[0], null)?.election, "pres");
  assert.equal(dayChoice({ ...days[0], elections: [] }, null), null);
  assert.equal(dayChoice(undefined, null), null);
});

test("the dropdown is in the heading of both area pages and unit pages", () => {
  // The web tests do not render React: check the wiring in the source instead.
  const view = readFileSync(new URL("../src/components/inec-comparison/view.tsx", import.meta.url), "utf8");
  const parts = readFileSync(new URL("../src/components/inec-comparison/parts.tsx", import.meta.url), "utf8");
  const headings = view.split("<Heading").slice(1).map((h) => h.slice(0, h.indexOf("/>")));
  assert.equal(headings.length, 2, "one heading on the area page, one on the unit page");
  for (const h of headings) {
    assert.match(h, /days=\{days\}/);
    assert.match(h, /onPickDay=\{onPickDay\}/);
  }
  assert.match(view, /dayChoice\(d, show\)/);
  assert.match(parts, />Election day<\/label>/);
  assert.match(parts, /dayOptionLabel\(d\)/);
});
