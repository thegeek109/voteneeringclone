"use client";

import Link from "next/link";
import { useState } from "react";
import { api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { puHref } from "@/lib/review/review";
import {
  differenceNote,
  fmt,
  lagosClock,
  noCopyText,
  routeFor,
  signed,
  withQuery,
  type FigureLine,
  type Status,
  type UnitAnswer,
} from "@/lib/inec-comparison/comparison";
import { CARD, Footnote, H2, StatusPill } from "./parts";

export function unitSub(u: UnitAnswer): string {
  const p = u.polling_unit;
  return `${p.name}, ${p.ward} ward, ${p.lga}, ${p.state}.`;
}

export function UnitBody({ u, election, show, onChanged }: { u: UnitAnswer; election: string | null; show: Status | null; onChanged: () => void }) {
  return (
    <>
      <div className="flex flex-wrap items-start gap-5">
        <div className="flex min-w-0 flex-[2_1_620px] flex-col gap-5">
          <Figures u={u} />
          <section aria-label="The two sheets" className="flex flex-wrap gap-5">
            <AgentSheet u={u} />
            <InecSheet u={u} />
          </section>
        </div>
        <aside className="flex min-w-0 flex-[1_1_320px] flex-col gap-5">
          <Actions u={u} election={election} show={show} onChanged={onChanged} />
          <History u={u} />
        </aside>
      </div>
      <Footnote text={u.notice} />
    </>
  );
}

function Figures({ u }: { u: UnitAnswer }) {
  const rows: Array<FigureLine & { total?: boolean }> = [...u.lines, { ...u.total, total: true }];
  return (
    <section aria-label="Figures side by side" className={cn(CARD, "overflow-hidden")}>
      <div className="flex flex-wrap items-center justify-between gap-2.5 px-5 pb-3.5 pt-[18px]">
        <h2 className={cn(H2, "text-[22px]")}>Figures side by side</h2>
        <StatusPill status={u.status} large />
      </div>
      <p className="m-0 px-5 pb-3.5 text-[15px] leading-normal text-ink-secondary">{u.message}</p>
      <div className="overflow-x-auto border-t border-line">
        <table className="w-full min-w-[520px] border-collapse">
          <caption className="sr-only">Agent-reported and INEC (IReV) figures for {u.polling_unit.code}, with the difference</caption>
          <thead>
            <tr className="bg-surface-sunken text-xs font-bold text-ink-muted">
              <th scope="col" className="px-5 py-2.5 text-left font-bold">Party</th>
              <th scope="col" className="w-[130px] px-2 py-2.5 text-right font-bold">Agent-reported</th>
              <th scope="col" className="w-[130px] px-2 py-2.5 text-right font-bold">INEC (IReV)</th>
              <th scope="col" className="w-[110px] px-5 py-2.5 text-right font-bold">Difference</th>
            </tr>
          </thead>
          <tbody>
            {rows.map((r) => {
              const differs = !!r.difference;
              return (
                <tr key={r.code} className={cn("border-b border-line", differs ? "bg-cmp-diff-cell" : r.total && "bg-surface-sunken")}>
                  <th scope="row" className={cn("min-h-[50px] px-5 py-3 text-left text-[15px]", r.total ? "font-extrabold" : "font-semibold")}>
                    {r.name}
                  </th>
                  <td className={cn("px-2 py-3 text-right font-mono text-base", differs && "font-semibold")}>{fmt(r.agent)}</td>
                  <td className={cn("px-2 py-3 text-right font-mono text-base", differs && "font-semibold text-cmp-differs-fg")}>{fmt(r.inec)}</td>
                  <td className={cn("px-5 py-3 text-right font-mono text-base font-semibold", differs ? "text-cmp-differs-fg" : "text-ink-muted")}>
                    {signed(r.difference)}
                    {differs ? <span className="sr-only"> (differs)</span> : null}
                  </td>
                </tr>
              );
            })}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Sheet({ title, when, children, link }: { title: string; when: string; children: React.ReactNode; link?: { href: string; text: string } | null }) {
  return (
    <div className={cn(CARD, "flex flex-[1_1_280px] flex-col gap-2.5 px-[18px] py-4")}>
      <div className="flex items-baseline justify-between gap-2">
        <h3 className="m-0 font-display text-[17px] font-extrabold text-sr-head">{title}</h3>
        <span className="font-mono text-xs text-ink-muted">{when}</span>
      </div>
      <div className="flex min-h-[250px] items-center justify-center overflow-hidden rounded-md border border-line bg-surface-sunken">{children}</div>
      {link ? (
        <a href={link.href} target="_blank" rel="noreferrer" className="flex min-h-11 items-center text-sm font-bold text-sr-link underline-offset-2 hover:underline">
          {link.text}
        </a>
      ) : null}
    </div>
  );
}

/** A sheet's image; if it cannot be loaded, says so in words instead of a broken image. */
function SheetImage({ src, alt }: { src: string; alt: string }) {
  const [failed, setFailed] = useState<string | null>(null);
  if (failed === src) return <Empty text="The image could not be loaded from storage right now. The figures are shown." />;
  // eslint-disable-next-line @next/next/no-img-element
  return <img src={src} alt={alt} onError={() => setFailed(src)} className="max-h-[420px] w-full object-contain" />;
}

function Empty({ text }: { text: string }) {
  return <p className="m-0 max-w-[300px] p-4 text-center text-sm leading-relaxed text-ink-muted">{text}</p>;
}

function AgentSheet({ u }: { u: UnitAnswer }) {
  const photo = u.agent?.photo ?? null;
  const when = u.agent ? `${lagosClock(u.agent.received_at)} WAT` : "no result";
  return (
    <Sheet title="Agent’s photo" when={when} link={photo?.url ? { href: photo.url, text: "Open full photo" } : null}>
      {!u.agent ? (
        <Empty text="No agent has confirmed a result for this unit yet." />
      ) : photo?.url ? (
        // The original photo from its short-lived link; never resized or changed here.
        <SheetImage src={photo.url} alt={`The agent’s photo of the result sheet for ${u.polling_unit.code}`} />
      ) : (
        <Empty text={photo?.error ?? "This result was sent without a photo."} />
      )}
    </Sheet>
  );
}

function InecSheet({ u }: { u: UnitAnswer }) {
  const copy = u.inec?.copy ?? null;
  const when = u.inec
    ? `${lagosClock(u.inec.inec_uploaded_at ?? u.inec.found_at)} WAT`
    : u.inec_posted
      ? `posted ${lagosClock(u.inec_posted.at)} WAT`
      : "not posted";
  const isImage = copy?.content_type.startsWith("image/");
  const url = copy?.url ?? null;
  return (
    <Sheet
      title="INEC copy"
      when={when}
      link={url ? { href: url, text: isImage ? "Open full copy" : "Open INEC’s copy (PDF)" } : null}
    >
      {copy && !url ? (
        <Empty text={copy.error ?? "INEC’s image is not available right now. The figures are shown."} />
      ) : url && isImage ? (
        <SheetImage src={url} alt={`INEC’s copy of the result sheet for ${u.polling_unit.code}, from IReV`} />
      ) : copy ? (
        <Empty text="INEC’s copy is a PDF. Open it to see the sheet." />
      ) : (
        <Empty text={noCopyText(u.status, false, u.inec_posted !== null)} />
      )}
    </Sheet>
  );
}

function Actions({ u, election, show, onChanged }: { u: UnitAnswer; election: string | null; show: Status | null; onChanged: () => void }) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const sent = u.review.sent;
  const canSend = u.review.can_send && !busy;
  const send = async () => {
    if (!election) return;
    setBusy(true);
    setError(null);
    try {
      await api(`/inec-comparison/units/${encodeURIComponent(u.polling_unit.code)}/review`, { method: "POST", json: { election_id: election } });
      onChanged();
    } catch (e) {
      setError(e instanceof Error ? e.message : String(e));
    } finally {
      setBusy(false);
    }
  };
  const note = sent
    ? `Sent at ${lagosClock(sent.at)} by ${sent.by}. A reviewer decides which copy is right. Neither figure changes.`
    : u.status === "differs"
      ? "A reviewer decides which copy is right. Neither figure changes until they do."
      : u.status === "match"
        ? "Nothing to review. The sheets match."
        : "Nothing to compare yet.";
  const step = (code: string | null) => (code ? withQuery(routeFor("polling_unit", code), { election, show }) : null);
  const prev = step(u.ward_differences.previous);
  const next = step(u.ward_differences.next);
  const stepClass = "flex min-h-12 flex-[1_1_130px] items-center justify-center rounded-[10px] border-[1.5px] text-sm font-extrabold no-underline";
  return (
    <section aria-label="Actions" className={cn(CARD, "flex flex-col gap-3 px-5 py-[18px]")}>
      <h2 className={H2}>What to do</h2>
      <button
        type="button"
        onClick={send}
        disabled={!canSend}
        className={cn(
          "min-h-14 rounded-xl text-base font-extrabold",
          canSend ? "bg-sr-accent text-sr-on-accent hover:brightness-95" : "cursor-default bg-surface-sunken text-ink-muted",
        )}
      >
        {busy ? "Sending…" : sent ? "Sent to the review queue" : "Send to the review queue"}
      </button>
      <p className="m-0 text-[13px] leading-normal text-ink-muted">{note}</p>
      {error ? <p role="alert" className="m-0 text-[13px] font-bold text-alert-fg">{error}</p> : null}
      {u.agent ? (
        <Link href={puHref(u.polling_unit.code, election)} className="flex min-h-11 items-center text-sm font-bold text-sr-link underline-offset-2 hover:underline">
          Open the agent’s submission
        </Link>
      ) : null}
      <div className="flex flex-wrap gap-2.5">
        {prev ? (
          <Link href={prev} className={cn(stepClass, "border-sr-head text-sr-head")}>Previous difference</Link>
        ) : (
          <span aria-disabled="true" className={cn(stepClass, "cursor-default border-transparent bg-surface-sunken text-ink-muted")}>Previous difference</span>
        )}
        {next ? (
          <Link href={next} className={cn(stepClass, "border-sr-head text-sr-head")}>Next difference</Link>
        ) : (
          <span aria-disabled="true" className={cn(stepClass, "cursor-default border-transparent bg-surface-sunken text-ink-muted")}>Next difference</span>
        )}
      </div>
      <p className="m-0 text-xs text-ink-muted">{differenceNote(u.ward_differences.count, u.polling_unit.ward)}</p>
    </section>
  );
}

function History({ u }: { u: UnitAnswer }) {
  return (
    <section aria-label="History" className={cn(CARD, "flex flex-col gap-3 px-5 py-[18px]")}>
      <h2 className={H2}>History of this unit</h2>
      {u.history.length === 0 ? (
        <p className="m-0 text-sm text-ink-muted">Nothing has happened here yet.</p>
      ) : (
        <ol className="m-0 flex list-none flex-col gap-3 p-0">
          {u.history.map((h, i) => (
            <li key={`${h.at}-${i}`} className="flex gap-3.5 text-sm leading-snug">
              <span className="w-12 flex-none font-mono text-ink-muted">{lagosClock(h.at)}</span>
              <span>{h.text}</span>
            </li>
          ))}
        </ol>
      )}
    </section>
  );
}
