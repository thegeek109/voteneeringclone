import assert from "node:assert/strict";
import { test } from "node:test";
import { errorMessage } from "../src/lib/api/client.ts";
import { formatPhone, maskPhone, phoneSearchTerm } from "../src/lib/format/phone.ts";

test("formatPhone shows stored E.164 numbers in local form", () => {
  assert.equal(formatPhone("+2348031234567"), "0803 123 4567");
  assert.equal(formatPhone(null), "—");
  assert.equal(formatPhone("+447700900123"), "+447700900123");
});

test("maskPhone hides the middle digits", () => {
  assert.equal(maskPhone("0803 123 4417"), "0803 *** 4417");
  assert.equal(maskPhone("+2348031234417"), "0803 *** 4417");
  assert.equal(maskPhone("123"), "123");
});

test("phoneSearchTerm matches the stored +234 form", () => {
  assert.equal(phoneSearchTerm("0803 123 4417"), "8031234417");
  assert.equal(phoneSearchTerm("+234 803 123"), "803123");
  assert.equal(phoneSearchTerm("803"), "803");
});

test("errorMessage reads FastAPI error bodies", () => {
  assert.equal(errorMessage({ detail: "Phone number or PIN is wrong." }, 401), "Phone number or PIN is wrong.");
  assert.equal(
    errorMessage({ detail: [{ loc: ["body", "phone"], msg: "Field required" }] }, 422),
    "phone: Field required",
  );
  assert.match(errorMessage(null, 502), /server/);
});
