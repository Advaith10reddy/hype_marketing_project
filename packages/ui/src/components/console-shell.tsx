"use client";

import * as React from "react";

import { cn } from "../lib/cn";

export interface NavItem {
  href: string;
  label: string;
  /** Rendered as a pill on the right of the row. Use it for work waiting on a human. */
  badge?: number;
}

export interface NavGroup {
  /** Omit on the first group — a heading above the first two items is noise. */
  label?: string;
  items: readonly NavItem[];
}

export interface ConsoleShellProps {
  /** Which console this is. The two apps must never be mistaken for each other. */
  product: string;
  eyebrow: string;
  title: string;
  description?: string;
  groups: readonly NavGroup[];
  /** Whether a nav href is the current page. Owned by the app, which has the router. */
  isActive: (href: string) => boolean;
  /** The app's router link component, so this package stays framework-agnostic. */
  renderLink: (
    item: NavItem,
    props: { className: string; children: React.ReactNode },
  ) => React.ReactNode;
  actions?: React.ReactNode;
  headerAside?: React.ReactNode;
  children: React.ReactNode;
}

/**
 * The operator console's frame: a persistent grouped sidebar on desktop, a drawer on mobile.
 *
 * It replaces a single horizontally-scrolling strip of thirteen tabs. That strip had three problems
 * worth naming, because they are why this component exists rather than a restyle of the old one:
 * items past "Products" were off-screen and effectively undiscoverable; there was no grouping, so
 * "Themes" and "Audit" looked equally important; and there was nowhere to surface a count, so the
 * operator had to open the approval queue to find out whether anything was waiting in it.
 */
export function ConsoleShell({
  product,
  eyebrow,
  title,
  description,
  groups,
  isActive,
  renderLink,
  actions,
  headerAside,
  children,
}: ConsoleShellProps) {
  const [navOpen, setNavOpen] = React.useState(false);

  // Route changes are the app's business, but a drawer left open across one is a bug the app should
  // not have to remember to fix, so the shell closes it whenever the active item changes.
  const activeHref = groups
    .flatMap((group) => group.items)
    .find((item) => isActive(item.href))?.href;
  React.useEffect(() => setNavOpen(false), [activeHref]);

  const nav = (
    <nav className="flex flex-col gap-5 px-3 py-4">
      {groups.map((group, index) => (
        <div key={group.label ?? index}>
          {group.label ? (
            <p className="mb-1.5 px-3 text-[0.6875rem] font-semibold uppercase tracking-wider text-ink-subtle">
              {group.label}
            </p>
          ) : null}
          <ul className="space-y-0.5">
            {group.items.map((item) => {
              const active = isActive(item.href);
              return (
                <li key={item.href}>
                  {renderLink(item, {
                    className: cn(
                      "flex items-center justify-between gap-2 rounded-control px-3 py-2 text-sm font-medium transition-colors",
                      active
                        ? "bg-brand-soft text-brand-ink"
                        : "text-ink-muted hover:bg-surface-sunken hover:text-ink",
                    ),
                    children: (
                      <>
                        <span className="truncate">{item.label}</span>
                        {item.badge ? (
                          <span
                            className={cn(
                              "rounded-full px-1.5 py-0.5 font-mono text-[0.6875rem] tabular-nums",
                              active ? "bg-brand text-ink-inverted" : "bg-line text-ink-muted",
                            )}
                          >
                            {item.badge}
                          </span>
                        ) : null}
                      </>
                    ),
                  })}
                </li>
              );
            })}
          </ul>
        </div>
      ))}
    </nav>
  );

  return (
    <div className="min-h-screen bg-canvas lg:grid lg:grid-cols-[15rem_1fr]">
      {/* Desktop sidebar. Sticky and independently scrollable, so a long nav never pushes the page. */}
      <aside className="sticky top-0 hidden h-screen flex-col border-r border-line bg-surface lg:flex">
        <div className="flex items-center gap-2 border-b border-line px-5 py-4">
          <Mark />
          <div className="min-w-0">
            <p className="truncate text-sm font-semibold text-ink">{product}</p>
            <p className="truncate text-xs text-ink-subtle">{eyebrow}</p>
          </div>
        </div>
        <div className="scrollbar-slim flex-1 overflow-y-auto">{nav}</div>
        {headerAside ? (
          <div className="border-t border-line px-5 py-3 text-xs text-ink-muted">{headerAside}</div>
        ) : null}
      </aside>

      <div className="min-w-0">
        {/* Mobile bar. The drawer trigger and the sign-out control, nothing else. */}
        <div className="flex items-center gap-3 border-b border-line bg-surface px-4 py-3 lg:hidden">
          <button
            type="button"
            onClick={() => setNavOpen((open) => !open)}
            aria-expanded={navOpen}
            aria-label="Toggle navigation"
            className="inline-flex size-9 items-center justify-center rounded-control text-ink-muted hover:bg-surface-sunken"
          >
            <svg viewBox="0 0 20 20" fill="none" className="size-5">
              <path
                d="M3.5 5.5h13M3.5 10h13M3.5 14.5h13"
                stroke="currentColor"
                strokeWidth="1.5"
                strokeLinecap="round"
              />
            </svg>
          </button>
          <Mark />
          <p className="truncate text-sm font-semibold text-ink">{product}</p>
          <div className="ml-auto">{actions}</div>
        </div>
        {navOpen ? <div className="border-b border-line bg-surface lg:hidden">{nav}</div> : null}

        <header className="border-b border-line bg-surface">
          <div className="mx-auto flex max-w-6xl flex-wrap items-start justify-between gap-4 px-5 py-5 sm:px-8">
            <div className="min-w-0">
              <p className="text-xs font-semibold uppercase tracking-wider text-brand-ink">
                {eyebrow}
              </p>
              <h1 className="mt-0.5 text-xl font-semibold tracking-tight text-ink">{title}</h1>
              {description ? (
                <p className="mt-1 max-w-3xl text-sm text-ink-muted">{description}</p>
              ) : null}
            </div>
            <div className="hidden items-center gap-3 lg:flex">{actions}</div>
          </div>
        </header>

        <main className="mx-auto max-w-6xl space-y-6 px-5 py-6 sm:px-8">{children}</main>
      </div>
    </div>
  );
}

/** The product mark: a filled glass in the brand copper. Small enough to work at 24px in the bar. */
function Mark() {
  return (
    <span
      aria-hidden
      className="flex size-8 shrink-0 items-center justify-center rounded-control bg-brand text-ink-inverted"
    >
      <svg viewBox="0 0 20 20" fill="none" className="size-4">
        <path d="M5 3.5h10l-1 5.5a4 4 0 0 1-8 0L5 3.5Z" fill="currentColor" fillOpacity="0.85" />
        <path
          d="M10 13v3.5M7 16.5h6"
          stroke="currentColor"
          strokeWidth="1.6"
          strokeLinecap="round"
        />
      </svg>
    </span>
  );
}
