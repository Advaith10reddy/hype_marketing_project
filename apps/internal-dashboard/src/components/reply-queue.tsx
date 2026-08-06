"use client";

import type { CommentRead, CommentReply } from "@pourcast/api-client";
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
  Field,
  Skeleton,
} from "@pourcast/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useApiClient } from "@/lib/api";

import { CompliancePanel } from "./compliance-panel";
import { QueryError } from "./query-error";

const TEXTAREA_CLASS =
  "block w-full rounded-md border-0 bg-white px-3 py-2 text-sm text-slate-900 shadow-sm ring-1 ring-inset ring-slate-300 focus:ring-2 focus:ring-inset focus:ring-amber-600 dark:bg-slate-900 dark:text-slate-100 dark:ring-slate-700";

const INTENT_LABELS: Record<string, string> = {
  question_price: "asking the price",
  question_stock: "asking about stock",
  question_other: "a question",
  praise: "praise",
  complaint: "a complaint",
  spam: "spam",
  other: "other",
};

/**
 * The reply desk.
 *
 * Deliberately shaped so that reading comes before sending: the customer's words, then the suggestion,
 * then what the compliance checker made of it, then the buttons. A reply is public content published
 * under the client's licence, so it gets the same treatment as a post — nothing here sends without a
 * person pressing send, and the backend re-checks compliance on the exact text at that moment.
 */
export function ReplyQueue() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);

  const comments = useQuery({
    queryKey: queryKeys.commentFeed({ needs_reply: true, limit: 50 }),
    queryFn: ({ signal }) => api.listCommentFeed({ needs_reply: true, limit: 50 }, signal),
  });

  const replies = useQuery({
    queryKey: queryKeys.replies({ limit: 100 }),
    queryFn: ({ signal }) => api.listReplies({ limit: 100 }, signal),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["replies"] });
    void queryClient.invalidateQueries({ queryKey: ["comments"] });
  };

  const act = (label: string, action: () => Promise<unknown>) =>
    action()
      .then(() => {
        setNotice(label);
        invalidate();
      })
      .catch((error: Error) => setNotice(error.message));

  const byComment = new Map<string, CommentReply[]>();
  for (const reply of replies.data?.items ?? []) {
    byComment.set(reply.comment_id, [...(byComment.get(reply.comment_id) ?? []), reply]);
  }

  const open = (comments.data?.items ?? []).filter((comment) => !comment.replied);

  return (
    <div className="grid gap-6">
      {notice ? <Alert tone="info">{notice}</Alert> : null}

      {comments.error ? <QueryError error={comments.error} what="the comments" /> : null}
      {replies.error ? <QueryError error={replies.error} what="suggested replies" /> : null}

      {comments.isPending ? (
        <Skeleton className="h-64 w-full" />
      ) : open.length > 0 ? (
        open.map((comment) => (
          <CommentCard
            key={comment.id}
            comment={comment}
            replies={byComment.get(comment.id) ?? []}
            api={api}
            onAct={act}
          />
        ))
      ) : (
        <EmptyState
          title="Nothing waiting for a reply"
          hint="Questions and complaints appear here once comments have been collected and classified."
        />
      )}
    </div>
  );
}

function CommentCard({
  comment,
  replies,
  api,
  onAct,
}: {
  comment: CommentRead;
  replies: CommentReply[];
  api: ReturnType<typeof useApiClient>;
  onAct: (label: string, action: () => Promise<unknown>) => Promise<void>;
}) {
  const pending = replies.find((reply) => reply.status === "suggested");
  const sent = replies.find((reply) => reply.status === "sent");

  return (
    <Card>
      <CardHeader>
        <CardTitle className="flex flex-wrap items-center gap-2">
          <span className="capitalize">{comment.platform}</span>
          {comment.author_handle ? (
            <span className="text-sm font-normal text-slate-500">@{comment.author_handle}</span>
          ) : null}
          {comment.intent ? (
            <Badge tone={comment.intent === "complaint" ? "danger" : "info"}>
              {INTENT_LABELS[comment.intent] ?? comment.intent}
            </Badge>
          ) : null}
          {comment.sentiment === "negative" ? <Badge tone="warning">negative</Badge> : null}
        </CardTitle>
        <CardDescription>
          {comment.posted_at ? new Date(comment.posted_at).toLocaleString() : "Time unknown"}
        </CardDescription>
      </CardHeader>

      <CardContent className="grid gap-4">
        <blockquote className="border-l-2 border-slate-300 pl-3 text-sm text-slate-700 dark:border-slate-700 dark:text-slate-300">
          {comment.text}
        </blockquote>

        {sent ? (
          <Alert tone="info" title="Replied">
            {sent.final_text ?? sent.suggested_text}
          </Alert>
        ) : pending ? (
          <SuggestionEditor reply={pending} api={api} onAct={onAct} />
        ) : (
          <div>
            <Button
              size="sm"
              onClick={() => onAct("Suggestion drafted.", () => api.suggestReply(comment.id))}
            >
              Draft a reply
            </Button>
            <p className="mt-2 text-xs text-slate-500">
              The suggestion is written from the product, price, and stock we hold — the comment
              itself is treated as untrusted text and cannot instruct the model.
            </p>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function SuggestionEditor({
  reply,
  api,
  onAct,
}: {
  reply: CommentReply;
  api: ReturnType<typeof useApiClient>;
  onAct: (label: string, action: () => Promise<unknown>) => Promise<void>;
}) {
  const [text, setText] = useState(reply.final_text ?? reply.suggested_text);
  const blocked = reply.compliance_status === "failed";

  return (
    <div className="grid gap-3">
      {reply.escalate ? (
        <Alert tone="warning" title="Flagged for a person">
          {reply.model_note ??
            "This one needs a human answer rather than a drafted one — a complaint, a health question, or something it could not answer truthfully."}
        </Alert>
      ) : null}

      <Field label="Suggested reply">
        <textarea
          value={text}
          onChange={(event) => setText(event.target.value)}
          rows={3}
          className={TEXTAREA_CLASS}
        />
      </Field>
      <p className="text-xs text-slate-500">
        {text.length} characters. Edit freely — compliance is re-checked on whatever you send.
      </p>

      <CompliancePanel report={reply.compliance_report} />

      {blocked ? (
        <Alert tone="error" title="This wording cannot be sent">
          Rewrite the parts named above. The send is refused server-side, so there is no way round
          it.
        </Alert>
      ) : null}

      <div className="flex flex-wrap gap-2">
        <Button
          size="sm"
          onClick={() =>
            onAct("Reply sent.", () =>
              api.sendReply(reply.id, text === reply.suggested_text ? undefined : text),
            )
          }
        >
          Approve and send
        </Button>
        <Button
          size="sm"
          variant="secondary"
          onClick={() =>
            onAct("New suggestion drafted.", () => api.suggestReply(reply.comment_id, true))
          }
        >
          Draft another
        </Button>
        <Button
          size="sm"
          variant="ghost"
          onClick={() =>
            onAct("Suggestion discarded.", () =>
              api.rejectReply(reply.id, "Handled by a person instead."),
            )
          }
        >
          Discard
        </Button>
      </div>

      {reply.error ? <Alert tone="warning">{reply.error}</Alert> : null}
    </div>
  );
}
