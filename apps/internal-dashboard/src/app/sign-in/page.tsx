"use client";

import { ApiError } from "@pourcast/api-client";
import {
  Alert,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  Field,
  Input,
} from "@pourcast/ui";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useEffect, useState } from "react";

import { signIn } from "@/lib/api";
import { ALLOWED_ROLES, getAccessToken, safeNextPath } from "@/lib/auth";

function SignInForm() {
  const router = useRouter();
  const searchParams = useSearchParams();
  const next = safeNextPath(searchParams.get("next"));

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [submitting, setSubmitting] = useState(false);

  // Someone who is already signed in has no business on this page.
  useEffect(() => {
    if (getAccessToken()) router.replace(next);
  }, [router, next]);

  async function onSubmit(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError(null);
    setSubmitting(true);
    try {
      const user = await signIn(email, password);
      if (!ALLOWED_ROLES.includes(user.role)) {
        // Stop here rather than redirecting into a dashboard that will only refuse them. The backend
        // would reject every request anyway; this just makes the reason legible.
        setError(
          `This account has the role ${user.role}, which cannot use the operator console. ` +
            "Client accounts sign in to the results dashboard instead.",
        );
        setSubmitting(false);
        return;
      }
      router.replace(next);
    } catch (caught) {
      setError(messageFor(caught));
      setSubmitting(false);
    }
  }

  return (
    <main className="flex min-h-screen items-center justify-center p-6">
      <Card className="w-full max-w-md">
        <CardHeader>
          <p className="text-xs font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-500">
            Operator console
          </p>
          <CardTitle>Sign in to PourCast</CardTitle>
        </CardHeader>
        <CardContent>
          <form onSubmit={onSubmit} className="grid gap-4">
            {error ? (
              <Alert tone="error" title="Could not sign in">
                <p>{error}</p>
              </Alert>
            ) : null}

            <Field label="Email" htmlFor="email">
              <Input
                id="email"
                name="email"
                type="email"
                autoComplete="username"
                required
                autoFocus
                value={email}
                onChange={(event) => setEmail(event.target.value)}
              />
            </Field>

            <Field label="Password" htmlFor="password">
              <Input
                id="password"
                name="password"
                type="password"
                autoComplete="current-password"
                required
                value={password}
                onChange={(event) => setPassword(event.target.value)}
              />
            </Field>

            <Button type="submit" disabled={submitting}>
              {submitting ? "Signing in…" : "Sign in"}
            </Button>

            <p className="text-xs text-slate-500 dark:text-slate-400">
              Accounts are provisioned by an administrator. If you cannot sign in, ask them to check
              your role and set a password.
            </p>
          </form>
        </CardContent>
      </Card>
    </main>
  );
}

function messageFor(caught: unknown): string {
  if (caught instanceof ApiError) {
    if (caught.status === 401) return caught.message;
    if (caught.status === 422) return "Enter a valid email address and password.";
    // A failed preflight or an unreachable API surfaces as a TypeError, not an ApiError — but a 5xx
    // does land here, and "email or password is incorrect" would be a lie.
    return `${caught.message} (request id: ${caught.requestId ?? "none"})`;
  }
  return "Could not reach the backend. Check your connection and try again.";
}

export default function SignInPage() {
  // useSearchParams needs a Suspense boundary to keep this page statically renderable.
  return (
    <Suspense fallback={null}>
      <SignInForm />
    </Suspense>
  );
}
