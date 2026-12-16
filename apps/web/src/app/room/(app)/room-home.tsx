"use client";

import Link from "next/link";
import { Badge, buttonClass } from "@/components/ui";
import { useSignOut } from "@/lib/api/sign-out";
import { ROOM_LOGIN } from "@/lib/auth/routes";
import { ROLE_LABEL, scopeLabel, useMe } from "./room-session";

/** Signed-in landing page: who is signed in, and where the room's screens are. */
export function RoomHome() {
  const me = useMe();
  const { signOut, signingOut } = useSignOut(ROOM_LOGIN);
  const isAdmin = me.role === "admin" || me.role === "super_admin";

  return (
    <section className="flex max-w-[640px] flex-col gap-5">
      <div className="flex flex-col gap-1">
        <h1 className="text-[28px] font-extrabold tracking-[-0.7px]">Hello, {me.full_name}</h1>
        <p className="text-[15px] text-ink-secondary">
          <Badge tone="ok">Signed in</Badge> with two-step sign-in.
        </p>
      </div>

      <dl className="grid grid-cols-1 gap-x-6 gap-y-3 rounded-[14px] border border-line bg-surface px-5 py-4 sm:grid-cols-[max-content_1fr]">
        <dt className="text-[13px] font-bold text-ink-muted">Name</dt>
        <dd className="text-[15px] font-semibold">{me.full_name}</dd>
        <dt className="text-[13px] font-bold text-ink-muted">Email</dt>
        <dd className="text-[15px] font-semibold">{me.email}</dd>
        <dt className="text-[13px] font-bold text-ink-muted">Role</dt>
        <dd className="text-[15px] font-semibold">{ROLE_LABEL[me.role]}</dd>
        <dt className="text-[13px] font-bold text-ink-muted">Area you can see</dt>
        <dd className="text-[15px] font-semibold">{scopeLabel(me)}</dd>
      </dl>

      <p className="text-[15px] leading-snug text-ink-secondary">
        {isAdmin
          ? "Use the menu: Overview and Results for agent-reported results by area, the Review queue for flagged results, Agents for arrivals and calls, Incidents, and Setup and Elections to import polling units and agents and to set up election days."
          : "Use the menu: Overview and Results for agent-reported results in your area, the Review queue for flagged results, Agents for arrivals and calls, and Incidents."}
      </p>

      <div className="flex flex-wrap gap-3">
        <Link href="/room/setup" className={buttonClass("primary")}>
          Go to Setup
        </Link>
        <button
          type="button"
          onClick={() => void signOut()}
          disabled={signingOut}
          className={buttonClass("secondary")}
        >
          {signingOut ? "Signing out…" : "Sign out"}
        </button>
      </div>
    </section>
  );
}
