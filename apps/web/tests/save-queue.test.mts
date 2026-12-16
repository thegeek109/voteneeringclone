import assert from "node:assert/strict";
import test from "node:test";

import { SaveQueue } from "../src/lib/election-day/save-queue.ts";

const pause = (ms: number) => new Promise((r) => setTimeout(r, ms));

test("Send straight after typing drops the waiting as-typed save: one draft", async () => {
  const q = new SaveQueue();
  const saves: string[] = [];
  q.schedule(async () => void saves.push("as-typed"), 30);
  const id = await q.now(async () => {
    saves.push("send");
    return "draft-1";
  });
  await pause(60);
  assert.equal(id, "draft-1");
  assert.deepEqual(saves, ["send"]);
});

test("Send waits for an as-typed save already running, never overlapping it", async () => {
  const q = new SaveQueue();
  const log: string[] = [];
  q.schedule(async () => {
    log.push("typed:start");
    await pause(40);
    log.push("typed:end");
  }, 5);
  await pause(15); // the as-typed save has started
  await q.now(async () => void log.push("send"));
  assert.deepEqual(log, ["typed:start", "typed:end", "send"]);
});

test("after Send no as-typed save runs, until Send fails and typing resumes", async () => {
  const q = new SaveQueue();
  const saves: string[] = [];
  await assert.rejects(q.now(async () => { throw new Error("Enter every party figure"); }), /party figure/);
  q.schedule(async () => void saves.push("ignored"), 5);
  await pause(20);
  assert.equal(saves.length, 0);
  q.reopen();
  q.schedule(async () => void saves.push("typed again"), 5);
  await pause(20);
  assert.deepEqual(saves, ["typed again"]);
});

test("an as-typed save that fails does not stop Send", async () => {
  const q = new SaveQueue();
  q.schedule(async () => { throw new Error("storage full"); }, 1);
  await pause(10);
  assert.equal(await q.now(async () => "sent"), "sent");
});

test("typing again replaces a save that has not started", async () => {
  const q = new SaveQueue();
  const saves: number[] = [];
  q.schedule(async () => void saves.push(1), 20);
  q.schedule(async () => void saves.push(2), 20);
  await pause(50);
  assert.deepEqual(saves, [2]);
});
