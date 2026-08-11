"use client";

import type { MoverClass, ProductListItem, StockBand } from "@pourcast/api-client";
import { queryKeys } from "@pourcast/api-client";
import {
  Badge,
  EmptyState,
  Field,
  Input,
  Select,
  Skeleton,
  Table,
  TableWrap,
  Tbody,
  Td,
  Th,
  Thead,
} from "@pourcast/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const CATEGORIES = [
  "wine",
  "whiskey",
  "brandy",
  "tequila",
  "mezcal",
  "vodka",
  "beer",
  "cider",
  "rum",
  "gin",
  "liqueur",
  "sake_and_soju",
  "ready_to_drink",
  "vermouth",
  "moonshine",
  "non_alcoholic",
  "unclassified",
];
const STOCK_BANDS = ["out", "low", "healthy", "overstocked", "unknown"];
const MOVER_CLASSES = ["fast", "steady", "slow", "dead"];

const STOCK_TONE: Record<StockBand, "danger" | "warning" | "success" | "info" | "neutral"> = {
  out: "danger",
  low: "warning",
  healthy: "success",
  overstocked: "info",
  unknown: "neutral",
};

const MOVER_TONE: Record<MoverClass, "success" | "info" | "warning" | "danger"> = {
  fast: "success",
  steady: "info",
  slow: "warning",
  dead: "danger",
};

/** Decimals cross the wire as strings so no cent is ever lost to a float. */
function money(value: string | number | null | undefined): string {
  return value === null || value === undefined ? "—" : `$${Number(value).toFixed(2)}`;
}

export function ProductsTable() {
  const api = useApiClient();
  const [search, setSearch] = useState("");
  const [category, setCategory] = useState("");
  const [stockBand, setStockBand] = useState("");
  const [moverClass, setMoverClass] = useState("");

  const query = {
    search: search || undefined,
    category: category || undefined,
    stock_band: stockBand || undefined,
    mover_class: moverClass || undefined,
    limit: 100,
  };

  const { data, error, isPending } = useQuery({
    queryKey: queryKeys.products(query),
    queryFn: ({ signal }) => api.listProducts(query, signal),
  });

  return (
    <div className="grid gap-4">
      <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
        <Field label="Search">
          <Input
            value={search}
            onChange={(event) => setSearch(event.target.value)}
            placeholder="Name, SKU, or brand"
          />
        </Field>
        <Field label="Category">
          <Select value={category} onChange={(event) => setCategory(event.target.value)}>
            <option value="">All categories</option>
            {CATEGORIES.map((value) => (
              <option key={value} value={value}>
                {value.replaceAll("_", " ")}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Stock">
          <Select value={stockBand} onChange={(event) => setStockBand(event.target.value)}>
            <option value="">Any stock level</option>
            {STOCK_BANDS.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Movement">
          <Select value={moverClass} onChange={(event) => setMoverClass(event.target.value)}>
            <option value="">Any movement</option>
            {MOVER_CLASSES.map((value) => (
              <option key={value} value={value}>
                {value}
              </option>
            ))}
          </Select>
        </Field>
      </div>

      {error ? <QueryError error={error} what="products" /> : null}

      {isPending ? (
        <Skeleton className="h-64 w-full" />
      ) : data && data.items.length > 0 ? (
        <>
          <p className="text-sm text-ink-muted">
            {data.total} product{data.total === 1 ? "" : "s"}
          </p>
          <TableWrap>
            <Table>
              <Thead>
                <tr>
                  <Th>Product</Th>
                  <Th>Category</Th>
                  <Th className="text-right">Price</Th>
                  <Th className="text-right">Margin</Th>
                  <Th className="text-right">Stock</Th>
                  <Th>Movement</Th>
                  <Th className="text-right">Sold ({data.items[0]?.signals.window_days}d)</Th>
                  <Th>Art</Th>
                </tr>
              </Thead>
              <Tbody>
                {data.items.map((product) => (
                  <ProductRow key={product.id} product={product} />
                ))}
              </Tbody>
            </Table>
          </TableWrap>
        </>
      ) : (
        <TableWrap>
          <EmptyState
            title="No products yet"
            hint="Import a catalogue CSV from the Data imports tab to get started."
          />
        </TableWrap>
      )}
    </div>
  );
}

function ProductRow({ product }: { product: ProductListItem }) {
  const { signals } = product;

  return (
    <tr className="hover:bg-surface-sunken/40">
      <Td>
        <div className="font-medium text-ink">{product.name}</div>
        <div className="text-xs text-ink-muted">
          {product.sku}
          {product.brand ? ` · ${product.brand}` : ""}
        </div>
      </Td>
      <Td className="capitalize">{product.category}</Td>
      <Td className="text-right tabular-nums">{money(product.price)}</Td>
      <Td className="text-right tabular-nums">
        {money(product.margin)}
        {product.margin_pct ? (
          <span className="ml-1 text-xs text-ink-muted">
            ({Number(product.margin_pct).toFixed(0)}%)
          </span>
        ) : null}
      </Td>
      <Td className="text-right tabular-nums">
        {signals.stock_on_hand ?? "—"}
        <div className="mt-1">
          <Badge tone={STOCK_TONE[signals.stock_band]}>{signals.stock_band}</Badge>
        </div>
      </Td>
      <Td>
        <Badge tone={MOVER_TONE[signals.mover_class]}>{signals.mover_class}</Badge>
        <div className="mt-1 text-xs text-ink-muted">
          {Number(signals.velocity_per_day).toFixed(2)}/day
        </div>
      </Td>
      <Td className="text-right tabular-nums">{signals.units_sold}</Td>
      <Td>
        {product.cleared_asset_count > 0 ? (
          <Badge tone="success">{product.cleared_asset_count} cleared</Badge>
        ) : (
          // Without a cleared asset, Phase 2 will flag any draft for this bottle as needing a human.
          <Badge tone="warning">needs image</Badge>
        )}
      </Td>
    </tr>
  );
}
