"use client";

import { useParams, usePathname, useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { useElectionDays } from "@/components/election-picker";
import { Notice } from "@/components/ui";
import { api } from "@/lib/api/client";
import {
  areaApiPath,
  areaSub,
  BASE,
  dayChoice,
  displayName,
  onPath,
  parseRoute,
  parseShow,
  routeFor,
  unitApiPath,
  withQuery,
  type AreaAnswer,
  type Check,
  type Level,
  type Status,
  type UnitAnswer,
} from "@/lib/inec-comparison/comparison";
import type { ResultsDay } from "@/lib/results/national";
import { usePolled } from "@/lib/results/use-summary";
import { AreaBody } from "./area-view";
import { Crumbs, Heading } from "./parts";
import { UnitBody, unitSub } from "./unit-view";

/** The area pages refresh with the room's other screens; the answer is cached on the server. */
const REFRESH_MS = 15_000;

export function InecComparisonPage() {
  const params = useParams<{ path?: string[] }>();
  const route = parseRoute(params.path);
  const search = useSearchParams();
  const router = useRouter();
  const pathname = usePathname();
  const asked = search.get("election");
  const show = parseShow(search.get("show"));
  const days = useElectionDays(asked);
  const electionId = days.tab?.id ?? asked;
  const ready = days.days !== null || days.error !== null;

  const setQuery = (patch: { election?: string; show?: Status | null }) => {
    const path = withQuery(pathname, { election: patch.election ?? electionId, show: patch.show === undefined ? show : patch.show });
    router.replace(path, { scroll: false });
  };

  if (!route) {
    return <Notice tone="error">This address does not name a place in the INEC comparison.</Notice>;
  }
  // Another election tab: stay on this area if that election drills through
  // its level (each election has its own path), else start at Nigeria.
  const pick = (id: string) => {
    const type = days.day?.elections.find((t) => t.id === id)?.type;
    if (route.kind === "area" && !onPath(type, route.level)) {
      router.replace(withQuery(BASE, { election: id, show }), { scroll: false });
      return;
    }
    setQuery({ election: id });
  };
  // Another election day: its first election, at Nigeria (from an area or a unit page).
  const pickDay = (d: ResultsDay) => {
    const choice = dayChoice(d, show);
    if (choice) router.replace(choice.path, { scroll: false });
  };
  const common = { electionId, ready, show, days: days.days, day: days.day, onPick: pick, onPickDay: pickDay };
  return route.kind === "unit" ? (
    <UnitPage code={route.code} {...common} />
  ) : (
    <AreaPage level={route.level} code={route.code} within={route.within} {...common} onShow={(s) => setQuery({ show: s })} />
  );
}

interface Common {
  electionId: string | null;
  ready: boolean;
  show: Status | null;
  /** The election days the picker lists (archived ones left out, as on Results). */
  days: ResultsDay[] | null;
  day: ResultsDay | null;
  onPick: (id: string) => void;
  onPickDay: (day: ResultsDay) => void;
}

function AreaPage({
  level,
  code,
  within,
  electionId,
  ready,
  show,
  days,
  day,
  onPick,
  onPickDay,
  onShow,
}: Common & { level: Level; code: string | null; within: string | null; onShow: (s: Status | null) => void }) {
  const router = useRouter();
  const polled = usePolled<AreaAnswer>(ready ? areaApiPath(electionId, level, code, within) : null, undefined, REFRESH_MS);
  const a = polled.data;
  // A press's answer, until the next refresh brings the server's own.
  const [pressed, setPressed] = useState<{ for: AreaAnswer | null; check: Check } | null>(null);
  const check = pressed && pressed.for === a ? pressed.check : (a?.check ?? null);

  // A coordinator lands on their own area: show its address.
  useEffect(() => {
    if (a?.moved_home)
      router.replace(withQuery(routeFor(a.area.level, a.area.code, a.area.within), { election: electionId, show }), { scroll: false });
  }, [a, router, electionId, show]);

  return (
    <div className="flex flex-col gap-5">
      {a ? <Crumbs crumbs={a.crumbs} election={electionId} show={show} /> : null}
      <Heading
        title={a ? displayName(a.area.level, a.area.name) : level === "nigeria" ? "Nigeria" : ""}
        sub={a ? areaSub(a) : ""}
        days={days}
        day={day}
        electionId={electionId}
        onPick={onPick}
        onPickDay={onPickDay}
        check={check}
        onChecked={(c) => setPressed({ for: a, check: c })}
      />
      {polled.error && !a ? <Notice tone="error">Could not load the comparison: {polled.error}</Notice> : null}
      {!a && !polled.error ? <p role="status" className="m-0 text-ink-muted">Loading the comparison…</p> : null}
      {a ? (
        <AreaBody key={`${a.area.level}:${a.area.within ?? ""}:${a.area.code ?? ""}`} a={a} election={electionId} show={show} onShow={onShow} />
      ) : null}
    </div>
  );
}

function UnitPage({ code, electionId, ready, show, days, day, onPick, onPickDay }: Common & { code: string }) {
  // Loaded once (and after an action), not polled: every load hands out short-lived,
  // audited links to the two photos.
  // Kept per address, so moving to another unit never shows the previous one.
  const [got, setGot] = useState<{ path: string; data: UnitAnswer | null; error: string | null } | null>(null);
  const [pressed, setPressed] = useState<{ for: UnitAnswer; check: Check } | null>(null);
  const path = ready ? unitApiPath(code, electionId) : null;
  const load = useCallback(() => {
    if (!path) return;
    api<UnitAnswer>(path).then(
      (data) => setGot({ path, data, error: null }),
      (e: unknown) => setGot((g) => ({ path, data: g?.path === path ? g.data : null, error: e instanceof Error ? e.message : String(e) })),
    );
  }, [path]);
  useEffect(load, [load]);
  const u = got?.path === path ? got.data : null;
  const error = got?.path === path ? got.error : null;
  const check = pressed && u && pressed.for === u ? pressed.check : (u?.check ?? null);

  return (
    <div className="flex flex-col gap-5">
      {u ? <Crumbs crumbs={u.crumbs} election={electionId} show={show} /> : null}
      <Heading
        title={u?.polling_unit.code ?? code}
        titleMono
        sub={u ? unitSub(u) : ""}
        days={days}
        day={day}
        electionId={electionId}
        onPick={onPick}
        onPickDay={onPickDay}
        check={check}
        onChecked={(c) => u && setPressed({ for: u, check: c })}
      />
      {error && !u ? <Notice tone="error">Could not load this polling unit: {error}</Notice> : null}
      {!u && !error ? <p role="status" className="m-0 text-ink-muted">Loading the polling unit…</p> : null}
      {u ? <UnitBody u={u} election={electionId} show={show} onChanged={load} /> : null}
    </div>
  );
}
