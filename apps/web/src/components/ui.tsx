import type { ComponentProps, ReactNode } from "react";
import { cn } from "@/lib/cn";

/* Shared controls. Agent app: 56 px primary buttons and inputs. Situation room: 44–48 px. */

type ButtonVariant = "primary" | "secondary";
type ButtonSize = "agent" | "room";

const BUTTON_BASE =
  "inline-flex items-center justify-center rounded-xl px-5 font-bold disabled:cursor-not-allowed disabled:opacity-60";

export function buttonClass(variant: ButtonVariant = "primary", size: ButtonSize = "room") {
  return cn(
    BUTTON_BASE,
    size === "agent" ? "h-14 w-full text-[17px]" : "min-h-12 text-[15px]",
    variant === "primary"
      ? "bg-brand text-on-brand"
      : "border-[1.5px] border-line bg-transparent text-ink",
  );
}

export function Button({
  variant = "primary",
  size = "room",
  className,
  type = "button",
  ...props
}: ComponentProps<"button"> & { variant?: ButtonVariant; size?: ButtonSize }) {
  return <button type={type} className={cn(buttonClass(variant, size), className)} {...props} />;
}

export function Field({
  label,
  hint,
  id,
  look = "room",
  mono = false,
  className,
  ...input
}: ComponentProps<"input"> & {
  label: string;
  hint?: ReactNode;
  id: string;
  look?: ButtonSize;
  mono?: boolean;
}) {
  return (
    <div className="flex flex-col gap-1.5">
      <label
        htmlFor={id}
        className={look === "agent" ? "text-sm font-bold" : "text-[13px] font-bold text-ink-muted"}
      >
        {label}
      </label>
      <input
        id={id}
        className={cn(
          "w-full rounded-xl border-[1.5px] bg-surface px-4 font-semibold text-ink",
          look === "agent" ? "h-14 border-field-line text-xl" : "min-h-11 border-line text-[15px]",
          mono && "font-mono",
          className,
        )}
        {...input}
      />
      {hint ? <span className="text-[13px] text-ink-muted">{hint}</span> : null}
    </div>
  );
}

export function Notice({
  tone,
  children,
  className,
}: {
  tone: "error" | "warning" | "ok" | "info";
  children: ReactNode;
  className?: string;
}) {
  const styles = {
    error: "border-alert bg-alert-bg text-alert-fg",
    warning: "border-st-flag-line bg-st-flag-bg text-st-flag-fg",
    ok: "border-transparent bg-st-ok-bg text-st-ok-fg",
    info: "border-line bg-surface-sunken text-ink-secondary",
  }[tone];
  return (
    <div
      role={tone === "error" ? "alert" : "status"}
      className={cn("rounded-xl border px-3.5 py-3 text-sm leading-snug", styles, className)}
    >
      {children}
    </div>
  );
}

export function Badge({
  tone,
  children,
}: {
  tone: "ok" | "warning" | "danger" | "none";
  children: ReactNode;
}) {
  const styles = {
    ok: "bg-st-ok-bg text-st-ok-fg",
    warning: "bg-st-flag-bg text-st-flag-fg",
    danger: "bg-alert-bg text-alert-fg",
    none: "bg-st-none-bg text-st-none-fg",
  }[tone];
  return (
    <span className={cn("inline-block whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-bold", styles)}>
      {children}
    </span>
  );
}
