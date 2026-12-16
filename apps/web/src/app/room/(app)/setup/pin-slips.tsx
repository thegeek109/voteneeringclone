"use client";

import { useEffect, useState } from "react";
import { LgaSearch } from "@/components/lga-search";
import { SmsMessageStatus, useSmsState } from "@/components/sms-status";
import { Badge, Button, Notice } from "@/components/ui";
import { bulkPinRequests, SLIP_NOTE, slipArea, slipScopeLabel, spacedPin, type Deliver } from "@/lib/agents/pins";
import { api, ApiError } from "@/lib/api/client";
import type { Area, PinSlip, PinSlips } from "@/lib/api/types";
import { batchSummary, smsStatusLabel, type SmsMessage } from "@/lib/sms/sms";
import { formatCount } from "@/lib/format/number";
import { formatPhone } from "@/lib/format/phone";
import { areaName } from "@/lib/format/area";

const LEAVE_WARNING =
  "The PINs on this page are shown once. Leaving or reloading it loses them, and you would have to generate new ones.";

/**
 * Bulk PINs for one LGA or ward (admins only), for the election day chosen
 * on the screen (TEST days included): its polling-unit agents and its ward
 * and LGA coalition agents. Choose, confirm, then either a print-ready page
 * of slips ("Show") or each message's status ("Send by SMS"). Shown PINs live
 * only in this page's memory: they are never saved to a file or the browser,
 * and leaving the page loses them. SMS messages never return a PIN.
 */
export function PinSlipsPanel({
  dayId,
  dayLabel,
  onClose,
  onIssued,
}: {
  dayId: string | null;
  dayLabel: string | null;
  onClose: () => void;
  onIssued: () => void;
}) {
  const [lga, setLga] = useState<Area | null>(null);
  const [wards, setWards] = useState<Area[] | null>(null);
  const lgaId = lga?.id ?? "";
  const [wardId, setWardId] = useState("");
  const [onlyWithout, setOnlyWithout] = useState(true);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [progress, setProgress] = useState<string | null>(null);
  const [slips, setSlips] = useState<{ title: string; data: PinSlips; problem: string | null } | null>(null);
  const [deliver, setDeliver] = useState<Deliver>("show");
  const [batch, setBatch] = useState<{ title: string; id: string; items: PinSlip[]; problem: string | null } | null>(null);
  const { state: sms } = useSmsState();
  const smsReady = sms?.ready === true;

  useEffect(() => {
    if (!lgaId) return;
    api<Area[]>(`/lgas/${lgaId}/wards`)
      .then(setWards)
      .catch((e) => setError(e instanceof ApiError ? e.message : String(e)));
  }, [lgaId]);

  const ward = wards?.find((w) => w.id === wardId) ?? null;
  const scope = lga ? slipScopeLabel(areaName(lga.name), ward ? areaName(ward.name) : null) : "";

  async function generate() {
    setError(null);
    setBusy(true);
    // One call per ward (see bulkPinRequests). Slips already made are kept
    // even if a later ward fails: that ward's PINs did not change.
    const items: PinSlips["items"] = [];
    let problem: string | null = null;
    const batchId = deliver === "sms" ? crypto.randomUUID() : undefined;
    for (const request of bulkPinRequests(lgaId, ward, wards ?? [], onlyWithout, { dayId, deliver, batchId })) {
      setProgress(request.label);
      try {
        const part = await api<PinSlips>("/agents/pins", { method: "POST", json: request.body });
        items.push(...part.items);
      } catch (e) {
        problem = `${request.label}: ${e instanceof ApiError ? e.message : String(e)}`;
        break;
      }
    }
    setProgress(null);
    setBusy(false);
    if (items.length === 0 && problem) {
      setError(problem);
      return;
    }
    const stopped = problem
      ? `Stopped at ${problem} Nothing changed there or after it; ${deliver === "sms" ? "send" : "generate"} those wards again.`
      : null;
    if (batchId) setBatch({ title: scope, id: batchId, items, problem: stopped });
    else setSlips({ title: scope, data: { count: items.length, items }, problem: stopped });
    setConfirming(false);
    onIssued();
  }

  if (batch) {
    return (
      <SmsBatchPanel
        title={batch.title}
        batchId={batch.id}
        issued={batch.items}
        problem={batch.problem}
        onDone={() => {
          setBatch(null);
          onClose();
        }}
      />
    );
  }

  if (slips) {
    return (
      <SlipsPage
        title={slips.title}
        slips={slips.data}
        problem={slips.problem}
        onDone={() => {
          setSlips(null);
          onClose();
        }}
      />
    );
  }

  return (
    <div className="mx-5 mb-4 flex flex-col gap-4 rounded-xl border border-line bg-surface-sunken p-4">
      <div className="flex items-center gap-3">
        <h3 className="mr-auto text-[15px] font-extrabold">Print PIN slips for an area</h3>
        <button type="button" onClick={onClose} className="min-h-11 text-sm font-bold text-brand">
          Close
        </button>
      </div>
      <div className="flex flex-wrap items-start gap-4">
        <LgaSearch
          value={lga}
          onChange={(l) => {
            setLga(l);
            setWards(null);
            setWardId("");
            setConfirming(false);
          }}
        />
        <label className="flex min-w-[200px] flex-1 flex-col gap-1.5 text-[13px] font-bold text-ink-muted">
          Ward
          <select
            value={wardId}
            disabled={!wards}
            onChange={(e) => {
              setWardId(e.target.value);
              setConfirming(false);
            }}
            className="min-h-11 rounded-xl border-[1.5px] border-line bg-surface px-3 text-[15px] font-semibold text-ink disabled:opacity-60"
          >
            <option value="">The whole LGA</option>
            {wards?.map((w) => (
              <option key={w.id} value={w.id}>
                {areaName(w.name)}
              </option>
            ))}
          </select>
        </label>
      </div>
      <label className="flex min-h-11 items-center gap-3 text-[15px]">
        <input
          type="checkbox"
          checked={onlyWithout}
          onChange={(e) => {
            setOnlyWithout(e.target.checked);
            setConfirming(false);
          }}
          className="size-5 accent-brand"
        />
        Only agents without a PIN
      </label>
      <fieldset className="m-0 flex flex-col gap-1 border-0 p-0">
        <legend className="mb-1 text-[15px] font-bold">How will the agents get their PINs?</legend>
        <label className="flex min-h-11 items-center gap-3 text-[15px]">
          <input
            type="radio"
            name="slips-deliver"
            checked={deliver === "show"}
            onChange={() => {
              setDeliver("show");
              setConfirming(false);
            }}
            className="size-5 accent-brand"
          />
          Show: print slips here
        </label>
        <label className={`flex min-h-11 items-center gap-3 text-[15px] ${smsReady ? "" : "text-ink-muted"}`}>
          <input
            type="radio"
            name="slips-deliver"
            disabled={!smsReady}
            checked={deliver === "sms"}
            onChange={() => {
              setDeliver("sms");
              setConfirming(false);
            }}
            className="size-5 accent-brand"
          />
          Send by SMS
          {!smsReady ? <Badge tone="none">Not set up yet</Badge> : sms?.paused ? <Badge tone="danger">Paused: they will wait</Badge> : null}
        </label>
      </fieldset>
      {deliver === "sms" ? (
        <Notice tone="warning">
          Each agent gets the approved PIN message from Kefiano. A new PIN replaces the agent&apos;s current PIN
          when eBulkSMS accepts the message (and signs them out then); if a message cannot go, nothing changes for
          that agent. Test agents get no SMS. Agents are counted by their polling unit, ward or LGA on{" "}
          {dayLabel ?? "the day chosen above"}.
        </Notice>
      ) : (
        <Notice tone="warning">
          The PINs are shown once, on the next page. Print the slips before you leave it: leaving or
          reloading that page loses the PINs, and you would have to generate new ones. Each new PIN
          replaces the agent&apos;s current PIN and signs them out. Agents are counted by their polling
          unit, ward or LGA on {dayLabel ?? "the day chosen above"}. A whole LGA is done ward by ward and
          can take a few minutes.
        </Notice>
      )}
      {error ? <Notice tone="error">{error}</Notice> : null}
      {confirming ? (
        <div className="flex flex-wrap items-center gap-3">
          <span className="flex-1 text-[15px] font-bold">
            {deliver === "sms" ? "Send new PINs by SMS to " : "Generate new PINs for "}
            {onlyWithout ? "agents without a PIN in " : "every agent in "}
            {scope}?
          </span>
          <Button variant="secondary" disabled={busy} onClick={() => setConfirming(false)}>
            Cancel
          </Button>
          <Button disabled={busy} onClick={() => void generate()}>
            {busy
              ? `${deliver === "sms" ? "Queuing" : "Generating"}… ${progress ?? ""}`
              : deliver === "sms"
                ? "Yes, send by SMS"
                : "Yes, generate PINs"}
          </Button>
        </div>
      ) : (
        <div>
          <Button disabled={!lgaId} onClick={() => setConfirming(true)}>
            {deliver === "sms" ? "Send PINs by SMS" : "Generate PINs"}
          </Button>
        </div>
      )}
    </div>
  );
}

/** Full-page slips, ready to print. Warns before the tab is closed or reloaded. */
function SlipsPage({
  title,
  slips,
  problem,
  onDone,
}: {
  title: string;
  slips: PinSlips;
  problem: string | null;
  onDone: () => void;
}) {
  useEffect(() => {
    if (slips.count === 0) return;
    const warn = (e: BeforeUnloadEvent) => {
      e.preventDefault();
      e.returnValue = LEAVE_WARNING;
    };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [slips.count]);

  function done() {
    if (slips.count === 0 || window.confirm(`Have you printed the slips? ${LEAVE_WARNING}`)) onDone();
  }

  return (
    <div className="pin-slips fixed inset-0 z-50 overflow-auto bg-white text-black" role="region" aria-label="PIN slips">
      <div className="pin-slips-toolbar sticky top-0 flex flex-wrap items-center gap-3 border-b border-[#dcd7cb] bg-white px-5 py-3">
        <div className="mr-auto flex flex-col">
          <span className="text-lg font-extrabold">PIN slips: {title}</span>
          <span className="text-[13px] text-[#4a5568]">
            <span className="font-mono">{formatCount(slips.count)}</span> new{" "}
            {slips.count === 1 ? "PIN" : "PINs"}. Shown once: print before you leave this page.
          </span>
        </div>
        {slips.count > 0 ? <Button onClick={() => window.print()}>Print slips</Button> : null}
        <Button variant="secondary" onClick={done}>
          Done
        </Button>
      </div>
      {problem ? (
        <div className="pin-slips-toolbar px-5 pt-4">
          <Notice tone="error">{problem}</Notice>
        </div>
      ) : null}
      {slips.count === 0 ? (
        <p className="p-6 text-[15px]">No agents matched, so no PINs were made.</p>
      ) : (
        <ol className="pin-slip-grid m-0 grid list-none grid-cols-1 gap-0 p-5 sm:grid-cols-2">
          {slips.items.map((s) => (
            <li key={s.agent_id} className="pin-slip flex flex-col gap-1.5 border border-dashed border-[#4a5568] p-4">
              <span data-slip="name" className="text-[17px] font-extrabold">{s.full_name}</span>
              <span className="font-mono text-[14px]">{formatPhone(s.phone)}</span>
              <SlipWhere slip={s} />
              <span className="mt-1 text-[12px] font-bold uppercase tracking-[0.6px]">PIN</span>
              <span data-slip="pin" className="font-mono text-[34px] font-semibold leading-none tracking-[0.12em]">
                {s.pin ? spacedPin(s.pin) : ""}
              </span>
              <span className="mt-1 text-[13px] font-semibold">{SLIP_NOTE}</span>
            </li>
          ))}
        </ol>
      )}
    </div>
  );
}

function SlipWhere({ slip }: { slip: PinSlip }) {
  const where = slipArea({
    ...slip,
    ward_name: slip.ward_name ? areaName(slip.ward_name) : null,
    lga_name: slip.lga_name ? areaName(slip.lga_name) : null,
  });
  return (
    <span data-slip="where" className="text-[14px]">
      {where.code ? <span className="font-mono font-semibold">{where.code}</span> : null}
      {where.code && where.text ? " · " : ""}
      {where.text}
    </span>
  );
}

const BATCH_POLL_MS = 5_000;

/**
 * "Send by SMS": every message of the batch with its status (queued / sent /
 * delivered / failed and why, units), followed until none is queued. Failed
 * ones can be resent by a person (a new PIN); the system never resends one
 * that failed for a permanent reason. No PIN is ever on this page.
 */
function SmsBatchPanel({
  title,
  batchId,
  issued,
  problem,
  onDone,
}: {
  title: string;
  batchId: string;
  issued: PinSlip[];
  problem: string | null;
  onDone: () => void;
}) {
  const [messages, setMessages] = useState<SmsMessage[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const notSent = issued.filter((i) => i.sms_status === "not_sent");

  useEffect(() => {
    let stop = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const load = () =>
      api<{ total: number; items: SmsMessage[] }>(`/sms/messages?batch_id=${batchId}&page_size=1000`).then(
        (page) => {
          if (stop) return;
          setMessages(page.items);
          setError(null);
          if (page.items.some((m) => m.status === "queued")) timer = setTimeout(load, BATCH_POLL_MS);
        },
        (e: unknown) => {
          if (stop) return;
          setError(e instanceof ApiError ? e.message : String(e));
          timer = setTimeout(load, BATCH_POLL_MS * 2);
        },
      );
    void load();
    return () => {
      stop = true;
      if (timer) clearTimeout(timer);
    };
  }, [batchId]);

  // The newest message per agent (a resend adds one), named in the order issued.
  const latest = new Map<string, SmsMessage>();
  for (const m of messages ?? []) if (!latest.has(m.agent_id)) latest.set(m.agent_id, m);
  const rows = issued.filter((i) => i.sms_status !== "not_sent");
  const summary = batchSummary([
    ...rows.map((i) => ({ status: latest.get(i.agent_id)?.status ?? ("queued" as const) })),
    ...notSent.map(() => ({ status: "not_sent" as const })),
  ]);

  return (
    <div className="mx-5 mb-4 flex flex-col gap-4 rounded-xl border border-line bg-surface-sunken p-4" role="region" aria-label="PINs by SMS">
      <div className="flex flex-wrap items-center gap-3">
        <div className="mr-auto flex flex-col">
          <h3 className="m-0 text-[15px] font-extrabold">PINs by SMS: {title}</h3>
          <span className="text-[13px] text-ink-muted">{summary}</span>
        </div>
        <Button variant="secondary" onClick={onDone}>
          Done
        </Button>
      </div>
      {problem ? <Notice tone="error">{problem}</Notice> : null}
      {error ? <Notice tone="error">Could not load the messages: {error}</Notice> : null}
      {rows.length === 0 && notSent.length === 0 ? (
        <p className="m-0 text-[15px]">No agents matched, so no PINs were sent.</p>
      ) : null}
      {rows.length ? (
        <ul className="m-0 flex list-none flex-col gap-0 divide-y divide-line rounded-xl border border-line bg-surface p-0">
          {rows.map((i) => {
            const m = latest.get(i.agent_id);
            return (
              <li key={i.agent_id} className="flex flex-wrap items-start gap-x-4 gap-y-1 px-4 py-3">
                <div className="flex min-w-[220px] flex-1 flex-col">
                  <span className="text-[15px] font-bold">{i.full_name}</span>
                  <SlipWhere slip={i} />
                </div>
                <div className="min-w-[260px] flex-1">
                  {m ? (
                    <SmsMessageStatus key={m.id} first={m} onResent={(next) => setMessages((ms) => [next, ...(ms ?? [])])} />
                  ) : (
                    <Badge tone={smsStatusLabel("queued").tone}>{smsStatusLabel("queued").label}</Badge>
                  )}
                </div>
              </li>
            );
          })}
        </ul>
      ) : null}
      {notSent.length ? (
        <div className="flex flex-col gap-2">
          <h4 className="m-0 text-[14px] font-bold">Not sent ({notSent.length}): no PIN was made for them</h4>
          <ul className="m-0 flex list-none flex-col gap-1 p-0 text-[14px]">
            {notSent.map((i) => (
              <li key={i.agent_id}>
                <span className="font-bold">{i.full_name}</span>: {i.sms_reason}
              </li>
            ))}
          </ul>
        </div>
      ) : null}
    </div>
  );
}
