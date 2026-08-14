/**
 * Types re-exported from the generated OpenAPI schema.
 *
 * `src/generated/schema.d.ts` is produced by `pnpm --filter @pourcast/api-client generate` from
 * `services/api/openapi.json`. Never hand-edit either file: if the backend changes shape, regenerate,
 * and let the type errors show you every call site that needs attention.
 */

import type { components } from "./generated/schema";

// --- Identity (Phase 0) ---------------------------------------------------
export type MeResponse = components["schemas"]["MeResponse"];
export type LoginRequest = components["schemas"]["LoginRequest"];
export type LoginResponse = components["schemas"]["LoginResponse"];
export type AuthenticatedUser = components["schemas"]["AuthenticatedUser"];
export type OrganizationSummary = components["schemas"]["OrganizationSummary"];
export type UserRole = components["schemas"]["UserRole"];
export type OrganizationStatus = components["schemas"]["OrganizationStatus"];
export type HealthResponse = components["schemas"]["HealthResponse"];
export type ReadyResponse = components["schemas"]["ReadyResponse"];
export type AIConfiguration = components["schemas"]["AIConfigurationRead"];
export type AIConfigurationUpdate = components["schemas"]["AIConfigurationUpdate"];
export type ConfiguredAIProvider = components["schemas"]["ConfiguredAIProvider"];

// --- Catalog (Phase 1) ----------------------------------------------------
export type ProductRead = components["schemas"]["ProductRead"];
export type ProductListItem = components["schemas"]["ProductListItem"];
export type ProductCreate = components["schemas"]["ProductCreate"];
export type ProductUpdate = components["schemas"]["ProductUpdate"];
export type ProductCategory = components["schemas"]["ProductCategory"];
export type ProductSignals = components["schemas"]["ProductSignalsRead"];
export type ProductImportResult = components["schemas"]["ProductImportResult"];
export type StockBand = components["schemas"]["StockBand"];
export type MoverClass = components["schemas"]["MoverClass"];

// --- Ingestion (Phase 1) --------------------------------------------------
export type IngestionRun = components["schemas"]["IngestionRunRead"];
export type IngestionRunResult = components["schemas"]["IngestionRunResult"];
export type IngestionDeleteResult = components["schemas"]["IngestionDeleteResult"];
export type IngestionKind = components["schemas"]["IngestionKind"];
export type IngestionStatus = components["schemas"]["IngestionStatus"];
export type PosAdapterInfo = components["schemas"]["PosAdapterInfo"];

/** One row-level import failure, as stored in `IngestionRun.error_detail`. */
export interface IngestionRowError {
  row: number;
  field: string | null;
  message: string;
  value: string | null;
}

// --- Calendars (Phase 1) --------------------------------------------------
export type Theme = components["schemas"]["ThemeRead"];
export type ThemeUpdate = components["schemas"]["ThemeUpdate"];
export type Holiday = components["schemas"]["HolidayRead"];
export type LocalEvent = components["schemas"]["LocalEventRead"];
export type EventRefreshResult = components["schemas"]["EventRefreshResult"];
export type PostType = components["schemas"]["PostType"];
export type EngagementType = components["schemas"]["EngagementType"];

// --- Assets (Phase 1) -----------------------------------------------------
export type Asset = components["schemas"]["AssetRead"];
export type AssetUpdate = components["schemas"]["AssetUpdate"];
export type AssetSource = components["schemas"]["AssetSource"];
export type AssetType = components["schemas"]["AssetType"];
export type RightsStatus = components["schemas"]["RightsStatus"];
export type ProductNeedingAsset = components["schemas"]["ProductNeedingAsset"];

// --- Generation & approvals (Phases 2-3) ----------------------------------
export type PostDraft = components["schemas"]["PostDraftRead"];
export type DraftStatus = components["schemas"]["DraftStatus"];
export type DraftOrigin = components["schemas"]["DraftOrigin"];
export type ComplianceStatus = components["schemas"]["ComplianceStatus"];
export type DecisionRun = components["schemas"]["DecisionRunRead"];
export type CampaignGoal = components["schemas"]["CampaignGoal"];
export type VideoCategory = components["schemas"]["VideoCategory"];
export type Campaign = components["schemas"]["CampaignRead"];
export type CampaignPromptResponse = components["schemas"]["CampaignPromptResponse"];
export type Approval = components["schemas"]["ApprovalRead"];
export type AuditEntry = components["schemas"]["AuditEntryRead"];
export type AuditAction = components["schemas"]["AuditAction"];
export type DraftEdit = components["schemas"]["DraftEditRequest"];

/** One rule's verdict inside `PostDraft.compliance_report`. */
export interface ComplianceCheck {
  rule: string;
  passed: boolean;
  matched?: string[];
  detail?: string;
  /** Advisory findings are worth a reviewer's attention but never block approval. */
  advisory?: boolean;
}

export interface ComplianceReport {
  checks: ComplianceCheck[];
  overall: "passed" | "failed";
  blocking_failures: string[];
}

/** Human-readable names for the compliance rules, for the reviewer panel. */
export const COMPLIANCE_RULE_LABELS: Record<string, string> = {
  age_responsibility_present: "Age & responsibility line",
  required_hashtags_present: "Required hashtags",
  no_health_claims: "No health claims",
  no_overconsumption: "No overconsumption framing",
  no_minor_appeal: "No appeal to minors",
  no_impaired_activity: "No drink-driving association",
  no_unsupported_claims: "No unsupported claims",
  no_pregnancy_encouragement: "No pregnancy references",
  no_direct_commerce: "No direct sales or DM ordering",
  no_price_in_copy: "No price in the copy",
  purchase_prompt_needs_age_gate: "Purchase prompt needs a 21+ age gate",
  copy_reads_as_ai: "Copy reads as AI-written",
  asset_rights_cleared: "Media rights cleared",
  video_has_motion: "Video has real motion",
  video_audio_is_market_ready: "Video audio is market-ready",
  platform_limits: "Platform limits",
  platform_specific_tiktok: "TikTok risk",
  guess_price_hides_price: "Price hidden for guess-the-price",
};

// --- Publishing (Phase 4) -------------------------------------------------
export type PublishJob = components["schemas"]["PublishJobRead"];
export type PublishJobStatus = components["schemas"]["PublishJobStatus"];
export type PublishMode = components["schemas"]["PublishMode"];
export type PlatformAccount = components["schemas"]["PlatformAccountRead"];
export type PlatformAccountUpdate = components["schemas"]["PlatformAccountUpdate"];
export type Platform = components["schemas"]["Platform"];

// --- Analytics (Phase 5) --------------------------------------------------
export type AnalyticsOverview = components["schemas"]["OverviewResponse"];
export type EngagementPoint = components["schemas"]["EngagementPoint"];
export type ThemePerformance = components["schemas"]["ThemePerformance"];
export type CommentRead = components["schemas"]["CommentRead"];
export type CommentSummary = components["schemas"]["CommentSummaryResponse"];
export type Sentiment = components["schemas"]["Sentiment"];
export type CommentIntent = components["schemas"]["CommentIntent"];
export type PromoSummaryEntry = components["schemas"]["PromoSummaryEntry"];
export type CorrelationEntry = components["schemas"]["CorrelationEntry"];
export type LinkClickSummary = components["schemas"]["LinkClickSummary"];
export type PostInsight = components["schemas"]["PostInsightRead"];

// --- Optimization (Phase 6) -----------------------------------------------
export type RollupEntry = components["schemas"]["RollupEntry"];
export type RollupDimension = components["schemas"]["RollupDimension"];
export type WhatsWorking = components["schemas"]["WhatsWorkingResponse"];
export type ScoringAdjustment = components["schemas"]["AdjustmentEntry"];
export type LearningOverview = components["schemas"]["LearningResponse"];
export type CommentReply = components["schemas"]["ReplyRead"];
export type ReplyStatus = components["schemas"]["ReplyStatus"];

/** One prompt-guidance line, with the reviewer actions behind it. */
export interface PromptGuidanceLine {
  line: string;
  signal: string;
  count: number;
}

/** One week of the approval-without-edits rate — the quality flywheel metric. */
export interface ApprovalTrendPoint {
  week_start: string;
  drafts_reviewed: number;
  approved_without_edits: number;
  rate: string;
}

/** `LearningResponse.feedback`, which the backend returns as an open object. */
export interface FeedbackSummary {
  total_events: number;
  counts: Record<string, number>;
  drafts_reviewed: number;
  drafts_approved_clean: number;
  approval_without_edits_rate: string | null;
  caption_length_target: number | null;
  notes: string[];
}

// --- Shared ---------------------------------------------------------------

/** Offset pagination, matching the backend's `Page[T]`. */
export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

/** The error envelope every backend failure uses: `{ "error": { code, message, detail } }`. */
export interface ApiErrorBody {
  error: {
    code: string;
    message: string;
    detail?: unknown;
  };
}

export const DEV_ROLES = ["dev_admin", "dev_reviewer"] as const satisfies readonly UserRole[];
export const CLIENT_ROLES = [
  "client_admin",
  "client_viewer",
] as const satisfies readonly UserRole[];

/** Only `cleared` media may ever be published — see 03-COMPLIANCE-AND-GUARDRAILS.md. */
export const PUBLISHABLE_RIGHTS_STATUS: RightsStatus = "cleared";

export const WEEKDAY_NAMES = [
  "Monday",
  "Tuesday",
  "Wednesday",
  "Thursday",
  "Friday",
  "Saturday",
  "Sunday",
] as const;
