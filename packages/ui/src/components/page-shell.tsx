import * as React from "react";

import { cn } from "../lib/cn";

export interface PageShellProps {
  title: string;
  /** Which control room this is. Shown prominently: the two apps must never be confused for each other. */
  eyebrow?: string;
  description?: string;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}

export function PageShell({
  title,
  eyebrow,
  description,
  actions,
  children,
  className,
}: PageShellProps) {
  return (
    <div className={cn("min-h-screen bg-surface-sunken ", className)}>
      <header className="border-b border-line bg-surface ">
        <div className="mx-auto flex max-w-5xl flex-wrap items-center justify-between gap-4 px-6 py-5">
          <div>
            {eyebrow ? (
              <p className="text-xs font-semibold uppercase tracking-wider text-brand-ink ">
                {eyebrow}
              </p>
            ) : null}
            <h1 className="text-lg font-semibold text-ink ">{title}</h1>
            {description ? (
              <p className="mt-1 max-w-2xl text-sm text-ink-muted ">{description}</p>
            ) : null}
          </div>
          {actions ? <div className="flex items-center gap-3">{actions}</div> : null}
        </div>
      </header>
      <main className="mx-auto max-w-5xl px-6 py-8">{children}</main>
    </div>
  );
}
