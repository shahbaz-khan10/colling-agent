import type { Metadata } from "next";
import { Suspense } from "react";

import { DashboardPage } from "@/components/analytics/pages";
import { SignedIn } from "@/components/crm/SignedIn";
import { Loading } from "@/components/crm/ui";

export const metadata: Metadata = { title: "Dashboard" };

export default function DashboardRoute() {
  return (
    <Suspense fallback={<Loading />}>
      <SignedIn>
        <DashboardPage />
      </SignedIn>
    </Suspense>
  );
}
