"use client";

import { queryKeys } from "@pourcast/api-client";
import { Button } from "@pourcast/ui";
import { useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { signOut, useApiClient } from "@/lib/api";
import { getStoredUser, SIGN_IN_PATH } from "@/lib/auth";

export function SignOutAction() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [busy, setBusy] = useState(false);

  // AuthGuard has already fetched this, so it is a cache read rather than a second request. The
  // stored user is the placeholder for the moment before that resolves.
  const { data } = useQuery({
    queryKey: queryKeys.me,
    queryFn: ({ signal }) => api.getMe(signal),
  });
  const label = data?.email ?? getStoredUser()?.email;

  async function onSignOut() {
    setBusy(true);
    await signOut();
    // Drop every cached response before leaving: the next person to sign in on this browser must not
    // see a frame of the previous account's data.
    queryClient.clear();
    window.location.replace(SIGN_IN_PATH);
  }

  return (
    <div className="flex items-center gap-3">
      {label ? (
        <span className="hidden text-xs text-slate-500 sm:inline dark:text-slate-400">{label}</span>
      ) : null}
      <Button variant="secondary" size="sm" onClick={onSignOut} disabled={busy}>
        {busy ? "Signing out…" : "Sign out"}
      </Button>
    </div>
  );
}
