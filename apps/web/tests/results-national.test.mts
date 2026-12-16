import assert from "node:assert/strict";
import { test } from "node:test";
import {
  areaStatus,
  cardLine,
  count,
  groupByState,
  percent,
  pickDay,
  pickElection,
  placeName,
  resultsHref,
  resultsPath,
  sortAreas,
  subtitle,
  withinOf,
  areaInView,
  areaResultsHref,
  coveringLine,
  locatedHref,
  locatePath,
  notInElectionLine,
  publishArea,
  totalRow,
  waitingLine,
  waitingQueueHref,
  type ChildArea,
  type Figures,
  type ResultsArea,
  type ResultsDay,
} from "../src/lib/results/national.ts";

const fig = (reported: number, polling_units: number, more: Partial<Figures> = {}): Figures => ({
  polling_units, reported, approved: 0, waiting: reported, rejected: 0, flagged: 0, act_now: 0, totals: {}, ...more,
});

test("area status: none, all in, falling behind (under half the area's share), reporting", () => {
  assert.equal(areaStatus(fig(0, 100), 0.5).label, "No results yet");
  assert.equal(areaStatus(fig(100, 100), 0.5).label, "All in");
  assert.equal(areaStatus(fig(24, 100), 0.5).label, "Falling behind"); // 24% < 25%
  assert.equal(areaStatus(fig(24, 100), 0.5).tone, "warning");
  assert.equal(areaStatus(fig(25, 100), 0.5).label, "Reporting"); // exactly half is not behind
  assert.equal(areaStatus(fig(1, 100), 0).label, "Reporting"); // nothing in view to fall behind
  assert.equal(areaStatus(fig(0, 0), 0).label, "No results yet");
});

const row = (name: string, reported: number, total: number, act_now = 0) => ({ name, figures: fig(reported, total, { act_now }) });

test("needs attention first: escalations, then falling behind, then the lowest share; A-Z by name", () => {
  const rows = [row("Kano", 90, 100), row("Abia", 10, 100), row("Lagos", 50, 100, 1), row("Ogun", 30, 100),
                row("Edo", 0, 100), row("Oyo", 60, 100, 3)];
  // The area in view reports 40%: under 20% is falling behind (Abia 10%, and Edo has none yet).
  assert.deepEqual(sortAreas(rows, "attention", 0.4).map((r) => r.name), ["Oyo", "Lagos", "Abia", "Edo", "Ogun", "Kano"]);
  assert.deepEqual(sortAreas(rows, "az", 0.4).map((r) => r.name), ["Abia", "Edo", "Kano", "Lagos", "Ogun", "Oyo"]);
  assert.equal(rows[0].name, "Kano"); // the input is not changed
});

test("where you are goes in the URL and the API path", () => {
  const crumbs = [{ level: "nigeria" as const, id: null, name: "Nigeria" }, { level: "zone" as const, id: "z1", name: "NORTH CENTRAL" }];
  assert.deepEqual(withinOf(crumbs), ["zone:z1"]);
  assert.equal(resultsPath("e1", ["zone:z1", "state:s1"]), "/elections/e1/results?within=zone%3Az1&within=state%3As1");
  assert.equal(resultsHref("e1", []), "/room/results?election=e1");
});

test("the day and the tab: the election's own day, else the current one", () => {
  const tab = (id: string, is_current = false) => ({ id, name: id, type: "senate", type_label: id, seat_label: "", is_current });
  const days: ResultsDay[] = [
    { id: "d1", label: "Day 1", date: "2027-01-16", is_current: false, elections: [tab("p"), tab("s")] },
    { id: "d2", label: "Day 2", date: "2027-02-06", is_current: true, elections: [tab("g"), tab("a", true)] },
  ];
  assert.equal(pickDay(days, "s")?.id, "d1");
  assert.equal(pickDay(days, null)?.id, "d2");
  assert.equal(pickElection(days[1], null)?.id, "a");
  assert.equal(pickElection(days[0], "zzz")?.id, "p");
});

test("words: counts, shares, constituencies and card lines", () => {
  assert.equal(count(1, "lga"), "1 LGA");
  assert.equal(count(3104, "polling_unit"), "3,104 polling units");
  assert.equal(percent(1, 3), "33.3%");
  assert.equal(percent(0, 0), "0.0%");
  assert.equal(placeName("federal_constituency", "JOS SOUTH/JOS EAST", (s) => s.toLowerCase()), "jos south/jos east constituency");
  const card = (level: ChildArea["level"], below: number, states: number | null): ChildArea => ({
    level, id: "x", code: "x", name: "x", figures: fig(0, 5000), below, states, state_name: null, partial: false,
    status: null, result_id: null, version_number: null,
  });
  const senate = ["nigeria", "zone", "senatorial_district", "lga", "ward", "polling_unit"] as const;
  assert.equal(cardLine(card("zone", 13, 6), [...senate]), "13 senatorial districts · 6 states");
  const reps = ["nigeria", "zone", "state", "federal_constituency", "lga", "ward", "polling_unit"] as const;
  assert.equal(cardLine(card("state", 3, 1), [...reps]), "3 seats · 5,000 polling units");
  assert.equal(cardLine(card("senatorial_district", 9, 1), [...senate]), "9 LGAs · 5,000 polling units");
});

test("districts in a zone are grouped under their states", () => {
  const rows = [{ state_name: "PLATEAU", n: 1 }, { state_name: "BENUE", n: 2 }, { state_name: "PLATEAU", n: 3 }];
  assert.deepEqual(groupByState(rows).map((g) => [g.state, g.rows.map((r) => r.n)]), [["BENUE", [2]], ["PLATEAU", [1, 3]]]);
  assert.equal(groupByState([{ state_name: "PLATEAU" }]).length, 1);
});

test("a rejected result is neither reported nor 'Reporting': an area with only that has no results yet", () => {
  // The API counts reported = results in the votes; a rejected one comes back as rejected.
  assert.equal(areaStatus({ reported: 0, polling_units: 77 }, 0.1).label, "No results yet");
});

test("a zone's subtitle counts its districts and states; other areas name what they hold", () => {
  const child = (state: string) => ({
    level: "senatorial_district" as const, id: state, code: "x", name: "x", figures: fig(1, 10), below: 3, states: 1,
    state_name: state, partial: false, status: null, result_id: null, version_number: null,
  });
  const base = {
    election: { id: "e", name: "Senate 2027", type: "senate", type_label: "Senate", seat_label: "", is_current: false },
    election_date: "2027-01-16", areas_set_up: 109,
    path: ["nigeria", "zone", "senatorial_district", "lga", "ward", "polling_unit"].map((level) => ({ level, label: level })),
    crumbs: [], left_out: [], not_contested: [], latest_result_at: null, home: null, moved_home: false, parties: [],
  } as unknown as Omit<ResultsArea, "level" | "child_level" | "area" | "children">;
  const zone = { ...base, level: "zone", child_level: "senatorial_district", area: fig(1, 25668),
                 children: [child("BENUE"), child("BENUE"), child("PLATEAU")] } as ResultsArea;
  assert.equal(subtitle(zone, "Sat 16 Jan"), "3 senatorial districts · 2 states · 25,668 polling units");
  const district = { ...base, level: "senatorial_district", child_level: "lga", area: fig(1, 3104),
                     children: Array.from({ length: 9 }, () => child("PLATEAU")) } as ResultsArea;
  assert.equal(subtitle(district, "Sat 16 Jan"), "Senate · 9 LGAs · 3,104 polling units");
});

test("approval: the waiting line, what the totals cover, and where Waiting for approval leads", () => {
  assert.equal(waitingLine({ waiting: 1 }), "Waiting for approval: 1 unit");
  assert.equal(waitingLine({ waiting: 1200 }), "Waiting for approval: 1,200 units");
  assert.equal(coveringLine({ approved: 40, polling_units: 1200 }), "Covering 40 of 1,200 polling units (approved results only)");
  const ng = { level: "nigeria" as const, id: null, name: "Nigeria" };
  const st = { level: "state" as const, id: "s1", name: "Plateau" };
  const lga = { level: "lga" as const, id: "l1", name: "Jos North" };
  const ward = { level: "ward" as const, id: "w1", name: "Ali Kazaure" };
  assert.equal(waitingQueueHref("e1", [ng, st]), "/room/flags?election=e1");
  assert.equal(waitingQueueHref("e1", [ng, st, lga]), "/room/flags?election=e1&lga=l1");
  assert.equal(waitingQueueHref("e1", [ng, st, lga, ward]), "/room/flags?election=e1&ward=w1");
  assert.equal(publishArea({ crumbs: [ng, st] }), null);
  assert.deepEqual(publishArea({ crumbs: [ng, st, lga] }), { level: "lga", id: "l1", name: "Jos North" });
  assert.deepEqual(publishArea({ crumbs: [ng, st, lga, ward] }), { level: "ward", id: "w1", name: "Ali Kazaure" });
});

test("the total row sums approved and waiting too", () => {
  const c = (approved: number, waiting: number) => ({ figures: fig(approved + waiting, 10, { approved, waiting }) }) as ChildArea;
  const t = totalRow([c(2, 1), c(3, 4)]);
  assert.equal(t.approved, 5);
  assert.equal(t.waiting, 5);
  assert.equal(t.reported, 10);
});

test("election tabs keep the area: locate, then the PU page or Results at the nearest level", () => {
  assert.equal(locatePath("e2", "lga", "l1"), "/elections/e2/locate?level=lga&area=l1");
  const ng = { level: "nigeria" as const, id: null, name: "Nigeria" };
  const lga = { level: "lga" as const, id: "l1", name: "Bassa" };
  assert.equal(areaInView([ng]), null);
  assert.deepEqual(areaInView([ng, lga]), { level: "lga", id: "l1" });
  const base = { election_id: "e2", level_label: "", id: "x", code: "", name: "", same: true, within: [] as string[], pu_code: null as string | null };
  assert.equal(locatedHref({ ...base, level: "polling_unit", pu_code: "31-06-01-001" }), "/room/pu?code=31-06-01-001&election=e2");
  assert.equal(locatedHref({ ...base, level: "ward", within: ["zone:z", "ward:w"] }), "/room/results?election=e2&within=zone%3Az&within=ward%3Aw");
  assert.equal(areaResultsHref("e1", "ward", "w1"), "/room/results?election=e1&area=ward%3Aw1");
  assert.equal(
    notInElectionLine("Bassa", { ...base, level: "state_constituency", level_label: "State constituency", name: "BASSA", same: false }, "State House of Assembly 2027"),
    "Bassa is not in State House of Assembly 2027: showing BASSA (state constituency).",
  );
  assert.equal(notInElectionLine("Idah", { ...base, level: "nigeria", same: false }, "Governorship 2027"), "Idah is not in Governorship 2027: showing the whole election.");
});
