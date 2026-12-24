import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { CallWorkspace } from "@/components/workspace/CallWorkspace";

export const metadata: Metadata = { title: "Call Workspace" };

export default function CallWorkspaceRoute() {
  return (
    <SignedIn bare>
      <CallWorkspace />
    </SignedIn>
  );
}
