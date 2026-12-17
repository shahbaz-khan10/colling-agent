import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { CallHistoryPage } from "@/components/crm/pages";

export const metadata: Metadata = { title: "Call history" };

export default function CallHistoryRoute() {
  return (
    <SignedIn>
      <CallHistoryPage />
    </SignedIn>
  );
}
