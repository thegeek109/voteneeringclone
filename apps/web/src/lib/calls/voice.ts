/**
 * Voice and typed calling from the situation room (spec 8.22; pure helpers,
 * no React). The browser's speech recognition turns the words into text
 * (Chrome and Edge send the voice to their speech service); the server
 * (GET /agents/voice-find) reads the command and ranks the agents loosely,
 * so a misheard "Gang" still finds Gyang.
 */

/** Seconds of "Calling…" before the number is dialled (Cancel stops it). */
export const CALL_COUNTDOWN_S = 3;

export const VOICE_PRIVACY =
  "Your browser sends what you say to its speech service to turn it into text. Nothing is recorded here.";

/** Nigerian English first; if the browser refuses it, British English, then its own default (""). */
export const RECOGNITION_LANGS = ["en-NG", "en-GB", ""] as const;
/** The browser's best guesses for what was said, all sent to the server. */
export const MAX_ALTERNATIVES = 5;
/** Typing in the box searches this long after the last key. */
export const TYPE_DEBOUNCE_MS = 250;

/** The next language to try after `lang` was refused; null when none is left. */
export function nextLang(lang: string): string | null {
  const i = RECOGNITION_LANGS.indexOf(lang as (typeof RECOGNITION_LANGS)[number]);
  return i >= 0 && i < RECOGNITION_LANGS.length - 1 ? RECOGNITION_LANGS[i + 1] : null;
}

type Results = ArrayLike<ArrayLike<{ transcript: string }>>;

/**
 * The browser's results as up to 5 alternatives, best first: the i-th guess
 * of each spoken piece joined (a held space bar may give several pieces),
 * tidied, repeats dropped (any letter case).
 */
export function mergeAlternatives(results: Results, max = MAX_ALTERNATIVES): string[] {
  const pieces = Array.from({ length: results.length }, (_, i) => results[i]).filter((r) => r && r.length > 0);
  if (!pieces.length) return [];
  const most = Math.max(...pieces.map((r) => r.length));
  const out: string[] = [];
  const seen = new Set<string>();
  for (let i = 0; i < most && out.length < max; i++) {
    const text = pieces.map((r) => (r[i] ?? r[0]).transcript).join(" ").replace(/\s+/g, " ").trim();
    const key = text.toLowerCase();
    if (!text || seen.has(key)) continue;
    seen.add(key);
    out.push(text);
  }
  return out;
}

/** What was heard, without "call" in front: "Call Gang." -> "Gang". */
export function heardText(said: string): string {
  return said
    .replace(/[.,!?]+$/g, "")
    .replace(/^\s*(please\s+)?(call|ring|phone|dial)(\s+the)?\b\s*/i, "")
    .replace(/\s+/g, " ")
    .trim();
}

export interface VoiceFindOptions {
  election?: string | null;
  /** The area on screen, level:id (polling_unit, ward or lga). */
  near?: string | null;
}

export function voiceFindPath(alternatives: string[], opts: VoiceFindOptions = {}): string {
  const q = new URLSearchParams();
  for (const a of alternatives.slice(0, MAX_ALTERNATIVES)) q.append("q", a);
  if (opts.election) q.set("election", opts.election);
  if (opts.near) q.set("near", opts.near);
  return `/agents/voice-find?${q.toString()}`;
}

/** GET /agents/voice-find: one agent to call (never the full number). */
export interface VoiceMatch {
  agent_id: string;
  full_name: string;
  agent_type: string;
  where: string;
  phone_last4: string | null;
  phone_may_be_wrong: boolean;
  last_call: unknown;
  score: number;
  in_area: boolean;
  matched: "name" | "alias" | "pu_code" | "pu_name" | "ward";
  alias: string | null;
}

/** One match dials on its own only when it scores at least this... */
export const CLEAR_MIN = 80;
/** ...and this far above the next. */
export const CLEAR_GAP = 15;

/** The one clear match (dial after the countdown), else null (list them to tap). */
export function clearMatch<T extends { score: number }>(matches: T[]): T | null {
  const [first, second] = matches;
  if (!first || first.score < CLEAR_MIN) return null;
  if (second && first.score - second.score < CLEAR_GAP) return null;
  return first;
}

function words(text: string): string[] {
  return text.toLowerCase().replace(/[^a-z0-9]+/g, " ").split(" ").filter(Boolean);
}

/**
 * After calling a match whose name is not what was heard ("gang" for Gyang
 * Dung): the other name to offer to save, else null. Not for codes, places,
 * a name found by an other name, or words already in the name.
 */
export function aliasOffer(heard: string, match: Pick<VoiceMatch, "full_name" | "matched">): string | null {
  const text = heardText(heard);
  if (match.matched !== "name" || text.length < 2 || text.length > 80 || /\d/.test(text)) return null;
  if (/^(polling unit|pu|unit|ward (agent|coordinator))\b/i.test(text)) return null;
  const said = words(text);
  const name = new Set(words(match.full_name));
  if (!said.length || said.every((w) => name.has(w))) return null;
  return text;
}

/** Where a key press happened: a text box (typing) or anywhere else. */
export interface KeyTarget {
  tagName?: string;
  isContentEditable?: boolean;
}

function inTextBox(t: KeyTarget | null | undefined): boolean {
  const tag = t?.tagName?.toUpperCase();
  return tag === "INPUT" || tag === "TEXTAREA" || tag === "SELECT" || Boolean(t?.isContentEditable);
}

/** Hold the space bar to speak: never while focus is in a text box, or with a modifier held. */
export function isHoldToTalkKey(e: { key: string; ctrlKey?: boolean; metaKey?: boolean; altKey?: boolean; repeat?: boolean; target?: KeyTarget | null }): boolean {
  if (e.key !== " " || e.ctrlKey || e.metaKey || e.altKey || e.repeat) return false;
  return !inTextBox(e.target);
}

/** Ctrl+K (Cmd+K on a Mac) opens typed calling, from anywhere. */
export function isTypedCallKey(e: { key: string; ctrlKey?: boolean; metaKey?: boolean; altKey?: boolean; shiftKey?: boolean }): boolean {
  return e.key.toLowerCase() === "k" && Boolean(e.ctrlKey || e.metaKey) && !e.altKey && !e.shiftKey;
}

/**
 * The area on screen as near=level:id: a polling unit's page
 * (/room/pu?code=…), or the deepest ward or LGA on Results (?within=, ?area=).
 */
export function nearFromLocation(pathname: string, search: string): string | null {
  const q = new URLSearchParams(search);
  if (pathname.startsWith("/room/pu")) {
    const code = q.get("code");
    return code ? `polling_unit:${code}` : null;
  }
  const steps = [...q.getAll("within"), ...q.getAll("area")];
  for (const level of ["polling_unit", "ward", "lga"]) {
    const hit = [...steps].reverse().find((s) => s.startsWith(`${level}:`));
    if (hit) return hit;
  }
  return null;
}

/** The election the screen shows (?election=), for the top bar's dialog, which is given none. */
export function electionFromSearch(search: string): string | null {
  return new URLSearchParams(search).get("election") || null;
}

/** "…8103": the last 4 digits only, as on every call screen. */
export function lastFour(phone: string | null | undefined): string {
  const d = (phone ?? "").replace(/\D/g, "");
  return d.length >= 4 ? `…${d.slice(-4)}` : "No number";
}
