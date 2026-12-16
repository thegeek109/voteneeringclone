"use client";

import { useCallback, useEffect, useId, useRef, useState, useSyncExternalStore } from "react";
import { PhoneFlag, useStartCall, type CallableAgent } from "@/components/agent-call";
import { Notice } from "@/components/ui";
import { api, ApiError } from "@/lib/api/client";
import { telHref } from "@/lib/calls/calls";
import {
  aliasOffer,
  CALL_COUNTDOWN_S,
  clearMatch,
  electionFromSearch,
  heardText,
  isHoldToTalkKey,
  isTypedCallKey,
  MAX_ALTERNATIVES,
  mergeAlternatives,
  nearFromLocation,
  nextLang,
  RECOGNITION_LANGS,
  TYPE_DEBOUNCE_MS,
  VOICE_PRIVACY,
  voiceFindPath,
  type VoiceMatch,
} from "@/lib/calls/voice";
import { cn } from "@/lib/cn";

/* The browser's speech recognition (Chrome, Edge); not in every browser's types. */
type RecognitionResults = ArrayLike<ArrayLike<{ transcript: string }>>;
interface Recognition {
  lang: string;
  continuous: boolean;
  interimResults: boolean;
  maxAlternatives: number;
  onresult: ((e: { results: RecognitionResults }) => void) | null;
  onerror: ((e: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
  stop: () => void;
  abort: () => void;
}
type RecognitionCtor = new () => Recognition;

function recognitionCtor(): RecognitionCtor | null {
  if (typeof window === "undefined") return null;
  const w = window as unknown as { SpeechRecognition?: RecognitionCtor; webkitSpeechRecognition?: RecognitionCtor };
  return w.SpeechRecognition ?? w.webkitSpeechRecognition ?? null;
}

const noop = () => () => {};
/** Speech recognition is there (false on the server and in browsers without it). */
function useSupported(): boolean {
  return useSyncExternalStore(noop, () => recognitionCtor() !== null, () => false);
}

/** The language the browser last accepted (en-NG, else en-GB, else its default). */
let acceptedLang: string = RECOGNITION_LANGS[0];

function callable(m: VoiceMatch): CallableAgent {
  return { id: m.agent_id, name: m.full_name, phone: null, phone_last4: m.phone_last4,
           phone_may_be_wrong: m.phone_may_be_wrong, where: m.where };
}

interface Found {
  n: number;
  /** What was heard or typed (for "No agent found for …" and "Save … as another name"). */
  heard: string;
  matches: VoiceMatch[];
  error?: string;
}

/**
 * Call by voice (spec 8.22): the microphone button (tap to speak), the space
 * bar held anywhere but a text box, or Ctrl+K / Cmd+K to type (no
 * microphone; works in every browser). What was heard sits in an editable
 * box; typing searches as you go. One clear match counts down 3 seconds
 * ("Calling in 3…", Cancel) and dials; otherwise the best 3 to tap. Admins,
 * super admins and coordinators (the API keeps them to their area).
 * `shortcuts`: this instance listens for the keys (one per page: the top bar's).
 */
export function VoiceCall({
  election,
  className,
  hint,
  shortcuts = false,
}: {
  election?: string | null;
  className?: string;
  hint?: string;
  shortcuts?: boolean;
}) {
  const supported = useSupported();
  const ref = useRef<HTMLDialogElement>(null);
  const input = useRef<HTMLInputElement>(null);
  const rec = useRef<Recognition | null>(null);
  const seq = useRef(0);
  const timer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const holding = useRef(false);
  const id = useId();
  const [open, setOpen] = useState<null | "voice" | "typed">(null);
  const [text, setText] = useState("");
  const [listening, setListening] = useState(false);
  const [notice, setNotice] = useState<string | null>(null);
  const [searching, setSearching] = useState(false);
  const [found, setFound] = useState<Found | null>(null);

  const search = useCallback(
    (alternatives: string[], heard: string) => {
      const n = ++seq.current;
      setSearching(true);
      const near = nearFromLocation(window.location.pathname, window.location.search);
      // The top bar's dialog has no election: the one the screen shows, else the day in progress.
      const chosen = election ?? electionFromSearch(window.location.search);
      api<VoiceMatch[]>(voiceFindPath(alternatives, { election: chosen, near })).then(
        (matches) => {
          if (n !== seq.current) return;
          setSearching(false);
          setFound({ n, heard, matches });
        },
        (err: unknown) => {
          if (n !== seq.current) return;
          setSearching(false);
          setFound({ n, heard, matches: [], error: err instanceof ApiError ? err.message : String(err) });
        },
      );
    },
    [election],
  );

  const listen = useCallback(
    (hold: boolean) => {
      const Ctor = recognitionCtor();
      if (!Ctor) return;
      rec.current?.abort();
      if (timer.current) clearTimeout(timer.current);
      seq.current++;
      setFound(null);
      setSearching(false);
      setNotice(null);
      const begin = (lang: string) => {
        const r = new Ctor();
        if (lang) r.lang = lang;
        r.continuous = hold;
        r.interimResults = false;
        r.maxAlternatives = MAX_ALTERNATIVES;
        let results: RecognitionResults | null = null;
        let failed = false;
        let retried = false;
        r.onresult = (e) => {
          results = e.results;
        };
        r.onerror = (e) => {
          if (e.error === "language-not-supported") {
            const next = nextLang(lang);
            if (next !== null) {
              // Quietly try the next language (en-NG, then en-GB, then the browser's own).
              retried = true;
              acceptedLang = next;
              begin(next);
              return;
            }
          }
          if (e.error === "aborted") return;
          failed = true;
          setNotice(
            e.error === "not-allowed"
              ? "The browser was not allowed to use the microphone. Type the name instead."
              : e.error === "no-speech"
                ? "Nothing was heard. Try again, or type the name."
                : `Speech recognition stopped (${e.error}). Type the name instead.`,
          );
        };
        r.onend = () => {
          if (retried || rec.current !== r) return;
          setListening(false);
          const alternatives = results ? mergeAlternatives(results) : [];
          if (!alternatives.length) {
            if (!failed) setNotice("Nothing was heard. Try again, or type the name.");
            return;
          }
          const heard = heardText(alternatives[0]);
          setText(heard);
          search(alternatives, heard);
        };
        rec.current = r;
        setListening(true);
        try {
          r.start();
        } catch {
          setListening(false);
        }
      };
      begin(acceptedLang);
    },
    [search],
  );

  const reset = useCallback(() => {
    rec.current?.abort();
    rec.current = null;
    if (timer.current) clearTimeout(timer.current);
    seq.current++;
    setListening(false);
    setSearching(false);
    setFound(null);
    setNotice(null);
    setText("");
  }, []);

  const close = useCallback(() => {
    reset();
    setOpen(null);
  }, [reset]);

  // Open: the dialog shows; voice starts listening, typed puts the cursor in the box.
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) {
      d.showModal();
      if (open === "voice") listen(holding.current);
      else input.current?.focus();
    } else if (!open && d.open) d.close();
  }, [open, listen]);

  // Ctrl+K / Cmd+K to type; hold the space bar to speak (never in a text box).
  useEffect(() => {
    if (!shortcuts) return;
    const otherDialogOpen = () =>
      Array.from(document.querySelectorAll("dialog[open]")).some((d) => d !== ref.current);
    const down = (e: KeyboardEvent) => {
      if (isTypedCallKey(e)) {
        if (otherDialogOpen()) return;
        e.preventDefault();
        if (ref.current?.open) {
          rec.current?.abort();
          setListening(false);
          input.current?.focus();
        } else {
          reset();
          setOpen("typed");
        }
        return;
      }
      if (e.key === " " && e.repeat && holding.current) {
        e.preventDefault();
        return;
      }
      const target = e.target as HTMLElement | null;
      if (!supported || !isHoldToTalkKey({ key: e.key, ctrlKey: e.ctrlKey, metaKey: e.metaKey, altKey: e.altKey, repeat: e.repeat, target })) return;
      if (otherDialogOpen()) return;
      e.preventDefault();
      holding.current = true;
      if (ref.current?.open) listen(true);
      else {
        reset();
        setOpen("voice");
      }
    };
    const up = (e: KeyboardEvent) => {
      if (e.key !== " " || !holding.current) return;
      e.preventDefault();
      holding.current = false;
      rec.current?.stop();
    };
    window.addEventListener("keydown", down);
    window.addEventListener("keyup", up);
    return () => {
      window.removeEventListener("keydown", down);
      window.removeEventListener("keyup", up);
    };
  }, [shortcuts, supported, listen, reset]);

  const onType = (value: string) => {
    setText(value);
    setNotice(null);
    if (listening) {
      rec.current?.abort();
      setListening(false);
    }
    if (timer.current) clearTimeout(timer.current);
    const q = value.trim();
    if (q.length < 2) {
      seq.current++;
      setFound(null);
      setSearching(false);
      return;
    }
    timer.current = setTimeout(() => search([q], q), TYPE_DEBOUNCE_MS);
  };

  if (!supported && !shortcuts) return null;
  return (
    <>
      {supported ? (
        <>
          {hint ? <span className="sr-only">{hint}</span> : null}
          <button
            type="button"
            onClick={() => {
              holding.current = false;
              reset();
              setOpen("voice");
            }}
            aria-label="Call by voice"
            title="Call by voice (hold the space bar to speak, Ctrl+K to type)"
            className={cn(
              "flex min-h-11 min-w-11 flex-none items-center justify-center gap-2 rounded-[10px] border border-line px-3 text-[13px] font-bold text-ink",
              className,
            )}
          >
            <MicIcon />
            <span className={hint ? "inline" : "hidden xl:inline"}>Call by voice</span>
          </button>
          {hint ? <span aria-hidden="true" className="text-[13px] text-ink-muted">{hint}</span> : null}
        </>
      ) : null}
      <dialog
        ref={ref}
        aria-labelledby={`${id}-title`}
        data-voice-call=""
        onClose={() => {
          reset();
          setOpen(null);
        }}
        className="mx-auto mb-auto mt-[8dvh] max-h-[84dvh] w-[min(560px,calc(100vw-24px))] rounded-2xl border border-line bg-surface p-0 text-ink backdrop:bg-black/50"
      >
        {open ? (
          <div className="flex flex-col gap-4 p-5">
            <div className="flex items-start justify-between gap-3">
              <h2 id={`${id}-title`} className="m-0 text-lg font-extrabold">
                {open === "typed" ? "Call an agent" : "Call by voice"}
              </h2>
              <button type="button" onClick={close} className="min-h-11 rounded-xl px-3 text-[14px] font-bold text-ink-secondary">
                Close
              </button>
            </div>
            <div className="flex flex-col gap-1.5">
              <label htmlFor={`${id}-q`} className="text-[13px] font-bold text-ink-secondary">
                {open === "typed" ? "Name, polling unit or ward" : "What it heard (type to fix it)"}
              </label>
              <div className="flex gap-2">
                <input
                  ref={input}
                  id={`${id}-q`}
                  type="search"
                  autoComplete="off"
                  spellCheck={false}
                  value={text}
                  onChange={(e) => onType(e.target.value)}
                  placeholder={listening ? "Listening…" : "Type a name, e.g. Dauda"}
                  className="min-h-12 min-w-0 flex-1 rounded-xl border-[1.5px] border-line bg-surface px-3 text-[16px] text-ink"
                />
                {supported ? (
                  <button
                    type="button"
                    onClick={() => listen(false)}
                    aria-label="Speak"
                    title="Speak"
                    className="flex min-h-12 min-w-12 items-center justify-center rounded-xl border-[1.5px] border-line text-ink"
                  >
                    <MicIcon />
                  </button>
                ) : null}
              </div>
            </div>
            <VoiceBody listening={listening} notice={notice} searching={searching} found={found} typed={open === "typed"} onDone={close} />
            <p className="m-0 border-t border-line pt-3 text-[13px] text-ink-muted">
              {supported ? (
                <>
                  Say “call” and an agent&apos;s name, “call polling unit” and its code, or “call ward agent” and the ward.
                  Hold the space bar to speak; Ctrl+K (⌘K on a Mac) to type. {VOICE_PRIVACY}
                </>
              ) : (
                <>Type an agent&apos;s name (or another name they go by), a polling-unit code or name, or a ward. Ctrl+K (⌘K on a Mac) opens this.</>
              )}
            </p>
          </div>
        ) : null}
      </dialog>
    </>
  );
}

function MicIcon() {
  return (
    <svg width="18" height="18" viewBox="0 0 20 20" aria-hidden="true">
      <path d="M10 2.5a2.5 2.5 0 0 0-2.5 2.5v5a2.5 2.5 0 0 0 5 0V5A2.5 2.5 0 0 0 10 2.5Z M5 9.5a5 5 0 0 0 10 0 M10 14.5v3 M7 17.5h6"
            fill="none" stroke="currentColor" strokeWidth="1.6" strokeLinecap="round" strokeLinejoin="round" />
    </svg>
  );
}

/** Start the call: logged as "call started", then the tel: link dials the number the server returns. */
function useCallMatch(onDone: () => void) {
  const start = useStartCall();
  return useCallback(
    (m: VoiceMatch, heard: string) => {
      onDone();
      void start(callable(m), undefined, { dial: true, offer: aliasOffer(heard, m) }).then((call) => {
        if (call?.dial) window.location.href = telHref(call.dial);
      });
    },
    [start, onDone],
  );
}

function VoiceBody({
  listening,
  notice,
  searching,
  found,
  typed,
  onDone,
}: {
  listening: boolean;
  notice: string | null;
  searching: boolean;
  found: Found | null;
  typed: boolean;
  onDone: () => void;
}) {
  const call = useCallMatch(onDone);
  if (listening) {
    return (
      <p role="status" className="m-0 flex items-center gap-3 text-[17px] font-semibold">
        <span aria-hidden="true" className="inline-block size-3 animate-pulse rounded-full bg-alert" />
        Listening…
      </p>
    );
  }
  if (notice) return <Notice tone="warning">{notice}</Notice>;
  if (!found) return searching ? <p role="status" className="m-0 text-ink-muted">Looking…</p> : null;
  if (found.error) return <Notice tone="error">{found.error}</Notice>;
  if (found.matches.length === 0) {
    return <Notice tone="warning">No agent found for “{found.heard}”. Type the name instead.</Notice>;
  }
  const clear = clearMatch(found.matches);
  if (clear) {
    return <Countdown key={`${found.n}-${clear.agent_id}`} match={clear} heard={found.heard} typed={typed} onCall={call} />;
  }
  return <MatchList matches={found.matches} heard={found.heard} onCall={call} />;
}

function MatchList({ matches, heard, onCall }: { matches: VoiceMatch[]; heard: string; onCall: (m: VoiceMatch, heard: string) => void }) {
  return (
    <div className="flex flex-col gap-2">
      <p className="m-0 text-[15px]">{matches.length === 1 ? "Is this who you mean?" : "Best match first. Tap who to call:"}</p>
      <ul className="m-0 flex list-none flex-col gap-2 p-0">
        {matches.map((m) => (
          <li key={m.agent_id} data-voice-match="" className="flex flex-wrap items-center justify-between gap-3 rounded-xl border border-line px-3 py-2.5">
            <MatchText match={m} />
            {m.phone_last4 ? (
              <button
                type="button"
                onClick={() => onCall(m, heard)}
                className="inline-flex min-h-11 items-center gap-2 rounded-[10px] bg-brand px-4 text-[14px] font-bold text-on-brand"
              >
                Call
              </button>
            ) : (
              <span className="text-[13px] text-ink-muted">No number</span>
            )}
          </li>
        ))}
      </ul>
    </div>
  );
}

function MatchText({ match, large }: { match: VoiceMatch; large?: boolean }) {
  return (
    <span className="flex min-w-0 flex-col gap-0.5">
      <span className={large ? "text-[19px] font-extrabold" : "font-bold"}>{match.full_name}</span>
      {match.matched === "alias" && match.alias ? (
        <span className="text-[13px] text-ink-secondary">Also known as “{match.alias}”</span>
      ) : null}
      <span className={cn("text-ink-muted", large ? "text-[14px]" : "text-[13px]")}>
        {match.where}
        {match.in_area ? " · In this area" : ""} ·{" "}
        <span className="font-mono" data-last4="">{match.phone_last4 ? `…${match.phone_last4}` : "No number"}</span>
      </span>
      {match.phone_may_be_wrong ? <PhoneFlag /> : null}
    </span>
  );
}

/** One clear match: name, place and the last 4 digits, "Calling in 3…" with Cancel, then dial. */
function Countdown({
  match,
  heard,
  typed,
  onCall,
}: {
  match: VoiceMatch;
  heard: string;
  typed: boolean;
  onCall: (m: VoiceMatch, heard: string) => void;
}) {
  const [left, setLeft] = useState(CALL_COUNTDOWN_S);
  const [cancelled, setCancelled] = useState(false);
  const hasNumber = Boolean(match.phone_last4);

  useEffect(() => {
    if (cancelled || !hasNumber) return;
    if (left <= 0) {
      onCall(match, heard);
      return;
    }
    const t = setTimeout(() => setLeft((n) => n - 1), 1000);
    return () => clearTimeout(t);
  }, [left, cancelled, hasNumber, match, heard, onCall]);

  return (
    <div className="flex flex-col gap-3" role="alertdialog" aria-label={`Calling ${match.full_name}`} data-voice-countdown="">
      <MatchText match={match} large />
      {!hasNumber ? (
        <Notice tone="warning">This agent has no phone number.</Notice>
      ) : cancelled ? (
        <div className="flex flex-wrap items-center gap-3">
          <p role="status" className="m-0 text-[15px] font-semibold">Cancelled. Nothing was dialled.</p>
          <button
            type="button"
            onClick={() => onCall(match, heard)}
            className="inline-flex min-h-11 items-center rounded-xl border-[1.5px] border-line px-4 text-[14px] font-bold text-ink"
          >
            Call now
          </button>
        </div>
      ) : (
        <div className="flex flex-wrap items-center gap-3">
          <p role="status" aria-live="assertive" className="m-0 text-[17px] font-bold">
            Calling in <span className="font-mono">{left}</span>…
          </p>
          <button
            type="button"
            // Voice: Cancel takes the focus. Typed: the cursor stays in the box.
            autoFocus={!typed}
            onClick={() => setCancelled(true)}
            className="inline-flex min-h-12 items-center rounded-xl border-[1.5px] border-alert px-5 text-[15px] font-bold text-alert-fg"
          >
            Cancel
          </button>
        </div>
      )}
    </div>
  );
}
