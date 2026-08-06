"use client";

import { queryKeys } from "@pourcast/api-client";
import { Alert, EmptyState, Skeleton, Table, TableWrap, Tbody, Td, Th, Thead } from "@pourcast/ui";
import { useQuery } from "@tanstack/react-query";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

export function EngagementPanel() {
  const api = useApiClient();
  const engagement = useQuery({
    queryKey: queryKeys.engagement(60),
    queryFn: ({ signal }) => api.getEngagement(60, signal),
  });

  return (
    <div className="grid gap-4">
      <Alert tone="info">
        Each row is the most recent reading for a post. Numbers keep rising for a few days after
        publishing, so a new post will look quieter than an older one.
      </Alert>

      {engagement.error ? <QueryError error={engagement.error} what="engagement" /> : null}

      {engagement.isPending ? (
        <Skeleton className="h-64 w-full" />
      ) : engagement.data && engagement.data.length > 0 ? (
        <TableWrap>
          <Table>
            <Thead>
              <tr>
                <Th>Posted</Th>
                <Th>Platform</Th>
                <Th>Format</Th>
                <Th className="text-right">Reach</Th>
                <Th className="text-right">Likes</Th>
                <Th className="text-right">Comments</Th>
                <Th className="text-right">Saves</Th>
                <Th className="text-right">Engagement</Th>
              </tr>
            </Thead>
            <Tbody>
              {engagement.data.map((row) => (
                <tr key={`${row.post_draft_id}-${row.platform}`}>
                  <Td className="whitespace-nowrap text-slate-500">{row.target_date ?? "—"}</Td>
                  <Td className="capitalize">{row.platform}</Td>
                  <Td className="capitalize">
                    {(row.post_type ?? "—").replace("_", " ")}
                    {row.engagement_type && row.engagement_type !== "none" ? (
                      <span className="block text-xs text-slate-500">
                        {row.engagement_type.replace("_", " ")}
                      </span>
                    ) : null}
                  </Td>
                  <Td className="text-right tabular-nums">{row.reach?.toLocaleString() ?? "—"}</Td>
                  <Td className="text-right tabular-nums">{row.likes ?? "—"}</Td>
                  <Td className="text-right tabular-nums">{row.comments ?? "—"}</Td>
                  <Td className="text-right tabular-nums">{row.saves ?? "—"}</Td>
                  <Td className="text-right tabular-nums font-medium">
                    {row.engagement_rate ? `${row.engagement_rate}%` : "—"}
                  </Td>
                </tr>
              ))}
            </Tbody>
          </Table>
        </TableWrap>
      ) : (
        <TableWrap>
          <EmptyState
            title="No measurements yet"
            hint="This fills in once posts have gone live and the platforms report back."
          />
        </TableWrap>
      )}
    </div>
  );
}
