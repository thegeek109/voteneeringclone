/**
 * The phone's outbox: everything the agent does is saved on the phone first,
 * then sent in the background, so nothing is lost or sent twice on a bad
 * network.
 *
 * - Items are sent oldest first. An item that has to wait (for its photo, its
 *   result, its check-in, or a retry time) does not hold up the others.
 * - Every item has an idempotency key made once when it is created, and its
 *   request body is frozen the first time it is sent; every retry repeats
 *   exactly that request, which the server answers with what it already has.
 * - Retries wait longer each time (3 s doubling up to 5 min). With no
 *   connection, sending stops until the phone is back online or the app
 *   starts again. A request the server refuses (4xx) stays "Saved on phone"
 *   with the server's reason until the agent retries it.
 * - Photos go: register -> upload to the link the server gives -> confirm.
 *   A result goes after its photo, or after PHOTO_WAIT_MS without it.
 *
 * Relative .ts imports: this module also runs under Node's test runner.
 */
import { PHONE_STATUS_LABEL, type PhoneStatus } from "../domain/status.ts";
import { preparePhoto, type ImageTools, type PreparedPhoto } from "./photo.ts";
import type { OutboxStore } from "./store.ts";
import { HttpError, NetworkError, type Transport } from "./transport.ts";
import type {
  CheckInItem,
  CorrectionItem,
  ElectionCopy,
  Figures,
  IncidentItem,
  IncidentKind,
  IncidentPhotoItem,
  ItemKind,
  OutboxItem,
  PhotoItem,
  Position,
  ResultItem,
  ServerResult,
  SheetWarningItem,
  SheetWarningOutcome,
  StatusTapItem,
  StatusTapKind,
} from "./types.ts";

/** A result waits this long for its photo to be confirmed, then goes anyway. */
export const PHOTO_WAIT_MS = 10 * 60 * 1000;
export const RETRY_FIRST_MS = 3_000;
export const RETRY_MAX_MS = 5 * 60 * 1000;
/** When another open tab is sending, look again after this long. */
const OTHER_TAB_RECHECK_MS = 30_000;

export const META_ELECTION = "election";
/** The set-up of each of today's elections, by id (several forms on one day). */
export const META_ELECTIONS = "elections";
export const META_PERSISTED = "persisted";
/** The elections of the agent's own day (ids, in the day's order): what an action with no election goes with. */
export const META_ON_DAY = "on_day";

export const MESSAGES = {
  offline: "No connection. Everything is saved on the phone and will be sent when the connection returns.",
  signedOut: "Sign in again to send what is saved on the phone.",
  serverBusy: "The situation room could not take it just now. The phone will try again.",
  phoneProblem: "The phone could not send this. It will try again.",
  noElection: "Open the app once with a connection so it can load the election set-up.",
  noPollingUnit: "You have no polling unit yet. Call the situation room.",
  noArea: "This sheet is not yours to send: you have no ward or local government for it. Call the situation room.",
  noFormSetup: "This form is not on the phone yet. Open Today's forms once with a connection.",
  sample: "Sample form: kept on the phone, never sent.",
  otherElection: "This was saved for a different election, so it was not sent. Call the situation room.",
  photoMissing: "The photo's file is missing on the phone. Take the photo again.",
  waitPhoto: "Waiting for the photo to be sent first.",
  waitResult: "Waiting for the first result to be sent.",
  waitCheckIn: "Waiting for the check-in to be sent first.",
  retrySoon: "Will try again shortly.",
  waitIncident: "Waiting for the report to be sent first.",
  clockAhead:
    "Your phone's clock is ahead of the real time, so the situation room could not accept this. " +
    "Set the phone's date and time to automatic, then take the photo again. The phone also tries again every few minutes.",
  clockAheadTap:
    "Your phone's clock is ahead of the real time, so the situation room could not accept this. " +
    "Set the phone's date and time to automatic; the phone tries again every few minutes.",
} as const;

/** The server refused the item's time as in the future (its phrase for this, on every route). */
export function isClockAhead(e: unknown): boolean {
  return e instanceof HttpError && e.status === 422 && /ahead of the server's clock/i.test(e.message);
}
/** A clock-ahead item is tried again this often, this many times, then waits for the agent. */
export const CLOCK_RETRY_MS = 5 * 60_000;
export const CLOCK_RETRIES = 12;

/** Photo rules for an incident when the phone has no form set-up yet (the server's defaults). */
export const INCIDENT_PHOTO_RULES: Pick<ElectionCopy, "settings" | "photo_content_types"> = {
  settings: { photo_max_bytes: 20_000_000, photo_max_long_edge_px: 4000, allow_no_photo: true },
  photo_content_types: ["image/jpeg"],
};
/** At most this many photos with one report. */
export const MAX_INCIDENT_PHOTOS = 3;

/** What the agent fills in on "Report an incident" (or nothing but the position, for a danger alert). */
export interface IncidentInput {
  kind: IncidentKind;
  category?: string | null;
  severity?: string | null;
  description?: string | null;
  position?: Position | null;
  /** Photos already checked when they were taken (prepareIncidentPhoto). */
  photos?: PreparedPhoto[];
  /** The form set-up to file it with; the current one if left out. */
  electionId?: string;
}

/** GET /me/photos/{id}/ocr's "sheet": the photo's sheet is not the one it is being sent as. */
export interface SheetLook {
  codes: string[];
  looks_like: string[];
  sent_as: string | null;
  sheet_pu_code: string | null;
  unsure: boolean;
  message: string;
}

export interface SheetCheck {
  done: boolean;
  sheet: SheetLook | null;
  photoServerId?: string;
}

export class OutboxError extends Error {
  constructor(message: string) {
    super(message);
    this.name = "OutboxError";
  }
}

export interface Timers {
  set(fn: () => void, ms: number): unknown;
  clear(handle: unknown): void;
}

export interface OutboxDeps {
  store: OutboxStore;
  transport: Transport;
  images?: ImageTools;
  now?: () => number;
  newId?: () => string;
  /** 0..1, spreads retries out a little. */
  random?: () => number;
  isOnline?: () => boolean;
  timers?: Timers;
  /** Runs fn only if no other tab is sending; returns false if it did not run. */
  withLock?: (fn: () => Promise<void>) => Promise<boolean>;
  /** Asks the browser to keep this site's storage; resolves to whether it will. */
  persist?: () => Promise<boolean>;
}

export interface ItemView {
  id: string;
  seq: number;
  kind: ItemKind;
  /** The election (form) this was made for. */
  electionId: string;
  puCode: string;
  status: PhoneStatus;
  /** "Draft", "Saved on phone", "Sending", "Received". */
  statusLabel: string;
  /** The last problem in plain words. */
  error: string | null;
  /** Refused by the server: shown with a retry button. */
  needsRetry: boolean;
  /** Refused because the phone's clock is fast (being tried again, or waiting for the agent). */
  clockAhead: boolean;
  /** Why it is not being sent right now, if it is waiting. */
  waitingFor: string | null;
  createdAt: number;
  receivedAt: number | null;
  /** Results and corrections: what the server said. */
  server: ServerResult | null;
  /** Results and corrections: the photo item they go with. */
  photoItemId: string | null;
  /** Status taps: which one. */
  tap: StatusTapKind | null;
  /** Incident reports and danger alerts: what was reported, and the server's reference once sent. */
  incident: {
    kind: IncidentKind;
    category: string | null;
    severity: string | null;
    photos: number;
    ref: string | null;
    statusLabel: string | null;
  } | null;
  /** An incident's photos: the report they go with. */
  incidentItemId: string | null;
}

export interface OutboxSnapshot {
  items: ItemView[];
  /** Saved on phone or sending (drafts not counted). */
  waiting: number;
  lastError: string | null;
  online: boolean;
  signedOut: boolean;
  /** Whether the browser agreed to keep the outbox (null: not asked yet). */
  persisted: boolean | null;
  sending: boolean;
}

export const EMPTY_SNAPSHOT: OutboxSnapshot = {
  items: [],
  waiting: 0,
  lastError: null,
  online: true,
  signedOut: false,
  persisted: null,
  sending: false,
};

export function retryDelay(attempts: number, random: () => number = Math.random): number {
  const base = Math.min(RETRY_MAX_MS, RETRY_FIRST_MS * 2 ** Math.max(0, attempts - 1));
  return Math.min(RETRY_MAX_MS, Math.round(base * (0.8 + 0.4 * random())));
}

export function uuid(): string {
  const c = globalThis.crypto;
  if (typeof c.randomUUID === "function") return c.randomUUID();
  // randomUUID needs a secure context; fall back for http on a test network.
  const b = c.getRandomValues(new Uint8Array(16));
  b[6] = (b[6] & 0x0f) | 0x40;
  b[8] = (b[8] & 0x3f) | 0x80;
  const h = Array.from(b, (x) => x.toString(16).padStart(2, "0")).join("");
  return `${h.slice(0, 8)}-${h.slice(8, 12)}-${h.slice(12, 16)}-${h.slice(16, 20)}-${h.slice(20)}`;
}

const realTimers: Timers = {
  set: (fn, ms) => setTimeout(fn, ms),
  clear: (handle) => clearTimeout(handle as ReturnType<typeof setTimeout>),
};

type Outcome = "continue" | "stop";

/** Where an item goes: /me (polling unit, EC8A) or /me/collation (a coalition agent's sheet). */
export function collationPath(item: Pick<OutboxItem, "collation">): string {
  return item.collation ? "/me/collation" : "/me";
}

function isWhole(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

export class Outbox {
  private readonly store: OutboxStore;
  private readonly transport: Transport;
  private readonly images: ImageTools | undefined;
  private readonly now: () => number;
  private readonly newId: () => string;
  private readonly random: () => number;
  private readonly timers: Timers;
  private readonly withLock: (fn: () => Promise<void>) => Promise<boolean>;
  private readonly persist: (() => Promise<boolean>) | undefined;

  private items: OutboxItem[] = [];
  private electionCopy: ElectionCopy | null = null;
  /** Today's elections' set-ups, by id. */
  private copies: Record<string, ElectionCopy> = {};
  /**
   * The agent's own day's elections (from GET /me/election-day). While there
   * are any, an action with no election goes with the first of them, never
   * with the room's current election (GET /me/election with no ?election=),
   * which may be another day's where the agent has no polling unit.
   */
  private onDay: string[] = [];
  private online: boolean;
  private signedOut = false;
  private connectionError: string | null = null;
  private persisted: boolean | null = null;
  private sending = false;
  private running: Promise<void> | null = null;
  private again = false;
  private timer: unknown = null;
  private snapshot: OutboxSnapshot = EMPTY_SNAPSHOT;
  private readonly listeners = new Set<() => void>();

  constructor(deps: OutboxDeps) {
    this.store = deps.store;
    this.transport = deps.transport;
    this.images = deps.images;
    this.now = deps.now ?? Date.now;
    this.newId = deps.newId ?? uuid;
    this.random = deps.random ?? Math.random;
    this.timers = deps.timers ?? realTimers;
    this.withLock =
      deps.withLock ??
      (async (fn) => {
        await fn();
        return true;
      });
    this.persist = deps.persist;
    this.online = deps.isOnline ? deps.isOnline() : true;
  }

  // --- Reading -------------------------------------------------------------------

  subscribe = (listener: () => void): (() => void) => {
    this.listeners.add(listener);
    return () => this.listeners.delete(listener);
  };

  getSnapshot = (): OutboxSnapshot => this.snapshot;

  /** A new id (UUID), as the outbox makes its own (works on a plain-http test network too). */
  makeId(): string {
    return this.newId();
  }

  getThumbnail(itemId: string): Promise<ArrayBuffer | null> {
    return this.store.getFile(itemId, "thumbnail");
  }

  /**
   * Whether the photo's sheet looks like the one it is being sent as (spec
   * 8.23), from the server's reading. `done` once the reading has answered or
   * failed (stop asking); `sheet` only when the header names another election
   * or polling unit. Never throws: no answer means no warning.
   */
  async sheetLook(photoItemId: string): Promise<SheetCheck> {
    const photo = this.byId(photoItemId);
    if (!photo || photo.kind !== "photo" || !photo.serverId || photo.collation) return { done: false, sheet: null };
    try {
      const res = await this.transport({ method: "GET", url: `/api/v1/me/photos/${photo.serverId}/ocr` });
      if (res.status < 200 || res.status >= 300) return { done: false, sheet: null };
      const body = res.body as { state?: string; sheet?: SheetLook | null };
      const done = ["ready", "failed", "photo_problem"].includes(body.state ?? "");
      return { done, sheet: body.sheet ?? null, photoServerId: photo.serverId };
    } catch {
      return { done: false, sheet: null };
    }
  }

  /**
   * With an id, that one of today's elections' set-up. With none: the first
   * of the agent's own day's elections whose set-up is on the phone; only
   * when the phone knows no day of the agent's (older, day-less elections),
   * the room's current election.
   */
  election(id?: string): ElectionCopy | null {
    if (id === undefined) {
      if (this.onDay.length === 0) return this.electionCopy;
      const own = this.onDay.map((x) => this.copies[x]).find((c) => c && !c.sample);
      return own ?? null;
    }
    return this.copies[id] ?? (this.electionCopy?.id === id ? this.electionCopy : null);
  }

  /** Elections whose items may be sent. */
  private knownElections(): Set<string> {
    const ids = new Set(Object.keys(this.copies));
    if (this.electionCopy) ids.add(this.electionCopy.id);
    return ids;
  }

  // --- Starting and connectivity -------------------------------------------------

  /** On app start: load what is saved, pick up interrupted sends, then send. */
  async start(): Promise<void> {
    this.electionCopy = await this.store.getMeta<ElectionCopy>(META_ELECTION);
    this.copies = (await this.store.getMeta<Record<string, ElectionCopy>>(META_ELECTIONS)) ?? {};
    this.onDay = (await this.store.getMeta<string[]>(META_ON_DAY)) ?? [];
    this.persisted = await this.store.getMeta<boolean>(META_PERSISTED);
    const now = this.now();
    for (const item of await this.store.listItems()) {
      // "Sending" when the app closed: the send was cut off; it is still
      // saved on the phone and goes again with the same key.
      const interrupted = item.status === "sending";
      // Everything waiting is tried again now, including refusals: the
      // situation room may have fixed the cause (e.g. an assignment).
      if (interrupted || (item.status === "saved_on_phone" && item.nextAttemptAt > now) ||
          (item.status === "saved_on_phone" && item.failure === "refused")) {
        await this.store.putItem({
          ...item,
          status: item.status === "sending" ? "saved_on_phone" : item.status,
          nextAttemptAt: now,
          failure: item.failure === "refused" ? null : item.failure,
        } as OutboxItem);
      }
    }
    await this.refresh();
    await this.askToPersist();
    void this.kick();
  }

  private async askToPersist(): Promise<void> {
    if (this.persisted === true || !this.persist) return;
    let granted = false;
    try {
      granted = await this.persist();
    } catch {
      granted = false;
    }
    this.persisted = granted;
    await this.store.setMeta(META_PERSISTED, granted);
    this.publish();
  }

  /** The phone came back online: try everything that failed for lack of a connection. */
  async goOnline(): Promise<void> {
    this.online = true;
    this.connectionError = null;
    const now = this.now();
    for (const item of await this.store.listItems()) {
      if (item.status === "saved_on_phone" && item.failure === "network" && item.nextAttemptAt > now) {
        await this.store.putItem({ ...item, nextAttemptAt: now });
      }
    }
    await this.refresh();
    await this.kick();
  }

  goOffline(): void {
    this.online = false;
    this.cancelTimer();
    this.publish();
  }

  /** The agent signed in again after a 401. */
  async signedIn(): Promise<void> {
    this.signedOut = false;
    await this.refresh();
    await this.kick();
  }

  /** Fetch the election set-up and keep a copy for offline use. */
  async refreshElection(): Promise<ElectionCopy | null> {
    try {
      const res = await this.transport({ method: "GET", url: "/api/v1/me/election" });
      if (res.status === 200 && res.body && typeof res.body === "object") {
        this.electionCopy = res.body as ElectionCopy;
        await this.store.setMeta(META_ELECTION, this.electionCopy);
        this.publish();
      } else if (res.status === 401) {
        this.signedOut = true;
        this.publish();
      }
    } catch (e) {
      if (!(e instanceof NetworkError)) throw e;
    }
    return this.electionCopy;
  }

  /**
   * Fetch and keep the set-up of each of today's elections (one per form),
   * for offline use. Copies for elections no longer in the list are dropped,
   * so anything still saved for them is not sent (MESSAGES.otherElection).
   * With no connection, the copies already on the phone are kept. An answer
   * for another election (a server without per-election set-ups) is ignored.
   * ``onDay``: which of them are the agent's own day's (not earlier ones the
   * phone still holds something for); all of them if left out.
   */
  async refreshElections(ids: string[], onDay: string[] = ids): Promise<Record<string, ElectionCopy>> {
    const next: Record<string, ElectionCopy> = {};
    for (const id of ids) {
      try {
        const res = await this.transport({
          method: "GET",
          url: `/api/v1/me/election?election=${encodeURIComponent(id)}`,
        });
        const body = res.body as ElectionCopy | null;
        if (res.status === 200 && body && typeof body === "object" && body.id === id) {
          next[id] = body;
          continue;
        }
        if (res.status === 401) this.signedOut = true;
      } catch (e) {
        if (!(e instanceof NetworkError)) throw e;
      }
      const kept = this.copies[id];
      if (kept && !kept.sample) next[id] = kept;
    }
    await this.setOnDay(onDay.filter((x) => ids.includes(x)));
    await this.setCopies(next);
    return next;
  }

  /**
   * Elections something on this phone is still waiting to send for (any item
   * not yet received, drafts included). The day asks the server to keep
   * listing them, so a past election's photo or result is still sent.
   */
  pendingElectionIds(): string[] {
    const ids = new Set<string>();
    for (const item of this.items) {
      // Incidents belong to the day, not to a form: they need no set-up to be sent.
      if (item.kind === "incident" || item.kind === "incident_photo") continue;
      if (item.status !== "received" && !this.copies[item.electionId]?.sample) ids.add(item.electionId);
    }
    return [...ids];
  }

  /** Keep built-in sample set-ups (sample election day). Their items are never sent. */
  async keepSampleElections(copies: ElectionCopy[]): Promise<void> {
    await this.setOnDay([]);
    await this.setCopies(Object.fromEntries(copies.map((c) => [c.id, { ...c, sample: true }])));
  }

  private async setOnDay(ids: string[]): Promise<void> {
    this.onDay = ids;
    await this.store.setMeta(META_ON_DAY, ids);
  }

  private async setCopies(copies: Record<string, ElectionCopy>): Promise<void> {
    this.copies = copies;
    await this.store.setMeta(META_ELECTIONS, copies);
    this.publish();
  }

  // --- Adding things ----------------------------------------------------------------

  /** The current election's set-up, or the given election's. */
  private requireElection(electionId?: string): { election: ElectionCopy; puCode: string } {
    const election = this.election(electionId);
    if (!election) throw new OutboxError(electionId === undefined ? MESSAGES.noElection : MESSAGES.noFormSetup);
    // A coalition agent's sheet names their ward or LGA instead of a polling unit.
    if (election.collation) return { election, puCode: election.collation.code };
    if (election.fields.length === 1 && election.polling_unit === null && election.collation === null) {
      throw new OutboxError(MESSAGES.noArea);
    }
    if (!election.polling_unit) throw new OutboxError(MESSAGES.noPollingUnit);
    return { election, puCode: election.polling_unit.code };
  }

  private base(kind: ItemKind, status: PhoneStatus, electionId?: string) {
    const { election, puCode } = this.requireElection(electionId);
    const now = this.now();
    return {
      id: this.newId(),
      kind,
      key: this.newId(),
      status,
      electionId: election.id,
      puCode,
      ...(election.collation ? { collation: election.collation.level } : {}),
      createdAt: now,
      queuedAt: status === "draft" ? null : now,
      attempts: 0,
      nextAttemptAt: now,
      error: null,
      failure: null,
      receivedAt: null,
      sentBody: null,
    };
  }

  /** A photo from the camera app. Throws PhotoRefused with a plain reason. */
  async addPhoto(
    file: Blob & { lastModified: number },
    position: Position | null = null,
    electionId?: string,
  ): Promise<PhotoItem> {
    const { election } = this.requireElection(electionId);
    if (!this.images) throw new OutboxError("Photos cannot be prepared on this phone.");
    const prepared = await preparePhoto(file, election, this.images, this.now());
    const item: Omit<PhotoItem, "seq"> = {
      ...this.base("photo", "saved_on_phone", electionId),
      kind: "photo",
      photo: {
        sha256: prepared.sha256,
        size: prepared.size,
        contentType: prepared.contentType,
        capturedAt: prepared.capturedAt,
        position,
        shrunk: prepared.shrunk,
        originalSize: prepared.originalSize,
        originalSha256: prepared.originalSha256,
      },
      stage: "register",
      serverId: null,
      upload: null,
      uploadRefusals: 0,
    };
    const saved = await this.store.addItem(item, {
      original: prepared.bytes,
      thumbnail: prepared.thumbnail ?? undefined,
    });
    await this.replaceClockAheadPhotos(saved as PhotoItem);
    await this.refresh();
    void this.kick();
    return saved as PhotoItem;
  }

  /**
   * A retake replaces this election's photos the server refused as taken in
   * the future: results and corrections still waiting for such a photo
   * follow the new one, and the refused photo is removed from the phone.
   */
  private async replaceClockAheadPhotos(fresh: PhotoItem): Promise<void> {
    const items = await this.store.listItems();
    const stuck = items.filter(
      (i): i is PhotoItem => i.kind === "photo" && i.id !== fresh.id && i.electionId === fresh.electionId &&
        i.status === "saved_on_phone" && i.stage === "register" &&
        (i.failure === "clock_ahead" || (i.failure === "refused" && i.error === MESSAGES.clockAhead)),
    );
    if (!stuck.length) return;
    const ids = new Set(stuck.map((p) => p.id));
    for (const i of items) {
      if ((i.kind === "result" || i.kind === "correction") && i.sentBody === null && i.photoItemId && ids.has(i.photoItemId)) {
        await this.store.putItem({ ...i, photoItemId: fresh.id } as OutboxItem);
      }
    }
    for (const p of stuck) await this.store.deleteItem(p.id);
  }

  /** A result being typed in: saved on the phone, not sent until send(). */
  async saveResultDraft(input: {
    figures: Figures;
    sn?: string | null;
    photoItemId?: string | null;
    /** Which of today's elections (forms); the current election if left out. */
    electionId?: string;
  }): Promise<ResultItem> {
    const item: Omit<ResultItem, "seq"> = {
      ...this.base("result", "draft", input.electionId),
      kind: "result",
      figures: structuredClone(input.figures),
      sn: input.sn ?? null,
      photoItemId: input.photoItemId ?? null,
      server: null,
    };
    const saved = await this.store.addItem(item);
    await this.refresh();
    return saved as ResultItem;
  }

  async saveCorrectionDraft(input: {
    figures: Figures;
    reason: string;
    sn?: string | null;
    photoItemId?: string | null;
    resultId?: string | null;
    resultItemId?: string | null;
    electionId?: string;
  }): Promise<CorrectionItem> {
    if (!input.resultId && !input.resultItemId) {
      throw new OutboxError("Say which result this corrects.");
    }
    const item: Omit<CorrectionItem, "seq"> = {
      ...this.base("correction", "draft", input.electionId),
      kind: "correction",
      figures: structuredClone(input.figures),
      sn: input.sn ?? null,
      reason: input.reason,
      photoItemId: input.photoItemId ?? null,
      resultId: input.resultId ?? null,
      resultItemId: input.resultItemId ?? null,
      server: null,
    };
    const saved = await this.store.addItem(item);
    await this.refresh();
    return saved as CorrectionItem;
  }

  /**
   * The newest unsent draft of this kind for an election, so the confirm
   * screen can show what the agent had typed before the app closed.
   */
  async draftFor(electionId: string, kind: "result" | "correction"): Promise<ResultItem | CorrectionItem | null> {
    const drafts = (await this.store.listItems()).filter(
      (i): i is ResultItem | CorrectionItem => i.kind === kind && i.status === "draft" && i.electionId === electionId,
    );
    return drafts.at(-1) ?? null;
  }

  /** Change a draft. The key stays the same; nothing has been sent yet. */
  async updateDraft(
    id: string,
    changes: Partial<Pick<CorrectionItem, "figures" | "sn" | "reason" | "photoItemId" | "sheetWarningId">>,
  ): Promise<OutboxItem> {
    const item = await this.store.getItem(id);
    if (!item || (item.kind !== "result" && item.kind !== "correction")) {
      throw new OutboxError("That draft is not on the phone.");
    }
    if (item.status !== "draft") throw new OutboxError("This has already been saved for sending.");
    const next = { ...item, ...changes } as OutboxItem;
    if (item.kind === "result") delete (next as Partial<CorrectionItem>).reason;
    await this.store.putItem(next);
    await this.refresh();
    return next;
  }

  /** The agent pressed Send: check the figures, then queue the draft. */
  async send(id: string): Promise<OutboxItem> {
    const item = await this.store.getItem(id);
    if (!item || (item.kind !== "result" && item.kind !== "correction")) {
      throw new OutboxError("That draft is not on the phone.");
    }
    if (item.status !== "draft") return item;
    // Checked against its own election's set-up (each form has its own party list).
    const { election } = this.requireElection(this.election(item.electionId) ? item.electionId : undefined);
    this.checkFigures(item.figures, election);
    if (item.kind === "correction" && !item.reason.trim()) {
      throw new OutboxError("Say why you are correcting the result.");
    }
    const now = this.now();
    const queued = { ...item, status: "saved_on_phone", queuedAt: now, nextAttemptAt: now } as OutboxItem;
    await this.store.putItem(queued);
    await this.refresh();
    void this.kick();
    return queued;
  }

  private checkFigures(figures: Figures, election: ElectionCopy): void {
    const fieldKeys = election.fields.map((f) => f.key).sort();
    const partyCodes = election.result_parties.map((p) => p.code).sort();
    const sameKeys = (obj: Record<string, number>, keys: string[]) =>
      JSON.stringify(Object.keys(obj).sort()) === JSON.stringify(keys);
    if (!sameKeys(figures.fields, fieldKeys) || !Object.values(figures.fields).every(isWhole)) {
      throw new OutboxError(
        election.collation
          ? "Enter total valid votes from the sheet, as a whole number (0 or more)."
          : "Enter all eight numbered figures from the sheet, as whole numbers (0 or more).",
      );
    }
    if (!sameKeys(figures.parties, partyCodes) || !Object.values(figures.parties).every(isWhole)) {
      throw new OutboxError("Enter every party figure as a whole number (0 or more).");
    }
  }

  /**
   * "I have arrived", with the phone's time now. One check-in covers the day;
   * it goes with the current election unless an election is given (a sample
   * day's check-in is given a sample election, so it is never sent).
   */
  async addCheckIn(position: Position | null = null, electionId?: string): Promise<CheckInItem> {
    const item: Omit<CheckInItem, "seq"> = {
      ...this.base("check_in", "saved_on_phone", electionId),
      kind: "check_in",
      pressedAt: new Date(this.now()).toISOString(),
      position,
      serverId: null,
    };
    const saved = await this.store.addItem(item);
    await this.refresh();
    void this.kick();
    return saved as CheckInItem;
  }

  /**
   * "Accreditation started" / "Voting started", with the phone's time now. It
   * goes with the check-in's election (a sample day's tap stays on the phone).
   */
  async addStatusTap(tap: StatusTapKind, electionId?: string): Promise<StatusTapItem> {
    const base = this.base("status_tap", "saved_on_phone", electionId);
    const checkIn = [...(await this.store.listItems())]
      .reverse()
      .find((i) => i.kind === "check_in" && i.electionId === base.electionId && i.puCode === base.puCode);
    const item: Omit<StatusTapItem, "seq"> = {
      ...base,
      kind: "status_tap",
      tap,
      pressedAt: new Date(this.now()).toISOString(),
      checkInItemId: checkIn?.id ?? null,
      serverId: null,
    };
    const saved = await this.store.addItem(item);
    await this.refresh();
    void this.kick();
    return saved as StatusTapItem;
  }

  /**
   * A "wrong sheet?" warning shown before Send (outcome null), or the agent's
   * answer to it (spec 8.23). Saved on the phone, then sent like the rest.
   */
  async addSheetWarning(w: {
    warningId: string;
    electionId: string;
    photoServerId: string;
    shownAt: string;
    message: string;
    outcome: SheetWarningOutcome | null;
  }): Promise<SheetWarningItem> {
    const base = this.base("sheet_warning", "saved_on_phone", w.electionId);
    const item: Omit<SheetWarningItem, "seq"> = {
      ...base,
      kind: "sheet_warning",
      warningId: w.warningId,
      photoServerId: w.photoServerId,
      shownAt: w.shownAt,
      message: w.message,
      outcome: w.outcome,
      outcomeAt: w.outcome ? new Date(this.now()).toISOString() : null,
    };
    const saved = await this.store.addItem(item);
    await this.refresh();
    void this.kick();
    return saved as SheetWarningItem;
  }

  /**
   * Check a photo for an incident report as soon as it is taken (the same
   * rules as the result sheet: straight from the camera, the original bytes
   * unless over the size limit). Throws PhotoRefused with a plain reason.
   */
  async prepareIncidentPhoto(file: Blob & { lastModified: number }, electionId?: string): Promise<PreparedPhoto> {
    if (!this.images) throw new OutboxError("Photos cannot be prepared on this phone.");
    const rules = this.election(electionId) ?? INCIDENT_PHOTO_RULES;
    return preparePhoto(file, rules, this.images, this.now(), "what happened");
  }

  /**
   * An incident report or "I am in danger": saved on the phone at once, then
   * sent (a danger alert before anything else waiting). Its photos follow it.
   */
  async addIncident(input: IncidentInput): Promise<IncidentItem> {
    const photos = input.photos ?? [];
    if (photos.length > MAX_INCIDENT_PHOTOS) throw new OutboxError(`Add at most ${MAX_INCIDENT_PHOTOS} photos.`);
    const description = (input.description ?? "").replace(/\s+/g, " ").trim() || null;
    if (input.kind === "report") {
      if (!input.category) throw new OutboxError("Choose what happened.");
      if (!input.severity) throw new OutboxError("Choose how serious it is.");
      if (!description) throw new OutboxError("Describe briefly what happened.");
    }
    const election = this.election(input.electionId);
    const now = this.now();
    const base = {
      kind: "incident" as const,
      key: this.newId(),
      status: "saved_on_phone" as const,
      electionId: election?.id ?? "",
      // A report names the polling unit or area the phone shows; a danger
      // alert names none, so it is never refused for an out-of-date set-up.
      puCode: input.kind === "report" ? (election?.collation?.code ?? election?.polling_unit?.code ?? "") : "",
      createdAt: now,
      queuedAt: now,
      attempts: 0,
      nextAttemptAt: now,
      error: null,
      failure: null,
      receivedAt: null,
      sentBody: null,
    };
    const incident = (await this.store.addItem({
      ...base,
      id: this.newId(),
      incident: {
        kind: input.kind,
        category: input.kind === "report" ? (input.category ?? null) : null,
        severity: input.kind === "report" ? (input.severity ?? null) : "critical",
        description,
        reportedAt: new Date(now).toISOString(),
        position: input.position ?? null,
        photos: input.kind === "report" ? photos.length : 0,
      },
      server: null,
    } as Omit<IncidentItem, "seq">)) as IncidentItem;
    if (input.kind === "report") {
      for (const p of photos) {
        const item: Omit<IncidentPhotoItem, "seq"> = {
          ...base,
          kind: "incident_photo",
          id: this.newId(),
          key: this.newId(),
          incidentItemId: incident.id,
          photo: {
            sha256: p.sha256,
            size: p.size,
            contentType: p.contentType,
            capturedAt: p.capturedAt,
            position: input.position ?? null,
            shrunk: p.shrunk,
            originalSize: p.originalSize,
            originalSha256: p.originalSha256,
          },
          stage: "register",
          serverId: null,
          upload: null,
          uploadRefusals: 0,
        };
        await this.store.addItem(item, { original: p.bytes, thumbnail: p.thumbnail ?? undefined });
      }
    }
    await this.refresh();
    void this.kick();
    return incident;
  }

  /** The agent pressed "Try again" on a refused item. */
  async retry(id: string): Promise<void> {
    const item = await this.store.getItem(id);
    if (!item || item.status !== "saved_on_phone") return;
    await this.store.putItem({ ...item, failure: null, nextAttemptAt: this.now() });
    await this.refresh();
    await this.kick();
  }

  // --- Sending ------------------------------------------------------------------------

  /** Send what is ready now. Resolves when this round of sending is over. */
  kick(): Promise<void> {
    if (this.running) {
      this.again = true;
      return this.running;
    }
    this.running = (async () => {
      try {
        do {
          this.again = false;
          const ran = await this.withLock(() => this.pass());
          if (!ran) {
            this.schedule(this.now() + OTHER_TAB_RECHECK_MS);
            return;
          }
        } while (this.again);
        this.schedule();
      } finally {
        this.running = null;
        this.sending = false;
        this.publish();
      }
    })();
    return this.running;
  }

  private async pass(): Promise<void> {
    for (;;) {
      if (!this.online || this.signedOut) return;
      await this.refresh();
      const now = this.now();
      // A danger alert goes before anything else that is waiting.
      const next =
        this.items.find((item) => item.kind === "incident" && item.incident.kind === "danger" &&
                                  this.readiness(item, now).ready) ??
        this.items.find((item) => this.readiness(item, now).ready);
      if (!next) return;
      this.sending = true;
      const outcome = await this.sendOne(next);
      if (outcome === "stop") return;
    }
  }

  private byId(id: string | null): OutboxItem | undefined {
    return id ? this.items.find((i) => i.id === id) : undefined;
  }

  /** Whether an item can be sent now, and if not, what it is waiting for. */
  private readiness(item: OutboxItem, now: number): { ready: boolean; waitingFor: string | null } {
    if (item.status !== "saved_on_phone" || item.failure === "refused") {
      return { ready: false, waitingFor: null };
    }
    if (this.copies[item.electionId]?.sample) return { ready: false, waitingFor: MESSAGES.sample };
    if (item.sentBody === null) {
      const waiting = this.dependencyWait(item, now);
      if (waiting) return { ready: false, waitingFor: waiting };
    }
    if (item.nextAttemptAt > now) return { ready: false, waitingFor: MESSAGES.retrySoon };
    return { ready: true, waitingFor: null };
  }

  private dependencyWait(item: OutboxItem, now: number): string | null {
    if (item.kind === "result" || item.kind === "correction") {
      if (item.kind === "correction" && !item.resultId) {
        const first = this.byId(item.resultItemId) as ResultItem | undefined;
        if (!first?.server) return MESSAGES.waitResult;
      }
      const photo = this.byId(item.photoItemId) as PhotoItem | undefined;
      if (photo && photo.status !== "received") {
        const waitedLong = now - (item.queuedAt ?? item.createdAt) >= PHOTO_WAIT_MS;
        if (!waitedLong) return MESSAGES.waitPhoto;
        // The figures matter most: send with the photo's id (the server
        // checks again when the photo arrives), or without a photo if the
        // election allows it.
        if (!photo.serverId && !this.election(item.electionId)?.settings.allow_no_photo) return MESSAGES.waitPhoto;
      }
    }
    if (item.kind === "status_tap") {
      const checkIn = this.byId(item.checkInItemId);
      if (checkIn && checkIn.status !== "received") return MESSAGES.waitCheckIn;
    }
    if (item.kind === "incident_photo") {
      const report = this.byId(item.incidentItemId) as IncidentItem | undefined;
      if (!report?.server) return MESSAGES.waitIncident;
    }
    return null;
  }

  private async save(item: OutboxItem): Promise<void> {
    await this.store.putItem(item);
    const i = this.items.findIndex((x) => x.id === item.id);
    if (i >= 0) this.items[i] = item;
    this.publish();
  }

  private async api(method: string, path: string, json?: unknown): Promise<unknown> {
    const res = await this.transport({ method, url: `/api/v1${path}`, json });
    this.heard();
    if (res.status >= 200 && res.status < 300) return res.body;
    throw new HttpError(res.status, res.body);
  }

  /** Any answer from the server means the connection works. */
  private heard(): void {
    this.connectionError = null;
  }

  private async sendOne(original: OutboxItem): Promise<Outcome> {
    let item = { ...original, status: "sending" } as OutboxItem;
    try {
      const known = this.knownElections();
      const forTheDay = item.kind === "incident" || item.kind === "incident_photo";
      if (!forTheDay && item.sentBody === null && known.size > 0 && !known.has(item.electionId)) {
        throw new HttpError(409, { detail: MESSAGES.otherElection });
      }
      await this.save(item);
      switch (item.kind) {
        case "photo":
          item = await this.sendPhoto(item);
          break;
        case "result":
        case "correction":
          item = await this.sendResult(item);
          break;
        case "check_in":
        case "status_tap":
          item = await this.sendSimple(item);
          break;
        case "incident":
          item = await this.sendIncident(item);
          break;
        case "incident_photo":
          item = await this.sendIncidentPhoto(item);
          break;
        case "sheet_warning":
          item = await this.sendSheetWarning(item);
          break;
      }
      await this.save({
        ...item,
        status: "received",
        receivedAt: this.now(),
        error: null,
        failure: null,
      } as OutboxItem);
      return "continue";
    } catch (e) {
      return this.failed(item, e);
    }
  }

  /** Freeze the body on the first attempt; every retry sends it unchanged. */
  private async freeze<T extends OutboxItem>(item: T, build: () => Record<string, unknown>): Promise<T> {
    if (item.sentBody !== null) return item;
    const frozen = { ...item, sentBody: build() };
    await this.save(frozen);
    return frozen;
  }

  private async sendPhoto(start: PhotoItem): Promise<PhotoItem> {
    const base = collationPath(start);
    const item = await this.freeze(start, () => ({
      client_id: start.key,
      election_id: start.electionId,
      ...(start.collation ? { area_code: start.puCode } : { pu_code: start.puCode }),
      sha256: start.photo.sha256,
      size: start.photo.size,
      content_type: start.photo.contentType,
      captured_at: start.photo.capturedAt,
      latitude: start.photo.position?.latitude ?? null,
      longitude: start.photo.position?.longitude ?? null,
      gps_accuracy_m: start.photo.position?.accuracy_m ?? null,
      shrunk: start.photo.shrunk,
      original_size: start.photo.originalSize,
      original_sha256: start.photo.originalSha256,
    }));
    return this.uploadPhoto(item, `${base}/photos`, (id) => `${base}/photos/${id}/uploaded`);
  }

  /** Register -> upload to the server's link -> confirm, saving progress after each step. */
  private async uploadPhoto<T extends PhotoItem | IncidentPhotoItem>(
    start: T,
    registerPath: string,
    confirmPath: (serverId: string) => string,
  ): Promise<T> {
    let item = start;
    while (item.stage !== "done") {
      if (item.stage === "register") {
        const body = (await this.api("POST", registerPath, item.sentBody)) as {
          id: string;
          upload: PhotoItem["upload"];
        };
        item = { ...item, serverId: body.id, upload: body.upload, stage: body.upload ? "upload" : "confirm" };
      } else if (item.stage === "upload") {
        const bytes = await this.store.getFile(item.id, "original");
        if (!bytes) throw new HttpError(410, { detail: MESSAGES.photoMissing });
        const target = item.upload!;
        const res = await this.transport({
          method: target.method,
          url: target.url,
          headers: target.headers,
          body: bytes,
        });
        if (res.status >= 200 && res.status < 300) {
          item = { ...item, stage: "confirm", uploadRefusals: 0 };
        } else if (res.status >= 500 || res.status === 408 || res.status === 429) {
          throw new HttpError(res.status, res.body);
        } else if (item.uploadRefusals < 1) {
          // Most likely the link expired: ask for a fresh one (same photo, same key).
          item = { ...item, stage: "register", upload: null, uploadRefusals: item.uploadRefusals + 1 };
        } else {
          throw new HttpError(res.status, res.body);
        }
      } else {
        try {
          await this.api("POST", confirmPath(item.serverId!));
          item = { ...item, stage: "done" };
        } catch (e) {
          // 409: the server does not have the file yet; upload it again once.
          if (!(e instanceof HttpError && e.status === 409) || item.uploadRefusals >= 1) throw e;
          item = { ...item, stage: "register", upload: null, uploadRefusals: item.uploadRefusals + 1 };
        }
      }
      await this.save(item);
    }
    return item;
  }

  private async sendSheetWarning(start: SheetWarningItem): Promise<SheetWarningItem> {
    const item = await this.freeze(start, () => ({
      id: start.warningId,
      photo_id: start.photoServerId,
      election_id: start.electionId,
      shown_at: start.shownAt,
      message: start.message,
      outcome: start.outcome,
      outcome_at: start.outcomeAt,
    }));
    await this.api("POST", "/me/sheet-warnings", item.sentBody);
    return item;
  }

  private async sendResult(start: ResultItem | CorrectionItem): Promise<ResultItem | CorrectionItem> {
    let item = start;
    if (item.sentBody === null) {
      const photo = this.byId(item.photoItemId) as PhotoItem | undefined;
      const resultId =
        item.kind === "correction"
          ? item.resultId ?? (this.byId(item.resultItemId) as ResultItem | undefined)?.server?.resultId ?? null
          : null;
      const body: Record<string, unknown> = {
        idempotency_key: item.key,
        election_id: item.electionId,
        fields: item.figures.fields,
        parties: item.figures.parties,
        sn: item.sn,
        photo_id: photo?.serverId ?? null,
        submitted_at: new Date(item.queuedAt ?? item.createdAt).toISOString(),
      };
      // Only when the agent sent it despite a warning (older bodies stay as they were).
      if (item.sheetWarningId) body.sheet_warning_id = item.sheetWarningId;
      if (item.kind === "result") body[item.collation ? "area_code" : "pu_code"] = item.puCode;
      else body.reason = item.reason;
      item = { ...item, sentBody: body, ...(item.kind === "correction" ? { resultId } : {}) } as typeof item;
      await this.save(item);
    }
    const base = collationPath(item);
    const path = item.kind === "result" ? `${base}/results` : `${base}/results/${(item as CorrectionItem).resultId}/corrections`;
    const out = (await this.api("POST", path, item.sentBody)) as {
      result_id: string;
      version: { id: string; version_number: number; status: string; status_label: string };
    };
    return {
      ...item,
      server: {
        resultId: out.result_id,
        versionId: out.version.id,
        versionNumber: out.version.version_number,
        status: out.version.status,
        statusLabel: out.version.status_label,
      },
    };
  }

  private async sendIncident(start: IncidentItem): Promise<IncidentItem> {
    const i = start.incident;
    const item = await this.freeze(start, () => ({
      idempotency_key: start.key,
      kind: i.kind,
      category: i.category,
      severity: i.kind === "report" ? i.severity : null,
      description: i.description,
      place_code: start.puCode || null,
      reported_at: i.reportedAt,
      latitude: i.position?.latitude ?? null,
      longitude: i.position?.longitude ?? null,
      gps_accuracy_m: i.position?.accuracy_m ?? null,
      photos: i.photos,
    }));
    const out = (await this.api("POST", "/me/incidents", item.sentBody)) as {
      id: string;
      ref: string;
      status: string;
      status_label: string;
    };
    return { ...item, server: { id: out.id, ref: out.ref, status: out.status, statusLabel: out.status_label } };
  }

  private async sendIncidentPhoto(start: IncidentPhotoItem): Promise<IncidentPhotoItem> {
    const report = this.byId(start.incidentItemId) as IncidentItem | undefined;
    const incidentId = report?.server?.id;
    if (!incidentId) throw new HttpError(409, { detail: MESSAGES.waitIncident });
    const item = await this.freeze(start, () => ({
      client_id: start.key,
      sha256: start.photo.sha256,
      size: start.photo.size,
      content_type: start.photo.contentType,
      captured_at: start.photo.capturedAt,
      latitude: start.photo.position?.latitude ?? null,
      longitude: start.photo.position?.longitude ?? null,
      gps_accuracy_m: start.photo.position?.accuracy_m ?? null,
      shrunk: start.photo.shrunk,
      original_size: start.photo.originalSize,
      original_sha256: start.photo.originalSha256,
    }));
    return this.uploadPhoto(item, `/me/incidents/${incidentId}/photos`, (id) => `/me/incident-photos/${id}/uploaded`);
  }

  private async sendSimple(start: CheckInItem | StatusTapItem): Promise<CheckInItem | StatusTapItem> {
    if (start.kind === "check_in") {
      const item = await this.freeze(start, () => ({
        idempotency_key: start.key,
        pu_code: start.puCode,
        pressed_at: start.pressedAt,
        latitude: start.position?.latitude ?? null,
        longitude: start.position?.longitude ?? null,
        gps_accuracy_m: start.position?.accuracy_m ?? null,
      }));
      const out = (await this.api("POST", "/me/check-in", item.sentBody)) as { id: string };
      return { ...item, serverId: out.id };
    }
    const item = await this.freeze(start, () => ({
      idempotency_key: start.key,
      pu_code: start.puCode,
      kind: start.tap,
      pressed_at: start.pressedAt,
    }));
    const out = (await this.api("POST", "/me/status-updates", item.sentBody)) as { id: string };
    return { ...item, serverId: out.id };
  }

  private async failed(sent: OutboxItem, e: unknown): Promise<Outcome> {
    // The latest saved copy: keeps the photo's progress and the frozen body.
    const item = this.byId(sent.id) ?? sent;
    const now = this.now();
    const back = { ...item, status: "saved_on_phone" } as OutboxItem;
    if (e instanceof NetworkError) {
      this.connectionError = MESSAGES.offline;
      const attempts = item.attempts + 1;
      await this.save({ ...back, attempts, failure: "network", error: MESSAGES.offline,
                        nextAttemptAt: now + retryDelay(attempts, this.random) } as OutboxItem);
      return "stop"; // nothing else will get through either
    }
    if (e instanceof HttpError && e.status === 401) {
      this.signedOut = true;
      await this.save({ ...back, error: MESSAGES.signedOut } as OutboxItem);
      return "stop";
    }
    if (isClockAhead(e)) {
      // The phone's clock is fast. Never stuck: tried again every few minutes
      // (the real time may catch up, or the agent sets the clock), then it
      // waits for the agent ("Try again", or a retaken photo replaces it).
      const attempts = item.attempts + 1;
      const tap = item.kind === "check_in" || item.kind === "status_tap";
      const again = {
        ...back,
        attempts,
        failure: attempts >= CLOCK_RETRIES ? "refused" : "clock_ahead",
        error: tap ? MESSAGES.clockAheadTap : MESSAGES.clockAhead,
        nextAttemptAt: now + CLOCK_RETRY_MS,
      } as OutboxItem;
      if (tap) {
        // A press has no photo to keep: send it again at the phone's time then.
        (again as CheckInItem | StatusTapItem).pressedAt = new Date(now + CLOCK_RETRY_MS).toISOString();
        again.sentBody = null;
      }
      await this.save(again);
      return "continue";
    }
    if (e instanceof HttpError && e.status < 500 && e.status !== 408 && e.status !== 429) {
      // Refused: the same request would be refused again. Keep it with the reason.
      await this.save({ ...back, attempts: item.attempts + 1, failure: "refused", error: e.message } as OutboxItem);
      return "continue";
    }
    const attempts = item.attempts + 1;
    await this.save({
      ...back,
      attempts,
      failure: "server",
      error: e instanceof HttpError ? MESSAGES.serverBusy : MESSAGES.phoneProblem,
      nextAttemptAt: now + retryDelay(attempts, this.random),
    } as OutboxItem);
    return "continue";
  }

  // --- Timers and the snapshot --------------------------------------------------------

  private cancelTimer(): void {
    if (this.timer !== null) {
      this.timers.clear(this.timer);
      this.timer = null;
    }
  }

  /** Wake up for the next retry or the end of a photo wait. */
  private schedule(at?: number): void {
    this.cancelTimer();
    if (!this.online || this.signedOut) return;
    const now = this.now();
    let wake = at ?? Infinity;
    if (at === undefined) {
      for (const item of this.items) {
        if (item.status !== "saved_on_phone" || item.failure === "refused") continue;
        if (item.nextAttemptAt > now) wake = Math.min(wake, item.nextAttemptAt);
        if ((item.kind === "result" || item.kind === "correction") && item.sentBody === null) {
          const deadline = (item.queuedAt ?? item.createdAt) + PHOTO_WAIT_MS;
          if (deadline > now) wake = Math.min(wake, deadline);
        }
      }
    }
    if (wake === Infinity) return;
    this.timer = this.timers.set(() => {
      this.timer = null;
      void this.kick();
    }, Math.max(0, wake - now));
  }

  private async refresh(): Promise<void> {
    this.items = await this.store.listItems();
    this.publish();
  }

  private publish(): void {
    const now = this.now();
    // Sheet warnings are the room's bookkeeping: sent, never listed to the agent.
    const views: ItemView[] = this.items.filter((item) => item.kind !== "sheet_warning").map((item) => ({
      id: item.id,
      seq: item.seq,
      kind: item.kind,
      electionId: item.electionId,
      puCode: item.puCode,
      status: item.status,
      statusLabel: PHONE_STATUS_LABEL[item.status],
      error: item.error,
      needsRetry: item.status === "saved_on_phone" && item.failure === "refused",
      clockAhead: item.status === "saved_on_phone" &&
        (item.failure === "clock_ahead" || (item.failure === "refused" && (item.error === MESSAGES.clockAhead || item.error === MESSAGES.clockAheadTap))),
      waitingFor: this.readiness(item, now).waitingFor,
      createdAt: item.createdAt,
      receivedAt: item.receivedAt,
      server: item.kind === "result" || item.kind === "correction" ? item.server : null,
      photoItemId: item.kind === "result" || item.kind === "correction" ? item.photoItemId : null,
      tap: item.kind === "status_tap" ? item.tap : null,
      incident:
        item.kind === "incident"
          ? {
              kind: item.incident.kind,
              category: item.incident.category,
              severity: item.incident.severity,
              photos: item.incident.photos,
              ref: item.server?.ref ?? null,
              statusLabel: item.server?.statusLabel ?? null,
            }
          : null,
      incidentItemId: item.kind === "incident_photo" ? item.incidentItemId : null,
    }));
    const waiting = views.filter((v) => v.status === "saved_on_phone" || v.status === "sending");
    const lastItemError = [...waiting].reverse().find((v) => v.error)?.error ?? null;
    this.snapshot = {
      items: views,
      waiting: waiting.length,
      lastError: this.signedOut ? MESSAGES.signedOut : this.connectionError ?? lastItemError,
      online: this.online,
      signedOut: this.signedOut,
      persisted: this.persisted,
      sending: this.sending,
    };
    for (const listener of this.listeners) listener();
  }
}
