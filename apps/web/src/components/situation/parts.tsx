"use client";

import Link from "next/link";
import type { ReactNode } from "react";
import { cn } from "@/lib/cn";
import {
  ageText,
  dotCells,
  dotUnit,
  fmt,
  hemicyclePositions,
  lagosClock,
  partyChart,
  partyToken,
  timelineNote,
  type AttentionItem,
  type Situation,
  type Stage,
} from "@/lib/situation/situation";

/* Shared pieces of the Overview, State pages and the Wall screen. Colours are
   theme tokens (globals.css, "Situation picture"); every status has text. */

const STAGE_BG = ["bg-sr-step-4", "bg-sr-step-3", "bg-sr-step-2", ""];
const PARTY_BG: Record<string, string> = {
  "party-pdp": "bg-party-pdp",
  "party-apc": "bg-party-apc",
  "party-adc": "bg-party-adc",
  "party-lp": "bg-party-lp",
  "party-ndc": "bg-party-ndc",
  "party-others": "bg-party-others",
  "party-extra-0": "bg-party-extra-0",
  "party-extra-1": "bg-party-extra-1",
  "party-extra-2": "bg-party-extra-2",
  "party-extra-3": "bg-party-extra-3",
  "sr-tied": "bg-sr-tied",
};

function stageSwatch(i: number, last: boolean) {
  return last ? "border border-sr-dot-empty bg-transparent" : STAGE_BG[i];
}

/** 200 squares, each about total/200 polling units, by stage; the legend gives the exact counts. */
export function DotMatrix({ stages, total, wall = false }: { stages: Stage[]; total: number; wall?: boolean }) {
  const cells = dotCells(stages);
  const last = stages.length - 1;
  const aria = stages.map((s) => `${s.label}: ${fmt(s.count)}`).join(", ");
  return (
    <div>
      <div role="img" aria-label={`Polling units by stage. ${aria}.`} className={cn("grid grid-cols-[repeat(20,minmax(0,1fr))]", wall ? "gap-1" : "gap-[3px]")}>
        {cells.map((i, n) => (
          <span key={n} className={cn("block aspect-square rounded-[2px]", stageSwatch(i, i === last))} />
        ))}
      </div>
      <ul className={cn("m-0 mt-3 flex list-none flex-col p-0", wall ? "gap-2 text-[19px]" : "gap-1.5 text-sm")}>
        {stages.map((s, i) => (
          <li key={s.key} className="flex items-center gap-2.5">
            <span aria-hidden="true" className={cn("flex-none rounded-[3px]", wall ? "size-4" : "size-3", stageSwatch(i, i === last))} />
            <span className="flex-1">{s.label}</span>
            <span className="font-mono font-medium">{fmt(s.count)}</span>
          </li>
        ))}
      </ul>
      {!wall ? <p className="m-0 mt-2 text-xs text-sr-stage-muted">Each square is about {dotUnit(total)} polling units.</p> : null}
    </div>
  );
}

/** Seats leading (constituency elections) or the share of valid votes (presidential), as a 100-dot half circle. */
export function PartyChartView({ s, wall = false, onStage = false, wide = false }: { s: Situation; wall?: boolean; onStage?: boolean; wide?: boolean }) {
  const chart = partyChart(s);
  const pos = hemicyclePositions();
  const muted = onStage ? "text-sr-stage-muted" : "text-sr-muted";
  const line = onStage ? "border-sr-stage-line" : "border-sr-line";
  const head = onStage ? "text-sr-stage-ink" : "text-sr-head";
  const tokenOf = (code: string) =>
    code === "TIED" ? "sr-tied" : partyToken(code, s.parties.findIndex((x) => x.code === code));
  return (
    <section aria-label={chart.title}>
      <div className={cn("flex items-baseline justify-between gap-2.5 border-b-2 pb-2.5", onStage ? "border-sr-stage-line" : "border-sr-head")}>
        <h2 className={cn("m-0 font-extrabold", head, wall ? "text-[26px]" : "text-xl")}>{chart.title}</h2>
        <span className={cn(muted, wall ? "text-lg" : "text-[13px]")}>{chart.note}</span>
      </div>
      {chart.waiting ? (
        <p className={cn("m-0 mt-2 font-semibold", onStage ? "text-sr-stage-ink" : "text-st-flag-fg", wall ? "text-lg" : "text-[14px]")}>
          {chart.waiting}, not counted yet.{" "}
          {!wall ? (
            <Link href={`/room/flags?election=${s.election.id}`} className="font-bold underline underline-offset-2">
              Review them
            </Link>
          ) : null}
        </p>
      ) : null}
      {chart.empty ? (
        <p className={cn("m-0 py-4 font-semibold", head, wall ? "text-[22px]" : "text-base")}>{chart.empty}</p>
      ) : (
        <div className={cn(wide && "md:grid md:grid-cols-[minmax(0,380px)_minmax(0,1fr)] md:items-center md:gap-8")}>
          <div>
          <div
            role="img"
            aria-label={`${chart.title}: ${chart.rows.map((r) => `${r.name} ${fmt(r.value)}${r.partial ? ` and ${fmt(r.partial)} on partial results` : ""}`).join(", ")}. ${chart.main} ${chart.sub}.${chart.partial ? ` ${chart.partial}.` : ""}`}
            className={cn("relative mx-auto mb-1.5 mt-4 aspect-[380/200] w-full", wall ? "max-w-[340px]" : "max-w-[380px]")}
          >
            {pos.map((p, i) => {
              const raw = chart.dots[i];
              const light = raw.endsWith("~");
              const token = raw ? tokenOf(light ? raw.slice(0, -1) : raw) : "";
              return (
                <span
                  key={i}
                  className={cn(
                    "absolute rounded-full",
                    token ? PARTY_BG[token] : cn("border-[1.5px]", onStage ? "border-sr-off-line" : "border-sr-hemi-empty"),
                    light && "opacity-35",
                  )}
                  style={{ left: `${p.x}%`, top: `${p.y}%`, width: `${p.size}%`, height: `${(p.size * 380) / 200}%` }}
                />
              );
            })}
            {/* Inside the innermost row (about 40% of the width), so it never touches a dot. */}
            <div className="absolute bottom-0 left-[30%] right-[30%] text-center">
              {chart.mainWords ? (
                // Two short lines ("none at / 50% yet") so the words stay clear of the dots.
                <div className={cn("mx-auto max-w-[5.5em] font-bold leading-tight", head, wall ? "text-lg" : "text-[14px]")}>{chart.main}</div>
              ) : (
                <div className={cn("font-mono font-bold leading-none", head, wall ? "text-[32px]" : "text-[30px]")}>{chart.main}</div>
              )}
            </div>
          </div>
          <div className={cn("text-center", muted, wall ? "text-base" : "text-[13px]")}>{chart.sub}</div>
          {chart.partial ? <div className={cn("text-center", muted, wall ? "text-base" : "text-[13px]")}>{chart.partial}</div> : null}
          </div>
          <div>
          <ul className="m-0 mt-2.5 list-none p-0">
            {chart.rows.map((r) => (
              <li key={r.code || "none"} className={cn("flex items-center gap-2.5 border-b", line, wall ? "h-[31px] text-[19px]" : "min-h-9 text-[15px]")}>
                <span
                  aria-hidden="true"
                  className={cn(
                    "flex-none rounded-full",
                    wall ? "size-4" : "size-3.5",
                    r.colour === "partial"
                      ? "bg-party-others opacity-35"
                      : r.colour
                        ? PARTY_BG[r.colour]
                        : cn("border-[1.5px]", onStage ? "border-sr-off-line" : "border-sr-muted"),
                  )}
                />
                <span className="flex-1 font-bold">{r.name}</span>
                <span className="font-mono font-semibold">{fmt(r.value)}</span>
                {chart.rows.some((x) => x.partial) ? (
                  // Partial leaders sit beside the called seats, lighter, and never added to them.
                  <span className={cn(wall ? "w-[140px]" : "w-[92px]", "whitespace-nowrap text-right font-mono font-normal opacity-70", muted, wall ? "text-lg" : "text-[13px]")}>
                    {r.partial ? `+${fmt(r.partial)} partial` : ""}
                  </span>
                ) : null}
                <span className={cn("w-16 text-right font-mono", muted, wall ? "text-lg" : "text-[13px]")}>{r.share}</span>
              </li>
            ))}
          </ul>
          {!wall ? <p className={cn("m-0 mt-3 text-[13px] leading-normal", muted)}>{chart.foot}</p> : null}
          </div>
        </div>
      )}
    </section>
  );
}

const TAG_TONE = {
  danger: { bar: "bg-sr-alert", fg: "text-sr-tag-danger" },
  warn: { bar: "bg-sr-warn", fg: "text-sr-tag-warn" },
  muted: { bar: "bg-sr-muted", fg: "text-sr-muted" },
};

/** "Needs attention": only items from real sources, ranked by the server. */
export function AttentionList({
  items: all,
  empty,
  wall = false,
  total,
  limit,
  more,
}: {
  items: AttentionItem[];
  empty: string;
  wall?: boolean;
  total?: number;
  /** Show at most this many, then the "See all" links. */
  limit?: number;
  more?: Array<{ label: string; href: string }>;
}) {
  const items = limit ? all.slice(0, limit) : all;
  const hidden = all.length - items.length;
  return (
    <section aria-label="Needs attention">
      <div className={cn("flex items-center justify-between gap-2.5 border-b-2 pb-2.5", wall ? "border-sr-accent" : "border-sr-head")}>
        <h2 className={cn("m-0 font-extrabold text-sr-head", wall ? "text-[26px]" : "text-xl")}>Needs attention</h2>
        <span className={cn("font-mono font-semibold text-sr-muted", wall ? "text-xl" : "text-sm")}>{total ?? items.length}</span>
      </div>
      {items.length === 0 ? <p className="m-0 py-4 text-sm text-sr-muted">{empty}</p> : null}
      <ul className="m-0 list-none p-0">
        {items.map((a, i) => {
          const tone = TAG_TONE[a.tone];
          const age = ageText(a.minutes, a.kind === "act_now");
          return (
            <li key={`${a.kind}-${i}`} className={cn("flex gap-3 border-b border-sr-line pr-1.5", wall ? "py-2.5" : "py-3")}>
              <span aria-hidden="true" className={cn("w-1 flex-none rounded-sm", tone.bar)} />
              <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                <div className="flex items-baseline justify-between gap-2.5">
                  <span className={cn("font-extrabold", tone.fg, wall ? "text-base" : "text-[13px]")}>{a.tag}{a.case ? ` · ${a.case}` : ""}</span>
                  {age ? <span className={cn("font-mono text-sr-muted", wall ? "text-[15px]" : "text-xs")}>{age}</span> : null}
                </div>
                <div className={cn("font-bold leading-snug text-sr-ink", wall ? "truncate text-[21px]" : "text-base")}>{a.title}</div>
                {a.where ? <div className={cn("leading-snug text-sr-muted", wall ? "truncate text-base" : "text-[13px]")}>{a.where}</div> : null}
                {a.href && !wall ? (
                  <Link href={a.href} className="flex min-h-11 items-center self-start text-sm font-extrabold text-sr-link underline-offset-2 hover:underline">
                    {a.action}
                  </Link>
                ) : null}
              </div>
            </li>
          );
        })}
      </ul>
      {hidden > 0 && more?.length ? (
        <div className="flex flex-wrap items-center gap-x-4 pt-1 text-sm">
          {more.map((m) => (
            <Link key={m.href} href={m.href} className="flex min-h-11 items-center font-extrabold text-sr-link underline-offset-2 hover:underline">
              {m.label}
            </Link>
          ))}
        </div>
      ) : null}
    </section>
  );
}

/** Arrivals or first results per 15 minutes. */
export function TimeBars({ t, wall = false, onStage = false }: { t: Situation["timeline"]; wall?: boolean; onStage?: boolean }) {
  const max = Math.max(1, ...t.buckets.map((b) => b.count));
  const muted = onStage ? "text-sr-stage-muted" : "text-sr-muted";
  return (
    <section aria-label={t.title} className="flex flex-col gap-3">
      <div className="flex flex-wrap items-baseline justify-between gap-x-4 gap-y-1.5">
        <h2 className={cn("m-0 font-extrabold", onStage ? "text-sr-stage-ink" : "text-sr-head", wall ? "text-[22px]" : "text-lg")}>{wall ? t.title.replace(", per 15 minutes", "") : t.title}</h2>
        <div className={cn(muted, wall ? "text-base" : "text-sm")}>{wall ? `Per 15 minutes. ${timelineNote(t)}` : timelineNote(t)}</div>
      </div>
      <div className={cn("flex items-end gap-1.5 border-b", onStage ? "border-sr-stage-line" : "border-sr-line", wall ? "h-[150px]" : "h-[120px]")}>
        {t.buckets.map((b) => (
          <div
            key={b.at}
            title={`${lagosClock(b.at)}: ${fmt(b.count)}${b.filling ? " (still filling)" : ""}`}
            className={cn("min-w-0 flex-1 rounded-t-[3px]", b.filling ? "bg-sr-bar-filling" : onStage ? "bg-sr-step-3" : "bg-sr-bar")}
            style={{ height: `${Math.round((100 * b.count) / max)}%` }}
          />
        ))}
      </div>
      <div className="flex gap-1.5">
        {t.buckets.map((b, i) => (
          <div key={b.at} className={cn("min-w-0 flex-1 text-center font-mono", muted, wall ? "text-sm" : "text-[11px]")}>
            {i % 2 === 0 ? lagosClock(b.at) : ""}
          </div>
        ))}
      </div>
      <table className="sr-only">
        <caption>{t.title}</caption>
        <tbody>
          {t.buckets.map((b) => (
            <tr key={b.at}>
              <th scope="row">{lagosClock(b.at)}</th>
              <td>{fmt(b.count)}{b.filling ? " (still filling)" : ""}</td>
            </tr>
          ))}
        </tbody>
      </table>
    </section>
  );
}

/** Agent-reported votes by party, as bars (a state's panel). */
export function PartyBars({ s, votes }: { s: Situation; votes: Record<string, number> }) {
  const max = Math.max(1, ...s.parties.map((p) => votes[p.code] ?? 0));
  return (
    <ul aria-label="Agent-reported votes" className="m-0 mt-4 flex list-none flex-col gap-[7px] p-0">
      {s.parties.map((p, i) => (
        <li key={p.code} className="grid grid-cols-[78px_minmax(0,1fr)_72px] items-center gap-2.5 text-[13px]">
          <span className="font-bold">{p.code === "OTHERS" ? "All others" : p.code}</span>
          <span aria-hidden="true" className="block h-2 rounded-sm bg-sr-stage-track">
            <span className={cn("block h-2 rounded-sm", PARTY_BG[partyToken(p.code, i)])} style={{ width: `${Math.round((100 * (votes[p.code] ?? 0)) / max)}%` }} />
          </span>
          <span className="text-right font-mono">{fmt(votes[p.code] ?? 0)}</span>
        </li>
      ))}
    </ul>
  );
}

/** A segmented switch on the stage (map metric, list/map). */
export function StageSwitch<T extends string>({
  label,
  options,
  value,
  onPick,
  quiet = false,
}: {
  label: string;
  options: Array<{ id: T; label: string }>;
  value: T;
  onPick: (id: T) => void;
  /** The second switch on the stage: selected is white, not pink, so the two groups read apart. */
  quiet?: boolean;
}) {
  return (
    <div role="group" aria-label={label} className="flex overflow-hidden rounded-lg border border-sr-stage-control">
      {options.map((o) => (
        <button
          key={o.id}
          type="button"
          aria-pressed={value === o.id}
          onClick={() => onPick(o.id)}
          className={cn(
            "min-h-11 px-3.5 text-sm font-bold",
            value === o.id
              ? quiet
                ? "bg-sr-stage-ink text-sr-stage"
                : "bg-sr-accent text-sr-on-accent"
              : "bg-transparent text-sr-stage-ink",
          )}
        >
          {o.label}
        </button>
      ))}
    </div>
  );
}

export function UpdatedLine({ s, error, className }: { s: Situation | null; error: string | null; className?: string }): ReactNode {
  if (!s) return null;
  return (
    <p role="status" className={cn("m-0 text-[13px]", className)}>
      Updated {lagosClock(s.generated_at)} WAT
      {error ? <span className="font-bold text-sr-tag-warn"> · Could not refresh: {error}. Showing the last figures.</span> : null}
    </p>
  );
}
