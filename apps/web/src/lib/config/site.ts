/**
 * Fixed text for the whole app. Nothing names a client: the room is
 * Voteneering's national room (the API's CLIENT_NAME is no longer shown).
 */
export const SITE = {
  name: "Voteneering Situation Room",
  shortName: "Situation Room",
  company: "Voteneering Consult Ltd",
  /** Shown wherever figures appear. */
  figuresNotice:
    "All figures here are agent-reported. They are not official INEC results.",
  privacyNotice: "Authorised users only. Every sign-in is recorded.",
} as const;
