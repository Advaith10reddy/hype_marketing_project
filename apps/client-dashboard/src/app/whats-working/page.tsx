import { AppShell } from "@/components/app-shell";
import { WhatsWorkingPanel } from "@/components/whats-working-panel";

export default function WhatsWorkingPage() {
  return (
    <AppShell
      title="What's working"
      description="Which themed days, formats, and times your audience responds to — with the number of posts behind each figure, so you can see how much weight it carries."
    >
      <WhatsWorkingPanel />
    </AppShell>
  );
}
