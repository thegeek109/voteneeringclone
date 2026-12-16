/**
 * What the phone keeps in its outbox (IndexedDB) until the server has it.
 *
 * Every item gets its id and idempotency key once, when it is created; they
 * never change, so a retry on a bad network can never create a duplicate.
 * The request body is also frozen the first time an item is sent and reused
 * on every retry (the server refuses a reused key with different content).
 *
 * Relative imports with .ts extensions: these modules also run under Node's
 * test runner, which does not know the "@/" alias.
 */
import type { PhoneStatus } from "../domain/status.ts";

export type ItemKind =
  | "photo"
  | "result"
  | "correction"
  | "check_in"
  | "status_tap"
  | "incident"
  | "incident_photo"
  | "sheet_warning";

/** A coalition agent's sheet: ward (EC8B) or local government (EC8C). */
export type CollationLevel = "ward" | "lga";

/** GET /me/election's collation block for a coalition agent: their ward or LGA. */
export interface CollationRef {
  level: CollationLevel;
  form: string;
  form_title: string;
  code: string;
  name: string;
  lga_name: string;
}

export type StatusTapKind = "accreditation_started" | "voting_started";

/** Why the last attempt failed. "refused" waits for the agent to retry. */
/** clock_ahead: the server refused the time as in the future (the phone's
 * clock is fast). Tried again every few minutes for a while; a photo can be
 * retaken, which replaces it. */
export type FailureKind = "network" | "server" | "refused" | "clock_ahead";

export interface Position {
  latitude: number;
  longitude: number;
  accuracy_m: number | null;
}

interface ItemBase {
  /** Local id (UUID), never changes. */
  id: string;
  /** Queue order: items are sent oldest first. */
  seq: number;
  kind: ItemKind;
  /** Idempotency key (UUID) made when the item was created. Never changes. */
  key: string;
  status: PhoneStatus;
  /** The election this was made for (from the phone's election copy). */
  electionId: string;
  /** The polling unit's code; for a coalition agent, their ward or LGA code ("31-12-02" / "31-12"). */
  puCode: string;
  /**
   * Coalition agents only: the collation sheet's level. The item then goes to
   * the collation endpoints (/me/collation/...) with an area_code. Absent for
   * polling-unit agents (EC8A), whose items are unchanged.
   */
  collation?: CollationLevel;
  /** Phone clock (ms) when the item was created. */
  createdAt: number;
  /** Phone clock (ms) when it was saved for sending (left Draft). */
  queuedAt: number | null;
  attempts: number;
  /** Phone clock (ms) of the next attempt. */
  nextAttemptAt: number;
  /** The last problem in plain words; null once received. */
  error: string | null;
  failure: FailureKind | null;
  receivedAt: number | null;
  /** The request body as first sent; reused unchanged on every retry. */
  sentBody: Record<string, unknown> | null;
}

export type PhotoStage = "register" | "upload" | "confirm" | "done";

export interface UploadTarget {
  url: string;
  method: string;
  headers: Record<string, string>;
  expires_at: string;
}

export interface PhotoItem extends ItemBase {
  kind: "photo";
  photo: {
    sha256: string;
    size: number;
    contentType: string;
    /** When the camera wrote the file (phone clock), ISO. */
    capturedAt: string;
    position: Position | null;
    /** Over photo_max_bytes, so shrunk on the phone (the only exception). */
    shrunk: boolean;
    originalSize: number | null;
    originalSha256: string | null;
  };
  stage: PhotoStage;
  /** The server's photo id, once registered. */
  serverId: string | null;
  upload: UploadTarget | null;
  /** Upload refusals in a row (an expired link is fetched again once). */
  uploadRefusals: number;
}

export interface Figures {
  fields: Record<string, number>;
  parties: Record<string, number>;
}

export interface ServerResult {
  resultId: string;
  versionId: string;
  versionNumber: number;
  status: string;
  statusLabel: string;
}

export interface ResultItem extends ItemBase {
  kind: "result";
  figures: Figures;
  sn: string | null;
  /** The photo item this result belongs to (sent first). */
  photoItemId: string | null;
  /** The "wrong sheet?" warning the agent sent this despite (spec 8.23): it arrives Flagged. */
  sheetWarningId?: string | null;
  server: ServerResult | null;
}

export interface CorrectionItem extends ItemBase {
  kind: "correction";
  figures: Figures;
  sn: string | null;
  reason: string;
  photoItemId: string | null;
  sheetWarningId?: string | null;
  /** The server's result id, or the queued result item it corrects. */
  resultId: string | null;
  resultItemId: string | null;
  server: ServerResult | null;
}

export interface CheckInItem extends ItemBase {
  kind: "check_in";
  /** Phone clock when "I have arrived" was pressed, ISO. */
  pressedAt: string;
  position: Position | null;
  serverId: string | null;
}

export interface StatusTapItem extends ItemBase {
  kind: "status_tap";
  tap: StatusTapKind;
  pressedAt: string;
  /** The queued check-in this must follow, if there is one. */
  checkInItemId: string | null;
  serverId: string | null;
}

/** An incident report, or "I am in danger" (spec 7 and 8.3). */
export type IncidentKind = "report" | "danger";

export interface ServerIncident {
  id: string;
  ref: string;
  status: string;
  statusLabel: string;
}

/**
 * An incident report or a danger alert. It belongs to the agent's day, not
 * to one election: electionId is the form set-up the phone had (only used to
 * keep a sample day's report on the phone), puCode the polling unit or area
 * the phone showed ("" if none: the server uses the one the agent holds).
 */
export interface IncidentItem extends ItemBase {
  kind: "incident";
  incident: {
    kind: IncidentKind;
    category: string | null;
    severity: string | null;
    description: string | null;
    /** Phone clock when Send (or the danger button) was pressed, ISO. */
    reportedAt: string;
    position: Position | null;
    /** How many photos follow (incident_photo items). */
    photos: number;
  };
  server: ServerIncident | null;
}

/** One photo sent with an incident report, after the report itself. */
export interface IncidentPhotoItem extends ItemBase {
  kind: "incident_photo";
  incidentItemId: string;
  photo: PhotoItem["photo"];
  stage: PhotoStage;
  serverId: string | null;
  upload: UploadTarget | null;
  uploadRefusals: number;
}

/** What the agent did about a "wrong sheet?" warning (spec 8.23). */
export type SheetWarningOutcome = "retook" | "sent_anyway" | "left";

/**
 * A "wrong sheet?" warning shown before Send, or the agent's answer to it.
 * Each carries everything (the server keeps one row per warningId), so they
 * may arrive in any order. Bookkeeping for the room: not listed to the agent.
 */
export interface SheetWarningItem extends ItemBase {
  kind: "sheet_warning";
  warningId: string;
  /** The server's id of the photo the warning was about. */
  photoServerId: string;
  shownAt: string;
  message: string;
  outcome: SheetWarningOutcome | null;
  outcomeAt: string | null;
}

export type OutboxItem =
  | PhotoItem
  | ResultItem
  | CorrectionItem
  | CheckInItem
  | StatusTapItem
  | IncidentItem
  | IncidentPhotoItem
  | SheetWarningItem;

/**
 * The phone's copy of GET /me/election (only what the outbox uses). On an
 * election day with several forms there is one copy per election
 * (GET /me/election?election=<id>).
 */
export interface ElectionCopy {
  id: string;
  name: string;
  /**
   * Phone-only: a built-in sample set-up, used while the election-day service
   * is not switched on. Anything saved for it stays on the phone, never sent.
   */
  sample?: boolean;
  settings: {
    photo_max_bytes: number;
    photo_max_long_edge_px: number;
    allow_no_photo: boolean;
    [key: string]: unknown;
  };
  photo_content_types: string[];
  fields: { number: number; key: string; label: string }[];
  result_parties: { code: string; name: string }[];
  polling_unit: { code: string } | null;
  /** Coalition agents: their ward or LGA (fields is then just total valid votes). */
  collation?: CollationRef | null;
}
