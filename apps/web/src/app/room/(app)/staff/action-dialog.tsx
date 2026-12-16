"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Button, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import { ACTION_COPY, STAFF_ROLE_LABEL, type StaffAccount, type StaffAction } from "@/lib/staff/staff";
import { cn } from "@/lib/cn";
import { TemporaryPassword } from "./temporary-password";

export interface PendingAction {
  account: StaffAccount;
  action: StaffAction;
}

async function run(account: StaffAccount, action: StaffAction): Promise<string | null> {
  switch (action) {
    case "reset_password": {
      const r = await api<{ temporary_password: string }>(`/users/${account.id}/reset-password`, { method: "POST" });
      return r.temporary_password;
    }
    case "reset_mfa":
      await api(`/users/${account.id}`, { method: "PATCH", json: { reset_mfa: true } });
      return null;
    case "unlock":
      await api(`/users/${account.id}/unlock`, { method: "POST" });
      return null;
    case "deactivate":
    case "reactivate":
      await api(`/users/${account.id}`, { method: "PATCH", json: { is_active: action === "reactivate" } });
      return null;
  }
}

/**
 * Every per-account action is confirmed here first; the API records each one
 * in the audit log. A password reset then shows the new temporary password
 * once, and forgets it on close.
 */
export function ActionDialog({
  pending,
  onClose,
}: {
  pending: PendingAction | null;
  /** changed: the action went through (the list should reload). */
  onClose: (changed: boolean) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [password, setPassword] = useState<string | null>(null);

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (pending && !d.open) {
      setBusy(false);
      setError(null);
      setPassword(null);
      d.showModal();
    } else if (!pending && d.open) d.close();
  }, [pending]);

  function close() {
    const changed = password !== null;
    setPassword(null); // forget it
    onClose(changed);
  }

  async function confirm() {
    if (!pending) return;
    setBusy(true);
    setError(null);
    try {
      const temp = await run(pending.account, pending.action);
      if (temp) setPassword(temp);
      else onClose(true);
    } catch (e) {
      setError(e instanceof ApiError ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  }

  const copy = pending ? ACTION_COPY[pending.action] : null;
  const a = pending?.account;

  return (
    <dialog
      ref={ref}
      aria-labelledby={`${id}-title`}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) close();
      }}
      className="m-auto w-[min(520px,calc(100vw-32px))] rounded-2xl border border-line bg-surface p-0 text-ink backdrop:bg-black/50"
    >
      {pending && copy && a ? (
        <div className="flex flex-col gap-4 p-6">
          <div className="flex flex-col gap-1">
            <h2 id={`${id}-title`} className="m-0 text-xl font-extrabold">
              {password ? "New temporary password" : copy.title}
            </h2>
            <p className="m-0 text-[15px] font-bold">{a.full_name}</p>
            <p className="m-0 break-all text-[13px] text-ink-muted">
              {a.email} · {STAFF_ROLE_LABEL[a.role]}
              {a.area ? ` · ${a.area}` : ""}
            </p>
          </div>
          {password ? (
            <>
              <TemporaryPassword password={password} />
              <div className="flex justify-end">
                <Button onClick={close}>Done</Button>
              </div>
            </>
          ) : (
            <>
              <Notice tone={copy.danger ? "warning" : "info"}>{copy.what}</Notice>
              <p className="m-0 text-[13px] text-ink-muted">Your name and the time are recorded in the audit log.</p>
              {error ? <Notice tone="error">{error}</Notice> : null}
              <div className="flex flex-wrap justify-end gap-3">
                <Button variant="secondary" onClick={close} disabled={busy}>
                  Cancel
                </Button>
                <button
                  type="button"
                  onClick={() => void confirm()}
                  disabled={busy}
                  className={cn(
                    "inline-flex min-h-12 items-center justify-center rounded-xl px-5 text-[15px] font-bold disabled:opacity-60",
                    copy.danger ? "bg-alert text-white" : "bg-brand text-on-brand",
                  )}
                >
                  {busy ? "Working…" : copy.confirm}
                </button>
              </div>
            </>
          )}
        </div>
      ) : null}
    </dialog>
  );
}
