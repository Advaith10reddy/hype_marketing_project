import { SignIn } from "@clerk/nextjs";

import { clerkEnabled } from "@/lib/auth-mode";

export default function SignInPage() {
  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      {clerkEnabled ? (
        <SignIn />
      ) : (
        <div className="max-w-md rounded-lg border border-amber-200 bg-amber-50 p-6 text-sm text-amber-900">
          <p className="font-semibold">Local development mode</p>
          <p className="mt-2">
            No Clerk keys are configured, so this app signs requests as{" "}
            <span className="font-mono">dev:{process.env.NEXT_PUBLIC_DEV_AUTH_SUBJECT}</span>{" "}
            against a backend running with <span className="font-mono">ENV=local</span>. Set{" "}
            <span className="font-mono">NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY</span> to use real
            sign-in.
          </p>
        </div>
      )}
    </main>
  );
}
