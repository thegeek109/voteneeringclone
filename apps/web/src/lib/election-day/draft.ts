/**
 * The confirm screen's typed text <-> the figures saved in an outbox draft.
 * A draft keeps only what has been typed so far (whole numbers); the full
 * set is checked when the agent presses Send.
 *
 * Relative .ts imports: this module also runs under Node's test runner.
 */
import { partyKey } from "../ec8a/checks.ts";
import type { Figures } from "../outbox/types.ts";

/** "" or 1-7 digits -> number; anything else -> null (not entered). */
export function wholeNumber(raw: string | undefined): number | null {
  return raw !== undefined && /^\d{1,7}$/.test(raw.trim()) ? Number(raw.trim()) : null;
}

/** What has been typed so far, as draft figures (only the boxes with a number). */
export function draftFigures(values: Record<string, string>, fieldKeys: string[], partyCodes: string[]): Figures {
  const fields: Record<string, number> = {};
  for (const key of fieldKeys) {
    const n = wholeNumber(values[key]);
    if (n !== null) fields[key] = n;
  }
  const parties: Record<string, number> = {};
  for (const code of partyCodes) {
    const n = wholeNumber(values[partyKey(code)]);
    if (n !== null) parties[code] = n;
  }
  return { fields, parties };
}

/** A saved draft back into the screen's boxes. */
export function valuesFromFigures(figures: Figures): Record<string, string> {
  const values: Record<string, string> = {};
  for (const [key, n] of Object.entries(figures.fields)) values[key] = String(n);
  for (const [code, n] of Object.entries(figures.parties)) values[partyKey(code)] = String(n);
  return values;
}

/** True when nothing has been typed yet (no draft needed). */
export function nothingTyped(values: Record<string, string>, sn: string, reason: string): boolean {
  return !sn.trim() && !reason.trim() && Object.values(values).every((v) => !v.trim());
}
