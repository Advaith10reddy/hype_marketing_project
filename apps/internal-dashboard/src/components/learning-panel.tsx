"use client";

import type {
  ApprovalTrendPoint,
  FeedbackSummary,
  PromptGuidanceLine,
  ScoringAdjustment,
} from "@pourcast/api-client";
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
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const SIGNAL_LABELS: Record<string, string> = {
  edited_caption: "Caption edited",
  edited_hashtags: "Hashtags changed",
  edited_cta: "Call to action rewritten",
  swapped_asset: "Image swapped",
  rejected_tone: "Rejected — tone",
  rejected_compliance: "Rejected — compliance",
  regeneration_requested: "Regeneration asked for",
  approved_as_is: "Approved unchanged",
};

/**
 * Insights & learning: what the system has changed about itself, and whether it is working.
 *
 * The ordering is the argument. Adjustments come first with their justification and an off switch,
 * because an operator's first question about a system that tunes itself is "what is it doing and how do
 * I stop it". The quality trend comes last, where it can be read as evidence rather than a promise.
 */
export function LearningPanel() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);

  const learning = useQuery({
    queryKey: queryKeys.learning,
    queryFn: ({ signal }) => api.getLearning(signal),
  });
  const working = useQuery({
    queryKey: queryKeys.whatsWorking,
    queryFn: ({ signal }) => api.getWhatsWorking(signal),
  });

  const toggle = (adjustment: ScoringAdjustment) =>
    api
      .setAdjustmentEnabled(adjustment.id, !adjustment.enabled)
      .then(() => {
        setNotice(
          adjustment.enabled
            ? `Switched off: ${adjustment.label}. The next planning run ignores it.`
            : `Switched back on: ${adjustment.label}.`,
        );
        void queryClient.invalidateQueries({ queryKey: ["optimization"] });
      })
      .catch((error: Error) => setNotice(error.message));

  if (learning.error) return <QueryError error={learning.error} what="the learning view" />;
  if (learning.isPending) return <Skeleton className="h-96 w-full" />;

  const feedback = learning.data.feedback as unknown as FeedbackSummary;
  const guidance = learning.data.prompt_guidance as unknown as PromptGuidanceLine[];
  const trend = learning.data.approval_trend as unknown as ApprovalTrendPoint[];
  const adjustments = learning.data.adjustments;

  return (
    <div className="grid gap-6">
      {notice ? <Alert tone="info">{notice}</Alert> : null}

      <Card>
        <CardHeader>
          <CardTitle>What the system is favouring</CardTitle>
          <CardDescription>
            Derived from measured engagement, capped at ±15%, and off-switchable. These nudge
            product and format choices only — they cannot touch compliance, the product cooldown, or
            the fact that a human approves every post.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {adjustments.length > 0 ? (
            <div className="grid gap-3">
              {adjustments.map((adjustment) => (
                <div
                  key={adjustment.id}
                  className="flex flex-wrap items-start justify-between gap-3 rounded-md border border-slate-200 p-3 dark:border-slate-800"
                >
                  <div className="max-w-2xl">
                    <p className="flex flex-wrap items-center gap-2 font-medium text-slate-900 dark:text-slate-100">
                      {adjustment.label}
                      <Badge
                        tone={
                          !adjustment.enabled
                            ? "neutral"
                            : adjustment.factor === "1.000"
                              ? "neutral"
                              : adjustment.percent.startsWith("+")
                                ? "success"
                                : "warning"
                        }
                      >
                        {adjustment.percent}
                      </Badge>
                      <span className="text-xs font-normal uppercase tracking-wide text-slate-400">
                        {adjustment.dimension.replace("_", " ")}
                      </span>
                      {adjustment.overridden ? <Badge tone="info">overridden</Badge> : null}
                      {!adjustment.enabled ? <Badge tone="neutral">off</Badge> : null}
                    </p>
                    <p className="mt-1 text-sm text-slate-600 dark:text-slate-400">
                      {adjustment.reason}
                    </p>
                  </div>
                  <Button
                    size="sm"
                    variant={adjustment.enabled ? "secondary" : "primary"}
                    onClick={() => void toggle(adjustment)}
                  >
                    {adjustment.enabled ? "Switch off" : "Switch on"}
                  </Button>
                </div>
              ))}
            </div>
          ) : (
            <EmptyState
              title="No adjustments yet"
              hint="Nothing has enough measured posts behind it. Planning runs on the configured weights alone until it does."
            />
          )}
          <p className="mt-3 text-xs text-slate-500">{learning.data.bounds_note}</p>
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>What is performing</CardTitle>
          <CardDescription>
            The most recent 90-day window. Rows below the sample floor are shown but not treated as
            a trend.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {working.error ? <QueryError error={working.error} what="performance" /> : null}
          {working.isPending ? (
            <Skeleton className="h-40 w-full" />
          ) : working.data && working.data.rollups.length > 0 ? (
            <>
              {working.data.headlines.length > 0 ? (
                <ul className="mb-4 space-y-1.5 text-sm text-slate-700 dark:text-slate-300">
                  {working.data.headlines.map((line) => (
                    <li key={line}>· {line}</li>
                  ))}
                </ul>
              ) : (
                <Alert tone="info" title="Not enough measured posts to call anything yet">
                  The table below is real, but no comparison in it is strong enough to act on.
                </Alert>
              )}

              <TableWrap>
                <Table>
                  <Thead>
                    <tr>
                      <Th>Dimension</Th>
                      <Th>Value</Th>
                      <Th className="text-right">Engagement</Th>
                      <Th className="text-right">Avg reach</Th>
                      <Th className="text-right">Posts</Th>
                    </tr>
                  </Thead>
                  <Tbody>
                    {working.data.rollups.map((rollup) => (
                      <tr key={`${rollup.dimension}-${rollup.value}`}>
                        <Td className="text-slate-500">{rollup.dimension.replace("_", " ")}</Td>
                        <Td>{rollup.label}</Td>
                        <Td className="text-right tabular-nums">
                          {rollup.avg_engagement_rate ? `${rollup.avg_engagement_rate}%` : "—"}
                        </Td>
                        <Td className="text-right tabular-nums">
                          {rollup.avg_reach?.toLocaleString() ?? "—"}
                        </Td>
                        <Td className="text-right tabular-nums">
                          {rollup.sample_size}
                          {rollup.reliable ? null : (
                            <span className="ml-1 text-xs text-slate-400">too few</span>
                          )}
                        </Td>
                      </tr>
                    ))}
                  </Tbody>
                </Table>
              </TableWrap>
            </>
          ) : (
            <EmptyState
              title="Nothing measured yet"
              hint="Rollups fill in once posts have gone live and the platforms have reported back."
            />
          )}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>
            Learned generation guidance
            {learning.data.prompt_version ? (
              <Badge className="ml-2">{learning.data.prompt_version}</Badge>
            ) : null}
          </CardTitle>
          <CardDescription>
            Added to the writing prompt from what reviewers keep changing. Every line names the
            count behind it, and the version is stored on each draft it produced.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {guidance.length > 0 ? (
            <ul className="space-y-2 text-sm text-slate-700 dark:text-slate-300">
              {guidance.map((line) => (
                <li key={line.line} className="rounded-md bg-slate-50 p-3 dark:bg-slate-900">
                  {line.line}
                  <span className="mt-1 block text-xs text-slate-500">
                    From {line.count} × {SIGNAL_LABELS[line.signal] ?? line.signal}
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState
              title="Nothing learned yet"
              hint="A reviewer habit becomes guidance once it has happened three times — one correction is one bad day, not a pattern."
            />
          )}
          {feedback.notes.map((note) => (
            <Alert key={note} tone="info" className="mt-3">
              {note}
            </Alert>
          ))}
        </CardContent>
      </Card>

      <Card>
        <CardHeader>
          <CardTitle>Approved without edits</CardTitle>
          <CardDescription>
            The quality metric: how often a draft was good enough to approve untouched. If the
            learning works, this climbs.
          </CardDescription>
        </CardHeader>
        <CardContent>
          <div className="flex flex-wrap items-baseline gap-6">
            <div>
              <p className="text-3xl font-semibold tabular-nums text-slate-900 dark:text-slate-100">
                {feedback.approval_without_edits_rate
                  ? `${feedback.approval_without_edits_rate}%`
                  : "—"}
              </p>
              <p className="text-xs text-slate-500">
                {feedback.drafts_reviewed > 0
                  ? `${feedback.drafts_approved_clean} of ${feedback.drafts_reviewed} drafts reviewed`
                  : "Nothing reviewed yet"}
              </p>
            </div>
            {feedback.caption_length_target ? (
              <div>
                <p className="text-sm font-medium text-slate-900 dark:text-slate-100">
                  ~{feedback.caption_length_target} characters
                </p>
                <p className="text-xs text-slate-500">where reviewers land when they shorten one</p>
              </div>
            ) : null}
          </div>

          {trend.length > 0 ? (
            <TableWrap className="mt-4">
              <Table>
                <Thead>
                  <tr>
                    <Th>Week of</Th>
                    <Th className="text-right">Reviewed</Th>
                    <Th className="text-right">Untouched</Th>
                    <Th className="text-right">Rate</Th>
                  </tr>
                </Thead>
                <Tbody>
                  {trend.map((point) => (
                    <tr key={point.week_start}>
                      <Td>{point.week_start}</Td>
                      <Td className="text-right tabular-nums">{point.drafts_reviewed}</Td>
                      <Td className="text-right tabular-nums">{point.approved_without_edits}</Td>
                      <Td className="text-right tabular-nums">{point.rate}%</Td>
                    </tr>
                  ))}
                </Tbody>
              </Table>
            </TableWrap>
          ) : null}

          <details className="mt-4 text-sm">
            <summary className="cursor-pointer text-slate-500 hover:text-slate-700 dark:hover:text-slate-300">
              Reviewer actions behind all of this ({feedback.total_events})
            </summary>
            <ul className="mt-2 space-y-1 text-slate-600 dark:text-slate-400">
              {Object.entries(feedback.counts).map(([signal, count]) => (
                <li key={signal}>
                  {SIGNAL_LABELS[signal] ?? signal}: <span className="tabular-nums">{count}</span>
                </li>
              ))}
            </ul>
          </details>
        </CardContent>
      </Card>
    </div>
  );
}
