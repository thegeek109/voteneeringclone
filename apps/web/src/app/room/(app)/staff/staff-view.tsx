"use client";

import { useEffect, useMemo, useState } from "react";
import { FilterChips } from "@/components/inec";
import { Badge, Button, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import { formatDateTimeLagos } from "@/lib/format/datetime";
import { formatPhone } from "@/lib/format/phone";
import {
  ACTION_COPY,
  actionsFor,
  addableRoles,
  filterStaff,
  ROLE_FILTERS,
  roleCounts,
  STAFF_ROLE_LABEL,
  type RoleFilter,
  type StaffAccount,
} from "@/lib/staff/staff";
import { useMe } from "../room-session";
import { ActionDialog, type PendingAction } from "./action-dialog";
import { AddStaffDialog } from "./add-staff-dialog";

/** Admin > Staff: situation-room and legal accounts. Admins only (the API checks). */
export function StaffView() {
  const me = useMe();
  const isAdmin = me.role === "admin" || me.role === "super_admin";
  const roles = useMemo(() => addableRoles(me.role), [me.role]);
  const [list, setList] = useState<StaffAccount[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [role, setRole] = useState<RoleFilter>("all");
  const [adding, setAdding] = useState(false);
  const [pending, setPending] = useState<PendingAction | null>(null);
  const [version, setVersion] = useState(0);

  useEffect(() => {
    if (!isAdmin) return;
    let stale = false;
    api<StaffAccount[]>("/users")
      .then((rows) => {
        if (stale) return;
        setList(rows);
        setError(null);
      })
      .catch((e) => {
        if (!stale) setError(e instanceof ApiError ? e.message : String(e));
      });
    return () => {
      stale = true;
    };
  }, [isAdmin, version]);

  const shown = useMemo(() => (list ? filterStaff(list, query, role) : []), [list, query, role]);
  const counts = useMemo(() => roleCounts(list ?? []), [list]);
  const reload = () => setVersion((v) => v + 1);

  if (!isAdmin) {
    return <Notice tone="info">Only admins can open Staff.</Notice>;
  }

  return (
    <>
      <section className="flex flex-wrap items-end gap-3">
        <div className="mr-auto flex flex-col gap-1">
          <span className="text-[13px] font-bold uppercase tracking-[0.6px] text-ink-muted">Admin</span>
          <h1 className="text-[28px] font-extrabold leading-tight tracking-[-1px] md:text-[34px]">Staff</h1>
          <p className="m-0 text-[15px] text-ink-secondary">
            {me.role === "super_admin"
              ? "Situation-room and legal accounts. You can add and change every role except your own account."
              : "Situation-room and legal accounts. Admins add and change coordinators; super admins manage the rest."}
          </p>
        </div>
        {roles.length ? <Button onClick={() => setAdding(true)}>Add an account</Button> : null}
      </section>

      <section className="min-w-0 overflow-hidden rounded-[14px] border border-line bg-surface">
        <div className="flex flex-col gap-3 px-4 pb-4 pt-[18px] sm:px-5">
          <div className="max-w-[420px]">
            <Field
              id="staff-search"
              label="Find an account"
              type="search"
              placeholder="Name, email, phone or area"
              value={query}
              onChange={(e) => setQuery(e.target.value)}
            />
          </div>
          <FilterChips label="Role" options={ROLE_FILTERS} value={role} counts={counts} onPick={setRole} />
        </div>

        {error ? <Notice tone="error" className="mx-4 mb-4 sm:mx-5">{error}</Notice> : null}
        {!list && !error ? <p className="px-5 pb-5 text-ink-muted">Loading…</p> : null}
        {list && shown.length === 0 ? (
          <p className="border-t border-line-soft px-5 py-6 text-center text-ink-muted">
            {list.length ? "No accounts match." : "No accounts yet."}
          </p>
        ) : null}

        {shown.length ? (
          <>
            {/* Wide screens: a table. */}
            <div className="relative hidden overflow-x-auto lg:block">
              <table className="w-full border-collapse text-sm">
                <thead>
                  <tr className="bg-surface-sunken text-left text-xs uppercase tracking-[0.4px] text-ink-muted">
                    <th scope="col" className="border-b border-line px-3 py-3 font-bold">Name and email</th>
                    <th scope="col" className="border-b border-line px-3 py-3 font-bold">Role and area</th>
                    <th scope="col" className="border-b border-line px-3 py-3 font-bold">Authenticator</th>
                    <th scope="col" className="border-b border-line px-3 py-3 font-bold">Status</th>
                    <th scope="col" className="border-b border-line px-3 py-3 font-bold">Last sign-in</th>
                    <th scope="col" className="border-b border-line px-3 py-3 text-right font-bold">
                      <span className="sr-only">Actions</span>
                    </th>
                  </tr>
                </thead>
                <tbody>
                  {shown.map((u) => (
                    <tr key={u.id} className="border-t border-line-soft align-top">
                      <td className="px-3 py-3"><Who u={u} /></td>
                      <td className="px-3 py-3"><RoleArea u={u} /></td>
                      <td className="px-3 py-3"><Authenticator u={u} /></td>
                      <td className="px-3 py-3"><Status u={u} /></td>
                      <td className="px-3 py-3"><LastSignIn u={u} /></td>
                      <td className="px-3 py-3 text-right">
                        <Actions u={u} onPick={(action) => setPending({ account: u, action })} align="end" />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>

            {/* Phones and narrow windows: one card per account. */}
            <ul className="m-0 list-none p-0 lg:hidden">
              {shown.map((u) => (
                <li key={u.id} className="flex flex-col gap-2.5 border-t border-line-soft px-4 py-4 sm:px-5">
                  <Who u={u} />
                  <RoleArea u={u} />
                  <dl className="m-0 grid grid-cols-[auto_1fr] items-center gap-x-4 gap-y-2 text-[13px]">
                    <dt className="text-ink-muted">Authenticator</dt>
                    <dd className="m-0"><Authenticator u={u} /></dd>
                    <dt className="text-ink-muted">Status</dt>
                    <dd className="m-0"><Status u={u} /></dd>
                    <dt className="text-ink-muted">Last sign-in</dt>
                    <dd className="m-0"><LastSignIn u={u} /></dd>
                  </dl>
                  <Actions u={u} onPick={(action) => setPending({ account: u, action })} align="start" />
                </li>
              ))}
            </ul>
          </>
        ) : null}

        {list ? (
          <p className="m-0 border-t border-line px-4 py-3 text-[13px] text-ink-muted sm:px-5">
            Showing <span className="font-mono">{shown.length}</span> of{" "}
            <span className="font-mono">{list.length}</span> accounts. Agents are on Field › Agents.
          </p>
        ) : null}
      </section>

      <AddStaffDialog
        open={adding}
        roles={roles}
        onClose={(changed) => {
          setAdding(false);
          if (changed) reload();
        }}
      />
      <ActionDialog
        pending={pending}
        onClose={(changed) => {
          setPending(null);
          if (changed) reload();
        }}
      />
    </>
  );
}

function Who({ u }: { u: StaffAccount }) {
  return (
    <span className="flex min-w-0 flex-col gap-0.5">
      <span className="font-bold text-ink">
        {u.full_name}
        {u.is_self ? <span className="ml-2 text-[13px] font-semibold text-ink-muted">(you)</span> : null}
      </span>
      {/* break-words: the column takes the email's width; only a very long one wraps. */}
      <span className="break-words text-[13px] text-ink-secondary">{u.email}</span>
      {u.phone ? <span className="whitespace-nowrap font-mono text-[13px] text-ink-muted">{formatPhone(u.phone)}</span> : null}
    </span>
  );
}

function RoleArea({ u }: { u: StaffAccount }) {
  return (
    <span className="flex flex-col gap-0.5">
      <span className="font-semibold">{STAFF_ROLE_LABEL[u.role]}</span>
      <span className="text-[13px] text-ink-muted">{u.role === "coordinator" || u.role === "executive" ? (u.area ?? "—") : "Whole country"}</span>
    </span>
  );
}

function Authenticator({ u }: { u: StaffAccount }) {
  return u.mfa_enabled ? <Badge tone="ok">Set up</Badge> : <Badge tone="warning">Not set up</Badge>;
}

function Status({ u }: { u: StaffAccount }) {
  return (
    <span className="flex flex-wrap gap-1.5">
      {u.is_active ? <Badge tone="ok">Active</Badge> : <Badge tone="none">Deactivated</Badge>}
      {u.is_active && u.locked ? <Badge tone="danger">Locked</Badge> : null}
      {u.is_active && u.password_must_change ? <Badge tone="none">Temporary password</Badge> : null}
    </span>
  );
}

function LastSignIn({ u }: { u: StaffAccount }) {
  return u.last_login_at ? (
    <span className="whitespace-nowrap font-mono text-[13px]">{formatDateTimeLagos(u.last_login_at)}</span>
  ) : (
    <span className="text-[13px] text-ink-muted">Never</span>
  );
}

function Actions({
  u,
  onPick,
  align,
}: {
  u: StaffAccount;
  onPick: (action: PendingAction["action"]) => void;
  align: "start" | "end";
}) {
  const actions = actionsFor(u);
  if (!actions.length) {
    return u.is_self ? (
      <span className="text-[13px] text-ink-muted">Your account</span>
    ) : (
      <span className="text-[13px] text-ink-muted">Super admins only</span>
    );
  }
  return (
    // Wide screens (mouse): a tidy column, one action per line. Cards (touch): 44 px targets in a row.
    <span className={align === "end" ? "inline-flex flex-col items-end" : "flex flex-wrap gap-x-5"}>
      {actions.map((a) => (
        <button
          key={a}
          type="button"
          onClick={() => onPick(a)}
          className={`${align === "end" ? "min-h-8" : "min-h-11"} whitespace-nowrap text-[14px] font-bold ${ACTION_COPY[a].danger ? "text-alert-fg" : "text-brand"}`}
        >
          {ACTION_COPY[a].label}
        </button>
      ))}
    </span>
  );
}
