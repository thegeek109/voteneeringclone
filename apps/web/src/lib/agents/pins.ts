/**
 * Agent PINs: what the screens say about them. The API makes every PIN and
 * shows it once; nothing here stores one.
 * No "@/" imports: the Node test runner loads this file directly.
 */

export const PIN_LENGTH = 6;

/** The line printed on every PIN slip. */
export const SLIP_NOTE = "Keep this private. Only the situation room can change your PIN.";

/** Shown under the agent sign-in form. */
export const FORGOT_PIN = "Forgot your PIN? Call the situation room.";

/** Keep digits only, at most six (pasted "482 613" → "482613"). */
export function cleanPin(raw: string): string {
  return raw.replace(/\D/g, "").slice(0, PIN_LENGTH);
}

/** Why this PIN can't be sent yet, or null. */
export function pinProblem(pin: string): string | null {
  return /^\d{6}$/.test(pin) ? null : "Enter your 6-digit PIN.";
}

/** "482613" → "482 613": easier to read out over the phone. */
export function spacedPin(pin: string): string {
  return pin.length === PIN_LENGTH ? `${pin.slice(0, 3)} ${pin.slice(3)}` : pin;
}

export type PinStatusKey = "locked" | "has_pin" | "no_pin";

export interface PinStatus {
  key: PinStatusKey;
  label: string;
  tone: "ok" | "warning" | "danger";
}

/** Every status has a text label; colour only repeats it. */
export function pinStatus(agent: { has_pin: boolean; locked: boolean }): PinStatus {
  if (agent.locked) return { key: "locked", label: "Locked", tone: "danger" };
  if (agent.has_pin) return { key: "has_pin", label: "Has PIN", tone: "ok" };
  return { key: "no_pin", label: "No PIN", tone: "warning" };
}

/** What the bulk request covers, for the confirm text and the slips' title. */
export function slipScopeLabel(lgaName: string, wardName: string | null): string {
  return wardName ? `${wardName} ward, ${lgaName}` : `all of ${lgaName} LGA`;
}

export type Deliver = "show" | "sms";

export interface BulkPinRequest {
  /** Shown while it runs: "Ward 3 of 12: Garkawa Central". */
  label: string;
  body: {
    ward_id?: string;
    lga_id?: string;
    /** With an LGA: only its LGA coalition agent. */
    lga_agents_only?: boolean;
    /** The election day chosen on the screen (TEST days included). */
    day_id?: string;
    only_without_pin: boolean;
    deliver?: Deliver;
    /** "sms": one batch for all the calls, followed together. */
    batch_id?: string;
  };
}

/**
 * The POST /agents/pins calls for one LGA or one ward, on the day chosen on
 * the screen. A whole LGA goes ward by ward (each ward's polling-unit agents
 * and its ward coalition agent), then one call for the LGA's own coalition
 * agent: every PIN is hashed slowly on purpose, and Railway's edge drops a
 * request that sends nothing for about 60 seconds, so each call stays small.
 */
export function bulkPinRequests(
  lgaId: string,
  ward: { id: string; name: string } | null,
  wards: Array<{ id: string; name: string }>,
  onlyWithoutPin: boolean,
  opts: { dayId?: string | null; deliver?: Deliver; batchId?: string } = {},
): BulkPinRequest[] {
  const extra: Partial<BulkPinRequest["body"]> = {};
  if (opts.dayId) extra.day_id = opts.dayId;
  if (opts.deliver === "sms") {
    extra.deliver = "sms";
    if (opts.batchId) extra.batch_id = opts.batchId;
  }
  const base = { only_without_pin: onlyWithoutPin, ...extra };
  if (ward) return [{ label: ward.name, body: { ward_id: ward.id, ...base } }];
  if (wards.length === 0) return [{ label: "the LGA", body: { lga_id: lgaId, ...base } }];
  return [
    ...wards.map((w, i) => ({
      label: `Ward ${i + 1} of ${wards.length}: ${w.name}`,
      body: { ward_id: w.id, ...base },
    })),
    { label: "the LGA coalition agent", body: { lga_id: lgaId, lga_agents_only: true, ...base } },
  ];
}

/** Where the person on a slip serves: their polling unit, or their coalition ward or LGA. */
export function slipArea(s: {
  level?: string;
  pu_code: string | null;
  pu_name: string | null;
  ward_name: string | null;
  lga_name: string | null;
}): { code: string | null; text: string } {
  if (s.level === "ward") return { code: null, text: `Ward agent · ${s.ward_name ?? ""} ward, ${s.lga_name ?? ""}` };
  if (s.level === "lga") return { code: null, text: `LGA agent · ${s.lga_name ?? ""} LGA` };
  if (!s.pu_code) return { code: null, text: "No polling unit" };
  return { code: s.pu_code, text: s.pu_name ?? "" };
}
