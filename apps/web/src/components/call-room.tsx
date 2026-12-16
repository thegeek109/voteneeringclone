"use client";

import { useEffect, useState } from "react";
import { api } from "@/lib/api/client";
import { roomPhoneLink } from "@/lib/format/phone";

/** The last number the server gave, so it shows with no network (this phone only). */
const KEY = "situation-room-phone";

function cached(): string | null {
  try {
    return typeof window === "undefined" ? null : window.localStorage.getItem(KEY);
  } catch {
    return null;
  }
}

/** SITUATION_ROOM_PHONE from the API (GET /me/contact), or null when it is not set. */
export function useRoomPhone(): string | null {
  const [phone, setPhone] = useState<string | null>(cached);
  useEffect(() => {
    let stale = false;
    api<{ situation_room_phone: string | null }>("/me/contact").then(
      (got) => {
        if (stale) return;
        setPhone(got.situation_room_phone);
        try {
          if (got.situation_room_phone) window.localStorage.setItem(KEY, got.situation_room_phone);
          else window.localStorage.removeItem(KEY);
        } catch {
          // Storage blocked: the number still shows while this page is open.
        }
      },
      () => undefined, // Offline or signed out: keep the last number, or none.
    );
    return () => {
      stale = true;
    };
  }, []);
  return phone;
}

/** "Call the situation room on +234 803 123 4567." (tap to call), or "Call the situation room." with no number. */
export function CallRoom({ phone }: { phone: string | null }) {
  const link = roomPhoneLink(phone);
  if (!link) return <>Call the situation room.</>;
  return (
    <>
      Call the situation room on{" "}
      <a
        href={link.href}
        className="-my-3 inline-block whitespace-nowrap py-3 font-mono font-semibold text-brand underline underline-offset-2"
      >
        {link.text}
      </a>
      .
    </>
  );
}
