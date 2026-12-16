"use client";

import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useCallback, useEffect, useState } from "react";
import {
  Chip,
  EscalateDialog,
  LINK,
  NoteDialog,
  PRIMARY,
  SECONDARY,
  SMALL,
  SourcesNote,
  TestDataNote,
  TH,
  TypeFiguresDialog,
  type TypedFigures,
} from "@/components/inec";
import { PhotoViewer } from "@/components/photo-viewer";
import { Mono, Panel } from "@/components/results";
import { Notice } from "@/components/ui";
import { api } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { formatDateTimeLagos } from "@/lib/format/datetime";
import { formatPhone } from "@/lib/format/phone";
import {
  escalationTone,
  evidencePackUrl,
  lineCheck,
  listHref,
  signed,
  statusTone,
  type PuComparison,
  type Urgency,
} from "@/lib/inec/inec";
import { areaName } from "@/lib/format/area";

const REFRESH_MS = 30_000;
const TD = "px-3 py-2.5";

const timeFormat = new Intl.DateTimeFormat("en-GB", { timeZone: "Africa/Lagos", hour: "2-digit", minute: "2-digit", hour12: false });
function hhmm(iso: string | null | undefined): string {
  return iso ? timeFormat.format(new Date(iso)) : "—";
}

function message(e: unknown): string {
  return e instanceof Error ? e.message : String(e);
}

type Dialog = "escalate" | "explain" | "type" | null;

export function InecPuView() {
  const params = useSearchParams();
  const code = params.get("code") ?? "";
  const election = params.get("election");
  const path = code ? `/inec/polling-units/${encodeURIComponent(code)}${election ? `?election=${election}` : ""}` : null;

  const [data, setData] = useState<{ path: string; detail: PuComparison } | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [tick, setTick] = useState(0);
  const [only, setOnly] = useState(false);
  const [dialog, setDialog] = useState<Dialog>(null);
  const [busy, setBusy] = useState(false);
  const [actionError, setActionError] = useState<string | null>(null);
  const [done, setDone] = useState<string | null>(null);
  const reload = useCallback(() => setTick((t) => t + 1), []);

  useEffect(() => {
    if (!path) return;
    let stop = false;
    const load = () =>
      api<PuComparison>(path).then(
        (detail) => {
          if (stop) return;
          setData({ path, detail });
          setError(null);
        },
        (e: unknown) => !stop && setError(message(e)),
      );
    void load();
    const timer = setInterval(load, REFRESH_MS);
    return () => {
      stop = true;
      clearInterval(timer);
    };
  }, [path, tick]);

  if (!code) return <Notice tone="warning">No polling unit was chosen. Open one from the INEC comparison list.</Notice>;
  const d = data?.path === path ? data.detail : null;
  if (!d) {
    return error ? <Notice tone="error">Could not load polling unit {code}: {error}</Notice> : <p className="m-0 text-ink-muted">Loading the polling unit…</p>;
  }

  const pu = d.polling_unit;
  const subject = `${pu.name} · ${pu.code} · ${pu.lga_name} · ${d.election.name}`;
  const tone = statusTone(d.status);
  const typed = d.reading?.source === "typed";
  const lines = only ? d.lines.filter((l) => l.differs || l.missing || (l.unsure && !typed)) : d.lines;
  const openCases = d.escalations.filter((e) => e.status !== "closed");
  const base = `/inec/polling-units/${encodeURIComponent(pu.code)}`;

  async function act(run: () => Promise<unknown>, success: string) {
    setBusy(true);
    setDone(null);
    setActionError(null);
    try {
      await run();
      setDialog(null);
      if (success) setDone(success);
      reload();
    } catch (e) {
      setActionError(message(e));
    } finally {
      setBusy(false);
    }
  }

  const escalate = (urgency: Urgency, reason: string) =>
    act(async () => {
      const r = await api<{ case: string; created: boolean }>(`${base}/escalations`, {
        method: "POST",
        json: { election_id: d.election.id, urgency, reason },
      });
      setDone(`${r.created ? "Sent to the legal team" : "Already with the legal team"} as ${r.case}.`);
    }, "");
  const explain = (reason: string) =>
    act(() => api(`${base}/explain`, { method: "POST", json: { election_id: d.election.id, reason } }), "Marked explained.");
  const readAgain = () =>
    act(
      () => api(`${base}/read-again`, { method: "POST", json: { election_id: d.election.id } }),
      "Queued: the system will read INEC's image again.",
    );
  const typeFigures = (t: TypedFigures) =>
    act(
      () => api(`${base}/irev-figures`, { method: "POST", json: { election_id: d.election.id, document_id: d.document?.id, ...t } }),
      "Your reading of INEC's image is saved.",
    );

  const findingTone = tone === "danger" ? "border-alert bg-alert-bg text-alert-fg" : tone === "flag" ? "border-st-flag-line bg-st-flag-bg text-st-flag-fg" : tone === "ok" ? "border-transparent bg-st-ok-bg text-st-ok-fg" : "border-line bg-surface-sunken text-ink-secondary";

  return (
    <>
      <nav aria-label="Breadcrumb" className="flex flex-wrap items-center gap-1.5 text-sm text-ink-muted">
        <Link className={LINK} href={listHref("attention", d.election.id)}>INEC comparison</Link>
        <span aria-hidden="true">›</span>
        <span className="font-bold text-ink-secondary">{areaName(pu.lga_name)}</span>
        <span aria-hidden="true">›</span>
        <span className="font-bold text-ink-secondary">{areaName(pu.ward_name)}</span>
        <span aria-hidden="true">›</span>
        <span aria-current="page" className="font-bold text-ink">{pu.name}</span>
        <span className="ml-auto text-[13px]">{d.election.name}</span>
      </nav>

      <div className="flex flex-wrap items-start justify-between gap-3.5">
        <div className="flex flex-col gap-1.5">
          <div className="flex flex-wrap items-center gap-2.5">
            <h1 className="m-0 text-[32px] font-extrabold leading-tight tracking-[-0.6px]">{pu.name}</h1>
            <Mono className="whitespace-nowrap text-base font-medium text-ink-muted">{pu.code}</Mono>
            <Chip tone={tone}>{d.status_label}</Chip>
            {d.explained ? <Chip tone="explained">Explained</Chip> : null}
            {openCases.map((e) => (
              <Chip key={e.id} tone="danger">
                Escalated · <span className="font-mono">{e.case}</span>
              </Chip>
            ))}
          </div>
          <p className="m-0 text-sm text-ink-muted">
            {areaName(pu.lga_name)} LGA · {areaName(pu.ward_name)} ward
            {d.agent?.agent_name ? (
              <>
                {" "}· Agent: {d.agent.agent_name}
                {d.agent.agent_phone ? (
                  <>
                    {" "}(call <a className={LINK} href={`tel:${d.agent.agent_phone}`}><Mono className="font-medium">{formatPhone(d.agent.agent_phone)}</Mono></a>)
                  </>
                ) : null}
              </>
            ) : null}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {d.can.act && d.status ? (
            <button type="button" className={PRIMARY} onClick={() => { setActionError(null); setDialog("escalate"); }}>
              Escalate
            </button>
          ) : null}
          {d.can.act && d.status && d.status !== "match" && !d.explained ? (
            <button type="button" className={SECONDARY} onClick={() => { setActionError(null); setDialog("explain"); }}>
              Mark explained
            </button>
          ) : null}
          <a className={SECONDARY} href={evidencePackUrl(pu.code, d.election.id)}>
            Evidence pack
          </a>
        </div>
      </div>

      {done ? <Notice tone="ok">{done}</Notice> : null}
      {actionError && dialog === null ? <Notice tone="error">{actionError}</Notice> : null}
      {error ? <Notice tone="warning">Could not refresh: {error}</Notice> : null}

      <section aria-labelledby="find-h" className={cn("flex flex-col gap-1 rounded-[10px] border-[1.5px] px-[18px] py-4", findingTone)}>
        <h2 id="find-h" className="m-0 text-base font-extrabold">
          {d.status_label}
          {d.leader_agent.length && d.leader_irev.length && d.status === "leader_changes"
            ? `: ${d.leader_agent.join(" and ")} on our sheet, ${d.leader_irev.join(" and ")} on IReV`
            : ""}
        </h2>
        <p className="m-0 text-sm leading-normal">
          {/* The heading already names the leaders. */}
          {d.status === "leader_changes" ? d.summary.replace(/^Leader: [^.]*\. /, "") : d.summary}
          {d.status === "leader_changes" || d.status === "differs" ? " Compare the two images before acting." : ""}
        </p>
        {d.explained ? (
          <p className="m-0 mt-1 text-sm">
            <strong>Explained</strong> by {d.explained.by} at <Mono>{hhmm(d.explained.at)}</Mono>: {d.explained.reason}
          </p>
        ) : null}
      </section>

      <div className="flex flex-wrap gap-[18px]">
        <Panel label="Our agent's photo" className="min-w-0 flex-[1_1_440px] overflow-hidden">
          <div className="flex flex-wrap justify-between gap-x-3 gap-y-1.5 border-b border-line px-4 py-3">
            <h2 className="m-0 text-[15px] font-extrabold">Our agent&apos;s photo</h2>
            <span className="text-[13px] text-ink-muted">
              {d.agent ? <>Received <Mono className="font-medium">{hhmm(d.agent.received_at)}</Mono> · version {d.agent.version_number}</> : "No current agent result"}
            </span>
          </div>
          <div className="flex flex-col gap-2.5 px-4 py-3.5">
            <PhotoViewer
              photoId={d.agent?.photo_id ?? null}
              caption="The original, unchanged"
              empty={d.agent ? "No photo was sent with this version." : "Our agent has not sent a result that counts."}
            />
            {d.agent?.photo_sha256 ? (
              <span className="break-all text-xs text-ink-muted">
                SHA-256 checked on arrival: <Mono className="font-medium">{d.agent.photo_sha256}</Mono>
              </span>
            ) : null}
          </div>
        </Panel>
        <Panel label="INEC IReV image" className="min-w-0 flex-[1_1_440px] overflow-hidden">
          <div className="flex flex-wrap justify-between gap-x-3 gap-y-1.5 border-b border-line px-4 py-3">
            <h2 className="m-0 text-[15px] font-extrabold">INEC IReV image</h2>
            <span className="text-[13px] text-ink-muted">
              {d.document ? (
                <>
                  {d.document.inec_uploaded_at ? <>Uploaded by INEC <Mono className="font-medium">{hhmm(d.document.inec_uploaded_at)}</Mono> · </> : null}
                  found <Mono className="font-medium">{hhmm(d.document.found_at)}</Mono>
                </>
              ) : (
                "Not on IReV yet"
              )}
            </span>
          </div>
          <div className="flex flex-col gap-2.5 px-4 py-3.5">
            <PhotoViewer
              photoId={d.document?.id ?? null}
              viewPath={d.document ? `/inec/documents/${d.document.id}/view` : undefined}
              caption="Our stored copy"
              alt="The EC8A image INEC published on IReV (our stored copy)"
              empty="INEC has not published this unit yet."
            />
            {d.document ? (
              <span className="flex flex-wrap justify-between gap-2 text-xs text-ink-muted">
                <span>
                  Copy stored; INEC may replace theirs.
                  {d.earlier_documents ? ` ${d.earlier_documents} earlier image${d.earlier_documents === 1 ? "" : "s"} kept.` : ""}
                  {d.document.is_test_data ? " Test data." : ""}
                </span>
                <a className={LINK} href={d.document.source_url} target="_blank" rel="noreferrer">Open on IReV</a>
              </span>
            ) : null}
          </div>
        </Panel>
      </div>

      <div className="flex flex-wrap items-start gap-[18px]">
        <Panel label="Figures in EC8A order" className="min-w-0 flex-[2_1_620px] overflow-hidden">
          <div className="flex flex-wrap items-center justify-between gap-2.5 border-b border-line px-4 py-3.5">
            <div className="flex flex-col gap-0.5">
              <h2 className="m-0 text-[17px] font-extrabold">Figures in EC8A order</h2>
              <span className="text-[13px] text-ink-muted">
                <Mono>{d.differing_lines}</Mono> of <Mono>{d.lines.length}</Mono> lines differ
              </span>
            </div>
            <button
              type="button"
              aria-pressed={only}
              onClick={() => setOnly((o) => !o)}
              className={cn(
                "inline-flex min-h-11 items-center rounded-full border-[1.5px] px-3 text-[13px] font-extrabold",
                only ? "border-brand bg-brand text-on-brand" : "border-line text-ink",
              )}
            >
              Only differences
            </button>
          </div>
          {d.lines.length === 0 ? (
            <p className="m-0 px-4 py-5 text-sm text-ink-muted">
              {d.document ? "INEC's image is stored. The system is reading it; the figures appear here when it has." : "Nothing to compare line by line until INEC publishes this unit."}
            </p>
          ) : (
            <div className="relative overflow-x-auto">
              <table className="w-full min-w-[600px] border-collapse text-sm">
                <thead>
                  <tr className="bg-surface-sunken">
                    <th scope="col" className={cn(TH, "w-11 pl-4")}>#</th>
                    <th scope="col" className={TH}>Line</th>
                    <th scope="col" className={cn(TH, "text-right")}>Agent-reported</th>
                    <th scope="col" className={cn(TH, "text-right")}>
                      INEC IReV
                      <br />
                      <span className="font-semibold">{typed ? "typed by a person" : "read by the system"}</span>
                    </th>
                    <th scope="col" className={cn(TH, "text-right")}>IReV − agent</th>
                    <th scope="col" className={cn(TH, "pr-4")}>Check</th>
                  </tr>
                </thead>
                <tbody>
                  {lines.map((l) => {
                    const check = lineCheck(l, typed);
                    const marked = check.label !== "Match";
                    return (
                      <tr key={l.key} className={cn("border-t border-line", marked && "bg-st-flag-bg/50")}>
                        <td className={cn(TD, "pl-4 font-mono text-ink-muted", marked && "shadow-[inset_4px_0_0_var(--st-flag-fg)]")}>{l.number ?? ""}</td>
                        <th scope="row" className={cn(TD, "text-left", marked ? "font-extrabold" : "font-medium")}>{l.label}</th>
                        <td className={cn(TD, "text-right font-mono", marked && "font-bold")}>{l.agent ?? "—"}</td>
                        <td className={cn(TD, "text-right font-mono", marked && "font-bold")}>{l.irev ?? "—"}</td>
                        <td className={cn(TD, "text-right font-mono font-bold", l.differs ? "text-st-flag-fg" : "text-ink-muted")}>
                          {l.kind === "sn" ? (l.differs ? "differs" : "") : signed(l.difference)}
                        </td>
                        <td className={cn(TD, "pr-4")}>
                          <Chip tone={check.tone}>{check.label}</Chip>
                        </td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          <p className="m-0 border-t border-line px-4 py-3 text-[13px] leading-normal text-ink-muted">
            <strong className="text-ink">Agent-reported</strong> is what our agent confirmed.{" "}
            <strong className="text-ink">INEC IReV</strong> is the system&apos;s reading of the image INEC published; it can
            misread, so a difference is a reason to look, not a finding. Nothing here changes our agent&apos;s figures.
          </p>
        </Panel>

        <aside className="flex min-w-0 flex-[1_1_300px] flex-col gap-[18px]">
          <Panel label="What happened" className="flex flex-col gap-3 p-4">
            <h2 className="m-0 text-[17px] font-extrabold">What happened</h2>
            <ol className="m-0 flex list-none flex-col gap-3 p-0">
              {d.timeline.map((e, i) => (
                <li key={i} className="grid grid-cols-[52px_1fr] gap-2.5 text-[13px] leading-snug">
                  <span className="font-mono text-ink-muted" title={formatDateTimeLagos(e.at)}>{hhmm(e.at)}</span>
                  <span>{e.text}</span>
                </li>
              ))}
            </ol>
          </Panel>

          {d.document ? (
            <Panel label="Reading of INEC's image" className="flex flex-col gap-2.5 p-4">
              <h2 className="m-0 text-[17px] font-extrabold">Reading of INEC&apos;s image</h2>
              <p className="m-0 text-[13px] leading-normal text-ink-muted">
                {d.reading ? (
                  <>
                    {d.reading.source === "typed" ? "Typed by " : "Read with "}
                    <Mono className="font-medium">{d.reading.by}</Mono> at <Mono className="font-medium">{hhmm(d.reading.at)}</Mono>
                    {d.reading.number > 1 ? ` (reading ${d.reading.number}; earlier ones are kept)` : ""}.{" "}
                    {d.reading.source === "typed"
                      ? "Taken as read by a person."
                      : d.reading.unsure.length
                        ? `Unsure of ${d.reading.unsure.length} value${d.reading.unsure.length === 1 ? "" : "s"}.`
                        : "Sure of every figure."}
                    {d.reading.note ? ` Note: ${d.reading.note}` : ""}
                  </>
                ) : (
                  "Not read yet."
                )}{" "}
                If the image looks different to you, read it again or type the figures by hand; both are recorded.
              </p>
              {d.read_pending ? <p className="m-0 text-[13px] font-bold">Waiting for the system to read it again…</p> : null}
              {d.can.act ? (
                <div className="flex flex-wrap gap-2">
                  <button type="button" className={SMALL} disabled={busy || d.read_pending} onClick={() => void readAgain()}>
                    Read again
                  </button>
                  <button type="button" className={SMALL} disabled={busy} onClick={() => { setActionError(null); setDialog("type"); }}>
                    Type IReV figures
                  </button>
                </div>
              ) : null}
            </Panel>
          ) : null}

          {d.escalations.length ? (
            <Panel label="Escalations" className="flex flex-col gap-2.5 p-4">
              <h2 className="m-0 text-[17px] font-extrabold">Escalations</h2>
              <ul className="m-0 flex list-none flex-col gap-2 p-0">
                {d.escalations.map((e) => (
                  <li key={e.id} className="flex flex-wrap items-center gap-2 text-[13px]">
                    <Mono>{e.case}</Mono>
                    <Chip tone={e.urgency === "act_now" ? "danger" : "none"}>{e.urgency_label}</Chip>
                    <Chip tone={escalationTone(e.status)}>{e.status_label}</Chip>
                  </li>
                ))}
              </ul>
              <Link className={LINK} href="/room/legal">Open the legal desk</Link>
            </Panel>
          ) : null}
        </aside>
      </div>

      <SourcesNote notice={d.notice} />
      {d.is_test_data ? <TestDataNote text={d.test_data_notice} /> : null}

      {d.can.act ? (
        <>
      <EscalateDialog
        open={dialog === "escalate"}
        subject={subject}
        finding={d.status ? { label: d.status_label, text: d.summary, tone } : null}
        irevFoundAt={d.document ? hhmm(d.document.found_at) : null}
        busy={busy}
        error={actionError}
        onCancel={() => setDialog(null)}
        onConfirm={(u, r) => void escalate(u, r)}
      />
      <NoteDialog
        open={dialog === "explain"}
        title="Mark explained"
        subject={subject}
        label="Why is this difference not a problem? (required)"
        what="Recorded with your name and the time. It stops counting by itself if our agent sends a correction or INEC's image is read again."
        confirm="Mark explained"
        busy={busy}
        error={actionError}
        onCancel={() => setDialog(null)}
        onConfirm={(n) => void explain(n)}
      />
      <TypeFiguresDialog
        open={dialog === "type"}
        subject={subject}
        lines={d.lines.length ? d.lines : d.form_lines}
        busy={busy}
        error={actionError}
        onCancel={() => setDialog(null)}
        onConfirm={(t) => void typeFigures(t)}
      />
        </>
      ) : null}
    </>
  );
}
