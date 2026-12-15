import type { Metadata } from "next";
import { notFound } from "next/navigation";

import { ModulePlaceholder } from "@/components/ModulePlaceholder";
import { PageHeader } from "@/components/PageHeader";
import { MODULE_ITEMS, findModule } from "@/lib/navigation";

// Only the known module slugs exist; anything else is a 404.
export const dynamicParams = false;

export function generateStaticParams() {
  return MODULE_ITEMS.map((item) => ({ module: item.href.slice(1) }));
}

type Props = { params: Promise<{ module: string }> };

export async function generateMetadata({ params }: Props): Promise<Metadata> {
  const item = findModule((await params).module);
  return { title: item?.label ?? "Not found" };
}

export default async function ModulePage({ params }: Props) {
  const item = findModule((await params).module);
  if (!item) notFound();

  return (
    <>
      <PageHeader title={item.label} />
      <ModulePlaceholder icon={item.icon} description={item.description} />
    </>
  );
}
