import { AppShell } from "@/components/app-shell";
import { EngagementPanel } from "@/components/engagement-panel";

export default function EngagementPage() {
  return (
    <AppShell title="Engagement" description="Every post, and how it performed.">
      <EngagementPanel />
    </AppShell>
  );
}
