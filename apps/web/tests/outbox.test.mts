import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { test } from "node:test";
import { IDBFactory } from "fake-indexeddb";
import {
  CLOCK_RETRIES,
  CLOCK_RETRY_MS,
  MESSAGES,
  META_ELECTION,
  META_PERSISTED,
  Outbox,
  OutboxError,
  PHOTO_WAIT_MS,
  RETRY_MAX_MS,
  retryDelay,
} from "../src/lib/outbox/outbox.ts";
import { MAX_PHOTO_AGE_MS, PhotoRefused, type ImageTools } from "../src/lib/outbox/photo.ts";
import { IdbStore } from "../src/lib/outbox/store.ts";
import type {
  CheckInItem,
  CorrectionItem,
  OutboxItem,
  PhotoItem,
  ResultItem,
} from "../src/lib/outbox/types.ts";
import { COLLATION_ELECTION, FakeServer, PU, WARD } from "./outbox-fake-server.mts";

const START = Date.parse("2027-02-06T16:00:00Z");
const MIN = 60_000;

const FIGURES = {
  fields: { registered: 812, accredited: 412, issued: 450, unused: 45, spoiled: 3,
            rejected: 7, valid: 395, used: 405 },
  parties: { ADC: 12, APC: 140, LP: 20, NDC: 8, PDP: 190, OTHERS: 25 },
};

function jpeg(size: number, fill = 1): ArrayBuffer {
  const b = new Uint8Array(size).fill(fill);
  b.set([0xff, 0xd8, 0xff]);
  return b.buffer;
}

const sha = (data: ArrayBuffer) => createHash("sha256").update(Buffer.from(data)).digest("hex");

interface Rig {
  box: Outbox;
  server: FakeServer;
  store: IdbStore;
  factory: IDBFactory;
  clock: { t: number };
  online: { value: boolean };
  shrinkCalls: number[];
  advance(ms: number): Promise<void>;
  file(size: number, opts?: { age?: number; fill?: number; type?: string }): File;
  items(): Promise<OutboxItem[]>;
}

async function rig(opts: { factory?: IDBFactory; server?: FakeServer; online?: boolean;
                           clock?: { t: number }; election?: boolean } = {}): Promise<Rig> {
  const factory = opts.factory ?? new IDBFactory();
  const server = opts.server ?? new FakeServer();
  const clock = opts.clock ?? { t: START };
  const online = { value: opts.online ?? true };
  const store = await IdbStore.open(factory);
  const shrinkCalls: number[] = [];
  const images: ImageTools = {
    async shrink(original, { maxBytes }) {
      shrinkCalls.push(original.byteLength);
      return jpeg(Math.floor(maxBytes / 2), 7);
    },
    async thumbnail() {
      return jpeg(64, 9);
    },
  };
  if (opts.election !== false) await store.setMeta(META_ELECTION, server.election);
  const box = new Outbox({
    store,
    transport: server.transport,
    images,
    now: () => clock.t,
    random: () => 0.5, // no spread: waits are exactly 3 s, 6 s, 12 s ...
    isOnline: () => online.value,
    timers: { set: () => null, clear: () => {} }, // the tests move the clock themselves
    persist: async () => true,
  });
  await box.start();
  await box.kick();
  return {
    box, server, store, factory, clock, online, shrinkCalls,
    async advance(ms) {
      clock.t += ms;
      await box.kick();
    },
    file(size, { age = 5_000, fill = 3, type = "image/jpeg" } = {}) {
      return new File([jpeg(size, fill)], "IMG_0001.jpg", { type, lastModified: clock.t - age });
    },
    items: () => store.listItems(),
  };
}

async function item<T extends OutboxItem>(r: Rig, id: string): Promise<T> {
  return (await r.store.getItem(id)) as T;
}

async function queueResult(r: Rig, photoItemId: string | null = null): Promise<ResultItem> {
  const draft = await r.box.saveResultDraft({ figures: FIGURES, sn: "3606", photoItemId });
  await r.box.send(draft.id);
  await r.box.kick();
  return item<ResultItem>(r, draft.id);
}

// --- Saving on the phone --------------------------------------------------------------

test("an item is saved on the phone and read back after a restart", async () => {
  const r = await rig({ online: false });
  const photoFile = r.file(1_000, { fill: 5 });
  const photo = await r.box.addPhoto(photoFile, { latitude: 9.8, longitude: 9.7, accuracy_m: 12 });
  const checkIn = await r.box.addCheckIn();
  r.store.close();

  const again = await IdbStore.open(r.factory);
  const items = await again.listItems();
  assert.deepEqual(items.map((i) => [i.kind, i.status, i.seq]), [
    ["photo", "saved_on_phone", 1],
    ["check_in", "saved_on_phone", 2],
  ]);
  const saved = items[0] as PhotoItem;
  assert.equal(saved.key, photo.key);
  assert.equal(saved.photo.sha256, sha(await photoFile.arrayBuffer()));
  assert.deepEqual(saved.photo.position, { latitude: 9.8, longitude: 9.7, accuracy_m: 12 });
  assert.equal(saved.photo.capturedAt, new Date(photoFile.lastModified).toISOString());
  // The original bytes, unchanged, and a small preview.
  assert.deepEqual(
    new Uint8Array((await again.getFile(photo.id, "original"))!),
    new Uint8Array(await photoFile.arrayBuffer()),
  );
  assert.equal((await again.getFile(photo.id, "thumbnail"))!.byteLength, 64);
  assert.equal(items[1].key, checkIn.key);
  assert.notEqual(photo.key, checkIn.key);
  assert.notEqual(photo.id, photo.key);
});

test("phone statuses in plain words, waiting count and drafts", async () => {
  const r = await rig({ online: false });
  const draft = await r.box.saveResultDraft({ figures: FIGURES });
  let snap = r.box.getSnapshot();
  assert.equal(snap.waiting, 0); // drafts are not waiting to be sent
  assert.equal(snap.items[0].statusLabel, "Draft");

  const changed = await r.box.updateDraft(draft.id, { sn: "3606" });
  assert.equal(changed.key, draft.key); // editing a draft keeps its key
  await r.box.send(draft.id);
  snap = r.box.getSnapshot();
  assert.equal(snap.waiting, 1);
  assert.equal(snap.items[0].statusLabel, "Saved on phone");
  assert.equal(snap.online, false);
  await assert.rejects(r.box.updateDraft(draft.id, { sn: "1" }), OutboxError);

  r.online.value = true;
  await r.box.goOnline();
  snap = r.box.getSnapshot();
  assert.equal(snap.waiting, 0);
  assert.equal(snap.items[0].statusLabel, "Received");
  assert.equal(snap.items[0].server?.statusLabel, "Flagged"); // no photo: the server flags it
  assert.equal(snap.lastError, null);
});

test("figures are checked against the election set-up before sending", async () => {
  const r = await rig({ online: false });
  const missing = await r.box.saveResultDraft({
    figures: { fields: { registered: 1 }, parties: FIGURES.parties },
  });
  await assert.rejects(r.box.send(missing.id), /all eight numbered figures/);
  const wrongParty = await r.box.saveResultDraft({
    figures: { fields: FIGURES.fields, parties: { ...FIGURES.parties, XYZ: 1 } },
  });
  await assert.rejects(r.box.send(wrongParty.id), /every party figure/);
  const negative = await r.box.saveResultDraft({
    figures: { fields: { ...FIGURES.fields, spoiled: -1 }, parties: FIGURES.parties },
  });
  await assert.rejects(r.box.send(negative.id), /whole numbers/);
  assert.equal(r.box.getSnapshot().waiting, 0);
});

test("nothing can be saved before the phone has the election set-up", async () => {
  const r = await rig({ online: false, election: false });
  await assert.rejects(r.box.addCheckIn(), new RegExp(MESSAGES.noElection));
  r.online.value = true;
  await r.box.refreshElection();
  await r.box.addCheckIn();
  assert.equal(r.box.election()?.id, "election-1");
});

// --- Sending and retrying ------------------------------------------------------------------

test("retries wait longer each time, up to five minutes", () => {
  const even = () => 0.5;
  assert.deepEqual([1, 2, 3, 4].map((n) => retryDelay(n, even)), [3_000, 6_000, 12_000, 24_000]);
  assert.equal(retryDelay(20, even), RETRY_MAX_MS);
  assert.ok(retryDelay(1, () => 0) >= 2_400 && retryDelay(1, () => 0.999) <= 3_600);
});

test("offline: nothing is sent; back online: it is sent", async () => {
  const r = await rig({ online: false });
  const checkIn = await r.box.addCheckIn({ latitude: 9.8, longitude: 9.7, accuracy_m: 20 });
  await r.box.kick();
  assert.equal(r.server.log.length, 0);
  assert.equal((await item(r, checkIn.id)).status, "saved_on_phone");

  r.online.value = true;
  await r.box.goOnline();
  const sent = await item(r, checkIn.id);
  assert.equal(sent.status, "received");
  assert.equal(r.server.checkIns.size, 1);
  const body = r.server.log[0].json as Record<string, unknown>;
  assert.equal(body.idempotency_key, checkIn.key);
  assert.equal(body.pressed_at, new Date(START).toISOString()); // the time it was pressed
  assert.equal(body.latitude, 9.8);
});

test("no connection: the item stays saved with a plain reason and keeps its key", async () => {
  const r = await rig();
  r.server.down = true;
  const checkIn = await r.box.addCheckIn();
  await r.box.kick();
  let saved = await item(r, checkIn.id);
  assert.equal(saved.status, "saved_on_phone");
  assert.equal(saved.error, MESSAGES.offline);
  assert.equal(saved.nextAttemptAt, START + 3_000);
  assert.equal(r.box.getSnapshot().lastError, MESSAGES.offline);

  await r.advance(1_000); // too early: not tried again
  await r.advance(2_000);
  saved = await item(r, checkIn.id);
  assert.equal(saved.attempts, 2);
  assert.equal(saved.nextAttemptAt, r.clock.t + 6_000);

  r.server.down = false;
  await r.advance(6_000);
  saved = await item(r, checkIn.id);
  assert.equal(saved.status, "received");
  assert.equal(saved.key, checkIn.key);
  assert.equal(r.box.getSnapshot().lastError, null);
});

test("keys and request bodies never change across retries", async () => {
  const r = await rig();
  const photo = await r.box.addPhoto(r.file(1_000));
  // The server stores the first one, but the phone hears nothing twice.
  r.server.fail((q) => q.url === "/api/v1/me/results", { kind: "lost" }, 2);
  const result = await queueResult(r, photo.id);
  r.clock.t += 5 * MIN; // later tries happen after time has moved on
  await r.advance(3_000);
  await r.advance(6_000);
  const bodies = r.server.log.filter((q) => q.url === "/api/v1/me/results").map((q) => JSON.stringify(q.json));
  assert.equal(bodies.length, 3);
  assert.equal(new Set(bodies).size, 1); // exactly the same request every time
  assert.equal(r.server.results.size, 1);
  assert.equal((await item(r, result.id)).status, "received");
  const sent = (await item<ResultItem>(r, result.id)).sentBody!;
  assert.equal(sent.idempotency_key, result.key);
  assert.equal(JSON.stringify(sent), bodies[0]);
});

test("a lost answer then a retry gives no duplicate", async () => {
  const r = await rig();
  r.server.fail((q) => q.url === "/api/v1/me/results", { kind: "lost" });
  const result = await queueResult(r);
  // The server stored it, but the phone never heard: still saved on the phone.
  assert.equal(r.server.results.size, 1);
  assert.equal((await item(r, result.id)).status, "saved_on_phone");

  await r.advance(3_000);
  const done = await item<ResultItem>(r, result.id);
  assert.equal(done.status, "received");
  assert.equal(r.server.calls("POST", "/api/v1/me/results"), 2);
  assert.equal(r.server.results.size, 1); // the retry was answered from what was stored
  assert.equal(r.server.resultByPu.size, 1);
  assert.equal(done.server?.versionNumber, 1);
});

test("a refusal stays saved on the phone with the server's reason until retried", async () => {
  const r = await rig();
  r.server.fail((q) => q.url === "/api/v1/me/check-in",
    { kind: "status", status: 403, detail: "This polling unit is not assigned to you. Call the situation room." });
  const checkIn = await r.box.addCheckIn();
  await r.box.kick();
  await r.advance(10 * MIN); // never retried on its own
  const saved = await item(r, checkIn.id);
  assert.equal(saved.status, "saved_on_phone");
  assert.equal(saved.failure, "refused");
  assert.match(saved.error!, /not assigned to you/);
  const view = r.box.getSnapshot().items[0];
  assert.equal(view.needsRetry, true);
  assert.equal(view.statusLabel, "Saved on phone");
  assert.equal(r.box.getSnapshot().lastError, saved.error);

  await r.box.retry(checkIn.id); // the situation room fixed it
  assert.equal((await item(r, checkIn.id)).status, "received");
});

test("signed out: sending pauses until the agent signs in again", async () => {
  const r = await rig();
  r.server.signedOut = true;
  const checkIn = await r.box.addCheckIn();
  await r.box.kick();
  assert.equal(r.box.getSnapshot().lastError, MESSAGES.signedOut);
  assert.equal((await item(r, checkIn.id)).status, "saved_on_phone");
  r.server.signedOut = false;
  await r.box.signedIn();
  assert.equal((await item(r, checkIn.id)).status, "received");
});

test("a restart in the middle keeps the state and carries on", async () => {
  const factory = new IDBFactory();
  const server = new FakeServer();
  const clock = { t: START };
  const first = await rig({ factory, server, clock });
  // Registered, then the connection dropped during the upload.
  server.fail((q) => q.method === "PUT", { kind: "network" });
  const photo = await first.box.addPhoto(first.file(1_000));
  await first.box.kick();
  const midway = await item<PhotoItem>(first, photo.id);
  assert.equal(midway.stage, "upload");
  assert.ok(midway.serverId);
  // A result was being sent when the app was closed.
  const result = await first.box.saveResultDraft({ figures: FIGURES, photoItemId: photo.id });
  await first.box.send(result.id);
  const cut = await item<ResultItem>(first, result.id);
  await first.store.putItem({ ...cut, status: "sending" });
  first.store.close();

  const second = await rig({ factory, server, clock }); // the app starts again
  assert.equal((await item(second, photo.id)).status, "received");
  assert.equal((await item(second, result.id)).status, "received");
  assert.equal(server.calls("POST", "/api/v1/me/photos"), 2); // register + confirm, no second registration
  assert.equal(server.photos.size, 1);
  assert.equal(server.results.size, 1);
});

// --- Photos ----------------------------------------------------------------------------------

test("a photo goes register, upload (as the server says), confirm, with the original bytes", async () => {
  const r = await rig();
  const file = r.file(3_000, { fill: 4 });
  const photo = await r.box.addPhoto(file, { latitude: 9.8, longitude: 9.7, accuracy_m: 8 });
  await r.box.kick();
  assert.deepEqual(r.server.log.map((q) => `${q.method} ${q.url.split("?")[0]}`), [
    "POST /api/v1/me/photos",
    `PUT /upload/${(await item<PhotoItem>(r, photo.id)).serverId}`,
    `POST /api/v1/me/photos/${(await item<PhotoItem>(r, photo.id)).serverId}/uploaded`,
  ]);
  const reg = r.server.log[0].json as Record<string, unknown>;
  assert.equal(reg.client_id, photo.key);
  assert.equal(reg.size, 3_000);
  assert.equal(reg.shrunk, false);
  assert.equal(reg.original_size, null);
  assert.deepEqual(
    new Uint8Array([...r.server.stored.values()][0]),
    new Uint8Array(await file.arrayBuffer()),
  );
  assert.equal(r.shrinkCalls.length, 0); // within the limit: never shrunk
  assert.equal((await item(r, photo.id)).status, "received");
});

test("a photo over the limit is shrunk and recorded as shrunk", async () => {
  const r = await rig();
  const file = r.file(9_000, { fill: 6 });
  const photo = await r.box.addPhoto(file);
  await r.box.kick();
  assert.deepEqual(r.shrinkCalls, [9_000]);
  const saved = await item<PhotoItem>(r, photo.id);
  assert.equal(saved.photo.shrunk, true);
  assert.equal(saved.photo.size, 2_000);
  assert.equal(saved.photo.originalSize, 9_000);
  assert.equal(saved.photo.originalSha256, sha(await file.arrayBuffer()));
  const reg = r.server.log[0].json as Record<string, unknown>;
  assert.equal(reg.shrunk, true);
  assert.equal(reg.original_size, 9_000);
  assert.equal(reg.size, 2_000);
  assert.equal(reg.sha256, sha([...r.server.stored.values()][0]));
  assert.equal(saved.status, "received");
});

test("a photo exactly at the limit is not shrunk", async () => {
  const r = await rig();
  await r.box.addPhoto(r.file(4_000));
  assert.deepEqual(r.shrinkCalls, []);
});

test("a photo not taken in the last two minutes is refused", async () => {
  const r = await rig();
  await assert.rejects(
    r.box.addPhoto(r.file(1_000, { age: MAX_PHOTO_AGE_MS + 1_000 })),
    (e: unknown) => e instanceof PhotoRefused && /not taken just now/.test(e.message),
  );
  await assert.rejects(r.box.addPhoto(r.file(1_000, { type: "image/png" })), PhotoRefused);
  assert.equal((await r.items()).length, 0);
  await r.box.addPhoto(r.file(1_000, { age: MAX_PHOTO_AGE_MS - 1_000 }));
  assert.equal((await r.items()).length, 1);
});

test("an expired upload link is fetched again once", async () => {
  const r = await rig();
  r.server.fail((q) => q.method === "PUT", { kind: "status", status: 403, detail: "expired" });
  const photo = await r.box.addPhoto(r.file(1_000));
  await r.box.kick();
  assert.equal((await item(r, photo.id)).status, "received");
  assert.equal(r.server.photos.size, 1);
  assert.equal(r.server.calls("PUT", "/upload/"), 1);
});

test("the browser's answer about keeping storage is recorded", async () => {
  const r = await rig();
  assert.equal(r.box.getSnapshot().persisted, true);
  assert.equal(await r.store.getMeta(META_PERSISTED), true);
});

// --- Order ------------------------------------------------------------------------------------

test("the photo goes first, then the result with the photo's id", async () => {
  const r = await rig();
  const photo = await r.box.addPhoto(r.file(1_000));
  const result = await queueResult(r, photo.id);
  const order = r.server.log.map((q) => `${q.method} ${q.url.split("?")[0].replace(/photo-\d+/, "ID")}`);
  assert.deepEqual(order, [
    "POST /api/v1/me/photos",
    "PUT /upload/ID",
    "POST /api/v1/me/photos/ID/uploaded",
    "POST /api/v1/me/results",
  ]);
  const body = r.server.log[3].json as Record<string, unknown>;
  assert.equal(body.photo_id, (await item<PhotoItem>(r, photo.id)).serverId);
  assert.equal(body.pu_code, PU);
  const done = await item<ResultItem>(r, result.id);
  assert.equal(done.server?.status, "awaiting_check");
});

// --- Wrong sheet at upload (spec 8.23) --------------------------------------------------

const SHEET = {
  codes: ["C8_ELECTION_TYPE"], looks_like: ["Senate"], sent_as: "Governorship", sheet_pu_code: null, unsure: false,
  message: "This looks like a SENATE result sheet. You are sending the GOVERNORSHIP result for 31-12-02-001.",
};

test("the sheet check asks the server about the photo, and never throws", async () => {
  const r = await rig();
  const photo = await r.box.addPhoto(r.file(1_000));
  await r.box.kick();
  const serverId = (await item<PhotoItem>(r, photo.id)).serverId!;
  assert.ok(serverId);
  assert.deepEqual(await r.box.sheetLook(photo.id), { done: false, sheet: null, photoServerId: serverId });
  r.server.ocr.set(serverId, { state: "ready", sheet: SHEET });
  assert.deepEqual(await r.box.sheetLook(photo.id), { done: true, sheet: SHEET, photoServerId: serverId });
  r.server.down = true;
  assert.deepEqual(await r.box.sheetLook(photo.id), { done: false, sheet: null });
  assert.deepEqual(await r.box.sheetLook("no-such-item"), { done: false, sheet: null });
});

test("a warning and its outcome are sent, kept off the agent's lists, and the result names the warning", async () => {
  const r = await rig();
  const photo = await r.box.addPhoto(r.file(1_000));
  await r.box.kick();
  const serverId = (await item<PhotoItem>(r, photo.id)).serverId!;
  assert.ok(serverId);
  const shownAt = new Date(r.clock.t).toISOString();
  const w = { warningId: "w-1", electionId: r.server.election.id, photoServerId: serverId, shownAt, message: SHEET.message };
  await r.box.addSheetWarning({ ...w, outcome: null });
  await r.box.addSheetWarning({ ...w, outcome: "sent_anyway" });
  await r.box.kick();
  assert.equal(r.server.sheetWarnings.get("w-1")?.outcome, "sent_anyway");
  const posted = r.server.log.filter((q) => q.url === "/api/v1/me/sheet-warnings").map((q) => q.json as Record<string, unknown>);
  assert.deepEqual(posted.map((b) => [b.id, b.photo_id, b.outcome]), [["w-1", serverId, null], ["w-1", serverId, "sent_anyway"]]);
  assert.ok(r.box.getSnapshot().items.every((v) => v.kind !== "sheet_warning"));

  const draft = await r.box.saveResultDraft({ figures: FIGURES, sn: "3606", photoItemId: photo.id });
  await r.box.updateDraft(draft.id, { sheetWarningId: "w-1" });
  await r.box.send(draft.id);
  await r.box.kick();
  const body = r.server.log.find((q) => q.url === "/api/v1/me/results")?.json as Record<string, unknown>;
  assert.equal(body.sheet_warning_id, "w-1");
});

test("a result with no warning sends no warning field", async () => {
  const r = await rig();
  const photo = await r.box.addPhoto(r.file(1_000));
  await queueResult(r, photo.id);
  const body = r.server.log.find((q) => q.url === "/api/v1/me/results")?.json as Record<string, unknown>;
  assert.equal("sheet_warning_id" in body, false);
});

test("a result waits for its photo, then after 10 minutes goes with the photo's id", async () => {
  const r = await rig();
  r.server.fail((q) => q.method === "PUT", { kind: "status", status: 503 }, 1_000);
  const photo = await r.box.addPhoto(r.file(1_000));
  const result = await queueResult(r, photo.id);
  await r.advance(9 * MIN);
  assert.equal(r.server.calls("POST", "/api/v1/me/results"), 0);
  assert.equal(r.box.getSnapshot().items.find((v) => v.id === result.id)?.waitingFor, MESSAGES.waitPhoto);

  await r.advance(PHOTO_WAIT_MS - 9 * MIN);
  const done = await item<ResultItem>(r, result.id);
  assert.equal(done.status, "received");
  const photoNow = await item<PhotoItem>(r, photo.id);
  assert.notEqual(photoNow.status, "received"); // the photo is still being retried
  assert.equal(done.sentBody!.photo_id, photoNow.serverId);
});

test("a photo never registered: the result keeps waiting unless results without a photo are allowed", async () => {
  const r = await rig();
  r.server.fail((q) => q.url === "/api/v1/me/photos", { kind: "status", status: 503 }, 1_000);
  const photo = await r.box.addPhoto(r.file(1_000));
  const result = await queueResult(r, photo.id);
  await r.advance(PHOTO_WAIT_MS + MIN);
  assert.equal((await item(r, result.id)).status, "saved_on_phone");
  assert.equal(r.server.calls("POST", "/api/v1/me/results"), 0);

  r.server.election.settings.allow_no_photo = true;
  await r.box.refreshElection();
  await r.advance(RETRY_MAX_MS);
  const done = await item<ResultItem>(r, result.id);
  assert.equal(done.status, "received");
  assert.equal(done.sentBody!.photo_id, null);
});

test("a status tap waits for its check-in; a correction waits for its result", async () => {
  const r = await rig();
  r.server.down = true;
  const checkIn = await r.box.addCheckIn();
  const tap = await r.box.addStatusTap("voting_started");
  assert.equal(tap.checkInItemId, checkIn.id);
  const result = await r.box.saveResultDraft({ figures: FIGURES });
  await r.box.send(result.id);
  const fix = await r.box.saveCorrectionDraft({
    figures: { ...FIGURES, parties: { ...FIGURES.parties, PDP: 191, OTHERS: 24 } },
    reason: "Misread the PDP figure",
    resultItemId: result.id,
  });
  await r.box.send(fix.id);
  await r.box.kick();
  const views = r.box.getSnapshot().items;
  assert.equal(views.find((v) => v.id === tap.id)?.waitingFor, MESSAGES.waitCheckIn);
  assert.equal(views.find((v) => v.id === fix.id)?.waitingFor, MESSAGES.waitResult);

  r.server.down = false;
  r.online.value = true;
  await r.box.goOnline();
  const order = r.server.log.map((q) => q.url);
  assert.ok(order.indexOf("/api/v1/me/check-in") < order.indexOf("/api/v1/me/status-updates"));
  const first = await item<ResultItem>(r, result.id);
  const second = await item<CorrectionItem>(r, fix.id);
  assert.equal(second.status, "received");
  assert.equal(second.resultId, first.server!.resultId);
  assert.ok(order.includes(`/api/v1/me/results/${first.server!.resultId}/corrections`));
  assert.equal(second.server?.versionNumber, 2);
  assert.equal(r.server.taps.size, 1);
});

// --- End to end --------------------------------------------------------------------------------

test("end to end on a bad network: every answer lost once, nothing duplicated", async () => {
  const r = await rig();
  const everyFirst = (prefix: string) => r.server.fail((q) => q.url.startsWith(prefix), { kind: "lost" });
  for (const p of ["/api/v1/me/check-in", "/api/v1/me/status-updates", "/api/v1/me/photos",
                   "/upload/", "/api/v1/me/results"]) everyFirst(p);
  everyFirst("/api/v1/me/photos/"); // the confirm too (after the first rule is used)

  await r.box.addCheckIn();
  await r.box.addStatusTap("accreditation_started");
  const photo = await r.box.addPhoto(r.file(2_500));
  await queueResult(r, photo.id);
  // A second press of "I have arrived" while the first is still on the way.
  await r.box.addCheckIn();
  for (let i = 0; i < 20; i++) await r.advance(RETRY_MAX_MS);

  const items = await r.items();
  assert.deepEqual(items.map((i) => i.status), Array(items.length).fill("received"));
  assert.equal(r.server.checkIns.size, 1);
  assert.equal(r.server.taps.size, 1);
  assert.equal(r.server.photos.size, 1);
  assert.equal(r.server.stored.size, 1);
  assert.equal(r.server.results.size, 1);
  assert.equal(r.box.getSnapshot().waiting, 0);
  // Both check-in items got the same server check-in back.
  const checkIns = items.filter((i) => i.kind === "check_in") as { serverId: string }[];
  assert.equal(checkIns[0].serverId, checkIns[1].serverId);
});

// --- Several forms on one election day ---------------------------------------------------

const DAY_1 = ["e-presidential", "e-senate", "e-reps"];

async function dayRig(): Promise<Rig> {
  const server = new FakeServer();
  for (const id of DAY_1) server.elections[id] = { ...structuredClone(server.election), id, name: id };
  const r = await rig({ server });
  await r.box.refreshElections(DAY_1);
  return r;
}

test("three forms on one day: each photo and result carries its election id and its own key", async () => {
  const r = await dayRig();
  const results: ResultItem[] = [];
  for (const id of DAY_1) {
    const photo = await r.box.addPhoto(r.file(1_000, { fill: DAY_1.indexOf(id) + 4 }), null, id);
    const draft = await r.box.saveResultDraft({ figures: FIGURES, photoItemId: photo.id, electionId: id });
    await r.box.send(draft.id);
    results.push(draft);
  }
  await r.box.kick();
  const sentResults = r.server.log.filter((q) => q.url === "/api/v1/me/results").map((q) => q.json as Record<string, unknown>);
  assert.deepEqual(sentResults.map((b) => b.election_id), DAY_1);
  assert.equal(new Set(sentResults.map((b) => b.idempotency_key)).size, 3);
  const photos = r.server.log.filter((q) => q.url === "/api/v1/me/photos").map((q) => q.json as Record<string, unknown>);
  assert.deepEqual(photos.map((b) => b.election_id), DAY_1);
  // One result per polling unit per election: three results, none refused.
  assert.equal(r.server.resultByPu.size, 3);
  for (const res of results) assert.equal((await item<ResultItem>(r, res.id)).status, "received");
  assert.deepEqual(r.box.getSnapshot().items.filter((v) => v.kind === "result").map((v) => v.electionId), DAY_1);
});

test("each form's set-up is kept for offline use; elections no longer listed are dropped", async () => {
  const r = await dayRig();
  assert.equal(r.box.election("e-senate")?.id, "e-senate");
  r.server.down = true;
  await r.box.refreshElections(DAY_1);
  assert.equal(r.box.election("e-reps")?.id, "e-reps", "kept with no connection");
  r.server.down = false;
  // A server that answers with another election's set-up (no per-election set-ups yet) is ignored.
  r.server.elections["e-new"] = { ...structuredClone(r.server.election), id: "something-else" };
  await r.box.refreshElections(["e-presidential", "e-new"]);
  assert.equal(r.box.election("e-new"), null);
  assert.equal(r.box.election("e-senate"), null);
  await assert.rejects(
    r.box.saveResultDraft({ figures: FIGURES, electionId: "e-senate" }),
    (e: unknown) => e instanceof OutboxError && e.message === MESSAGES.noFormSetup,
  );
  // Still read back after a restart.
  const again = await rig({ server: r.server, factory: r.factory, clock: r.clock });
  assert.equal(again.box.election("e-presidential")?.id, "e-presidential");
});

test("something saved for a form dropped from the day is not sent", async () => {
  const r = await dayRig();
  r.online.value = false;
  r.box.goOffline();
  const draft = await r.box.saveResultDraft({ figures: FIGURES, electionId: "e-reps" });
  await r.box.send(draft.id);
  await r.box.refreshElections(["e-presidential", "e-senate"]);
  r.online.value = true;
  await r.box.goOnline();
  const after = await item<ResultItem>(r, draft.id);
  assert.equal(after.status, "saved_on_phone");
  assert.equal(after.error, MESSAGES.otherElection);
  assert.equal(r.server.calls("POST", "/api/v1/me/results"), 0);
});

test("elections with something not yet received are listed so the day keeps them", async () => {
  const r = await dayRig();
  r.online.value = false;
  r.box.goOffline();
  assert.deepEqual(r.box.pendingElectionIds(), []);
  const photo = await r.box.addPhoto(r.file(1_000), null, "e-senate");
  await r.box.saveResultDraft({ figures: FIGURES, electionId: "e-reps" });
  assert.deepEqual(r.box.pendingElectionIds().sort(), ["e-reps", "e-senate"]);
  r.online.value = true;
  await r.box.goOnline();
  assert.equal((await item<PhotoItem>(r, photo.id)).status, "received");
  assert.deepEqual(r.box.pendingElectionIds(), ["e-reps"]);
});

test("a correction carries its election id", async () => {
  const r = await dayRig();
  const photo = await r.box.addPhoto(r.file(1_000, { fill: 9 }), null, "e-senate");
  const first = await r.box.saveResultDraft({ figures: FIGURES, photoItemId: photo.id, electionId: "e-senate" });
  await r.box.send(first.id);
  await r.box.kick();
  const fix = await r.box.saveCorrectionDraft({
    figures: FIGURES, reason: "Misread PDP", resultItemId: first.id, electionId: "e-senate",
  });
  await r.box.send(fix.id);
  await r.box.kick();
  const sent = r.server.log.filter((q) => q.url.endsWith("/corrections")).map((q) => q.json as Record<string, unknown>);
  assert.deepEqual(sent.map((b) => b.election_id), ["e-senate"]);
});

test("a sample form is kept on the phone and never sent", async () => {
  const r = await rig();
  await r.box.keepSampleElections([{ ...structuredClone(r.server.election), id: "fx-senate", name: "Senate" }]);
  const photo = await r.box.addPhoto(r.file(1_000), null, "fx-senate");
  const draft = await r.box.saveResultDraft({ figures: FIGURES, photoItemId: photo.id, electionId: "fx-senate" });
  await r.box.send(draft.id);
  await r.advance(PHOTO_WAIT_MS + MIN);
  assert.equal(r.server.calls("POST", "/api/v1/me/photos"), 0);
  assert.equal(r.server.calls("POST", "/api/v1/me/results"), 0);
  const views = r.box.getSnapshot().items;
  assert.ok(views.every((v) => v.status === "saved_on_phone" && v.waitingFor === MESSAGES.sample));
  // A real day replaces the sample set-ups.
  r.server.elections["e-senate"] = { ...structuredClone(r.server.election), id: "e-senate" };
  await r.box.refreshElections(["e-senate"]);
  assert.equal(r.box.election("fx-senate"), null);
});


test("a draft is found again for its election and kind, and is not sent until Send", async () => {
  const r = await dayRig();
  const draft = await r.box.saveResultDraft({ figures: { fields: { registered: 812 }, parties: {} }, electionId: "e-senate" });
  await r.box.updateDraft(draft.id, { figures: { fields: { registered: 812, accredited: 412 }, parties: { PDP: 1 } } });
  const found = await r.box.draftFor("e-senate", "result");
  assert.equal(found?.id, draft.id);
  assert.deepEqual(found?.figures.fields, { registered: 812, accredited: 412 });
  assert.equal(await r.box.draftFor("e-senate", "correction"), null);
  assert.equal(await r.box.draftFor("e-presidential", "result"), null);
  await r.box.kick();
  assert.equal(r.server.calls("POST", "/api/v1/me/results"), 0);
  // Sending checks the full figures.
  await assert.rejects(r.box.send(draft.id), OutboxError);
  await r.box.updateDraft(draft.id, { figures: FIGURES });
  await r.box.send(draft.id);
  await r.box.kick();
  assert.equal(await r.box.draftFor("e-senate", "result"), null);
  assert.equal(r.server.calls("POST", "/api/v1/me/results"), 1);
});

test("a sample day's check-in and taps stay on the phone", async () => {
  const r = await rig();
  await r.box.keepSampleElections([{ ...structuredClone(r.server.election), id: "fx-day", name: "Sample" }]);
  await r.box.addCheckIn(null, "fx-day");
  const tap = await r.box.addStatusTap("voting_started", "fx-day");
  await r.box.kick();
  assert.equal(r.server.calls("POST", "/api/v1/me/check-in"), 0);
  assert.equal(r.server.calls("POST", "/api/v1/me/status-updates"), 0);
  const view = r.box.getSnapshot().items.find((i) => i.id === tap.id);
  assert.equal(view?.tap, "voting_started");
  assert.equal(view?.waitingFor, MESSAGES.sample);
});


// --- Coalition agents: the collation sheets (EC8B / EC8C) ----------------------------------------

test("a coalition agent's photo, sheet and correction go to the collation endpoints with the area code", async () => {
  const server = new FakeServer();
  server.election = structuredClone(COLLATION_ELECTION);
  server.elections = { [COLLATION_ELECTION.id]: structuredClone(COLLATION_ELECTION) };
  const r = await rig({ server });
  const sheet = { fields: { valid: 395 }, parties: FIGURES.parties };
  // Only total valid votes besides the parties: the EC8A's eight lines are refused here.
  await assert.rejects(async () => {
    const d = await r.box.saveResultDraft({ figures: FIGURES });
    await r.box.send(d.id);
  }, (e: unknown) => e instanceof OutboxError && /total valid votes/.test(e.message));
  const photo = await r.box.addPhoto(r.file(1_000));
  assert.equal(photo.collation, "ward");
  assert.equal(photo.puCode, WARD);
  const draft = await r.box.saveResultDraft({ figures: sheet, sn: "B-7", photoItemId: photo.id });
  await r.box.send(draft.id);
  await r.box.kick();
  const sent = await item<ResultItem>(r, draft.id);
  assert.equal(sent.status, "received");
  const posts = server.log.filter((l) => l.method === "POST").map((l) => l.url.replace(/^\/api\/v1/, ""));
  assert.deepEqual(posts.map((u) => u.replace(/photo-\d+/, "ID")), [
    "/me/collation/photos", "/me/collation/photos/ID/uploaded", "/me/collation/results"]);
  const body = server.log.find((l) => l.url.endsWith("/me/collation/results"))!.json as Record<string, unknown>;
  assert.equal(body.area_code, WARD);
  assert.equal(body.pu_code, undefined);
  assert.deepEqual(body.fields, { valid: 395 });
  assert.equal(server.calls("POST", "/api/v1/me/results"), 0);
  // A correction follows its result, to the collation path, with the same promises.
  const fix = await r.box.saveCorrectionDraft({ figures: { ...sheet, fields: { valid: 396 }, parties: { ...sheet.parties, PDP: 191 } },
                                                reason: "PDP misread", resultItemId: draft.id, photoItemId: photo.id });
  await r.box.send(fix.id);
  await r.box.kick();
  assert.equal((await item<CorrectionItem>(r, fix.id)).server?.versionNumber, 2);
  assert.ok(server.log.some((l) => /\/me\/collation\/results\/result-\d+\/corrections$/.test(l.url)));
  // Retried after a lost answer: the same key and body, so one version only.
  assert.equal([...server.results.values()].length, 2);
});

test("a polling-unit agent's items still go to the EC8A endpoints with the PU code", async () => {
  const r = await rig();
  const photo = await r.box.addPhoto(r.file(1_000));
  assert.equal(photo.collation, undefined);
  await queueResult(r, photo.id);
  const body = r.server.log.find((l) => l.url.endsWith("/me/results"))!.json as Record<string, unknown>;
  assert.equal(body.pu_code, PU);
  assert.equal(body.area_code, undefined);
  assert.equal(r.server.calls("POST", "/api/v1/me/collation"), 0);
});

// --- Incidents and "I am in danger" -----------------------------------------------------

test("an incident with photos is saved offline, then sent with its photos when the network returns", async () => {
  const r = await rig({ online: false });
  r.server.down = true;
  const photo = await r.box.prepareIncidentPhoto(r.file(1_000, { fill: 4 }));
  const report = await r.box.addIncident({
    kind: "report", category: "vote_buying", severity: "serious",
    description: "  Men sharing   money at the gate ", photos: [photo],
    position: { latitude: 9.8, longitude: 9.7, accuracy_m: 20 },
  });
  let items = await r.items();
  assert.deepEqual(items.map((i) => [i.kind, i.status]), [
    ["incident", "saved_on_phone"], ["incident_photo", "saved_on_phone"],
  ]);
  assert.equal(r.box.getSnapshot().items.find((v) => v.kind === "incident_photo")!.waitingFor, MESSAGES.waitIncident);

  r.server.down = false;
  r.online.value = true;
  await r.box.goOnline();
  await r.advance(5_000);
  await r.advance(10_000);
  items = await r.items();
  assert.deepEqual(items.map((i) => i.status), ["received", "received"]);
  const sent = [...r.server.incidents.values()][0];
  assert.equal(sent.body.idempotency_key, report.key);
  assert.equal(sent.body.description, "Men sharing money at the gate");
  assert.equal(sent.body.place_code, PU);
  assert.equal(sent.body.photos, 1);
  assert.equal(sent.body.severity, "serious");
  const view = r.box.getSnapshot().items.find((v) => v.kind === "incident")!;
  assert.equal(view.incident!.ref, "INC-0001");
  // The photo went to the report's own link, the bytes unchanged.
  const [stored] = [...r.server.incidentPhotos.values()];
  assert.equal(stored.incidentId, sent.id);
  assert.equal(sha(r.server.stored.get(stored.id)!), photo.sha256);
});

test("a report whose answer was lost is sent again with the same key and body, never twice", async () => {
  const r = await rig();
  r.server.fail((req) => req.url.endsWith("/me/incidents"), { kind: "lost" });
  await r.box.addIncident({ kind: "report", category: "other", severity: "low", description: "Rain" });
  await r.advance(5_000);
  await r.advance(10_000);
  assert.equal(r.server.calls("POST", "/api/v1/me/incidents"), 2);
  assert.equal(r.server.incidents.size, 1);
  assert.equal((await r.items())[0].status, "received");
});

test("a danger alert goes before anything else waiting, and needs nothing but the press", async () => {
  const r = await rig({ online: false });
  await r.box.addCheckIn();
  await r.box.addIncident({ kind: "danger" });
  r.online.value = true;
  await r.box.goOnline();
  assert.equal(r.server.log[0].url, "/api/v1/me/incidents");
  const body = r.server.log[0].json as Record<string, unknown>;
  assert.equal(body.kind, "danger");
  assert.equal(body.place_code, null);
  assert.equal(body.severity, null);
});

test("a report needs what happened, how serious and a description; old photos are refused", async () => {
  const r = await rig();
  await assert.rejects(r.box.addIncident({ kind: "report", severity: "low", description: "x" }), OutboxError);
  await assert.rejects(r.box.addIncident({ kind: "report", category: "other", description: "x" }), OutboxError);
  await assert.rejects(r.box.addIncident({ kind: "report", category: "other", severity: "low", description: "  " }),
                       OutboxError);
  await assert.rejects(r.box.prepareIncidentPhoto(r.file(500, { age: MAX_PHOTO_AGE_MS + 1 })), PhotoRefused);
  const p = await r.box.prepareIncidentPhoto(r.file(500));
  await assert.rejects(
    r.box.addIncident({ kind: "report", category: "other", severity: "low", description: "x", photos: [p, p, p, p] }),
    OutboxError,
  );
});

test("incidents are sent even when the phone has no form set-up for the day", async () => {
  const r = await rig({ election: false });
  await r.box.addIncident({ kind: "report", category: "materials_late", severity: "low", description: "No BVAS" });
  await r.box.kick();
  assert.equal((await r.items())[0].status, "received");
  assert.equal(r.server.incidents.size, 1);
  assert.deepEqual(r.box.pendingElectionIds(), []);
});

// --- The agent's own day, not the room's current one (staging TEST election, 10 Dec 2026) -----------

/** The room's current election (GET /me/election, no ?election=) is another day's: no polling unit there. */
async function ownDayRig(opts: { online?: boolean } = {}): Promise<Rig> {
  const server = new FakeServer();
  server.election = { ...structuredClone(server.election), id: "e-current", name: "Presidential 2027", polling_unit: null };
  server.elections["e-test"] = { ...structuredClone(server.election), id: "e-test", name: "TEST Governorship",
                                 polling_unit: { code: PU }, settings: { ...server.election.settings, allow_no_photo: true } };
  server.elections["e-old"] = { ...structuredClone(server.election), id: "e-old", name: "Earlier", polling_unit: { code: "31-01-01-009" } };
  const r = await rig({ server, election: false, online: opts.online });
  await r.box.refreshElection();
  // The day lists an earlier election the phone still holds something for, after today's.
  await r.box.refreshElections(["e-test", "e-old"], ["e-test"]);
  return r;
}

test("own day not current: check-in, taps, incident, danger, photo and result all go with the agent's own day", async () => {
  const r = await ownDayRig();
  assert.equal(r.box.election()?.id, "e-test");
  const checkIn = await r.box.addCheckIn();
  assert.equal(checkIn.electionId, "e-test");
  assert.equal(checkIn.puCode, PU);
  const tap = await r.box.addStatusTap("accreditation_started");
  assert.equal(tap.electionId, "e-test");
  assert.equal(tap.checkInItemId, checkIn.id);
  await r.box.addIncident({ kind: "report", category: "other", severity: "low", description: "Rain" });
  await r.box.addIncident({ kind: "danger" });
  const photo = await r.box.addPhoto(r.file(1_000), null, "e-test");
  const draft = await r.box.saveResultDraft({ figures: FIGURES, photoItemId: photo.id, electionId: "e-test" });
  await r.box.send(draft.id);
  for (let i = 0; i < 5; i++) await r.advance(5_000);
  assert.ok((await r.items()).every((i) => i.status === "received"), JSON.stringify((await r.items()).map((i) => [i.kind, i.status, i.error])));
  assert.equal(([...r.server.checkIns.values()][0].body as Record<string, unknown>).pu_code, PU);
  const [report] = [...r.server.incidents.values()].filter((x) => x.body.kind === "report");
  assert.equal(report.body.place_code, PU);
  const sent = r.server.log.filter((q) => q.url === "/api/v1/me/results").map((q) => (q.json as Record<string, unknown>).election_id);
  assert.deepEqual(sent, ["e-test"]);
});

test("own day not current: the choice survives a restart, offline", async () => {
  const first = await ownDayRig();
  const r = await rig({ factory: first.factory, server: first.server, election: false, online: false });
  assert.equal(r.box.election()?.id, "e-test");
  assert.equal((await r.box.addCheckIn()).puCode, PU);
});

test("own day listed but its set-up not on the phone yet: nothing falls back to the room's current election", async () => {
  const server = new FakeServer();
  server.election = { ...structuredClone(server.election), id: "e-current", polling_unit: null };
  const r = await rig({ server });
  await r.box.refreshElection();
  r.server.down = true;
  await r.box.refreshElections(["e-test"]);
  assert.equal(r.box.election(), null);
  await assert.rejects(r.box.addCheckIn(), new RegExp(MESSAGES.noElection));
});

test("no day of the agent's known (older, day-less elections): the current election, as before", async () => {
  const r = await rig();
  assert.equal(r.box.election()?.id, r.server.election.id);
  r.server.election = { ...structuredClone(r.server.election), polling_unit: null };
  await r.box.refreshElection();
  await assert.rejects(r.box.addCheckIn(), new RegExp(MESSAGES.noPollingUnit));
});

test("the sample day is unchanged: its own sample election, kept on the phone and never sent", async () => {
  const r = await ownDayRig();
  await r.box.keepSampleElections([{ ...structuredClone(r.server.election), id: "fx-pres", polling_unit: { code: PU } }]);
  assert.equal(r.box.election()?.id, "e-current");
  const checkIn = await r.box.addCheckIn(null, "fx-pres");
  await r.advance(5_000);
  assert.equal(checkIn.electionId, "fx-pres");
  assert.equal(r.server.calls("POST", "/api/v1/me/check-in"), 0);
});

test("a result waiting for its photo uses its own election's photo rule, not the current election's", async () => {
  const r = await ownDayRig();
  r.server.fail((req) => req.url.endsWith("/me/photos"), { kind: "status", status: 422, detail: "No." }, 99);
  const photo = await r.box.addPhoto(r.file(1_000), null, "e-test");
  const draft = await r.box.saveResultDraft({ figures: FIGURES, photoItemId: photo.id, electionId: "e-test" });
  await r.box.send(draft.id);
  await r.advance(PHOTO_WAIT_MS + MIN);
  // e-test allows a result without a photo (the current election does not): it goes.
  assert.equal(r.server.calls("POST", "/api/v1/me/results"), 1);
});

// --- A phone clock that runs fast ------------------------------------------------------------

const AHEAD_PHOTO = "This photo's time is ahead of the server's clock. Set the phone's date and time to automatic, then call the situation room.";

test("a photo refused as taken in the future is tried again every few minutes, never stuck", async () => {
  const r = await rig();
  r.server.fail((q) => q.url === "/api/v1/me/photos", { kind: "status", status: 422, detail: AHEAD_PHOTO }, 2);
  const photo = await r.box.addPhoto(r.file(1_000));
  await r.box.kick();
  let saved = await item<PhotoItem>(r, photo.id);
  assert.equal(saved.failure, "clock_ahead");
  assert.equal(saved.error, MESSAGES.clockAhead);
  const view = r.box.getSnapshot().items.find((v) => v.id === photo.id)!;
  assert.equal(view.clockAhead, true);
  await r.advance(CLOCK_RETRY_MS); // still ahead
  await r.advance(CLOCK_RETRY_MS); // the real time caught up
  saved = await item<PhotoItem>(r, photo.id);
  assert.equal(saved.status, "received");
  assert.equal(r.box.getSnapshot().items.find((v) => v.id === photo.id)!.clockAhead, false);
});

test("after a while it waits for the agent; a retaken photo replaces it and the result follows the new one", async () => {
  const r = await rig();
  r.server.fail((q) => q.url === "/api/v1/me/photos", { kind: "status", status: 422, detail: AHEAD_PHOTO }, CLOCK_RETRIES);
  const stuck = await r.box.addPhoto(r.file(1_000));
  const result = await queueResult(r, stuck.id);
  for (let n = 0; n < CLOCK_RETRIES; n++) await r.advance(CLOCK_RETRY_MS);
  const gaveUp = await item<PhotoItem>(r, stuck.id);
  assert.equal(gaveUp.failure, "refused"); // no more tries on its own
  assert.equal(gaveUp.error, MESSAGES.clockAhead);
  assert.equal(r.box.getSnapshot().items.find((v) => v.id === stuck.id)!.clockAhead, true);
  assert.equal(r.server.calls("POST", "/api/v1/me/results"), 0); // the result waits for a photo

  // The agent sets the clock and takes the photo again.
  const fresh = await r.box.addPhoto(r.file(1_000, { fill: 5 }));
  await r.box.kick();
  assert.equal(await item(r, stuck.id), null); // the refused photo is gone from the phone
  assert.equal((await item<PhotoItem>(r, fresh.id)).status, "received");
  const sent = await item<ResultItem>(r, result.id);
  assert.equal(sent.photoItemId, fresh.id);
  assert.equal(sent.status, "received");
  assert.equal(sent.sentBody!.photo_id, (await item<PhotoItem>(r, fresh.id)).serverId);
  assert.equal((await r.items()).filter((i) => i.status !== "received").length, 0); // nothing left queued
});

test("a check-in refused for a fast clock goes again later at the phone's time then", async () => {
  const r = await rig();
  r.server.fail((q) => q.url === "/api/v1/me/check-in", { kind: "status", status: 422,
    detail: "The phone's time is ahead of the server's clock. Set the phone's date and time to automatic, then press again." });
  const checkIn = await r.box.addCheckIn();
  await r.box.kick();
  const waiting = await item<CheckInItem>(r, checkIn.id);
  assert.equal(waiting.failure, "clock_ahead");
  assert.equal(waiting.error, MESSAGES.clockAheadTap);
  await r.advance(CLOCK_RETRY_MS);
  const done = await item<CheckInItem>(r, checkIn.id);
  assert.equal(done.status, "received");
  assert.equal(done.key, checkIn.key); // the same key
  assert.equal((done.sentBody as { pressed_at: string }).pressed_at, new Date(START + CLOCK_RETRY_MS).toISOString());
});
