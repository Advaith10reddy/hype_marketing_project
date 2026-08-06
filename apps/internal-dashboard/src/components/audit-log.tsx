"use client";

import { queryKeys } from "@pourcast/api-client";
import { Alert, EmptyState, Skeleton, Table, TableWrap, Tbody, Td, Th, Thead } from "@pourcast/ui";
import { useQuery } from "@tanstack/react-query";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

export function AuditLogView() {
  const api = useApiClient();
  const entries = useQuery({
    queryKey: queryKeys.auditLog,
    queryFn: ({ signal }) => api.listAuditLog(100, signal),
  });

  return (
    <div className="grid gap-4">
      <Alert tone="info">
        Every approval, rejection, edit, and regeneration is recorded here with its actor. For a
        regulated category this is the evidence trail — entries are appended, never changed.
      </Alert>

      {entries.error ? <QueryError error={entries.error} what="the audit log" /> : null}

      {entries.isPending ? (
        <Skeleton className="h-64 w-full" />
      ) : entries.data && entries.data.items.length > 0 ? (
        <TableWrap>
          <Table>
            <Thead>
              <tr>
                <Th>When</Th>
                <Th>Action</Th>
                <Th>Entity</Th>
                <Th>Detail</Th>
              </tr>
            </Thead>
            <Tbody>
              {entries.data.items.map((entry) => (
                <tr key={entry.id}>
                  <Td className="whitespace-nowrap text-slate-500">
                    {new Date(entry.created_at).toLocaleString()}
                  </Td>
                  <Td className="font-medium">{entry.action.replace(/_/g, " ")}</Td>
                  <Td className="font-mono text-xs text-slate-500">
                    {entry.entity_type}
                    {entry.entity_id ? ` · ${entry.entity_id.slice(0, 8)}` : ""}
                  </Td>
                  <Td className="text-xs text-slate-600 dark:text-slate-400">
                    {Object.entries(entry.detail ?? {})
                      .map(([key, value]) => `${key}: ${String(value)}`)
                      .join(", ")}
                  </Td>
                </tr>
              ))}
            </Tbody>
          </Table>
        </TableWrap>
      ) : (
        <TableWrap>
          <EmptyState title="Nothing recorded yet" hint="Approve or edit a draft to see it here." />
        </TableWrap>
      )}
    </div>
  );
}
