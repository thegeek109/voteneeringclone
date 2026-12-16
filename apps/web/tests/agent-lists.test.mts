import assert from "node:assert/strict";
import { test } from "node:test";
import {
  areaLevels,
  canConfirm,
  outcomeText,
  progressPercent,
  reviewStep,
  noAgentText,
  reviewTiles,
  templateHref,
  tickedInOrder,
  type AgentListUpload,
} from "../src/lib/agents/agent-lists.ts";
import {
  agentsHref,
  coverageCardLine,
  coverageStatus,
  coverageWithin,
  downloadHref,
  importArea,
  importHref,
  showsFollowUp,
  sortCoverage,
  type CoverageChild,
  type CoverageLevel,
} from "../src/lib/agents/coverage.ts";

// --- The coverage status rule ---------------------------------------------------------------

test("the coverage status: no agents, short (under half), partly, covered (all)", () => {
  const s = (with_agent: number, polling_units: number) => coverageStatus({ with_agent, polling_units }).label;
  assert.equal(s(0, 10), "No agents yet");
  assert.equal(s(0, 0), "No agents yet");
  assert.equal(s(1, 10), "Short of agents");
  assert.equal(s(4, 9), "Short of agents"); // 44%
  assert.equal(s(5, 10), "Partly covered"); // exactly half is not short
  assert.equal(s(9, 10), "Partly covered");
  assert.equal(s(10, 10), "Covered");
  assert.equal(coverageStatus({ with_agent: 0, polling_units: 3 }).tone, "danger");
  assert.equal(coverageStatus({ with_agent: 1, polling_units: 3 }).tone, "warning");
  assert.equal(coverageStatus({ with_agent: 3, polling_units: 3 }).tone, "ok");
});

const child = (name: string, with_agent: number, polling_units: number, level: CoverageLevel = "state"): CoverageChild => ({
  level, id: name, code: name, name, below: 2, state_name: null, partial: false,
  counts: { polling_units, with_agent, without_agent: polling_units - with_agent, pin_issued: 0, signed_in: 0, not_reached: null },
});

const PRESIDENTIAL: CoverageLevel[] = ["nigeria", "zone", "state", "lga", "ward", "polling_unit"];
const SENATE: CoverageLevel[] = ["nigeria", "zone", "senatorial_district", "lga", "ward", "polling_unit"];
const ASSEMBLY: CoverageLevel[] = ["nigeria", "state", "state_constituency", "ward", "polling_unit"];

test("least covered first, then the most polling units without an agent; or A–Z", () => {
  const rows = [child("Kano", 50, 100), child("Abia", 10, 10), child("Lagos", 50, 200), child("Kogi", 10, 40)];
  assert.deepEqual(sortCoverage(rows, "least").map((c) => c.name), ["Lagos", "Kogi", "Kano", "Abia"]);
  assert.deepEqual(sortCoverage(rows, "az").map((c) => c.name), ["Abia", "Kano", "Kogi", "Lagos"]);
  assert.equal(coverageCardLine(rows[0], PRESIDENTIAL), "2 LGAs · 100 polling units");
});

test("card lines follow each election's path", () => {
  assert.equal(coverageCardLine(child("Kano Central", 1, 10, "senatorial_district"), SENATE), "2 LGAs · 10 polling units");
  assert.equal(coverageCardLine(child("Kano", 1, 10, "state"), ASSEMBLY), "2 state constituencies · 10 polling units");
  assert.equal(coverageCardLine(child("Dala", 1, 10, "state_constituency"), ASSEMBLY), "2 wards · 10 polling units");
  assert.equal(coverageCardLine({ ...child("Jos North", 1, 1, "lga"), partial: true, below: 1 }, SENATE),
    "Part of the LGA · 1 ward · 1 polling unit");
});

test("the URL keeps the election and the area", () => {
  const within = coverageWithin([
    { level: "nigeria", id: null, name: "Nigeria" },
    { level: "zone", id: "z1", name: "NORTH WEST" },
    { level: "senatorial_district", id: "sd1", name: "KANO CENTRAL" },
  ]);
  assert.deepEqual(within, ["zone:z1", "senatorial_district:sd1"]);
  assert.equal(agentsHref("e2", within), "/room/agents?election=e2&within=zone%3Az1&within=senatorial_district%3Asd1");
  assert.equal(downloadHref("e2", within, "uncovered"),
    "/api/v1/agent-coverage/download.csv?election=e2&within=zone%3Az1&within=senatorial_district%3Asd1&only=uncovered");
});

test("Import shows at a state and at the election's own area; follow-up above the wards", () => {
  const at = (type: string, level: CoverageLevel) => importArea({
    level, election: { id: "e", name: "x", type, short_label: "x", day_id: "d", day_label: null, in_progress: false },
    crumbs: [{ level: "nigeria", id: null, name: "Nigeria" }, { level, id: "a1", name: "X" }],
  });
  assert.equal(at("senate", "senatorial_district")?.noun, "senatorial district");
  assert.equal(at("senate", "state")?.noun, "state");
  assert.equal(at("house_of_reps", "federal_constituency")?.noun, "federal constituency");
  assert.equal(at("state_assembly", "state_constituency")?.noun, "state constituency");
  assert.equal(at("presidential", "state")?.noun, "state");
  assert.equal(at("presidential", "lga"), null);
  assert.equal(at("senate", "zone"), null);
  assert.equal(importHref("d1", "e1", "senatorial_district", "a1"),
    "/room/setup?tab=agents&day=d1&elections=e1&level=senatorial_district&area=a1");
  assert.equal(showsFollowUp({ child_level: "ward" }), true);
  assert.equal(showsFollowUp({ child_level: "lga" }), false);
});

// --- The upload form's area rules ------------------------------------------------------------

test("the area rules: several elections a state; a single Senate / Reps / Assembly also its own area", () => {
  const e = (type: string) => ({ type });
  assert.deepEqual(areaLevels([e("presidential"), e("senate"), e("house_of_reps")]), ["state"]);
  assert.deepEqual(areaLevels([e("senate")]), ["senatorial_district", "state"]);
  assert.deepEqual(areaLevels([e("house_of_reps")]), ["federal_constituency", "state"]);
  assert.deepEqual(areaLevels([e("state_assembly")]), ["state_constituency", "state"]);
  assert.deepEqual(areaLevels([e("presidential")]), ["state"]);
  assert.deepEqual(areaLevels([e("governorship")]), ["state"]);
  assert.deepEqual(areaLevels([e("governorship"), e("state_assembly")]), ["state"]);
  assert.deepEqual(areaLevels([]), []);
  const day = [{ id: "p" }, { id: "s" }, { id: "r" }];
  assert.deepEqual(tickedInOrder(day, new Set(["r", "p"])).map((x) => x.id), ["p", "r"]);
  assert.equal(templateHref("d1", ["p", "s"], "state", "k"),
    "/api/v1/agent-lists/template?day=d1&elections=p%2Cs&level=state&area=k");
});

// --- The review state --------------------------------------------------------------------------

const upload = (more: Partial<AgentListUpload> = {}): AgentListUpload => ({
  id: "u1", election_day_id: "d1", election_day_label: "Day 1",
  elections: [{ id: "p", type: "presidential", short_label: "Presidential" }, { id: "s", type: "senate", short_label: "Senate" }],
  area_level: "state", area_id: "s1", area_label: "Kano", state_id: "s1", state_name: "KANO",
  filename: "kano.xlsx", status: "ready", phase: null, progress_done: 10, progress_total: 10,
  counts: { rows: 10, new: 6, new_people: 4, unchanged: 1, conflicts: 2, problems: 1, assignments: 14, area_pus: 12,
            pu_taken: 1, phone_elsewhere: 1, name_differs: 0 },
  decided: 0, undecided: 2, outcome: null, error: null,
  created_at: "2026-11-28T10:00:00Z", expires_at: "2026-11-29T10:00:00Z", confirmed_at: null, ...more,
});

test("the review: working, then decide every conflict, then confirm", () => {
  const reading = upload({ status: "reading", counts: null, phase: "Checking polling units", progress_done: 2500, progress_total: 13000 });
  assert.equal(reviewStep(reading).key, "working");
  assert.equal(reviewStep(reading).text, "Checking polling units…");
  assert.equal(progressPercent(reading), 19);
  assert.equal(progressPercent(upload({ status: "queued", counts: null, progress_total: 0 })), null);
  assert.equal(progressPercent(upload()), 100);

  const waiting = upload();
  assert.equal(reviewStep(waiting).key, "decide");
  assert.equal(reviewStep(waiting).text, "Choose Replace or Cancel for 2 conflicts before you confirm.");
  assert.equal(canConfirm(waiting), false);
  assert.equal(canConfirm(upload({ decided: 1, undecided: 1 })), false);
  const decided = upload({ decided: 2, undecided: 0 });
  assert.equal(canConfirm(decided), true);
  assert.equal(reviewStep(decided).text, "Nothing is saved until you confirm.");
});

test("an upload with nothing to save cannot be confirmed; failures say why", () => {
  const same = upload({ undecided: 0, counts: { ...upload().counts!, new: 0, conflicts: 0, unchanged: 9 } });
  assert.equal(reviewStep(same).key, "nothing");
  assert.equal(canConfirm(same), false);
  assert.equal(reviewStep(upload({ status: "failed", error: "Missing column(s): phone." })).text, "Missing column(s): phone.");
  assert.equal(reviewStep(upload({ status: "abandoned", error: "Not confirmed within 24 hours." })).key, "abandoned");
  assert.equal(reviewStep(upload({ status: "confirming", phase: null, counts: upload().counts })).text, "Saving the list…");
});

test("the tiles and the outcome line", () => {
  assert.deepEqual(reviewTiles(upload().counts!).map((t) => [t.label, t.value, t.tone]), [
    ["New on the list", 6, ""], ["Unchanged", 1, ""], ["Conflicts", 2, "warning"], ["Problems", 1, "danger"],
  ]);
  assert.equal(outcomeText({ added: 6, replaced: 1, moved: 0, renamed: 0, cancelled: 1, changed_since_review: 0 }),
    "6 election assignments added · 1 agent replaced · 1 row cancelled.");
  assert.equal(outcomeText({ added: 3, moved: 1, carried: 2 }),
    "3 election assignments added · 1 agent moved · 2 elections moved with their agents.");
  assert.equal(outcomeText({ added: 0, unchanged: 9 }), "Nothing changed: the list was already up to date.");
  // The review said "3 new": 2 polling-unit agents and 1 ward agent. The save counts all three.
  assert.equal(outcomeText({ added: 2, coalition_added: 1, coalition_replaced: 0, coalition_moved: 0 }),
    "2 election assignments added · 1 coalition agent added.");
  assert.equal(outcomeText({ added: 0, coalition_added: 0, coalition_moved: 2 }), "2 coalition agents moved.");
});

test("polling units listed with no agent are said in words, not counted as problems", () => {
  assert.equal(noAgentText({}), null);
  assert.equal(noAgentText({ no_agent: 0 }), null);
  assert.equal(noAgentText({ no_agent: 1 }),
    "1 polling unit in the file has no agent (a code with no name and no phone). Nothing is saved for it; it stays without an agent.");
  assert.equal(noAgentText({ no_agent: 1240 }, (n) => n.toLocaleString("en-GB")),
    "1,240 polling units in the file have no agent (a code with no name and no phone). Nothing is saved for them; they stay without an agent.");
});
