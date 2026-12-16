"use client";

import type { ReactNode } from "react";
import { GoldLine, VoteneeringMark } from "@/components/brand";
import { TestBadge } from "@/components/test-election";

/**
 * Agent app frame (light only): gold line, navy header, content, and a
 * footer holding the screen's one primary action. Only signed-in screens use
 * it, so it may show the client's name.
 */
export function AgentShell({
  headerExtra,
  footer,
  children,
  subtitle,
  test = false,
}: {
  /** A test election on this screen: an amber TEST strip under the header. */
  test?: boolean;
  /** Under "Situation Room": the agent's state, LGA and the election day. */
  subtitle?: string;
  headerExtra?: ReactNode;
  footer?: ReactNode;
  children: ReactNode;
}) {
  const line = subtitle;
  return (
    <div data-theme="light" className="mx-auto flex min-h-dvh w-full max-w-md flex-col bg-canvas text-ink">
      <GoldLine />
      <header className="flex flex-col gap-4 bg-navy-900 px-5 pb-[18px] pt-4 text-on-navy">
        <div className="flex items-center gap-2.5">
          <VoteneeringMark onNavy size={28} />
          <div className="flex flex-col">
            <span className="font-display text-[16px] leading-tight">Situation Room</span>
            {line ? <span className="text-xs text-on-navy-muted">{line}</span> : null}
          </div>
        </div>
        {headerExtra}
      </header>
      {test ? (
        <div role="status" className="flex items-start gap-2.5 border-b-2 border-st-flag-line bg-st-flag-bg px-5 py-3 text-[15px] text-st-flag-fg">
          <TestBadge className="mt-0.5" />
          <span>
            <strong>Test election.</strong> Practice only: nothing you send here counts as a real result.
          </span>
        </div>
      ) : null}
      <main id="main-content" className="flex flex-1 flex-col gap-[18px] px-5 pt-6 pb-4">
        {children}
      </main>
      {footer ? (
        <footer className="sticky bottom-0 flex flex-col gap-2.5 border-t border-line bg-canvas px-4 pb-5 pt-3">
          {footer}
        </footer>
      ) : null}
    </div>
  );
}
