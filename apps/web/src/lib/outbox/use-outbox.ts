"use client";

/**
 * What the agent screens read about the outbox: how many items are waiting,
 * each item's phone status ("Draft", "Saved on phone", "Sending",
 * "Received"), and the last problem in plain words.
 */
import { useEffect, useState, useSyncExternalStore } from "react";
import { getOutbox } from "./browser.ts";
import { EMPTY_SNAPSHOT, type Outbox, type OutboxSnapshot } from "./outbox.ts";

const noop = () => () => {};
const empty = () => EMPTY_SNAPSHOT;

export function useOutbox(): { outbox: Outbox | null; snapshot: OutboxSnapshot; error: string | null } {
  const [outbox, setOutbox] = useState<Outbox | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    getOutbox().then(
      (box) => {
        if (!cancelled) setOutbox(box);
      },
      () => {
        if (!cancelled) {
          setError("This phone's browser cannot save results offline. Update the browser or use another phone.");
        }
      },
    );
    return () => {
      cancelled = true;
    };
  }, []);

  const snapshot = useSyncExternalStore(
    outbox ? outbox.subscribe : noop,
    outbox ? outbox.getSnapshot : empty,
    empty,
  );
  return { outbox, snapshot, error };
}
