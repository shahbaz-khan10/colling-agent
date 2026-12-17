import type { Metadata } from "next";
import { Suspense } from "react";

import { SalesPage } from "@/components/analytics/pages";
import { SignedIn } from "@/components/crm/SignedIn";
import { Loading } from "@/components/crm/ui";

export const metadata: Metadata = { title: "Sales" };

export default function SalesRoute() {
  return (
    <Suspense fallback={<Loading />}>
      <SignedIn>
        <SalesPage />
      </SignedIn>
    </Suspense>
  );
}
