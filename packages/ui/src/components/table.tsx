import * as React from "react";

import { cn } from "../lib/cn";

/** Wide tables scroll inside their own container so the page body never scrolls sideways. */
export function TableWrap({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "scrollbar-slim overflow-x-auto rounded-card border border-line bg-surface shadow-card",
        className,
      )}
      {...props}
    />
  );
}

export function Table({ className, ...props }: React.TableHTMLAttributes<HTMLTableElement>) {
  return (
    <table
      className={cn("w-full min-w-[40rem] border-separate border-spacing-0 text-sm", className)}
      {...props}
    />
  );
}

/**
 * The header sticks. Operators scroll a 400-row product table looking for one SKU, and a header that
 * scrolls away turns every column into a guess.
 */
export function Thead({ className, ...props }: React.HTMLAttributes<HTMLTableSectionElement>) {
  return (
    <thead
      className={cn(
        "sticky top-0 z-10 bg-surface-sunken text-left text-xs font-semibold uppercase tracking-wide text-ink-muted",
        className,
      )}
      {...props}
    />
  );
}

export function Tbody({ className, ...props }: React.HTMLAttributes<HTMLTableSectionElement>) {
  return <tbody className={className} {...props} />;
}

export function Tr({
  className,
  interactive = false,
  ...props
}: React.HTMLAttributes<HTMLTableRowElement> & { interactive?: boolean }) {
  return (
    <tr
      className={cn(interactive && "transition-colors hover:bg-surface-sunken", className)}
      {...props}
    />
  );
}

export function Th({
  className,
  align = "left",
  ...props
}: React.ThHTMLAttributes<HTMLTableCellElement> & { align?: "left" | "right" | "center" }) {
  return (
    <th
      className={cn(
        "border-b border-line px-4 py-2.5 font-semibold",
        align === "right" && "text-right",
        align === "center" && "text-center",
        className,
      )}
      {...props}
    />
  );
}

export function Td({
  className,
  align = "left",
  ...props
}: React.TdHTMLAttributes<HTMLTableCellElement> & { align?: "left" | "right" | "center" }) {
  return (
    <td
      className={cn(
        "border-b border-line px-4 py-3 align-middle text-ink",
        align === "right" && "text-right",
        align === "center" && "text-center",
        className,
      )}
      {...props}
    />
  );
}

/** Numbers line up only if they are tabular. Applied to any cell holding a figure. */
export const numericCell = "text-right font-mono text-[0.8125rem] tabular-nums";

export function EmptyState({
  title,
  hint,
  action,
  className,
}: {
  title: string;
  hint?: React.ReactNode;
  /** The way out. An empty state that only says "nothing here" makes the user go and find the button. */
  action?: React.ReactNode;
  className?: string;
}) {
  return (
    <div className={cn("flex flex-col items-center px-4 py-14 text-center", className)}>
      <span
        aria-hidden
        className="mb-3 flex size-10 items-center justify-center rounded-full bg-surface-sunken text-ink-subtle"
      >
        <svg viewBox="0 0 20 20" fill="none" className="size-5">
          <rect
            x="3.25"
            y="4.25"
            width="13.5"
            height="11.5"
            rx="2"
            stroke="currentColor"
            strokeWidth="1.4"
          />
          <path d="M3.5 8.5h13" stroke="currentColor" strokeWidth="1.4" />
        </svg>
      </span>
      <p className="text-sm font-medium text-ink">{title}</p>
      {hint ? <p className="mt-1 max-w-sm text-sm text-ink-muted">{hint}</p> : null}
      {action ? <div className="mt-4">{action}</div> : null}
    </div>
  );
}

export function Skeleton({ className }: { className?: string }) {
  return <div className={cn("animate-pulse rounded-control bg-surface-sunken", className)} />;
}

/** A placeholder shaped like the table it is standing in for, rather than one grey block. */
export function TableSkeleton({ rows = 5, columns = 4 }: { rows?: number; columns?: number }) {
  return (
    <div className="space-y-2 p-4">
      {Array.from({ length: rows }).map((_, row) => (
        <div key={row} className="flex gap-3">
          {Array.from({ length: columns }).map((__, column) => (
            <Skeleton
              key={column}
              className={cn("h-5 flex-1", column === 0 && "max-w-[14rem] flex-[2]")}
            />
          ))}
        </div>
      ))}
    </div>
  );
}
