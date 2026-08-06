import { AppShell } from "@/components/app-shell";
import { CampaignPrompt } from "@/components/campaign-prompt";

export default function CampaignsPage() {
  return (
    <AppShell
      title="Prompt a campaign"
      description="Describe a series in plain English and the engine drafts it. Every post still goes through the approval queue."
    >
      <CampaignPrompt />
    </AppShell>
  );
}
