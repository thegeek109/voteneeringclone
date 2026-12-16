"use client";

/**
 * The agent's election day: GET /me/election-day merged with the outbox.
 *
 * - With a connection: the server's list; each form's set-up is fetched and
 *   kept on the phone (outbox.refreshElections) so the confirm screen and
 *   checks work offline.
 * - No connection: the last list this phone saw (kept in localStorage).
 * - While the API has no election-day service (404): the built-in sample day,
 *   whose forms are kept on the phone and never sent.
 */
import { useEffect, useState } from "react";
import { api, ApiError } from "../api/client";
import { SAMPLE_DATA_ALLOWED } from "../config/sample";
import type { Outbox, OutboxSnapshot } from "../outbox/outbox";
import { useOutbox } from "../outbox/use-outbox";
import {
  dayProgress,
  electionDayPath,
  formView,
  isCheckedIn,
  isCoalitionDay,
  onDayElectionIds,
  ownElectionId,
  refusedCheckIn,
  sortElections,
  type DayProgress,
  type ElectionDay,
  type FormView,
} from "./day";
import type { ItemView } from "../outbox/outbox";
import { fixtureElectionDay, sampleElectionCopy } from "./fixture";

const KEY = "bi-election-day";

export interface ElectionDayState {
  loading: boolean;
  day: ElectionDay | null;
  /** The built-in sample day (the election-day service is not switched on yet). */
  sample: boolean;
  /** The phone's last copy, shown because there is no connection. */
  stale: boolean;
  error: string | null;
  signedOut: boolean;
  outbox: Outbox | null;
  snapshot: OutboxSnapshot;
  outboxError: string | null;
  forms: FormView[];
  progress: DayProgress;
  /** Checked in, or a coalition agent (no check-in: their sheets open on the day). */
  checkedIn: boolean;
  /** A ward or local government coalition agent (collation sheets, EC8B / EC8C). */
  coalition: boolean;
  /** A check-in the server refused (shown with its reason and Try again). */
  checkInRefused: ItemView | null;
  /**
   * The election the agent's own actions go with (check-in, status taps,
   * incident, danger): one of their own day's elections, never the room's
   * current one. On the sample day, its first sample election.
   */
  ownElectionId: string | undefined;
  /** Each form's set-up is on the phone (or this is the best the phone can do offline). */
  ready: boolean;
}

type Loaded = { day: ElectionDay | null; sample: boolean; stale: boolean; error: string | null; signedOut: boolean };

function readCopy(): ElectionDay | null {
  try {
    const raw = window.localStorage.getItem(KEY);
    return raw ? (JSON.parse(raw) as ElectionDay) : null;
  } catch {
    return null;
  }
}

function writeCopy(day: ElectionDay): void {
  try {
    window.localStorage.setItem(KEY, JSON.stringify(day));
  } catch {
    // Private mode or storage full: the list still shows now.
  }
}

async function load(pendingElectionIds: string[]): Promise<Loaded> {
  try {
    const day = await api<ElectionDay>(electionDayPath(pendingElectionIds));
    writeCopy(day);
    return { day, sample: false, stale: false, error: null, signedOut: false };
  } catch (e) {
    if (e instanceof ApiError && e.status === 401) return { day: null, sample: false, stale: false, error: null, signedOut: true };
    // FastAPI's own answer when the route does not exist yet (sample day only where allowed).
    if (SAMPLE_DATA_ALLOWED && e instanceof ApiError && e.status === 404 && e.message === "Not Found") {
      return { day: fixtureElectionDay(), sample: true, stale: false, error: null, signedOut: false };
    }
    const copy = readCopy();
    const message = e instanceof Error ? e.message : String(e);
    if (copy && e instanceof ApiError && (e.status === 0 || e.status >= 500)) {
      return { day: copy, sample: false, stale: true, error: null, signedOut: false };
    }
    return { day: null, sample: false, stale: false, error: message, signedOut: false };
  }
}

export function useElectionDay(): ElectionDayState {
  const { outbox, snapshot, error: outboxError } = useOutbox();
  const [loaded, setLoaded] = useState<Loaded | null>(null);
  const [synced, setSynced] = useState<string | null>(null);

  // Once the outbox is open: earlier elections it still holds something for
  // stay on the list, so their set-up stays on the phone and they are sent.
  const outboxReady = outbox !== null || outboxError !== null;
  useEffect(() => {
    if (!outboxReady) return;
    let stop = false;
    void load(outbox?.pendingElectionIds() ?? []).then((l) => !stop && setLoaded(l));
    return () => {
      stop = true;
    };
  }, [outboxReady]); // eslint-disable-line react-hooks/exhaustive-deps

  // Keep each of today's forms' set-up on the phone.
  const syncKey = loaded?.day ? `${loaded.sample}:${loaded.day.elections.map((e) => e.id).join(",")}` : null;
  useEffect(() => {
    if (!outbox || !loaded?.day || !syncKey || loaded.stale) return;
    let stop = false;
    const day = loaded.day;
    const work = loaded.sample
      ? outbox.refreshElection().then((base) =>
          outbox.keepSampleElections(day.elections.map((e) => sampleElectionCopy(base, e, null))),
        )
      : outbox.refreshElections(day.elections.map((e) => e.id), onDayElectionIds(day));
    work.then(
      () => !stop && setSynced(syncKey),
      () => !stop && setSynced(syncKey),
    );
    return () => {
      stop = true;
    };
  }, [outbox, loaded, syncKey]);

  const day = loaded?.day ?? null;
  const forms = day ? sortElections(day.elections).map((e) => formView(e, snapshot.items)) : [];
  return {
    loading: loaded === null,
    day,
    sample: loaded?.sample ?? false,
    stale: loaded?.stale ?? false,
    error: loaded?.error ?? null,
    signedOut: (loaded?.signedOut ?? false) || snapshot.signedOut,
    outbox,
    snapshot,
    outboxError,
    forms,
    progress: dayProgress(forms),
    checkedIn: isCheckedIn(day, snapshot.items) || isCoalitionDay(day),
    coalition: isCoalitionDay(day),
    checkInRefused: refusedCheckIn(day, snapshot.items),
    ownElectionId: ownElectionId(day, loaded?.sample ?? false),
    ready: outbox !== null && day !== null && (loaded?.stale === true || synced === syncKey),
  };
}
