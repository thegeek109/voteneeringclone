import assert from "node:assert/strict";
import test from "node:test";

import {
  aliasOffer,
  clearMatch,
  electionFromSearch,
  heardText,
  isHoldToTalkKey,
  isTypedCallKey,
  lastFour,
  mergeAlternatives,
  nearFromLocation,
  nextLang,
  voiceFindPath,
} from "../src/lib/calls/voice.ts";

const alt = (...t: string[]) => t.map((transcript) => ({ transcript }));

test("listening: Nigerian English first, then British English, then the browser's own", () => {
  assert.equal(nextLang("en-NG"), "en-GB");
  assert.equal(nextLang("en-GB"), "");
  assert.equal(nextLang(""), null);
});

test("the browser's alternatives are merged: tidied, repeats dropped, at most 5", () => {
  assert.deepEqual(mergeAlternatives([alt("call Gang", "call gang", "Call Gyang ", "call gun")]), ["call Gang", "Call Gyang", "call gun"]);
  // A held space bar can give several pieces: the i-th guesses are joined.
  assert.deepEqual(mergeAlternatives([alt("call", "cole"), alt("Dauda", "Doda", "dowda")]), ["call Dauda", "cole Doda", "call dowda"]);
  assert.deepEqual(mergeAlternatives([alt("a1", "a2", "a3", "a4", "a5", "a6")]).length, 5);
  assert.deepEqual(mergeAlternatives([]), []);
  assert.deepEqual(mergeAlternatives([alt("  ")]), []);
});

test("all alternatives go to the server, with the election and the area on screen", () => {
  assert.equal(heardText("Call Gang."), "Gang");
  assert.equal(heardText("please ring the polling unit 006"), "polling unit 006");
  assert.equal(
    voiceFindPath(["call gang", "call gyang"], { election: "e1", near: "ward:w1" }),
    "/agents/voice-find?q=call+gang&q=call+gyang&election=e1&near=ward%3Aw1",
  );
  assert.equal(voiceFindPath(["a", "b", "c", "d", "e", "f"]).split("q=").length - 1, 5);
  assert.equal(nearFromLocation("/room/pu", "?code=31-12-02-006&election=e1"), "polling_unit:31-12-02-006");
  assert.equal(nearFromLocation("/room/results", "?election=e1&within=lga:L1&within=ward:W1"), "ward:W1");
  assert.equal(nearFromLocation("/room/results", "?within=zone:Z&within=state:S&within=lga:L1"), "lga:L1");
  assert.equal(nearFromLocation("/room/results", "?area=lga:L2"), "lga:L2");
  assert.equal(nearFromLocation("/room/agents", "?election=e1"), null);
  assert.equal(electionFromSearch("?election=e1&within=lga:L1"), "e1");
  assert.equal(electionFromSearch(""), null);
});

test("one clear match dials after the countdown; otherwise the list", () => {
  assert.deepEqual(clearMatch([{ score: 100 }]), { score: 100 });
  assert.deepEqual(clearMatch([{ score: 100 }, { score: 70 }]), { score: 100 });
  assert.equal(clearMatch([{ score: 100 }, { score: 90 }]), null); // too close to the next
  assert.equal(clearMatch([{ score: 75 }]), null); // not sure enough on its own
  assert.equal(clearMatch([]), null);
});

test("hold-to-talk never fires in a text box; Ctrl+K or Cmd+K types", () => {
  const space = (target: { tagName?: string; isContentEditable?: boolean } | null, more = {}) => isHoldToTalkKey({ key: " ", target, ...more });
  assert.equal(space({ tagName: "BODY" }), true);
  assert.equal(space({ tagName: "BUTTON" }), true);
  assert.equal(space({ tagName: "INPUT" }), false);
  assert.equal(space({ tagName: "textarea" }), false);
  assert.equal(space({ tagName: "SELECT" }), false);
  assert.equal(space({ tagName: "DIV", isContentEditable: true }), false);
  assert.equal(space({ tagName: "BODY" }, { ctrlKey: true }), false);
  assert.equal(space({ tagName: "BODY" }, { repeat: true }), false);
  assert.equal(isHoldToTalkKey({ key: "a", target: { tagName: "BODY" } }), false);
  assert.equal(isTypedCallKey({ key: "k", ctrlKey: true }), true);
  assert.equal(isTypedCallKey({ key: "K", metaKey: true }), true);
  assert.equal(isTypedCallKey({ key: "k" }), false);
  assert.equal(isTypedCallKey({ key: "k", ctrlKey: true, shiftKey: true }), false);
});

test("offer to save what was heard as another name only when the name differs", () => {
  assert.equal(aliasOffer("call Gang", { full_name: "Gyang Dung", matched: "name" }), "Gang");
  assert.equal(aliasOffer("Mama Ngozi", { full_name: "Ngozi Okafor", matched: "name" }), "Mama Ngozi");
  assert.equal(aliasOffer("call gyang", { full_name: "Gyang Dung", matched: "name" }), null); // the name itself
  assert.equal(aliasOffer("dung gyang", { full_name: "Gyang Dung", matched: "name" }), null);
  assert.equal(aliasOffer("baba", { full_name: "Gyang Dung", matched: "alias" }), null); // found by another name already
  assert.equal(aliasOffer("call 006", { full_name: "Gyang Dung", matched: "pu_code" }), null);
  assert.equal(aliasOffer("polling unit garkawa", { full_name: "Gyang Dung", matched: "name" }), null);
  assert.equal(aliasOffer("g", { full_name: "Gyang Dung", matched: "name" }), null);
});

test("never a full number: the last 4 digits only", () => {
  assert.equal(lastFour("+2348031234417"), "…4417");
  assert.equal(lastFour(null), "No number");
});
