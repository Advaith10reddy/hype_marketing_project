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
} from "@pourcast/ui";
import { useQuery } from "@tanstack/react-query";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const WINDOW_DAYS = 30;

export function OverviewPanel() {
  const api = useApiClient();

  const me = useQuery({ queryKey: queryKeys.me, queryFn: ({ signal }) => api.getMe(signal) });
  const overview = useQuery({
    queryKey: queryKeys.analyticsOverview(WINDOW_DAYS),
    queryFn: ({ signal }) => api.getAnalyticsOverview(WINDOW_DAYS, signal),
  });
  const themes = useQuery({
    queryKey: queryKeys.themePerformance(90),
    queryFn: ({ signal }) => api.getThemePerformance(90, signal),
  });

  if (me.error) return <QueryError error={me.error} what="your profile" />;
  if (me.isPending) return <Skeleton className="h-64 w-full" />;

  return (
    <RoleGate principal={me.data} allowed={CLIENT_ROLES}>
      <div className="grid gap-6">
        {overview.error ? <QueryError error={overview.error} what="your metrics" /> : null}

        {overview.isPending ? (
          <Skeleton className="h-32 w-full" />
        ) : overview.data ? (
          <>
            <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
              <Stat label="Posts published" value={overview.data.posts_published} />
              <Stat
                label={`Reach (${overview.data.window_days}d)`}
                value={overview.data.total_reach.toLocaleString()}
              />
              <Stat
                label="Engagement rate"
                value={overview.data.engagement_rate ? `${overview.data.engagement_rate}%` : "—"}
                hint="Likes, comments, shares and saves per person reached"
              />
              <Stat
                label="Follower change"
                value={
                  overview.data.follower_growth === null
                    ? "—"
                    : `${overview.data.follower_growth > 0 ? "+" : ""}${overview.data.follower_growth}`
                }
                hint={
                  overview.data.followers_latest
                    ? `${overview.data.followers_latest.toLocaleString()} now`
                    : undefined
                }
              />
            </div>

            {overview.data.comments_needing_reply > 0 ? (
              <Alert
                tone="warning"
                title={`${overview.data.comments_needing_reply} comments need a reply`}
              >
                Someone asked about price or availability, or raised a complaint. These are the ones
                worth answering today.
              </Alert>
            ) : null}

            {overview.data.posts_measured === 0 ? (
              <Alert tone="info" title="No measurements yet">
                Metrics appear once posts have gone live and the platforms have reported back.
                Numbers keep moving for a few days after a post, so early figures are not final.
              </Alert>
            ) : null}
          </>
        ) : null}

        <Card>
          <CardHeader>
            <CardTitle>What is working</CardTitle>
            <CardDescription>
              Average engagement by themed day and post format, over the last 90 days.
            </CardDescription>
          </CardHeader>
          <CardContent>
            {themes.error ? <QueryError error={themes.error} what="theme performance" /> : null}
            {themes.isPending ? (
              <Skeleton className="h-32 w-full" />
            ) : themes.data && themes.data.length > 0 ? (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {themes.data
                  .filter((row) => row.dimension === "theme")
                  .map((row) => (
                    <li
                      key={`${row.dimension}-${row.value}`}
                      className="flex flex-wrap items-baseline justify-between gap-2 py-2.5"
                    >
                      <span className="font-medium text-slate-900 dark:text-slate-100">
                        {row.value}
                      </span>
                      <span className="text-sm text-slate-600 dark:text-slate-400">
                        {row.avg_engagement_rate ? `${row.avg_engagement_rate}% engagement` : "—"}
                        <span className="ml-2 text-xs text-slate-400">
                          {row.sample_size} post{row.sample_size === 1 ? "" : "s"}
                          {row.reliable ? "" : " · too few to call a trend"}
                        </span>
                      </span>
                    </li>
                  ))}
              </ul>
            ) : (
              <p className="text-sm text-slate-500">
                Nothing measured yet. This fills in as posts go out.
              </p>
            )}
          </CardContent>
        </Card>
      </div>
    </RoleGate>
  );
}

function Stat({ label, value, hint }: { label: string; value: string | number; hint?: string }) {
  return (
    <Card>
      <CardContent className="py-5">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
        <p className="mt-1 text-2xl font-semibold tabular-nums text-slate-900 dark:text-slate-100">
          {value}
        </p>
        {hint ? <p className="mt-1 text-xs text-slate-500">{hint}</p> : null}
      </CardContent>
    </Card>
  );
}
