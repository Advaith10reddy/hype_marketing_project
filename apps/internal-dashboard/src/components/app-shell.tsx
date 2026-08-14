"use client";

import { useApiClient } from "@/lib/api";
import { useQuery } from "@tanstack/react-query";
import type { NavGroup } from "@pourcast/ui";
import { ConsoleShell } from "@pourcast/ui";
import Link from "next/link";
import { usePathname } from "next/navigation";

import { AuthGuard } from "./auth-guard";
import { SignOutAction } from "./sign-out-action";

/**
 * The console's sections, grouped by what the operator is actually doing.
 *
 * The order is the working day, not the alphabet: the queue is where an operator starts, so it sits
 * first and carries the count. Setup and reference material sit at the bottom because they are
 * touched during onboarding and then rarely again — but they are visible, which the old
 * horizontally-scrolling tab strip could not manage past the seventh item.
 */
const NAV: readonly NavGroup[] = [
  {
    items: [
      { href: "/", label: "Overview" },
      { href: "/queue", label: "Approval queue" },
    ],
  },
  {
    label: "Produce",
    items: [
      { href: "/campaigns", label: "Campaigns" },
      { href: "/publishing", label: "Publishing" },
      { href: "/replies", label: "Replies" },
    ],
  },
  {
    label: "Understand",
    items: [
      { href: "/learning", label: "Insights" },
      { href: "/audit", label: "Audit" },
    ],
  },
  {
    label: "Inputs",
    items: [
      { href: "/products", label: "Products" },
      { href: "/ingestion", label: "Data imports" },
      { href: "/assets", label: "Assets" },
    ],
  },
  {
    label: "Setup",
    items: [
      { href: "/themes", label: "Themes" },
      { href: "/calendar", label: "Calendar" },
      { href: "/ai-settings", label: "AI configuration" },
    ],
  },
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
      <ShellBody title={title} description={description} pathname={pathname}>
        {children}
      </ShellBody>
    </AuthGuard>
  );
}

/**
 * Split out from `AppShell` so the queue count is only fetched behind the auth guard. Calling the
 * drafts endpoint from an unauthenticated shell would fire a request that is guaranteed to 401.
 */
function ShellBody({
  title,
  description,
  pathname,
  children,
}: {
  title: string;
  description?: string;
  pathname: string;
  children: React.ReactNode;
}) {
  const api = useApiClient();

  // The one number an operator wants before choosing where to click: how much is waiting on them.
  // A failure here is deliberately silent — a badge that cannot load must never take the navigation
  // down with it, so the count simply falls back to "none" and the shell renders as before.
  const waiting = useQuery({
    queryKey: ["post-drafts", "nav-count"],
    queryFn: async ({ signal }) => {
      const pages = await Promise.all([
        api.listDrafts({ status: "pending_dev_review", limit: 50 }, signal),
        api.listDrafts({ status: "pending_client_review", limit: 50 }, signal),
      ]);
      return pages.reduce((total, page) => total + page.items.length, 0);
    },
    staleTime: 30_000,
  }).data;

  const groups = NAV.map((group) => ({
    ...group,
    items: group.items.map((item) =>
      item.href === "/queue" && waiting ? { ...item, badge: waiting } : item,
    ),
  }));

  return (
    <ConsoleShell
      product="PourCast"
      eyebrow="Operator console"
      title={title}
      description={description}
      groups={groups}
      isActive={(href) => (href === "/" ? pathname === "/" : pathname.startsWith(href))}
      renderLink={(item, props) => (
        <Link href={item.href} className={props.className}>
          {props.children}
        </Link>
      )}
      actions={<SignOutAction />}
    >
      {children}
    </ConsoleShell>
  );
}
