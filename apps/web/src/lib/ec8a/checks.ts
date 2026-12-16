/**
 * The EC8A checks that need only the agent's own figures, run on the phone
 * while the agent types. A copy of `own_checks` in
 * apps/api/app/services/checks.py; the server runs the full set and is the
 * authority. Both are tested against packages/ec8a-checks/vectors.json, so
 * codes and messages must stay identical: change both together.
 *
 * Checks only report. They never change a figure.
 */

export const FIELD_KEYS = [
  "registered",
  "accredited",
  "issued",
  "unused",
  "spoiled",
  "rejected",
  "valid",
  "used",
] as const;

export type FieldKey = (typeof FIELD_KEYS)[number];

export const OTHERS_CODE = "OTHERS";

/** null means not entered yet; a check waits until all its figures are in. */
export type FieldValues = Record<FieldKey, number | null>;

export type Figures = {
  fields: FieldValues;
  /** Tracked parties in ballot order, then OTHERS. */
  parties: Record<string, number | null>;
};

export type CheckSettings = {
  turnout_high_pct: number;
  turnout_low_pct: number;
  lopsided_pct: number;
};

export const DEFAULT_CHECK_SETTINGS: CheckSettings = {
  turnout_high_pct: 90,
  turnout_low_pct: 10,
  lopsided_pct: 95,
};

export type FindingKind = "check_failed" | "red_flag" | "ocr_difference" | "info";

export type Finding = {
  code: string;
  kind: FindingKind;
  /** Field keys, or "party:<CODE>", to highlight on the confirm screen. */
  fields: string[];
  message: string;
};

export function partyKey(code: string): string {
  return `party:${code}`;
}

/** part/whole as a percentage to one decimal, half rounded up: "93.6", "90". */
export function percent(part: number, whole: number): string {
  const tenths = Math.floor((part * 2000 + whole) / (2 * whole));
  const wholePart = Math.floor(tenths / 10);
  const decimal = tenths % 10;
  return decimal === 0 ? String(wholePart) : `${wholePart}.${decimal}`;
}

function have(...values: (number | null | undefined)[]): boolean {
  return values.every((v) => v !== null && v !== undefined);
}

function arithmetic(figures: Figures): Finding[] {
  const v = figures.fields;
  const found: Finding[] = [];
  const parties = Object.entries(figures.parties);
  const votes = parties.map(([, n]) => n);

  if (parties.length > 0 && have(...votes, v.valid)) {
    const total = (votes as number[]).reduce((a, b) => a + b, 0);
    if (total !== v.valid) {
      found.push({
        code: "C1_PARTY_SUM",
        kind: "check_failed",
        fields: [...parties.map(([code]) => partyKey(code)), "valid"],
        message: `The party figures add up to ${total}, but total valid votes is ${v.valid}.`,
      });
    }
  }
  if (have(v.spoiled, v.rejected, v.valid, v.used)) {
    const total = v.spoiled! + v.rejected! + v.valid!;
    if (total !== v.used) {
      found.push({
        code: "C3_USED_SUM",
        kind: "check_failed",
        fields: ["spoiled", "rejected", "valid", "used"],
        message:
          `Spoiled (${v.spoiled}) + rejected (${v.rejected}) + valid (${v.valid}) ` +
          `= ${total}, but total used ballot papers is ${v.used}.`,
      });
    }
  }
  if (have(v.used, v.unused, v.issued)) {
    const total = v.used! + v.unused!;
    if (total !== v.issued) {
      found.push({
        code: "C4_ISSUED_BALANCE",
        kind: "check_failed",
        fields: ["used", "unused", "issued"],
        message: `Used (${v.used}) + unused (${v.unused}) = ${total}, but ballot papers issued is ${v.issued}.`,
      });
    }
  }
  return found;
}

function overVoting(figures: Figures): Finding[] {
  const v = figures.fields;
  const found: Finding[] = [];
  if (have(v.accredited, v.registered) && v.accredited! > v.registered!) {
    found.push({
      code: "RF9_ACCREDITED_OVER_REGISTER",
      kind: "red_flag",
      fields: ["accredited", "registered"],
      message: `Accredited voters (${v.accredited}) are more than voters on the register (${v.registered}).`,
    });
  }
  if (have(v.used, v.accredited) && v.used! > v.accredited!) {
    found.push({
      code: "RF9_USED_OVER_ACCREDITED",
      kind: "red_flag",
      fields: ["used", "accredited"],
      message: `Total used ballot papers (${v.used}) are more than accredited voters (${v.accredited}).`,
    });
  }
  if (v.accredited !== null) {
    for (const [code, votes] of Object.entries(figures.parties)) {
      if (code !== OTHERS_CODE && votes !== null && votes > v.accredited) {
        found.push({
          code: "RF9_PARTY_OVER_ACCREDITED",
          kind: "red_flag",
          fields: [partyKey(code), "accredited"],
          message: `${code} votes (${votes}) are more than accredited voters (${v.accredited}).`,
        });
      }
    }
  }
  return found;
}

function registerHeldCheck(figures: Figures, registerHeld: number | null): Finding[] {
  const registered = figures.fields.registered;
  if (registerHeld === null || registered === null || registered === registerHeld) return [];
  return [
    {
      code: "C6_REGISTER_HELD",
      kind: "check_failed",
      fields: ["registered"],
      message: `Voters on the register (${registered}) does not match the ${registerHeld} we hold for this polling unit.`,
    },
  ];
}

function implausible(figures: Figures, s: CheckSettings): Finding[] {
  const { registered, accredited, valid } = figures.fields;
  const found: Finding[] = [];
  if (registered && accredited !== null) {
    const turnout = percent(accredited, registered);
    if (accredited * 100 > s.turnout_high_pct * registered) {
      found.push({
        code: "RF10_TURNOUT_HIGH",
        kind: "red_flag",
        fields: ["accredited", "registered"],
        message:
          `Turnout is ${turnout}% (${accredited} accredited of ${registered} on the ` +
          `register), above the ${s.turnout_high_pct}% alert level.`,
      });
    } else if (accredited * 100 < s.turnout_low_pct * registered) {
      found.push({
        code: "RF10_TURNOUT_LOW",
        kind: "red_flag",
        fields: ["accredited", "registered"],
        message:
          `Turnout is ${turnout}% (${accredited} accredited of ${registered} on the ` +
          `register), below the ${s.turnout_low_pct}% alert level.`,
      });
    }
  }
  if (valid) {
    for (const [code, votes] of Object.entries(figures.parties)) {
      if (code !== OTHERS_CODE && votes !== null && votes * 100 > s.lopsided_pct * valid) {
        found.push({
          code: "RF10_LOPSIDED",
          kind: "red_flag",
          fields: [partyKey(code), "valid"],
          message:
            `${code} has ${percent(votes, valid)}% of total valid votes (${votes} of ` +
            `${valid}), above the ${s.lopsided_pct}% alert level.`,
        });
      }
    }
  }
  return found;
}

/** Any finding other than information means the result goes to a reviewer. */
export function needsHuman(findings: Finding[]): boolean {
  return findings.some((f) => f.kind !== "info");
}

export function ownChecks(
  figures: Figures,
  options: { registerHeld?: number | null; settings?: Partial<CheckSettings> } = {},
): Finding[] {
  const settings = { ...DEFAULT_CHECK_SETTINGS, ...options.settings };
  const found = [
    ...arithmetic(figures),
    ...overVoting(figures),
    ...registerHeldCheck(figures, options.registerHeld ?? null),
  ];
  // Implausible turnout or result only when nothing else is flagged (spec item 10).
  if (!needsHuman(found)) found.push(...implausible(figures, settings));
  return found;
}
