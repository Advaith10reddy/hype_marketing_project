import { AIConfigurationPanel } from "@/components/ai-configuration-panel";
import { AppShell } from "@/components/app-shell";

export default function AISettingsPage() {
  return (
    <AppShell
      title="AI configuration"
      description="Choose the model provider used for copy and artwork. Credentials remain encrypted on the API server."
    >
      <AIConfigurationPanel />
    </AppShell>
  );
}
