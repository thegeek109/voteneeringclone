"use client";

import { createContext, use, type ReactNode } from "react";
import type { RoomAccount } from "@/components/room-frame";

/** The signed-in executive, for Sign out in each page's own sidebar or header. */
const ExecAccount = createContext<RoomAccount | null>(null);

export function useExecAccount(): RoomAccount | null {
  return use(ExecAccount);
}

/**
 * The executive pages' frame (spec 8.24): light only, the pages draw their
 * own navy header or sidebar (approved design "Candidate dashboard"); no
 * room menu or banners.
 */
export function ExecutiveFrame({ account, children }: { account: RoomAccount | null; children: ReactNode }) {
  return (
    <ExecAccount value={account}>
      <div data-theme="light" className="min-h-screen bg-[#f5f4f0] font-sans text-[#0e1726]">
        {children}
      </div>
    </ExecAccount>
  );
}
