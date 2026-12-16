"use client";

import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { AgentShell } from "@/components/agent-shell";
import { Button, buttonClass, Field, Notice } from "@/components/ui";
import { cn } from "@/lib/cn";
import { electionHeading, formLabel, formPath, nextUnsent } from "@/lib/election-day/day";
import { draftFigures, nothingTyped, valuesFromFigures, wholeNumber as whole } from "@/lib/election-day/draft";
import { SaveQueue } from "@/lib/election-day/save-queue";
import { useElectionDay } from "@/lib/election-day/use-election-day";
import {
  FIELD_KEYS,
  OTHERS_CODE,
  ownChecks,
  partyKey,
  type CheckSettings,
  type FieldValues,
  type Finding,
} from "@/lib/ec8a/checks";
import { OutboxError, type SheetLook } from "@/lib/outbox/outbox";
import type { ElectionCopy } from "@/lib/outbox/types";
import { AgentReported, DayNotices, daySubtitle, ElectionTabs, PhotoPreview, SheetCode, useSignInGuard } from "../form-parts";

/** How often the screen asks whether the sheet looks right, until the reading answers. */
const SHEET_POLL_MS = 5_000;

/** A "wrong sheet?" warning on screen (spec 8.23). */
interface ShownWarning {
  id: string;
  photoServerId: string;
  shownAt: string;
  message: string;
}

const KIND_LABEL: Record<Finding["kind"], string> = {
  check_failed: "Check",
  red_flag: "Red flag",
  ocr_difference: "Difference",
  info: "Note",
};

function checkSettings(setUp: ElectionCopy): Partial<CheckSettings> {
  const out: Partial<CheckSettings> = {};
  for (const k of ["turnout_high_pct", "turnout_low_pct", "lopsided_pct"] as const) {
    const v = setUp.settings[k];
    if (typeof v === "number") out[k] = v;
  }
  return out;
}

/**
 * Step 2 of a form: type the figures from the sheet in the form's own order
 * (8 numbered fields, then the party table), see the checks, and send. The
 * result carries its election id and its own idempotency key (outbox).
 *
 * A coalition agent's collation sheet (EC8B ward / EC8C local government)
 * carries only totals: the party columns, then total valid votes, in that
 * order, as on the sheet. The same checks run (the parties must add up to
 * total valid votes); a failed check never changes a figure.
 */
/**
 * One screen per form: keyed by its address, so moving to another election's
 * form (after a send, or a tab) starts clean instead of keeping the last
 * form's photo, figures or draft (the app keeps visited pages alive).
 */
export function ConfirmView() {
  const params = useSearchParams();
  return <ConfirmViewScreen key={(params.get("election") ?? "") + "|" + (params.get("photo") ?? "") + "|" + (params.get("correct") ?? "")} />;
}

function ConfirmViewScreen() {
  const router = useRouter();
  const params = useSearchParams();
  const electionId = params.get("election") ?? "";
  const photoParam = params.get("photo");
  const correcting = params.get("correct") === "1";
  const state = useElectionDay();
  useSignInGuard(state.signedOut);
  const form = state.forms.find((f) => f.election.id === electionId) ?? null;
  const setUp = state.outbox?.election(electionId) ?? null;

  const [values, setValues] = useState<Record<string, string>>({});
  const [sn, setSn] = useState("");
  const [reason, setReason] = useState("");
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  // Saved as typed: the draft on the phone, restored if the app closed mid-way.
  const [restored, setRestored] = useState<{ photoItemId: string | null } | null>(null);
  const [savedAt, setSavedAt] = useState<number | null>(null);
  const draftRef = useRef<string | null>(null);
  // Every save of this draft, as-typed or Send, goes through one queue.
  const queue = useRef<SaveQueue | null>(null);
  queue.current ??= new SaveQueue();
  const photoItemId = photoParam ?? restored?.photoItemId ?? null;
  // The server's view of the photo's sheet (spec 8.23): a warning before Send
  // when it names another election or polling unit. Never blocks.
  const [look, setLook] = useState<{ photoItemId: string; sheet: SheetLook | null; photoServerId?: string } | null>(null);
  const [warning, setWarning] = useState<ShownWarning | null>(null);
  // The warning the agent chose to send despite: Send goes ahead with it.
  const [overridden, setOverridden] = useState<string | null>(null);
  // A warning shown and not answered yet: recorded as "left" if the screen goes.
  const open = useRef<ShownWarning | null>(null);

  const label = formLabel(form, setUp);
  const fields = setUp ? [...setUp.fields].sort((a, b) => a.number - b.number) : [];
  const parties = setUp?.result_parties ?? [];

  const fieldValues = Object.fromEntries(FIELD_KEYS.map((k) => [k, whole(values[k])])) as FieldValues;
  const partyValues = Object.fromEntries(parties.map((p) => [p.code, whole(values[partyKey(p.code)])]));
  const findings = setUp ? ownChecks({ fields: fieldValues, parties: partyValues }, { settings: checkSettings(setUp) }) : [];
  const marked = new Set(findings.filter((f) => f.kind !== "info").flatMap((f) => f.fields));
  const complete =
    fields.length > 0 &&
    fields.every((f) => whole(values[f.key]) !== null) &&
    parties.every((p) => whole(values[partyKey(p.code)]) !== null) &&
    (!correcting || reason.trim().length > 0);

  const set = (key: string, raw: string) => setValues((v) => ({ ...v, [key]: raw.replace(/[^\d]/g, "").slice(0, 7) }));
  const kind = correcting ? "correction" : "result";
  const box = state.outbox;
  const ready = Boolean(box && setUp && form);

  // Bring back what was typed before (once the form's set-up is on the phone).
  useEffect(() => {
    if (!box || !ready || restored) return;
    let stop = false;
    void box.draftFor(electionId, kind).then((d) => {
      if (stop) return;
      if (d) {
        draftRef.current = d.id;
        setValues(valuesFromFigures(d.figures));
        setSn(d.sn ?? "");
        if (d.kind === "correction") setReason(d.reason);
      }
      setRestored({ photoItemId: d?.photoItemId ?? null });
    });
    return () => {
      stop = true;
    };
  }, [box, ready, restored, electionId, kind]);

  // Ask the server whether the sheet looks right, until its reading answers.
  const collation = Boolean(setUp?.collation);
  useEffect(() => {
    if (!box || !photoItemId || collation) return;
    let stop = false;
    let timer: ReturnType<typeof setTimeout> | undefined;
    const ask = async () => {
      const got = await box.sheetLook(photoItemId);
      if (stop) return;
      setLook({ photoItemId, sheet: got.sheet, photoServerId: got.photoServerId });
      if (!got.done) timer = setTimeout(() => void ask(), SHEET_POLL_MS);
    };
    void ask();
    return () => {
      stop = true;
      if (timer) clearTimeout(timer);
    };
  }, [box, photoItemId, collation]);

  // Leaving the screen with a warning unanswered: "left".
  useEffect(() => {
    return () => {
      const w = open.current;
      if (!w || !box) return;
      open.current = null;
      void box.addSheetWarning({ warningId: w.id, electionId, photoServerId: w.photoServerId, shownAt: w.shownAt, message: w.message, outcome: "left" });
    };
  }, [box, electionId]);

  function answer(outcome: "retook" | "sent_anyway") {
    const w = open.current;
    if (!w || !box) return;
    open.current = null;
    void box.addSheetWarning({ warningId: w.id, electionId, photoServerId: w.photoServerId, shownAt: w.shownAt, message: w.message, outcome });
  }

  // Save as typed (a short pause after the last key), one save at a time.
  useEffect(() => {
    if (!box || !setUp || !form || !restored) return;
    if (!draftRef.current && nothingTyped(values, sn, reason)) return;
    const figures = draftFigures(values, setUp.fields.map((f) => f.key), setUp.result_parties.map((p) => p.code));
    const snValue = sn.trim() || null;
    queue.current!.schedule(async () => {
      if (draftRef.current) {
        await box.updateDraft(draftRef.current, {
          figures, sn: snValue, photoItemId, ...(kind === "correction" ? { reason } : {}),
        });
      } else if (kind === "correction") {
        if (!form.resultId && !form.resultItemId) return;
        draftRef.current = (await box.saveCorrectionDraft({
          figures, sn: snValue, reason, photoItemId, electionId,
          resultId: form.resultId, resultItemId: form.resultId ? null : form.resultItemId,
        })).id;
      } else {
        draftRef.current = (await box.saveResultDraft({ figures, sn: snValue, photoItemId, electionId })).id;
      }
      setSavedAt(Date.now());
    }, 400);
    // A pending save is dropped when the typing changes again (a new one is scheduled).
    const q = queue.current!;
    return () => q.cancel();
  }, [box, setUp, form, restored, values, sn, reason, photoItemId, kind, electionId]);

  async function send(despite: string | null = overridden) {
    // Never return without a word: every outcome is shown on the screen.
    if (busy) return;
    if (!box || !setUp || !form) {
      setProblem("The form is still loading on your phone. Wait a moment, then press Send again.");
      return;
    }
    if (!complete) {
      setProblem(correcting && !reason.trim() ? "Say why you are correcting the result." : "Enter every figure to send.");
      return;
    }
    // The sheet looks like another election's or another unit's: warn first.
    const sheet = look && look.photoItemId === photoItemId ? look.sheet : null;
    if (sheet && look?.photoServerId && !despite) {
      if (!warning) {
        const w: ShownWarning = { id: box.makeId(), photoServerId: look.photoServerId, shownAt: new Date().toISOString(), message: sheet.message };
        open.current = w;
        setWarning(w);
        void box.addSheetWarning({ warningId: w.id, electionId, photoServerId: w.photoServerId, shownAt: w.shownAt, message: w.message, outcome: null });
      }
      setProblem(null);
      return;
    }
    setBusy(true);
    setProblem(null);
    const figures = {
      fields: Object.fromEntries(fields.map((f) => [f.key, whole(values[f.key])!])),
      parties: Object.fromEntries(parties.map((p) => [p.code, whole(values[partyKey(p.code)])!])),
    };
    const snValue = sn.trim() || null;
    try {
      // After any as-typed save already running, never at the same time; a
      // save still waiting is dropped, so there is exactly one draft.
      const id = await queue.current!.now(async () => {
        let draftId = draftRef.current;
        if (draftId) {
          await box.updateDraft(draftId, { figures, sn: snValue, ...(correcting ? { reason: reason.trim() } : {}) });
        } else if (correcting) {
          draftId = (await box.saveCorrectionDraft({
            figures,
            sn: snValue,
            reason: reason.trim(),
            photoItemId,
            resultId: form.resultId,
            resultItemId: form.resultId ? null : form.resultItemId,
            electionId,
          })).id;
        } else {
          draftId = (await box.saveResultDraft({ figures, sn: snValue, photoItemId, electionId })).id;
        }
        draftRef.current = draftId;
        await box.updateDraft(draftId, { sheetWarningId: despite });
        await box.send(draftId);
        return draftId;
      });
      // On to the next election not sent yet; the last one goes to its status.
      const next = correcting ? null : nextUnsent(state.forms, electionId);
      router.replace(next ? formPath("capture", next.election.id, { after: electionId }) : formPath("sent", electionId, { item: id }));
    } catch (e) {
      queue.current!.reopen();
      setProblem(e instanceof OutboxError ? e.message : "The phone could not save this. Try again.");
      setBusy(false);
    }
  }

  const collationSheet = collation;
  const numberedSection = (
    <section aria-labelledby="numbered" className="flex flex-col gap-3">
      <h2 id="numbered" className="text-[13px] font-bold uppercase tracking-[0.5px] text-ink-muted">
        {collationSheet ? "Total" : "Voters and ballots"}
      </h2>
      {fields.map((f) => (
        <Field
          key={f.key}
          id={`f-${f.key}`}
          label={collationSheet ? `${f.label} (written under the party columns)` : `${f.number}. ${f.label}`}
          hint={marked.has(f.key) ? "Check this figure against the sheet." : f.key === "used" ? "Line 5 + 6 + 7" : undefined}
          look="agent"
          mono
          inputMode="numeric"
          pattern="[0-9]*"
          autoComplete="off"
          value={values[f.key] ?? ""}
          onChange={(e) => set(f.key, e.target.value)}
          aria-invalid={marked.has(f.key) || undefined}
          className={cn(marked.has(f.key) && "border-st-flag-line bg-st-flag-bg")}
        />
      ))}
    </section>
  );
  const partiesSection = (
    <section aria-labelledby="parties" className="flex flex-col gap-3">
      <h2 id="parties" className="text-[13px] font-bold uppercase tracking-[0.5px] text-ink-muted">
        Votes by party (in figures)
      </h2>
      {parties.map((p) => {
        const key = partyKey(p.code);
        return (
          <Field
            key={p.code}
            id={`p-${p.code}`}
            label={p.code === OTHERS_CODE ? "All other parties, added up" : `${p.code} · ${p.name}`}
            hint={marked.has(key) ? "Check this figure against the sheet." : undefined}
            look="agent"
            mono
            inputMode="numeric"
            pattern="[0-9]*"
            autoComplete="off"
            value={values[key] ?? ""}
            onChange={(e) => set(key, e.target.value)}
            aria-invalid={marked.has(key) || undefined}
            className={cn(marked.has(key) && "border-st-flag-line bg-st-flag-bg")}
          />
        );
      })}
    </section>
  );

  return (
    <AgentShell
      subtitle={daySubtitle(state)}
      test={Boolean(form?.election.is_test)}
      headerExtra={
        <div className="flex flex-col gap-1">
          <span className="text-[13px] text-on-navy-muted">{correcting ? "Correction · " : ""}Check the figures</span>
          <h1 className="text-2xl font-bold leading-tight tracking-[-0.5px]">{form ? electionHeading(form.election) : label}</h1>
          <SheetCode code={setUp?.polling_unit?.code ?? setUp?.collation?.code} />
        </div>
      }
      footer={
        <>
          {/* Beside the button, so the reason is seen whatever is scrolled into view. */}
          {problem ? <Notice tone="error">{problem}</Notice> : null}
          {warning && !overridden ? (
            <div role="alertdialog" aria-labelledby="wrong-sheet-title" aria-describedby="wrong-sheet-message" className="flex flex-col gap-3">
              <Notice tone="warning">
                <p id="wrong-sheet-title" className="font-bold">Is this the right sheet?</p>
                <p id="wrong-sheet-message" className="mt-1">{warning.message}</p>
              </Notice>
              <Link
                href={formPath("capture", electionId, { correct: correcting ? "1" : null, retake: warning.id })}
                onClick={() => answer("retook")}
                className={buttonClass("primary", "agent")}
              >
                Retake photo
              </Link>
              <button
                type="button"
                onClick={() => {
                  answer("sent_anyway");
                  setOverridden(warning.id);
                  void send(warning.id);
                }}
                className="min-h-11 text-[15px] font-bold text-ink-secondary underline"
              >
                This is the right sheet, send it
              </button>
            </div>
          ) : (
            <Button size="agent" onClick={() => void send()} disabled={busy}>
              {busy ? "Saving…" : correcting ? `Send ${label} correction` : `Confirm and send ${label}`}
            </Button>
          )}
          <p className="text-center text-[13px] text-ink-muted">
            {complete ? "No signal? It saves on your phone and sends by itself later." : "Enter every figure to send."}
            {savedAt ? " What you type is kept on the phone as a draft." : ""}
          </p>
        </>
      }
    >
      <DayNotices state={state} />
      <ElectionTabs forms={state.forms} current={electionId} />
      {!state.loading && !form ? <Notice tone="error">This form is not on today&apos;s list.</Notice> : null}
      {form && state.ready && !setUp ? (
        <Notice tone="error">This form is not on the phone yet. Open today&apos;s forms with a connection.</Notice>
      ) : null}

      {photoItemId ? (
        <PhotoPreview outbox={state.outbox} photoItemId={photoItemId} label={label} />
      ) : (
        <Notice tone="warning">
          No photo for this form.{" "}
          <Link href={formPath("capture", electionId, { correct: correcting ? "1" : null })} className="font-bold underline">
            Take the photo first
          </Link>
          .
        </Notice>
      )}

      {setUp ? (
        <>
          <p className="text-[15px] leading-snug">
            Type each figure exactly as written on the <strong>{label}</strong> sheet, in the same order.
          </p>

          <Field
            id="sn"
            label="S/N printed on the sheet"
            look="agent"
            mono
            value={sn}
            onChange={(e) => setSn(e.target.value.slice(0, 30))}
            autoComplete="off"
          />

          {collationSheet ? (
            <>
              {partiesSection}
              {numberedSection}
            </>
          ) : (
            <>
              {numberedSection}
              {partiesSection}
            </>
          )}

          {correcting ? (
            <div className="flex flex-col gap-1.5">
              <label htmlFor="reason" className="text-sm font-bold">
                Why are you correcting it?
              </label>
              <textarea
                id="reason"
                value={reason}
                onChange={(e) => setReason(e.target.value.slice(0, 500))}
                rows={3}
                className="w-full rounded-xl border-[1.5px] border-field-line bg-surface px-4 py-3 text-[17px] text-ink"
              />
              <span className="text-[13px] text-ink-muted">The first result stays on record; this becomes a new version.</span>
            </div>
          ) : null}

          {findings.length > 0 ? (
            <Notice tone="warning">
              <p className="font-bold">Check these against the sheet</p>
              <ul className="mt-1.5 flex flex-col gap-1.5">
                {findings.map((f) => (
                  <li key={f.code}>
                    <strong>{KIND_LABEL[f.kind]}:</strong> {f.message}
                  </li>
                ))}
              </ul>
              <p className="mt-1.5">
                If the sheet really says this, send it as written. A reviewer will look at it. Nothing is changed.
              </p>
            </Notice>
          ) : null}

          <AgentReported form={setUp.collation?.form ?? "EC8A"} />
          <Link
            href={formPath("capture", electionId, { correct: correcting ? "1" : null })}
            onClick={() => answer("retook")}
            className={buttonClass("secondary", "agent")}
          >
            Take the photo again
          </Link>
        </>
      ) : null}
    </AgentShell>
  );
}
