"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import { Badge } from "@/components/ui";
import { api } from "@/lib/api/client";
import type { Agent, Area, Page } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format/number";
import { useMe } from "../room-session";
import { AgentListsPanel } from "./agent-lists-panel";
import { PollingUnitsPanel } from "./polling-units-panel";

type Tab = "pus" | "agents";

interface Counts {
  pus: number;
  assigned: number;
  agents: number;
  lgas: number;
}

export function SetupView() {
  const me = useMe();
  const isAdmin = me.role === "admin" || me.role === "super_admin";
  // The tab is in the URL (?tab=agents), so the side menu can open either one.
  const params = useSearchParams();
  const router = useRouter();
  const asked = params.get("tab");
  const tab: Tab = asked === "agents" ? "agents" : "pus";
  const setTab = (t: Tab) => router.replace(`/room/setup?tab=${t}`);
  // Coordinators see agents on the Agents screen; Setup is the admins'.
  useEffect(() => {
    if (!isAdmin) router.replace("/room/agents");
  }, [isAdmin, router]);
  const [counts, setCounts] = useState<Counts | null>(null);
  const [version, setVersion] = useState(0);
  const refresh = useCallback(() => setVersion((v) => v + 1), []);

  useEffect(() => {
    Promise.all([api<Area[]>("/lgas"), api<Page<Agent>>("/agents?limit=1")])
      .then(([lgas, agents]) =>
        setCounts({
          pus: lgas.reduce((n, l) => n + l.polling_units, 0),
          assigned: lgas.reduce((n, l) => n + l.assigned, 0),
          agents: agents.total,
          lgas: lgas.length,
        }),
      )
      .catch(() => setCounts(null));
  }, [version]);

  const tabs: Array<[Tab, string]> = [
    ["pus", "Polling units"],
    ["agents", "Agent lists"],
  ];

  const without = counts ? counts.pus - counts.assigned : 0;

  return (
    <>
      <section className="flex flex-col gap-1">
        <span className="text-[13px] font-bold uppercase tracking-[0.6px] text-ink-muted">Setup</span>
        <h1 className="text-[28px] font-extrabold leading-tight tracking-[-1px] md:text-[34px]">
          Get the election ready
        </h1>
      </section>

      <section
        aria-label="Setup progress"
        className="flex flex-wrap rounded-[14px] border border-line bg-surface"
      >
        <Progress
          label="Polling units"
          value={counts ? formatCount(counts.pus) : "—"}
          status={
            counts && counts.pus > 0 ? (
              <Badge tone="ok">{formatCount(counts.lgas)} LGAs</Badge>
            ) : (
              <Badge tone="warning">Not imported</Badge>
            )
          }
        />
        <Progress
          label="Agents"
          value={counts ? formatCount(counts.agents) : "—"}
          status={
            counts && counts.agents > 0 ? (
              <Badge tone="ok">Imported</Badge>
            ) : (
              <Badge tone="warning">None yet</Badge>
            )
          }
        />
        <Progress
          label="Polling units with an agent"
          value={counts ? formatCount(counts.assigned) : "—"}
          status={
            counts && counts.pus > 0 && without === 0 ? (
              <Badge tone="ok">All covered</Badge>
            ) : (
              <Badge tone="warning">{formatCount(without)} without</Badge>
            )
          }
        />
      </section>

      <div role="tablist" aria-label="Setup sections" className="flex flex-wrap gap-2">
        {tabs.map(([key, label]) => {
          const on = tab === key;
          return (
            <button
              key={key}
              type="button"
              role="tab"
              aria-selected={on}
              onClick={() => setTab(key)}
              className={cn(
                "min-h-11 rounded-full px-[18px] text-[15px] font-bold",
                on ? "border-2 border-ink bg-ink text-canvas" : "border-[1.5px] border-line bg-surface text-ink",
              )}
            >
              {label}
            </button>
          );
        })}
      </div>

      {tab === "pus" && isAdmin ? <PollingUnitsPanel onImported={refresh} /> : null}
      {tab === "agents" && isAdmin ? <AgentListsPanel onChanged={refresh} /> : null}
    </>
  );
}

function Progress({
  label,
  value,
  status,
}: {
  label: string;
  value: string;
  status: React.ReactNode;
}) {
  return (
    <div className="flex flex-[1_1_200px] flex-col gap-1.5 border-r border-line-soft px-[18px] py-3.5 last:border-r-0">
      <span className="text-[13px] font-bold text-ink-muted">{label}</span>
      <span className="font-mono text-xl font-semibold">{value}</span>
      <span>{status}</span>
    </div>
  );
}
