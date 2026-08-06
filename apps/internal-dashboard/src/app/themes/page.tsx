import { AppShell } from "@/components/app-shell";
import { ThemesEditor } from "@/components/themes-editor";

export default function ThemesPage() {
  return (
    <AppShell
      title="Themes"
      description="The day-of-week map that biases what gets promoted, and the default shape of each day's post."
    >
      <ThemesEditor />
    </AppShell>
  );
}
