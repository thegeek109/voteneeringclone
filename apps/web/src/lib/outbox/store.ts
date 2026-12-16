/**
 * The outbox's IndexedDB database. Three object stores:
 *  - items: one row per queued thing (see types.ts), with a sequence number;
 *  - files: photo bytes ("original": exactly what is uploaded) and thumbnails,
 *    kept apart so listing the queue never loads the photos;
 *  - meta: the sequence counter, the election copy, the storage grant.
 *
 * Bytes are stored as ArrayBuffer (safer than Blob across browsers).
 */
import type { OutboxItem } from "./types.ts";

export const DB_NAME = "bi-outbox";
const DB_VERSION = 1;

export type FileKind = "original" | "thumbnail";

export interface ItemFiles {
  original?: ArrayBuffer;
  thumbnail?: ArrayBuffer;
}

export interface OutboxStore {
  /** Adds the item with the next sequence number, and its files, in one transaction. */
  addItem(item: Omit<OutboxItem, "seq">, files?: ItemFiles): Promise<OutboxItem>;
  putItem(item: OutboxItem): Promise<void>;
  getItem(id: string): Promise<OutboxItem | null>;
  /** Remove an item and its files. */
  deleteItem(id: string): Promise<void>;
  /** Every item, oldest first. */
  listItems(): Promise<OutboxItem[]>;
  getFile(itemId: string, kind: FileKind): Promise<ArrayBuffer | null>;
  getMeta<T>(key: string): Promise<T | null>;
  setMeta(key: string, value: unknown): Promise<void>;
  close(): void;
}

function request<T>(req: IDBRequest<T>): Promise<T> {
  return new Promise((resolve, reject) => {
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

function done(tx: IDBTransaction): Promise<void> {
  return new Promise((resolve, reject) => {
    tx.oncomplete = () => resolve();
    tx.onerror = () => reject(tx.error);
    tx.onabort = () => reject(tx.error ?? new Error("The phone's storage refused the change."));
  });
}

export function openIdb(factory: IDBFactory = globalThis.indexedDB, name = DB_NAME): Promise<IDBDatabase> {
  return new Promise((resolve, reject) => {
    const req = factory.open(name, DB_VERSION);
    req.onupgradeneeded = () => {
      const db = req.result;
      if (!db.objectStoreNames.contains("items")) {
        db.createObjectStore("items", { keyPath: "id" }).createIndex("seq", "seq", { unique: true });
      }
      if (!db.objectStoreNames.contains("files")) db.createObjectStore("files");
      if (!db.objectStoreNames.contains("meta")) db.createObjectStore("meta");
    };
    req.onsuccess = () => resolve(req.result);
    req.onerror = () => reject(req.error);
  });
}

export class IdbStore implements OutboxStore {
  private readonly db: IDBDatabase;

  private constructor(db: IDBDatabase) {
    this.db = db;
  }

  static async open(factory?: IDBFactory, name?: string): Promise<IdbStore> {
    return new IdbStore(await openIdb(factory, name));
  }

  async addItem(item: Omit<OutboxItem, "seq">, files: ItemFiles = {}): Promise<OutboxItem> {
    const tx = this.db.transaction(["items", "files", "meta"], "readwrite");
    const meta = tx.objectStore("meta");
    const finished = done(tx);
    const last = ((await request(meta.get("seq"))) as number | undefined) ?? 0;
    const saved = { ...item, seq: last + 1 } as OutboxItem;
    meta.put(saved.seq, "seq");
    tx.objectStore("items").add(saved);
    for (const [kind, bytes] of Object.entries(files)) {
      if (bytes) tx.objectStore("files").put(bytes, `${saved.id}:${kind}`);
    }
    await finished;
    return saved;
  }

  async putItem(item: OutboxItem): Promise<void> {
    const tx = this.db.transaction("items", "readwrite");
    tx.objectStore("items").put(item);
    await done(tx);
  }

  /** Remove an item and its files (a photo replaced by a retake). */
  async deleteItem(id: string): Promise<void> {
    const tx = this.db.transaction(["items", "files"], "readwrite");
    tx.objectStore("items").delete(id);
    const files = tx.objectStore("files");
    for (const kind of ["original", "thumbnail"]) files.delete(`${id}:${kind}`);
    await done(tx);
  }

    async getItem(id: string): Promise<OutboxItem | null> {
    const tx = this.db.transaction("items", "readonly");
    return ((await request(tx.objectStore("items").get(id))) as OutboxItem | undefined) ?? null;
  }

  async listItems(): Promise<OutboxItem[]> {
    const tx = this.db.transaction("items", "readonly");
    return (await request(tx.objectStore("items").index("seq").getAll())) as OutboxItem[];
  }

  async getFile(itemId: string, kind: FileKind): Promise<ArrayBuffer | null> {
    const tx = this.db.transaction("files", "readonly");
    return ((await request(tx.objectStore("files").get(`${itemId}:${kind}`))) as
      | ArrayBuffer
      | undefined) ?? null;
  }

  async getMeta<T>(key: string): Promise<T | null> {
    const tx = this.db.transaction("meta", "readonly");
    return ((await request(tx.objectStore("meta").get(key))) as T | undefined) ?? null;
  }

  async setMeta(key: string, value: unknown): Promise<void> {
    const tx = this.db.transaction("meta", "readwrite");
    tx.objectStore("meta").put(value, key);
    await done(tx);
  }

  close(): void {
    this.db.close();
  }
}
