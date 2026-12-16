/**
 * Agent lists per election (Setup > Agent lists, or "Import agents for this
 * …" on the Agents screen): the day, one or more of its elections, the area.
 * Shapes match the API (POST /agent-lists, GET /agent-lists/{id}, its
 * conflicts and problems). Pure helpers for the form and the review.
 *
 * No "@/" imports: the Node test runner loads this file directly.
 */

export type UploadStatus = "queued" | "reading" | "ready" | "confirming" | "confirmed" | "failed" | "abandoned";
export type ConflictType = "pu_taken" | "phone_elsewhere" | "name_differs";
export type Choice = "replace" | "cancel";

export interface UploadCounts {
  rows: number;
  new: number;
  new_people: number;
  unchanged: number;
  conflicts: number;
  problems: number;
  /** Polling unit + election pairs the good rows cover. */
  assignments: number;
  /** Polling units of the area that vote in the ticked elections. */
  area_pus: number;
  /** Polling units the file lists with a code but no name and no phone (older uploads: absent). */
  no_agent?: number;
  pu_taken: number;
  phone_elsewhere: number;
  name_differs: number;
}

export interface ListElection {
  id: string;
  type: string;
  short_label: string;
}

export type AreaLevel = "state" | "senatorial_district" | "federal_constituency" | "state_constituency";

export interface AgentListUpload {
  id: string;
  election_day_id: string;
  election_day_label: string;
  elections: ListElection[];
  area_level: AreaLevel;
  area_id: string;
  /** "Kano", "Kano Central senatorial district". */
  area_label: string;
  state_id: string;
  state_name: string;
  filename: string;
  status: UploadStatus;
  phase: string | null;
  progress_done: number;
  progress_total: number;
  counts: UploadCounts | null;
  decided: number;
  undecided: number;
  outcome: Record<string, number> | null;
  error: string | null;
  created_at: string;
  expires_at: string;
  confirmed_at: string | null;
}

export interface Conflict {
  id: string;
  type: ConflictType;
  line: number;
  pu_code: string;
  /** The election(s) it is about ("Senate"; for a phone or name, the row's elections). */
  election_ids: string[];
  elections: string;
  now: string;
  in_file: string;
  /** Move here: which of the agent's elections come along, which end. */
  note: string | null;
  choice: Choice | null;
}

export interface Problem {
  line: number;
  name: string;
  phone_last4: string;
  pu_code: string;
  problem: string;
}

/** What each conflict is called and what its two buttons say. */
export const CONFLICT_TEXT: Record<ConflictType, { title: string; replace: string; cancel: string; help: string }> = {
  pu_taken: {
    title: "Polling unit already has an agent for this election",
    replace: "Replace",
    cancel: "Cancel",
    help: "Replace: the current agent loses this election at this polling unit (their account stays). Cancel: keep the current agent for this election; the row's other elections are still saved.",
  },
  phone_elsewhere: {
    title: "Agent is already at another polling unit that day",
    replace: "Move here",
    cancel: "Cancel",
    help: "One polling unit a day. Move here: the agent leaves their other polling unit for every election there, and takes those elections along where this polling unit has them free (each conflict says which). Cancel: they stay where they are; this row is not saved.",
  },
  name_differs: {
    title: "Phone registered with another name",
    replace: "Use the new name",
    cancel: "Keep the current name",
    help: "The row is saved either way; this only decides the name on the account (one person, one account, on every list)."
  },
};

/** The job is still working: keep polling. */
export function isWorking(u: Pick<AgentListUpload, "status">): boolean {
  return u.status === "queued" || u.status === "reading" || u.status === "confirming";
}

/** 0–100 for the progress bar; null while the total is not known yet. */
export function progressPercent(u: Pick<AgentListUpload, "progress_done" | "progress_total" | "status">): number | null {
  if (u.status === "ready" || u.status === "confirmed") return 100;
  if (u.progress_total <= 0) return null;
  return Math.min(100, Math.round((u.progress_done / u.progress_total) * 100));
}

export type ReviewStep =
  | { key: "working"; text: string }
  | { key: "decide"; text: string }
  | { key: "confirm"; text: string }
  | { key: "nothing"; text: string }
  | { key: "done"; text: string }
  | { key: "failed"; text: string }
  | { key: "abandoned"; text: string };

/**
 * Where the review is, and the one line the screen shows for it. Confirm is
 * allowed only when every conflict has a choice and something would change.
 */
export function reviewStep(u: AgentListUpload, format: (n: number) => string = String): ReviewStep {
  if (u.status === "failed") return { key: "failed", text: u.error ?? "The file could not be read." };
  if (u.status === "abandoned") return { key: "abandoned", text: u.error ?? "This list was abandoned; nothing was saved." };
  if (u.status === "confirmed") return { key: "done", text: "Saved." };
  if (isWorking(u) || !u.counts) {
    const what = u.status === "confirming" ? "Saving the list" : "Reading the file";
    return { key: "working", text: u.phase ? `${u.phase}…` : `${what}…` };
  }
  if (u.undecided > 0) {
    return { key: "decide", text: `Choose Replace or Cancel for ${format(u.undecided)} ${u.undecided === 1 ? "conflict" : "conflicts"} before you confirm.` };
  }
  if (u.counts.new + u.counts.conflicts === 0) {
    return { key: "nothing", text: "Nothing to save: every row is already on the list, or has a problem." };
  }
  return { key: "confirm", text: "Nothing is saved until you confirm." };
}

export function canConfirm(u: AgentListUpload): boolean {
  return reviewStep(u).key === "confirm";
}

/** The review's count tiles, in screen order. */
export function reviewTiles(c: UploadCounts): Array<{ key: string; label: string; value: number; tone: "" | "warning" | "danger" }> {
  return [
    { key: "new", label: "New on the list", value: c.new, tone: "" },
    { key: "unchanged", label: "Unchanged", value: c.unchanged, tone: "" },
    { key: "conflicts", label: "Conflicts", value: c.conflicts, tone: c.conflicts > 0 ? "warning" : "" },
    { key: "problems", label: "Problems", value: c.problems, tone: c.problems > 0 ? "danger" : "" },
  ];
}

/**
 * Rows with a polling-unit code but no name and no phone: not problems, just
 * polling units this file does not cover. Null when there are none.
 */
export function noAgentText(c: Pick<UploadCounts, "no_agent">, format: (n: number) => string = String): string | null {
  const n = c.no_agent ?? 0;
  if (n <= 0) return null;
  return n === 1
    ? "1 polling unit in the file has no agent (a code with no name and no phone). Nothing is saved for it; it stays without an agent."
    : `${format(n)} polling units in the file have no agent (a code with no name and no phone). Nothing is saved for them; they stay without an agent.`;
}

/** After Confirm: one line saying what changed. */
export function outcomeText(o: Record<string, number>, format: (n: number) => string = String): string {
  const parts: string[] = [];
  const add = (n: number | undefined, one: string, many = one) => {
    if (n) parts.push(`${format(n)} ${n === 1 ? one : many}`);
  };
  add(o.added, "election assignment added", "election assignments added");
  add(o.replaced, "agent replaced", "agents replaced");
  add(o.moved, "agent moved", "agents moved");
  add(o.carried, "election moved with its agent", "elections moved with their agents");
  // Ward and LGA coalition agents (a ward or an LGA, not a polling unit).
  add(o.coalition_added, "coalition agent added", "coalition agents added");
  add(o.coalition_replaced, "coalition agent replaced", "coalition agents replaced");
  add(o.coalition_moved, "coalition agent moved", "coalition agents moved");
  add(o.renamed, "name changed", "names changed");
  add(o.cancelled, "row cancelled", "rows cancelled");
  add(o.changed_since_review, "row skipped: changed since the review (upload again)", "rows skipped: changed since the review (upload again)");
  return parts.length ? `${parts.join(" · ")}.` : "Nothing changed: the list was already up to date.";
}

/** A single Senate / House of Reps / State House of Assembly list may also use the election's own area. */
const OWN_AREA: Record<string, AreaLevel> = {
  senate: "senatorial_district",
  house_of_reps: "federal_constituency",
  state_assembly: "state_constituency",
};

export const AREA_LABEL: Record<AreaLevel, string> = {
  state: "State",
  senatorial_district: "Senatorial district",
  federal_constituency: "Federal constituency",
  state_constituency: "State constituency",
};

/**
 * The kinds of area an upload for the ticked elections may use: several
 * elections (or Presidential / Governorship): a state; Senate only: a
 * senatorial district or a state; House of Reps only: a federal
 * constituency or a state; State House of Assembly only: a state
 * constituency or a state.
 */
export function areaLevels(ticked: Array<Pick<ListElection, "type">>): AreaLevel[] {
  if (ticked.length === 1 && OWN_AREA[ticked[0].type]) return [OWN_AREA[ticked[0].type], "state"];
  return ticked.length ? ["state"] : [];
}

/** The ticked elections in the day's order, as the form sends them. */
export function tickedInOrder<T extends { id: string }>(dayElections: T[], ticked: ReadonlySet<string>): T[] {
  return dayElections.filter((e) => ticked.has(e.id));
}

/** The template's name on the button: "Download template (Senate · Kano Central senatorial district)". */
export function templateHref(day: string, elections: string[], level: AreaLevel, area: string): string {
  const q = new URLSearchParams({ day, elections: elections.join(","), level, area });
  return `/api/v1/agent-lists/template?${q}`;
}
