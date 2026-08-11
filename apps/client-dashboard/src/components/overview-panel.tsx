"use client";

import { CLIENT_ROLES, queryKeys } from "@pourcast/api-client";
import {
  Alert,
  BarList,
  Button,
  Card,
  CardContent,
  RoleGate,
  Section,
  Skeleton,
  Stat,
  StatGrid,
  type BarDatum,
} from "@pourcast/ui";
import { useQuery } from "@tanstack/react-query";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const WINDOW_DAYS = 30;
const THEME_WINDOW_DAYS = 90;

export function OverviewPanel() {
  const api = useApiClient();

  const me = useQuery({ queryKey: queryKeys.me, queryFn: ({ signal }) => api.getMe(signal) });
  const overview = useQuery({
    queryKey: queryKeys.analyticsOverview(WINDOW_DAYS),
    queryFn: ({ signal }) => api.getAnalyticsOverview(WINDOW_DAYS, signal),
  });
  const themes = useQuery({
    queryKey: queryKeys.themePerformance(THEME_WINDOW_DAYS),
    queryFn: ({ signal }) => api.getThemePerformance(THEME_WINDOW_DAYS, signal),
  });

  if (me.error) return <QueryError error={me.error} what="your profile" />;
  if (me.isPending) return <Skeleton className="h-64 w-full" />;

  // The API serialises the rate as a decimal string, so it is parsed once here rather than being
  // compared as text — sorting "9.5" against "10.2" as strings puts the wrong theme on top.
  const themeBars: BarDatum[] = (themes.data ?? [])
    .filter((row) => row.dimension === "theme")
    .map((row) => {
      const rate = row.avg_engagement_rate === null ? null : Number(row.avg_engagement_rate);
      return {
        label: row.value,
        value: rate === null || Number.isNaN(rate) ? null : rate,
        display: rate === null || Number.isNaN(rate) ? "—" : `${rate}%`,
        note: `${row.sample_size} post${row.sample_size === 1 ? "" : "s"}`,
        provisional: !row.reliable,
      };
    });

  return (
    <RoleGate principal={me.data} allowed={CLIENT_ROLES}>
      <div className="space-y-6">
        {overview.error ? <QueryError error={overview.error} what="your metrics" /> : null}

        {/* The four numbers first, at a size that reads across a desk. Everything below is the
            explanation; a client who only has thirty seconds should get the whole story from here. */}
        {overview.isPending ? (
          <StatGrid>
            {[0, 1, 2, 3].map((key) => (
              <Skeleton key={key} className="h-28 w-full" />
            ))}
          </StatGrid>
        ) : overview.data ? (
          <StatGrid>
            <Stat
              label="Posts published"
              value={overview.data.posts_published}
              hint={`last ${overview.data.window_days} days`}
            />
            <Stat
              label="People reached"
              value={overview.data.total_reach.toLocaleString()}
              hint={`last ${overview.data.window_days} days`}
            />
            <Stat
              label="Engagement rate"
              value={overview.data.engagement_rate ? `${overview.data.engagement_rate}%` : "—"}
              hint="of everyone reached"
            />
            <Stat
              label="Followers"
              value={
                overview.data.followers_latest
                  ? overview.data.followers_latest.toLocaleString()
                  : "—"
              }
              delta={
                overview.data.follower_growth === null || overview.data.follower_growth === 0
                  ? undefined
                  : {
                      value: `${overview.data.follower_growth > 0 ? "+" : ""}${overview.data.follower_growth}`,
                      direction: overview.data.follower_growth > 0 ? "up" : "down",
                      intent: overview.data.follower_growth > 0 ? "good" : "bad",
                    }
              }
              hint={`over ${overview.data.window_days} days`}
            />
          </StatGrid>
        ) : null}

        {/* One thing to do today, if there is one. A client console with no call to action turns
            into a report nobody opens twice. */}
        {overview.data && overview.data.comments_needing_reply > 0 ? (
          <Alert
            tone="warning"
            title={`${overview.data.comments_needing_reply} comment${
              overview.data.comments_needing_reply === 1 ? "" : "s"
            } waiting on you`}
          >
            <p>
              Someone asked about price or availability, or raised a complaint. These are the ones
              worth answering today.
            </p>
            <Button
              variant="secondary"
              size="sm"
              className="mt-2"
              onClick={() => {
                window.location.href = "/comments";
              }}
            >
              Open comments
            </Button>
          </Alert>
        ) : null}

        {overview.data && overview.data.posts_measured === 0 ? (
          <Alert tone="info" title="No measurements yet">
            Metrics appear once posts have gone live and the platforms have reported back. Numbers
            keep moving for a few days after a post, so early figures are not final.
          </Alert>
        ) : null}

        <Section
          title="What is working"
          description={`Average engagement by themed day, over the last ${THEME_WINDOW_DAYS} days.`}
        >
          <Card>
            <CardContent>
              {themes.error ? <QueryError error={themes.error} what="theme performance" /> : null}
              {themes.isPending ? (
                <Skeleton className="h-40 w-full" />
              ) : (
                <BarList
                  data={themeBars}
                  emptyLabel="Nothing measured yet. This fills in as posts go out."
                />
              )}
            </CardContent>
            {themeBars.some((row) => row.provisional) ? <CardFooterNote /> : null}
          </Card>
        </Section>
      </div>
    </RoleGate>
  );
}

/** Explains the hatched bars once, at the bottom, rather than repeating a caveat on every row. */
function CardFooterNote() {
  return (
    <div className="rounded-b-card border-t border-line bg-surface-sunken px-5 py-3 text-xs text-ink-muted">
      Hatched bars have too few posts behind them to call a trend yet.
    </div>
  );
}
