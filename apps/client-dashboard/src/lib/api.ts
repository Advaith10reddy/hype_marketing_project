"use client";

import { createApiClient, type ApiClient } from "@pourcast/api-client";
import { useMemo } from "react";

import {
  API_BASE_URL,
  clearAccessToken,
  getAccessToken,
  redirectToSignIn,
  setAccessToken,
  setStoredUser,
} from "./auth";

/**
 * The app's single API client. Every backend call goes through this — no hand-written fetches
 * (CONVENTIONS.md § Frontend).
 *
 * The 401 handler lives here rather than at each call site: an expired token can surface from any of
 * the dozens of queries in this app, and the one place that forgot to handle it is the one that
 * strands a user on a page that will never load.
 */
export function useApiClient(): ApiClient {
  return useMemo(
    () =>
      createApiClient({
        baseUrl: API_BASE_URL,
        getToken: getAccessToken,
        onUnauthorized: () => {
          clearAccessToken();
          redirectToSignIn();
        },
      }),
    [],
  );
}

/** A client for the sign-in page, which has no session yet and must not redirect on a 401. */
export function createAnonymousApiClient(): ApiClient {
  return createApiClient({ baseUrl: API_BASE_URL });
}

/** Sign in and persist the session. Returns the authenticated user for the caller to route on. */
export async function signIn(email: string, password: string) {
  const result = await createAnonymousApiClient().login(email, password);
  setAccessToken(result.access_token);
  setStoredUser(result.user);
  return result.user;
}

/**
 * Sign out. The token is cleared first and unconditionally: the local session must end even if the
 * backend call fails, and since tokens are stateless that call is a courtesy rather than the
 * mechanism.
 */
export async function signOut(): Promise<void> {
  clearAccessToken();
  try {
    await createAnonymousApiClient().logout();
  } catch {
    // Offline, or the API is down. The session is already gone locally, which is what matters.
  }
}
