"use client";

import Link from "next/link";
import { useEffect, useRef, type CSSProperties, type ReactNode } from "react";
import { useExecAccount } from "@/components/executive-frame";
import {
  FIGURES_NOTE,
  SEVERITY_TONE,
  incidentHref,
  lagosTime,
  severityText,
  trendGeometry,
  trendSummary,
  type ExecIncident,
  type ExecTrendPoint,
} from "@/lib/executive/executive";

// The approved design's type: Archivo headings, Manrope text, IBM Plex Mono for every figure.
export const ARCHIVO: CSSProperties = { fontFamily: "var(--font-archivo), var(--font-manrope), sans-serif", fontStretch: "100%" };
export const MONO = "font-mono tabular-nums tracking-[-0.02em]";
export const CARD = "rounded-[22px] border border-[#e6e2d8] bg-white shadow-[0_1px_2px_rgba(14,23,38,.04)] lg:rounded-[24px]";
export const H2 = "m-0 text-[18px] font-extrabold tracking-[-0.015em] lg:text-[19px]";
export const SUB = "text-[12px] text-[#5b6576] lg:text-[13px]";
export const PILL = "inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-1 text-[11px] font-extrabold lg:text-[12px]";

/**
 * Ask now and every ``ms`` while the tab is visible; ask again as soon as it
 * is shown after being hidden. ``load`` may change; the latest is used.
 */
export function usePoll(load: () => void, ms: number, key: string): void {
  const latest = useRef(load);
  useEffect(() => {
    latest.current = load;
  });
  useEffect(() => {
    let timer: ReturnType<typeof setInterval> | null = null;
    const start = () => {
      if (timer === null) timer = setInterval(() => latest.current(), ms);
    };
    const stop = () => {
      if (timer !== null) clearInterval(timer);
      timer = null;
    };
    const onVisibility = () => {
      if (document.hidden) stop();
      else {
        latest.current();
        start();
      }
    };
    latest.current();
    if (!document.hidden) start();
    document.addEventListener("visibilitychange", onVisibility);
    return () => {
      stop();
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, [ms, key]);
}

export function TestBadge({ dark = false }: { dark?: boolean }) {
  return (
    <span
      className={`${PILL} ${dark ? "bg-[#f2b532] text-[#0a1f3a]" : "bg-[#fef3c7] text-[#8a4b00]"}`}
      title="A rehearsal: TEST figures, never real results"
    >
      TEST
    </span>
  );
}

export function LiveBadge({ at, dark = false }: { at: string | null; dark?: boolean }) {
  return (
    <span
      className={
        dark
          ? "flex items-center gap-[7px] text-[12px] font-semibold text-[#9fb1c9]"
          : "flex items-center gap-2 rounded-full border border-[#e6e2d8] bg-white px-3.5 py-2 text-[13px] font-bold text-[#2d3748]"
      }
    >
      <span
        aria-hidden="true"
        className={`size-2 rounded-full ${dark ? "bg-[#4ade80] shadow-[0_0_0_4px_rgba(74,222,128,.18)]" : "bg-[#16a34a] shadow-[0_0_0_4px_rgba(22,163,74,.15)]"}`}
      />
      Live{at ? <> · updated <span className={`${MONO} ${dark ? "text-[#e8eef6]" : ""}`}>{lagosTime(at)}</span></> : null}
    </span>
  );
}

export function SeverityPill({ item }: { item: Pick<ExecIncident, "severity" | "severity_label" | "status"> }) {
  const tone = SEVERITY_TONE[item.severity] ?? SEVERITY_TONE.low;
  return (
    <span className={PILL} style={{ background: tone.bg, color: tone.fg }}>
      {severityText(item)}
    </span>
  );
}

/** Ours (left) against the rival, with the halfway line. */
export function ShareBar({ share, dark = false, height = 14 }: { share: number | null; dark?: boolean; height?: number }) {
  const ours = share ?? 50;
  return (
    <div className="relative flex gap-[3px]" style={{ height }} aria-hidden="true">
      <div
        className="rounded-l-[7px] rounded-r-[3px]"
        style={{ width: `${ours}%`, background: share === null ? (dark ? "#2c3f5c" : "#e6e2d8") : dark ? "#22c26b" : "#0b6b3a" }}
      />
      <div
        className="flex-1 rounded-l-[3px] rounded-r-[7px]"
        style={{ background: share === null ? (dark ? "#2c3f5c" : "#e6e2d8") : dark ? "#4d5f7d" : "#b9c1ce" }}
      />
      <div
        className="absolute left-1/2 w-[2px] rounded-[1px]"
        style={{ top: -5, bottom: -5, background: dark ? "#fff" : "#0e1726" }}
      />
    </div>
  );
}

/** The rival's lead to the left of the line, ours to the right. */
export function DivergingBar({ left, right }: { left: number; right: number }) {
  return (
    <div className="flex h-[14px] items-center gap-[2px]" aria-hidden="true">
      <div className="flex h-2 flex-1 justify-end rounded-l bg-[#f2f0ea]">
        <div className="rounded-l bg-[#8a97ad]" style={{ width: `${left}%` }} />
      </div>
      <div className="h-[14px] w-[2px] rounded-[1px] bg-[#0e1726]" />
      <div className="flex h-2 flex-1 rounded-r bg-[#f2f0ea]">
        <div className="rounded-r bg-[#0b6b3a]" style={{ width: `${right}%` }} />
      </div>
    </div>
  );
}

/** Lead over the evening: a hand-drawn SVG (no chart library). */
export function TrendChart({ points, width, height }: { points: ExecTrendPoint[]; width: number; height: number }) {
  const g = trendGeometry(points, width, height);
  if (!g) return null;
  const lowRight = g.low ? g.low.x < width * 0.55 : true;
  return (
    <svg width="100%" viewBox={`0 0 ${width} ${height}`} role="img" aria-label={trendSummary(points)}>
      {g.ticks.map((t) => (
        <g key={t.label}>
          <line x1={36} x2={width} y1={t.y} y2={t.y} stroke={t.label === "0" ? "#c9c3b5" : "#efece4"} />
          <text x={0} y={t.y + 4} fontFamily="var(--font-plex-mono)" fontSize={10} fill="#5b6576">{t.label}</text>
        </g>
      ))}
      <line x1={36} x2={width} y1={g.zeroY} y2={g.zeroY} stroke="#c9c3b5" />
      <path d={g.area} fill="#0b6b3a" opacity={0.08} />
      <path d={g.line} fill="none" stroke="#0b6b3a" strokeWidth={2.5} strokeLinejoin="round" strokeLinecap="round" />
      {g.low ? (
        <>
          <circle cx={g.low.x} cy={g.low.y} r={4} fill="#fff" stroke="#5b6576" strokeWidth={2} />
          <text
            x={lowRight ? g.low.x + 10 : g.low.x - 10}
            y={Math.min(g.low.y + 17, height - 32)}
            textAnchor={lowRight ? "start" : "end"}
            fontFamily="var(--font-manrope)"
            fontSize={11}
            fontWeight={700}
            fill="#5b6576"
          >
            {g.low.label}
          </text>
        </>
      ) : null}
      <circle cx={g.end.x} cy={g.end.y} r={5} fill="#0b6b3a" stroke="#fff" strokeWidth={2} />
      <text
        x={g.end.x - 10}
        y={g.end.y < 30 ? g.end.y + 22 : g.end.y - 10}
        textAnchor="end"
        fontFamily="var(--font-plex-mono)"
        fontSize={12}
        fontWeight={600}
        fill="#0a5a30"
      >
        {g.end.label}
      </text>
      {g.times.map((t, i) => (
        <text
          key={`${t.label}-${i}`}
          x={t.x}
          y={height - 6}
          textAnchor={i === 0 ? "start" : i === g.times.length - 1 ? "end" : "middle"}
          fontFamily="var(--font-plex-mono)"
          fontSize={10}
          fill="#5b6576"
        >
          {t.label}
        </text>
      ))}
    </svg>
  );
}

/** A photo tile that never asks for a photo link (the list writes no audit rows). */
export function PhotoTile({ has, size }: { has: boolean; size: number }) {
  return (
    <span
      className="flex flex-none items-center justify-center rounded-[14px] text-[10px] font-bold text-[#5b6576]"
      style={{ width: size, height: size, background: has ? "#d9d4c7" : "#f2f0ea" }}
    >
      {has ? "Photo" : "No photo"}
    </span>
  );
}

export function IncidentRow({ item, fresh, compact = false }: { item: ExecIncident; fresh: boolean; compact?: boolean }) {
  return (
    <Link
      href={incidentHref(item.id)}
      data-incident-row=""
      data-new={fresh ? "true" : undefined}
      className="flex min-h-11 items-center gap-3 border-t border-[#efece4] py-3 text-[#0e1726] no-underline"
    >
      <PhotoTile has={item.has_photo} size={compact ? 48 : 54} />
      <span className="flex min-w-0 flex-1 flex-col gap-1">
        <span className="flex items-center justify-between gap-2">
          <span className="flex items-center gap-1.5">
            <SeverityPill item={item} />
            {fresh ? <span className={`${PILL} bg-[#0a1f3a] text-white`}>New</span> : null}
            {item.is_test ? <TestBadge /> : null}
          </span>
          <span className={`${MONO} text-[12px] text-[#5b6576]`}>{lagosTime(item.received_at)}</span>
        </span>
        <span className="text-[15px] font-extrabold">{item.title}</span>
        <span className="truncate text-[12px] text-[#5b6576]">{item.place}</span>
      </span>
    </Link>
  );
}

export interface NavItem {
  key: string;
  label: string;
  href?: string;
  onClick?: () => void;
  badge?: ReactNode;
}

/** Desktop (1024 px and up): the navy sidebar. */
export function Sidebar({ active, card, items }: { active: string; card: ReactNode; items: NavItem[] }) {
  const account = useExecAccount();
  return (
    <aside className="sticky top-0 hidden h-screen w-[248px] flex-none flex-col gap-[26px] overflow-y-auto bg-[#0a1f3a] px-4 py-5 text-[#e8eef6] lg:flex">
      <div className="flex items-center gap-2.5 px-1.5 text-[18px] font-extrabold" style={ARCHIVO}>
        <svg width="26" height="26" viewBox="0 0 22 22" aria-hidden="true">
          <rect x="1" y="1" width="20" height="20" rx="6" fill="#f2b532" />
          <path d="M6 11.5l3.2 3.2L16 8" fill="none" stroke="#0a1f3a" strokeWidth="2.4" strokeLinecap="round" strokeLinejoin="round" />
        </svg>
        Voteneering
      </div>
      {card}
      <nav aria-label="Main" className="flex flex-col gap-1">
        {items.map((it) => {
          const on = it.key === active;
          const inner = (
            <>
              <span className="h-[18px] w-1 rounded-[2px]" style={{ background: on ? "#22c26b" : "transparent" }} />
              {it.label}
              {it.badge ? <span className="ml-auto">{it.badge}</span> : null}
            </>
          );
          const cls = `flex min-h-11 items-center gap-3 rounded-xl px-3 text-[14px] font-bold no-underline ${on ? "bg-white/10 text-white" : "text-[#b6c2d4]"}`;
          return it.href ? (
            <Link key={it.key} href={it.href} className={cls} aria-current={on ? "page" : undefined} onClick={it.onClick}>
              {inner}
            </Link>
          ) : (
            <button key={it.key} type="button" className={`${cls} text-left`} aria-current={on ? "page" : undefined} onClick={it.onClick}>
              {inner}
            </button>
          );
        })}
      </nav>
      <div className="mt-auto flex flex-col gap-3 px-1.5">
        <p className="m-0 text-[12px] leading-normal text-[#8ea2bd]">{FIGURES_NOTE}</p>
        {account ? (
          <button
            type="button"
            onClick={account.onSignOut}
            disabled={account.signingOut}
            className="min-h-11 rounded-xl border border-white/15 px-3 text-left text-[13px] font-bold text-[#e8eef6] disabled:opacity-60"
          >
            {account.signingOut ? "Signing out…" : `Sign out (${account.name})`}
          </button>
        ) : null}
      </div>
    </aside>
  );
}

/** Phone: the bottom bar. */
export function BottomBar({ active, items }: { active: string; items: NavItem[] }) {
  return (
    <nav
      aria-label="Main"
      className="sticky bottom-0 z-10 grid border-t border-[#e6e2d8] bg-white px-2 pb-[18px] pt-1 lg:hidden"
      style={{ gridTemplateColumns: `repeat(${items.length}, minmax(0, 1fr))` }}
    >
      {items.map((it) => {
        const on = it.key === active;
        const inner = (
          <>
            <span className="h-1 w-6 rounded-[2px]" style={{ background: on ? "#0b6b3a" : "transparent" }} />
            {it.label}
          </>
        );
        const cls = `flex min-h-12 flex-col items-center justify-center gap-[5px] text-[11px] font-extrabold no-underline ${on ? "text-[#0c2d52]" : "text-[#5b6576]"}`;
        return it.href ? (
          <Link key={it.key} href={it.href} className={cls} aria-current={on ? "page" : undefined}>
            {inner}
          </Link>
        ) : (
          <button key={it.key} type="button" className={cls} aria-current={on ? "page" : undefined} onClick={it.onClick}>
            {inner}
          </button>
        );
      })}
    </nav>
  );
}

/** Sign out on the phone (the desktop has it in the sidebar). */
export function PhoneSignOut({ always = false }: { always?: boolean }) {
  const account = useExecAccount();
  if (!account) return null;
  return (
    <button
      type="button"
      onClick={account.onSignOut}
      disabled={account.signingOut}
      className={`min-h-11 self-center rounded-xl px-3 text-[13px] font-bold text-[#0c2d52] underline disabled:opacity-60 ${always ? "" : "lg:hidden"}`}
    >
      {account.signingOut ? "Signing out…" : "Sign out"}
    </button>
  );
}
