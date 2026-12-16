"use client";

import { useRouter } from "next/navigation";
import { useLayoutEffect, useState } from "react";
import { Button, Field, Notice } from "@/components/ui";
import { cleanPin, PIN_LENGTH, pinProblem } from "@/lib/agents/pins";
import { api, ApiError } from "@/lib/api/client";
import type { Me } from "@/lib/api/types";

/** The Polling unit agent tab: phone number and the 6-digit PIN the room gave the agent. */
export function AgentSignInForm() {
  const router = useRouter();
  const [phone, setPhone] = useState("");
  const [pin, setPin] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  function reset() {
    setPhone("");
    setPin("");
    setError(null);
    setBusy(false);
  }

  // Cache Components keeps this page mounted (hidden) after you leave it:
  // start again from empty fields next time it is shown.
  useLayoutEffect(() => reset, []);

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    setError(null);
    const problem = pinProblem(pin);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    try {
      await api<Me>("/auth/agent/login", { method: "POST", json: { phone, pin } });
      reset();
      router.replace("/agent");
    } catch (e) {
      setPin("");
      setError(e instanceof ApiError ? e.message : String(e));
      setBusy(false);
    }
  }

  return (
    <form id="agent-login" onSubmit={submit} noValidate className="flex flex-col gap-[18px]" aria-label="Agent sign in">
      <Field
        id="phone"
        label="Phone number"
        look="agent"
        mono
        type="tel"
        inputMode="tel"
        autoComplete="tel"
        required
        value={phone}
        onChange={(e) => setPhone(e.target.value)}
      />
      <Field
        id="pin"
        label="PIN (6 digits)"
        look="agent"
        mono
        type="password"
        inputMode="numeric"
        pattern="[0-9]{6}"
        autoComplete="current-password"
        maxLength={PIN_LENGTH}
        required
        aria-describedby={error ? "pin-error" : undefined}
        // Larger and darker than the standard agent field (cn() does not
        // merge classes, so these override with !).
        className="h-16! border-2! border-ink! text-center text-[32px]! tracking-[0.45em]"
        value={pin}
        onChange={(e) => setPin(cleanPin(e.target.value))}
      />
      {error ? (
        <div id="pin-error">
          <Notice tone="error">{error}</Notice>
        </div>
      ) : null}
      <Button type="submit" size="agent" disabled={busy}>
        {busy ? "Signing in…" : "Sign in"}
      </Button>
      <p className="text-[16px] leading-snug text-ink-secondary">
        <strong className="text-ink">Forgot your PIN?</strong> Call the situation room. Only the room
        can give you a new one. Do not share your PIN.
      </p>
    </form>
  );
}
