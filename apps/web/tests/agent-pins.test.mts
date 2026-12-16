import assert from "node:assert/strict";
import { test } from "node:test";
import {
  cleanPin,
  FORGOT_PIN,
  pinProblem,
  pinStatus,
  SLIP_NOTE,
  slipScopeLabel,
  spacedPin,
} from "../src/lib/agents/pins.ts";

test("cleanPin keeps up to six digits", () => {
  assert.equal(cleanPin("482 613"), "482613");
  assert.equal(cleanPin("48-26-13-77"), "482613");
  assert.equal(cleanPin("abc"), "");
});

test("sign-in needs exactly six digits", () => {
  assert.equal(pinProblem("482613"), null);
  for (const pin of ["", "4826", "48261", "4826137", "48261a"]) {
    assert.equal(pinProblem(pin), "Enter your 6-digit PIN.", pin);
  }
});

test("a PIN is shown in two groups of three", () => {
  assert.equal(spacedPin("482613"), "482 613");
  assert.equal(spacedPin("4826"), "4826");
});

test("PIN status always has a text label, and a lock wins", () => {
  assert.deepEqual(pinStatus({ has_pin: true, locked: false }), { key: "has_pin", label: "Has PIN", tone: "ok" });
  assert.deepEqual(pinStatus({ has_pin: false, locked: false }), { key: "no_pin", label: "No PIN", tone: "warning" });
  assert.deepEqual(pinStatus({ has_pin: true, locked: true }), { key: "locked", label: "Locked", tone: "danger" });
});

test("slip and help texts", () => {
  assert.equal(SLIP_NOTE, "Keep this private. Only the situation room can change your PIN.");
  assert.equal(FORGOT_PIN, "Forgot your PIN? Call the situation room.");
  assert.equal(slipScopeLabel("Mikang", "Garkawa Central"), "Garkawa Central ward, Mikang");
  assert.equal(slipScopeLabel("Mikang", null), "all of Mikang LGA");
});

test("a whole LGA is issued ward by ward, then its LGA coalition agent; one ward is one call", async () => {
  const { bulkPinRequests } = await import("../src/lib/agents/pins.ts");
  const wards = [{ id: "w1", name: "Garkawa North" }, { id: "w2", name: "Garkawa Central" }];
  assert.deepEqual(bulkPinRequests("l1", null, wards, true), [
    { label: "Ward 1 of 2: Garkawa North", body: { ward_id: "w1", only_without_pin: true } },
    { label: "Ward 2 of 2: Garkawa Central", body: { ward_id: "w2", only_without_pin: true } },
    { label: "the LGA coalition agent", body: { lga_id: "l1", lga_agents_only: true, only_without_pin: true } },
  ]);
  assert.deepEqual(bulkPinRequests("l1", wards[1], wards, false), [
    { label: "Garkawa Central", body: { ward_id: "w2", only_without_pin: false } },
  ]);
  // Ward list not loaded: fall back to one LGA call (which includes the coalition agents).
  assert.deepEqual(bulkPinRequests("l1", null, [], false), [
    { label: "the LGA", body: { lga_id: "l1", only_without_pin: false } },
  ]);
});

test("every call names the day chosen on the screen, and an SMS batch", async () => {
  const { bulkPinRequests } = await import("../src/lib/agents/pins.ts");
  const wards = [{ id: "w1", name: "Garkawa North" }];
  const calls = bulkPinRequests("l1", null, wards, false, { dayId: "test-day", deliver: "sms", batchId: "b1" });
  assert.equal(calls.length, 2);
  for (const c of calls) {
    assert.equal(c.body.day_id, "test-day");
    assert.equal(c.body.deliver, "sms");
    assert.equal(c.body.batch_id, "b1");
  }
  // "show" sends no deliver or batch (the API's default).
  const shown = bulkPinRequests("l1", wards[0], wards, false, { dayId: "d", deliver: "show", batchId: "b" });
  assert.deepEqual(shown[0].body, { ward_id: "w1", only_without_pin: false, day_id: "d" });
});

test("a slip names the polling unit, or the coalition agent's ward or LGA", async () => {
  const { slipArea } = await import("../src/lib/agents/pins.ts");
  const where = { pu_code: null, pu_name: null, ward_name: "Garkawa Central", lga_name: "Mikang" };
  assert.deepEqual(slipArea({ ...where, level: "ward" }), { code: null, text: "Ward agent · Garkawa Central ward, Mikang" });
  assert.deepEqual(slipArea({ ...where, level: "lga" }), { code: null, text: "LGA agent · Mikang LGA" });
  assert.deepEqual(slipArea({ ...where, level: "pu" }), { code: null, text: "No polling unit" });
  assert.deepEqual(slipArea({ ...where, level: "pu", pu_code: "31-12-02-006", pu_name: "Garkawa Pri. Sch." }),
    { code: "31-12-02-006", text: "Garkawa Pri. Sch." });
});
