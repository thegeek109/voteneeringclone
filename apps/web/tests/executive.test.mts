import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { menuFor } from "../src/lib/room/menu.ts";
import {
  EXEC_HOME,
  EXEC_LEADERSHIP,
  POLL_MS,
  SNAPSHOT_AFTER_MS,
  axisLabel,
  divergingBars,
  executiveMayOpen,
  isNew,
  leadLine,
  loadSnapshot,
  marginPill,
  newSince,
  noteArrivals,
  raceHref,
  saveSnapshot,
  sinceLastLooked,
  snapshotKey,
  takeSnapshot,
  testLabel,
  trendGeometry,
  twoPartyShare,
  type ExecIncident,
  type Snapshot,
} from "../src/lib/executive/executive.ts";
import { ownLead } from "../src/lib/results/summary.ts";
import { addableRoles, EMPTY_NEW_STAFF, newStaffBody, newStaffProblem } from "../src/lib/staff/staff.ts";

test("executives open only their pages, and the menu holds only the dashboard", () => {
  for (const p of [EXEC_HOME, EXEC_LEADERSHIP, `${EXEC_HOME}/incidents/abc`]) assert.ok(executiveMayOpen(p), p);
  for (const p of ["/room", "/room/overview", "/room/incidents", "/room/staff", "/room/executive-other"]) {
    assert.ok(!executiveMayOpen(p), p);
  }
  assert.deepEqual(menuFor("executive").flatMap((g) => g.items).map((i) => i.href), [EXEC_HOME]);
  for (const role of ["coordinator", "admin", "super_admin", "legal"] as const) {
    assert.ok(!menuFor(role).flatMap((g) => g.items).some((i) => i.href === EXEC_HOME), role);
  }
  assert.equal(raceHref({ election_id: "e1", area_id: "a1" }), `${EXEC_HOME}?election=e1&area=a1`);
});

test("pages ask every 10 seconds; a new incident is marked; the first load marks nothing", () => {
  assert.ok(POLL_MS <= 10_000);
  assert.equal(SNAPSHOT_AFTER_MS, 60_000);
  const first = noteArrivals(null, [{ id: "a" }, { id: "b" }], 1_000);
  assert.ok(!isNew(first, "a", 1_000) && !isNew(first, "b", 1_000));
  const second = noteArrivals(first, [{ id: "c" }, { id: "a" }], 11_000);
  assert.ok(isNew(second, "c", 11_000));
  assert.ok(!isNew(second, "a", 11_000));
  assert.ok(!second.has("b"));
  const third = noteArrivals(second, [{ id: "c" }, { id: "a" }], 21_000);
  assert.ok(isNew(third, "c", 21_000), "keeps its first-seen time");
  assert.ok(!isNew(third, "c", 11_000 + 60_000), "a minute later it is no longer new");
});

test("the lead: one rule with the API (packages/lead/vectors.json); All other parties is never the rival", () => {
  const vectors = JSON.parse(readFileSync(new URL("../../../packages/lead/vectors.json", import.meta.url), "utf8")) as {
    cases: Array<{
      name: string;
      parties: string[];
      totals: Record<string, number>;
      own: string | null;
      rival: string | null;
      lead: number | null;
    }>;
  };
  assert.ok(vectors.cases.length >= 8);
  for (const c of vectors.cases) {
    const got = ownLead(c.parties.map((code) => ({ code, name: code })), c.totals, c.own);
    if (c.lead === null) {
      assert.equal(got, null, c.name);
      continue;
    }
    assert.equal(got?.rival?.code ?? null, c.rival, c.name);
    assert.equal(got?.lead, c.lead, c.name);
  }
});

test("the hero says 'Behind by' when the rival leads; shares and pills", () => {
  assert.deepEqual(leadLine({ margin: 6305 }), { label: "Your lead", figure: "+6,305" });
  assert.deepEqual(leadLine({ margin: -557 }), { label: "Behind by", figure: "557" });
  assert.equal(twoPartyShare(48210, 41905), 53.5);
  assert.equal(twoPartyShare(0, 0), null);
  assert.deepEqual(marginPill(388, "PDP", "APC"), { text: "PDP +388", ours: true });
  assert.deepEqual(marginPill(-412, "PDP", "APC"), { text: "APC +412", ours: false });
  assert.equal(testLabel("Counted", true), "TEST · Counted");
  assert.equal(testLabel("Counted", false), "Counted");
});

test("the diverging bar is scaled to the largest margin; nothing approved, no bar", () => {
  const bars = divergingBars([
    { margin: -412, approved: 96 },
    { margin: 2071, approved: 76 },
    { margin: 1035, approved: 10 },
    { margin: 9999, approved: 0 },
  ]);
  assert.deepEqual(bars[0], { left: 19.9, right: 0 });
  assert.deepEqual(bars[1], { left: 0, right: 100 });
  assert.deepEqual(bars[2], { left: 0, right: 50 });
  assert.deepEqual(bars[3], { left: 0, right: 0 }, "an area with nothing approved is not the scale");
  assert.deepEqual(divergingBars([{ margin: 0, approved: 3 }]), [{ left: 0, right: 0 }]);
});

test("the trend chart: a 0 line, a scale, the rival's best moment marked, the current value at the end", () => {
  assert.equal(trendGeometry([{ at: "2027-01-16T15:00:00Z", margin: 10, rival: "APC" }], 330, 150), null);
  const g = trendGeometry(
    [
      { at: "2027-01-16T15:00:00Z", margin: 100, rival: "APC" },
      { at: "2027-01-16T15:10:00Z", margin: -310, rival: "APC" },
      { at: "2027-01-16T20:48:00Z", margin: 6305, rival: "ADC" },
    ],
    330,
    150,
  );
  assert.ok(g);
  assert.equal(g.end.label, "+6,305");
  assert.equal(g.low?.label, "APC ahead by 310 at 16:10");
  assert.ok(g.ticks.some((t) => t.label === "0"));
  assert.ok(g.zeroY > g.end.y, "a lead is drawn above the 0 line");
  assert.ok(g.low && g.low.y > g.zeroY, "the rival's lead is drawn below it");
  assert.equal(g.times[0].label, "16:00");
  const ahead = trendGeometry(
    [
      { at: "2027-01-16T15:00:00Z", margin: 10, rival: "APC" },
      { at: "2027-01-16T16:00:00Z", margin: 20, rival: "APC" },
    ],
    330,
    150,
  );
  assert.equal(ahead?.low, null, "no marker when the rival never led");
  assert.equal(axisLabel(6000), "+6k");
  assert.equal(axisLabel(-2500), "−2.5k");
  assert.equal(axisLabel(0), "0");
});

const T0 = Date.parse("2027-01-16T20:30:00Z");

function incident(id: string, minutesAfter: number, severity: ExecIncident["severity"], lga = "Jos North"): ExecIncident {
  return {
    id,
    ref: id,
    is_test: false,
    title: "Ballot snatching",
    danger: false,
    severity,
    severity_label: severity[0].toUpperCase() + severity.slice(1),
    status: "open",
    received_at: new Date(T0 + minutesAfter * 60_000).toISOString(),
    lga,
    ward: null,
    pu_code: null,
    place: lga,
    has_photo: false,
  };
}

function child(id: string, area_name: string, margin: number, approved: number) {
  return { id, area_name, our_votes: 0, rival_votes: 0, margin, approved, units: 100, differs: 0 };
}

const VIEW = {
  lead: { own: "PDP", own_votes: 0, rival: "APC", rival_votes: 0, margin: 5885, standing: "ahead" as const, standing_label: "Ahead" },
  approved: 374,
  children: [child("jn", "Jos North", -100, 90), child("bs", "Bassa", 500, 50), child("rj", "Riyom", 900, 40), child("none", "Wase", 0, 0)],
};

test("since you last looked: nothing on a first visit", () => {
  const now = takeSnapshot(VIEW, { items: [] }, T0);
  assert.equal(sinceLastLooked(null, now, { items: [] }, "APC").length, 0);
  assert.ok(now && !("none" in now.areas), "areas with nothing approved are not kept");
  assert.equal(takeSnapshot({ ...VIEW, lead: null }, null, T0), null, "no own party, nothing to compare");
});

test("since you last looked: units and margin, a new critical incident, an area that flipped; at most 3", () => {
  const before: Snapshot = {
    at: T0,
    margin: 5885,
    approved: 374,
    newestIncidentId: "old",
    areas: { jn: { name: "Jos North", margin: 120 }, bs: { name: "Bassa", margin: 500 }, rj: { name: "Riyom", margin: 900 } },
  };
  const later = {
    ...VIEW,
    approved: 412,
    lead: { ...VIEW.lead, margin: 6305 },
    children: VIEW.children.map((c) => (c.id === "jn" ? { ...c, margin: -412 } : c)),
  };
  const feed = { items: [incident("new1", 14, "critical"), incident("low1", 10, "low"), incident("old", -5, "critical")] };
  const changes = sinceLastLooked(before, takeSnapshot(later, feed, T0 + 18 * 60_000), feed, "APC");
  assert.deepEqual(
    changes.map((c) => c.text),
    [
      "38 more units approved. Your lead grew by 420.",
      "New critical incident in Jos North: ballot snatching.",
      "Jos North flipped: APC now ahead by 412.",
    ],
  );
  assert.deepEqual(changes.map((c) => c.icon), ["+38", "!", "⇄"]);
  assert.equal(newSince(feed.items, before), 2, "every incident since counts on the tab");
  assert.equal(newSince(feed.items, null), 0, "nothing is new on a first visit");
});

test("since you last looked: a new closest lead when nothing flipped; several incidents in one line", () => {
  const before: Snapshot = {
    at: T0,
    margin: 1000,
    approved: 100,
    newestIncidentId: null,
    areas: { bs: { name: "Bassa", margin: 500 }, rj: { name: "Riyom", margin: 900 } },
  };
  const now: Snapshot = {
    at: T0 + 600_000,
    margin: 800,
    approved: 100,
    newestIncidentId: "b",
    areas: { bs: { name: "Bassa", margin: 700 }, rj: { name: "Riyom", margin: 388 } },
  };
  const feed = { items: [incident("b", 5, "serious", "Bassa"), incident("a", 3, "critical")] };
  assert.deepEqual(
    sinceLastLooked(before, now, feed, "APC").map((c) => c.text),
    [
      "Your lead shrank by 200.",
      "2 new critical or serious incidents, the latest in Bassa.",
      "Riyom is now your closest lead, at 388 votes.",
    ],
  );
  const behind = sinceLastLooked({ ...before, margin: -50 }, { ...now, margin: 30, areas: before.areas }, null, "APC");
  assert.deepEqual(behind.map((c) => c.text), ["The margin moved +80, to +30."]);
  assert.deepEqual(sinceLastLooked(before, { ...before, at: T0 + 1 }, { items: [] }, "APC"), [], "nothing changed, nothing said");
});

test("the snapshot is kept per user and race, and a broken store never breaks the page", () => {
  const store = new Map<string, string>();
  const storage = { getItem: (k: string) => store.get(k) ?? null, setItem: (k: string, v: string) => void store.set(k, v) };
  const key = snapshotKey("u1", { election_id: "e1", area_id: "a1" });
  assert.equal(key, "exec-seen:u1:e1:a1");
  assert.equal(loadSnapshot(storage, key), null);
  const snap = takeSnapshot(VIEW, null, T0);
  saveSnapshot(storage, key, snap);
  assert.deepEqual(loadSnapshot(storage, key), snap);
  store.set(key, "{not json");
  assert.equal(loadSnapshot(storage, key), null);
  const broken = {
    getItem: (): string | null => {
      throw new Error("denied");
    },
    setItem: (): void => {
      throw new Error("full");
    },
  };
  assert.equal(loadSnapshot(broken, key), null);
  assert.doesNotThrow(() => saveSnapshot(broken, key, snap));
  assert.equal(loadSnapshot(undefined, key), null);
});

test("super admins add executives: everything, or one election plus a state, a race's area, an LGA or a ward", () => {
  assert.ok(addableRoles("super_admin").includes("executive"));
  assert.ok(!addableRoles("admin").includes("executive"));
  const base = { ...EMPTY_NEW_STAFF, role: "executive" as const, full_name: "Eze", email: "eze@example.com" };
  assert.equal(newStaffProblem(base), null);
  assert.deepEqual(newStaffBody(base), { role: "executive", full_name: "Eze", email: "eze@example.com" });
  const one = { ...base, execScope: "one" as const };
  assert.equal(newStaffProblem(one), "Choose the election they see.");
  assert.equal(newStaffProblem({ ...one, execElectionId: "e" }), "Choose the state they see.");
  assert.equal(newStaffProblem({ ...one, execElectionId: "e", execLevel: "ward", lgaId: "l" }), "Choose the ward they see.");
  const senate = { ...one, execElectionId: "e", execLevel: "senatorial_district" as const };
  assert.equal(newStaffProblem(senate), "Choose the state first.");
  assert.equal(newStaffProblem({ ...senate, stateId: "s" }), "Choose the Senate district they see.");
  assert.equal(
    newStaffProblem({ ...senate, execLevel: "state_constituency", stateId: "s" }),
    "Choose the state constituency they see.",
  );
  assert.deepEqual(newStaffBody({ ...senate, stateId: "s", raceAreaId: "sd" }), {
    role: "executive",
    full_name: "Eze",
    email: "eze@example.com",
    exec_election_id: "e",
    exec_area_level: "senatorial_district",
    exec_area_id: "sd",
  });
  assert.deepEqual(newStaffBody({ ...one, execElectionId: "e", execLevel: "lga", lgaId: "l" }), {
    role: "executive",
    full_name: "Eze",
    email: "eze@example.com",
    exec_election_id: "e",
    exec_area_level: "lga",
    exec_area_id: "l",
  });
});
