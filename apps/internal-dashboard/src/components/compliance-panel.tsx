"use client";

import type { ComplianceCheck, ComplianceReport } from "@pourcast/api-client";
import { COMPLIANCE_RULE_LABELS } from "@pourcast/api-client";
import { Alert, Badge } from "@pourcast/ui";

/**
 * Why a draft can or cannot be approved.
 *
 * Every failure names the rule and the exact text that triggered it. A reviewer who cannot see the
 * reason learns to click past the warning, which defeats the point of having a gate.
 */
export function CompliancePanel({ report }: { report: unknown }) {
  const parsed = report as ComplianceReport | undefined;
  const checks = parsed?.checks ?? [];

  if (checks.length === 0) {
    return (
      <Alert tone="warning" title="Not checked yet">
        Run the compliance check before approving.
      </Alert>
    );
  }

  const blocking = checks.filter((check) => !check.passed && !check.advisory);
  const advisory = checks.filter((check) => !check.passed && check.advisory);
  const passing = checks.filter((check) => check.passed);

  return (
    <div className="space-y-3">
      {blocking.length > 0 ? (
        <Alert
          tone="error"
          title={`${blocking.length} blocking issue${blocking.length === 1 ? "" : "s"}`}
        >
          <ul className="mt-2 space-y-2">
            {blocking.map((check) => (
              <CheckLine key={check.rule} check={check} />
            ))}
          </ul>
        </Alert>
      ) : (
        <Alert tone="info" title="All blocking checks pass">
          This draft may be approved.
        </Alert>
      )}

      {advisory.length > 0 ? (
        <Alert tone="warning" title="Worth a second look">
          <ul className="mt-2 space-y-2">
            {advisory.map((check) => (
              <CheckLine key={check.rule} check={check} />
            ))}
          </ul>
          <p className="mt-2 text-xs">These do not block approval.</p>
        </Alert>
      ) : null}

      <details className="text-sm">
        <summary className="cursor-pointer text-slate-500 hover:text-slate-700 dark:hover:text-slate-300">
          {passing.length} checks passing
        </summary>
        <ul className="mt-2 flex flex-wrap gap-1.5">
          {passing.map((check) => (
            <li key={check.rule}>
              <Badge tone="success">{label(check.rule)}</Badge>
            </li>
          ))}
        </ul>
      </details>
    </div>
  );
}

function CheckLine({ check }: { check: ComplianceCheck }) {
  return (
    <li>
      <span className="font-medium">{label(check.rule)}</span>
      {check.detail ? <span className="block text-xs">{check.detail}</span> : null}
      {check.matched && check.matched.length > 0 ? (
        <span className="mt-1 flex flex-wrap gap-1">
          {check.matched.map((term) => (
            <code
              key={term}
              className="rounded bg-white/60 px-1.5 py-0.5 font-mono text-xs dark:bg-black/20"
            >
              {term}
            </code>
          ))}
        </span>
      ) : null}
    </li>
  );
}

function label(rule: string): string {
  return COMPLIANCE_RULE_LABELS[rule] ?? rule.replace(/_/g, " ");
}
