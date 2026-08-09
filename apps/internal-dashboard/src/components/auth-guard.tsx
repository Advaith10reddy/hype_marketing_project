"use client";

import { ApiError, queryKeys } from "@pourcast/api-client";
import { Alert, Button } from "@pourcast/ui";
import { useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { useApiClient, signOut } from "@/lib/api";
import { ALLOWED_ROLES, getAccessToken, redirectToSignIn } from "@/lib/auth";

/**
 * Route protection, replacing what auth-provider middleware used to do.
 *
 * Order matters: no token means we never call the API at all, and a token means `/me` decides. That
 * second step is not optional — a token in storage proves only that someone signed in once, not that
 * the account still exists, is still active, or still has an operator role.
 *
 * This is the *second* line of defence. The first is that the backend authorises every request by
 * role and organization; this exists so an unauthorised person sees an explanation instead of a
 * screen full of failed queries.
 */
export function AuthGuard({ children }: { children: React.ReactNode }) {
  const api = useApiClient();
  // Read once on mount rather than during render: server and client must agree on the first paint,
  // and sessionStorage does not exist during SSR.
  const [token, setToken] = useState<string | null | undefined>(undefined);

  useEffect(() => {
    const current = getAccessToken();
    setToken(current);
    if (!current) redirectToSignIn();
  }, []);

  const {
    data: principal,
    error,
    isPending,
  } = useQuery({
    queryKey: queryKeys.me,
    queryFn: ({ signal }) => api.getMe(signal),
    enabled: Boolean(token),
  });

  useEffect(() => {
    // 401 is already handled by the client's onUnauthorized hook. A 403 means the token is valid but
    // the account is not welcome (deactivated, or never provisioned) — that is terminal, so end the
    // session rather than leaving a token that will fail every request.
    if (error instanceof ApiError && error.status === 403) {
      void signOut();
    }
  }, [error]);

  if (token === undefined || (token && isPending)) {
    return <FullPageMessage>Checking your session…</FullPageMessage>;
  }

  if (!token) {
    return <FullPageMessage>Redirecting to sign in…</FullPageMessage>;
  }

  if (error) {
    const apiError = error instanceof ApiError ? error : undefined;
    return (
      <FullPage>
        <Alert tone="error" title="Could not confirm your session">
          <p>{apiError?.message ?? "The backend could not be reached."}</p>
          {apiError?.code === "user_not_provisioned" ? (
            <p className="mt-2">
              Your sign-in worked, but no PourCast account is linked to it. An administrator needs
              to add your email with an operator role.
            </p>
          ) : null}
          {apiError?.requestId ? (
            <p className="mt-2 font-mono text-xs">request id: {apiError.requestId}</p>
          ) : null}
          <div className="mt-4">
            <Button
              onClick={() => {
                void signOut().then(redirectToSignIn);
              }}
            >
              Back to sign in
            </Button>
          </div>
        </Alert>
      </FullPage>
    );
  }

  // Not reachable in practice — the branches above cover every state in which the query has no data —
  // but proving it to the compiler is better than asserting it, because the alternative is a
  // non-null assertion that would silently become a crash if the states above ever change.
  if (!principal) {
    return <FullPageMessage>Checking your session…</FullPageMessage>;
  }

  if (!ALLOWED_ROLES.includes(principal.role)) {
    return (
      <FullPage>
        <Alert tone="warning" title="This account cannot use the operator console">
          <p>
            You are signed in as <span className="font-mono">{principal.email}</span> with the role{" "}
            <span className="font-mono">{principal.role}</span>. The operator console is limited to
            internal roles; client accounts use the results dashboard.
          </p>
          <div className="mt-4">
            <Button
              onClick={() => {
                void signOut().then(redirectToSignIn);
              }}
            >
              Sign out
            </Button>
          </div>
        </Alert>
      </FullPage>
    );
  }

  return <>{children}</>;
}

function FullPage({ children }: { children: React.ReactNode }) {
  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <div className="w-full max-w-md">{children}</div>
    </main>
  );
}

function FullPageMessage({ children }: { children: React.ReactNode }) {
  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <p className="text-sm text-slate-500 dark:text-slate-400">{children}</p>
    </main>
  );
}
