import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { PageHeader } from "@/components/PageHeader";
import { VoicePlayground } from "@/components/tts/VoicePlayground";

export const metadata: Metadata = { title: "Text to Speech" };

export default function VoicePage() {
  return (
    <>
      <PageHeader
        title="Text to Speech"
        description="Generate speech with the local voice model, from your own text or from the AI brain's reply."
      />
      <SignedIn>
        <VoicePlayground />
      </SignedIn>
    </>
  );
}
