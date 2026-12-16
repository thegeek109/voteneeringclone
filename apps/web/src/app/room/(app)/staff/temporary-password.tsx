"use client";

import { useState } from "react";
import { Button, Notice } from "@/components/ui";
import { maskTemporaryPassword } from "@/lib/staff/staff";

/**
 * A temporary password, shown once (like an agent's PIN). Hidden by default
 * (dots in the same groups); Show reveals it to read out on a call. Copy works
 * either way. The parent forgets it when its dialog closes; nothing is kept
 * on this device and nothing is logged.
 */
export function TemporaryPassword({ password }: { password: string }) {
  const [shown, setShown] = useState(false);
  const [copied, setCopied] = useState(false);
  const [copyFailed, setCopyFailed] = useState(false);

  async function copy() {
    try {
      await navigator.clipboard.writeText(password);
      setCopied(true);
      setCopyFailed(false);
    } catch {
      setCopyFailed(true);
    }
  }

  return (
    <div className="flex flex-col gap-3">
      <p className="m-0 text-[13px] font-bold text-ink-muted">Temporary password</p>
      <p
        // Hidden: no characters in the page, nor for screen readers.
        aria-label={shown ? `Temporary password ${password.split("").join(" ")}` : "Temporary password, hidden"}
        data-temporary-password={shown ? "shown" : "hidden"}
        className="m-0 break-all rounded-xl border-2 border-ink bg-surface-sunken px-3 py-4 text-center font-mono text-[26px] font-semibold tracking-[0.08em] sm:text-[30px]"
      >
        {shown ? password : maskTemporaryPassword(password)}
      </p>
      <div className="flex flex-wrap items-center gap-3">
        <Button variant="secondary" aria-pressed={shown} onClick={() => setShown((v) => !v)}>
          {shown ? "Hide" : "Show"}
        </Button>
        <Button variant="secondary" onClick={() => void copy()}>
          {copied ? "Copied" : "Copy"}
        </Button>
        {copied ? (
          <span className="text-[13px] text-ink-muted">Clear it from your clipboard after you share it.</span>
        ) : null}
      </div>
      {copyFailed ? (
        <Notice tone="error">Copy did not work here. Press Show and read the password from the screen.</Notice>
      ) : null}
      <Notice tone="info">
        This password will not be shown again. Give it to the person yourself, by a call or in person, not in the
        same message as their email. Press Show to read it out. At their next sign-in they choose their own
        password, then set up their authenticator app. If it is lost, reset the password again.
      </Notice>
    </div>
  );
}
