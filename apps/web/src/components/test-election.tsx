import { cn } from "@/lib/cn";

/** What a test election is, in one line (the API says the same). */
export const TEST_NOTICE = "Synthetic data, not real figures. Never counted with real elections.";

/** The TEST label: amber, with its text (never colour alone). */
export function TestBadge({ className, onDark = false }: { className?: string; onDark?: boolean }) {
  return (
    <span
      className={cn(
        "inline-flex flex-none items-center whitespace-nowrap rounded-md px-2 py-0.5 font-mono text-[12px] font-bold tracking-[0.08em]",
        onDark ? "bg-amber-300 text-amber-950" : "bg-st-flag-bg text-st-flag-fg ring-1 ring-inset ring-st-flag-fg/40",
        className,
      )}
    >
      TEST
    </span>
  );
}

/**
 * The amber strip under the top bar on every screen that shows a test
 * election, so nobody takes its figures for real ones.
 */
export function TestStrip({ name, className }: { name?: string | null; className?: string }) {
  return (
    <div
      role="status"
      className={cn(
        "flex flex-wrap items-center gap-x-3 gap-y-1 border-b border-st-flag-fg/30 bg-st-flag-bg px-4 py-2 text-[14px] text-st-flag-fg md:px-8",
        className,
      )}
    >
      <TestBadge />
      <strong className="font-bold">Test election{name ? `: ${name}` : ""}</strong>
      <span>{TEST_NOTICE}</span>
    </div>
  );
}
