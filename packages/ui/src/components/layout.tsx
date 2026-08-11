import * as React from "react";

import { cn } from "../lib/cn";

/**
 * A labelled band of the page. Both consoles were flat stacks of cards with no visual hierarchy, so
 * "what am I looking at" took a paragraph of reading. A section heading answers it in two words.
 */
export function Section({
  title,
  description,
  actions,
  children,
  className,
}: {
  title: string;
  description?: React.ReactNode;
  actions?: React.ReactNode;
  children: React.ReactNode;
  className?: string;
}) {
  return (
    <section className={cn("space-y-3", className)}>
      <div className="flex flex-wrap items-end justify-between gap-3">
        <div className="min-w-0">
          <h2 className="text-sm font-semibold tracking-tight text-ink">{title}</h2>
          {description ? (
            <p className="mt-0.5 max-w-2xl text-sm text-ink-muted">{description}</p>
          ) : null}
        </div>
        {actions ? <div className="flex flex-wrap items-center gap-2">{actions}</div> : null}
      </div>
      {children}
    </section>
  );
}

/**
 * The filter/search strip above a list. Sticky, because on a long queue the operator scrolls to row
 * 40, decides to narrow the filter, and should not have to scroll back to the top to do it.
 */
export function Toolbar({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "sticky top-0 z-20 -mx-1 flex flex-wrap items-center gap-2 rounded-control",
        "border border-line bg-surface/85 px-3 py-2 shadow-card backdrop-blur",
        className,
      )}
      {...props}
    />
  );
}

/** Pushes whatever follows it to the right-hand end of a Toolbar. */
export function ToolbarSpacer() {
  return <div className="ml-auto" />;
}

/** Vertical hairline between toolbar clusters, so filters and actions read as separate groups. */
export function ToolbarDivider() {
  return <span aria-hidden className="mx-1 h-5 w-px bg-line" />;
}

export interface TabItem {
  id: string;
  label: string;
  /** Rendered as a pill after the label — counts are the reason anyone uses these tabs. */
  count?: number;
}

/**
 * Segmented filter tabs with the count baked in.
 *
 * The approval queue's status filter used to be a `<select>`, which hid the one number the operator
 * actually needs: how many are waiting. Counts on the tab turn a click-and-read into a glance.
 */
export function Tabs({
  items,
  value,
  onChange,
  className,
}: {
  items: readonly TabItem[];
  value: string;
  onChange: (id: string) => void;
  className?: string;
}) {
  return (
    <div
      role="tablist"
      className={cn(
        "scrollbar-slim inline-flex max-w-full gap-1 overflow-x-auto rounded-control bg-surface-sunken p-1",
        className,
      )}
    >
      {items.map((item) => {
        const active = item.id === value;
        return (
          <button
            key={item.id}
            type="button"
            role="tab"
            aria-selected={active}
            onClick={() => onChange(item.id)}
            className={cn(
              "inline-flex items-center gap-1.5 whitespace-nowrap rounded-[0.375rem] px-3 py-1.5",
              "text-xs font-medium transition-colors",
              active ? "bg-surface text-ink shadow-card" : "text-ink-muted hover:text-ink",
            )}
          >
            {item.label}
            {typeof item.count === "number" ? (
              <span
                className={cn(
                  "rounded-full px-1.5 py-0.5 font-mono text-[0.6875rem] tabular-nums",
                  active ? "bg-brand-soft text-brand-ink" : "bg-line/70 text-ink-muted",
                )}
              >
                {item.count}
              </span>
            ) : null}
          </button>
        );
      })}
    </div>
  );
}

/**
 * A key/value list. Used everywhere the old UI had `<p>Label: value</p>` lines, which never aligned
 * and made scanning two records side by side impossible.
 */
export function DefinitionList({ className, ...props }: React.HTMLAttributes<HTMLDListElement>) {
  return <dl className={cn("divide-y divide-line text-sm", className)} {...props} />;
}

export function DefinitionRow({
  label,
  children,
  mono = false,
}: {
  label: React.ReactNode;
  children: React.ReactNode;
  mono?: boolean;
}) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-2 py-2">
      <dt className="text-ink-muted">{label}</dt>
      <dd className={cn("text-ink", mono && "font-mono text-[0.8125rem] tabular-nums")}>
        {children}
      </dd>
    </div>
  );
}

/**
 * A sticky bar pinned to the bottom of the viewport for the decision on the record in view.
 *
 * The approval queue's approve/reject buttons sat at the bottom of a very tall card, so reviewing a
 * long caption meant scroll down, decide, scroll down further to act. Now the decision travels with
 * the reviewer.
 */
export function ActionBar({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return (
    <div
      className={cn(
        "sticky bottom-0 z-20 -mx-5 -mb-4 flex flex-wrap items-center gap-2 border-t border-line",
        "bg-surface/90 px-5 py-3 backdrop-blur",
        className,
      )}
      {...props}
    />
  );
}
