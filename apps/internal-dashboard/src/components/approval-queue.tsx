"use client";

import type { ComplianceReport, PostDraft } from "@pourcast/api-client";
import { queryKeys } from "@pourcast/api-client";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Field,
  Input,
  Skeleton,
} from "@pourcast/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useApiClient } from "@/lib/api";

import { CompliancePanel } from "./compliance-panel";
import { PlatformPreview } from "./platform-preview";
import { QueryError } from "./query-error";

const REVIEW_STATUSES = ["draft", "pending_dev_review", "pending_client_review"];

export function ApprovalQueue() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const [targetDate, setTargetDate] = useState(() => new Date().toISOString().slice(0, 10));

  const drafts = useQuery({
    queryKey: queryKeys.drafts({ queue: true }),
    queryFn: async ({ signal }) => {
      // The queue spans several statuses, so fetch each and merge.
      const pages = await Promise.all(
        REVIEW_STATUSES.map((status) => api.listDrafts({ status, limit: 50 }, signal)),
      );
      return pages.flatMap((page) => page.items);
    },
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["post-drafts"] });
    void queryClient.invalidateQueries({ queryKey: ["audit-log"] });
  };

  const generate = useMutation({
    mutationFn: () => api.generateDraft({ target_date: targetDate }),
    onSuccess: (draft) => {
      setNotice(`Generated a draft for ${draft.target_date}.`);
      invalidate();
    },
    onError: (error: Error) => setNotice(error.message),
  });

  return (
    <div className="grid gap-6">
      {notice ? <Alert tone="info">{notice}</Alert> : null}

      <Card>
        <CardHeader>
          <CardTitle>Generate a draft</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-3">
          <Field label="Target date" className="w-48">
            <Input
              type="date"
              value={targetDate}
              onChange={(event) => setTargetDate(event.target.value)}
            />
          </Field>
          <Button onClick={() => generate.mutate()} disabled={generate.isPending}>
            {generate.isPending ? "Generating…" : "Run the engine"}
          </Button>
          <p className="text-xs text-slate-500">
            Scores the catalogue, writes the copy, and attaches cleared media. Nothing publishes.
          </p>
        </CardContent>
      </Card>

      {drafts.error ? <QueryError error={drafts.error} what="the approval queue" /> : null}

      {drafts.isPending ? (
        <Skeleton className="h-72 w-full" />
      ) : drafts.data && drafts.data.length > 0 ? (
        <div className="grid gap-6">
          {drafts.data.map((draft) => (
            <DraftCard key={draft.id} draft={draft} onChanged={invalidate} onNotice={setNotice} />
          ))}
        </div>
      ) : (
        <Card>
          <EmptyState
            title="Nothing waiting for review"
            hint="Generate a draft above, or wait for the daily run."
          />
        </Card>
      )}
    </div>
  );
}

function DraftCard({
  draft,
  onChanged,
  onNotice,
}: {
  draft: PostDraft;
  onChanged: () => void;
  onNotice: (message: string) => void;
}) {
  const api = useApiClient();
  const [caption, setCaption] = useState(draft.caption);
  const [feedback, setFeedback] = useState("");
  const [editing, setEditing] = useState(false);

  const assets = useQuery({
    queryKey: queryKeys.assets({ limit: 200 }),
    queryFn: ({ signal }) => api.listAssets({ limit: 200 }, signal),
  });

  const firstAssetId = (draft.asset_ids as string[])[0];
  const imageUrl = assets.data?.items.find((asset) => asset.id === firstAssetId)?.storage_url;

  const report = draft.compliance_report as unknown as ComplianceReport | undefined;
  const blocking = report?.blocking_failures ?? [];
  const canApprove =
    draft.compliance_status === "passed" && !draft.needs_manual_asset && blocking.length === 0;

  const run = (label: string, action: () => Promise<unknown>) =>
    action()
      .then(() => {
        onNotice(label);
        onChanged();
      })
      .catch((error: Error) => onNotice(error.message));

  const check = useMutation({
    mutationFn: () => api.checkCompliance(draft.id),
    onSuccess: () => {
      onNotice("Compliance re-checked.");
      onChanged();
    },
  });

  return (
    <Card>
      <CardHeader className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>
            {draft.target_date} · {String(draft.post_type).replace("_", " ")}
          </CardTitle>
          <div className="mt-2 flex flex-wrap gap-1.5">
            <Badge tone={draft.compliance_status === "passed" ? "success" : "danger"}>
              {draft.compliance_status}
            </Badge>
            <Badge>{draft.status.replace(/_/g, " ")}</Badge>
            {draft.engagement_type !== "none" ? (
              <Badge tone="info">{draft.engagement_type.replace("_", " ")}</Badge>
            ) : null}
            {draft.needs_manual_asset ? <Badge tone="warning">needs image</Badge> : null}
            <Badge tone="neutral">{draft.origin}</Badge>
          </div>
        </div>
      </CardHeader>

      <CardContent className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="space-y-4">
          <PlatformPreview draft={draft} imageUrl={imageUrl} />

          {typeof draft.generation_meta?.decision_rationale === "string" ? (
            <p className="rounded-md bg-slate-50 p-3 text-xs text-slate-600 dark:bg-slate-950/40 dark:text-slate-400">
              <span className="font-semibold">Why this bottle: </span>
              {String(draft.generation_meta.decision_rationale)}
            </p>
          ) : null}

          {editing ? (
            <div className="space-y-2">
              <Field label="Caption">
                <textarea
                  value={caption}
                  onChange={(event) => setCaption(event.target.value)}
                  rows={8}
                  className="block w-full rounded-md border-0 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm ring-1 ring-inset ring-slate-300 focus:ring-2 focus:ring-inset focus:ring-amber-600 dark:bg-slate-900 dark:text-slate-100 dark:ring-slate-700"
                />
              </Field>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  onClick={() =>
                    run("Saved. Compliance re-checked.", () =>
                      api.editDraft(draft.id, { caption }),
                    ).then(() => setEditing(false))
                  }
                >
                  Save
                </Button>
                <Button size="sm" variant="secondary" onClick={() => setEditing(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <Button size="sm" variant="secondary" onClick={() => setEditing(true)}>
              Edit caption
            </Button>
          )}
        </div>

        <div className="space-y-4">
          <CompliancePanel report={draft.compliance_report} />

          <div className="space-y-2">
            <Field label="Feedback for a rewrite">
              <Input
                value={feedback}
                onChange={(event) => setFeedback(event.target.value)}
                placeholder="Too formal — make it about the pairing"
              />
            </Field>
            <Button
              size="sm"
              variant="secondary"
              disabled={!feedback.trim()}
              onClick={() =>
                run("Rewritten and re-checked.", () =>
                  api.regenerateDraft(draft.id, feedback),
                ).then(() => setFeedback(""))
              }
            >
              Regenerate with feedback
            </Button>
          </div>

          <div className="flex flex-wrap gap-2 border-t border-slate-100 pt-4 dark:border-slate-800">
            <Button size="sm" variant="secondary" onClick={() => check.mutate()}>
              Re-check
            </Button>
            {draft.status === "draft" ? (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => run("Sent to review.", () => api.submitDraft(draft.id))}
              >
                Send to review
              </Button>
            ) : null}
            <Button
              size="sm"
              disabled={!canApprove}
              title={canApprove ? undefined : "Blocked by the compliance gate"}
              onClick={() => run("Approved.", () => api.approveDraft(draft.id))}
            >
              Approve
            </Button>
            <Button
              size="sm"
              variant="danger"
              onClick={() => run("Rejected.", () => api.rejectDraft(draft.id, feedback))}
            >
              Reject
            </Button>
          </div>

          {!canApprove ? (
            <p className="text-xs text-red-700 dark:text-red-400">
              {draft.needs_manual_asset
                ? "Attach a cleared asset before this can be approved."
                : "Approval is blocked until every compliance check passes. The server enforces this."}
            </p>
          ) : null}
        </div>
      </CardContent>
    </Card>
  );
}
