import { AppShell } from "@/components/app-shell";
import { AssetLibrary } from "@/components/asset-library";

export default function AssetsPage() {
  return (
    <AppShell
      title="Asset library"
      description="Images and video available to posts. Only assets you have explicitly cleared can ever be published."
    >
      <AssetLibrary />
    </AppShell>
  );
}
