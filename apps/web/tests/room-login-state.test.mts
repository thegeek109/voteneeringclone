import assert from "node:assert/strict";
import { test } from "node:test";
import {
  FRESH_ROOM_LOGIN,
  roomLoginReducer,
  type RoomLoginAction,
  type RoomLoginState,
} from "../src/lib/auth/room-login-state.ts";

function run(...actions: RoomLoginAction[]): RoomLoginState {
  return actions.reduce(roomLoginReducer, FRESH_ROOM_LOGIN);
}

const typedPassword: RoomLoginAction[] = [
  { type: "edit", field: "email", value: "ada@example.org" },
  { type: "edit", field: "password", value: "correct horse battery" },
  { type: "submitting" },
];

test("the form starts on email and password with empty fields", () => {
  assert.deepEqual(FRESH_ROOM_LOGIN.step, { kind: "password" });
  assert.equal(FRESH_ROOM_LOGIN.email, "");
  assert.equal(FRESH_ROOM_LOGIN.password, "");
  assert.equal(FRESH_ROOM_LOGIN.code, "");
  assert.equal(FRESH_ROOM_LOGIN.error, null);
  assert.equal(FRESH_ROOM_LOGIN.busy, false);
});

test("the password is dropped once it has been accepted", () => {
  const atCode = run(...typedPassword, { type: "need-code" });
  assert.deepEqual(atCode.step, { kind: "code" });
  assert.equal(atCode.password, "");
  assert.equal(atCode.email, "ada@example.org");
  assert.equal(atCode.busy, false);

  const atEnrol = run(...typedPassword, { type: "need-enrol", secret: "JBSW", uri: "otpauth://x" });
  assert.deepEqual(atEnrol.step, { kind: "enrol", secret: "JBSW", uri: "otpauth://x" });
  assert.equal(atEnrol.password, "");
});

test("reset from the code step goes back to a blank first step (sign-out, page hidden)", () => {
  const atCode = run(
    ...typedPassword,
    { type: "need-code" },
    { type: "edit", field: "code", value: "4829" },
    { type: "failed", message: "That code is wrong." },
  );
  assert.deepEqual(run(...typedPassword, { type: "need-code" }, { type: "reset" }), FRESH_ROOM_LOGIN);
  assert.deepEqual(roomLoginReducer(atCode, { type: "reset" }), FRESH_ROOM_LOGIN);
});

test("reset from the setup step forgets the authenticator secret", () => {
  const atEnrol = run(...typedPassword, { type: "need-enrol", secret: "JBSW", uri: "otpauth://x" });
  const after = roomLoginReducer(atEnrol, { type: "reset" });
  assert.deepEqual(after, FRESH_ROOM_LOGIN);
  assert.ok(!JSON.stringify(after).includes("JBSW"));
});

test("a successful sign-in clears email, password and code", () => {
  const signedIn = run(
    ...typedPassword,
    { type: "need-code" },
    { type: "edit", field: "code", value: "482913" },
    { type: "submitting" },
    { type: "reset" },
  );
  assert.deepEqual(signedIn, FRESH_ROOM_LOGIN);
});

test("start-over keeps the email and shows why", () => {
  const atCode = run(...typedPassword, { type: "need-code" }, { type: "edit", field: "code", value: "482913" });
  const after = roomLoginReducer(atCode, { type: "start-over", message: "Took too long." });
  assert.deepEqual(after.step, { kind: "password" });
  assert.equal(after.email, "ada@example.org");
  assert.equal(after.code, "");
  assert.equal(after.error, "Took too long.");
});

test("a wrong code clears the code box but stays on the code step", () => {
  const after = run(
    ...typedPassword,
    { type: "need-code" },
    { type: "edit", field: "code", value: "482913" },
    { type: "submitting" },
    { type: "failed", message: "That code is wrong.", clearCode: true },
  );
  assert.deepEqual(after.step, { kind: "code" });
  assert.equal(after.code, "");
  assert.equal(after.error, "That code is wrong.");
  assert.equal(after.busy, false);
});

test("a temporary password leads to choosing your own, and both are then forgotten", () => {
  const atNew = run(...typedPassword, { type: "need-new-password", enrolled: false });
  assert.deepEqual(atNew.step, { kind: "new-password", enrolled: false });
  assert.equal(atNew.password, "");
  assert.equal(atNew.email, "ada@example.org");
  const typed = run(
    ...typedPassword,
    { type: "need-new-password", enrolled: false },
    { type: "edit", field: "newPassword", value: "my own long password" },
    { type: "edit", field: "confirmPassword", value: "my own long password" },
    { type: "submitting" },
    { type: "need-enrol", secret: "JBSW", uri: "otpauth://x" },
  );
  assert.deepEqual(typed.step, { kind: "enrol", secret: "JBSW", uri: "otpauth://x" });
  assert.equal(typed.newPassword, "");
  assert.equal(typed.confirmPassword, "");
  // Starting over forgets everything but the email.
  const over = run(
    ...typedPassword,
    { type: "need-new-password", enrolled: true },
    { type: "edit", field: "newPassword", value: "half typed" },
    { type: "start-over" },
  );
  assert.deepEqual(over, { ...FRESH_ROOM_LOGIN, email: "ada@example.org" });
});
