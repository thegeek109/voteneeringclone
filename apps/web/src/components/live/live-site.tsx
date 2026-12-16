"use client";

import { useCallback, useEffect, useRef, useState, type MouseEvent } from "react";
import {
  LIVE_API,
  livePageApi,
  livePageHref,
  parseLivePath,
  type LiveEnvelope,
  type LiveIndex,
  type LiveTarget,
} from "@/lib/live/site";
import { AreaView, Band, Footer, NotFoundView, OffView, PreparingView, UnitView, WardView } from "./live-views";

/** Every page checks for new figures this often (the snapshot is rebuilt about every minute). */
const REFRESH_MS = 60_000;
const PREPARING_REFRESH_MS = 10_000; // just published: its pages are being built

type View =
  | { kind: "loading" }
  | { kind: "page"; data: LiveEnvelope }
  | { kind: "off"; index: LiveIndex | null }
  | { kind: "preparing" }
  | { kind: "busy" }
  | { kind: "offline" }
  | { kind: "not_found" };

async function getJson(url: string): Promise<{ status: number; body: unknown }> {
  // "no-cache": always ask the server (a 304 when nothing changed), so an
  // election switched off is gone on the next load.
  const res = await fetch(url, { cache: "no-cache", headers: { Accept: "application/json" } });
  let body: unknown = null;
  try {
    body = await res.json();
  } catch {
    body = null;
  }
  return { status: res.status, body };
}

/**
 * The whole site in one client component: reads the address, loads the
 * snapshot for it, follows links without reloading, and checks again every
 * minute. Nothing personal is ever in the data it is given.
 */
export function LiveSite() {
  const [target, setTarget] = useState<LiveTarget | null>(null);
  const [view, setView] = useState<View>({ kind: "loading" });
  const current = useRef<LiveTarget | null>(null);
  // Set below, once `go` exists; `load` uses it to move to the right page.
  const goRef = useRef<(href: string, replace?: boolean) => void>(() => {});
  // After an election tab: the areas to try next when the other election has no page for this one.
  const fallback = useRef<string[]>([]);

  const load = useCallback(async (t: LiveTarget, quiet: boolean) => {
    const keepIfQuiet = (next: View) => {
      // A failed background check keeps the figures on screen.
      if (current.current !== t) return;
      setView((prev) => (quiet && prev.kind === "page" && (next.kind === "busy" || next.kind === "offline") ? prev : next));
    };
    try {
      if (t.link === null) {
        const { status, body } = await getJson(`${LIVE_API}/index`);
        if (status === 429) return keepIfQuiet({ kind: "busy" });
        if (status !== 200) return keepIfQuiet({ kind: "offline" });
        const index = body as LiveIndex;
        if (index.default) {
          goRef.current(livePageHref(t.base, index.default), true);
          return;
        }
        return keepIfQuiet({ kind: "off", index });
      }
      const { status, body } = await getJson(livePageApi(t.link, t.rest));
      if (current.current !== t) return;
      if (status === 200) {
        fallback.current = [];
        const data = body as LiveEnvelope;
        const page = data.page;
        if (page.kind === "area" && page.level === "nigeria" && page.skip_to) {
          goRef.current(livePageHref(t.base, t.link, page.skip_to), true);
          return;
        }
        return keepIfQuiet({ kind: "page", data });
      }
      if (status === 429) return keepIfQuiet({ kind: "busy" });
      const detail = (body ?? {}) as { published?: boolean; preparing?: boolean };
      if (status === 404 && detail.published === false) {
        // Switched off (or never on): say so, with the day's elections.
        const idx = await getJson(`${LIVE_API}/index`);
        return keepIfQuiet({ kind: "off", index: idx.status === 200 ? (idx.body as LiveIndex) : null });
      }
      if (status === 404 && detail.preparing) return keepIfQuiet({ kind: "preparing" });
      if (status === 404 && fallback.current.length) {
        // Not in this election: the nearest area above it that is.
        const next = fallback.current.shift() as string;
        goRef.current(livePageHref(t.base, t.link, next), true);
        return;
      }
      if (status === 404) return keepIfQuiet({ kind: "not_found" });
      return keepIfQuiet({ kind: "offline" });
    } catch {
      keepIfQuiet({ kind: "offline" });
    }
  }, []);

  const show = useCallback(
    (t: LiveTarget | null) => {
      current.current = t;
      setTarget(t);
      if (t === null) {
        setView({ kind: "not_found" });
        return;
      }
      setView((prev) => (prev.kind === "page" ? prev : { kind: "loading" }));
      void load(t, false);
    },
    [load],
  );

  const go = useCallback(
    (href: string, replace = false) => {
      if (replace) window.history.replaceState(null, "", href);
      else window.history.pushState(null, "", href);
      show(parseLivePath(window.location.pathname));
      if (!replace) window.scrollTo(0, 0);
    },
    [show],
  );

  useEffect(() => {
    goRef.current = go;
  }, [go]);

  // First address, and the browser's back and forward buttons.
  useEffect(() => {
    const read = () => {
      fallback.current = [];
      show(parseLivePath(window.location.pathname));
    };
    read();
    window.addEventListener("popstate", read);
    return () => window.removeEventListener("popstate", read);
  }, [show]);

  // Check again every minute while the page is open (every 10 s while its
  // figures are being prepared), and at once when it comes back into view.
  const preparing = view.kind === "preparing";
  useEffect(() => {
    if (target === null) return;
    const again = () => {
      if (document.visibilityState === "visible" && current.current) void load(current.current, true);
    };
    const timer = window.setInterval(again, preparing ? PREPARING_REFRESH_MS : REFRESH_MS);
    document.addEventListener("visibilitychange", again);
    return () => {
      window.clearInterval(timer);
      document.removeEventListener("visibilitychange", again);
    };
  }, [target, load, preparing]);

  // Links inside the site change the page without reloading it.
  const onClick = (event: MouseEvent<HTMLDivElement>) => {
    if (event.defaultPrevented || event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
    const anchor = (event.target as HTMLElement).closest("a");
    if (!anchor || anchor.target || !anchor.hasAttribute("data-live")) return;
    const url = new URL(anchor.href);
    if (url.origin !== window.location.origin) return;
    event.preventDefault();
    fallback.current = (anchor.dataset.fallback ?? "").split(",").filter(Boolean);
    go(url.pathname);
  };

  const base = target?.base ?? "";
  return (
    <div onClick={onClick}>
      {view.kind === "page" && target?.link ? (
        <PageFor data={view.data} base={base} />
      ) : view.kind === "off" ? (
        <OffView index={view.index} base={base} />
      ) : view.kind === "preparing" ? (
        <PreparingView base={base} />
      ) : view.kind === "not_found" ? (
        <NotFoundView base={base} />
      ) : view.kind === "busy" || view.kind === "offline" ? (
        <OffView index={null} base={base} problem={view.kind} />
      ) : (
        <>
          <Band base={base} builtAt={null}>
            <p className="py-16 text-[15px] text-[#9FB0CC]" role="status">
              Loading the latest figures…
            </p>
          </Band>
          <Footer />
        </>
      )}
    </div>
  );
}

function PageFor({ data, base }: { data: LiveEnvelope; base: string }) {
  const page = data.page;
  if (page.kind === "unit") return <UnitView data={data} unit={page} base={base} />;
  if (page.kind === "ward") return <WardView data={data} ward={page} base={base} />;
  return <AreaView data={data} area={page} base={base} />;
}
