import * as React from "react";

import { cn } from "../lib/cn";

export interface StatProps {
  label: string;
  value: React.ReactNode;
  /** Context under the number — "vs. last 30 days", "of 214 drafts". */
  hint?: React.ReactNode;
  /**
   * Direction of travel. `up` is not automatically good: for "drafts awaiting review" a rise is bad,
   * so the caller says what it means with `intent` rather than the component assuming.
   */
  delta?: { value: string; direction: "up" | "down" | "flat"; intent?: "good" | "bad" | "neutral" };
  href?: string;
  className?: string;
}

const ARROWS = { up: "↑", down: "↓", flat: "→" } as const;

/**
 * One number, said once, at a size you can read across a desk.
 *
 * Both dashboards buried their headline figures in prose. A client opening the console wants
 * "reach this month" in the first second; an operator wants "drafts blocked" in the first second.
 */
export function Stat({ label, value, hint, delta, href, className }: StatProps) {
  const intent = delta?.intent ?? "neutral";
  const body = (
    <>
      <p className="text-xs font-medium uppercase tracking-wide text-ink-muted">{label}</p>
      <p className="mt-2 font-mono text-3xl font-semibold tabular-nums leading-none text-ink">
        {value}
      </p>
      <div className="mt-2 flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        {delta ? (
          <span
            className={cn(
              "inline-flex items-center gap-1 font-medium",
              intent === "good" && "text-positive-ink",
              intent === "bad" && "text-danger-ink",
              intent === "neutral" && "text-ink-muted",
            )}
          >
            <span aria-hidden>{ARROWS[delta.direction]}</span>
            {delta.value}
          </span>
        ) : null}
        {hint ? <span className="text-ink-subtle">{hint}</span> : null}
      </div>
    </>
  );

  const shell = cn(
    "rounded-card border border-line bg-surface p-4 shadow-card",
    href && "block transition-shadow hover:shadow-raised",
    className,
  );

  return href ? (
    <a href={href} className={shell}>
      {body}
    </a>
  ) : (
    <div className={shell}>{body}</div>
  );
}

/** A responsive row of stats. Two up on a phone, four up on a laptop — never a single squeezed line. */
export function StatGrid({ className, ...props }: React.HTMLAttributes<HTMLDivElement>) {
  return <div className={cn("grid grid-cols-2 gap-3 lg:grid-cols-4", className)} {...props} />;
}
