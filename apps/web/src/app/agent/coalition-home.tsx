"use client";

import Link from "next/link";
import { AgentShell } from "@/components/agent-shell";
import { CallRoom, useRoomPhone } from "@/components/call-room";
import { IncidentLinks } from "@/components/incident-links";
import { Button, buttonClass, Notice } from "@/components/ui";
import { daySubtitle, ElectionTabs } from "@/app/agent/forms/form-parts";
import type { Me } from "@/lib/api/types";
import { coalitionHeading, coalitionSheetsLine, type CoalitionHome as Home } from "@/lib/election-day/coalition";
import { FORMS_PATH, onlyForm, todaysForms } from "@/lib/election-day/day";
import type { ElectionDayState } from "@/lib/election-day/use-election-day";
import { areaName } from "@/lib/format/area";

/**
 * A ward or local government coalition agent's home: their area for the
 * election day, then one collation sheet (EC8B / EC8C) per election of the
 * day with their level. No check-in. One primary action.
 */
export function CoalitionHome({
  me,
  home,
  day,
  signOut,
  signingOut,
}: {
  me: Me;
  home: Home;
  day: ElectionDayState;
  signOut: () => void;
  signingOut: boolean;
}) {
  const roomPhone = useRoomPhone();
  const area = home.area;
  const today = home.in_progress && area !== null && day.forms.length > 0;
  const only = today ? onlyForm(day.forms) : null;
  const mine = today ? todaysForms(day.forms) : [];
  const noun = area?.level === "lga" ? "local government" : "ward";

  return (
    <AgentShell
      subtitle={daySubtitle(day)}
      headerExtra={
        <div className="flex flex-col gap-1">
          <span className="text-[13px] text-on-navy-muted">Hello, {me.full_name.split(" ")[0]}</span>
          <h1 className="text-2xl font-bold leading-tight tracking-[-0.5px]">{coalitionHeading(home)}</h1>
          <span className="text-[15px] font-semibold">
            {home.type_label}
            {area ? ` · ${area.form}` : ""}
          </span>
        </div>
      }
      footer={
        <>
          {today && only ? (
            <Link href={only.href} className={buttonClass("primary", "agent")}>
              {only.sent || only.onPhone ? `${only.title} sheet: ${only.label}` : `Send the ${only.title} ${area!.form}`}
            </Link>
          ) : null}
          {today && !only ? (
            <Link href={FORMS_PATH} className={buttonClass("primary", "agent")}>
              Today&apos;s sheets · {day.progress.text}
            </Link>
          ) : null}
          <p className="text-center text-[13px] text-ink-muted">
            Signed in as <strong className="font-semibold text-ink">{me.full_name}</strong>
          </p>
          <Button variant="secondary" size="agent" onClick={() => void signOut()} disabled={signingOut}>
            {signingOut ? "Signing out…" : "Sign out"}
          </Button>
        </>
      }
    >
      {area ? (
        <>
          <section
            aria-label={`Your ${noun}`}
            className="grid grid-cols-2 gap-x-4 gap-y-3 rounded-[14px] border border-line bg-surface px-4 py-3.5"
          >
            <Detail label={area.level === "lga" ? "LGA code" : "Ward code"} value={area.code} mono />
            <Detail label="Sheet" value={`${area.form_title} (${area.form})`} />
            {area.level === "ward" ? <Detail label="Ward" value={areaName(area.name)} /> : null}
            <Detail label="LGA" value={areaName(area.lga_name)} />
            <Detail label="State" value={areaName(area.state_name)} />
            {home.election_day_label ? (
              <div className="col-span-2">
                <Detail
                  label={home.in_progress ? "Election day (today)" : "Your next election day"}
                  value={home.election_day_label}
                />
              </div>
            ) : null}
          </section>
          {today ? (
            <Notice tone="ok">
              <strong>{coalitionSheetsLine(area, mine.map((f) => f.title))}</strong> Photograph each sheet once it is
              signed, then type its totals.
            </Notice>
          ) : null}
          {today && !only ? <ElectionTabs forms={day.forms} /> : null}
          {home.in_progress && day.day && day.forms.length === 0 && !day.loading ? (
            <Notice tone="info">
              <strong>No sheet for you today.</strong> Your {noun} has no {area.form} to send on this day.
            </Notice>
          ) : null}
          {home.in_progress && day.day ? <IncidentLinks /> : null}
          {!home.in_progress ? (
            <Notice tone="warning">
              <strong>Sending collation sheets opens on election day.</strong> You will see them here.
            </Notice>
          ) : null}
          <p className="text-sm leading-snug text-ink-secondary">
            Wrong {noun}? <CallRoom phone={roomPhone} />
          </p>
        </>
      ) : (
        <Notice tone="warning">
          <strong>{notListedText(home.message)}</strong> <CallRoom phone={roomPhone} />
        </Notice>
      )}
    </AgentShell>
  );
}

function notListedText(message: string | null): string {
  const text = (message ?? "").replace(/\s*Call the situation room\.?\s*$/, "").trim();
  return text || "You have not been given a ward or local government yet.";
}

function Detail({ label, value, mono = false }: { label: string; value: string; mono?: boolean }) {
  return (
    <div className="flex flex-col gap-0.5">
      <span className="text-xs text-ink-muted">{label}</span>
      <span className={mono ? "whitespace-nowrap font-mono text-[15px] font-semibold" : "text-[15px] font-semibold"}>
        {value}
      </span>
    </div>
  );
}
