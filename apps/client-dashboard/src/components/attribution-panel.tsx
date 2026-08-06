"use client";

import { queryKeys } from "@pourcast/api-client";
import {
  Alert,
  Badge,
  Card,
  CardContent,
  CardDescription,
  CardHeader,
  CardTitle,
  EmptyState,
  Skeleton,
} from "@pourcast/ui";
import { useQuery } from "@tanstack/react-query";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const CONFIDENCE_TONE = {
  none: "neutral",
  low: "warning",
  moderate: "info",
} as const;

/**
 * Sales impact.
 *
 * The framing is the feature. `00-PROJECT-OVERVIEW.md` requires correlation to be shown as
 * correlation, so the explainer is not a footnote the user can miss — it sits above the numbers, and
 * every row carries its own caveats and confidence.
 */
export function AttributionPanel() {
  const api = useApiClient();

  const promo = useQuery({
    queryKey: queryKeys.promoAttribution,
    queryFn: ({ signal }) => api.getPromoAttribution(signal),
  });
  const links = useQuery({
    queryKey: queryKeys.linkClicks,
    queryFn: ({ signal }) => api.getLinkClicks(signal),
  });
  const correlation = useQuery({
    queryKey: queryKeys.correlation,
    queryFn: ({ signal }) => api.getCorrelation(signal),
  });

  return (
    <div className="grid gap-6">
      <Alert tone="info" title="How we measure this">
        <ul className="mt-2 list-disc space-y-1 pl-5">
          <li>
            <strong>Promo codes</strong> are the firmest signal: someone had to see a post to know
            the code, so a redemption really did come from the content.
          </li>
          <li>
            <strong>Link clicks</strong> show interest — someone tapped through — but not whether
            they bought anything.
          </li>
          <li>
            <strong>Sales comparison</strong> puts a featured bottle&apos;s sales next to its own
            recent average. It is a <strong>correlation, not proof</strong>: weather, shelf
            placement, price changes and holidays all move sales too, and none of them are
            controlled for here.
          </li>
        </ul>
        <p className="mt-2">
          We would rather show you a number you can trust than a bigger one you can&apos;t.
        </p>
      </Alert>

      <div className="grid gap-6 lg:grid-cols-2">
        <Card>
          <CardHeader>
            <CardTitle>Promo code redemptions</CardTitle>
            <CardDescription>Directly traceable to a post or campaign.</CardDescription>
          </CardHeader>
          <CardContent>
            {promo.error ? <QueryError error={promo.error} what="promo codes" /> : null}
            {promo.isPending ? (
              <Skeleton className="h-32 w-full" />
            ) : promo.data && promo.data.length > 0 ? (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {promo.data.map((entry) => (
                  <li
                    key={entry.promo_code_id}
                    className="flex items-baseline justify-between gap-2 py-2.5"
                  >
                    <span className="font-mono text-sm">{entry.code}</span>
                    <span className="text-sm text-slate-600 dark:text-slate-400">
                      {entry.redemptions} redemption{entry.redemptions === 1 ? "" : "s"}
                      {Number(entry.revenue) > 0 ? ` · $${Number(entry.revenue).toFixed(2)}` : ""}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState
                title="No promo codes yet"
                hint="Tie a code to a campaign and redemptions will appear here."
              />
            )}
          </CardContent>
        </Card>

        <Card>
          <CardHeader>
            <CardTitle>Link clicks</CardTitle>
            <CardDescription>Taps through the link in your bio.</CardDescription>
          </CardHeader>
          <CardContent>
            {links.error ? <QueryError error={links.error} what="link clicks" /> : null}
            {links.isPending ? (
              <Skeleton className="h-32 w-full" />
            ) : links.data && links.data.length > 0 ? (
              <ul className="divide-y divide-slate-100 dark:divide-slate-800">
                {links.data.map((entry) => (
                  <li
                    key={entry.short_code}
                    className="flex items-baseline justify-between gap-2 py-2.5"
                  >
                    <span className="font-mono text-sm">{entry.short_code}</span>
                    <span className="text-sm text-slate-600 dark:text-slate-400">
                      {entry.clicks} click{entry.clicks === 1 ? "" : "s"}
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <EmptyState title="No clicks yet" />
            )}
          </CardContent>
        </Card>
      </div>

      <Card>
        <CardHeader>
          <CardTitle>Featured bottles: sales after posting</CardTitle>
          <CardDescription>
            Compared with each bottle&apos;s own recent average. Correlation, not causation.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {correlation.error ? (
            <QueryError error={correlation.error} what="the sales comparison" />
          ) : null}
          {correlation.isPending ? (
            <Skeleton className="h-48 w-full" />
          ) : correlation.data && correlation.data.length > 0 ? (
            <ul className="divide-y divide-slate-100 dark:divide-slate-800">
              {correlation.data.map((entry) => (
                <li key={`${entry.product_id}-${entry.posted_on}`} className="py-3">
                  <div className="flex flex-wrap items-baseline gap-2">
                    <span className="font-medium text-slate-900 dark:text-slate-100">
                      {entry.product_name}
                    </span>
                    <span className="text-xs text-slate-500">posted {entry.posted_on}</span>
                    <Badge tone={CONFIDENCE_TONE[entry.confidence as keyof typeof CONFIDENCE_TONE]}>
                      {entry.confidence === "none"
                        ? "not enough data"
                        : `${entry.confidence} confidence`}
                    </Badge>
                  </div>
                  <p className="mt-1 text-sm text-slate-700 dark:text-slate-300">{entry.summary}</p>
                  {entry.caveats.length > 0 ? (
                    <ul className="mt-1 list-disc space-y-0.5 pl-5 text-xs text-slate-500">
                      {entry.caveats.map((caveat) => (
                        <li key={caveat}>{caveat}</li>
                      ))}
                    </ul>
                  ) : null}
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState
              title="Nothing to compare yet"
              hint="This needs published posts featuring a product, plus sales history for it."
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}
