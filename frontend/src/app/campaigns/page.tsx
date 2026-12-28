import type { Metadata } from "next";

import { CampaignsPage } from "@/components/campaigns/CampaignsPage";
import { SignedIn } from "@/components/crm/SignedIn";

export const metadata: Metadata = { title: "Campaigns" };

export default function CampaignsRoute() {
  return (
    <SignedIn>
      <CampaignsPage />
    </SignedIn>
  );
}
