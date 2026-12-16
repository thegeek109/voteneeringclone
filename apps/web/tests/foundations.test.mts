import assert from "node:assert/strict";
import { test } from "node:test";
import { cn } from "../src/lib/cn.ts";
import { STALE_AFTER_SECONDS } from "../src/lib/config/freshness.ts";
import { SITE } from "../src/lib/config/site.ts";
import {
  countsInTotals,
  parseResultStatus,
  PHONE_STATUS_LABEL,
  PHONE_STATUSES,
  RESULT_STATUSES,
  STATUS_META,
  statusLabel,
} from "../src/lib/domain/status.ts";
import {
  formatAge,
  formatDateTimeLagos,
} from "../src/lib/format/datetime.ts";
import {
  EM_DASH,
  formatCount,
  formatShare,
} from "../src/lib/format/number.ts";

test("cn filters absent and false class names", () => {
  assert.equal(cn("one", false, undefined, "two", null, ""), "one two");
});

test("formatCount preserves unknown values and formats finite counts", () => {
  assert.equal(formatCount(1234), "1,234");
  assert.equal(formatCount(0), "0");
  assert.equal(formatCount(null), EM_DASH);
  assert.equal(formatCount(undefined), EM_DASH);
  assert.equal(formatCount(Number.NaN), EM_DASH);
  assert.equal(formatCount(Number.POSITIVE_INFINITY), EM_DASH);
});

test("formatShare floors to one decimal place and guards invalid inputs", () => {
  assert.equal(formatShare(9996, 10000), "99.9%");
  assert.equal(formatShare(1, 3), "33.3%");
  assert.equal(formatShare(1, 0), EM_DASH);
  assert.equal(formatShare(null, 10), EM_DASH);
  assert.equal(formatShare(Number.NaN, 10), EM_DASH);
  assert.equal(formatShare(10, Number.POSITIVE_INFINITY), EM_DASH);
});

test("formatDateTimeLagos uses WAT and handles invalid timestamps", () => {
  const formatted = formatDateTimeLagos("2026-11-02T13:05:00Z");
  assert.match(formatted, /2 Nov 2026/);
  assert.match(formatted, /14:05/);
  assert.match(formatted, /WAT/);
  assert.equal(formatDateTimeLagos(null), EM_DASH);
  assert.equal(formatDateTimeLagos("not a timestamp"), EM_DASH);
});

test("formatAge handles boundaries, future times, and invalid timestamps", () => {
  const nowMs = Date.parse("2026-11-02T13:05:00Z");

  assert.equal(formatAge("2026-11-02T13:04:30Z", nowMs), "just now");
  assert.equal(formatAge("2026-11-02T13:03:00Z", nowMs), "2 min ago");
  assert.equal(formatAge("2026-11-02T12:05:00Z", nowMs), "1 h ago");
  assert.equal(formatAge("2026-10-31T13:05:00Z", nowMs), "2 d ago");
  assert.equal(formatAge("2026-11-02T14:05:00Z", nowMs), "just now");
  assert.equal(formatAge("invalid", nowMs), EM_DASH);
  assert.equal(formatAge("2026-11-02T13:05:00Z", Number.NaN), EM_DASH);
});

test("site configuration is Voteneering's and never names the client", () => {
  assert.equal(SITE.name, "Voteneering Situation Room");
  assert.equal(SITE.shortName, "Situation Room");
  assert.match(SITE.figuresNotice, /agent-reported/);
  assert.match(SITE.figuresNotice, /not official INEC results/);
  // The client's name is a setting on the API, shown only after sign-in.
  assert.doesNotMatch(JSON.stringify(SITE), /PDP|Peoples Democratic|Plateau/);
  assert.deepEqual(STALE_AFTER_SECONDS, { room: 120, agent: 300 });
});

test("result statuses follow the v1 spec", () => {
  assert.deepEqual(RESULT_STATUSES, [
    "not_reported",
    "awaiting_check",
    "flagged",
    "checked",
    "rejected",
  ]);
  assert.deepEqual(PHONE_STATUSES, [
    "draft",
    "saved_on_phone",
    "sending",
    "received",
  ]);
  assert.equal(PHONE_STATUS_LABEL.saved_on_phone, "Saved on phone");
  assert.equal(STATUS_META.awaiting_check.label, "Awaiting check");
  assert.equal(STATUS_META.flagged.label, "Flagged");
});

test("checked shows as Confirmed on dashboards only", () => {
  assert.equal(statusLabel("checked", "dashboard"), "Confirmed");
  assert.equal(statusLabel("checked", "detail"), "Checked");
  assert.equal(statusLabel("checked"), "Checked");
  assert.equal(statusLabel("flagged", "dashboard"), "Flagged");
});

test("only results with figures that are not rejected count in totals", () => {
  assert.equal(countsInTotals("not_reported"), false);
  assert.equal(countsInTotals("rejected"), false);
  assert.equal(countsInTotals("awaiting_check"), true);
  assert.equal(countsInTotals("flagged"), true);
  assert.equal(countsInTotals("checked"), true);
});

test("parseResultStatus accepts only known statuses", () => {
  assert.equal(parseResultStatus("flagged"), "flagged");
  assert.equal(parseResultStatus("verified"), null);
  assert.equal(parseResultStatus("official"), null);
  assert.equal(parseResultStatus(""), null);
});
