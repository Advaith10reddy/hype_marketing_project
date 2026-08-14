"use client";

import type {
  CampaignGoal,
  ComplianceReport,
  PostDraft,
  PostType,
  ProductCategory,
  VideoCategory,
} from "@pourcast/api-client";
import { queryKeys } from "@pourcast/api-client";
import {
  ActionBar,
  Alert,
  Badge,
  Button,
  Card,
  CardContent,
  CardHeader,
  CardTitle,
  EmptyState,
  Field,
  Input,
  Select,
  Skeleton,
  Tabs,
  Textarea,
  Toolbar,
  ToolbarSpacer,
} from "@pourcast/ui";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";

import { useApiClient } from "@/lib/api";

import { CompliancePanel } from "./compliance-panel";
import { PlatformPreview } from "./platform-preview";
import { QueryError } from "./query-error";

const REVIEW_STATUSES = ["draft", "pending_dev_review", "pending_client_review"];

/** Not draft status — what the reviewer has to *do*. Status is shown on each card already. */
type QueueFilter = "all" | "blocked" | "ready" | "no_media";

const POST_TYPE_OPTIONS: Array<{ value: PostType; label: string }> = [
  { value: "single_image", label: "Single image post" },
  { value: "carousel", label: "Carousel" },
  { value: "reel", label: "Reel" },
  { value: "story", label: "Story" },
  { value: "video", label: "Video" },
];

const CATEGORY_OPTIONS: Array<{ value: ProductCategory; label: string }> = [
  { value: "wine", label: "Wine" },
  { value: "whiskey", label: "Whiskey" },
  { value: "brandy", label: "Brandy" },
  { value: "tequila", label: "Tequila" },
  { value: "mezcal", label: "Mezcal" },
  { value: "vodka", label: "Vodka" },
  { value: "beer", label: "Beer" },
  { value: "cider", label: "Cider" },
  { value: "rum", label: "Rum" },
  { value: "gin", label: "Gin" },
  { value: "liqueur", label: "Liqueur" },
  { value: "sake_and_soju", label: "Sake & Soju" },
  { value: "ready_to_drink", label: "Ready to Drink" },
  { value: "vermouth", label: "Vermouth" },
  { value: "moonshine", label: "Moonshine" },
];

const GOAL_OPTIONS: Array<{ value: CampaignGoal; label: string }> = [
  { value: "auto", label: "Auto - balanced opportunity" },
  { value: "maximize_profit", label: "Maximize profit" },
  { value: "move_overstock", label: "Move overstock" },
  { value: "revive_slow_sellers", label: "Revive slow sellers" },
  { value: "promote_fast_sellers", label: "Promote fast sellers" },
  { value: "holiday_campaign", label: "Holiday campaign" },
  { value: "new_arrival", label: "New arrival" },
];

const VIDEO_CATEGORY_OPTIONS: Array<{ value: VideoCategory; label: string }> = [
  { value: "generic_product", label: "Generic product" },
  { value: "mixology_tutorial", label: "Mixology / tutorial" },
  { value: "asmr_sensory", label: "ASMR / sensory" },
  { value: "food_occasion_pairing", label: "Food & occasion pairing" },
  { value: "tasting_educational", label: "Tasting / educational" },
  { value: "bartender_spotlight", label: "Bartender spotlight" },
];

interface RankedProduct {
  product_id?: string;
  sku?: string;
  name?: string;
  category?: string;
  score?: number;
  confidence?: string;
  reasons?: string[];
  metrics?: Record<string, unknown>;
}

interface DraftDecision {
  campaign_goal?: string;
  requested_category?: string | null;
  selected_category?: string | null;
  category_selection_mode?: string;
  confidence?: string;
  confidence_score?: number;
  alternatives?: RankedProduct[];
}

interface CreativeStatus {
  status?: string;
  sku?: string;
  expected_filename?: string;
  message?: string;
  render_mode?: string;
  director_fallback?: boolean;
  direction?: {
    concept_title?: string;
    archetype?: string;
    mood?: string;
    palette?: string[];
    visual_story?: string;
    holiday_connection?: string;
    category_connection?: string;
  };
  slides?: Array<{ index?: number; beat?: string; asset_id?: string }>;
}

export function ApprovalQueue() {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [notice, setNotice] = useState<string | null>(null);
  const [targetDate, setTargetDate] = useState(() => new Date().toISOString().slice(0, 10));
  const [postType, setPostType] = useState<PostType | "auto">("auto");
  const [category, setCategory] = useState<ProductCategory | "auto">("auto");
  const [campaignGoal, setCampaignGoal] = useState<CampaignGoal>("auto");
  const [videoCategory, setVideoCategory] = useState<VideoCategory | "auto">("auto");
  // Blocked is the default view. An operator opening the queue is here to unblock things; the ones
  // that already pass need no attention until someone chooses to approve them.
  const [filter, setFilter] = useState<QueueFilter>("blocked");

  const drafts = useQuery({
    queryKey: queryKeys.drafts({ queue: true }),
    queryFn: async ({ signal }) => {
      // The queue spans several statuses, so fetch each and merge.
      const pages = await Promise.all(
        REVIEW_STATUSES.map((status) => api.listDrafts({ status, limit: 50 }, signal)),
      );
      return pages.flatMap((page) => page.items);
    },
  });

  const invalidate = () => {
    void queryClient.invalidateQueries({ queryKey: ["post-drafts"] });
    void queryClient.invalidateQueries({ queryKey: ["audit-log"] });
  };

  const generate = useMutation({
    mutationFn: () =>
      api.generateDraft({
        target_date: targetDate,
        campaign_goal: campaignGoal,
        ...(postType === "auto" ? {} : { post_type: postType }),
        ...(category === "auto" ? {} : { focus_category: category }),
        ...(videoCategory === "auto" || (postType !== "video" && postType !== "reel")
          ? {}
          : { video_category: videoCategory }),
      }),
    onSuccess: (draft) => {
      setNotice(`Generated a draft for ${draft.target_date}.`);
      invalidate();
    },
    onError: (error: Error) => setNotice(error.message),
  });

  // Filter client-side. The queue is capped at 50 per status, so the whole thing is already in
  // memory — a round trip to narrow a list the browser is holding would only make it feel slower.
  const all = drafts.data ?? [];
  const counts = {
    all: all.length,
    blocked: all.filter((draft) => draft.compliance_status === "failed").length,
    ready: all.filter((draft) => draft.compliance_status === "passed" && !draft.needs_manual_asset)
      .length,
    no_media: all.filter((draft) => draft.needs_manual_asset).length,
  };
  const visible = all.filter((draft) => {
    if (filter === "blocked") return draft.compliance_status === "failed";
    if (filter === "ready")
      return draft.compliance_status === "passed" && !draft.needs_manual_asset;
    if (filter === "no_media") return draft.needs_manual_asset;
    return true;
  });

  return (
    <div className="space-y-6">
      {notice ? <Alert tone="info">{notice}</Alert> : null}

      <Card>
        <CardHeader>
          <CardTitle>Generate a draft</CardTitle>
        </CardHeader>
        <CardContent className="flex flex-wrap items-end gap-3">
          <Field label="Target date" className="w-48">
            <Input
              type="date"
              value={targetDate}
              onChange={(event) => setTargetDate(event.target.value)}
            />
          </Field>
          <Field label="Post format" className="w-52">
            <Select
              value={postType}
              onChange={(event) => setPostType(event.target.value as PostType | "auto")}
            >
              <option value="auto">Auto</option>
              {POST_TYPE_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Category" className="w-48">
            <Select
              value={category}
              onChange={(event) => setCategory(event.target.value as ProductCategory | "auto")}
            >
              <option value="auto">Auto</option>
              {CATEGORY_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </Field>
          <Field label="Campaign goal" className="w-60">
            <Select
              value={campaignGoal}
              onChange={(event) => setCampaignGoal(event.target.value as CampaignGoal)}
            >
              {GOAL_OPTIONS.map((option) => (
                <option key={option.value} value={option.value}>
                  {option.label}
                </option>
              ))}
            </Select>
          </Field>
          {postType === "video" || postType === "reel" ? (
            <Field label="Video category" className="w-60">
              <Select
                value={videoCategory}
                onChange={(event) =>
                  setVideoCategory(event.target.value as VideoCategory | "auto")
                }
              >
                <option value="auto">Auto</option>
                {VIDEO_CATEGORY_OPTIONS.map((option) => (
                  <option key={option.value} value={option.value}>
                    {option.label}
                  </option>
                ))}
              </Select>
            </Field>
          ) : null}
          <Button onClick={() => generate.mutate()} disabled={generate.isPending}>
            {generate.isPending ? "Generating…" : "Run the engine"}
          </Button>
          <p className="text-xs text-ink-muted">
            Auto uses sales, stock, margin, history, and the holiday calendar. Image availability
            currently limits local image testing to products with matching SKU cutouts. Nothing
            publishes automatically.
          </p>
        </CardContent>
      </Card>

      {drafts.error ? <QueryError error={drafts.error} what="the approval queue" /> : null}

      {drafts.isPending ? (
        <Skeleton className="h-72 w-full" />
      ) : all.length > 0 ? (
        <div className="space-y-4">
          {/* Blocked first, because that is the work. The count on each tab is the whole point:
              the old select control made the operator pick a filter to discover how many there
              were, which is the wrong way round. */}
          <Toolbar>
            <Tabs
              value={filter}
              onChange={(id) => setFilter(id as QueueFilter)}
              items={[
                { id: "blocked", label: "Blocked", count: counts.blocked },
                { id: "ready", label: "Ready to approve", count: counts.ready },
                { id: "no_media", label: "Needs media", count: counts.no_media },
                { id: "all", label: "All", count: counts.all },
              ]}
            />
            <ToolbarSpacer />
            <Button size="sm" variant="ghost" onClick={invalidate}>
              Refresh
            </Button>
          </Toolbar>

          {visible.length > 0 ? (
            visible.map((draft) => (
              <DraftCard key={draft.id} draft={draft} onChanged={invalidate} onNotice={setNotice} />
            ))
          ) : (
            <Card>
              <EmptyState
                title="Nothing in this filter"
                hint="Other drafts are waiting under a different tab."
                action={
                  <Button size="sm" variant="secondary" onClick={() => setFilter("all")}>
                    Show all {counts.all}
                  </Button>
                }
              />
            </Card>
          )}
        </div>
      ) : (
        <Card>
          <EmptyState
            title="Nothing waiting for review"
            hint="Generate a draft above, or wait for the daily run."
          />
        </Card>
      )}
    </div>
  );
}

function DraftCard({
  draft,
  onChanged,
  onNotice,
}: {
  draft: PostDraft;
  onChanged: () => void;
  onNotice: (message: string) => void;
}) {
  const api = useApiClient();
  const queryClient = useQueryClient();
  const [caption, setCaption] = useState(draft.caption);
  const [feedback, setFeedback] = useState("");
  const [editing, setEditing] = useState(false);

  const assets = useQuery({
    queryKey: queryKeys.assets({ limit: 200 }),
    queryFn: ({ signal }) => api.listAssets({ limit: 200 }, signal),
  });

  const assetIds = draft.asset_ids as string[];
  const selectedAssets = assetIds
    .map((assetId) => assets.data?.items.find((asset) => asset.id === assetId))
    .filter((asset) => asset !== undefined);
  // Split by media type rather than by post type: a draft's attachments are the source of truth for
  // what it actually has, and a reel whose clip failed may still be carrying a fallback still.
  const imageUrls = selectedAssets
    .filter((asset) => !String(asset.content_type ?? "").startsWith("video/"))
    .map((asset) => asset.storage_url);
  const videoUrls = selectedAssets
    .filter((asset) => String(asset.content_type ?? "").startsWith("video/"))
    .map((asset) => asset.storage_url);

  const isVideoPost = draft.post_type === "reel" || draft.post_type === "video";
  const generatedArtworkAwaitingReview = selectedAssets.some(
    (asset) => asset.source === "ai_generated" && asset.rights_status !== "cleared",
  );
  const decision = draft.generation_meta?.decision as DraftDecision | undefined;
  const creative = draft.generation_meta?.creative as CreativeStatus | undefined;
  const rankedProducts = Array.isArray(decision?.alternatives) ? decision.alternatives : [];
  const selectedRecommendation = rankedProducts.find(
    (candidate) => candidate.product_id === draft.product_id,
  );
  const missingCutout = creative?.status === "cutout_not_found";

  const report = draft.compliance_report as unknown as ComplianceReport | undefined;
  const blocking = report?.blocking_failures ?? [];
  const canApprove =
    draft.compliance_status === "passed" && !draft.needs_manual_asset && blocking.length === 0;

  const rawRemovals = draft.generation_meta?.compliance_sanitizer;
  const sanitizerRemovals = Array.isArray(rawRemovals) ? rawRemovals.map(String) : [];

  const run = (label: string, action: () => Promise<unknown>) =>
    action()
      .then(() => {
        onNotice(label);
        onChanged();
      })
      .catch((error: Error) => onNotice(error.message));

  const check = useMutation({
    mutationFn: () => api.checkCompliance(draft.id),
    onSuccess: () => {
      onNotice("Compliance re-checked.");
      onChanged();
    },
  });

  const generateVideo = useMutation({
    mutationFn: () => api.generateDraftVideo(draft.id),
    onSuccess: () => {
      onNotice("Video generated. Watch it end to end, then clear its rights before approving.");
      onChanged();
    },
    // The error surfaces verbatim: "no video model configured" and "the provider timed out" need
    // different actions from the operator, and a generic failure message hides which one happened.
    onError: (error: Error) => onNotice(error.message),
  });

  const clearGeneratedArtwork = useMutation({
    mutationFn: async () => {
      if (selectedAssets.length === 0) {
        throw new Error("The generated artwork is not available yet.");
      }
      await Promise.all(
        selectedAssets
          .filter((asset) => asset.source === "ai_generated")
          .map((asset) => api.updateAsset(asset.id, { rights_status: "cleared" })),
      );
      return api.editDraft(draft.id, { asset_ids: selectedAssets.map((asset) => asset.id) });
    },
    onSuccess: () => {
      onNotice("Artwork cleared and attached. Compliance was re-checked.");
      void queryClient.invalidateQueries({ queryKey: ["assets"] });
      onChanged();
    },
    onError: (error: Error) => onNotice(error.message),
  });

  const retryArtwork = useMutation({
    mutationFn: () => api.generateDraftArtwork(draft.id),
    onSuccess: () => {
      onNotice("Artwork generated for the same commercially selected product.");
      void queryClient.invalidateQueries({ queryKey: ["assets"] });
      onChanged();
    },
    onError: (error: Error) => onNotice(error.message),
  });

  return (
    <Card>
      <CardHeader className="flex flex-wrap items-start justify-between gap-3">
        <div>
          <CardTitle>
            {draft.target_date} · {String(draft.post_type).replace("_", " ")}
          </CardTitle>
          <div className="mt-2 flex flex-wrap gap-1.5">
            <Badge tone={draft.compliance_status === "passed" ? "success" : "danger"}>
              {draft.compliance_status}
            </Badge>
            <Badge>{draft.status.replace(/_/g, " ")}</Badge>
            {draft.engagement_type !== "none" ? (
              <Badge tone="info">{draft.engagement_type.replace("_", " ")}</Badge>
            ) : null}
            {draft.needs_manual_asset ? (
              <Badge tone="warning">
                {generatedArtworkAwaitingReview
                  ? isVideoPost
                    ? "video review"
                    : "artwork review"
                  : isVideoPost
                    ? "needs video"
                    : "needs image"}
              </Badge>
            ) : null}
            <Badge tone="neutral">{draft.origin}</Badge>
          </div>
        </div>
      </CardHeader>

      <CardContent className="grid gap-6 lg:grid-cols-[minmax(0,1fr)_22rem]">
        <div className="space-y-4">
          <PlatformPreview draft={draft} imageUrls={imageUrls} videoUrls={videoUrls} />

          {/* Reels are written without a clip on purpose — a Sora call takes the better part of a
              minute, which is far too long to hold the draft-creation request open. This is where
              the operator asks for one, and where a draft generated before video was configured
              gets filled in rather than thrown away and regenerated. */}
          {isVideoPost ? (
            <div className="flex flex-wrap items-center gap-3 rounded-control border border-line bg-surface-sunken px-3 py-2.5">
              <Button
                size="sm"
                variant={videoUrls.length > 0 ? "secondary" : "primary"}
                loading={generateVideo.isPending}
                onClick={() => generateVideo.mutate()}
              >
                {videoUrls.length > 0 ? "Regenerate video" : "Generate video"}
              </Button>
              <p className="text-xs text-ink-muted">
                {generateVideo.isPending
                  ? "Filming — this takes around two minutes. Leave this page open."
                  : "Cuts a multi-shot vertical video: a hook, two to four beats, and a store end card."}
              </p>
            </div>
          ) : null}

          {missingCutout ? (
            <Alert tone="warning" title="The selected product needs an image">
              <p>
                The engine selected SKU{" "}
                <strong>{creative.sku ?? selectedRecommendation?.sku}</strong> from the commercial
                data and did not replace it with a weaker product. Add a cutout named{" "}
                <strong>{creative.expected_filename ?? "<SKU>.png"}</strong> to the configured image
                folder, then retry only the artwork step.
              </p>
              <Button
                className="mt-3"
                size="sm"
                disabled={retryArtwork.isPending}
                onClick={() => retryArtwork.mutate()}
              >
                {retryArtwork.isPending ? "Generating artwork..." : "Retry artwork"}
              </Button>
            </Alert>
          ) : null}

          {generatedArtworkAwaitingReview ? (
            <Alert
              tone="warning"
              title={isVideoPost ? "Review the generated video" : "Review the generated artwork"}
            >
              <p className="mb-3">
                {isVideoPost
                  ? "Watch every beat for bottle and label drift, then check the captions and disclaimer. Clearing it makes this exact video eligible for the normal compliance and approval flow."
                  : "Check the bottle, headline, price, seasonal styling, and disclaimer. Clearing it makes this exact image eligible for the normal compliance and approval flow."}
              </p>
              <div className="flex flex-wrap gap-2">
                <Button
                  size="sm"
                  disabled={
                    clearGeneratedArtwork.isPending ||
                    retryArtwork.isPending ||
                    generateVideo.isPending
                  }
                  onClick={() => clearGeneratedArtwork.mutate()}
                >
                  {clearGeneratedArtwork.isPending
                    ? "Clearing..."
                    : isVideoPost
                      ? "Clear video for use"
                      : "Clear artwork for use"}
                </Button>
                <Button
                  size="sm"
                  variant="secondary"
                  disabled={
                    clearGeneratedArtwork.isPending ||
                    retryArtwork.isPending ||
                    generateVideo.isPending
                  }
                  onClick={() =>
                    isVideoPost ? generateVideo.mutate() : retryArtwork.mutate()
                  }
                >
                  {retryArtwork.isPending || generateVideo.isPending
                    ? "Generating..."
                    : isVideoPost
                      ? "Regenerate video"
                      : "Regenerate creative"}
                </Button>
              </div>
            </Alert>
          ) : null}

          {typeof draft.generation_meta?.decision_rationale === "string" ? (
            <p className="rounded-control bg-surface-sunken p-3 text-xs text-ink-muted">
              <span className="font-semibold">Why this bottle: </span>
              {String(draft.generation_meta.decision_rationale)}
            </p>
          ) : null}

          {creative?.direction ? (
            <div className="space-y-3 rounded-control border border-line p-4 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold">Creative direction</span>
                {creative.direction.archetype ? (
                  <Badge tone="info">{formatLabel(creative.direction.archetype)}</Badge>
                ) : null}
                {creative.slides && creative.slides.length > 1 ? (
                  <Badge tone="neutral">{creative.slides.length} designed frames</Badge>
                ) : null}
                {creative.director_fallback ? (
                  <Badge tone="warning">fallback direction</Badge>
                ) : null}
              </div>
              <div>
                <p className="font-medium">{creative.direction.concept_title}</p>
                {creative.direction.visual_story ? (
                  <p className="mt-1 text-xs text-ink-muted">{creative.direction.visual_story}</p>
                ) : null}
              </div>
              {creative.direction.palette && creative.direction.palette.length > 0 ? (
                <div className="flex items-center gap-2">
                  <span className="text-xs text-ink-muted">Bottle-led palette</span>
                  {creative.direction.palette.map((color) => (
                    <span
                      key={color}
                      className="h-5 w-5 rounded-full border border-white shadow ring-1 ring-line-strong"
                      style={{ backgroundColor: color }}
                      title={color}
                    />
                  ))}
                </div>
              ) : null}
              <div className="grid gap-2 text-xs text-ink-muted sm:grid-cols-2">
                {creative.direction.holiday_connection ? (
                  <p>
                    <span className="font-medium text-ink">Occasion: </span>
                    {creative.direction.holiday_connection}
                  </p>
                ) : null}
                {creative.direction.category_connection ? (
                  <p>
                    <span className="font-medium text-ink">Category: </span>
                    {creative.direction.category_connection}
                  </p>
                ) : null}
              </div>
              {creative.slides && creative.slides.length > 1 ? (
                <ol className="flex flex-wrap gap-2 text-xs text-ink-muted">
                  {creative.slides.map((slide, index) => (
                    <li key={slide.asset_id ?? index}>
                      {slide.index ?? index + 1}. {slide.beat ?? "campaign frame"}
                    </li>
                  ))}
                </ol>
              ) : null}
            </div>
          ) : null}

          {decision ? (
            <div className="space-y-3 rounded-control border border-line p-4 text-sm">
              <div className="flex flex-wrap items-center gap-2">
                <span className="font-semibold">Commercial decision</span>
                {decision.selected_category ? (
                  <Badge tone="info">{decision.selected_category}</Badge>
                ) : null}
                <Badge tone="neutral">{formatLabel(decision.campaign_goal ?? "auto")}</Badge>
                <Badge tone={decision.confidence === "high" ? "success" : "warning"}>
                  {decision.confidence ?? "low"} confidence
                </Badge>
              </div>

              {selectedRecommendation?.metrics ? (
                <div className="grid grid-cols-2 gap-2 text-xs text-ink-muted sm:grid-cols-4">
                  <Metric label="Stock" value={selectedRecommendation.metrics.stock_on_hand} />
                  <Metric
                    label="30-day sales"
                    value={selectedRecommendation.metrics.units_sold_30d}
                  />
                  <Metric
                    label="Days of cover"
                    value={selectedRecommendation.metrics.days_of_cover}
                  />
                  <Metric
                    label="Unit margin"
                    value={selectedRecommendation.metrics.unit_margin}
                    money
                  />
                </div>
              ) : null}

              {rankedProducts.length > 0 ? (
                <details>
                  <summary className="cursor-pointer text-xs font-medium text-ink">
                    View the top {rankedProducts.length} product recommendations
                  </summary>
                  <ol className="mt-2 space-y-2 text-xs text-ink-muted">
                    {rankedProducts.map((candidate, index) => (
                      <li key={candidate.product_id ?? candidate.sku ?? index}>
                        <span className="font-medium text-ink">
                          {index + 1}. {candidate.name ?? candidate.sku}
                        </span>{" "}
                        ({candidate.category}, score {candidate.score?.toFixed(2) ?? "-"})
                        {candidate.reasons?.[0] ? ` - ${candidate.reasons[0]}` : ""}
                      </li>
                    ))}
                  </ol>
                </details>
              ) : null}
            </div>
          ) : null}

          {editing ? (
            <div className="space-y-2">
              <Field label="Caption">
                <Textarea
                  value={caption}
                  onChange={(event) => setCaption(event.target.value)}
                  rows={8}
                />
              </Field>
              <div className="flex gap-2">
                <Button
                  size="sm"
                  onClick={() =>
                    run("Saved. Compliance re-checked.", () =>
                      api.editDraft(draft.id, { caption }),
                    ).then(() => setEditing(false))
                  }
                >
                  Save
                </Button>
                <Button size="sm" variant="secondary" onClick={() => setEditing(false)}>
                  Cancel
                </Button>
              </div>
            </div>
          ) : (
            <Button size="sm" variant="secondary" onClick={() => setEditing(true)}>
              Edit caption
            </Button>
          )}
        </div>

        <div className="space-y-4">
          {/* What the generation-time sanitiser had to strip. A silent rewrite of a
              regulated-category post is not acceptable, so the reviewer sees every removal. */}
          {sanitizerRemovals.length > 0 ? (
            <Alert tone="info" title="Copy was cleaned before review">
              <ul className="mt-1 list-disc space-y-0.5 pl-4 text-xs">
                {sanitizerRemovals.map((line) => (
                  <li key={line}>{line}</li>
                ))}
              </ul>
            </Alert>
          ) : null}

          <CompliancePanel report={draft.compliance_report} />

          <div className="space-y-2">
            <Field label="Feedback for a rewrite">
              <Input
                value={feedback}
                onChange={(event) => setFeedback(event.target.value)}
                placeholder="Too formal — make it about the pairing"
              />
            </Field>
            <Button
              size="sm"
              variant="secondary"
              disabled={!feedback.trim()}
              onClick={() =>
                run("Rewritten and re-checked.", () =>
                  api.regenerateDraft(draft.id, feedback),
                ).then(() => setFeedback(""))
              }
            >
              Regenerate with feedback
            </Button>
          </div>

          {/* The decision travels with the reviewer. A draft card is tall — creative preview,
              caption, compliance report, decision rationale — and the buttons used to sit at the
              very bottom, so reading the caption meant scrolling past the thing you were about to
              act on and then scrolling back. */}
          <ActionBar>
            <Button
              size="sm"
              disabled={!canApprove}
              title={canApprove ? undefined : "Blocked by the compliance gate"}
              onClick={() => run("Approved.", () => api.approveDraft(draft.id))}
            >
              Approve
            </Button>
            <Button
              size="sm"
              variant="danger"
              onClick={() => run("Rejected.", () => api.rejectDraft(draft.id, feedback))}
            >
              Reject
            </Button>
            {draft.status === "draft" ? (
              <Button
                size="sm"
                variant="secondary"
                onClick={() => run("Sent to review.", () => api.submitDraft(draft.id))}
              >
                Send to review
              </Button>
            ) : null}
            <Button size="sm" variant="ghost" onClick={() => check.mutate()}>
              Re-check
            </Button>

            {!canApprove ? (
              <p className="w-full text-xs text-danger-ink sm:w-auto">
                {draft.needs_manual_asset
                  ? "Attach a cleared asset before this can be approved."
                  : "Blocked until every compliance check passes. The server enforces this."}
              </p>
            ) : null}
          </ActionBar>
        </div>
      </CardContent>
    </Card>
  );
}

function formatLabel(value: string) {
  return value.replace(/_/g, " ");
}

function Metric({
  label,
  value,
  money = false,
}: {
  label: string;
  value: unknown;
  money?: boolean;
}) {
  const text = value === null || value === undefined || value === "" ? "-" : String(value);
  return (
    <div className="rounded-control bg-surface-sunken p-2">
      <span className="block text-[11px] uppercase tracking-wide">{label}</span>
      <span className="font-semibold text-ink">{money && text !== "-" ? `$${text}` : text}</span>
    </div>
  );
}
