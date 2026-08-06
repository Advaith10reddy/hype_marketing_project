"use client";

import { queryKeys } from "@pourcast/api-client";
import {
  Alert,
  Badge,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Skeleton,
} from "@pourcast/ui";
import { useQuery } from "@tanstack/react-query";
import { useState } from "react";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const SENTIMENT_TONE = {
  positive: "success",
  neutral: "neutral",
  negative: "danger",
} as const;

export function CommentsPanel() {
  const api = useApiClient();
  const [onlyNeedsReply, setOnlyNeedsReply] = useState(true);

  const summary = useQuery({
    queryKey: queryKeys.commentSummary(30),
    queryFn: ({ signal }) => api.getCommentSummary(30, signal),
  });

  const query = { needs_reply: onlyNeedsReply || undefined, limit: 50 };
  const feed = useQuery({
    queryKey: queryKeys.commentFeed(query),
    queryFn: ({ signal }) => api.listCommentFeed(query, signal),
  });

  return (
    <div className="grid gap-6">
      {summary.error ? <QueryError error={summary.error} what="the comment summary" /> : null}

      {summary.isPending ? (
        <Skeleton className="h-24 w-full" />
      ) : summary.data ? (
        <div className="grid gap-4 sm:grid-cols-4">
          <Stat label="Comments (30d)" value={summary.data.total} />
          <Stat label="Positive" value={summary.data.by_sentiment.positive ?? 0} />
          <Stat label="Negative" value={summary.data.by_sentiment.negative ?? 0} />
          <Stat label="Need a reply" value={summary.data.needs_reply} />
        </div>
      ) : null}

      {summary.data && summary.data.unclassified > 0 ? (
        <Alert tone="info">
          {summary.data.unclassified} comments have not been analysed yet — that runs on a schedule.
        </Alert>
      ) : null}

      <Card>
        <CardHeader className="flex flex-wrap items-center justify-between gap-3">
          <CardTitle>{onlyNeedsReply ? "Waiting on a reply" : "All comments"}</CardTitle>
          <label className="flex items-center gap-2 text-sm text-slate-600 dark:text-slate-400">
            <input
              type="checkbox"
              checked={onlyNeedsReply}
              onChange={(event) => setOnlyNeedsReply(event.target.checked)}
              className="h-4 w-4 rounded border-slate-300"
            />
            Only those needing a reply
          </label>
        </CardHeader>
        <CardContent>
          {feed.error ? <QueryError error={feed.error} what="comments" /> : null}
          {feed.isPending ? (
            <Skeleton className="h-48 w-full" />
          ) : feed.data && feed.data.items.length > 0 ? (
            <ul className="divide-y divide-slate-100 dark:divide-slate-800">
              {feed.data.items.map((comment) => (
                <li key={comment.id} className="py-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="text-sm font-medium text-slate-900 dark:text-slate-100">
                      {comment.author_handle ?? "Someone"}
                    </span>
                    {comment.sentiment ? (
                      <Badge tone={SENTIMENT_TONE[comment.sentiment]}>{comment.sentiment}</Badge>
                    ) : (
                      <Badge>not analysed</Badge>
                    )}
                    {comment.intent ? (
                      <Badge tone="info">{comment.intent.replace(/_/g, " ")}</Badge>
                    ) : null}
                    {comment.needs_reply && !comment.replied ? (
                      <Badge tone="warning">needs reply</Badge>
                    ) : null}
                    <span className="ml-auto text-xs text-slate-400">
                      {comment.posted_at ? new Date(comment.posted_at).toLocaleDateString() : ""}
                    </span>
                  </div>
                  <p className="mt-1 text-sm text-slate-700 dark:text-slate-300">{comment.text}</p>
                </li>
              ))}
            </ul>
          ) : (
            <EmptyState
              title={onlyNeedsReply ? "Nothing waiting" : "No comments yet"}
              hint={
                onlyNeedsReply
                  ? "Every question and complaint has been handled."
                  : "Comments appear here once posts are live."
              }
            />
          )}
        </CardContent>
      </Card>
    </div>
  );
}

function Stat({ label, value }: { label: string; value: number }) {
  return (
    <Card>
      <CardContent className="py-5">
        <p className="text-xs font-medium uppercase tracking-wide text-slate-500">{label}</p>
        <p className="mt-1 text-2xl font-semibold tabular-nums text-slate-900 dark:text-slate-100">
          {value}
        </p>
      </CardContent>
    </Card>
  );
}
