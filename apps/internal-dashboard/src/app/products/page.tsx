import { AppShell } from "@/components/app-shell";
import { ProductsTable } from "@/components/products-table";

export default function ProductsPage() {
  return (
    <AppShell
      title="Products"
      description="The catalogue the decision engine ranks. Stock and movement come from your imports; margin is computed from cost and price."
    >
      <ProductsTable />
    </AppShell>
  );
}
