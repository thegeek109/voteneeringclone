"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";
import { VoteneeringMark } from "@/components/brand";
import { TEST_NOTICE, TestBadge } from "@/components/test-election";
import { MapKey, NigeriaMap } from "@/components/situation/nigeria-map";
import { AttentionList, DotMatrix, PartyChartView, TimeBars } from "@/components/situation/parts";
import { api, isSignedOut } from "@/lib/api/client";
import type { Me } from "@/lib/api/types";
import { ROOM_LOGIN } from "@/lib/auth/routes";
import { pickDay, pickElection, type ResultsDay } from "@/lib/results/national";
import { usePolled } from "@/lib/results/use-summary";
import { dayText, heroOf, lagosClock, metricWords, rotateSeconds, situationPath, type Situation } from "@/lib/situation/situation";

const W = 1920;
const H = 1080;
const REFRESH_MS = 15_000;

/**
 * The wall screen (approved boards 18 and 19): full screen, no navigation,
 * dark, large type, refreshed every 15 seconds. Presidential unless
 * ?election= names another; ?rotate=<seconds> cycles through the day's
 * elections (off unless set). Drawn at 1920×1080 and scaled to the screen.
 */
export function WallView() {
  const router = useRouter();
  const params = useSearchParams();
  const [me, setMe] = useState<Me | null>(null);
  const [authError, setAuthError] = useState<string | null>(null);

  useEffect(() => {
    api<Me>("/auth/me").then(
      (user) => (user.role === "agent" || user.role === "legal" || user.role === "executive" ? router.replace("/room") : setMe(user)),
      (e: unknown) => (isSignedOut(e) ? router.replace(ROOM_LOGIN) : setAuthError(e instanceof Error ? e.message : String(e))),
    );
  }, [router]);

  const days = usePolled<ResultsDay[]>(me ? "/results/days" : null, undefined, 300_000);
  const asked = params.get("election");
  const rotate = rotateSeconds(params.get("rotate"));
  const [turn, setTurn] = useState(0);
  useEffect(() => {
    if (!rotate) return;
    const t = setInterval(() => setTurn((n) => n + 1), rotate * 1000);
    return () => clearInterval(t);
  }, [rotate]);

  const day = days.data ? pickDay(days.data, asked) : null;
  // Presidential by default; ?election= picks another; rotation steps through the day's elections.
  const presidential = day?.elections.find((e) => e.type === "presidential") ?? null;
  const base = (asked ? pickElection(day, asked) : presidential ?? pickElection(day, null)) ?? null;
  const list = day?.elections ?? [];
  const election = rotate && list.length > 1 && base ? list[(list.indexOf(base) + turn) % list.length] : base;
  const polled = usePolled<Situation>(me && days.data ? situationPath(election?.id ?? null) : null, undefined, REFRESH_MS);

  const scale = useFit();
  return (
    <div data-theme="dark" className="fixed inset-0 overflow-hidden bg-sr-wall text-white">
      <div style={{ width: W, height: H, transform: `scale(${scale})`, transformOrigin: "top left" }} className="flex flex-col">
        {authError ? <p className="m-10 text-2xl">Could not sign in: {authError}</p> : null}
        {polled.data ? <Wall s={polled.data} error={polled.error} rotating={Boolean(rotate)} /> : !authError ? (
          <p role="status" className="m-10 text-2xl text-sr-stage-muted">{polled.error ? `Could not load: ${polled.error}` : "Loading the situation…"}</p>
        ) : null}
      </div>
    </div>
  );
}

function useFit(): number {
  const [scale, setScale] = useState(1);
  useEffect(() => {
    const fit = () => setScale(Math.min(window.innerWidth / W, window.innerHeight / H));
    fit();
    window.addEventListener("resize", fit);
    return () => window.removeEventListener("resize", fit);
  }, []);
  return scale;
}

function Wall({ s, error, rotating }: { s: Situation; error: string | null; rotating: boolean }) {
  const evening = s.phase.evening;
  const metric = evening ? "reported" : "arrived";
  const hero = heroOf(s);
  const stages = evening ? s.stages.evening : s.stages.morning;
  return (
    <>
      <div aria-hidden="true" className="h-1 flex-none bg-sr-accent" />
      {s.election.is_test ? (
        // A test election on the wall: nobody in the room may take it for the real one.
        <div role="status" className="flex h-[44px] flex-none items-center gap-4 bg-amber-300 px-10 text-[20px] text-amber-950">
          <span className="rounded-md border-2 border-amber-950 px-2 font-mono text-[16px] font-bold tracking-[0.08em]">TEST</span>
          <strong>Test election</strong>
          <span>{TEST_NOTICE}</span>
        </div>
      ) : null}
      <header className="flex h-[84px] flex-none items-center gap-5 border-b border-sr-stage-track px-10">
        <VoteneeringMark onNavy size={36} label="Voteneering" />
        <span className="font-display text-[26px]">Situation Room</span>
        <span aria-hidden="true" className="h-9 w-px bg-sr-stage-control" />
        {s.election.is_test ? <TestBadge onDark className="text-[18px]" /> : null}
        <h1 className="m-0 font-display text-[30px]">{s.election.name}</h1>
        <span className="text-xl text-sr-stage-muted">{dayText(s.election.date)}</span>
        {rotating ? <span className="text-base text-sr-stage-muted">· rotating</span> : null}
        <div className="flex-1" />
        <span aria-hidden="true" className="size-3.5 rounded-full bg-sr-live" />
        <span className="text-2xl font-bold">{s.phase.label}</span>
        <span className="ml-4 font-mono text-[44px] font-medium">{lagosClock(s.now)}</span>
      </header>
      <div className="grid min-h-0 flex-1 grid-cols-[500px_minmax(0,1fr)_520px]">
        <section aria-label="National picture" className="flex min-h-0 flex-col gap-5 border-r border-sr-stage-track pb-6 pl-10 pr-9 pt-6">
          <div>
            <div className="font-display text-[170px] leading-[0.9]">{hero.value}</div>
            <div className="mt-3.5 text-[26px] font-bold leading-tight">{hero.line}</div>
            <div className="mt-2 font-mono text-lg text-sr-stage-muted">{hero.sub}</div>
          </div>
          <DotMatrix stages={stages} total={s.totals.polling_units} wall />
          <div className="mt-auto">
            <TimeBars t={s.timeline} wall onStage />
          </div>
        </section>
        <section aria-label="Map of Nigeria" className="relative flex min-h-0 flex-col px-6 pb-3 pt-12">
          <NigeriaMap rows={s.children} metric={metric} selected={null} asList={false} big fill className="min-h-0 flex-1" />
          <MapKey metric={metric} className="absolute bottom-5 left-8 flex-col items-start gap-2 text-[17px]" />
          <div className="absolute right-7 top-3.5 text-[17px] text-sr-stage-muted">Coloured by the share {metricWords(metric)}</div>
        </section>
        <aside className="flex min-h-0 flex-col gap-5 overflow-hidden border-l border-sr-stage-track pb-6 pl-9 pr-10 pt-6 [--sr-head:#ffffff] [--sr-ink:#ffffff] [--sr-line:#1c2a63] [--sr-muted:#b4c0f0]">
          <AttentionList items={s.attention.slice(0, 3)} total={s.attention.length} empty="Nothing needs attention right now." wall />
          <PartyChartView s={s} wall />
          <p className="m-0 mt-auto text-[15px] leading-snug text-sr-stage-muted">
            Every figure is reported by Voteneering agents. None is an official INEC result. Each polling unit counted once.
            Updated {lagosClock(s.generated_at)}
            {error ? " · could not refresh, showing the last figures" : ""}.
          </p>
        </aside>
      </div>
    </>
  );
}
