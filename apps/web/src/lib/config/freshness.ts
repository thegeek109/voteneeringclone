/** How long before "last seen" or live data is treated as stale, in seconds. */
export const STALE_AFTER_SECONDS = {
  room: 120,
  agent: 300,
} as const;
