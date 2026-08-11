import * as React from "react";

import { cn } from "../lib/cn";

type Tone = "neutral" | "success" | "warning" | "danger" | "info" | "brand";

const TONES: Record<Tone, string> = {
  neutral: "bg-surface-sunken text-ink-muted ring-line",
  success: "bg-positive-soft text-positive-ink ring-positive/25",
  warning: "bg-caution-soft text-caution-ink ring-caution/30",
  danger: "bg-danger-soft text-danger-ink ring-danger/25",
  info: "bg-info-soft text-info-ink ring-info/25",
  brand: "bg-brand-soft text-brand-ink ring-brand/25",
};

const DOTS: Record<Tone, string> = {
  neutral: "bg-ink-subtle",
  success: "bg-positive",
  warning: "bg-caution",
  danger: "bg-danger",
  info: "bg-info",
  brand: "bg-brand",
};

export interface BadgeProps extends React.HTMLAttributes<HTMLSpanElement> {
  tone?: Tone;
  /**
   * Adds a status dot. Colour alone is not a status indicator — a reviewer with a colour-vision
   * deficiency has to be able to tell "passed" from "blocked" from the shape as well as the hue.
   */
  dot?: boolean;
}

export function Badge({
  className,
  tone = "neutral",
  dot = false,
  children,
  ...props
}: BadgeProps) {
  return (
    <span
      className={cn(
        "inline-flex items-center gap-1.5 rounded-full px-2 py-0.5 text-xs font-medium",
        "whitespace-nowrap ring-1 ring-inset",
        TONES[tone],
        className,
      )}
      {...props}
    >
      {dot ? <span aria-hidden className={cn("size-1.5 rounded-full", DOTS[tone])} /> : null}
      {children}
    </span>
  );
}
