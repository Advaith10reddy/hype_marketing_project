import { AppShell } from "@/components/app-shell";
import { ReplyQueue } from "@/components/reply-queue";

export default function RepliesPage() {
  return (
    <AppShell
      title="Replies"
      description="Questions and complaints waiting on an answer. Suggestions are drafted from what we actually know about the product — you edit and send them, and the compliance checker runs again on whatever you send."
    >
      <ReplyQueue />
    </AppShell>
  );
}
