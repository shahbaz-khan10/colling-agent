import type { Metadata } from "next";

import { LiveConversation } from "@/components/conversation/LiveConversation";
import { SignedIn } from "@/components/crm/SignedIn";
import { PageHeader } from "@/components/PageHeader";

export const metadata: Metadata = { title: "Live Conversation" };

export default function ConversationPage() {
  return (
    <>
      <PageHeader
        title="Live Conversation"
        description="Talk to the AI sales agent with your microphone. It waits until you finish, answers by voice, and stops when you interrupt."
      />
      <SignedIn>
        <LiveConversation />
      </SignedIn>
    </>
  );
}
