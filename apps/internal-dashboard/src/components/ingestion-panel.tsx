"use client";

import type { IngestionRowError, IngestionRun, IngestionStatus } from "@pourcast/api-client";
import { queryKeys } from "@pourcast/api-client";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Skeleton,
  Table,
  TableWrap,
  Tbody,
  Td,
  Th,
  Thead,
} from "@pourcast/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const STATUS_TONE: Record<IngestionStatus, "success" | "warning" | "danger"> = {
  success: "success",
  partial: "warning",
  failed: "danger",
};

type UploadKind = "catalog" | "inventory" | "sales";
type Notice = { tone: "info" | "warning" | "error"; text: string };

const UPLOADS: { kind: UploadKind; title: string; description: string; columns: string }[] = [
  {
    kind: "catalog",
    title: "Product catalogue",
    description:
      "Creates or updates products by SKU. Any column we don't recognise is kept on the product for the caption writer to use later.",
    columns: "sku, name, category, brand, cost, price, abv, size_ml, …",
  },
  {
    kind: "inventory",
    title: "Inventory",
    description:
      "Appends a stock snapshot. Snapshots are history, not a running total — re-uploading the identical file does nothing.",
    columns: "sku, stock_on_hand, captured_at (optional)",
  },
  {
    kind: "sales",
    title: "Sales",
    description:
      "Per-product period totals. A period already imported is updated rather than double-counted.",
    columns: "sku, date, units_sold, revenue (optional)",
  },
];

export function IngestionPanel() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [message, setMessage] = useState<Notice | null>(null);

  const runs = useQuery({
    queryKey: queryKeys.ingestionRuns,
    queryFn: ({ signal }) => api.listIngestionRuns(25, signal),
  });

  // Each branch summarises its own result, so nothing needs casting back out of a union afterwards.
  const upload = useMutation({
    mutationFn: async ({ kind, file }: { kind: UploadKind; file: File }): Promise<Notice> => {
      if (kind === "catalog") {
        const result = await api.importProductsCsv(file);
        return {
          tone: result.failed > 0 ? "warning" : "info",
          text: `${result.created} created, ${result.updated} updated, ${result.failed} failed.`,
        };
      }

      const run =
        kind === "inventory" ? await api.uploadInventoryCsv(file) : await api.uploadSalesCsv(file);

      if (run.duplicate) {
        return { tone: "info", text: "That exact file was already imported, so nothing changed." };
      }
      return {
        tone: run.rows_failed > 0 ? "warning" : "info",
        text: `${run.rows_processed} rows imported, ${run.rows_failed} failed.`,
      };
    },
    onSuccess: (notice) => {
      setMessage(notice);
      void queryClient.invalidateQueries({ queryKey: queryKeys.ingestionRuns });
      void queryClient.invalidateQueries({ queryKey: ["products"] });
    },
    onError: (error: Error) => setMessage({ tone: "error", text: error.message }),
  });

  return (
    <div className="grid gap-6">
      {message ? <Alert tone={message.tone}>{message.text}</Alert> : null}

      <div className="grid gap-4 lg:grid-cols-3">
        {UPLOADS.map((config) => (
          <UploadCard
            key={config.kind}
            {...config}
            busy={upload.isPending}
            onFile={(file) => upload.mutate({ kind: config.kind, file })}
          />
        ))}
      </div>

      <div>
        <h2 className="mb-3 text-sm font-semibold text-slate-900 dark:text-slate-100">
          Import history
        </h2>
        {runs.error ? <QueryError error={runs.error} what="import history" /> : null}
        {runs.isPending ? (
          <Skeleton className="h-40 w-full" />
        ) : runs.data && runs.data.items.length > 0 ? (
          <TableWrap>
            <Table>
              <Thead>
                <tr>
                  <Th>When</Th>
                  <Th>Kind</Th>
                  <Th>File</Th>
                  <Th>Status</Th>
                  <Th className="text-right">Imported</Th>
                  <Th className="text-right">Failed</Th>
                </tr>
              </Thead>
              <Tbody>
                {runs.data.items.map((run) => (
                  <RunRow key={run.id} run={run} />
                ))}
              </Tbody>
            </Table>
          </TableWrap>
        ) : (
          <TableWrap>
            <EmptyState title="Nothing imported yet" hint="Upload a CSV above." />
          </TableWrap>
        )}
      </div>
    </div>
  );
}

function UploadCard({
  title,
  description,
  columns,
  busy,
  onFile,
}: {
  title: string;
  description: string;
  columns: string;
  busy: boolean;
  onFile: (file: File) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);

  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>
        <p className="mb-3 font-mono text-xs text-slate-500 dark:text-slate-400">{columns}</p>
        <input
          ref={inputRef}
          type="file"
          accept=".csv,text/csv"
          className="hidden"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) onFile(file);
            event.target.value = "";
          }}
        />
        <Button onClick={() => inputRef.current?.click()} disabled={busy} size="sm">
          {busy ? "Uploading…" : "Choose CSV"}
        </Button>
      </CardContent>
    </Card>
  );
}

function RunRow({ run }: { run: IngestionRun }) {
  const [open, setOpen] = useState(false);
  const errors = (run.error_detail?.errors ?? []) as IngestionRowError[];

  return (
    <>
      <tr className="hover:bg-slate-50 dark:hover:bg-slate-800/40">
        <Td className="whitespace-nowrap text-slate-500">
          {new Date(run.created_at).toLocaleString()}
        </Td>
        <Td className="capitalize">{run.kind}</Td>
        <Td className="max-w-[16rem] truncate">{run.filename ?? "—"}</Td>
        <Td>
          <Badge tone={STATUS_TONE[run.status]}>{run.status}</Badge>
        </Td>
        <Td className="text-right tabular-nums">{run.rows_processed}</Td>
        <Td className="text-right tabular-nums">
          {run.rows_failed > 0 ? (
            <button
              type="button"
              onClick={() => setOpen((value) => !value)}
              className="font-medium text-amber-700 underline underline-offset-2 dark:text-amber-500"
            >
              {run.rows_failed}
            </button>
          ) : (
            0
          )}
        </Td>
      </tr>
      {open && errors.length > 0 ? (
        <tr>
          <Td colSpan={6} className="bg-slate-50 dark:bg-slate-950/40">
            <ul className="space-y-1 text-xs text-slate-600 dark:text-slate-400">
              {errors.map((error, index) => (
                <li key={index}>
                  {error.row > 0 ? <span className="font-mono">row {error.row}: </span> : null}
                  {error.message}
                </li>
              ))}
            </ul>
          </Td>
        </tr>
      ) : null}
    </>
  );
}
