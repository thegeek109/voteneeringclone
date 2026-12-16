import assert from "node:assert/strict";
import test from "node:test";

import {
  comparisonHref,
  escalationTone,
  evidencePackUrl,
  fetcherState,
  FILTERS,
  isEscShow,
  isShow,
  legalMayOpen,
  lineCheck,
  listHref,
  nextMoves,
  pair,
  partyColumns,
  signed,
  statusTone,
  textProblem,
  type FetcherHealth,
  type Line,
} from "../src/lib/inec/inec.ts";

test("leader changes is danger red; every other difference is amber", () => {
  assert.equal(statusTone("leader_changes"), "danger");
  assert.equal(statusTone("differs"), "flag");
  assert.equal(statusTone("irev_unclear"), "flag");
  // Stored, not read yet: neutral, not a flag and not "Not on IReV yet".
  assert.equal(statusTone("reading_irev"), "none");
  assert.ok(FILTERS.some((f) => f.id === "reading_irev" && f.label === "Reading INEC's image"));
  assert.equal(statusTone("match"), "ok");
  assert.equal(statusTone("not_on_irev"), "wait");
  assert.equal(statusTone("no_agent_result"), "none");
  assert.equal(statusTone("leader_changes", true), "explained");
});

test("every filter has a text label", () => {
  for (const f of FILTERS) assert.ok(f.label.length > 0);
  assert.ok(isShow("escalated") && isShow("all") && !isShow("bogus") && !isShow(null));
  assert.ok(isEscShow("open") && !isEscShow("whatever"));
});

test("signed differences and agent · IReV pairs", () => {
  assert.equal(signed(30), "+30");
  assert.equal(signed(-1250), "−1,250");
  assert.equal(signed(0), "0");
  assert.equal(signed(null), "");
  assert.equal(pair(48, 18), "48 · 18");
  assert.equal(pair(71, null), "71 · —");
});

test("the list shows the client's party (CLIENT_PARTY) and its nearest rival", () => {
  const totals = [
    { code: "ADC", label: "ADC", agent: 9, irev: 9 },
    { code: "APC", label: "APC", agent: 97, irev: 98 },
    { code: "PDP", label: "PDP", agent: 118, irev: 117 },
    { code: "OTHERS", label: "All other parties", agent: 500, irev: 500 },
  ];
  assert.deepEqual(partyColumns(totals, "PDP"), ["PDP", "APC"]);
  assert.deepEqual(partyColumns(totals.filter((t) => t.code !== "PDP"), "PDP"), ["APC", "ADC"]);
  // No client party set: the two parties with the most agent-reported votes.
  assert.deepEqual(partyColumns(totals, null), ["PDP", "APC"]);
  assert.deepEqual(partyColumns(totals, "APC"), ["APC", "PDP"]);
});

test("a line's check says why, never colour alone", () => {
  const line = (over: Partial<Line>): Line => ({
    kind: "field", key: "valid", label: "Total valid votes", number: 7, agent: 82, irev: 82,
    differs: false, difference: 0, missing: false, unsure: false, ...over,
  });
  assert.deepEqual(lineCheck(line({}), false), { label: "Match", tone: "ok" });
  assert.deepEqual(lineCheck(line({ differs: true, irev: 83, difference: 1 }), false), { label: "Differs", tone: "flag" });
  assert.deepEqual(lineCheck(line({ unsure: true }), false), { label: "Unsure", tone: "flag" });
  assert.deepEqual(lineCheck(line({ unsure: true }), true), { label: "Match", tone: "ok" });
  assert.deepEqual(lineCheck(line({ missing: true, irev: null }), false), { label: "Not read", tone: "flag" });
  assert.deepEqual(lineCheck(line({ missing: true, irev: null, cant_read: true }), true), { label: "Can't read", tone: "flag" });
});

test("escalation moves: closing and reopening need a note", () => {
  assert.deepEqual(nextMoves("new").map((m) => m.to), ["handling", "seen"]);
  assert.deepEqual(nextMoves("handling"), [{ to: "closed", label: "Close case", needsNote: true }]);
  assert.equal(nextMoves("closed")[0].needsNote, true);
  assert.equal(escalationTone("new"), "danger");
  assert.equal(escalationTone("closed"), "ok");
  assert.equal(textProblem("  ", "a reason"), "Give a reason.");
  assert.equal(textProblem("x".repeat(1001), "a note"), "Keep a note under 1000 characters.");
  assert.equal(textProblem("Objection raised", "a note"), null);
});

test("links keep the PU code as text and name the election", () => {
  assert.equal(comparisonHref("31-12-02-006", "e1"), "/room/inec/pu?code=31-12-02-006&election=e1");
  assert.equal(listHref("attention"), "/room/inec");
  assert.equal(listHref("match", "e1", 2), "/room/inec?show=match&election=e1&page=2");
  assert.equal(evidencePackUrl("31-12-02-006", "e1"), "/api/v1/inec/polling-units/31-12-02-006/evidence-pack?election=e1");
});

test("the legal team only opens the legal desk, the comparison and evidence", () => {
  for (const ok of ["/room/legal", "/room/inec", "/room/inec/pu", "/room/evidence"]) assert.ok(legalMayOpen(ok), ok);
  for (const no of ["/room", "/room/overview", "/room/results", "/room/flags", "/room/setup", "/room/pu", "/room/inecx"]) {
    assert.ok(!legalMayOpen(no), no);
  }
});

test("fetcherState says what the IReV fetcher is doing, a block first", () => {
  const now = Date.parse("2027-02-06T15:00:00Z");
  const base: FetcherHealth = {
    election_id: "e", election_name: "Governorship", mapped: true, irev_election_id: "6a7f788adcbc755a763f082a",
    irev_election_name: null, enabled: true, set_at: null, reachable: true, last_attempt_at: null,
    last_success_at: "2027-02-06T14:55:00Z", last_cycle_ms: 4000, wards_checked: 3, pus_with_result: 10,
    pus_published: 4, documents_fetched: 4, requests_made: 9, last_error: null, last_error_at: null,
    paused_until: null, pause_reason: null, fetch_every_minutes: 5, max_requests_per_second: 2,
    paused_by_admin: false, admin_paused_at: null, admin_paused_by: null, admin_pause_note: null,
    slow_pass_minutes: 60, watch_states: [{ code: "31", name: "Plateau" }], watch_wards: 325, watch_wards_fresh: 325,
    other_wards: 8484, other_wards_fresh: 4000, pus_posted: 12000,
  };
  // The admin's pause comes before IReV's own, and says why.
  const both = { ...base, paused_by_admin: true, admin_pause_note: "Checking the mapping", paused_until: "2027-02-06T16:00:00Z", pause_reason: "HTTP 429" };
  assert.deepEqual(fetcherState(both, now), { label: "Paused by an admin", tone: "flag", text: "Nothing is fetched until an admin resumes it: Checking the mapping" });
  assert.match(fetcherState(base, now).text, /Watch states \(Plateau\) every 5 min; the rest of the country about every 60 min/);
  assert.equal(fetcherState({ ...base, mapped: false }, now).label, "Not set up");
  assert.equal(fetcherState({ ...base, enabled: false }, now).label, "Off");
  assert.equal(fetcherState({ ...base, reachable: null }, now).label, "Waiting");
  assert.deepEqual(fetcherState(base, now).tone, "ok");
  const stopped = fetcherState({ ...base, paused_until: "2027-02-06T15:30:00Z", pause_reason: "HTTP 429 (too many requests)" }, now);
  assert.equal(stopped.label, "Stopped by IReV");
  assert.equal(stopped.tone, "danger");
  assert.match(stopped.text, /HTTP 429/);
  // A pause that has ended no longer shows.
  assert.equal(fetcherState({ ...base, paused_until: "2027-02-06T14:00:00Z" }, now).label, "IReV reachable");
  assert.equal(fetcherState({ ...base, reachable: false, last_error: "no answer" }, now).label, "IReV not reachable");
  const later = { ...base, last_error: "HTTP 404", last_error_at: "2027-02-06T14:58:00Z" };
  assert.equal(fetcherState(later, now).label, "Reachable, last fetch had a problem");
});
