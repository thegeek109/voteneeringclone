"use client";

import Link from "next/link";
import { usePathname, useSearchParams } from "next/navigation";
import { createContext, useContext, useEffect, useRef, useState, useSyncExternalStore, type ReactNode } from "react";
import { GoldLine, VoteneeringMark } from "@/components/brand";
import { TestBadge, TestStrip } from "@/components/test-election";
import { cn } from "@/lib/cn";
import { badgeText, currentItem, type MenuGroup, type MenuIcon } from "@/lib/room/menu";
import { useRoomTheme } from "@/lib/theme";

/* Stroke icons from the approved side-menu design (20 x 20). */
const ICONS: Record<MenuIcon, string> = {
  overview: "M3 10.5 10 4l7 6.5V17H12v-4H8v4H3z",
  results: "M4 16V9M8 16V5M12 16v-6M16 16V7",
  review: "M4 4h12v9H9l-4 3v-3H4z M7.5 8.5l1.8 1.8L13 6.6",
  agents: "M7 9a3 3 0 1 0 0-6 3 3 0 0 0 0 6z M2 17c0-3 2.5-5 5-5s5 2 5 5 M13.5 8.5a2.5 2.5 0 1 0 0-5 M14 12c2.4 0 4 1.8 4 4.5",
  escalations: "M5 17V3 M5 4h9l-2 3 2 3H5",
  // A warning triangle.
  incidents: "M10 3 18 17H2z M10 8v4 M10 14.5v.01",
  evidence: "M5 3h7l3 3v11H5z M12 3v3h3 M8 10h4 M8 13h4",
  inec: "M3 5h6v11H3z M11 5h6v11h-6z M5 8h2 M13 8h2 M5 11h2 M13 11h2",
  setup: "M4 5h12v12H4z M4 9h12 M8 3v4 M12 3v4",
  // A ballot box: the slot and the paper going in.
  elections: "M3 10h14v7H3z M7 10V4h6v6 M9 6h2",
  staff: "M10 3l6 2.5V10c0 3.5-2.6 6-6 7-3.4-1-6-3.5-6-7V5.5z M7.5 10l1.8 1.8L12.8 8.3",
  demo: "M4 4h12v12H4z M8 8l4 2-4 2z",
};

function Icon({ name }: { name: MenuIcon }) {
  return (
    <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true" className="flex-none">
      <path d={ICONS[name]} fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/* The menu's collapsed state, remembered on this browser only. */
const COLLAPSE_KEY = "room-menu-collapsed";
const COLLAPSE_EVENT = "room-menu-change";
function readCollapsed(): boolean {
  try {
    return localStorage.getItem(COLLAPSE_KEY) === "1";
  } catch {
    return false;
  }
}
function subscribeCollapsed(onChange: () => void) {
  window.addEventListener(COLLAPSE_EVENT, onChange);
  return () => window.removeEventListener(COLLAPSE_EVENT, onChange);
}
function saveCollapsed(value: boolean) {
  try {
    localStorage.setItem(COLLAPSE_KEY, value ? "1" : "0");
  } catch {
    // Not remembered; the event still switches it for this visit.
  }
  window.dispatchEvent(new Event(COLLAPSE_EVENT));
}

function MenuList({
  groups,
  current,
  collapsed,
  badges,
  onPick,
}: {
  groups: MenuGroup[];
  current: string | null;
  collapsed: boolean;
  badges: Partial<Record<"act_now" | "danger", number>>;
  onPick?: () => void;
}) {
  return (
    <>
      {groups.map((g) => (
        <div key={g.name} className="mt-1.5 flex flex-col gap-0.5">
          {collapsed ? (
            <div aria-hidden="true" className="mx-2.5 my-2 h-px bg-white/15" />
          ) : (
            <div className="px-2.5 pb-1 pt-2 text-[11px] font-extrabold uppercase tracking-[0.12em] text-on-navy-muted">{g.name}</div>
          )}
          {g.items.map((it) => {
            const on = it.id === current;
            const count = it.badge ? badgeText(badges[it.badge]) : null;
            return (
              <Link
                key={it.id}
                href={it.href}
                onClick={onPick}
                aria-current={on ? "page" : undefined}
                aria-label={collapsed || count ? `${it.label}${count ? `, ${count} open "act now"` : ""}` : undefined}
                title={collapsed ? it.label : undefined}
                className={cn(
                  "relative flex min-h-11 items-center gap-3 rounded-lg px-2.5 text-[15px]",
                  on
                    ? "bg-white/10 font-extrabold text-on-navy shadow-[inset_3px_0_0_var(--gold)]"
                    : "font-semibold text-on-navy-muted hover:bg-white/[0.07] hover:text-on-navy",
                )}
              >
                <Icon name={it.icon} />
                {collapsed ? null : <span className="flex-1 whitespace-nowrap">{it.label}</span>}
                {count ? (
                  <span
                    className={cn(
                      "rounded-full bg-alert px-1.5 py-0.5 font-mono text-xs font-semibold text-white",
                      collapsed && "absolute right-0.5 top-0.5 px-1 text-[10px]",
                    )}
                  >
                    {count}
                  </span>
                ) : null}
              </Link>
            );
          })}
        </div>
      ))}
    </>
  );
}

/** Voteneering's national room: no client name anywhere. */
const ROOM_SUBTITLE = "Voteneering · Nigeria 2027";

function Brand({ collapsed }: { collapsed: boolean }) {
  return (
    <Link href="/room" className="flex min-w-0 items-center gap-2.5 text-on-navy" aria-label={collapsed ? "Situation Room home" : undefined}>
      <VoteneeringMark onNavy size={28} label={collapsed ? "" : "Voteneering"} />
      {collapsed ? null : (
        <span className="flex min-w-0 flex-col leading-tight">
          <span className="font-display text-[16px]">Situation Room</span>
          {/* Wraps (never cut off) beside the collapse button in the 260 px menu. */}
          <span className="text-balance text-xs font-semibold text-on-navy-muted">{ROOM_SUBTITLE}</span>
        </span>
      )}
    </Link>
  );
}

/** The signed-in person: shown in the laptop top bar, and at the foot of the phone drawer. */
export interface RoomAccount {
  name: string;
  /** "Admin · Whole country". */
  detail: string;
  signingOut: boolean;
  onSignOut: () => void;
}

/**
 * Situation-room frame: gold line, a navy side menu (collapsible; a drawer
 * on phones and small laptops), and a slim top bar. Laptop: the current
 * election, quick find, the light/dark switch, the person and Sign out.
 * Phone: one row (menu, Situation Room, quick find as an icon); the person,
 * the switch and Sign out are at the foot of the drawer.
 */
export function RoomFrame({
  groups,
  badges = {},
  account,
  election,
  test,
  note,
  search,
  children,
}: {
  groups: MenuGroup[];
  badges?: Partial<Record<"act_now" | "danger", number>>;
  account?: RoomAccount | null;
  /** The current election and its date, from the server; nothing while unknown. */
  election?: string | null;
  /** The test election this screen shows (TEST in the bar, amber strip under it); null for a real one. */
  test?: string | null;
  /** The menu's footnote. */
  note?: string;
  /** Quick find in the top bar (roles that may call agents). */
  search?: ReactNode;
  children: ReactNode;
}) {
  const { theme, toggle } = useRoomTheme();
  const pathname = usePathname();
  const params = useSearchParams();
  const current = currentItem(groups, pathname, params.toString());
  const collapsed = useSyncExternalStore(subscribeCollapsed, readCollapsed, () => false);
  const [drawer, setDrawer] = useState(false);
  const opener = useRef<HTMLButtonElement>(null);

  // The drawer closes on Escape and gives focus back to the menu button.
  useEffect(() => {
    if (!drawer) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setDrawer(false);
        opener.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawer]);

  return (
    <div data-theme={theme} className="flex min-h-screen flex-col bg-canvas text-ink">
      <GoldLine />
      <div className="flex min-h-0 flex-1">
        {/* Desktop: the side menu. */}
        <nav
          aria-label="Main menu"
          className={cn(
            "sticky top-0 hidden h-screen flex-none flex-col gap-1 overflow-y-auto bg-side px-2.5 py-3.5 text-on-navy lg:flex",
            collapsed ? "w-[76px]" : "w-[260px]",
          )}
        >
          <div className={cn("flex min-h-[52px] items-center gap-2 px-1.5 pb-3.5", collapsed ? "flex-col" : "justify-between")}>
            <Brand collapsed={collapsed} />
            <button
              type="button"
              onClick={() => saveCollapsed(!collapsed)}
              aria-label={collapsed ? "Expand menu" : "Collapse menu"}
              aria-expanded={!collapsed}
              className="flex size-11 flex-none items-center justify-center rounded-lg border border-white/20 text-on-navy"
            >
              <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
                <path d={collapsed ? "M8 5l5 5-5 5" : "M12 5l-5 5 5 5"} fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" />
              </svg>
            </button>
          </div>
          <MenuList groups={groups} current={current} collapsed={collapsed} badges={badges} />
          <div className="flex-1" />
          {note && !collapsed ? (
            <p className="m-0 border-t border-white/15 px-2.5 pt-3 text-xs leading-normal text-on-navy-muted">{note}</p>
          ) : null}
        </nav>

        {/* Phones and small laptops: the same menu as a drawer. */}
        {drawer ? (
          <div className="fixed inset-0 z-40 flex lg:hidden">
            <nav aria-label="Main menu" className="flex h-full w-[292px] flex-col gap-0.5 overflow-y-auto bg-side px-2.5 py-3 text-on-navy">
              <div className="flex items-center justify-between px-1.5 pb-2.5">
                <Brand collapsed={false} />
                <button
                  type="button"
                  onClick={() => setDrawer(false)}
                  aria-label="Close menu"
                  className="flex size-11 items-center justify-center rounded-lg border border-white/20 text-on-navy"
                >
                  <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true">
                    <path d="M5 5l10 10M15 5 5 15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                  </svg>
                </button>
              </div>
              <MenuList groups={groups} current={current} collapsed={false} badges={badges} onPick={() => setDrawer(false)} />
              {/* The person, the light/dark switch and Sign out (the phone bar has no room for them). */}
              <div aria-label="Your account" role="group" className="mt-auto flex flex-col gap-2.5 border-t border-white/15 px-1.5 pt-3">
                {account ? (
                  <span className="flex flex-col px-1">
                    <span className="text-sm font-bold text-on-navy">{account.name}</span>
                    <span className="text-xs text-on-navy-muted">{account.detail}</span>
                  </span>
                ) : null}
                <div className="flex gap-2">
                  <button
                    type="button"
                    onClick={toggle}
                    aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
                    className="min-h-11 flex-1 whitespace-nowrap rounded-[10px] border border-white/25 px-3 text-[13px] font-bold text-on-navy"
                  >
                    {theme === "dark" ? "Light mode" : "Dark mode"}
                  </button>
                  {account ? (
                    <button
                      type="button"
                      onClick={account.onSignOut}
                      disabled={account.signingOut}
                      className="min-h-11 flex-1 whitespace-nowrap rounded-[10px] border border-white/25 px-3 text-[13px] font-bold text-on-navy disabled:opacity-60"
                    >
                      {account.signingOut ? "Signing out…" : "Sign out"}
                    </button>
                  ) : null}
                </div>
                {note ? <p className="m-0 border-t border-white/15 px-1 pt-3 text-xs leading-normal text-on-navy-muted">{note}</p> : null}
              </div>
            </nav>
            <button type="button" aria-label="Close menu" onClick={() => setDrawer(false)} className="flex-1 bg-black/50" />
          </div>
        ) : null}

        <div className="flex min-w-0 flex-1 flex-col">
          {/* One line. Laptop: a long election name is cut short (full name on hover), never pushing Sign out
              onto a second line. Phone: menu, Situation Room and quick find only. */}
          <header className="flex flex-nowrap items-center gap-x-3 border-b border-line bg-surface px-4 py-2.5 md:px-8 lg:gap-x-4">
            <button
              ref={opener}
              type="button"
              onClick={() => setDrawer(true)}
              aria-label="Open menu"
              aria-expanded={drawer}
              className="flex size-11 items-center justify-center rounded-lg border border-line text-ink lg:hidden"
            >
              <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
                <path d="M3 5h14M3 10h14M3 15h14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
              </svg>
            </button>
            <Link href="/room" className="flex min-w-0 flex-[1_1_0%] items-center gap-2 text-ink no-underline lg:hidden">
              <VoteneeringMark size={24} label="" />
              <span className="truncate font-display text-[16px]">Situation Room</span>
            </Link>
            {test ? <TestBadge className="lg:hidden" /> : null}
            <div className="hidden min-w-0 flex-[1_1_0%] flex-col leading-tight lg:flex">
              {test ? (
                <span title={test} className="flex min-w-0 items-center gap-2 text-sm font-bold">
                  <TestBadge />
                  <span className="truncate">Viewing {test}</span>
                </span>
              ) : election ? (
                <span title={election} className="truncate text-sm font-bold">{election}</span>
              ) : null}
            </div>
            {search}
            <button
              type="button"
              onClick={toggle}
              aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              className="hidden min-h-11 flex-none whitespace-nowrap rounded-[10px] border border-line px-3 text-[13px] font-bold text-ink lg:block"
            >
              {theme === "dark" ? "Light mode" : "Dark mode"}
            </button>
            {account ? (
              <>
                <span className="hidden flex-none flex-col text-right lg:flex">
                  <span className="whitespace-nowrap text-sm font-bold">{account.name}</span>
                  <span className="whitespace-nowrap text-xs text-ink-muted">{account.detail}</span>
                </span>
                <button
                  type="button"
                  onClick={account.onSignOut}
                  disabled={account.signingOut}
                  className="hidden min-h-11 flex-none whitespace-nowrap rounded-[10px] border border-line px-3 text-[13px] font-bold text-ink disabled:opacity-60 lg:block"
                >
                  {account.signingOut ? "Signing out…" : "Sign out"}
                </button>
              </>
            ) : null}
          </header>
          {test ? <TestStrip name={test} /> : null}
          {children}
        </div>
      </div>
    </div>
  );
}

/* --- The top-bar frame (Overview and State pages) ----------------------------------------- */

/** What the page tells the top bar: the election day's phase and the time. */
export interface TopStatus {
  phase: string;
  clock: string;
}
/** Sections shown in the top bar itself; the others go under "More". */
const TOP_BAR_IDS = ["overview", "results", "review", "agents", "escalations", "legal"];
const TopStatusContext = createContext<(s: TopStatus | null) => void>(() => undefined);

/** A page on the top-bar frame sets the phase and clock shown at the right of the bar. */
export function useTopStatus(status: TopStatus | null) {
  const set = useContext(TopStatusContext);
  const phase = status?.phase ?? null;
  const clock = status?.clock ?? null;
  useEffect(() => {
    set(phase && clock ? { phase, clock } : null);
  }, [set, phase, clock]);
  useEffect(() => () => set(null), [set]);
}

/**
 * The frame of the Overview and State pages (approved boards 16 and 17): a
 * pink line, an indigo top bar with the sections, the phase and the clock;
 * the light/dark switch and Sign out at the right. Narrow screens: the menu
 * button opens the same drawer as the side-menu frame.
 */
export function TopFrame({
  groups,
  badges = {},
  account,
  note,
  test,
  children,
}: {
  groups: MenuGroup[];
  badges?: Partial<Record<"act_now" | "danger", number>>;
  account?: RoomAccount | null;
  note?: string;
  /** The test election this screen shows (TEST in the bar, amber strip under it); null for a real one. */
  test?: string | null;
  children: ReactNode;
}) {
  const { theme, toggle } = useRoomTheme();
  const pathname = usePathname();
  const params = useSearchParams();
  const current = currentItem(groups, pathname, params.toString());
  const [drawer, setDrawer] = useState(false);
  const [status, setStatus] = useState<TopStatus | null>(null);
  const opener = useRef<HTMLButtonElement>(null);
  const items = groups.flatMap((g) => g.items).filter((it) => it.id !== "demo");
  // The bar keeps one row from 1280 px: the busiest sections in it, the rest under "More".
  const shown = items.filter((it) => TOP_BAR_IDS.includes(it.id));
  const extra = items.filter((it) => !TOP_BAR_IDS.includes(it.id));
  const [more, setMore] = useState(false);
  const moreRef = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (!more) return;
    const onKey = (e: KeyboardEvent) => e.key === "Escape" && setMore(false);
    const onClick = (e: MouseEvent) => {
      if (moreRef.current && !moreRef.current.contains(e.target as Node)) setMore(false);
    };
    window.addEventListener("keydown", onKey);
    window.addEventListener("mousedown", onClick);
    return () => {
      window.removeEventListener("keydown", onKey);
      window.removeEventListener("mousedown", onClick);
    };
  }, [more]);

  useEffect(() => {
    if (!drawer) return;
    const onKey = (e: KeyboardEvent) => {
      if (e.key === "Escape") {
        setDrawer(false);
        opener.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, [drawer]);

  return (
    <TopStatusContext value={setStatus}>
      <div data-theme={theme} className="flex min-h-screen flex-col bg-sr-canvas text-sr-ink">
        <div aria-hidden="true" className="h-[3px] flex-none bg-sr-accent" />
        <header className="flex flex-none flex-wrap items-center gap-x-5 bg-sr-header px-4 text-white md:px-5">
          <button
            ref={opener}
            type="button"
            onClick={() => setDrawer(true)}
            aria-label="Open menu"
            aria-expanded={drawer}
            className="my-2 flex size-11 items-center justify-center rounded-lg border border-sr-stage-control text-white xl:hidden"
          >
            <svg width="20" height="20" viewBox="0 0 20 20" aria-hidden="true">
              <path d="M3 5h14M3 10h14M3 15h14" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
            </svg>
          </button>
          <Link href="/room" className="flex min-h-[60px] items-center gap-2.5 text-white no-underline">
            <VoteneeringMark onNavy size={26} label="Voteneering" />
            <span className="whitespace-nowrap font-display text-[16px]">Situation Room</span>
          </Link>
          {test ? <TestBadge onDark /> : null}
          <nav aria-label="Main menu" className="hidden gap-[14px] xl:flex">
            {shown.map((it) => {
              const on = it.id === current;
              const count = it.badge ? badgeText(badges[it.badge]) : null;
              return (
                <Link
                  key={it.id}
                  href={it.href}
                  aria-current={on ? "page" : undefined}
                  className={cn(
                    "flex min-h-[60px] items-center gap-1.5 whitespace-nowrap border-b-[3px] px-0.5 text-[14px] font-semibold no-underline",
                    on ? "border-sr-accent text-white" : "border-transparent text-[#c0cbf5] hover:text-white",
                  )}
                >
                  {it.label}
                  {count ? (
                    <span className="rounded-full bg-sr-alert px-1.5 py-0.5 font-mono text-xs font-semibold text-white" aria-label={`${count} open "act now"`}>
                      {count}
                    </span>
                  ) : null}
                </Link>
              );
            })}
            {extra.length ? (
              <div ref={moreRef} className="relative flex">
                <button
                  type="button"
                  aria-expanded={more}
                  aria-haspopup="true"
                  onClick={() => setMore((v) => !v)}
                  className={cn(
                    "flex min-h-[60px] items-center gap-1 whitespace-nowrap border-b-[3px] px-0.5 text-[14px] font-semibold",
                    extra.some((it) => it.id === current) ? "border-sr-accent text-white" : "border-transparent text-[#c0cbf5] hover:text-white",
                  )}
                >
                  More
                  <svg width="12" height="12" viewBox="0 0 12 12" aria-hidden="true">
                    <path d="M2.5 4.5 6 8l3.5-3.5" fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
                  </svg>
                </button>
                {more ? (
                  <ul className="absolute left-0 top-full z-30 m-0 flex min-w-[200px] list-none flex-col rounded-b-lg border border-sr-stage-control bg-sr-header p-1.5 shadow-lg">
                    {extra.map((it) => (
                      <li key={it.id}>
                        <Link
                          href={it.href}
                          onClick={() => setMore(false)}
                          aria-current={it.id === current ? "page" : undefined}
                          className={cn(
                            "flex min-h-11 items-center rounded-md px-3 text-[14px] font-semibold no-underline hover:bg-white/10",
                            it.id === current ? "text-white" : "text-[#c0cbf5]",
                          )}
                        >
                          {it.label}
                        </Link>
                      </li>
                    ))}
                  </ul>
                ) : null}
              </div>
            ) : null}
          </nav>
          <div className="flex-1" />
          <div className="flex min-h-[60px] flex-wrap items-center gap-x-3 gap-y-2 py-2">
            {status ? (
              <>
                <span className="flex items-center gap-2 whitespace-nowrap text-[13px] font-bold">
                  <span aria-hidden="true" className="size-[9px] rounded-full bg-sr-live" />
                  {status.phase}
                </span>
                <span className="whitespace-nowrap font-mono text-[14px] font-medium text-[#e3e9ff]">{status.clock} WAT</span>
              </>
            ) : null}
            <button
              type="button"
              onClick={toggle}
              aria-label={theme === "dark" ? "Switch to light mode" : "Switch to dark mode"}
              className="flex size-11 items-center justify-center rounded-lg border border-sr-stage-control text-white"
            >
              <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M20 14.5A8 8 0 0 1 9.5 4 8 8 0 1 0 20 14.5z" />
              </svg>
            </button>
            {account ? (
              <button
                type="button"
                onClick={account.onSignOut}
                disabled={account.signingOut}
                title={`${account.name} · ${account.detail}`}
                className="hidden min-h-11 whitespace-nowrap rounded-lg border border-sr-stage-control px-3 text-[13px] font-bold text-white disabled:opacity-60 md:block"
              >
                {account.signingOut ? "Signing out…" : "Sign out"}
              </button>
            ) : null}
          </div>
        </header>
        {test ? <TestStrip name={test} /> : null}

        {drawer ? (
          <div className="fixed inset-0 z-40 flex xl:hidden">
            <nav aria-label="Main menu" className="flex h-full w-[292px] flex-col gap-0.5 overflow-y-auto bg-side px-2.5 py-3 text-on-navy">
              <div className="flex items-center justify-between px-1.5 pb-2.5">
                <Brand collapsed={false} />
                <button
                  type="button"
                  onClick={() => setDrawer(false)}
                  aria-label="Close menu"
                  className="flex size-11 items-center justify-center rounded-lg border border-white/20 text-on-navy"
                >
                  <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true">
                    <path d="M5 5l10 10M15 5 5 15" fill="none" stroke="currentColor" strokeWidth="1.8" strokeLinecap="round" />
                  </svg>
                </button>
              </div>
              <MenuList groups={groups} current={current} collapsed={false} badges={badges} onPick={() => setDrawer(false)} />
              <div aria-label="Your account" role="group" className="mt-auto flex flex-col gap-2.5 border-t border-white/15 px-1.5 pt-3">
                {account ? (
                  <>
                    <span className="flex flex-col px-1">
                      <span className="text-sm font-bold text-on-navy">{account.name}</span>
                      <span className="text-xs text-on-navy-muted">{account.detail}</span>
                    </span>
                    <button
                      type="button"
                      onClick={account.onSignOut}
                      disabled={account.signingOut}
                      className="min-h-11 rounded-[10px] border border-white/25 px-3 text-[13px] font-bold text-on-navy disabled:opacity-60"
                    >
                      {account.signingOut ? "Signing out…" : "Sign out"}
                    </button>
                  </>
                ) : null}
                {note ? <p className="m-0 border-t border-white/15 px-1 pt-3 text-xs leading-normal text-on-navy-muted">{note}</p> : null}
              </div>
            </nav>
            <button type="button" aria-label="Close menu" onClick={() => setDrawer(false)} className="flex-1 bg-black/50" />
          </div>
        ) : null}
        {children}
      </div>
    </TopStatusContext>
  );
}
