import { clerkMiddleware, createRouteMatcher } from "@clerk/nextjs/server";
import { NextResponse } from "next/server";

import { clerkEnabled } from "@/lib/auth-mode";

const isPublicRoute = createRouteMatcher(["/sign-in(.*)", "/sign-up(.*)"]);

/**
 * Everything except the sign-in routes requires a session. Role enforcement itself happens on the
 * backend — this only decides whether a request reaches the app at all.
 */
const protect = clerkMiddleware(async (auth, request) => {
  if (!isPublicRoute(request)) {
    await auth.protect();
  }
});

// Without Clerk keys (local dev before a tenant exists) there is no session to check.
export default clerkEnabled ? protect : () => NextResponse.next();

export const config = {
  matcher: [
    "/((?!_next|[^?]*\\.(?:html?|css|js(?!on)|jpe?g|webp|png|gif|svg|ico)).*)",
    "/(api|trpc)(.*)",
  ],
};
