"use client";

import { useEffect, useId, useRef, type ReactNode } from "react";

/** A modal dialog in the room's style; Esc closes it unless busy. */
export function Modal({
  open,
  title,
  onClose,
  busy = false,
  wide = false,
  children,
}: {
  open: boolean;
  title: string;
  onClose: () => void;
  busy?: boolean;
  wide?: boolean;
  children: ReactNode;
}) {
  const ref = useRef<HTMLDialogElement>(null);
  const id = useId();
  useEffect(() => {
    const d = ref.current;
    if (!d) return;
    if (open && !d.open) d.showModal();
    else if (!open && d.open) d.close();
  }, [open]);
  return (
    <dialog
      ref={ref}
      aria-labelledby={`${id}-title`}
      onCancel={(e) => {
        e.preventDefault();
        if (!busy) onClose();
      }}
      className={`m-auto max-h-[calc(100dvh-24px)] rounded-2xl border border-line bg-surface p-0 text-ink backdrop:bg-black/50 ${
        wide ? "w-[min(720px,calc(100vw-24px))]" : "w-[min(560px,calc(100vw-24px))]"
      }`}
    >
      {open ? (
        <div className="flex flex-col gap-4 p-5 sm:p-6">
          <h2 id={`${id}-title`} className="m-0 text-xl font-extrabold">
            {title}
          </h2>
          {children}
        </div>
      ) : null}
    </dialog>
  );
}

export const LABEL = "text-[13px] font-bold text-ink-muted";
export const INPUT =
  "min-h-11 w-full min-w-0 rounded-xl border-[1.5px] border-line bg-surface px-3 text-[15px] font-semibold text-ink";
