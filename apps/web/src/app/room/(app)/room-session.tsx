"use client";

import { usePathname, useRouter, useSearchParams } from "next/navigation";
import { SAMPLE_DATA_ALLOWED } from "@/lib/config/sample";
import { createContext, use, useEffect, useState, type ReactNode } from "react";
import { CallOutcomePanel, CallProvider } from "@/components/agent-call";
import { DangerBanner } from "@/components/danger-banner";
import { QueueLine } from "@/components/queue-line";
import { seesQueue } from "@/lib/system/queue";
import { QuickFind } from "@/components/quick-find";
import { VoiceCall } from "@/components/voice-call";
import { SmsAlertBanner } from "@/components/sms-status";
import { RoomFrame, TopFrame } from "@/components/room-frame";
import { Notice } from "@/components/ui";
import { api, isSignedOut } from "@/lib/api/client";
import { useSignOut } from "@/lib/api/sign-out";
import type { Me } from "@/lib/api/types";
import { ROOM_LOGIN } from "@/lib/auth/routes";
import { canCall } from "@/lib/calls/calls";
import { legalMayOpen, type EscalationList } from "@/lib/inec/inec";
import { EXEC_HOME, executiveMayOpen } from "@/lib/executive/executive";
import { ExecutiveFrame } from "@/components/executive-frame";
import { menuFor } from "@/lib/room/menu";
import { ELECTIONS_CHANGED, headerElection, shownTestElection, type StaffElection } from "@/lib/results/elections";
import { areaName } from "@/lib/format/area";

const MeContext = createContext<Me | null>(null);

/** The signed-in staff member. Only use inside <RoomSession>. */
export function useMe(): Me {
  const me = use(MeContext);
  if (!me) throw new Error("useMe must be used inside RoomSession");
  return me;
}

export const ROLE_LABEL: Record<Me["role"], string> = {
  agent: "Agent",
  coordinator: "Coordinator",
  admin: "Admin",
  super_admin: "Super admin",
  legal: "Legal",
  executive: "Executive",
};

/** The area this person can see. The API enforces it on every request. */
export function scopeLabel(me: Me): string {
  if (me.role === "executive") return me.exec_scope ?? "";
  if (!me.scope) return "Whole country";
  return me.scope.level === "ward"
    ? `${areaName(me.scope.name)} ward, ${areaName(me.scope.lga_name)}`
    : `${areaName(me.scope.name)} LGA`;
}

/** Loads the signed-in staff member and frames every situation-room page. */
export function RoomSession({ children }: { children: ReactNode }) {
  const router = useRouter();
  const pathname = usePathname();
  const [me, setMe] = useState<Me | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    api<Me>("/auth/me")
      .then((user) => {
        if (user.role === "agent") router.replace("/agent");
        else setMe(user);
      })
      .catch((e: unknown) => {
        if (isSignedOut(e)) router.replace(ROOM_LOGIN);
        else setError(e instanceof Error ? e.message : String(e));
      });
  }, [router]);

  const { signOut, signingOut } = useSignOut(ROOM_LOGIN);
  const isLegal = me?.role === "legal";
  const isExec = me?.role === "executive";
  const blocked = (isLegal && !legalMayOpen(pathname)) || (isExec && !executiveMayOpen(pathname));

  useEffect(() => {
    // The legal team's home is the legal desk; executives see only their
    // dashboard (spec 8.24). Other room pages are not theirs.
    if (blocked) router.replace(isExec ? EXEC_HOME : "/room/legal");
  }, [blocked, isExec, router]);

  // The header names the current election (set by an admin), not a fixed label.
  const [elections, setElections] = useState<StaffElection[] | null>(null);
  useEffect(() => {
    if (!me || me.role === "executive") return;
    let stop = false;
    const load = () =>
      api<StaffElection[]>("/elections").then(
        (list) => !stop && setElections(list),
        () => undefined, // the header just leaves the line out
      );
    void load();
    const timer = setInterval(load, 300_000);
    // "Make current" on the Elections screen: show the new current election at once.
    const changed = () => void load();
    window.addEventListener(ELECTIONS_CHANGED, changed);
    return () => {
      stop = true;
      clearInterval(timer);
      window.removeEventListener(ELECTIONS_CHANGED, changed);
    };
  }, [me]);

  // Open "act now" escalations: a count on Escalations / Legal desk.
  const [actNow, setActNow] = useState<number | undefined>(undefined);
  useEffect(() => {
    if (!me || me.role === "executive") return;
    let stop = false;
    const load = () =>
      api<EscalationList>("/inec/escalations?show=act_now").then(
        (list) => !stop && setActNow(list.counts.act_now),
        () => undefined,
      );
    void load();
    const timer = setInterval(load, 60_000);
    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, [me]);

  // Open danger alerts nobody has taken: a count on Incidents (the banner polls them).
  const [danger, setDanger] = useState<number | undefined>(undefined);

  // A test election on screen (?election=): TEST in the top bar and the amber strip on every room screen.
  const params = useSearchParams();
  const test = shownTestElection(elections, params.get("election"))?.label ?? null;

  const scopeText = me ? scopeLabel(me) : "";
  const groups = me && me.role !== "agent" ? menuFor(me.role, { demo: SAMPLE_DATA_ALLOWED }) : [];

  const note = isLegal
    ? "Legal team: you see escalations, comparisons and evidence. You cannot change results or agents."
    : "All figures are agent-reported or read from INEC's images. Neither is an official result.";
  const account = me
    ? { name: me.full_name, detail: `${ROLE_LABEL[me.role]} · ${scopeText}`, signingOut, onSignOut: () => void signOut() }
    : null;
  const body = (
    <>
      {error ? <Notice tone="error">{error}</Notice> : null}
      {me && !blocked ? (
        <MeContext value={me}>
          <DangerBanner onCount={setDanger} />
          {me.role === "super_admin" ? <SmsAlertBanner /> : null}
          {seesQueue(me.role) ? <QueueLine /> : null}
          {children}
          <CallOutcomePanel />
        </MeContext>
      ) : error ? null : (
        <p role="status" className="text-[15px] text-ink-muted">
          Loading…
        </p>
      )}
    </>
  );

  if (isExec) {
    // Executives: one read-only page, no menu, none of the room's banners (spec 8.24).
    return (
      <ExecutiveFrame account={account}>
        {error ? <div className="p-4"><Notice tone="error">{error}</Notice></div> : null}
        {me && !blocked ? (
          <MeContext value={me}>{children}</MeContext>
        ) : error ? null : (
          <p role="status" className="p-4 text-[15px] text-[#5b6576]">Loading…</p>
        )}
      </ExecutiveFrame>
    );
  }

  if (usesTopBar(pathname)) {
    // The Overview and State pages (approved boards 16 and 17): sections in an indigo top bar.
    return (
      <CallProvider>
        <TopFrame groups={groups} badges={{ act_now: actNow, danger }} note={note} account={account} test={test}>
          <main id="main-content" className="flex min-w-0 flex-1 flex-col gap-5 px-4 pb-9 pt-5 md:px-7">
            {body}
          </main>
        </TopFrame>
      </CallProvider>
    );
  }

  return (
    // One "How did the call go?" panel for every Call button in the room.
    <CallProvider>
    <RoomFrame
      election={headerElection(elections)}
      test={test}
      // Coordinators, admins and super admins; never the legal team.
      search={me && canCall(me.role) ? (
        <span className="flex items-center gap-2">
          <QuickFind />
          <VoiceCall shortcuts />
        </span>
      ) : null}
      groups={groups}
      badges={{ act_now: actNow, danger }}
      note={
        isLegal
          ? "Legal team: you see escalations, comparisons and evidence. You cannot change results or agents."
          : "All figures are agent-reported or read from INEC's images. Neither is an official result."
      }
      account={
        me
          ? { name: me.full_name, detail: `${ROLE_LABEL[me.role]} · ${scopeText}`, signingOut, onSignOut: () => void signOut() }
          : null
      }
    >
      <main id="main-content" className="flex flex-1 flex-col gap-5 px-4 pb-10 pt-6 md:px-8">
        {error ? <Notice tone="error">{error}</Notice> : null}
        {me && !blocked ? (
          <MeContext value={me}>
            <DangerBanner onCount={setDanger} />
            {me.role === "super_admin" ? <SmsAlertBanner /> : null}
            {seesQueue(me.role) ? <QueueLine /> : null}
            {children}
            <CallOutcomePanel />
          </MeContext>
        ) : error ? null : (
          <p role="status" className="text-[15px] text-ink-muted">
            Loading…
          </p>
        )}
      </main>
    </RoomFrame>
    </CallProvider>
  );
}

/** Pages on the top-bar frame: the Overview and the State pages. */
export function usesTopBar(pathname: string): boolean {
  return pathname === "/room/overview" || pathname.startsWith("/room/states/");
}
