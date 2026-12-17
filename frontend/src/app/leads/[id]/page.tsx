import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { LeadPage } from "@/components/crm/pages";

export const metadata: Metadata = { title: "Lead" };

export default async function LeadsDetailRoute({ params }: { params: Promise<{ id: string }> }) {
  return (
    <SignedIn>
      <LeadPage id={(await params).id} />
    </SignedIn>
  );
}
