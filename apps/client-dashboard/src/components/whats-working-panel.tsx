"use client";

import { CLIENT_ROLES, queryKeys } from "@pourcast/api-client";
import {
  Alert,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  RoleGate,
  Skeleton,
  Table,
  TableWrap,
  Tbody,
  Td,
  Th,
  Thead,
} from "@pourcast/ui";
import { useQuery } from "@tanstack/react-query";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const DIMENSION_LABELS: Record<string, string> = {
  theme: "Themed day",
  post_type: "Post format",
  engagement_type: "Interaction",
  posting_hour: "Time of day",
  product_category: "Category",
};

/**
 * "What's working" for the client — plain language, no jargon, and no claim the data cannot carry.
 *
 * With too little measured history this page says so rather than presenting a lucky post as a pattern.
 * The client will remember a confident claim that reverses next month far longer than they will
 * remember an honest "not yet".
 */
export function WhatsWorkingPanel() {
  const api = useApiClient();

  const me = useQuery({ queryKey: queryKeys.me, queryFn: ({ signal }) => api.getMe(signal) });
  const working = useQuery({
    queryKey: queryKeys.whatsWorking,
    queryFn: ({ signal }) => api.getWhatsWorking(signal),
  });

  if (me.error) return <QueryError error={me.error} what="your profile" />;
  if (me.isPending) return <Skeleton className="h-64 w-full" />;

  return (
    <RoleGate principal={me.data} allowed={CLIENT_ROLES}>
      <div className="grid gap-6">
        {working.error ? <QueryError error={working.error} what="performance" /> : null}

        {working.isPending ? (
          <Skeleton className="h-64 w-full" />
        ) : working.data ? (
          <>
            <Card>
              <CardHeader>
                <CardTitle>What is working</CardTitle>
                <CardDescription>{working.data.note}</CardDescription>
              </CardHeader>
              <CardContent>
                {working.data.headlines.length > 0 ? (
                  <ul className="space-y-3">
                    {working.data.headlines.map((line) => (
                      <li
                        key={line}
                        className="rounded-md bg-slate-50 p-3 text-sm text-slate-700 dark:bg-slate-900 dark:text-slate-300"
                      >
                        {line}
                      </li>
                    ))}
                  </ul>
                ) : (
                  <Alert tone="info" title="Not enough posts measured yet">
                    We would rather say nothing than call a trend off two or three posts. This fills
                    in as more posts go live and the platforms report back — usually a few weeks of
                    posting.
                  </Alert>
                )}

                {working.data.best_posting_hour_label ? (
                  <p className="mt-4 text-sm text-slate-600 dark:text-slate-400">
                    Best time of day so far:{" "}
                    <span className="font-semibold text-slate-900 dark:text-slate-100">
                      {working.data.best_posting_hour_label}
                    </span>{" "}
                    (your local time). We use this as a suggestion when scheduling — it is not a
                    rule.
                  </p>
                ) : null}
              </CardContent>
            </Card>

            <Card>
              <CardHeader>
                <CardTitle>The numbers behind it</CardTitle>
                <CardDescription>
                  Average engagement per person reached. &ldquo;Posts&rdquo; is how many posts are
                  behind each average — anything under {working.data.sample_floor} is shown but not
                  treated as a trend.
                </CardDescription>
              </CardHeader>
              <CardContent>
                {working.data.rollups.length > 0 ? (
                  <TableWrap>
                    <Table>
                      <Thead>
                        <tr>
                          <Th>What</Th>
                          <Th />
                          <Th className="text-right">Engagement</Th>
                          <Th className="text-right">Avg reach</Th>
                          <Th className="text-right">Posts</Th>
                        </tr>
                      </Thead>
                      <Tbody>
                        {working.data.rollups.map((rollup) => (
                          <tr key={`${rollup.dimension}-${rollup.value}`}>
                            <Td className="text-slate-500">
                              {DIMENSION_LABELS[rollup.dimension] ?? rollup.dimension}
                            </Td>
                            <Td className="font-medium capitalize text-slate-900 dark:text-slate-100">
                              {rollup.label}
                            </Td>
                            <Td className="text-right tabular-nums">
                              {rollup.avg_engagement_rate ? `${rollup.avg_engagement_rate}%` : "—"}
                            </Td>
                            <Td className="text-right tabular-nums">
                              {rollup.avg_reach?.toLocaleString() ?? "—"}
                            </Td>
                            <Td className="text-right tabular-nums">
                              {rollup.sample_size}
                              {rollup.reliable ? null : (
                                <span className="ml-1 text-xs text-slate-400">too few to call</span>
                              )}
                            </Td>
                          </tr>
                        ))}
                      </Tbody>
                    </Table>
                  </TableWrap>
                ) : (
                  <p className="text-sm text-slate-500">
                    Nothing measured yet. This fills in as posts go out.
                  </p>
                )}
              </CardContent>
            </Card>
          </>
        ) : null}
      </div>
    </RoleGate>
  );
}
