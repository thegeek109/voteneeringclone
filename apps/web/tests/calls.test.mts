import assert from "node:assert/strict";
import { test } from "node:test";
import {
  CALL_FILTERS,
  callTime,
  canCall,
  isQuickFindKey,
  lastCallText,
  NO_OUTCOME,
  noteProblem,
  outcomeLabel,
  OUTCOMES,
  quickFindReady,
  telHref,
  type CallRecord,
} from "../src/lib/calls/calls.ts";

const call = (over: Partial<CallRecord> = {}): CallRecord => ({
  id: "c1",
  agent_id: "a1",
  agent_name: "Yakubu Danjuma",
  caller_name: "Bestman",
  started_at: "2026-11-21T22:41:00Z", // 23:41 in Lagos
  outcome: "no_answer",
  outcome_label: "No answer",
  note: null,
  pu_code: "31-12-02-006",
  ...over,
});

const SAME_EVENING = Date.parse("2026-11-21T22:55:00Z"); // 23:55 Lagos, same day
const NEXT_MORNING = Date.parse("2026-11-21T23:30:00Z"); // 00:30 Lagos on 22 Nov

test("last call reads time (Lagos) · who · outcome", () => {
  assert.equal(lastCallText(call(), SAME_EVENING), "Last call 23:41 · Bestman · No answer");
  assert.equal(lastCallText(null), "Never called");
  assert.equal(lastCallText(call({ outcome: null }), SAME_EVENING), `Last call 23:41 · Bestman · ${NO_OUTCOME}`);
});

test("a call from an earlier Lagos day shows its date", () => {
  // 23:41 on 21 Nov seen at 00:30 on 22 Nov (Lagos), though both are 21 Nov in UTC.
  assert.equal(callTime(call().started_at, NEXT_MORNING), "21 Nov 23:41");
  assert.equal(callTime(call().started_at, SAME_EVENING), "23:41");
});

test("the Call link dials the full +234 number", () => {
  assert.equal(telHref("+2348031234567"), "tel:+2348031234567");
  assert.equal(telHref("+234 803 123 4567"), "tel:+2348031234567");
});

test("outcomes are the five one-tap choices, with a label for none", () => {
  assert.deepEqual(OUTCOMES.map((o) => o.label), ["Reached", "No answer", "Switched off", "Busy", "Wrong number"]);
  assert.equal(outcomeLabel("wrong_number"), "Wrong number");
  assert.equal(outcomeLabel(null), "No outcome recorded");
});

test("the note is optional and at most 280 characters", () => {
  assert.equal(noteProblem(""), null);
  assert.equal(noteProblem("x".repeat(280)), null);
  assert.equal(noteProblem(`  ${"x".repeat(280)}  `), null);
  assert.match(noteProblem("x".repeat(281)) ?? "", /280/);
});

test("coordinators, admins and super admins call; legal and agents do not", () => {
  assert.deepEqual(
    ["coordinator", "admin", "super_admin", "legal", "agent"].map(canCall),
    [true, true, true, false, false],
  );
});

test("the follow-up filters", () => {
  assert.deepEqual(CALL_FILTERS.map((f) => f.value), ["all", "not_reached_2h", "never_called", "wrong_number"]);
  assert.equal(CALL_FILTERS[1].label, "Not reached in the last 2 hours");
});

test("'/' opens quick find, except while typing or with a modifier", () => {
  assert.equal(isQuickFindKey({ key: "/", target: { tagName: "BODY" } }), true);
  assert.equal(isQuickFindKey({ key: "/", target: null }), true);
  assert.equal(isQuickFindKey({ key: "/", target: { tagName: "INPUT" } }), false);
  assert.equal(isQuickFindKey({ key: "/", target: { tagName: "textarea" } }), false);
  assert.equal(isQuickFindKey({ key: "/", target: { tagName: "DIV", isContentEditable: true } }), false);
  assert.equal(isQuickFindKey({ key: "/", ctrlKey: true, target: null }), false);
  assert.equal(isQuickFindKey({ key: "?", target: null }), false);
});

test("quick find searches from 2 characters (e.g. part of a name, or the last 4 digits)", () => {
  assert.equal(quickFindReady(" y "), false);
  assert.equal(quickFindReady("ya"), true);
  assert.equal(quickFindReady("4567"), true);
});
