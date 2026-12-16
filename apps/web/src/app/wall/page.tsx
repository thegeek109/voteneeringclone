import { Suspense } from "react";
import { WallView } from "./wall-view";

export const metadata = { title: "Wall screen" };

export default function Page() {
  return (
    <Suspense fallback={null}>
      <WallView />
    </Suspense>
  );
}
