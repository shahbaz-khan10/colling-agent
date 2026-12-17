import type { Metadata } from "next";
import { Suspense } from "react";

import { AnalyticsPage } from "@/components/analytics/pages";
import { SignedIn } from "@/components/crm/SignedIn";
import { Loading } from "@/components/crm/ui";

export const metadata: Metadata = { title: "Analytics" };

export default function AnalyticsRoute() {
  return (
    <Suspense fallback={<Loading />}>
      <SignedIn>
        <AnalyticsPage />
      </SignedIn>
    </Suspense>
  );
}
