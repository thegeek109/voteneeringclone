"use client";

import { useRouter } from "next/navigation";
import { useLayoutEffect, useReducer, type ReactNode } from "react";
import { QrCode } from "@/components/qr-code";
import { Button, Field, Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import type { Me } from "@/lib/api/types";
import { cleanCode, groupSecret, isSixDigitCode } from "@/lib/auth/codes";
import { FRESH_ROOM_LOGIN, roomLoginReducer } from "@/lib/auth/room-login-state";

/**
 * The Situation room tab of the sign-in page.
 * 1. Email + password (POST /auth/staff/login, starts a 10-minute pending session).
 * 2a. First time: scan a QR code into an authenticator app, then type its code.
 * 2b. Later: type the code from the app.
 *
 * Cache Components keeps this page mounted (hidden) after you leave it, so the
 * form is reset when it is hidden and again after a successful sign-in.
 */
const TIMED_OUT =
  "Sign-in took longer than 10 minutes. Enter your email and password again.";

const BIG_FIELD = "min-h-14 text-[17px]";

export function RoomSignInForm() {
  const router = useRouter();
  const [state, dispatch] = useReducer(roomLoginReducer, FRESH_ROOM_LOGIN);
  const { step, email, password, newPassword, confirmPassword, code, error, busy } = state;

  useLayoutEffect(() => () => dispatch({ type: "reset" }), []);

  const setEmail = (value: string) => dispatch({ type: "edit", field: "email", value });
  const setPassword = (value: string) => dispatch({ type: "edit", field: "password", value });
  const setCode = (value: string) => dispatch({ type: "edit", field: "code", value });
  const setNewPassword = (value: string) => dispatch({ type: "edit", field: "newPassword", value });
  const setConfirmPassword = (value: string) => dispatch({ type: "edit", field: "confirmPassword", value });
  const startOver = (message: string | null = null) => dispatch({ type: "start-over", message });

  async function submitPassword() {
    const { mfa_enrolled, password_change_required } = await api<{
      mfa_enrolled: boolean;
      password_change_required: boolean;
    }>("/auth/staff/login", {
      method: "POST",
      json: { email, password },
    });
    if (password_change_required) {
      dispatch({ type: "need-new-password", enrolled: mfa_enrolled });
      return;
    }
    await nextAfterPassword(mfa_enrolled);
  }

  async function nextAfterPassword(mfa_enrolled: boolean) {
    if (mfa_enrolled) {
      dispatch({ type: "need-code" });
      return;
    }
    const setup = await api<{ secret: string; otpauth_uri: string }>("/auth/staff/mfa/setup", {
      method: "POST",
    });
    dispatch({ type: "need-enrol", secret: setup.secret, uri: setup.otpauth_uri });
  }

  async function submitNewPassword(enrolled: boolean) {
    try {
      await api("/auth/staff/password", { method: "POST", json: { new_password: newPassword } });
    } catch (e) {
      if (e instanceof ApiError && e.status === 401) {
        startOver(TIMED_OUT);
        return;
      }
      throw e;
    }
    await nextAfterPassword(enrolled);
  }

  async function submitCode() {
    try {
      await api<Me>("/auth/staff/mfa", { method: "POST", json: { code } });
    } catch (e) {
      // 401 here means the pending session ran out (or was replaced).
      if (e instanceof ApiError && e.status === 401) {
        startOver(TIMED_OUT);
        return;
      }
      dispatch({ type: "failed", message: errorText(e), clearCode: true });
      return;
    }
    dispatch({ type: "reset" });
    router.replace("/room");
  }

  async function submit(event: React.FormEvent) {
    event.preventDefault();
    if (step.kind === "new-password") {
      const problem = newPasswordProblem(newPassword, confirmPassword);
      if (problem) {
        dispatch({ type: "failed", message: problem });
        return;
      }
    } else if (step.kind !== "password" && !isSixDigitCode(code)) {
      dispatch({ type: "failed", message: "Enter the 6-digit code from your authenticator app." });
      return;
    }
    dispatch({ type: "submitting" });
    try {
      if (step.kind === "password") await submitPassword();
      else if (step.kind === "new-password") await submitNewPassword(step.enrolled);
      else await submitCode();
    } catch (e) {
      dispatch({ type: "failed", message: errorText(e) });
    }
  }

  const codeField = (
    <Field
      id="code"
      label="6-digit code"
      mono
      className="min-h-16 text-center text-[28px] tracking-[0.3em]"
      inputMode="numeric"
      pattern="[0-9]*"
      autoComplete="one-time-code"
      autoFocus
      maxLength={6}
      required
      value={code}
      onChange={(e) => setCode(cleanCode(e.target.value))}
    />
  );

  const signingInAs = (
    <p className="text-sm text-ink-muted">
      Signing in as <strong className="font-semibold text-ink">{email}</strong>
    </p>
  );

  let body: ReactNode;
  let submitLabel: string;
  if (step.kind === "password") {
    submitLabel = busy ? "Checking…" : "Continue";
    body = (
      <>
        <Field
          id="email"
          label="Email"
          type="email"
          autoComplete="username"
          required
          className={BIG_FIELD}
          value={email}
          onChange={(e) => setEmail(e.target.value)}
        />
        <Field
          id="password"
          label="Password"
          type="password"
          autoComplete="current-password"
          required
          className={BIG_FIELD}
          value={password}
          onChange={(e) => setPassword(e.target.value)}
        />
      </>
    );
  } else if (step.kind === "new-password") {
    submitLabel = busy ? "Saving…" : "Save and continue";
    body = (
      <>
        <h2 className="font-display text-[22px] text-ink">Choose your own password</h2>
        {signingInAs}
        <p className="text-[15px] leading-snug text-ink-secondary">
          You signed in with a temporary password. Choose your own now; the temporary one stops working.
          {step.enrolled ? null : " Next you will set up your authenticator app."}
        </p>
        <Field
          id="new-password"
          label="New password"
          type="password"
          autoComplete="new-password"
          autoFocus
          required
          minLength={MIN_PASSWORD}
          className={BIG_FIELD}
          hint={`At least ${MIN_PASSWORD} characters. A short sentence is easy to remember.`}
          value={newPassword}
          onChange={(e) => setNewPassword(e.target.value)}
        />
        <Field
          id="confirm-password"
          label="Type it again"
          type="password"
          autoComplete="new-password"
          required
          className={BIG_FIELD}
          value={confirmPassword}
          onChange={(e) => setConfirmPassword(e.target.value)}
        />
      </>
    );
  } else if (step.kind === "code") {
    submitLabel = busy ? "Checking…" : "Sign in";
    body = (
      <>
        <h2 className="font-display text-[22px] text-ink">Enter your code</h2>
        {signingInAs}
        {codeField}
        <p className="text-sm leading-snug text-ink-muted">
          Open your authenticator app and type the 6-digit code it shows for Situation Room.
        </p>
      </>
    );
  } else {
    submitLabel = busy ? "Checking…" : "Finish and sign in";
    body = (
      <>
        <h2 className="font-display text-[22px] text-ink">Set up two-step sign-in</h2>
        {signingInAs}
        <p className="text-[15px] leading-snug text-ink-secondary">
          You only do this once. After this, you sign in with your password and a code from your
          phone.
        </p>
        <ol className="flex list-decimal flex-col gap-3 pl-5 text-[15px] leading-snug text-ink-secondary">
          <li>
            Install an authenticator app on your phone, for example Google Authenticator or
            Microsoft Authenticator.
          </li>
          <li>
            In the app, add an account and scan this code.
            <div className="mt-3 flex justify-center">
              <QrCode value={step.uri} label="QR code to add Situation Room to your authenticator app" />
            </div>
            <details className="mt-2">
              <summary className="inline-flex min-h-11 cursor-pointer items-center text-sm font-semibold text-brand">
                Can&rsquo;t scan? Type a setup key instead
              </summary>
              <span className="block break-all rounded-lg border border-line bg-surface-sunken px-3 py-2 font-mono text-[15px] font-semibold text-ink">
                {groupSecret(step.secret)}
              </span>
            </details>
          </li>
          <li>Type the 6-digit code the app shows.</li>
        </ol>
        {codeField}
      </>
    );
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-[18px]" aria-label="Situation room sign in">
      {body}
      {error ? <Notice tone="error">{error}</Notice> : null}
      <Button type="submit" disabled={busy} className="h-14 text-[17px]">
        {submitLabel}
      </Button>
      {step.kind === "password" ? (
        <p className="text-sm leading-snug text-ink-muted">
          Next comes a 6-digit code from an authenticator app (the first time, you set the app up). Lost your password
          or phone? Ask a super admin to reset it.
        </p>
      ) : (
        <button
          type="button"
          onClick={() => startOver()}
          className="inline-flex min-h-11 items-center self-start text-[15px] font-bold text-brand underline"
        >
          Use a different account
        </button>
      )}
    </form>
  );
}

const MIN_PASSWORD = 12;

function newPasswordProblem(value: string, repeat: string): string | null {
  if (value.length < MIN_PASSWORD) return `Choose a password of at least ${MIN_PASSWORD} characters.`;
  if (value !== repeat) return "The two passwords are not the same.";
  return null;
}

function errorText(e: unknown): string {
  return e instanceof ApiError ? e.message : String(e);
}
