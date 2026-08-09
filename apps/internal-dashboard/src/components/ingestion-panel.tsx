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
    title: "Product catalogue (optional)",
    description:
      "Creates or updates products by SKU. Any column we don't recognise is kept on the product for the caption writer to use later.",
    columns: "sku, name, category, brand, cost, price, abv, size_ml, …",
  },
  {
    kind: "inventory",
    title: "Inventory",
    description:
      "Appends a stock snapshot. Snapshots are history, not a running total — re-uploading the identical file does nothing.",
    columns:
      "POS export: SKU, Stock Code, Name, Qty On Hand, Unit Cost, Unit Price (creates catalogue)",
  },
  {
    kind: "sales",
    title: "Sales",
    description:
      "Per-product period totals. A period already imported is updated rather than double-counted.",
    columns: "POS export: Stock Code, # Sold, Total Sales (select report dates below)",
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
    mutationFn: async ({
      kind,
      file,
      period,
    }: {
      kind: UploadKind;
      file: File;
      period?: { start: string; end: string };
    }): Promise<Notice> => {
      if (kind === "catalog") {
        const result = await api.importProductsCsv(file);
        return {
          tone: result.failed > 0 ? "warning" : "info",
          text: `${result.created} created, ${result.updated} updated, ${result.failed} failed.`,
        };
      }

      const run =
        kind === "inventory"
          ? await api.uploadInventoryCsv(file)
          : await api.uploadSalesCsv(file, period);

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

  const deleteRun = useMutation({
    mutationFn: (runId: string) => api.deleteIngestionRun(runId),
    onSuccess: (result) => {
      const removed = result.removed_inventory_snapshots + result.removed_sales_records;
      setMessage({
        tone: "info",
        text: `Import deleted. ${removed} imported data row${removed === 1 ? "" : "s"} removed; products were kept.`,
      });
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
            onFile={(file, period) => upload.mutate({ kind: config.kind, file, period })}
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
                  <Th className="text-right">Actions</Th>
                </tr>
              </Thead>
              <Tbody>
                {runs.data.items.map((run) => (
                  <RunRow
                    key={run.id}
                    run={run}
                    busy={deleteRun.isPending}
                    onDelete={() => deleteRun.mutate(run.id)}
                  />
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
  kind,
  title,
  description,
  columns,
  busy,
  onFile,
}: {
  kind: UploadKind;
  title: string;
  description: string;
  columns: string;
  busy: boolean;
  onFile: (file: File, period?: { start: string; end: string }) => void;
}) {
  const inputRef = useRef<HTMLInputElement>(null);
  const [periodStart, setPeriodStart] = useState("");
  const [periodEnd, setPeriodEnd] = useState("");

  return (
    <Card>
      <CardHeader>
        <CardTitle>{title}</CardTitle>
        <CardDescription>{description}</CardDescription>
      </CardHeader>
      <CardContent>
        <p className="mb-3 font-mono text-xs text-slate-500 dark:text-slate-400">{columns}</p>
        {kind === "sales" ? (
          <div className="mb-3 grid grid-cols-2 gap-2">
            <label className="grid gap-1 text-xs font-medium text-slate-700 dark:text-slate-300">
              Report starts
              <input
                type="date"
                value={periodStart}
                onChange={(event) => setPeriodStart(event.target.value)}
                className="rounded border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900"
              />
            </label>
            <label className="grid gap-1 text-xs font-medium text-slate-700 dark:text-slate-300">
              Report ends
              <input
                type="date"
                value={periodEnd}
                onChange={(event) => setPeriodEnd(event.target.value)}
                className="rounded border border-slate-300 bg-white px-2 py-1.5 text-sm dark:border-slate-700 dark:bg-slate-900"
              />
            </label>
          </div>
        ) : null}
        <input
          ref={inputRef}
          type="file"
          accept=".csv,text/csv"
          className="hidden"
          onChange={(event) => {
            const file = event.target.files?.[0];
            if (file) {
              onFile(
                file,
                periodStart && periodEnd ? { start: periodStart, end: periodEnd } : undefined,
              );
            }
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

function RunRow({
  run,
  busy,
  onDelete,
}: {
  run: IngestionRun;
  busy: boolean;
  onDelete: () => void;
}) {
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
        <Td className="text-right">
          <Button
            size="sm"
            variant="danger"
            disabled={busy}
            onClick={() => {
              const warning =
                run.kind === "sales"
                  ? " This cannot restore any earlier sales values this import replaced."
                  : "";
              if (
                window.confirm(
                  `Delete this ${run.kind} import? Its imported data rows and history entry will be removed. Products will stay.${warning}`,
                )
              ) {
                onDelete();
              }
            }}
          >
            {busy ? "Deleting…" : "Delete import"}
          </Button>
        </Td>
      </tr>
      {open && errors.length > 0 ? (
        <tr>
          <Td colSpan={7} className="bg-slate-50 dark:bg-slate-950/40">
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
