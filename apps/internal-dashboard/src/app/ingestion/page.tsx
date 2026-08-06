import { AppShell } from "@/components/app-shell";
import { IngestionPanel } from "@/components/ingestion-panel";

export default function IngestionPage() {
  return (
    <AppShell
      title="Data imports"
      description="Upload exports from any POS. Imports are idempotent — re-uploading the same file changes nothing — and every bad row is reported rather than silently dropped."
    >
      <IngestionPanel />
    </AppShell>
  );
}
