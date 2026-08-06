"use client";

import { useAuth } from "@clerk/nextjs";
import { createApiClient, type ApiClient, type TokenProvider } from "@pourcast/api-client";
import { useCallback, useMemo } from "react";

import { API_BASE_URL, clerkEnabled, DEV_AUTH_SUBJECT, JWT_TEMPLATE } from "./auth-mode";

/** Real auth: Clerk mints a JWT from the `pourcast-api` template, whose audience the backend checks. */
function useClerkToken(): TokenProvider {
  const { getToken } = useAuth();
  return useCallback(() => getToken({ template: JWT_TEMPLATE }), [getToken]);
}

/** Local dev with no Clerk tenant. A backend outside ENV=local rejects these outright. */
function useDevToken(): TokenProvider {
  return useCallback(async () => (DEV_AUTH_SUBJECT ? `dev:${DEV_AUTH_SUBJECT}` : null), []);
}

// Picked once at module load, never per render: `clerkEnabled` comes from an env var Next inlines at
// build time, so hook order is fixed for a given build. Calling useAuth() conditionally inside the
// component would break the rules of hooks — and throws outright when no <ClerkProvider> is mounted.
const useToken = clerkEnabled ? useClerkToken : useDevToken;

/**
 * The app's single API client. Every backend call goes through this — no hand-written fetches
 * (CONVENTIONS.md § Frontend).
 */
export function useApiClient(): ApiClient {
  const getToken = useToken();

  return useMemo(() => createApiClient({ baseUrl: API_BASE_URL, getToken }), [getToken]);
}
