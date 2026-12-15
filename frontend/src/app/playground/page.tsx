import type { Metadata } from "next";

import { PageHeader } from "@/components/PageHeader";
import { Playground } from "@/components/playground/Playground";

export const metadata: Metadata = { title: "AI Playground" };

export default function PlaygroundPage() {
  return (
    <>
      <PageHeader
        title="AI Playground"
        description="Test the AI brain. Conversations are saved and each one keeps its own memory."
      />
      <Playground />
    </>
  );
}
