import assert from "node:assert/strict";
import { test } from "node:test";
import {
  actionsFor,
  alertLine,
  CATEGORIES,
  categoryLabel,
  holdText,
  incidentsHref,
  newAlertIds,
  phoneStatus,
  positionText,
  severityTone,
  statusTone,
} from "../src/lib/incidents/incidents.ts";

test("the eight kinds of incident, in the agent's order, with the server's keys", () => {
  assert.deepEqual(CATEGORIES.map((c) => c.label), [
    "Violence or threats", "Vote buying", "Ballot snatching", "Materials late", "BVAS not working",
    "Agents blocked", "Result sheet problem", "Other",
  ]);
  assert.equal(categoryLabel("bvas_not_working"), "BVAS not working");
  assert.equal(categoryLabel(null), "Incident");
});

test("the hold counts down, then asks to confirm", () => {
  assert.equal(holdText(null), null);
  assert.equal(holdText(0), "Keep holding… 2.0 s");
  assert.equal(holdText(800), "Keep holding… 1.2 s");
  assert.equal(holdText(2_000), "Release to confirm");
});

test("position and phone status in plain words", () => {
  assert.equal(positionText({ accuracy_m: 12.4 }), "Found · within 12 m");
  assert.equal(positionText({ accuracy_m: null }), "Found");
  assert.equal(positionText(null, true), "Looking…");
  assert.equal(positionText(null), "Not available");
  assert.deepEqual(phoneStatus({ status: "received", needsRetry: false }), { label: "Sent", tone: "ok" });
  assert.deepEqual(phoneStatus({ status: "saved_on_phone", needsRetry: false }), { label: "Waiting to send", tone: "wait" });
  assert.deepEqual(phoneStatus({ status: "saved_on_phone", needsRetry: true }), { label: "Not sent", tone: "error" });
});

test("room: tones, links and the actions each person may take", () => {
  assert.equal(severityTone({ kind: "danger", severity: "critical" }), "danger");
  assert.equal(severityTone({ kind: "report", severity: "serious" }), "warning");
  assert.equal(severityTone({ kind: "report", severity: "low" }), "none");
  assert.equal(statusTone("open"), "danger");
  assert.equal(statusTone("resolved"), "ok");
  assert.equal(incidentsHref(), "/room/incidents");
  assert.equal(incidentsHref({ show: "critical", id: "x" }), "/room/incidents?show=critical&id=x");
  const base = { status: "open" as const, handled_by_me: false, can_act: true, level: "polling_unit" };
  assert.deepEqual(actionsFor(base), ["take", "note", "resolve", "legal"]);
  assert.deepEqual(actionsFor({ ...base, status: "handling", handled_by_me: true }), ["note", "resolve", "legal"]);
  assert.deepEqual(actionsFor({ ...base, level: "ward" }), ["take", "note", "resolve"]);
  assert.deepEqual(actionsFor({ ...base, status: "resolved" }), ["reopen"]);
  assert.deepEqual(actionsFor({ ...base, can_act: false }), []); // legal reads only
});

test("the alarm sounds only for alerts not seen before", () => {
  assert.deepEqual(newAlertIds([], [{ id: "a" }]), ["a"]);
  assert.deepEqual(newAlertIds(["a"], [{ id: "a" }, { id: "b" }]), ["b"]);
  assert.deepEqual(newAlertIds(["a", "b"], [{ id: "b" }]), []);
  assert.equal(
    alertLine({ id: "a", ref: "INC-0001", agent: "Ada Musa", agent_id: "u", agent_phone: null, place: "31-09-13-004 · LEA Pri",
                pu_code: "31-09-13-004", time_text: "14:22", received_at: "", position: "Found · within 12 m",
                is_test: false, day_id: "d", can_act: true }),
    "Ada Musa · 31-09-13-004 · LEA Pri · 14:22 · Found · within 12 m",
  );
});
