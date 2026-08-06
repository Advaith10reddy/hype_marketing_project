"use client";

import type { PublishJob, PublishJobStatus } from "@pourcast/api-client";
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

const STATUS_TONE: Record<PublishJobStatus, "success" | "warning" | "danger" | "info" | "neutral"> =
  {
    queued: "info",
    processing: "info",
    container_created: "warning",
    published: "success",
    failed: "danger",
    cancelled: "neutral",
    throttled: "warning",
  };

export function PublishingQueue() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);

  const jobs = useQuery({
    queryKey: queryKeys.publishJobs({ limit: 100 }),
    queryFn: ({ signal }) => api.listPublishJobs({ limit: 100 }, signal),
  });

  const accounts = useQuery({
    queryKey: queryKeys.platformAccounts,
    queryFn: ({ signal }) => api.listPlatformAccounts(signal),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["publish-jobs"] });
    void queryClient.invalidateQueries({ queryKey: ["platform-accounts"] });
  };

  const act = (label: string, action: () => Promise<unknown>) =>
    action()
      .then(() => {
        setNotice(label);
        invalidate();
      })
      .catch((error: Error) => setNotice(error.message));

  const anyLive = accounts.data?.some((account) => !account.dry_run) ?? false;

  return (
    <div className="grid gap-6">
      {notice ? <Alert tone="info">{notice}</Alert> : null}

      {!anyLive && accounts.data && accounts.data.length > 0 ? (
        <Alert tone="warning" title="Every account is in dry-run mode">
          Jobs run the full flow — media, caption, credentials — but stop before the post goes live.
          Turn dry run off per account below once you have verified the formats render correctly.
        </Alert>
      ) : null}

      <Card>
        <CardHeader>
          <CardTitle>Connected accounts</CardTitle>
          <CardDescription>
            Token health, the go-live switch, and TikTok&apos;s direct-post capability.
          </CardDescription>
        </CardHeader>
        <CardContent>
          {accounts.error ? <QueryError error={accounts.error} what="platform accounts" /> : null}
          {accounts.isPending ? (
            <Skeleton className="h-24 w-full" />
          ) : accounts.data && accounts.data.length > 0 ? (
            <div className="grid gap-3">
              {accounts.data.map((account) => (
                <div
                  key={account.id}
                  className="flex flex-wrap items-center justify-between gap-3 rounded-md border border-slate-200 p-3 dark:border-slate-800"
                >
                  <div>
                    <p className="font-medium capitalize">
                      {account.platform} {account.handle ? `· ${account.handle}` : ""}
                    </p>
                    <div className="mt-1 flex flex-wrap gap-1.5">
                      <Badge tone={account.status === "connected" ? "success" : "danger"}>
                        {account.status}
                      </Badge>
                      {account.dry_run ? (
                        <Badge tone="warning">dry run</Badge>
                      ) : (
                        <Badge tone="success">live</Badge>
                      )}
                      {account.platform === "tiktok" ? (
                        <Badge tone={account.can_direct_post ? "success" : "neutral"}>
                          {account.can_direct_post ? "direct post" : "inbox only"}
                        </Badge>
                      ) : null}
                    </div>
                    {account.status_detail ? (
                      <p className="mt-1 text-xs text-red-700 dark:text-red-400">
                        {account.status_detail}
                      </p>
                    ) : null}
                  </div>
                  <Button
                    size="sm"
                    variant={account.dry_run ? "primary" : "secondary"}
                    onClick={() =>
                      act(
                        account.dry_run ? "Account is now live." : "Account is back in dry run.",
                        () => api.updatePlatformAccount(account.id, { dry_run: !account.dry_run }),
                      )
                    }
                  >
                    {account.dry_run ? "Go live" : "Back to dry run"}
                  </Button>
                </div>
              ))}
            </div>
          ) : (
            <EmptyState
              title="No accounts connected"
              hint="Connect the client's Instagram, Facebook Page, and TikTok accounts to publish."
            />
          )}
        </CardContent>
      </Card>

      <div>
        <h2 className="mb-3 text-sm font-semibold text-slate-900 dark:text-slate-100">
          Publishing queue
        </h2>
        {jobs.error ? <QueryError error={jobs.error} what="the publishing queue" /> : null}
        {jobs.isPending ? (
          <Skeleton className="h-64 w-full" />
        ) : jobs.data && jobs.data.items.length > 0 ? (
          <TableWrap>
            <Table>
              <Thead>
                <tr>
                  <Th>Scheduled</Th>
                  <Th>Platform</Th>
                  <Th>Status</Th>
                  <Th>Mode</Th>
                  <Th className="text-right">Attempts</Th>
                  <Th>Result</Th>
                  <Th />
                </tr>
              </Thead>
              <Tbody>
                {jobs.data.items.map((job) => (
                  <JobRow key={job.id} job={job} onAct={act} api={api} />
                ))}
              </Tbody>
            </Table>
          </TableWrap>
        ) : (
          <TableWrap>
            <EmptyState
              title="Nothing queued"
              hint="Approve a draft and publish it to see jobs here."
            />
          </TableWrap>
        )}
      </div>
    </div>
  );
}

function JobRow({
  job,
  onAct,
  api,
}: {
  job: PublishJob;
  onAct: (label: string, action: () => Promise<unknown>) => Promise<void>;
  api: ReturnType<typeof useApiClient>;
}) {
  const error = job.last_error as { message?: string; note?: string } | undefined;

  return (
    <tr>
      <Td className="whitespace-nowrap text-slate-500">
        {new Date(job.scheduled_for).toLocaleString()}
      </Td>
      <Td className="capitalize">{job.platform}</Td>
      <Td>
        <Badge tone={STATUS_TONE[job.status]}>{job.status.replace("_", " ")}</Badge>
        {job.dry_run ? <Badge className="ml-1">dry run</Badge> : null}
      </Td>
      <Td className="capitalize">{job.mode}</Td>
      <Td className="text-right tabular-nums">{job.attempts}</Td>
      <Td className="max-w-[20rem] text-xs">
        {job.permalink ? (
          <a
            href={job.permalink}
            target="_blank"
            rel="noreferrer"
            className="text-amber-700 underline underline-offset-2 dark:text-amber-500"
          >
            View post
          </a>
        ) : (
          <span className="text-slate-500">{error?.message ?? error?.note ?? "—"}</span>
        )}
      </Td>
      <Td>
        <div className="flex gap-1.5">
          {job.status === "failed" || job.status === "throttled" ? (
            <Button
              size="sm"
              variant="secondary"
              onClick={() => onAct("Re-queued.", () => api.retryPublishJob(job.id))}
            >
              Retry
            </Button>
          ) : null}
          {job.status === "queued" || job.status === "throttled" ? (
            <Button
              size="sm"
              variant="ghost"
              onClick={() => onAct("Cancelled.", () => api.cancelPublishJob(job.id))}
            >
              Cancel
            </Button>
          ) : null}
        </div>
      </Td>
    </tr>
  );
}
