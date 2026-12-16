"use client";

import { useEffect, useId, useRef, useState, type ReactNode } from "react";
import { Button, Notice } from "@/components/ui";
import { cn } from "@/lib/cn";
import { lineKey, MAX_TEXT, textProblem, type Line, type Tone, type Urgency } from "@/lib/inec/inec";

/* Shared pieces of the INEC comparison, escalation and legal desk screens.
   Colours come from the theme tokens, so light and dark both work. */

export const LINK = "font-bold text-brand underline-offset-2 hover:underline";
export const PRIMARY =
  "inline-flex min-h-11 items-center justify-center rounded-[10px] bg-brand px-4 text-sm font-extrabold text-on-brand disabled:cursor-not-allowed disabled:opacity-60";
export const SECONDARY =
  "inline-flex min-h-11 items-center justify-center rounded-[10px] border-[1.5px] border-line bg-surface px-4 text-sm font-bold text-ink disabled:cursor-not-allowed disabled:opacity-60";
export const SMALL =
  "inline-flex min-h-11 items-center justify-center whitespace-nowrap rounded-[10px] border-[1.5px] border-line bg-surface px-3 text-[13px] font-bold text-ink disabled:opacity-60";
export const TH = "px-3 py-2.5 text-left text-xs font-extrabold text-ink-muted";

const TONE: Record<Tone, string> = {
  danger: "bg-alert-bg text-alert-fg",
  flag: "bg-st-flag-bg text-st-flag-fg",
  wait: "bg-st-wait-bg text-st-wait-fg",
  none: "bg-st-none-bg text-st-none-fg",
  ok: "bg-st-ok-bg text-st-ok-fg",
  explained: "bg-st-none-bg text-ink-secondary",
};

/** A status chip: colour plus its text label (never colour alone). */
export function Chip({ tone, children, className }: { tone: Tone; children: ReactNode; className?: string }) {
  return (
    <span className={cn("inline-block whitespace-nowrap rounded-full px-2.5 py-1 text-xs font-extrabold", TONE[tone], className)}>
      {children}
    </span>
  );
}

/** Filter chips with counts. The chosen one is filled. */
export function FilterChips<T extends string>({
  label,
  options,
  value,
  counts,
  onPick,
}: {
  label: string;
  options: Array<{ id: T; label: string }>;
  value: T;
  counts: Partial<Record<T, number>>;
  onPick: (id: T) => void;
}) {
  return (
    <div role="group" aria-label={label} className="flex flex-wrap gap-2">
      {options.map((o) => {
        const on = o.id === value;
        return (
          <button
            key={o.id}
            type="button"
            aria-pressed={on}
            onClick={() => onPick(o.id)}
            className={cn(
              "inline-flex min-h-11 items-center gap-2 rounded-full border-[1.5px] px-3 text-[13px] font-bold",
              on ? "border-brand bg-brand text-on-brand" : "border-line bg-transparent text-ink",
            )}
          >
            {o.label}
            <span className="font-mono font-semibold">{(counts[o.id] ?? 0).toLocaleString("en-US")}</span>
          </button>
        );
      })}
    </div>
  );
}

/** What every INEC screen says about its figures. */
export function SourcesNote({ notice, className }: { notice: string; className?: string }) {
  return <p className={cn("m-0 text-[13px] leading-snug text-ink-muted", className)}>{notice}</p>;
}

export function TestDataNote({ text }: { text: string }) {
  return (
    <div role="note" className="flex gap-2.5 rounded-xl border border-line bg-st-wait-bg px-3.5 py-3 text-sm leading-snug text-st-wait-fg">
      <span>
        <strong>Test data.</strong> {text}
      </span>
    </div>
  );
}

function useModal(open: boolean, reset: () => void) {
  const ref = useRef<HTMLDialogElement>(null);
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      reset();
      d.showModal();
    } else if (!open && d.open) d.close();
    // reset is stable enough: it only clears this dialog's own fields.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open]);
  return ref;
}

const DIALOG =
  "m-auto w-[min(600px,calc(100vw-32px))] overflow-hidden rounded-2xl border border-line bg-surface p-0 text-ink backdrop:bg-black/55";

/** Escalate to the legal team: urgency and a reason (required). */
export function EscalateDialog({
  open,
  subject,
  finding,
  irevFoundAt,
  attached,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  subject: string;
  /** What goes with the case, when it is not a results comparison (an incident). */
  attached?: ReactNode[];
  /** e.g. { label: "Leader changes", text: "30 votes moved...", tone: "danger" } */
  finding: { label: string; text: string; tone: Tone } | null;
  irevFoundAt: string | null;
  busy: boolean;
  error: string | null;
  onCancel: () => void;
  onConfirm: (urgency: Urgency, reason: string) => void;
}) {
  const id = useId();
  const [urgency, setUrgency] = useState<Urgency>("act_now");
  const [reason, setReason] = useState("");
  const [tried, setTried] = useState(false);
  const ref = useModal(open, () => {
    setUrgency("act_now");
    setReason("");
    setTried(false);
  });
  const problem = textProblem(reason, "a reason");
  const options: Array<{ id: Urgency; label: string; text: string }> = [
    { id: "act_now", label: "Act now", text: "Before this LGA is collated. The legal desk shows it at the top of their list." },
    { id: "for_record", label: "For the record", text: "Keep for review or a petition. No alert." },
  ];

  return (
    <dialog
      ref={ref}
      aria-labelledby={`${id}-title`}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onCancel();
      }}
      className={DIALOG}
    >
      <div aria-hidden="true" className="h-[3px] bg-gold" />
      <form
        className="flex flex-col gap-4 p-6"
        onSubmit={(e) => {
          e.preventDefault();
          setTried(true);
          if (!problem) onConfirm(urgency, reason.trim());
        }}
      >
        <div className="flex flex-col gap-1">
          <h2 id={`${id}-title`} className="m-0 text-2xl font-extrabold tracking-[-0.4px]">Escalate to the legal team</h2>
          <p className="m-0 text-sm text-ink-muted">{subject}</p>
        </div>
        {finding ? (
          <div className={cn("flex flex-wrap gap-x-2.5 gap-y-1 rounded-lg px-3.5 py-3 text-sm leading-snug", TONE[finding.tone])}>
            <strong className="flex-none">{finding.label}</strong>
            <span>{finding.text}</span>
          </div>
        ) : null}
        <fieldset className="m-0 flex flex-col gap-2 border-0 p-0">
          <legend className="mb-2 text-[13px] font-extrabold uppercase tracking-[0.06em]">How urgent</legend>
          {options.map((o) => (
            <label
              key={o.id}
              className={cn(
                "flex min-h-11 cursor-pointer items-start gap-3 rounded-lg border-[1.5px] px-3.5 py-3",
                urgency === o.id ? "border-ink bg-surface-sunken" : "border-line",
              )}
            >
              <input
                type="radio"
                name={`${id}-urgency`}
                checked={urgency === o.id}
                onChange={() => setUrgency(o.id)}
                className="mt-0.5 size-5 accent-brand"
              />
              <span className="flex flex-col gap-0.5">
                <strong className="text-[15px]">{o.label}</strong>
                <span className="text-[13px] text-ink-muted">{o.text}</span>
              </span>
            </label>
          ))}
        </fieldset>
        <div className="flex flex-col gap-2">
          <label htmlFor={`${id}-why`} className="text-[13px] font-extrabold uppercase tracking-[0.06em]">Why (required)</label>
          <textarea
            id={`${id}-why`}
            rows={3}
            value={reason}
            maxLength={MAX_TEXT}
            onChange={(e) => setReason(e.target.value)}
            className="min-h-24 rounded-lg border-[1.5px] border-line bg-surface px-3.5 py-3 text-[15px] leading-snug text-ink"
          />
        </div>
        <div className="flex flex-col gap-2 rounded-lg bg-surface-sunken p-3.5">
          <span className="text-[13px] font-extrabold uppercase tracking-[0.06em]">Sent with it automatically</span>
          <ul className="m-0 pl-[18px] text-sm leading-relaxed text-ink-secondary">
            {attached ? (
              attached.map((a, i) => <li key={i}>{a}</li>)
            ) : (
              <>
                <li>Our agent&apos;s original photo (unchanged, with its SHA-256)</li>
                <li>
                  INEC&apos;s IReV image{irevFoundAt ? <>, as found at <span className="font-mono">{irevFoundAt}</span></> : null}
                </li>
                <li>The line-by-line comparison and the timeline</li>
              </>
            )}
          </ul>
        </div>
        <p className="m-0 text-[13px] text-ink-muted">
          The legal team sees it on their legal desk straight away. This is recorded with your name and the time, and
          cannot be deleted.
        </p>
        {tried && problem ? <Notice tone="warning">{problem}</Notice> : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        <div className="flex flex-wrap justify-end gap-2.5">
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <button type="submit" disabled={busy} className={cn(PRIMARY, "min-h-12 px-5 text-[15px]")}>
            {busy ? "Sending…" : "Escalate"}
          </button>
        </div>
      </form>
    </dialog>
  );
}

/** A note that must be given: "Mark explained", "Close case", "Reopen". */
export function NoteDialog({
  open,
  title,
  subject,
  label,
  what,
  confirm,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  title: string;
  subject: string;
  label: string;
  what: string;
  confirm: string;
  busy: boolean;
  error: string | null;
  onCancel: () => void;
  onConfirm: (note: string) => void;
}) {
  const id = useId();
  const [note, setNote] = useState("");
  const [tried, setTried] = useState(false);
  const ref = useModal(open, () => {
    setNote("");
    setTried(false);
  });
  const problem = textProblem(note, "a note");
  return (
    <dialog
      ref={ref}
      aria-labelledby={`${id}-title`}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onCancel();
      }}
      className={DIALOG}
    >
      <form
        className="flex flex-col gap-4 p-6"
        onSubmit={(e) => {
          e.preventDefault();
          setTried(true);
          if (!problem) onConfirm(note.trim());
        }}
      >
        <div className="flex flex-col gap-1">
          <h2 id={`${id}-title`} className="m-0 text-xl font-extrabold">{title}</h2>
          <p className="m-0 text-[13px] text-ink-muted">{subject}</p>
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor={`${id}-note`} className="text-[15px] font-bold">{label}</label>
          <textarea
            id={`${id}-note`}
            rows={3}
            value={note}
            maxLength={MAX_TEXT}
            onChange={(e) => setNote(e.target.value)}
            className="min-h-24 rounded-xl border-[1.5px] border-line bg-surface px-3 py-2.5 text-[15px] text-ink"
          />
        </div>
        <p className="m-0 text-[13px] text-ink-muted">{what}</p>
        {tried && problem ? <Notice tone="warning">{problem}</Notice> : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        <div className="flex flex-wrap justify-end gap-2.5">
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <button type="submit" disabled={busy} className={cn(PRIMARY, "min-h-12 px-5 text-[15px]")}>
            {busy ? "Saving…" : confirm}
          </button>
        </div>
      </form>
    </dialog>
  );
}

export interface TypedFigures {
  fields: Record<string, number | null>;
  parties: Record<string, number | null>;
  table_total: number | null;
  sn: string | null;
  note: string | null;
  /** Lines marked "can't read": left blank; the unit stays "IReV image unclear". */
  cant_read: string[];
}

/** Type the IReV figures by hand, line by line in EC8A order. Every value is required. */
export function TypeFiguresDialog({
  open,
  subject,
  lines,
  busy,
  error,
  onCancel,
  onConfirm,
}: {
  open: boolean;
  subject: string;
  /** The comparison's lines, for their order and labels; the IReV reading prefills. */
  lines: Line[];
  busy: boolean;
  error: string | null;
  onCancel: () => void;
  onConfirm: (typed: TypedFigures) => void;
}) {
  const id = useId();
  const [values, setValues] = useState<Record<string, string>>({});
  const [note, setNote] = useState("");
  const [cantRead, setCantRead] = useState<Set<string>>(new Set());
  const [tried, setTried] = useState(false);
  const ref = useModal(open, () => {
    setValues(Object.fromEntries(lines.map((l) => [l.key, l.irev === null || l.irev === undefined ? "" : String(l.irev)])));
    setCantRead(new Set());
    setNote("");
    setTried(false);
  });
  const typed = (l: Line) => !cantRead.has(l.key);
  const blank = lines.filter((l) => typed(l) && !(values[l.key] ?? "").trim());
  const bad = lines.filter((l) => typed(l) && l.kind !== "sn" && (values[l.key] ?? "").trim() && !/^\d{1,7}$/.test(values[l.key].trim()));
  const problem = blank.length
    ? `Type every line exactly as INEC's image shows it, or tick "Can't read" (${blank.length} blank).`
    : bad.length
      ? `Use whole numbers only: ${bad.map((l) => l.label).join(", ")}.`
      : null;

  function submit() {
    const n = (l: Line) => (cantRead.has(l.key) ? null : Number(values[l.key].trim()));
    const out: TypedFigures = {
      fields: {}, parties: {}, table_total: null, sn: null, note: note.trim() || null,
      cant_read: lines.filter((l) => cantRead.has(l.key)).map(lineKey),
    };
    for (const l of lines) {
      if (l.kind === "field") out.fields[l.key] = n(l);
      else if (l.kind === "party") out.parties[l.key] = n(l);
      else if (l.kind === "table_total") out.table_total = n(l);
      else out.sn = cantRead.has(l.key) ? null : values[l.key].trim();
    }
    onConfirm(out);
  }

  return (
    <dialog
      ref={ref}
      aria-labelledby={`${id}-title`}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onCancel();
      }}
      className={DIALOG}
    >
      <form
        className="flex max-h-[90vh] flex-col gap-4 overflow-y-auto p-6"
        onSubmit={(e) => {
          e.preventDefault();
          setTried(true);
          if (!problem) submit();
        }}
      >
        <div className="flex flex-col gap-1">
          <h2 id={`${id}-title`} className="m-0 text-xl font-extrabold">Type IReV figures</h2>
          <p className="m-0 text-[13px] text-ink-muted">{subject}</p>
          <p className="m-0 text-[13px] text-ink-muted">
            Copy each line from INEC&apos;s image, not from our agent&apos;s sheet. Tick &quot;Can&apos;t read&quot; for a line you
            cannot make out; the unit then stays &quot;IReV image unclear&quot;. Your reading is saved under your name; the
            earlier readings stay. Our agent&apos;s figures are not changed.
          </p>
        </div>
        <div className="grid grid-cols-1 gap-x-4 gap-y-2.5 sm:grid-cols-2">
          {lines.map((l) => {
            const unreadable = cantRead.has(l.key);
            return (
              <div key={l.key} className="flex flex-col gap-1">
                <label htmlFor={`${id}-${l.key}`} className="text-[13px] font-bold text-ink-muted">
                  {l.number ? `${l.number}. ` : ""}
                  {l.label}
                </label>
                <div className="flex items-center gap-2">
                  <input
                    id={`${id}-${l.key}`}
                    inputMode={l.kind === "sn" ? "text" : "numeric"}
                    value={unreadable ? "" : (values[l.key] ?? "")}
                    disabled={unreadable}
                    placeholder={unreadable ? "Can't read" : undefined}
                    onChange={(e) => setValues((v) => ({ ...v, [l.key]: e.target.value }))}
                    className="min-h-11 min-w-0 flex-1 rounded-lg border-[1.5px] border-line bg-surface px-3 font-mono text-[15px] font-semibold text-ink disabled:bg-surface-sunken"
                  />
                  <label className="flex min-h-11 flex-none cursor-pointer items-center gap-1.5 text-xs font-bold text-ink-muted">
                    <input
                      type="checkbox"
                      checked={unreadable}
                      onChange={(e) =>
                        setCantRead((set) => {
                          const next = new Set(set);
                          if (e.target.checked) next.add(l.key);
                          else next.delete(l.key);
                          return next;
                        })
                      }
                      className="size-5 accent-brand"
                    />
                    Can&apos;t read
                  </label>
                </div>
              </div>
            );
          })}
        </div>
        <div className="flex flex-col gap-1.5">
          <label htmlFor={`${id}-note`} className="text-[13px] font-bold text-ink-muted">Note (optional)</label>
          <input
            id={`${id}-note`}
            value={note}
            maxLength={500}
            onChange={(e) => setNote(e.target.value)}
            className="min-h-11 rounded-lg border-[1.5px] border-line bg-surface px-3 text-[15px] text-ink"
          />
        </div>
        {tried && problem ? <Notice tone="warning">{problem}</Notice> : null}
        {error ? <Notice tone="error">{error}</Notice> : null}
        <div className="flex flex-wrap justify-end gap-2.5">
          <Button variant="secondary" onClick={onCancel} disabled={busy}>
            Cancel
          </Button>
          <button type="submit" disabled={busy} className={cn(PRIMARY, "min-h-12 px-5 text-[15px]")}>
            {busy ? "Saving…" : "Save these figures"}
          </button>
        </div>
      </form>
    </dialog>
  );
}
