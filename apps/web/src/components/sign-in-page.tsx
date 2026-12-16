"use client";

import { useEffect, useState, type KeyboardEvent } from "react";
import { AgentSignInForm } from "@/app/agent/login/agent-login-form";
import { RoomSignInForm } from "@/app/room/login/room-login-form";
import { GoldLine, VoteneeringLogo } from "@/components/brand";
import { api } from "@/lib/api/client";
import { LIVE_SITE_URL } from "@/lib/config/live";
import { SITE } from "@/lib/config/site";
import { cn } from "@/lib/cn";
import { formatCount } from "@/lib/format/number";
import { useRoomTheme } from "@/lib/theme";

export type SignInTab = "room" | "agent";

interface Coverage {
  senatorial_districts: number;
  lgas: number;
  wards: number;
  polling_units: number;
}

const PHONE_QUERY = "(max-width: 767px)";

/**
 * The sign-in page (/, /room/login, /agent/login): a navy panel about the
 * room, and a tab switch between the Situation room (email, password, code)
 * and the Polling unit agent (phone, PIN). With no tab given (/), a phone
 * opens on the Agent tab and a wider screen on the Situation room tab.
 * Nothing here names the client: that comes only after sign-in.
 */
export function SignInPage({ tab: initialTab }: { tab?: SignInTab }) {
  // "auto" until mounted on /: CSS shows the right form for the screen width.
  const [tab, setTab] = useState<SignInTab | "auto">(initialTab ?? "auto");
  const { theme, toggle } = useRoomTheme();
  const coverage = useCoverage();

  useEffect(() => {
    if (initialTab) return;
    // Decided once, on the first render in the browser.
    // eslint-disable-next-line react-hooks/set-state-in-effect
    setTab(window.matchMedia(PHONE_QUERY).matches ? "agent" : "room");
  }, [initialTab]);

  const room = tab === "room";
  const agent = tab === "agent";
  // The agent app is light only; the room follows the light/dark choice.
  const panelTheme = agent ? "light" : theme;

  function onTabKey(e: KeyboardEvent<HTMLButtonElement>) {
    if (e.key !== "ArrowLeft" && e.key !== "ArrowRight") return;
    e.preventDefault();
    const next: SignInTab = agent ? "room" : "agent";
    setTab(next);
    document.getElementById(`tab-${next}`)?.focus();
  }

  const tabClass = (on: boolean, autoOnPhone: boolean | null) =>
    cn(
      "flex min-h-12 items-center justify-center gap-2 rounded-[7px] px-2 text-[15px] font-bold",
      autoOnPhone === null
        ? on
          ? "bg-surface text-ink shadow-[0_1px_2px_rgba(7,29,54,0.14)]"
          : "text-ink-muted"
        : // Before the first browser render on /: phones see Agent chosen.
          autoOnPhone
          ? "bg-surface text-ink shadow-[0_1px_2px_rgba(7,29,54,0.14)] md:bg-transparent md:text-ink-muted md:shadow-none"
          : "text-ink-muted md:bg-surface md:text-ink md:shadow-[0_1px_2px_rgba(7,29,54,0.14)]",
    );
  const auto = tab === "auto";

  return (
    <div className="flex min-h-screen flex-col bg-navy-900">
      <GoldLine />
      <main id="main-content" className="flex flex-1 flex-col md:flex-row md:flex-wrap">
        <Hero coverage={coverage} />

        <section
          aria-label="Sign in"
          data-theme={panelTheme}
          className="flex min-w-0 flex-1 flex-col bg-canvas px-5 pb-6 pt-5 text-ink md:flex-[1_1_440px] md:px-10 md:pb-8 md:pt-7"
        >
          {/* The theme switch, Situation room tab only. On a phone the row is
              left out when it would be empty, so the tabs sit under the header. */}
          <div className={cn("flex justify-end md:min-h-11", !room && "max-md:hidden")}>
            {room || auto ? (
              <button
                type="button"
                onClick={toggle}
                aria-pressed={theme === "dark"}
                className={cn(
                  "inline-flex min-h-11 items-center gap-2 rounded-lg border border-line bg-surface px-3.5 text-sm font-bold text-ink",
                  auto && "max-md:hidden",
                )}
              >
                <ThemeIcon dark={theme === "dark"} />
                {theme === "dark" ? "Light mode" : "Dark mode"}
              </button>
            ) : null}
          </div>

          <div className="flex flex-1 items-start justify-center py-2 md:items-center md:py-6">
            <div className="flex w-full max-w-[440px] flex-col gap-6">
              <div className="vn-rise flex flex-col gap-2 max-md:hidden">
                <h2 className="font-display text-[40px] leading-[1.05] text-navy-700 [[data-theme=dark]_&]:text-white">
                  Sign in
                </h2>
                <p className="text-base text-ink-muted">Choose how you work on election day.</p>
              </div>

              <div
                role="tablist"
                aria-label="Who is signing in"
                className="vn-rise-2 grid grid-cols-2 gap-1 rounded-[10px] border border-line bg-surface-sunken p-1"
              >
                <button
                  type="button"
                  role="tab"
                  id="tab-room"
                  aria-selected={room || (auto ? true : false)}
                  aria-controls="panel-signin"
                  tabIndex={agent ? -1 : 0}
                  onClick={() => setTab("room")}
                  onKeyDown={onTabKey}
                  className={cn(tabClass(room, auto ? false : null), "md:order-first max-md:order-last")}
                >
                  <RoomIcon />
                  Situation room
                </button>
                <button
                  type="button"
                  role="tab"
                  id="tab-agent"
                  aria-selected={agent}
                  aria-controls="panel-signin"
                  tabIndex={agent ? 0 : -1}
                  onClick={() => setTab("agent")}
                  onKeyDown={onTabKey}
                  className={cn(tabClass(agent, auto ? true : null), "max-md:order-first")}
                >
                  <PhoneIcon />
                  <span className="md:hidden">Agent</span>
                  <span className="max-md:hidden">Polling unit agent</span>
                </button>
              </div>

              <div id="panel-signin" role="tabpanel" aria-labelledby={agent ? "tab-agent" : "tab-room"}>
                {auto ? (
                  <>
                    <div className="md:hidden">
                      <AgentSignInForm />
                    </div>
                    <div className="max-md:hidden">
                      <RoomSignInForm />
                    </div>
                  </>
                ) : agent ? (
                  <AgentSignInForm />
                ) : (
                  <RoomSignInForm />
                )}
              </div>

              <a
                href={LIVE_SITE_URL}
                target="_blank"
                rel="noopener"
                className="inline-flex min-h-11 items-center justify-center gap-2 self-center rounded-lg border border-line bg-surface px-4 text-sm font-bold text-ink no-underline hover:bg-surface-sunken"
              >
                See live results
                <svg width="16" height="16" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="2.2" aria-hidden="true">
                  <path d="M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5" />
                </svg>
                <span className="sr-only">(opens in a new tab)</span>
              </a>
            </div>
          </div>

          <footer className="flex flex-col items-center gap-1 pt-4 text-center text-[13px] leading-snug text-ink-muted">
            <span className="md:hidden">{SITE.figuresNotice}</span>
            <span className="inline-flex items-center gap-1.5">
              <LockIcon />
              {SITE.privacyNotice}
            </span>
          </footer>
        </section>
      </main>
    </div>
  );
}

function Hero({ coverage }: { coverage: Coverage | null }) {
  const stats = coverage
    ? [
        { v: coverage.senatorial_districts, k: "Senatorial districts" },
        { v: coverage.lgas, k: "LGAs" },
        { v: coverage.wards, k: "Wards" },
        { v: coverage.polling_units, k: "Polling units" },
      ]
    : null;
  return (
    <section
      aria-label="About the situation room"
      className="relative flex min-w-0 flex-col overflow-hidden bg-navy-900 px-5 pb-6 pt-5 text-on-navy md:min-h-[calc(100vh-3px)] md:flex-[1.35_1_560px] md:px-[72px] md:pb-10 md:pt-11"
    >
      <GridLines />
      <div className="vn-rise relative">
        <VoteneeringLogo onNavy animate />
      </div>

      <div className="relative flex flex-col gap-3 pt-6 md:mt-auto md:max-w-[760px] md:gap-[22px] md:pt-14">
        <p className="vn-rise flex items-center gap-2.5 font-mono text-[11px] uppercase tracking-[0.14em] text-gold md:text-[13px]">
          <span aria-hidden="true" className="size-2 rounded-full bg-gold" />
          Situation Room · secure access
        </p>
        <h1 className="vn-rise-2 text-[36px] leading-none text-on-navy md:text-[clamp(44px,5.4vw,84px)] md:leading-[0.98]">
          Every polling unit.
          <br />
          <span className="text-gold">One room.</span>
        </h1>
        <div aria-hidden="true" className="vn-sweep h-[3px] w-[120px] bg-gold max-md:hidden" />
        <p className="vn-rise-3 max-w-[600px] text-[19px] leading-relaxed text-on-navy-muted max-md:hidden">
          Agents send the result sheet straight from the polling unit. The room checks every figure
          against the photo before it counts.
        </p>
        <p className="vn-rise-3 flex max-w-[600px] items-start gap-2 text-sm leading-normal text-on-navy-muted max-md:hidden">
          <InfoIcon />
          <span>{SITE.figuresNotice}</span>
        </p>
      </div>

      {stats ? (
        <dl className="vn-rise-3 relative mt-16 hidden grid-cols-4 border-t border-white/15 pt-7 min-[900px]:grid">
          {stats.map((s, i) => (
            <div
              key={s.k}
              // Reversed so the term (dt) comes first for screen readers but the figure
              // shows on top; justify-end keeps every figure on the same line.
              className={cn("flex flex-col-reverse justify-end gap-1.5 px-5", i > 0 && "border-l border-white/15")}
            >
              <dt className="text-xs font-bold uppercase tracking-[0.14em] text-on-navy-muted">{s.k}</dt>
              <dd className="font-mono text-[30px] font-semibold tracking-[-0.02em] text-on-navy">
                {formatCount(s.v)}
              </dd>
            </div>
          ))}
        </dl>
      ) : null}
      {stats ? (
        // Say what the four figures count: areas loaded from INEC's list, not agents or results.
        <p className="vn-rise-3 relative m-0 mt-3 hidden px-5 text-xs text-on-navy-muted min-[900px]:block">
          From INEC&apos;s polling-unit list.
        </p>
      ) : null}
    </section>
  );
}

/** The counts on the navy panel, from the API (public: counts only). */
function useCoverage(): Coverage | null {
  const [coverage, setCoverage] = useState<Coverage | null>(null);
  useEffect(() => {
    let live = true;
    api<Coverage>("/coverage")
      .then((c) => {
        if (live) setCoverage(c);
      })
      .catch(() => undefined); // No counts: the panel simply leaves them out.
    return () => {
      live = false;
    };
  }, []);
  return coverage;
}

/** Faint grid on the navy panel: drawn lines, not a gradient. */
function GridLines() {
  return (
    <svg aria-hidden="true" className="pointer-events-none absolute inset-0 size-full opacity-[0.09]">
      <defs>
        <pattern id="vn-grid" width="64" height="64" patternUnits="userSpaceOnUse">
          <path d="M64 0H0V64" fill="none" stroke="#FFFFFF" strokeWidth="1" />
        </pattern>
      </defs>
      <rect width="100%" height="100%" fill="url(#vn-grid)" />
    </svg>
  );
}

function ThemeIcon({ dark }: { dark: boolean }) {
  return (
    <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true">
      <path
        d={
          dark
            ? "M10 3v1.5M10 15.5V17M3 10h1.5M15.5 10H17M5 5l1 1M14 14l1 1M5 15l1-1M14 6l1-1 M10 13.2a3.2 3.2 0 1 0 0-6.4 3.2 3.2 0 0 0 0 6.4z"
            : "M15.5 12.5A6.5 6.5 0 0 1 7.5 4.5a6.5 6.5 0 1 0 8 8z"
        }
        fill="none"
        stroke="currentColor"
        strokeWidth="1.7"
        strokeLinecap="round"
        strokeLinejoin="round"
      />
    </svg>
  );
}

function RoomIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true">
      <path d="M3 4h14v9H3z M7 17h6 M10 13v4" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function PhoneIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true">
      <path d="M6 2.5h8v15H6z M9 15h2" fill="none" stroke="currentColor" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

function InfoIcon() {
  return (
    <svg width="16" height="16" viewBox="0 0 16 16" aria-hidden="true" className="mt-0.5 flex-none">
      <circle cx="8" cy="8" r="6.5" fill="none" stroke="currentColor" strokeWidth="1.3" />
      <path d="M8 7v4M8 4.8v.2" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" />
    </svg>
  );
}

function LockIcon() {
  return (
    <svg width="14" height="14" viewBox="0 0 16 16" aria-hidden="true">
      <path d="M4.5 7V5.5a3.5 3.5 0 0 1 7 0V7 M3.5 7h9v6.5h-9z" fill="none" stroke="currentColor" strokeWidth="1.4" strokeLinejoin="round" />
    </svg>
  );
}
