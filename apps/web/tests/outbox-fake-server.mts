/**
 * A fake situation-room API for the outbox tests. It keeps the same promises
 * as the real one (apps/api): the same idempotency key with the same body
 * returns what is already stored (200); the same key with a different body is
 * refused (409); a polling unit has one result and one check-in.
 *
 * Faults can be planned per request: no connection, a server error, a refusal,
 * or "lost": the server does the work but the answer never reaches the phone.
 */
import { createHash } from "node:crypto";
import {
  NetworkError,
  type HttpRequest,
  type HttpResponse,
  type Transport,
} from "../src/lib/outbox/transport.ts";
import type { ElectionCopy } from "../src/lib/outbox/types.ts";

export const PU = "031-12-02-006";

export const ELECTION: ElectionCopy = {
  id: "election-1",
  name: "TEST Plateau Governorship 2027",
  settings: { photo_max_bytes: 4_000, photo_max_long_edge_px: 4000, allow_no_photo: false },
  photo_content_types: ["image/jpeg"],
  fields: ["registered", "accredited", "issued", "unused", "spoiled", "rejected", "valid", "used"].map(
    (key, i) => ({ number: i + 1, key, label: key }),
  ),
  result_parties: ["ADC", "APC", "LP", "NDC", "PDP", "OTHERS"].map((code) => ({ code, name: code })),
  polling_unit: { code: PU },
};

export const WARD = "31-12-02";

/** A ward coalition agent's set-up: the ward collation sheet (EC8B), total valid votes + the party rows. */
export const COLLATION_ELECTION: ElectionCopy = {
  ...ELECTION,
  fields: [{ number: 1, key: "valid", label: "Total valid votes" }],
  polling_unit: null,
  collation: { level: "ward", form: "EC8B", form_title: "Ward collation sheet", code: WARD, name: "GARKAWA CENTRAL",
               lga_name: "MIKANG" },
};

export type Fault =
  | { kind: "network" }
  | { kind: "lost" }
  | { kind: "status"; status: number; detail?: string };

interface Planned {
  match: (req: HttpRequest) => boolean;
  fault: Fault;
  times: number;
}

const sha = (data: ArrayBuffer | string) =>
  createHash("sha256").update(typeof data === "string" ? data : Buffer.from(data)).digest("hex");
const same = (a: unknown, b: unknown) => JSON.stringify(a) === JSON.stringify(b);

export class FakeServer {
  down = false;
  signedOut = false;
  election: ElectionCopy = structuredClone(ELECTION);
  /** Set-ups served by GET /me/election?election=<id> (several forms on one day). */
  elections: Record<string, ElectionCopy> = { [ELECTION.id]: structuredClone(ELECTION) };
  /** Every request that reached the server, in order. */
  log: { method: string; url: string; json?: unknown }[] = [];
  photos = new Map<string, { id: string; body: Record<string, unknown>; stored: boolean }>();
  stored = new Map<string, ArrayBuffer>();
  results = new Map<string, { resultId: string; versionId: string; body: unknown; number: number }>();
  resultByPu = new Map<string, string>();
  checkIns = new Map<string, { id: string; body: unknown }>();
  checkInByPu = new Map<string, string>();
  taps = new Map<string, { id: string; body: unknown; kind: string }>();
  incidents = new Map<string, { id: string; body: Record<string, unknown>; ref: string }>();
  incidentPhotos = new Map<string, { id: string; incidentId: string; body: Record<string, unknown> }>();
  /** Sheet warnings by id: what was shown, and the first outcome (spec 8.23). */
  sheetWarnings = new Map<string, { body: Record<string, unknown>; outcome: string | null }>();
  /** What GET /me/photos/{id}/ocr answers, by the server's photo id. */
  ocr = new Map<string, { state: string; sheet: unknown }>();
  private plans: Planned[] = [];
  private nextId = 1;

  fail(match: (req: HttpRequest) => boolean, fault: Fault, times = 1): void {
    this.plans.push({ match, fault, times });
  }

  transport: Transport = async (req) => {
    if (this.down) throw new NetworkError();
    const plan = this.plans.find((p) => p.times > 0 && p.match(req));
    if (plan) plan.times -= 1;
    if (plan?.fault.kind === "network") throw new NetworkError();
    if (plan?.fault.kind === "status") {
      return { status: plan.fault.status, body: { detail: plan.fault.detail ?? "Refused." } };
    }
    this.log.push({ method: req.method, url: req.url, json: req.json });
    const response = this.handle(req);
    if (plan?.fault.kind === "lost") throw new NetworkError();
    return response;
  };

  /** Requests that reached the server for this path (method + start of url). */
  calls(method: string, prefix: string): number {
    return this.log.filter((r) => r.method === method && r.url.startsWith(prefix)).length;
  }

  private id(kind: string): string {
    return `${kind}-${this.nextId++}`;
  }

  private handle(req: HttpRequest): HttpResponse {
    if (req.method === "PUT" && req.url.startsWith("/upload/")) return this.upload(req);
    if (this.signedOut) return { status: 401, body: { detail: "Please sign in." } };
    const body = (req.json ?? {}) as Record<string, unknown>;
    // The collation sheets keep the same promises at /me/collation/... (area_code for pu_code).
    const path = req.url.replace(/^\/api\/v1/, "").replace(/^\/me\/collation\//, "/me/");
    if (req.method === "GET" && path === "/me/election") return { status: 200, body: this.election };
    const one = path.match(/^\/me\/election\?election=(.+)$/);
    if (req.method === "GET" && one) {
      const found = this.elections[decodeURIComponent(one[1])];
      return found ? { status: 200, body: found } : { status: 404, body: { detail: "No such election today." } };
    }
    if (req.method === "POST" && path === "/me/photos") return this.register(body);
    const confirm = path.match(/^\/me\/photos\/([^/]+)\/uploaded$/);
    if (req.method === "POST" && confirm) return this.confirm(confirm[1]);
    const ocr = path.match(/^\/me\/photos\/([^/]+)\/ocr$/);
    if (req.method === "GET" && ocr) {
      const got = this.ocr.get(ocr[1]) ?? { state: "reading", sheet: null };
      return { status: 200, body: { photo_id: ocr[1], ...got } };
    }
    if (req.method === "POST" && path === "/me/sheet-warnings") return this.sheetWarning(body);
    if (req.method === "POST" && path === "/me/results") return this.submit(body, null);
    const correction = path.match(/^\/me\/results\/([^/]+)\/corrections$/);
    if (req.method === "POST" && correction) return this.submit(body, correction[1]);
    if (req.method === "POST" && path === "/me/check-in") return this.checkIn(body);
    if (req.method === "POST" && path === "/me/status-updates") return this.tap(body);
    if (req.method === "POST" && path === "/me/incidents") return this.incident(body);
    const incidentPhoto = path.match(/^\/me\/incidents\/([^/]+)\/photos$/);
    if (req.method === "POST" && incidentPhoto) return this.incidentPhoto(incidentPhoto[1], body);
    const incidentConfirm = path.match(/^\/me\/incident-photos\/([^/]+)\/uploaded$/);
    if (req.method === "POST" && incidentConfirm) return this.confirm(incidentConfirm[1]);
    return { status: 404, body: { detail: "Not Found" } };
  }

  private sheetWarning(body: Record<string, unknown>): HttpResponse {
    const id = String(body.id);
    const had = this.sheetWarnings.get(id);
    const outcome = had?.outcome ?? ((body.outcome as string | null) ?? null);
    this.sheetWarnings.set(id, { body: had?.body ?? body, outcome });
    return { status: had ? 200 : 201, body: { id, outcome } };
  }

  private register(body: Record<string, unknown>): HttpResponse {
    const key = String(body.client_id);
    const existing = this.photos.get(key);
    if (existing && !same(existing.body, body)) {
      return { status: 409, body: { detail: "This photo was already registered with different details." } };
    }
    const photo = existing ?? { id: this.id("photo"), body, stored: false };
    this.photos.set(key, photo);
    return {
      status: existing ? 200 : 201,
      body: {
        id: photo.id,
        status: photo.stored ? "stored" : "awaiting_upload",
        upload: photo.stored
          ? null
          : { url: `/upload/${photo.id}?token=${this.nextId++}`, method: "PUT",
              headers: { "Content-Type": "image/jpeg" }, expires_at: "2099-01-01T00:00:00Z" },
      },
    };
  }

  private photoById(id: string) {
    return [...this.photos.values()].find((p) => p.id === id);
  }

  private upload(req: HttpRequest): HttpResponse {
    const id = req.url.slice("/upload/".length).split("?")[0];
    const photo = this.photoById(id);
    const data = req.body!;
    if (!photo) return { status: 403, body: "unknown link" };
    if (data.byteLength !== photo.body.size || sha(data) !== photo.body.sha256) {
      return { status: 400, body: { detail: "The upload does not match the photo's SHA-256." } };
    }
    const already = this.stored.get(id);
    if (already && sha(already) !== sha(data)) return { status: 409, body: { detail: "Different file." } };
    this.stored.set(id, data);
    return { status: 200, body: null };
  }

  private confirm(id: string): HttpResponse {
    const photo = this.photoById(id);
    if (!photo) return { status: 404, body: { detail: "Photo not found." } };
    if (!this.stored.has(id)) return { status: 409, body: { detail: "The photo has not arrived yet. Send it again." } };
    photo.stored = true;
    return { status: 200, body: { id, status: "stored" } };
  }

  private submit(body: Record<string, unknown>, resultId: string | null): HttpResponse {
    const key = String(body.idempotency_key);
    const existing = this.results.get(key);
    if (existing) {
      if (!same(existing.body, body)) {
        return { status: 409, body: { detail: "This submission key was already used for a different result." } };
      }
      return { status: 200, body: this.submitted(existing) };
    }
    let number = 1;
    if (resultId === null) {
      // One result per polling unit per election (form).
      const slot = `${String(body.election_id ?? "")}|${String(body.pu_code ?? `area:${body.area_code}`)}`;
      if (this.resultByPu.has(slot)) {
        return { status: 409, body: { detail: "This polling unit already has a result. To change it, send a correction." } };
      }
      resultId = this.id("result");
      this.resultByPu.set(slot, resultId);
    } else {
      number = 1 + [...this.results.values()].filter((r) => r.resultId === resultId).length;
    }
    const version = { resultId, versionId: this.id("version"), body, number };
    this.results.set(key, version);
    return { status: 201, body: this.submitted(version) };
  }

  private submitted(v: { resultId: string; versionId: string; number: number; body: unknown }) {
    const flagged = (v.body as { photo_id: unknown }).photo_id === null;
    return {
      result_id: v.resultId,
      version: { id: v.versionId, version_number: v.number,
                 status: flagged ? "flagged" : "awaiting_check",
                 status_label: flagged ? "Flagged" : "Awaiting check" },
    };
  }

  private checkIn(body: Record<string, unknown>): HttpResponse {
    const key = String(body.idempotency_key);
    const existing = this.checkIns.get(key);
    if (existing) {
      return same(existing.body, body)
        ? { status: 200, body: { id: existing.id } }
        : { status: 409, body: { detail: "This key was already used for something else." } };
    }
    const first = this.checkInByPu.get(String(body.pu_code));
    if (first) return { status: 200, body: { id: first } };
    const id = this.id("checkin");
    this.checkIns.set(key, { id, body });
    this.checkInByPu.set(String(body.pu_code), id);
    return { status: 201, body: { id } };
  }

  private incident(body: Record<string, unknown>): HttpResponse {
    const key = String(body.idempotency_key);
    const existing = this.incidents.get(key);
    if (existing && !same(existing.body, body)) {
      return { status: 409, body: { detail: "This key was already used for a different report." } };
    }
    const found = existing ?? { id: this.id("incident"), body, ref: `INC-${String(this.incidents.size + 1).padStart(4, "0")}` };
    this.incidents.set(key, found);
    return { status: existing ? 200 : 201,
             body: { id: found.id, ref: found.ref, status: "open", status_label: "Sent" } };
  }

  private incidentPhoto(incidentId: string, body: Record<string, unknown>): HttpResponse {
    if (![...this.incidents.values()].some((i) => i.id === incidentId)) {
      return { status: 404, body: { detail: "Report not found." } };
    }
    const answer = this.register(body);
    const photo = this.photos.get(String(body.client_id))!;
    this.incidentPhotos.set(photo.id, { id: photo.id, incidentId, body });
    return answer;
  }

  private tap(body: Record<string, unknown>): HttpResponse {
    if (!this.checkInByPu.has(String(body.pu_code))) {
      return { status: 409, body: { detail: 'Press "I have arrived" first, then this.' } };
    }
    const key = String(body.idempotency_key);
    const existing = this.taps.get(key);
    if (existing) return { status: 200, body: { id: existing.id } };
    const first = [...this.taps.values()].find((t) => t.kind === body.kind);
    if (first) return { status: 200, body: { id: first.id } };
    const id = this.id("tap");
    this.taps.set(key, { id, body, kind: String(body.kind) });
    return { status: 201, body: { id } };
  }
}
