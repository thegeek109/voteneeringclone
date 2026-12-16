import { SignInPage } from "@/components/sign-in-page";

export const metadata = { title: "Situation room sign in" };

/** The sign-in page with the Situation room tab chosen. */
export default function Page() {
  return <SignInPage tab="room" />;
}
