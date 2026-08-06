import { AppShell } from "@/components/app-shell";
import { AttributionPanel } from "@/components/attribution-panel";

export default function AttributionPage() {
  return (
    <AppShell
      title="Sales impact"
      description="Promo redemptions, link clicks, and how featured bottles sold afterwards — framed honestly."
    >
      <AttributionPanel />
    </AppShell>
  );
}
