import assert from "node:assert/strict";
import { test } from "node:test";
import { roomPhoneLink } from "../src/lib/format/phone.ts";

test("a set number is a tap-to-call link in +234 form", () => {
  assert.deepEqual(roomPhoneLink("+2348031234567"), { href: "tel:+2348031234567", text: "+234 803 123 4567" });
  assert.deepEqual(roomPhoneLink("+2347011112222"), { href: "tel:+2347011112222", text: "+234 701 111 2222" });
});

test("no number, or anything that is not one, shows no number (never a placeholder)", () => {
  for (const v of [null, undefined, "", "[SITUATION ROOM NUMBER]", "08031234567", "+234803123", "+2341234567890"]) {
    assert.equal(roomPhoneLink(v), null, String(v));
  }
});
