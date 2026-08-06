"use client";

import { UserButton } from "@clerk/nextjs";

import { clerkEnabled } from "@/lib/auth-mode";

export function SignOutAction() {
  if (!clerkEnabled) {
    return (
      <span className="rounded-md bg-amber-100 px-2.5 py-1 text-xs font-medium text-amber-900">
        Local dev auth
      </span>
    );
  }
  return <UserButton afterSignOutUrl="/sign-in" />;
}
