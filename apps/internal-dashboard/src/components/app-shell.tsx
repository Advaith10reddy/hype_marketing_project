"use client";

import { cn } from "@pourcast/ui";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { AuthGuard } from "./auth-guard";
import { SignOutAction } from "./sign-out-action";

const LINKS = [
  { href: "/", label: "Overview" },
  { href: "/queue", label: "Approval queue" },
  { href: "/campaigns", label: "Campaigns" },
  { href: "/publishing", label: "Publishing" },
  { href: "/replies", label: "Replies" },
  { href: "/learning", label: "Insights" },
  { href: "/products", label: "Products" },
  { href: "/ingestion", label: "Data imports" },
  { href: "/themes", label: "Themes" },
  { href: "/calendar", label: "Calendar" },
  { href: "/assets", label: "Assets" },
  { href: "/ai-settings", label: "AI configuration" },
  { href: "/audit", label: "Audit" },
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
  // check, because a page that forgot the check would render a live console to an anonymous visitor.
  return (
    <AuthGuard>
      <div className="min-h-screen bg-slate-50 dark:bg-slate-950">
        <header className="border-b border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
          <div className="mx-auto flex max-w-6xl flex-wrap items-center justify-between gap-4 px-6 pt-5">
            <div>
              <p className="text-xs font-semibold uppercase tracking-wider text-amber-700 dark:text-amber-500">
                Operator console
              </p>
              <h1 className="text-lg font-semibold text-slate-900 dark:text-slate-100">{title}</h1>
              {description ? (
                <p className="mt-1 max-w-3xl text-sm text-slate-500 dark:text-slate-400">
                  {description}
                </p>
              ) : null}
            </div>
            <SignOutAction />
          </div>

          <nav className="mx-auto mt-4 flex max-w-6xl gap-1 overflow-x-auto px-4">
            {LINKS.map((link) => {
              const active = link.href === "/" ? pathname === "/" : pathname.startsWith(link.href);
              return (
                <Link
                  key={link.href}
                  href={link.href}
                  className={cn(
                    "whitespace-nowrap border-b-2 px-3 py-2.5 text-sm font-medium transition-colors",
                    active
                      ? "border-amber-600 text-amber-700 dark:text-amber-500"
                      : "border-transparent text-slate-500 hover:text-slate-800 dark:hover:text-slate-200",
                  )}
                >
                  {link.label}
                </Link>
              );
            })}
          </nav>
        </header>

        <main className="mx-auto max-w-6xl px-6 py-8">{children}</main>
      </div>
    </AuthGuard>
  );
}
