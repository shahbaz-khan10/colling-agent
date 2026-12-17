import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { ActivityPage } from "@/components/crm/pages";

export const metadata: Metadata = { title: "Customer activity" };

export default async function CustomersActivityDetailRoute({ params }: { params: Promise<{ id: string }> }) {
  return (
    <SignedIn>
      <ActivityPage id={(await params).id} />
    </SignedIn>
  );
}
