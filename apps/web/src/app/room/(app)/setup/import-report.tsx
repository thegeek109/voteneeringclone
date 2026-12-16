"use client";

import type { RowError } from "@/lib/api/types";
import { formatCount } from "@/lib/format/number";

export interface Stat {
  n: number;
  label: string;
  tone: "ok" | "warning" | "plain";
}

const TONE = {
  ok: "bg-st-ok-bg text-st-ok-fg",
  warning: "bg-st-flag-bg text-st-flag-fg",
  plain: "bg-surface-sunken text-ink",
};

export function StatChips({ stats }: { stats: Stat[] }) {
  return (
    <div className="flex flex-wrap gap-2.5">
      {stats.map((s) => (
        <span key={s.label} className={`rounded-[10px] px-3.5 py-2 text-sm font-bold ${TONE[s.tone]}`}>
          <span className="font-mono">{formatCount(s.n)}</span> {s.label}
        </span>
      ))}
    </div>
  );
}

/** "Rows that need attention" table. */
export function RowErrors({
  errors,
  total,
  codeLabel = "PU code",
}: {
  errors: RowError[];
  total: number;
  codeLabel?: string;
}) {
  if (errors.length === 0) return null;
  return (
    <div className="flex flex-col">
      <h3 className="border-t border-line px-5 pb-1.5 pt-2.5 text-sm font-extrabold">
        Rows that need attention
      </h3>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[560px] border-collapse text-sm">
          <thead>
            <tr className="bg-surface-sunken text-left text-xs uppercase tracking-[0.4px] text-ink-muted">
              <th scope="col" className="border-b border-line px-3 py-3 font-bold">Row</th>
              <th scope="col" className="border-b border-line px-3 py-3 font-bold">{codeLabel}</th>
              <th scope="col" className="border-b border-line px-3 py-3 font-bold">Problem</th>
            </tr>
          </thead>
          <tbody>
            {errors.map((e, i) => (
              <tr key={`${e.line}-${i}`} className="border-t border-line-soft">
                <td className="px-3 py-2.5 font-mono">{formatCount(e.line)}</td>
                <td className="px-3 py-2.5 font-mono font-semibold">{e.pu_code || "(blank)"}</td>
                <td className="px-3 py-2.5 font-semibold text-st-flag-fg">{e.message}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      {total > errors.length ? (
        <p className="px-5 py-2 text-[13px] text-ink-muted">
          Showing the first {formatCount(errors.length)} of {formatCount(total)} problems.
        </p>
      ) : null}
    </div>
  );
}

/** A file picker that looks like a secondary button. */
export function FileButton({
  label,
  disabled,
  onFile,
  accept = ".csv,text/csv",
}: {
  label: string;
  disabled?: boolean;
  onFile: (file: File) => void;
  accept?: string;
}) {
  return (
    <label
      className={`inline-flex min-h-12 cursor-pointer items-center justify-center rounded-xl border-[1.5px] border-line px-5 text-[15px] font-bold focus-within:outline focus-within:outline-[3px] focus-within:outline-[var(--focus)] ${disabled ? "pointer-events-none opacity-60" : ""}`}
    >
      {label}
      <input
        type="file"
        accept={accept}
        className="sr-only"
        disabled={disabled}
        onChange={(e) => {
          const file = e.target.files?.[0];
          e.target.value = "";
          if (file) onFile(file);
        }}
      />
    </label>
  );
}
