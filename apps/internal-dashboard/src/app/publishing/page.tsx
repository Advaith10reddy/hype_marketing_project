import { AppShell } from "@/components/app-shell";
import { PublishingQueue } from "@/components/publishing-queue";

export default function PublishingPage() {
  return (
    <AppShell
      title="Publishing"
      description="Approved posts on their way to Instagram, Facebook, and TikTok. Accounts start in dry-run mode — the full flow runs, but nothing goes live until you switch it on."
    >
      <PublishingQueue />
    </AppShell>
  );
}
