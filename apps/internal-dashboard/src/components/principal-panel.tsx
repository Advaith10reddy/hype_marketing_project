"use client";

import { ApiError, DEV_ROLES, queryKeys } from "@pourcast/api-client";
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
            Your sign-in worked, but no PourCast account is linked to it yet. An administrator needs
            to add your email with an operator role.
          </p>
        ) : null}
        {apiError?.requestId ? (
          <p className="mt-2 font-mono text-xs">request id: {apiError.requestId}</p>
        ) : null}
      </Alert>
    );
  }

  return (
    <RoleGate principal={data} allowed={DEV_ROLES}>
      <div className="grid gap-6">
        <PrincipalCard principal={data} />
        <Card>
          <CardHeader>
            <CardTitle>What lands here next</CardTitle>
          </CardHeader>
          <CardContent>
            <ul className="list-disc space-y-1 pl-5 text-sm text-slate-600 dark:text-slate-400">
              <li>Phase 3 — approval queue with per-platform previews and the compliance gate</li>
              <li>Phase 3 — prompt-a-campaign</li>
              <li>Phase 4 — schedule and publish controls</li>
              <li>Phase 4 — audit log and calendar</li>
            </ul>
            <p className="mt-4 text-sm text-slate-500 dark:text-slate-400">
              No content publishes without a human approving it here. That gate is permanent.
            </p>
          </CardContent>
        </Card>
      </div>
    </RoleGate>
  );
}
