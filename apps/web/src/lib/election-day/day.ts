/**
 * Election day on the agent's phone: the day's forms (one EC8A per election,
 * e.g. Presidential, Senate and House of Reps on 16 Jan 2027), each with a
 * text status, and "1 of 3 sent" progress.
 *
 * The server's word (GET /api/v1/me/election-day) is merged with what is
 * still on the phone (the outbox), so an agent with no signal still sees
 * "Saved on phone" for a form they have finished.
 *
 * Relative .ts imports: this module also runs under Node's test runner.
 */
import { parseResultStatus, STATUS_META } from "../domain/status.ts";
import { areaName } from "../format/area.ts";
import type { ItemView } from "../outbox/outbox.ts";
import type { CollationLevel, StatusTapKind } from "../outbox/types.ts";

export type ElectionType = "presidential" | "senate" | "house_of_reps" | "governorship" | "state_assembly";

export const ELECTION_TYPE_LABEL: Record<ElectionType, string> = {
  presidential: "Presidential",
  senate: "Senate",
  house_of_reps: "House of Representatives",
  governorship: "Governorship",
  state_assembly: "State House of Assembly",
};

/** One election (one EC8A form) on the agent's day. */
export interface DayElection {
  id: string;
  type: string;
  label: string;
  /** "not_sent", or a result status: awaiting_check, flagged, checked, rejected. */
  status: string;
  result_id: string | null;
  version_number: number | null;
  /**
   * False for an earlier election the phone still holds a photo, result or
   * draft for (listed after today's so nothing on the phone is lost).
   * Missing from older servers: treated as today's.
   */
  on_day?: boolean;
  /** YYYY-MM-DD */
  election_date?: string | null;
  /** "Senate", "House of Reps" (from the server). */
  short_label?: string;
  /** The election's area holding the agent's polling unit ("PLATEAU NORTH"; "Nigeria" for Presidential). */
  area_name?: string | null;
  /** A test election: the phone says TEST on its header and forms. */
  is_test?: boolean;
}

/** GET /api/v1/me/election-day */
export interface ElectionDay {
  /** Where the agent votes ("KANO", "KANO MUNICIPAL"), for the header. */
  state_name?: string | null;
  lga_name?: string | null;
  /** The election date, YYYY-MM-DD (Africa/Lagos). */
  date: string;
  checked_in: boolean;
  elections: DayElection[];
  /** polling_unit (EC8A), ward (EC8B) or lga (EC8C). Missing from older servers: polling_unit. */
  agent_type?: "polling_unit" | CollationLevel;
  /** Coalition agents: their ward or LGA. */
  collation?: {
    level: CollationLevel;
    form: string;
    form_title: string;
    code: string;
    name: string;
    lga_name: string;
    state_name: string;
  } | null;
}

/** A ward or local government coalition agent's day (no check-in; one collation sheet per election). */
export function isCoalitionDay(day: Pick<ElectionDay, "agent_type"> | null | undefined): boolean {
  return day?.agent_type === "ward" || day?.agent_type === "lga";
}

/** Polling-unit agents check in before sending; coalition agents send their sheets without one. */
export function needsCheckIn(day: Pick<ElectionDay, "agent_type"> | null | undefined): boolean {
  return !isCoalitionDay(day);
}

/** The form the agent photographs: "EC8A", or "EC8B" / "EC8C" for a coalition agent. */
export function sheetForm(day: Pick<ElectionDay, "collation"> | null | undefined): string {
  return day?.collation?.form ?? "EC8A";
}

/** "result sheet (EC8A)", "Ward collation sheet (EC8B)": the sheet in words, for the agent's screens. */
export function sheetName(day: Pick<ElectionDay, "collation"> | null | undefined): string {
  return day?.collation ? `${day.collation.form_title} (${day.collation.form})` : "result sheet (EC8A)";
}

export const NOT_SENT = "not_sent";

/**
 * GET path for the day: today's forms, plus earlier elections the phone
 * still holds something for (the server lists those with on_day false).
 */
export function electionDayPath(pendingElectionIds: readonly string[] = []): string {
  const ids = [...new Set(pendingElectionIds)].filter(Boolean).slice(0, 20);
  return ids.length ? `/me/election-day?include=${encodeURIComponent(ids.join(","))}` : "/me/election-day";
}

/** An earlier election still listed because the phone holds something for it. */
export function isEarlier(election: Pick<DayElection, "on_day">): boolean {
  return election.on_day === false;
}

/**
 * The election the agent's own actions go with (check-in, status taps,
 * incident, danger): the first of today's forms on their own day, as the
 * server lists them (only elections the agent holds). Never the room's
 * current election, which may be another day's (a TEST day is never
 * current). On the sample day, its first sample election (kept on the phone).
 */
export function ownElectionId(
  day: Pick<ElectionDay, "elections"> | null | undefined,
  sample = false,
): string | undefined {
  if (!day) return undefined;
  if (sample) return day.elections[0]?.id;
  return day.elections.find((e) => !isEarlier(e))?.id;
}

/** The elections of the agent's own day (not earlier ones the phone still holds something for). */
export function onDayElectionIds(day: Pick<ElectionDay, "elections"> | null | undefined): string[] {
  return day ? day.elections.filter((e) => !isEarlier(e)).map((e) => e.id) : [];
}

/** "Presidential" rather than "2027 Presidential Election, Plateau": short enough for a 56 px button
 * and a tab on a phone (the server's short label, "House of Reps", when it sends one). */
export function formTitle(election: Pick<DayElection, "type" | "label"> & { short_label?: string }): string {
  return election.short_label || ELECTION_TYPE_LABEL[election.type as ElectionType] || election.label;
}

/** Usual order of the forms (and of elections on one day). */
export function electionTypeRank(type: string): number {
  const i = TYPE_ORDER.indexOf(type);
  return i < 0 ? TYPE_ORDER.length : i;
}

export const FORMS_PATH = "/agent/forms";

const TYPE_ORDER: readonly string[] = ["presidential", "senate", "house_of_reps", "governorship", "state_assembly"];

export type FormStep = "capture" | "confirm" | "sent";

/** /agent/forms/capture?election=<id>&... */
export function formPath(step: FormStep, electionId: string, extra: Record<string, string | null | undefined> = {}): string {
  const q = new URLSearchParams({ election: electionId });
  for (const [k, v] of Object.entries(extra)) if (v) q.set(k, v);
  return `${FORMS_PATH}/${step}?${q.toString()}`;
}

export interface FormView {
  election: DayElection;
  /** Short name for the phone: "Presidential", "Senate" ... (the election's own name if its type is unknown). */
  title: string;
  /** The status in words; never colour alone. */
  label: string;
  badgeClassName: string;
  /** The situation room has a result for this form. */
  sent: boolean;
  /** A result or correction is on the phone, not yet received. */
  onPhone: boolean;
  /** The server refused it; the agent should look at the reason. */
  needsRetry: boolean;
  /** The server refused the photo or figures because the phone's clock is fast: retake the photo. */
  clockAhead: boolean;
  /** Figures typed but not sent yet (saved on the phone as a draft). */
  hasDraft: boolean;
  /** The last problem, in plain words. */
  problem: string | null;
  /** The server's result id (for a correction), if known. */
  resultId: string | null;
  /** The phone's first result item for this form (a correction can follow it before it has a server id). */
  resultItemId: string | null;
  versionNumber: number | null;
  /** Where tapping the form goes: the camera if nothing is sent, otherwise its status. */
  href: string;
}

const PHONE_BADGE = STATUS_META.awaiting_check.badgeClassName;
const NONE_BADGE = STATUS_META.not_reported.badgeClassName;
const REFUSED_BADGE = "bg-alert-bg text-alert-fg";

/** The server's status in words: "Not sent", "Awaiting check", "Flagged", "Checked", "Rejected". */
export function serverStatusLabel(status: string): { label: string; badgeClassName: string } {
  if (status === NOT_SENT) return { label: "Not sent", badgeClassName: NONE_BADGE };
  const key = parseResultStatus(status);
  if (!key) return { label: status, badgeClassName: NONE_BADGE };
  return { label: key === "not_reported" ? "Not sent" : STATUS_META[key].label, badgeClassName: STATUS_META[key].badgeClassName };
}

/** One form's status: the phone's word while something is waiting, then the server's. */
export function formView(election: DayElection, items: ItemView[]): FormView {
  const mine = items
    .filter((i) => i.electionId === election.id && (i.kind === "result" || i.kind === "correction") && i.status !== "draft")
    .sort((a, b) => a.seq - b.seq);
  const latest = mine.at(-1) ?? null;
  const received = mine.filter((i) => i.status === "received" && i.server);
  const lastReceived = received.at(-1) ?? null;
  const serverSent = election.status !== NOT_SENT && election.status !== "not_reported";
  const sent = serverSent || lastReceived !== null;
  const firstResult = mine.find((i) => i.kind === "result") ?? null;
  const resultId = election.result_id ?? lastReceived?.server?.resultId ?? null;
  const versionNumber = Math.max(election.version_number ?? 0, lastReceived?.server?.versionNumber ?? 0) || null;

  // A draft newer than anything sent: the agent started typing and stopped.
  const draft = items
    .filter((i) => i.electionId === election.id && (i.kind === "result" || i.kind === "correction") && i.status === "draft")
    .sort((a, b) => a.seq - b.seq)
    .at(-1);
  const openDraft = draft && (!latest || draft.seq > latest.seq) ? draft : null;

  // A photo or result refused because the phone's clock is fast: nothing goes
  // until the clock is right; a retaken photo replaces the refused one.
  const clock = items.find((i) => i.electionId === election.id && i.clockAhead && i.status !== "received" &&
    (i.kind === "photo" || i.kind === "result" || i.kind === "correction")) ?? null;

  let label: string;
  let badgeClassName: string;
  const onPhone = latest !== null && latest.status !== "received";
  if (clock) {
    label = "Not sent: the phone's clock is ahead";
    badgeClassName = REFUSED_BADGE;
  } else if (openDraft && !onPhone) {
    label = openDraft.kind === "correction" ? "Correction draft, not sent yet" : "Draft, not sent yet";
    badgeClassName = NONE_BADGE;
  } else if (onPhone) {
    const what = latest.kind === "correction" ? "Correction: " : "";
    label = latest.needsRetry ? `${what}Not sent, needs your attention` : `${what}${latest.statusLabel}`;
    badgeClassName = latest.needsRetry ? REFUSED_BADGE : PHONE_BADGE;
  } else if (!serverSent && lastReceived?.server) {
    // The phone heard back before the day's list caught up.
    const s = serverStatusLabel(lastReceived.server.status);
    label = lastReceived.server.statusLabel || s.label;
    badgeClassName = s.badgeClassName;
  } else {
    ({ label, badgeClassName } = serverStatusLabel(election.status));
  }

  return {
    election,
    title: isEarlier(election) && election.election_date
      ? `${formTitle(election)} (${formatElectionDate(election.election_date)})`
      : formTitle(election),
    label,
    badgeClassName,
    sent,
    onPhone,
    needsRetry: onPhone && latest.needsRetry,
    clockAhead: clock !== null,
    hasDraft: openDraft !== null && !onPhone,
    problem: clock ? clock.error : onPhone ? latest.error : null,
    resultId,
    resultItemId: firstResult?.id ?? null,
    versionNumber,
    href: clock
      ? formPath("capture", election.id)
      : openDraft && !onPhone
        ? openDraft.photoItemId
          ? formPath("confirm", election.id, {
              photo: openDraft.photoItemId,
              correct: openDraft.kind === "correction" ? "1" : null,
            })
          : formPath("capture", election.id, { correct: openDraft.kind === "correction" ? "1" : null })
        : sent || onPhone
          ? formPath("sent", election.id)
          : formPath("capture", election.id),
  };
}

/** The phone's "Accreditation started" / "Voting started" tap, unless the server refused it. */
export function tapOnPhone(items: ItemView[], tap: StatusTapKind): ItemView | null {
  return [...items].reverse().find((i) => i.kind === "status_tap" && i.tap === tap && !i.needsRetry) ?? null;
}

export const TAP_LABEL: Record<StatusTapKind, string> = {
  accreditation_started: "Accreditation started",
  voting_started: "Voting started",
};

export interface DayProgress {
  sent: number;
  total: number;
  /** Finished on the phone, not yet received (forms not already sent). */
  onPhone: number;
  /** "1 of 3 sent" */
  text: string;
}

export function dayProgress(all: FormView[]): DayProgress {
  // Today's forms only; an earlier election still on the phone is shown, not counted.
  const forms = all.filter((f) => !isEarlier(f.election));
  // A form whose result arrived stays sent while a correction waits on the phone.
  const sent = forms.filter((f) => f.sent).length;
  const onPhone = forms.filter((f) => f.onPhone && !f.sent).length;
  return { sent, total: forms.length, onPhone, text: `${sent} of ${forms.length} sent` };
}

/** The first form with nothing sent and nothing on the phone. */
export function nextForm(forms: FormView[]): FormView | null {
  return forms.find((f) => !f.sent && !f.onPhone) ?? null;
}

/**
 * The header naming the election and its area: "Senate · Plateau North",
 * "Presidential · Nigeria". Just the election when the area is not known.
 */
export function electionHeading(
  election: Pick<DayElection, "type" | "label" | "short_label" | "area_name" | "is_test">,
): string {
  const name = `${election.is_test ? "TEST " : ""}${election.short_label || formTitle(election)}`;
  return election.area_name ? `${name} · ${areaName(election.area_name)}` : name;
}

/** Today's forms only (an earlier election the phone still holds is not a tab). */
export function todaysForms(forms: FormView[]): FormView[] {
  return forms.filter((f) => !isEarlier(f.election));
}

/** One election today: no tabs, the home goes straight to its form. */
export function onlyForm(forms: FormView[]): FormView | null {
  const today = todaysForms(forms);
  return today.length === 1 ? today[0] : null;
}

/**
 * A tab's status, always in words: "Needs a fix" (refused by the server, or
 * flagged or rejected by a reviewer), "Sent", "Waiting to send" (saved on the
 * phone), "Not sent".
 */
export function tabStatus(f: FormView): { key: "fix" | "sent" | "waiting" | "not_sent"; label: string } {
  const status = f.election.status;
  if (f.needsRetry || (!f.onPhone && (status === "flagged" || status === "rejected"))) {
    return { key: "fix", label: "Needs a fix" };
  }
  if (f.onPhone) return { key: "waiting", label: "Waiting to send" };
  if (f.sent) return { key: "sent", label: "Sent" };
  return { key: "not_sent", label: "Not sent" };
}

/** After sending one form: the next of today's forms not sent yet (after it, then from the top), or null. */
export function nextUnsent(forms: FormView[], justSent: string): FormView | null {
  const today = todaysForms(forms);
  const i = today.findIndex((f) => f.election.id === justSent);
  const order = i < 0 ? today : [...today.slice(i + 1), ...today.slice(0, i)];
  return order.find((f) => f.election.id !== justSent && !f.sent && !f.onPhone) ?? null;
}

/**
 * Checked in on the server, or "I have arrived" pressed on this phone and not
 * refused by the server (a refused check-in must be fixed and sent again).
 */
export function isCheckedIn(day: ElectionDay | null, items: ItemView[]): boolean {
  return Boolean(day?.checked_in) || items.some((i) => i.kind === "check_in" && i.status !== "draft" && !i.needsRetry);
}

/** A check-in the server refused, with its reason, so the agent can try again. */
export function refusedCheckIn(day: ElectionDay | null, items: ItemView[]): ItemView | null {
  if (day?.checked_in) return null;
  return [...items].reverse().find((i) => i.kind === "check_in" && i.needsRetry) ?? null;
}


/**
 * The day's forms in the usual order (Presidential, Senate, House of Reps;
 * Governorship, State Assembly), whatever order the server sends; earlier
 * elections the phone still holds something for come last.
 */
export function sortElections(elections: DayElection[]): DayElection[] {
  return elections
    .map((e, i) => ({ e, i }))
    .sort(
      (a, b) =>
        Number(isEarlier(a.e)) - Number(isEarlier(b.e)) ||
        electionTypeRank(a.e.type) - electionTypeRank(b.e.type) ||
        a.i - b.i,
    )
    .map((x) => x.e);
}

const DAY_FORMAT = new Intl.DateTimeFormat("en-NG", {
  timeZone: "UTC",
  weekday: "short",
  day: "numeric",
  month: "short",
  year: "numeric",
});

/** "Sat 16 Jan 2027" from "2027-01-16". */
export function formatElectionDate(date: string): string {
  const t = Date.parse(`${date}T00:00:00Z`);
  return Number.isFinite(t) ? DAY_FORMAT.format(t).replace(/,/g, "") : date;
}

const SHORT_DAY_FORMAT = new Intl.DateTimeFormat("en-NG", {
  timeZone: "UTC",
  weekday: "short",
  day: "numeric",
  month: "short",
});

/** "Sat 16 Jan" from "2027-01-16" (where the year is clear from the page). */
export function formatElectionDay(date: string): string {
  const t = Date.parse(`${date}T00:00:00Z`);
  return Number.isFinite(t) ? SHORT_DAY_FORMAT.format(t).replace(/,/g, "") : date;
}

/**
 * The form's name on the capture, confirm and sent screens: today's form
 * title, or while today's forms load, the name of the election set-up the
 * phone already holds. "this election" only when the phone holds neither.
 */
export function formLabel(form: Pick<FormView, "title"> | null, held: { name: string } | null | undefined): string {
  return form?.title ?? held?.name ?? "this election";
}

/**
 * The camera button's rule, as before audit B7: on whenever the phone holds
 * the form's set-up, today's forms are ready and no photo is being saved.
 * Whether the form is on today's list yet does not matter here.
 */
export function cameraOn(s: { busy: boolean; ready: boolean; hasSetUp: boolean }): boolean {
  return !s.busy && s.ready && s.hasSetUp;
}

/**
 * Why the camera button is off, in plain words, or null when it is on (or
 * busy: the button then says "Saving the photo…"). Only a message: it never
 * turns the button off; cameraOn decides that.
 */
export function cameraOffReason(s: {
  busy: boolean;
  loading: boolean;
  ready: boolean;
  error: string | null;
  hasSetUp: boolean;
}): string | null {
  if (s.busy || cameraOn(s)) return null;
  if (s.loading) return "Loading today's forms. The camera opens when they are ready.";
  if (!s.ready && s.error) return "Today's forms did not load, so the camera is off. Check the connection and open today's forms again.";
  if (!s.ready) return "Getting the form ready. The camera opens when it is ready.";
  return "This form is not on the phone yet. Open today's forms with a connection.";
}
