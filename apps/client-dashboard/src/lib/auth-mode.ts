/**
 * Which authentication mode this build runs in.
 *
 * Clerk is the real one. The dev-subject mode exists so `docker compose up` plus `pnpm dev` is a
 * working loop before a Clerk tenant exists — it only ever produces `Bearer dev:<subject>` tokens,
 * which a backend refuses unless it is running with ENV=local and AUTH_DEV_BYPASS=true.
 */

export const CLERK_PUBLISHABLE_KEY = process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY ?? "";
export const DEV_AUTH_SUBJECT = process.env.NEXT_PUBLIC_DEV_AUTH_SUBJECT ?? "";

export const clerkEnabled = CLERK_PUBLISHABLE_KEY.length > 0;
export const devAuthEnabled = !clerkEnabled && DEV_AUTH_SUBJECT.length > 0;

export const API_BASE_URL = process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://localhost:8080";

/** Clerk JWT template name. Its audience must match the backend's AUTH_AUDIENCE. */
export const JWT_TEMPLATE = "pourcast-api";
