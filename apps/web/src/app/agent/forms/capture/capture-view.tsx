"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useRef, useState } from "react";
import { AgentShell } from "@/components/agent-shell";
import { Button, buttonClass, Notice } from "@/components/ui";
import { currentPosition } from "@/lib/agent/position";
import { cameraOffReason, cameraOn, electionHeading, formLabel, formPath, FORMS_PATH } from "@/lib/election-day/day";
import { useElectionDay } from "@/lib/election-day/use-election-day";
import { OutboxError } from "@/lib/outbox/outbox";
import { PhotoRefused } from "@/lib/outbox/photo";
import { DayNotices, daySubtitle, ElectionTabs, PhotoPreview, SheetCode, sheetKicker, useSignInGuard } from "../form-parts";

/**
 * Step 1 of a form: photograph its EC8A with the phone's own camera app
 * (file input with capture), then show a small preview. The original bytes
 * are saved on the phone unchanged and sent in the background.
 */
/**
 * One screen per form: keyed by its address, so moving to another election's
 * form (after a send, or a tab) starts clean instead of keeping the last
 * form's photo, figures or draft (the app keeps visited pages alive).
 */
export function CaptureView() {
  const params = useSearchParams();
  // "Retake photo" from a wrong-sheet warning (spec 8.23) names the warning: a fresh
  // screen, never the kept-alive one still holding the wrong photo.
  return <CaptureViewScreen key={(params.get("election") ?? "") + "|" + (params.get("correct") ?? "") + "|" + (params.get("retake") ?? "")} />;
}

function CaptureViewScreen() {
  const params = useSearchParams();
  const electionId = params.get("election") ?? "";
  const correcting = params.get("correct") === "1";
  // Arrived here after sending another election's result.
  const after = params.get("after");
  const state = useElectionDay();
  useSignInGuard(state.signedOut);
  const form = state.forms.find((f) => f.election.id === electionId) ?? null;
  const setUp = state.outbox?.election(electionId) ?? null;

  const input = useRef<HTMLInputElement>(null);
  const [busy, setBusy] = useState(false);
  const [problem, setProblem] = useState<string | null>(null);
  const [photoId, setPhotoId] = useState<string | null>(null);

  async function onFile(file: File | undefined) {
    if (!file || !state.outbox) return;
    setBusy(true);
    setProblem(null);
    try {
      const position = await currentPosition(5_000);
      const photo = await state.outbox.addPhoto(file, position, electionId);
      setPhotoId(photo.id);
    } catch (e) {
      setProblem(
        e instanceof PhotoRefused || e instanceof OutboxError
          ? e.message
          : "The phone could not save this photo. Take it again.",
      );
    } finally {
      setBusy(false);
      if (input.current) input.current.value = "";
    }
  }

  const label = formLabel(form, setUp);
  const heading = form ? electionHeading(form.election) : label;
  // The button's rule is cameraOn (unchanged by B7); the reason line is only a message.
  const camera = { busy, loading: state.loading, ready: state.ready, error: state.error, hasSetUp: setUp !== null };
  const canShoot = cameraOn(camera);
  const cameraOff = cameraOffReason(camera);
  const sentBefore = after ? state.forms.find((f) => f.election.id === after) ?? null : null;
  const openCamera = () => input.current?.click();

  return (
    <AgentShell
      subtitle={daySubtitle(state)}
      test={Boolean(form?.election.is_test)}
      headerExtra={
        <div className="flex flex-col gap-1">
          <span className="text-[13px] text-on-navy-muted">
            {correcting ? "Correction · " : ""}{sheetKicker(state)}
          </span>
          <h1 className="text-2xl font-bold leading-tight tracking-[-0.5px]">{heading}</h1>
          <SheetCode code={setUp?.polling_unit?.code ?? setUp?.collation?.code} />
        </div>
      }
      footer={
        photoId ? (
          <>
            <Link
              href={formPath("confirm", electionId, { photo: photoId, correct: correcting ? "1" : null })}
              className={buttonClass("primary", "agent")}
            >
              Continue: enter the figures
            </Link>
            <Button variant="secondary" size="agent" onClick={openCamera} disabled={busy}>
              Take the photo again
            </Button>
          </>
        ) : (
          <>
            {cameraOff ? (
              <p role="status" className="text-center text-[13px] text-ink-muted">
                {cameraOff}
              </p>
            ) : null}
            <Button size="agent" onClick={openCamera} disabled={!canShoot}>
              {busy ? "Saving the photo…" : "Take photo of the sheet"}
            </Button>
            <Link href={FORMS_PATH} className={buttonClass("secondary", "agent")}>
              Back to today&apos;s forms
            </Link>
          </>
        )
      }
    >
      <DayNotices state={state} />
      <ElectionTabs forms={state.forms} current={electionId} />
      {sentBefore && !photoId ? (
        <Notice tone="ok">
          <strong>{sentBefore.title} saved.</strong> It sends by itself when there is a connection. Now the {label}{" "}
          result sheet.
        </Notice>
      ) : null}
      {!state.loading && !form ? (
        <Notice tone="error">This form is not on today&apos;s list. Go back to today&apos;s forms.</Notice>
      ) : null}
      {form && state.ready && !setUp ? <Notice tone="error">This form is not on the phone yet. Open today&apos;s forms with a connection.</Notice> : null}

      {form ? (
        <>
          <ol className="flex list-decimal flex-col gap-2 pl-5 text-[15px] leading-snug">
            <li>
              Make sure it is the <strong>{label}</strong>{" "}
              {setUp?.collation ? `${setUp.collation.form_title.toLowerCase()} (${setUp.collation.form})` : "result sheet"}.
            </li>
            <li>Lay it flat in good light. All four edges in the picture.</li>
            <li>Take the photo with the phone&apos;s camera, then check the preview.</li>
          </ol>
          <p className="text-[13px] leading-snug text-ink-muted">
            Only a photo taken just now can be sent: photos from the gallery are refused. The original is kept exactly
            as taken, with its time and location.
          </p>
        </>
      ) : null}

      <input
        ref={input}
        type="file"
        accept="image/jpeg"
        capture="environment"
        className="sr-only"
        tabIndex={-1}
        aria-hidden="true"
        onChange={(e) => void onFile(e.target.files?.[0])}
      />

      {problem ? <Notice tone="error">{problem}</Notice> : null}
      {photoId ? <PhotoPreview outbox={state.outbox} photoItemId={photoId} label={label} /> : null}
    </AgentShell>
  );
}
