import * as React from "react";

import { cn } from "../lib/cn";

export interface BarDatum {
  label: string;
  value: number | null;
  /** Rendered at the end of the bar. Supply it formatted — this component does not guess units. */
  display: string;
  /** Shown muted beside the value: sample size, caveats, "too few to call a trend". */
  note?: string;
  /**
   * Below the reliability threshold. Drawn hatched rather than solid, because the honest thing to do
   * with a bar built on four posts is to show it *and* show that it is thin evidence — hiding it
   * makes the client wonder what happened to their Tuesday.
   */
  provisional?: boolean;
}

/**
 * A ranked horizontal bar comparison — one measure, several named categories.
 *
 * Deliberately a bar list and not a chart library. The data here is a handful of labelled magnitudes,
 * which a bar list reads faster than any plotted axis: the label sits next to its own bar rather than
 * across a gutter, and the value is direct-labelled so nobody has to measure against a gridline.
 *
 * One measure means one hue. There is no legend because there is nothing to distinguish — the title
 * above names the series, which is the whole of the identity problem here.
 */
export function BarList({
  data,
  className,
  emptyLabel = "Nothing measured yet.",
}: {
  data: readonly BarDatum[];
  className?: string;
  emptyLabel?: string;
}) {
  const ranked = [...data].sort((a, b) => (b.value ?? -1) - (a.value ?? -1));
  const max = ranked.reduce((peak, row) => Math.max(peak, row.value ?? 0), 0);

  if (ranked.length === 0) {
    return <p className={cn("text-sm text-ink-muted", className)}>{emptyLabel}</p>;
  }

  return (
    <ul className={cn("space-y-2.5", className)}>
      {ranked.map((row) => {
        // A zero-width bar is indistinguishable from a missing one, so anything measurable gets a
        // visible stub. `max` of zero means every value is zero — then nothing is drawn, correctly.
        const ratio = row.value === null || max === 0 ? 0 : Math.max(row.value / max, 0.02);
        return (
          <li key={row.label} className="grid gap-1">
            <div className="flex flex-wrap items-baseline justify-between gap-2">
              <span className="text-sm font-medium text-ink">{row.label}</span>
              <span className="flex items-baseline gap-2">
                <span className="font-mono text-sm tabular-nums text-ink">{row.display}</span>
                {row.note ? <span className="text-xs text-ink-subtle">{row.note}</span> : null}
              </span>
            </div>
            <div
              className="h-2 w-full overflow-hidden rounded-full bg-surface-sunken"
              role="img"
              aria-label={`${row.label}: ${row.display}${row.note ? `, ${row.note}` : ""}`}
            >
              <div
                className={cn("h-full rounded-full", row.provisional ? "bg-brand/35" : "bg-brand")}
                style={{
                  width: `${ratio * 100}%`,
                  // The hatch is the second channel for "thin evidence": the tone difference alone
                  // would be invisible to a reader with a colour-vision deficiency.
                  backgroundImage: row.provisional
                    ? "repeating-linear-gradient(135deg, transparent 0 3px, color-mix(in oklch, var(--pc-brand) 55%, transparent) 3px 6px)"
                    : undefined,
                }}
              />
            </div>
          </li>
        );
      })}
    </ul>
  );
}
