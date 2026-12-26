import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { TargetingPage } from "@/components/targeting/TargetingPage";

export const metadata: Metadata = { title: "Customer Targeting" };

export default function TargetingRoute() {
  return (
    <SignedIn>
      <TargetingPage />
    </SignedIn>
  );
}
