import assert from "node:assert/strict";
import { test } from "node:test";
import {
  dayProgress,
  electionDayPath,
  formatElectionDate,
  formatElectionDay,
  formPath,
  formTitle,
  formView,
  isCheckedIn,
  nextForm,
  onDayElectionIds,
  ownElectionId,
  refusedCheckIn,
  serverStatusLabel,
  sortElections,
  tapOnPhone,
  type DayElection,
} from "../src/lib/election-day/day.ts";
import {
  DAY_1,
  DAY_2,
  EC8A_FIELDS,
  fixtureElectionDay,
  sampleElectionCopy,
} from "../src/lib/election-day/fixture.ts";
import type { ItemView } from "../src/lib/outbox/outbox.ts";
import { sampleAllowed } from "../src/lib/config/sample.ts";
import { draftFigures, nothingTyped, valuesFromFigures, wholeNumber } from "../src/lib/election-day/draft.ts";

const E = (id: string, status = "not_sent", extra: Partial<DayElection> = {}): DayElection => ({
  id,
  type: id,
  label: id,
  status,
  result_id: null,
  version_number: null,
  ...extra,
});

let seq = 0;
const item = (electionId: string, over: Partial<ItemView> = {}): ItemView => ({
  id: `item-${++seq}`,
  seq,
  kind: "result",
  electionId,
  puCode: "031-12-02-006",
  status: "saved_on_phone",
  statusLabel: "Saved on phone",
  error: null,
  needsRetry: false,
  clockAhead: false,
  waitingFor: null,
  createdAt: 0,
  receivedAt: null,
  server: null,
  photoItemId: null,
  tap: null,
  incident: null,
  incidentItemId: null,
  ...over,
});

test("day 1 has three forms and day 2 has two, all not sent", () => {
  const d1 = fixtureElectionDay(new Date("2027-01-16T08:00:00Z"));
  assert.equal(d1.date, DAY_1);
  assert.deepEqual(d1.elections.map((e) => e.label), ["Presidential", "Senate", "House of Representatives"]);
  const d2 = fixtureElectionDay(new Date("2027-02-06T08:00:00Z"));
  assert.equal(d2.date, DAY_2);
  assert.deepEqual(d2.elections.map((e) => e.label), ["Governorship", "State House of Assembly"]);
  for (const e of [...d1.elections, ...d2.elections]) assert.equal(serverStatusLabel(e.status).label, "Not sent");
  assert.equal(formatElectionDate(DAY_2), "Sat 6 Feb 2027");
});

test("the short Lagos date for headings: weekday, day, month", () => {
  assert.equal(formatElectionDay("2026-11-22"), "Sun 22 Nov");
  assert.equal(formatElectionDay(DAY_2), "Sat 6 Feb");
  assert.equal(formatElectionDay("not a date"), "not a date");
});

test("every status has words: Not sent and today's result statuses", () => {
  assert.equal(serverStatusLabel("not_sent").label, "Not sent");
  assert.equal(serverStatusLabel("awaiting_check").label, "Awaiting check");
  assert.equal(serverStatusLabel("flagged").label, "Flagged");
  assert.equal(serverStatusLabel("checked").label, "Checked");
  assert.equal(serverStatusLabel("rejected").label, "Rejected");
  assert.equal(serverStatusLabel("something_new").label, "something_new");
  for (const s of ["not_sent", "awaiting_check", "flagged", "checked", "rejected", "x"]) {
    assert.ok(serverStatusLabel(s).badgeClassName.length > 0);
  }
});

test("a form shows the phone's status while it waits, then the server's", () => {
  const nothing = formView(E("a"), []);
  assert.equal(nothing.label, "Not sent");
  assert.equal(nothing.sent, false);
  assert.equal(nothing.href, "/agent/forms/capture?election=a");

  const waiting = formView(E("a"), [item("a"), item("b")]);
  assert.equal(waiting.label, "Saved on phone");
  assert.equal(waiting.onPhone, true);
  assert.equal(waiting.sent, false);
  assert.equal(waiting.href, "/agent/forms/sent?election=a");

  const refused = formView(E("a"), [item("a", { needsRetry: true, error: "Refused." })]);
  assert.equal(refused.label, "Not sent, needs your attention");
  assert.equal(refused.problem, "Refused.");

  // The phone heard back before the day's list caught up.
  const received = formView(E("a"), [
    item("a", { status: "received", statusLabel: "Received",
                server: { resultId: "r1", versionId: "v1", versionNumber: 1, status: "flagged", statusLabel: "Flagged" } }),
  ]);
  assert.equal(received.label, "Flagged");
  assert.equal(received.sent, true);
  assert.equal(received.resultId, "r1");

  const server = formView(E("a", "checked", { result_id: "r9", version_number: 2 }), []);
  assert.equal(server.label, "Checked");
  assert.equal(server.versionNumber, 2);

  const correcting = formView(E("a", "awaiting_check", { result_id: "r9" }), [item("a", { kind: "correction", statusLabel: "Sending", status: "sending" })]);
  assert.equal(correcting.label, "Correction: Sending");
  assert.equal(correcting.sent, true);

  // Photos and other elections' items do not count (drafts: see the draft test).
  const ignored = formView(E("a"), [item("a", { kind: "photo" }), item("b")]);
  assert.equal(ignored.label, "Not sent");
});

test("progress says how many of the day's forms were sent, and which is next", () => {
  const forms = [
    formView(E("a", "awaiting_check", { result_id: "r1" }), []),
    formView(E("b"), [item("b")]),
    formView(E("c"), []),
  ];
  const p = dayProgress(forms);
  assert.equal(p.text, "1 of 3 sent");
  assert.equal(p.onPhone, 1);
  assert.equal(nextForm(forms)?.election.id, "c");
  assert.equal(nextForm(forms.slice(0, 2)), null);
  assert.equal(dayProgress([]).text, "0 of 0 sent");
});

test("checked in on the server or on this phone", () => {
  const day = fixtureElectionDay(new Date("2027-01-16T08:00:00Z"));
  assert.equal(isCheckedIn(day, []), false);
  assert.equal(isCheckedIn({ ...day, checked_in: true }, []), true);
  assert.equal(isCheckedIn(day, [item("x", { kind: "check_in" })]), true);
  assert.equal(isCheckedIn(null, [item("x", { kind: "check_in", status: "draft" })]), false);
});

test("form links carry the election id", () => {
  assert.equal(formPath("confirm", "e 1", { photo: "p1", correct: null }), "/agent/forms/confirm?election=e+1&photo=p1");
});

test("a sample form set-up copies the real election's rules and is marked sample", () => {
  const e = E("fx-senate", "not_sent", { label: "Senate" });
  const bare = sampleElectionCopy(null, e, "031-12-02-006");
  assert.equal(bare.sample, true);
  assert.deepEqual(bare.fields.map((f) => f.number), [1, 2, 3, 4, 5, 6, 7, 8]);
  assert.equal(bare.fields, EC8A_FIELDS);
  assert.equal(bare.polling_unit?.code, "031-12-02-006");
  const base = { ...bare, id: "real", sample: undefined, result_parties: [{ code: "PDP", name: "PDP" }], polling_unit: { code: "031-01-01-001" } };
  const built = sampleElectionCopy(base, e, null);
  assert.equal(built.id, "fx-senate");
  assert.deepEqual(built.result_parties, base.result_parties);
  assert.equal(built.polling_unit?.code, "031-01-01-001");
});

test("a check-in the server refused does not count, and is offered again", () => {
  const day = fixtureElectionDay(new Date("2027-01-16T08:00:00Z"));
  const refused = item("x", { kind: "check_in", needsRetry: true, error: "That polling unit code is not on our list." });
  assert.equal(isCheckedIn(day, [refused]), false);
  assert.equal(refusedCheckIn(day, [refused])?.error, "That polling unit code is not on our list.");
  assert.equal(refusedCheckIn({ ...day, checked_in: true }, [refused]), null);
  assert.equal(refusedCheckIn(day, [item("x", { kind: "check_in" })]), null);
});

test("forms are shown in the usual order whatever order the server sends", () => {
  const sorted = sortElections([E("r", "not_sent", { type: "house_of_reps" }), E("p", "not_sent", { type: "presidential" }),
                                E("x", "not_sent", { type: "local" }), E("s", "not_sent", { type: "senate" })]);
  assert.deepEqual(sorted.map((e) => e.id), ["p", "s", "r", "x"]);
});

test("short form titles for the phone", () => {
  assert.equal(formTitle({ type: "presidential", label: "2027 Presidential Election" }), "Presidential");
  assert.equal(formTitle({ type: "house_of_reps", label: "x" }), "House of Representatives");
  assert.equal(formTitle({ type: "local_council", label: "Local council" }), "Local council");
  assert.equal(formView(E("a", "not_sent", { type: "senate", label: "DEV Senate (test)" }), []).title, "Senate");
});


test("a draft typed but not sent shows as a draft and opens the confirm screen again", () => {
  const draft = item("a", { status: "draft", statusLabel: "Draft", photoItemId: "p1" });
  const f = formView(E("a"), [draft]);
  assert.equal(f.label, "Draft, not sent yet");
  assert.equal(f.hasDraft, true);
  assert.equal(f.sent, false);
  assert.equal(f.href, "/agent/forms/confirm?election=a&photo=p1");
  assert.equal(nextForm([f])?.election.id, "a"); // still to be sent
  // A correction draft after a sent result.
  const sent = item("a", { status: "received", statusLabel: "Received",
    server: { resultId: "r1", versionId: "v1", versionNumber: 1, status: "flagged", statusLabel: "Flagged" } });
  const corr = item("a", { kind: "correction", status: "draft", statusLabel: "Draft", photoItemId: "p2" });
  const c = formView(E("a", "flagged", { result_id: "r1", version_number: 1 }), [sent, corr]);
  assert.equal(c.label, "Correction draft, not sent yet");
  assert.equal(c.href, "/agent/forms/confirm?election=a&photo=p2&correct=1");
  // Once queued, the draft is no longer a draft.
  assert.equal(formView(E("a"), [item("a", { photoItemId: "p1" })]).label, "Saved on phone");
});

test("typed text and saved drafts convert both ways, keeping only whole numbers", () => {
  const values = { registered: "812", accredited: "", issued: "4x", "party:PDP": "190", "party:APC": "0" };
  const figures = draftFigures(values, ["registered", "accredited", "issued"], ["PDP", "APC", "LP"]);
  assert.deepEqual(figures, { fields: { registered: 812 }, parties: { PDP: 190, APC: 0 } });
  assert.deepEqual(valuesFromFigures(figures), { registered: "812", "party:PDP": "190", "party:APC": "0" });
  assert.equal(wholeNumber("12345678"), null);
  assert.equal(nothingTyped({ registered: " " }, "", ""), true);
  assert.equal(nothingTyped({}, "4182", ""), false);
});

test("accreditation and voting taps on this phone, unless refused", () => {
  const items = [item("x", { kind: "status_tap", tap: "voting_started" }),
                 item("x", { kind: "status_tap", tap: "accreditation_started", needsRetry: true })];
  assert.equal(tapOnPhone(items, "voting_started")?.tap, "voting_started");
  assert.equal(tapOnPhone(items, "accreditation_started"), null);
});

test("sample data only in development or a build that opts in", () => {
  assert.equal(sampleAllowed("development", undefined), true);
  assert.equal(sampleAllowed("test", undefined), true);
  assert.equal(sampleAllowed("production", undefined), false);
  assert.equal(sampleAllowed("production", "0"), false);
  assert.equal(sampleAllowed("production", "1"), true);
});


// --- Earlier elections the phone still holds something for -----------------------------------

test("the day asks the server to keep earlier elections the phone still holds", () => {
  assert.equal(electionDayPath(), "/me/election-day");
  assert.equal(electionDayPath([]), "/me/election-day");
  assert.equal(electionDayPath(["a", "b", "a"]), "/me/election-day?include=a%2Cb");
});

test("an earlier election is listed last, dated, and not counted in today's progress", () => {
  const earlier = E("presidential", "not_sent", { on_day: false, election_date: "2027-01-16" });
  const today = [E("governorship", "awaiting_check", { on_day: true }), E("state_assembly")];
  const sorted = sortElections([earlier, ...today]);
  assert.deepEqual(sorted.map((e) => e.id), ["governorship", "state_assembly", "presidential"]);
  const forms = sorted.map((e) => formView(e, [item("presidential", { status: "saved_on_phone", statusLabel: "Saved on phone" })]));
  assert.equal(forms[2].title, "Presidential (Sat 16 Jan 2027)");
  assert.equal(forms[2].onPhone, true);
  assert.equal(dayProgress(forms).text, "1 of 2 sent");
});

test("the agent's own election: first of their own day, never an earlier one; the sample day's first", () => {
  const e = (id: string, on_day?: boolean) => ({ id, on_day }) as unknown as DayElection;
  assert.equal(ownElectionId({ elections: [e("old", false), e("gov", true), e("sha")] }), "gov");
  assert.equal(ownElectionId({ elections: [e("old", false)] }), undefined);
  assert.equal(ownElectionId(null), undefined);
  assert.equal(ownElectionId({ elections: [e("fx-1"), e("fx-2")] }, true), "fx-1");
  assert.deepEqual(onDayElectionIds({ elections: [e("old", false), e("gov"), e("sha", true)] }), ["gov", "sha"]);
  assert.deepEqual(onDayElectionIds(null), []);
});

test("B7: while today's forms load, a form is named by the set-up the phone holds", async () => {
  const { formLabel } = await import("../src/lib/election-day/day.ts");
  assert.equal(formLabel(null, { name: "Governorship 2027" }), "Governorship 2027");
  assert.equal(formLabel({ title: "Governorship" }, { name: "Governorship 2027" }), "Governorship");
  assert.equal(formLabel(null, null), "this election");
});

test("B7: the camera button keeps its old rule; the reason line never turns it off", async () => {
  const { cameraOn, cameraOffReason } = await import("../src/lib/election-day/day.ts");
  const on = { busy: false, loading: false, ready: true, error: null, hasSetUp: true };
  // The old rule exactly: !(busy || !ready || !setUp), for every combination.
  for (const busy of [false, true])
    for (const ready of [false, true])
      for (const hasSetUp of [false, true])
        for (const loading of [false, true])
          for (const error of [null, "x"]) {
            const s = { busy, ready, hasSetUp, loading, error };
            assert.equal(cameraOn(s), !(busy || !ready || !hasSetUp), JSON.stringify(s));
            // A reason is shown exactly when the button is off and not busy.
            assert.equal(cameraOffReason(s) !== null, !cameraOn(s) && !busy, JSON.stringify(s));
          }
  // On while the form is not (yet) on today's list: only the set-up counts.
  assert.equal(cameraOn(on), true);
  assert.equal(cameraOffReason(on), null);
  assert.equal(cameraOffReason({ ...on, busy: true, ready: false }), null);
  assert.match(cameraOffReason({ ...on, loading: true, ready: false })!, /Loading today's forms/);
  assert.match(cameraOffReason({ ...on, ready: false, error: "x" })!, /did not load/);
  assert.match(cameraOffReason({ ...on, ready: false })!, /Getting the form ready/);
  assert.match(cameraOffReason({ ...on, hasSetUp: false })!, /not on the phone yet/);
});
