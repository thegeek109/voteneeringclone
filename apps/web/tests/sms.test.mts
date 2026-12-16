import assert from "node:assert/strict";
import { test } from "node:test";
import {
  balanceLine,
  batchSummary,
  pausedLine,
  phoneTail,
  smsDetail,
  smsSettled,
  smsStatusLabel,
  unitsText,
} from "../src/lib/sms/sms.ts";

test("every SMS status has a text label", () => {
  for (const s of ["queued", "sent", "delivered", "failed", "cancelled", "not_sent"] as const) {
    assert.ok(smsStatusLabel(s).label.length > 0, s);
  }
  assert.deepEqual(smsStatusLabel("failed"), { label: "Failed", tone: "danger" });
  assert.deepEqual(smsStatusLabel("delivered"), { label: "Delivered", tone: "ok" });
  assert.equal(smsSettled("queued"), false);
  assert.equal(smsSettled("sent"), true);
});

test("units, phone tails and the detail line", () => {
  assert.equal(unitsText("1.5000"), "1.5 units");
  assert.equal(unitsText("1"), "1 unit");
  assert.equal(unitsText(null), "");
  assert.equal(phoneTail("0012"), "…0012");
  assert.equal(phoneTail(null), "No number");
  assert.equal(
    smsDetail({ status: "failed", reason: "The phone number is not valid for SMS.", units: null, dlr_status: null, permanent: true }),
    "The phone number is not valid for SMS. · The system will not send it again; resend after fixing the number.",
  );
  assert.equal(smsDetail({ status: "sent", reason: null, units: "1.5", dlr_status: null, permanent: false }),
    "1.5 units · Waiting for the delivery report.");
});

test("a batch is summed up in words", () => {
  const items = [{ status: "sent" }, { status: "delivered" }, { status: "queued" }, { status: "failed" }, { status: "not_sent" }] as const;
  assert.equal(batchSummary([...items]), "2 sent or delivered, 1 queued, 1 failed, 1 not sent");
});

test("paused and balance lines for super admins", () => {
  assert.equal(pausedLine({ paused: false, paused_reason: null, paused_message: null }), null);
  assert.match(
    pausedLine({ paused: true, paused_reason: "INSUFFICIENT_CREDIT", paused_message: "The eBulkSMS account is out of credit." })!,
    /out of credit\. Top up the eBulkSMS account, then resume\. Messages wait; none is lost\./,
  );
  assert.match(pausedLine({ paused: true, paused_reason: "AUTH_FAILURE", paused_message: null })!, /Check the eBulkSMS account/);
  assert.equal(balanceLine({ balance: "1234.5000", balance_error: null, low_balance: false, low_balance_below: 500 }), "1,234.5 units left.");
  assert.equal(balanceLine({ balance: "120", balance_error: null, low_balance: true, low_balance_below: 500 }), "120 units left. Low: below 500 units.");
  assert.equal(balanceLine({ balance: null, balance_error: "eBulkSMS answered HTTP 503.", low_balance: false, low_balance_below: 500 }),
    "Balance not read: eBulkSMS answered HTTP 503.");
});
