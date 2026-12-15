import type { Metadata } from "next";

import { PageHeader } from "@/components/PageHeader";
import { ProductsManager } from "@/components/products/ProductsManager";

export const metadata: Metadata = { title: "Products" };

export default function ProductsPage() {
  return (
    <>
      <PageHeader
        title="Products"
        description="The product catalogue the agent answers from. Prices, offers and stock are read from here at answer time; descriptions, FAQs and documents are searched."
      />
      <ProductsManager />
    </>
  );
}
