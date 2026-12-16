import { SignInPage } from "@/components/sign-in-page";

export const metadata = { title: "Agent sign in" };

/** The sign-in page with the Polling unit agent tab chosen. */
export default function Page() {
  return <SignInPage tab="agent" />;
}
