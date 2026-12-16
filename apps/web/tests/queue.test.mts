import assert from "node:assert/strict";
import { test } from "node:test";
import { queueLine, seesQueue, waitText, type QueueStatus } from "../src/lib/system/queue.ts";

const base: QueueStatus = {
  waiting: 0, running: 0, oldest_wait_seconds: null, ocr_waiting: 0, ocr_oldest_wait_seconds: null,
  last_finished_at: null, behind: false, message: "Background jobs: none waiting.",
};

test("only admins and super admins see the queue line", () => {
  assert.equal(seesQueue("admin"), true);
  assert.equal(seesQueue("super_admin"), true);
  for (const role of ["coordinator", "legal", "agent"]) assert.equal(seesQueue(role), false);
});

test("the line says how many wait and for how long, in plain words", () => {
  assert.deepEqual(queueLine(base), { tone: "neutral", text: "Background jobs: none waiting." });
  assert.deepEqual(queueLine({ ...base, waiting: 12, running: 8, oldest_wait_seconds: 45 }),
    { tone: "neutral", text: "Background jobs: 12 waiting, oldest waiting 45 s; 8 running." });
  assert.equal(waitText(125), "2 min");
  assert.equal(waitText(3 * 3600 + 300), "3 h 5 min");
});

test("behind: the server's warning, amber", () => {
  const message = "Photo reading (OCR) is falling behind: 40 photos waiting, the oldest for 7 minutes.";
  assert.deepEqual(queueLine({ ...base, waiting: 40, behind: true, message }), { tone: "warning", text: message });
});
