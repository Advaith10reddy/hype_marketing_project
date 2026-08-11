"use client";

import { cn } from "@pourcast/ui";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { AuthGuard } from "./auth-guard";
import { SignOutAction } from "./sign-out-action";

/**
 * Five sections, so this app keeps a top nav rather than the operator console's sidebar — a sidebar
 * for five items spends a fifth of a laptop screen saying very little.
 *
 * Each link carries a one-line description. The client is not a daily user: they open this once a
 * week and have to work out what "Attribution" means every time, and a subtitle costs one line and
 * removes that question.
 */
const LINKS = [
  { href: "/", label: "Overview", blurb: "The month at a glance" },
  { href: "/engagement", label: "Engagement", blurb: "Reach, likes, saves, comments" },
  { href: "/whats-working", label: "What's working", blurb: "Patterns worth repeating" },
  { href: "/comments", label: "Comments", blurb: "What people are asking" },
  { href: "/attribution", label: "Sales impact", blurb: "Posts against till receipts" },
];

export function AppShell({
  title,
  description,
  children,
}: {
  title: string;
  description?: string;
  children: React.ReactNode;
}) {
  const pathname = usePathname();

  // Every page in this app renders through AppShell, so guarding here covers all of them. That is
  // what replaced the auth-provider middleware — deliberately one wrapper rather than a per-page
  // check, because a page that forgot the check would render live data to an anonymous visitor.
  return (
    <AuthGuard>
      <div className="min-h-screen bg-canvas">
        <header className="border-b border-line bg-surface">
          <div className="mx-auto flex max-w-6xl items-center gap-3 px-5 py-3 sm:px-8">
            <span
              aria-hidden
              className="flex size-8 shrink-0 items-center justify-center rounded-control bg-brand text-ink-inverted"
            >
              <svg viewBox="0 0 20 20" fill="none" className="size-4">
                <path
                  d="M5 3.5h10l-1 5.5a4 4 0 0 1-8 0L5 3.5Z"
                  fill="currentColor"
                  fillOpacity="0.85"
                />
                <path
                  d="M10 13v3.5M7 16.5h6"
                  stroke="currentColor"
                  strokeWidth="1.6"
                  strokeLinecap="round"
                />
              </svg>
            </span>
            <div className="min-w-0">
              <p className="truncate text-sm font-semibold text-ink">PourCast</p>
              <p className="truncate text-xs text-ink-subtle">Your results</p>
            </div>
            <div className="ml-auto">
              <SignOutAction />
            </div>
          </div>

          <nav
            aria-label="Sections"
            className="scrollbar-slim mx-auto flex max-w-6xl gap-1 overflow-x-auto px-4 sm:px-7"
          >
            {LINKS.map((link) => {
              const active = link.href === "/" ? pathname === "/" : pathname.startsWith(link.href);
              return (
                <Link
                  key={link.href}
                  href={link.href}
                  aria-current={active ? "page" : undefined}
                  className={cn(
                    "group relative min-w-0 whitespace-nowrap px-3 pb-2.5 pt-1 transition-colors",
                    active ? "text-brand-ink" : "text-ink-muted hover:text-ink",
                  )}
                >
                  <span className="block text-sm font-medium">{link.label}</span>
                  <span className="block text-[0.6875rem] text-ink-subtle">{link.blurb}</span>
                  <span
                    aria-hidden
                    className={cn(
                      "absolute inset-x-3 bottom-0 h-0.5 rounded-full transition-colors",
                      active ? "bg-brand" : "bg-transparent",
                    )}
                  />
                </Link>
              );
            })}
          </nav>
        </header>

        <div className="border-b border-line bg-surface">
          <div className="mx-auto max-w-6xl px-5 py-5 sm:px-8">
            <h1 className="text-xl font-semibold tracking-tight text-ink">{title}</h1>
            {description ? (
              <p className="mt-1 max-w-3xl text-sm text-ink-muted">{description}</p>
            ) : null}
          </div>
        </div>

        <main className="mx-auto max-w-6xl space-y-6 px-5 py-6 sm:px-8">{children}</main>
      </div>
    </AuthGuard>
  );
}
