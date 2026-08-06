import { AppShell } from "@/components/app-shell";
import { PrincipalPanel } from "@/components/principal-panel";

export default function HomePage() {
  return (
    <AppShell
      title="Overview"
      description="Phase 1 is in: catalogue, stock and sales imports, themes, calendars, and the asset library. Content generation and the approval queue arrive in Phases 2 and 3."
    >
      <PrincipalPanel />
    </AppShell>
  );
}
