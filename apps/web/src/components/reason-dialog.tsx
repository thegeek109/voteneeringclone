"use client";

import { useEffect, useId, useRef, useState } from "react";
import { Button, Notice } from "@/components/ui";
import { MAX_REASON, reasonProblem, REJECT_REASONS, rejectionReason } from "@/lib/review/review";

const COPY = {
  rejected: {
    title: "Reject this result",
    noteLabel: "Note for the agent and the log (required)",
    confirm: "Reject result",
    what:
      "What happens: the result is kept but left out of all totals. Your name, the reason and the time are " +
      "recorded in the audit log. An admin can reopen it.",
  },
  reopen: {
    title: "Reopen this result",
    noteLabel: "Why are you reopening it? (required)",
    confirm: "Reopen result",
    what:
      "What happens: the Checked or Rejected decision is undone and the status follows the checks again " +
      "(Flagged if anything still needs a person, else Awaiting check). Both decisions stay in the audit log.",
  },
} as const;

/**
 * Reject or reopen: a modal that will not confirm without a reason. Figures
 * are never edited here.
 */
export function ReasonDialog({
  action,
  open,
  subject,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  action: "rejected" | "reopen";
  open: boolean;
  /** "31-12-02-006 · Garkawa Central Pri. Sch." */
  subject: string;
  busy: boolean;
  error: string | null;
  onCancel: () => void;
  onConfirm: (reason: string) => void;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  const [choice, setChoice] = useState<string | null>(null);
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const copy = COPY[action];

  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      setChoice(null);
      setNote("");
      setTried(false);
      d.showModal();
    } else if (!open && d.open) d.close();
  }, [open]);

  const problem = reasonProblem(action, action === "rejected" ? choice : null, note);

  return (
    <dialog
      ref={ref}
      aria-labelledby={`${id}-title`}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onCancel();
      }}
      className="m-auto w-[min(560px,calc(100vw-32px))] rounded-2xl border border-line bg-surface p-0 text-ink backdrop:bg-black/50"
    >
      <form
        method="dialog"
        className="flex flex-col gap-4 p-6"
        onSubmit={(e) => {
          e.preventDefault();
          setTried(true);
          if (!problem) onConfirm(rejectionReason(action === "rejected" ? choice : null, note));
        }}
      >
        <div className="flex flex-col gap-1">
          <h2 id={`${id}-title`} className="m-0 text-xl font-extrabold">{copy.title}</h2>
          <p className="m-0 font-mono text-[13px] text-ink-muted">{subject}</p>
        </div>
        {action === "rejected" ? (
          <fieldset className="m-0 flex flex-col gap-1 border-0 p-0">
            <legend className="mb-1 text-[15px] font-bold">Why?</legend>
            {REJECT_REASONS.map((r) => (
              <label key={r} className="flex min-h-11 cursor-pointer items-center gap-3 rounded-lg px-2 text-[15px] hover:bg-surface-sunken">
                <input
                  type="radio"
                  name={`${id}-reason`}
                  value={r}
                  checked={choice === r}
                  onChange={() => setChoice(r)}
                  className="size-5 accent-brand"
                />
                {r}
              </label>
            ))}
          </fieldset>
        ) : null}
        <div className="flex flex-col gap-1.5">
          <label htmlFor={`${id}-note`} className="text-[15px] font-bold">{copy.noteLabel}</label>
          <textarea
            id={`${id}-note`}
            value={note}
            maxLength={MAX_REASON}
            rows={3}
            required
            onChange={(e) => setNote(e.target.value)}
            className="min-h-24 rounded-xl border-[1.5px] border-line bg-surface px-3 py-2.5 text-[15px] text-ink"
          />
        </div>
        <p className="m-0 text-[13px] text-ink-muted">{copy.what}</p>
        {tried && problem ? <Notice tone="warning">{problem}</Notice> : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        <div className="flex flex-wrap justify-end gap-3">
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <button
            type="submit"
            disabled={busy}
            className={`inline-flex min-h-12 items-center justify-center rounded-xl px-5 text-[15px] font-bold disabled:opacity-60 ${
              action === "rejected" ? "bg-alert text-white" : "bg-brand text-on-brand"
            }`}
          >
            {busy ? "Saving…" : copy.confirm}
          </button>
        </div>
      </form>
    </dialog>
  );
}
