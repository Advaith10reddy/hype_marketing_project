import { AppShell } from "@/components/app-shell";
import { OverviewPanel } from "@/components/overview-panel";

export default function HomePage() {
  return (
    <AppShell
      title="Overview"
      description="How your social content performed over the last 30 days."
    >
      <OverviewPanel />
    </AppShell>
  );
}
