/**
 * Session state for the client results dashboard.
 *
 * The backend owns identity: `POST /auth/login` returns an access token that every subsequent request
 * carries as a bearer token. There is no identity-provider SDK in the browser any more.
 *
 * Storage is `sessionStorage`, not `localStorage`: a token here is a live session, and scoping it to
 * the browser tab means a shared machine does not hand the next person a signed-in dashboard. The
 * cost is that a new tab requires signing in again.
 *
 * A token in web storage is readable by any script on the origin. The mitigation is that there is no
 * third-party script on this origin and the token expires; the durable fix is an httpOnly cookie,
 * which needs the backend to set cookies cross-site and is a deliberate follow-up.
 */

import type { AuthenticatedUser, UserRole } from "@pourcast/api-client";
import { CLIENT_ROLES } from "@pourcast/api-client";

export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8080";

const TOKEN_KEY = "pourcast.access_token";
const USER_KEY = "pourcast.user";

/**
 * The roles this deployment admits. Client roles only — the operator console is a separate
 * deployment, which is a security boundary rather than a preference (01-ARCHITECTURE.md § Security).
 * The backend enforces the same thing on every request.
 */
export const ALLOWED_ROLES: readonly UserRole[] = CLIENT_ROLES;

export const SIGN_IN_PATH = "/sign-in";

/** SSR and the first render on the client both run without storage; every read must tolerate it. */
function storage(): Storage | null {
  if (typeof window === "undefined") return null;
  try {
    return window.sessionStorage;
  } catch {
    // Storage blocked by browser settings. The app still works, it just cannot stay signed in.
    return null;
  }
}

export function getAccessToken(): string | null {
  return storage()?.getItem(TOKEN_KEY) ?? null;
}

export function setAccessToken(token: string): void {
  storage()?.setItem(TOKEN_KEY, token);
}

export function clearAccessToken(): void {
  const store = storage();
  store?.removeItem(TOKEN_KEY);
  store?.removeItem(USER_KEY);
}

/**
 * The user as of the last sign-in. A cache for first paint only — `/me` is the source of truth, and
 * `AuthGuard` always confirms against it before rendering anything.
 */
export function getStoredUser(): AuthenticatedUser | null {
  const raw = storage()?.getItem(USER_KEY);
  if (!raw) return null;
  try {
    return JSON.parse(raw) as AuthenticatedUser;
  } catch {
    return null;
  }
}

export function setStoredUser(user: AuthenticatedUser): void {
  storage()?.setItem(USER_KEY, JSON.stringify(user));
}

/** Send the browser to sign-in, remembering where it was so login can return there. */
export function redirectToSignIn(): void {
  if (typeof window === "undefined") return;
  const { pathname, search } = window.location;
  const current = `${pathname}${search}`;
  if (pathname.startsWith(SIGN_IN_PATH)) return; // already there; do not loop

  const next = current && current !== "/" ? `?next=${encodeURIComponent(current)}` : "";
  window.location.replace(`${SIGN_IN_PATH}${next}`);
}

/**
 * Only same-origin paths may be used as a post-login destination. Without this check, a crafted
 * `?next=https://evil.example` turns the sign-in page into an open redirect.
 */
export function safeNextPath(next: string | null): string {
  if (!next) return "/";
  if (!next.startsWith("/") || next.startsWith("//")) return "/";
  return next;
}
