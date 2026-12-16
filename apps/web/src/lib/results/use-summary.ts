"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { api, ApiError } from "@/lib/api/client";
import { SAMPLE_DATA_ALLOWED } from "@/lib/config/sample";
import { fixtureSummary } from "./fixture";
import { summaryPath, type ResultsSummary, type Where } from "./summary";

export const REFRESH_MS = 30_000;

export interface Polled<T> {
  data: T | null;
  error: string | null;
  /** True when the API has no results summary yet and built-in sample figures are shown. */
  sample: boolean;
  /** When the last successful load finished (browser clock). */
  loadedAt: number | null;
  /** Load again now, keeping what is shown until the answer comes (usePolled only). */
  reload?: () => void;
}

/**
 * Loads a path now and every refreshMs (30 s; 0 loads once). Keeps the last
 * good answer if a refresh fails. With a fallback, FastAPI's plain 404 (the
 * route does not exist yet) shows the built-in sample instead.
 */
export function usePolled<T>(path: string | null, fallback?: () => T, refreshMs: number = REFRESH_MS): Polled<T> {
  // Kept per path, so moving to another area never shows the previous area's figures.
  const [state, setState] = useState<Polled<T> & { path: string | null }>({ ...EMPTY, path: null });
  const [nonce, setNonce] = useState(0);
  const reload = useCallback(() => setNonce((n) => n + 1), []);

  useEffect(() => {
    if (!path) return;
    let stop = false;
    const load = () =>
      api<T>(path).then(
        (data) => !stop && setState({ data, error: null, sample: false, loadedAt: Date.now(), path }),
        (e: unknown) => {
          if (stop) return;
          // FastAPI's own answer when the route does not exist yet; an unknown area has its own message.
          if (fallback && SAMPLE_DATA_ALLOWED && e instanceof ApiError && e.status === 404 && e.message === "Not Found") {
            setState({ data: fallback(), error: null, sample: true, loadedAt: Date.now(), path });
            return;
          }
          const message = e instanceof Error ? e.message : String(e);
          setState((s) => (s.path === path ? { ...s, error: message } : { ...EMPTY, error: message, path }));
        },
      );
    void load();
    const timer = refreshMs > 0 ? setInterval(load, refreshMs) : null;
    return () => {
      stop = true;
      if (timer) clearInterval(timer);
    };
    // fallback is a stable function per path
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [path, refreshMs, nonce]);

  return state.path === path ? { ...state, reload } : { ...EMPTY, reload };
}

const EMPTY = { data: null, error: null, sample: false, loadedAt: null };

/**
 * usePolled, but straight to the sample (no request) when forceSample is set:
 * a page showing sample elections must not ask the API about them.
 * path null waits (nothing loaded yet).
 */
export function usePolledOrSample<T>(
  path: string | null,
  sample: () => T,
  forceSample: boolean,
  refreshMs: number = REFRESH_MS,
): Polled<T> {
  const polled = usePolled<T>(forceSample ? null : path, sample, refreshMs);
  const forced = useMemo<Polled<T> | null>(
    // No load time: nothing was loaded.
    () => (forceSample && path ? { data: sample(), error: null, sample: true, loadedAt: null } : null),
    // sample is a stable function per path
    // eslint-disable-next-line react-hooks/exhaustive-deps
    [forceSample, path],
  );
  return forced ?? polled;
}

/** The results summary for one election and area. ready=false waits (e.g. for the election list). */
export function useSummary(where: Where, opts: { forceSample?: boolean; ready?: boolean } = {}): Polled<ResultsSummary> {
  const path = opts.ready === false ? null : summaryPath(where);
  return usePolledOrSample<ResultsSummary>(path, () => fixtureSummary(where), opts.forceSample ?? false);
}
