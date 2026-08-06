import { ApprovalQueue } from "@/components/approval-queue";
import { AppShell } from "@/components/app-shell";

export default function QueuePage() {
  return (
    <AppShell
      title="Approval queue"
      description="Every generated post lands here. Nothing reaches a platform without passing the compliance check and a human approving it — the server enforces both."
    >
      <ApprovalQueue />
    </AppShell>
  );
}
