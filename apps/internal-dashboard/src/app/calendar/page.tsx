import { AppShell } from "@/components/app-shell";
import { CalendarView } from "@/components/calendar-view";

export default function CalendarPage() {
  return (
    <AppShell
      title="Calendar"
      description="Holidays and nearby events over the next quarter — the timing signals behind what to feature and when."
    >
      <CalendarView />
    </AppShell>
  );
}
