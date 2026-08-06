"use client";

import { ApiError } from "@pourcast/api-client";
import { Alert } from "@pourcast/ui";

/** One consistent way to show a failed request, including the request id worth quoting in a bug report. */
export function QueryError({ error, what }: { error: unknown; what: string }) {
  const apiError = error instanceof ApiError ? error : undefined;

  return (
    <Alert tone="error" title={`Could not load ${what}`}>
      <p>{apiError?.message ?? "The backend could not be reached. Is it running on :8080?"}</p>
      {apiError?.code === "user_not_provisioned" ? (
        <p className="mt-2">Your sign-in worked, but no PourCast account is linked to it yet.</p>
      ) : null}
      {apiError?.requestId ? (
        <p className="mt-2 font-mono text-xs">request id: {apiError.requestId}</p>
      ) : null}
    </Alert>
  );
}
