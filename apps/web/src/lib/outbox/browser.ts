/**
 * The one outbox for this page, wired to the browser: IndexedDB, fetch, the
 * canvas for images, online/offline events, a Web Lock so only one open tab
 * sends, and the persistent-storage request.
 */
import { browserImageTools } from "./image.ts";
import { Outbox } from "./outbox.ts";
import { IdbStore } from "./store.ts";
import { fetchTransport } from "./transport.ts";

const LOCK_NAME = "bi-outbox-sender";

let outbox: Promise<Outbox> | null = null;

async function withWebLock(fn: () => Promise<void>): Promise<boolean> {
  const locks = (navigator as Navigator & { locks?: LockManager }).locks;
  if (!locks) {
    await fn();
    return true;
  }
  return locks.request(LOCK_NAME, { ifAvailable: true }, async (lock) => {
    if (!lock) return false;
    await fn();
    return true;
  });
}

async function persistStorage(): Promise<boolean> {
  const storage = navigator.storage;
  if (!storage?.persist) return false;
  if (storage.persisted && (await storage.persisted())) return true;
  return storage.persist();
}

async function create(): Promise<Outbox> {
  const box = new Outbox({
    store: await IdbStore.open(),
    transport: fetchTransport(),
    images: browserImageTools,
    isOnline: () => navigator.onLine,
    withLock: withWebLock,
    persist: persistStorage,
  });
  window.addEventListener("online", () => void box.goOnline());
  window.addEventListener("offline", () => box.goOffline());
  // Coming back to the app is a good moment to try again.
  document.addEventListener("visibilitychange", () => {
    if (document.visibilityState === "visible") void box.kick();
  });
  await box.start();
  void box.refreshElection();
  return box;
}

/** The page's outbox, started on first use (browser only). */
export function getOutbox(): Promise<Outbox> {
  if (typeof window === "undefined") {
    return Promise.reject(new Error("The outbox only runs on the phone."));
  }
  outbox ??= create();
  return outbox;
}
