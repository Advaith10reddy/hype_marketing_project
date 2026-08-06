"use client";

import type { Asset, RightsStatus } from "@pourcast/api-client";
import { queryKeys } from "@pourcast/api-client";
import {
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Field,
  Select,
  Skeleton,
} from "@pourcast/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useRef, useState } from "react";

import { useApiClient } from "@/lib/api";

import { QueryError } from "./query-error";

const RIGHTS: RightsStatus[] = ["cleared", "unverified", "internal_only"];
const SOURCES = ["official_brand", "client_shot", "scraped", "ai_generated", "templated"];

const RIGHTS_TONE: Record<RightsStatus, "success" | "warning" | "neutral"> = {
  cleared: "success",
  unverified: "warning",
  internal_only: "neutral",
};

export function AssetLibrary() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const inputRef = useRef<HTMLInputElement>(null);
  const [rights, setRights] = useState("");
  const [source, setSource] = useState("");
  const [uploadSource, setUploadSource] = useState("client_shot");
  const [notice, setNotice] = useState<string | null>(null);

  const query = { rights_status: rights || undefined, source: source || undefined, limit: 60 };

  const assets = useQuery({
    queryKey: queryKeys.assets(query),
    queryFn: ({ signal }) => api.listAssets(query, signal),
  });

  const needsImage = useQuery({
    queryKey: queryKeys.needsImage,
    queryFn: ({ signal }) => api.listProductsNeedingImages(signal),
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["assets"] });
    void queryClient.invalidateQueries({ queryKey: ["products"] });
  };

  const upload = useMutation({
    mutationFn: (file: File) => api.uploadAsset(file, { source: uploadSource }),
    onSuccess: () => {
      setNotice("Uploaded as unverified — clear it before it can be published.");
      invalidate();
    },
    onError: (error: Error) => setNotice(error.message),
  });

  const setRightsStatus = useMutation({
    mutationFn: ({ asset, status }: { asset: Asset; status: RightsStatus }) =>
      api.updateAsset(asset.id, { rights_status: status }),
    onSuccess: invalidate,
  });

  return (
    <div className="grid gap-6">
      <Alert tone="warning" title="Only cleared assets can ever be published">
        Scraped and unverified media is internal reference only. Publishing a scraped brand image
        from a commercial account is a copyright and takedown risk, so the publishing gate refuses
        anything that is not explicitly cleared.
      </Alert>

      {notice ? <Alert tone="info">{notice}</Alert> : null}

      <Card>
        <CardHeader>
          <CardTitle>Upload media</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-3">
          <Field label="Source" className="w-56">
            <Select value={uploadSource} onChange={(event) => setUploadSource(event.target.value)}>
              {SOURCES.map((value) => (
                <option key={value} value={value}>
                  {value.replace("_", " ")}
                </option>
              ))}
            </Select>
          </Field>
          <input
            ref={inputRef}
            type="file"
            accept="image/jpeg,image/png,image/webp,video/mp4"
            className="hidden"
            onChange={(event) => {
              const file = event.target.files?.[0];
              if (file) upload.mutate(file);
              event.target.value = "";
            }}
          />
          <Button onClick={() => inputRef.current?.click()} disabled={upload.isPending}>
            {upload.isPending ? "Uploading…" : "Choose file"}
          </Button>
        </CardContent>
      </Card>

      {needsImage.data && needsImage.data.length > 0 ? (
        <Alert tone="warning" title={`${needsImage.data.length} products have no cleared image`}>
          <p className="mt-1">
            {needsImage.data
              .slice(0, 8)
              .map((product) => product.name)
              .join(", ")}
            {needsImage.data.length > 8 ? ", …" : ""}
          </p>
        </Alert>
      ) : null}

      <div className="flex flex-wrap gap-3">
        <Field label="Rights" className="w-48">
          <Select value={rights} onChange={(event) => setRights(event.target.value)}>
            <option value="">All rights statuses</option>
            {RIGHTS.map((value) => (
              <option key={value} value={value}>
                {value.replace("_", " ")}
              </option>
            ))}
          </Select>
        </Field>
        <Field label="Source" className="w-48">
          <Select value={source} onChange={(event) => setSource(event.target.value)}>
            <option value="">All sources</option>
            {SOURCES.map((value) => (
              <option key={value} value={value}>
                {value.replace("_", " ")}
              </option>
            ))}
          </Select>
        </Field>
      </div>

      {assets.error ? <QueryError error={assets.error} what="assets" /> : null}

      {assets.isPending ? (
        <Skeleton className="h-64 w-full" />
      ) : assets.data && assets.data.items.length > 0 ? (
        <div className="grid gap-4 sm:grid-cols-2 lg:grid-cols-4">
          {assets.data.items.map((asset) => (
            <AssetCard
              key={asset.id}
              asset={asset}
              busy={setRightsStatus.isPending}
              onSetRights={(status) => setRightsStatus.mutate({ asset, status })}
            />
          ))}
        </div>
      ) : (
        <Card>
          <EmptyState title="No assets yet" hint="Upload an image above to start the library." />
        </Card>
      )}
    </div>
  );
}

function AssetCard({
  asset,
  busy,
  onSetRights,
}: {
  asset: Asset;
  busy: boolean;
  onSetRights: (status: RightsStatus) => void;
}) {
  return (
    <Card className="overflow-hidden">
      <div className="aspect-square bg-slate-100 dark:bg-slate-800">
        {asset.type === "image" ? (
          // eslint-disable-next-line @next/next/no-img-element -- media lives on the CDN, not in /public
          <img
            src={asset.thumbnail_url ?? asset.storage_url}
            alt={asset.filename ?? "Asset"}
            className="h-full w-full object-cover"
          />
        ) : (
          <div className="flex h-full items-center justify-center text-sm text-slate-500">
            video
          </div>
        )}
      </div>
      <CardContent className="space-y-2">
        <p className="truncate text-xs text-slate-500" title={asset.filename ?? ""}>
          {asset.filename ?? "—"}
        </p>
        <div className="flex flex-wrap gap-1.5">
          <Badge tone={RIGHTS_TONE[asset.rights_status]}>
            {asset.rights_status.replace("_", " ")}
          </Badge>
          <Badge>{asset.source.replace("_", " ")}</Badge>
        </div>
        {asset.rights_status === "cleared" ? (
          <Button
            size="sm"
            variant="secondary"
            disabled={busy}
            onClick={() => onSetRights("unverified")}
          >
            Un-clear
          </Button>
        ) : (
          <Button size="sm" disabled={busy} onClick={() => onSetRights("cleared")}>
            Mark cleared
          </Button>
        )}
      </CardContent>
    </Card>
  );
}
