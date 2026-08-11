import * as React from "react";

import { cn } from "../lib/cn";

type Tone = "error" | "warning" | "info" | "success";

const TONES: Record<Tone, string> = {
  error: "border-danger/25 bg-danger-soft text-danger-ink",
  warning: "border-caution/30 bg-caution-soft text-caution-ink",
  info: "border-info/25 bg-info-soft text-info-ink",
  success: "border-positive/25 bg-positive-soft text-positive-ink",
};

const RAILS: Record<Tone, string> = {
  error: "bg-danger",
  warning: "bg-caution",
  info: "bg-info",
  success: "bg-positive",
};

export interface AlertProps extends React.HTMLAttributes<HTMLDivElement> {
  tone?: Tone;
  title?: string;
}

/**
 * The coloured rail on the left is doing real work. A reviewer scanning a long draft page needs to
 * spot "this one is blocked" without reading, and a saturated 3px edge is legible at a glance in a
 * way that a pale tinted background is not.
 */
export function Alert({ tone = "info", title, className, children, ...props }: AlertProps) {
  return (
    <div
      role="alert"
      className={cn(
        "relative overflow-hidden rounded-control border py-3 pl-5 pr-4 text-sm",
        TONES[tone],
        className,
      )}
      {...props}
    >
      <span aria-hidden className={cn("absolute inset-y-0 left-0 w-1", RAILS[tone])} />
      {title ? <p className="font-semibold">{title}</p> : null}
      {children ? <div className={cn(title && "mt-1")}>{children}</div> : null}
    </div>
  );
}
