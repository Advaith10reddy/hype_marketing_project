import { AppShell } from "@/components/app-shell";
import { LearningPanel } from "@/components/learning-panel";

export default function LearningPage() {
  return (
    <AppShell
      title="Insights & learning"
      description="What the system has learned from measured posts and from your reviewers — every nudge shown with its evidence, and every one of them switchable off."
    >
      <LearningPanel />
    </AppShell>
  );
}
