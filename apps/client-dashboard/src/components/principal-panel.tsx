"use client";

import { ApiError, CLIENT_ROLES, queryKeys } from "@pourcast/api-client";
import {
  Alert,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  PrincipalCard,
  RoleGate,
} from "@pourcast/ui";
import { useQuery } from "@tanstack/react-query";

import { useApiClient } from "@/lib/api";

export function PrincipalPanel() {
  const api = useApiClient();
  const { data, error, isPending } = useQuery({
    queryKey: queryKeys.me,
    queryFn: ({ signal }) => api.getMe(signal),
  });

  if (isPending) {
    return <div className="h-40 animate-pulse rounded-lg border border-slate-200 bg-white" />;
  }

  if (error) {
    const apiError = error instanceof ApiError ? error : undefined;
    return (
      <Alert tone="error" title="Could not load your profile">
        <p>{apiError?.message ?? "The backend could not be reached."}</p>
        {apiError?.code === "user_not_provisioned" ? (
          <p className="mt-2">
            Your sign-in worked, but this account has not been added to PourCast yet. Ask your
            PourCast contact to add it.
          </p>
        ) : null}
        {apiError?.requestId ? (
          <p className="mt-2 font-mono text-xs">request id: {apiError.requestId}</p>
        ) : null}
      </Alert>
    );
  }

  return (
    <RoleGate principal={data} allowed={CLIENT_ROLES}>
      <div className="grid gap-6">
        <PrincipalCard principal={data} />
        <Card>
          <CardHeader>
            <CardTitle>What lands here next</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-400">
              <li>
                Phase 5 — content calendar: what posted, what is scheduled, how each performed
              </li>
              <li>Phase 5 — reach, engagement, follower growth, best-performing themes</li>
              <li>Phase 5 — promo-code redemptions and link clicks</li>
              <li>Phase 5 — what people are saying in the comments, and what needs a reply</li>
            </ul>
            <p className="mt-4 text-sm text-slate-500 dark:text-slate-400">
              Sales impact is reported as correlation against a baseline, clearly labelled — never
              as a causal conversion claim.
            </p>
          </CardContent>
        </Card>
      </div>
    </RoleGate>
  );
}
