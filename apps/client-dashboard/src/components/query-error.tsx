"use client";

import { ApiError } from "@pourcast/api-client";
import { Alert } from "@pourcast/ui";

export function QueryError({ error, what }: { error: unknown; what: string }) {
  const apiError = error instanceof ApiError ? error : undefined;

  return (
    <Alert tone="error" title={`Could not load ${what}`}>
      <p>{apiError?.message ?? "We could not reach the server."}</p>
      {apiError?.code === "user_not_provisioned" ? (
        <p className="mt-2">
          Your sign-in worked, but this account has not been added yet. Ask your PourCast contact.
        </p>
      ) : null}
      {apiError?.requestId ? (
        <p className="mt-2 font-mono text-xs">request id: {apiError.requestId}</p>
      ) : null}
    </Alert>
  );
}
