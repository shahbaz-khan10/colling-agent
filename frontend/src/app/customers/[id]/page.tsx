import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { CustomerPage } from "@/components/crm/pages";

export const metadata: Metadata = { title: "Customer" };

export default async function CustomersDetailRoute({ params }: { params: Promise<{ id: string }> }) {
  return (
    <SignedIn>
      <CustomerPage id={(await params).id} />
    </SignedIn>
  );
}
