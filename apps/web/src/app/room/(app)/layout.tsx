import { Suspense, type ReactNode } from "react";
import { RoomSession } from "./room-session";

export default function Layout({ children }: { children: ReactNode }) {
  // The side menu reads the URL (which Setup tab is open).
  return (
    <Suspense fallback={null}>
      <RoomSession>{children}</RoomSession>
    </Suspense>
  );
}
