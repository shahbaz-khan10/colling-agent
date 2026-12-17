import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { LeadsPage } from "@/components/crm/pages";

export const metadata: Metadata = { title: "Leads" };

export default function LeadsRoute() {
  return (
    <SignedIn>
      <LeadsPage />
    </SignedIn>
  );
}
