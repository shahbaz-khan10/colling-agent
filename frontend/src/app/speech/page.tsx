import type { Metadata } from "next";

import { SignedIn } from "@/components/crm/SignedIn";
import { PageHeader } from "@/components/PageHeader";
import { SpeechPlayground } from "@/components/stt/SpeechPlayground";

export const metadata: Metadata = { title: "Speech to Text" };

export default function SpeechPage() {
  return (
    <>
      <PageHeader
        title="Speech to Text"
        description="Transcribe an audio file with the local speech model, and optionally pass the text to the AI brain."
      />
      <SignedIn>
        <SpeechPlayground />
      </SignedIn>
    </>
  );
}
