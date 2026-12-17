import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { CustomersPage } from "@/components/crm/pages";

export const metadata: Metadata = { title: "Customers" };

export default function CustomersRoute() {
  return (
    <SignedIn>
      <CustomersPage />
    </SignedIn>
  );
}
