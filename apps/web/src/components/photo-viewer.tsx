"use client";

import { useEffect, useLayoutEffect, useRef, useState } from "react";
import { api, ApiError } from "@/lib/api/client";
import { cn } from "@/lib/cn";
import { fit, isStart, keyAction, START, viewReducer, ZOOMS, type ViewAction, type ViewState } from "@/lib/photo/view";

/** What the room says when the stored file is gone (the API answers 410; the result gets a red flag). */
export const PHOTO_MISSING = "Photo file missing from storage";

/**
 * The original photo, zoomable and turnable: the one photo viewer, used
 * everywhere a photo can be zoomed. The link is short-lived and every view is
 * audited, so it is asked for once per photo (not on every refresh).
 *
 * Rotation is display only: the picture is turned on screen with a CSS
 * transform. The stored file is never modified, re-encoded or uploaded again,
 * so its SHA-256 and the evidence pack are unchanged. The angle and zoom are
 * not saved: each photo opens at its original angle and 100%.
 */
export function PhotoViewer({
  photoId,
  className,
  viewPath,
  caption = "EC8A photo (original, unchanged)",
  alt = "The EC8A result sheet as photographed by the agent",
  empty = "No photo was sent with this version.",
}: {
  photoId: string | null;
  className?: string;
  /** Where to ask for the short-lived link; default: the agent photo's. */
  viewPath?: string;
  caption?: string;
  alt?: string;
  empty?: string;
}) {
  const [link, setLink] = useState<{ id: string; url: string } | null>(null);
  const [error, setError] = useState<{ id: string; message: string; missing: boolean } | null>(null);
  // Zoom and angle belong to one photo: another photo (or version) opens at the start.
  const [view, setView] = useState<{ id: string | null; state: ViewState }>({ id: photoId, state: START });
  const [natural, setNatural] = useState<{ src: string; w: number; h: number } | null>(null);
  const [boxW, setBoxW] = useState(0);
  const box = useRef<HTMLDivElement>(null);
  // Where the middle of the view was, as a share of the picture, to keep it there after a change.
  const centre = useRef<{ x: number; y: number } | null>(null);

  useEffect(() => {
    if (!photoId) return;
    let stop = false;
    api<{ url: string; expires_at: string }>(viewPath ?? `/photos/${photoId}/view`).then(
      (r) => !stop && setLink({ id: photoId, url: r.url }),
      (e: unknown) =>
        !stop &&
        setError({
          id: photoId,
          message: e instanceof Error ? e.message : String(e),
          missing: e instanceof ApiError && e.status === 410,
        }),
    );
    return () => {
      stop = true;
    };
  }, [photoId, viewPath]);

  const url = link?.id === photoId ? link.url : null;
  const failed = error?.id === photoId ? error : null;
  const state = view.id === photoId ? view.state : START;
  const scale = ZOOMS[state.zoom];
  const size = url && natural?.src === url ? fit(natural.w, natural.h, boxW, state.angle, state.zoom) : null;

  // The viewer's width, without its scrollbar.
  useEffect(() => {
    const el = box.current;
    if (!el) return;
    const ro = new ResizeObserver(() => setBoxW(el.clientWidth));
    ro.observe(el);
    return () => ro.disconnect();
  }, [url]);

  // After a zoom or a turn, keep the part being looked at in the middle.
  useLayoutEffect(() => {
    const el = box.current;
    const c = centre.current;
    if (!el || !c) return;
    centre.current = null;
    el.scrollLeft = c.x * el.scrollWidth - el.clientWidth / 2;
    el.scrollTop = c.y * el.scrollHeight - el.clientHeight / 2;
  }, [state.zoom, state.angle]);

  function act(action: ViewAction) {
    const el = box.current;
    if (el && el.scrollWidth > 0 && el.scrollHeight > 0) {
      const x = (el.scrollLeft + el.clientWidth / 2) / el.scrollWidth;
      const y = (el.scrollTop + el.clientHeight / 2) / el.scrollHeight;
      // A quarter turn moves the point being looked at: (x, y) turns with the picture.
      centre.current =
        action === "rotate_right" ? { x: 1 - y, y: x } : action === "rotate_left" ? { x: y, y: 1 - x } : { x, y };
    }
    setView({ id: photoId, state: viewReducer(state, action) });
  }

  function onKeyDown(e: React.KeyboardEvent) {
    const t = e.target as HTMLElement;
    const typing = t.isContentEditable || ["INPUT", "TEXTAREA", "SELECT"].includes(t.tagName);
    const action = keyAction(e, typing);
    if (!action) return;
    e.preventDefault();
    act(action);
  }

  const angleText = state.angle === 0 ? "" : ` · ${state.angle}°`;

  return (
    // Keys R / Shift+R turn the photo while focus is in the viewer (click the photo, or Tab to it).
    <figure className={cn("m-0 flex min-w-0 flex-col gap-2", className)} onKeyDown={url ? onKeyDown : undefined}>
      <div className="flex flex-wrap items-center justify-between gap-2">
        <figcaption className="text-[13px] font-bold uppercase tracking-[0.6px] text-ink-muted">
          {caption}
        </figcaption>
        {url ? (
          <div className="flex flex-wrap items-center gap-1.5">
            <div role="group" aria-label="Zoom" className="flex items-center gap-1.5">
              <button type="button" className={BTN} disabled={state.zoom === 0} onClick={() => act("zoom_out")}>
                Zoom out
              </button>
              <span className="min-w-12 text-center font-mono text-[13px]" aria-live="polite">
                {Math.round(scale * 100)}%{angleText}
              </span>
              <button type="button" className={BTN} disabled={state.zoom === ZOOMS.length - 1} onClick={() => act("zoom_in")}>
                Zoom in
              </button>
            </div>
            <div role="group" aria-label="Rotate (on screen only)" className="flex items-center gap-1.5">
              <button
                type="button"
                className={BTN}
                aria-label="Rotate left 90 degrees"
                aria-keyshortcuts="Shift+R"
                title="Rotate left (Shift+R). On screen only: the stored photo is not changed."
                onClick={() => act("rotate_left")}
              >
                <span aria-hidden="true">↺</span>&nbsp;Rotate left
              </button>
              <button
                type="button"
                className={BTN}
                aria-label="Rotate right 90 degrees"
                aria-keyshortcuts="R"
                title="Rotate right (R). On screen only: the stored photo is not changed."
                onClick={() => act("rotate_right")}
              >
                Rotate right&nbsp;<span aria-hidden="true">↻</span>
              </button>
              <button
                type="button"
                className={BTN}
                aria-label="Reset angle and zoom"
                disabled={isStart(state)}
                onClick={() => act("reset")}
              >
                Reset
              </button>
            </div>
            <a href={url} target="_blank" rel="noreferrer" className={BTN}>
              Open full size
            </a>
          </div>
        ) : null}
      </div>
      <div
        ref={box}
        tabIndex={url ? 0 : undefined}
        role={url ? "region" : undefined}
        aria-label={url ? `${caption}. R rotates right, Shift+R rotates left.` : undefined}
        aria-keyshortcuts={url ? "R Shift+R" : undefined}
        className="h-[min(70vh,640px)] overflow-auto rounded-xl border border-line bg-surface-sunken focus-visible:outline focus-visible:outline-2 focus-visible:outline-brand"
      >
        {!photoId ? (
          <p className="m-0 p-4 text-sm text-ink-muted">{empty}</p>
        ) : failed?.missing ? (
          <div role="alert" className="flex flex-col gap-1 p-4">
            <p className="m-0 text-[15px] font-bold text-alert-fg">{PHOTO_MISSING}</p>
            <p className="m-0 text-sm text-ink-secondary">
              The photo arrived and was stored, but the file is no longer there. The result is red-flagged.
            </p>
          </div>
        ) : failed ? (
          <p role="alert" className="m-0 p-4 text-sm text-alert-fg">Could not open the photo: {failed.message}</p>
        ) : !url ? (
          <p className="m-0 p-4 text-sm text-ink-muted">Opening the photo…</p>
        ) : (
          // The frame takes the turned picture's size, so the box scrolls (pans) over all of it.
          <div
            data-photo-frame=""
            className="relative"
            style={size ? { width: size.frameW, height: size.frameH } : { width: `${scale * 100}%` }}
          >
            {/* eslint-disable-next-line @next/next/no-img-element -- a signed, short-lived link; not for next/image */}
            <img
              src={url}
              alt={alt}
              data-angle={state.angle}
              draggable={false}
              style={
                size
                  ? {
                      position: "absolute",
                      left: "50%",
                      top: "50%",
                      width: size.imgW,
                      height: size.imgH,
                      maxWidth: "none",
                      transform: `translate(-50%, -50%) rotate(${state.angle}deg)`,
                    }
                  : { width: "100%", maxWidth: "none" }
              }
              className="block cursor-zoom-in"
              onLoad={(e) => {
                setNatural({ src: url, w: e.currentTarget.naturalWidth, h: e.currentTarget.naturalHeight });
                if (box.current) setBoxW(box.current.clientWidth);
              }}
              onClick={() => act("zoom_cycle")}
              // The server checked the file when it gave the link; a failure now is the
              // network or an expired link, so no claim that the file is gone.
              onError={() => photoId && setError({ id: photoId, message: "the file could not be loaded.", missing: false })}
            />
          </div>
        )}
      </div>
    </figure>
  );
}

// ≥ 44 px tall and wide (phone touch targets); colours from the theme, so light and dark both work.
const BTN =
  "inline-flex min-h-11 min-w-11 items-center justify-center rounded-lg border-[1.5px] border-line bg-surface px-3 text-[13px] font-bold text-ink disabled:opacity-50";
