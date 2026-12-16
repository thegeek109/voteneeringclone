"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";
import { Notice } from "@/components/ui";
import { ARCHIVO, MONO, PILL, SeverityPill, TestBadge, usePoll } from "@/components/executive/exec-ui";
import { api, ApiError } from "@/lib/api/client";
import {
  EXEC_HOME,
  POLL_MS,
  lagosTime,
  reportedJustNow,
  type ExecIncidentDetail,
} from "@/lib/executive/executive";

/**
 * One incident (spec 8.24, approved design "Incident detail · phone"): the
 * photo at the top through the audited 5-minute link (asked for only on
 * this page), what was reported, and what the room has done, with times;
 * never who.
 */
export function IncidentView({ id }: { id: string }) {
  const [item, setItem] = useState<ExecIncidentDetail | null>(null);
  const [error, setError] = useState<{ status: number; message: string } | null>(null);
  const [now, setNow] = useState(() => Date.now());

  const load = useCallback(() => {
    api<ExecIncidentDetail>(`/exec/incidents/${encodeURIComponent(id)}`)
      .then((d) => {
        setItem(d);
        setError(null);
        setNow(Date.now());
      })
      .catch((e) => setError({ status: e instanceof ApiError ? e.status : 0, message: e instanceof Error ? e.message : String(e) }));
  }, [id]);
  usePoll(load, POLL_MS, id);

  if (error && !item) {
    return (
      <main id="main-content" className="mx-auto flex max-w-[560px] flex-col gap-4 p-4">
        <BackLink />
        <Notice tone={error.status === 403 ? "warning" : "error"}>
          {error.status === 403 ? "This incident is not in your area." : error.message}
        </Notice>
      </main>
    );
  }
  if (!item) return <p role="status" className="p-4 text-[15px] text-[#5b6576]">Loading…</p>;

  const last = item.steps.length - 1;
  return (
    <main id="main-content" className="mx-auto flex min-h-screen w-full max-w-[560px] flex-col bg-[#f5f4f0]">
      <Photos ids={item.photo_ids} />
      <div className="relative -mt-7 flex flex-1 flex-col gap-4 rounded-t-[28px] bg-white px-[18px] pb-6 pt-5">
        <div className="flex flex-wrap items-center gap-2">
          <SeverityPill item={item} />
          {reportedJustNow(item.received_at, now) ? <span className={`${PILL} bg-[#0a1f3a] text-white`}>New</span> : null}
          {item.is_test ? <TestBadge /> : null}
          <span className={`${MONO} ml-auto text-[13px] text-[#5b6576]`}>{lagosTime(item.received_at)} WAT</span>
        </div>
        <div className="flex flex-col gap-1.5">
          <h1 className="m-0 text-[28px] font-black leading-[1.05] tracking-[-0.025em]" style={ARCHIVO}>
            {item.title}
          </h1>
          <p className="m-0 text-[14px] text-[#2d3748]">
            {item.lga}
            {item.ward ? ` · ${item.ward} ward` : ""}
            {item.pu_code ? (
              <>
                {" "}· PU <span className={MONO}>{item.pu_code}</span>
              </>
            ) : null}
          </p>
        </div>
        {item.description ? <p className="m-0 text-[15px] leading-normal">{item.description}</p> : null}

        <section aria-labelledby="done-h" className="flex flex-col">
          <h2 id="done-h" className="m-0 pb-2.5 text-[13px] font-extrabold text-[#5b6576]">
            What the room has done
          </h2>
          <ol className="m-0 list-none p-0">
            {item.steps.map((s, i) => {
              const current = i === last;
              return (
                <li key={`${s.text}-${s.at}`} className="flex gap-3">
                  <div className="flex w-3.5 flex-col items-center" aria-hidden="true">
                    <span
                      className="mt-[3px] size-3 rounded-full border-2"
                      style={{ background: current ? "#0b6b3a" : "#fff", borderColor: current ? "#0b6b3a" : "#9aa3b2" }}
                    />
                    <span className="w-[2px] flex-1" style={{ background: current ? "transparent" : "#e6e2d8" }} />
                  </div>
                  <div className="flex flex-col gap-0.5 pb-3.5">
                    <span className="text-[14px]" style={{ fontWeight: current ? 800 : 600 }}>
                      {s.text}
                    </span>
                    <span className={`${MONO} text-[12px] text-[#5b6576]`}>
                      {lagosTime(s.at)}
                      {current && item.status !== "resolved" ? " · now" : ""}
                    </span>
                  </div>
                </li>
              );
            })}
          </ol>
        </section>

        <p className="m-0 mt-auto rounded-[14px] bg-[#f5f4f0] px-3 py-2.5 text-[12px] leading-[1.45] text-[#5b6576]">
          {item.photo_notice}
        </p>
      </div>
    </main>
  );
}

function BackLink({ overlay = false }: { overlay?: boolean }) {
  return (
    <Link
      href={EXEC_HOME}
      aria-label="Back"
      onClick={(e) => {
        if (window.history.length > 1) {
          e.preventDefault();
          window.history.back();
        }
      }}
      className={`flex size-11 items-center justify-center rounded-full ${overlay ? "bg-[rgba(10,31,58,.82)]" : "bg-[#0a1f3a]"}`}
    >
      <svg width="18" height="18" viewBox="0 0 18 18" aria-hidden="true">
        <path d="M11 4L6 9l5 5" fill="none" stroke="#fff" strokeWidth="2.2" strokeLinecap="round" strokeLinejoin="round" />
      </svg>
    </Link>
  );
}

/** The photos, one at a time; each link is asked for when that photo is shown (audited, 5 minutes). */
function Photos({ ids }: { ids: string[] }) {
  const [index, setIndex] = useState(0);
  const [links, setLinks] = useState<Record<string, string | { error: string }>>({});
  const current = ids[index];
  useEffect(() => {
    if (!current || links[current]) return;
    api<{ url: string }>(`/exec/incident-photos/${encodeURIComponent(current)}/view`)
      .then((r) => setLinks((l) => ({ ...l, [current]: r.url })))
      .catch((e) => setLinks((l) => ({ ...l, [current]: { error: e instanceof Error ? e.message : String(e) } })));
  }, [current, links]);
  const link = current ? links[current] : undefined;
  return (
    <div className="relative h-[300px] flex-none bg-[#cfc9bb]">
      {!current ? (
        <div className="flex h-full items-center justify-center text-[14px] font-bold text-[#5b6576]">No photo</div>
      ) : typeof link === "string" ? (
        // eslint-disable-next-line @next/next/no-img-element -- a short-lived signed link, not a static asset
        <img src={link} alt={`Incident photo ${index + 1} of ${ids.length}`} className="h-full w-full object-cover" />
      ) : (
        <div className="flex h-full items-center justify-center px-6 text-center text-[14px] font-bold text-[#5b6576]">
          {link ? link.error : "Opening the photo…"}
        </div>
      )}
      <div className="absolute inset-x-3 top-3 flex items-center justify-between">
        <BackLink overlay />
        {ids.length ? (
          <span className="rounded-full bg-[rgba(10,31,58,.82)] px-3 py-2 text-[12px] font-bold text-white">
            Photo <span className={MONO}>{index + 1} / {ids.length}</span>
          </span>
        ) : null}
      </div>
      {ids.length > 1 ? (
        <div className="absolute inset-x-3 bottom-10 flex justify-between">
          <button
            type="button"
            onClick={() => setIndex((i) => (i + ids.length - 1) % ids.length)}
            className="min-h-11 rounded-full bg-[rgba(10,31,58,.82)] px-4 text-[13px] font-bold text-white"
          >
            Previous
          </button>
          <button
            type="button"
            onClick={() => setIndex((i) => (i + 1) % ids.length)}
            className="min-h-11 rounded-full bg-[rgba(10,31,58,.82)] px-4 text-[13px] font-bold text-white"
          >
            Next photo
          </button>
        </div>
      ) : null}
    </div>
  );
}
