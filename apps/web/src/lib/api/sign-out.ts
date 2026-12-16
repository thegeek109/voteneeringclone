"use client";

import { useState } from "react";
import { api } from "@/lib/api/client";

/**
 * Ends the session on the server, then does a full page load of the sign-in
 * page. A full load (not router.replace) throws away every page Cache
 * Components kept in memory, so no earlier form step or data survives.
 * If the network fails we still leave: the session also expires on its own.
 */
export function useSignOut(loginPath: string) {
  const [signingOut, setSigningOut] = useState(false);

  async function signOut() {
    setSigningOut(true);
    await api("/auth/logout", { method: "POST" }).catch(() => undefined);
    window.location.assign(loginPath);
  }

  return { signOut, signingOut };
}
