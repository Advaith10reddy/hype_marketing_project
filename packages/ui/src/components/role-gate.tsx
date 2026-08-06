import type { MeResponse, UserRole } from "@pourcast/api-client";
import * as React from "react";

import { Card, CardContent, CardHeader, CardTitle } from "./card";

export interface RoleGateProps {
  principal: MeResponse;
  allowed: readonly UserRole[];
  children: React.ReactNode;
}

/**
 * Second line of defence only.
 *
 * The real boundary is that the two dashboards are separate deployments and the backend authorises
 * every request by role (`01-ARCHITECTURE.md` § Security notes). This just stops a client-role user
 * from staring at an operator layout if they somehow land on the wrong host.
 */
export function RoleGate({ principal, allowed, children }: RoleGateProps) {
  if (allowed.includes(principal.role)) {
    return <>{children}</>;
  }

  return (
    <Card>
      <CardHeader>
        <CardTitle>This account cannot access this dashboard</CardTitle>
      </CardHeader>
      <CardContent className="text-sm text-slate-600 dark:text-slate-400">
        <p>
          You are signed in as <span className="font-mono">{principal.email}</span> with the role{" "}
          <span className="font-mono">{principal.role}</span>, which is not permitted here.
        </p>
        <p className="mt-2">
          If this is unexpected, ask an administrator to check your role assignment.
        </p>
      </CardContent>
    </Card>
  );
}
