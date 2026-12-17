import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { FollowUpsPage } from "@/components/crm/pages";

export const metadata: Metadata = { title: "Follow-ups" };

export default function FollowUpsRoute() {
  return (
    <SignedIn>
      <FollowUpsPage />
    </SignedIn>
  );
}
