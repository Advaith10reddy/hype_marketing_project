import { AppShell } from "@/components/app-shell";
import { CommentsPanel } from "@/components/comments-panel";

export default function CommentsPage() {
  return (
    <AppShell
      title="Comments"
      description="What people are saying, and which comments are worth answering today."
    >
      <CommentsPanel />
    </AppShell>
  );
}
