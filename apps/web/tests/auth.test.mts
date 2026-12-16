import assert from "node:assert/strict";
import { test } from "node:test";
import QRCode from "qrcode";
import { cleanCode, groupSecret, isSixDigitCode } from "../src/lib/auth/codes.ts";
import { qrPath } from "../src/lib/auth/qr.ts";
import { AGENT_LOGIN, ROOM_LOGIN, signInRedirect } from "../src/lib/auth/routes.ts";

test("signed-out visitors to situation-room pages go to the room sign-in", () => {
  for (const path of ["/room", "/room/", "/room/setup", "/room/setup/agents", "/room/anything", "/room/states/31", "/wall"]) {
    assert.equal(signInRedirect(path, false), ROOM_LOGIN, path);
  }
});

test("signed-out visitors to agent pages go to the agent sign-in", () => {
  for (const path of ["/agent", "/agent/", "/agent/checkin", "/agent/a/b"]) {
    assert.equal(signInRedirect(path, false), AGENT_LOGIN, path);
  }
});

test("sign-in pages stay open without a session", () => {
  for (const path of ["/room/login", "/room/login/", "/agent/login"]) {
    assert.equal(signInRedirect(path, false), null, path);
  }
});

test("the old SMS-code page is gone: it needs a session like any agent page", () => {
  assert.equal(signInRedirect("/agent/verify", false), AGENT_LOGIN);
});

test("a session cookie lets the visitor through (the API checks it)", () => {
  assert.equal(signInRedirect("/room/setup", true), null);
  assert.equal(signInRedirect("/agent", true), null);
});

test("other paths are left alone", () => {
  for (const path of ["/", "/rooms", "/agents", "/roomy/login", "/agentx"]) {
    assert.equal(signInRedirect(path, false), null, path);
  }
});

test("cleanCode keeps up to six digits", () => {
  assert.equal(cleanCode("482 913"), "482913");
  assert.equal(cleanCode("48-29-13-77"), "482913");
  assert.equal(cleanCode("abc"), "");
  assert.equal(cleanCode("1234", 4), "1234");
});

test("isSixDigitCode", () => {
  assert.equal(isSixDigitCode("482913"), true);
  assert.equal(isSixDigitCode("48291"), false);
  assert.equal(isSixDigitCode("48291a"), false);
});

test("groupSecret splits the setup key into fours", () => {
  assert.equal(groupSecret("JBSWY3DPEHPK3PXP"), "JBSW Y3DP EHPK 3PXP");
  assert.equal(groupSecret("ABCDEF"), "ABCD EF");
  assert.equal(groupSecret("ABCD EFGH"), "ABCD EFGH");
});

test("qrPath merges each row's dark modules into one rectangle", () => {
  const rows = ["1101", "0000", "0111"];
  const modules = { size: 4, get: (r: number, c: number) => rows[r]?.[c] === "1" };
  // size is 4 but only 3 rows given: row 3 is empty.
  assert.equal(qrPath(modules), "M0 0h2v1h-2zM3 0h1v1h-1zM1 2h3v1h-3z");
});

test("qrPath draws a real otpauth QR code", () => {
  const uri = "otpauth://totp/Voteneering%20Situation%20Room:ada%40example.org?secret=JBSWY3DPEHPK3PXP&issuer=Voteneering%20Situation%20Room";
  const { modules } = QRCode.create(uri, { errorCorrectionLevel: "M" });
  const path = qrPath(modules);
  assert.ok(modules.size >= 21);
  // Top-left finder pattern: the first row starts with 7 dark modules.
  assert.ok(path.startsWith("M0 0h7v1h-7z"), path.slice(0, 40));
});
