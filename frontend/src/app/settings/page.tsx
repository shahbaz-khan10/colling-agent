import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { TeamPage } from "@/components/crm/pages";

export const metadata: Metadata = { title: "Settings" };

export default function SettingsRoute() {
  return (
    <SignedIn>
      <TeamPage />
    </SignedIn>
  );
}
