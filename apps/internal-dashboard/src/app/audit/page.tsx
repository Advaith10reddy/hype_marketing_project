import { AppShell } from "@/components/app-shell";
import { AuditLogView } from "@/components/audit-log";

export default function AuditPage() {
  return (
    <AppShell title="Audit log" description="Who approved, edited, or rejected what, and when.">
      <AuditLogView />
    </AppShell>
  );
}
