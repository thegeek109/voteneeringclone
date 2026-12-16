"use client";

import { useSyncExternalStore } from "react";

/**
 * The situation room's light/dark choice, shared by the room frame and the
 * sign-in page's Situation room tab. The agent app is light only.
 */
export type Theme = "light" | "dark";
const THEME_KEY = "room-theme";
const THEME_EVENT = "room-theme-change";

/** Saved choice, else the device setting. */
function readTheme(): Theme {
  try {
    const value = localStorage.getItem(THEME_KEY);
    if (value === "dark" || value === "light") return value;
  } catch {
    // Storage blocked: fall back to the device setting.
  }
  return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function subscribeTheme(onChange: () => void) {
  window.addEventListener(THEME_EVENT, onChange);
  window.addEventListener("storage", onChange);
  return () => {
    window.removeEventListener(THEME_EVENT, onChange);
    window.removeEventListener("storage", onChange);
  };
}

function saveTheme(theme: Theme) {
  try {
    localStorage.setItem(THEME_KEY, theme);
  } catch {
    // Not remembered; the event below still switches it for this visit.
  }
  window.dispatchEvent(new Event(THEME_EVENT));
}

/** The room theme and a switch for it. Light on the server render. */
export function useRoomTheme(): { theme: Theme; toggle: () => void } {
  const theme = useSyncExternalStore(subscribeTheme, readTheme, () => "light" as Theme);
  return { theme, toggle: () => saveTheme(theme === "dark" ? "light" : "dark") };
}
