import type { MeResponse } from "@pourcast/api-client";
import * as React from "react";

import { Badge } from "./badge";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "./card";

const ROLE_LABELS: Record<string, string> = {
  dev_admin: "Operator — admin",
  dev_reviewer: "Operator — reviewer",
  client_admin: "Client — admin",
  client_viewer: "Client — viewer",
};

function Row({ label, value }: { label: string; value: React.ReactNode }) {
  return (
    <div className="flex flex-wrap items-baseline justify-between gap-2 py-2">
      <dt className="text-sm text-slate-500 dark:text-slate-400">{label}</dt>
      <dd className="font-mono text-sm text-slate-900 dark:text-slate-100">{value}</dd>
    </div>
  );
}

/**
 * Renders `GET /me`. Phase 0's job is to prove the loop — browser → auth provider → backend → database
 * → back — so this shows the principal the *server* resolved, not what the token claimed.
 */
export function PrincipalCard({ principal }: { principal: MeResponse }) {
  return (
    <Card>
      <CardHeader>
        <CardTitle>Signed in as</CardTitle>
        <CardDescription>
          Role and organization come from the database, not from the session token.
        </CardDescription>
      </CardHeader>
      <CardContent>
        <dl className="divide-y divide-slate-100 dark:divide-slate-800">
          <Row label="Email" value={principal.email} />
          <Row
            label="Role"
            value={<Badge tone="info">{ROLE_LABELS[principal.role] ?? principal.role}</Badge>}
          />
          <Row label="User ID" value={principal.user_id} />
          <Row
            label="Organization"
            value={principal.organization ? principal.organization.name : "— (spans organizations)"}
          />
          {principal.organization ? (
            <>
              <Row label="Organization ID" value={principal.organization.id} />
              <Row label="Timezone" value={principal.organization.timezone} />
              <Row
                label="Status"
                value={
                  <Badge tone={principal.organization.status === "active" ? "success" : "warning"}>
                    {principal.organization.status}
                  </Badge>
                }
              />
            </>
          ) : null}
        </dl>
      </CardContent>
    </Card>
  );
}
