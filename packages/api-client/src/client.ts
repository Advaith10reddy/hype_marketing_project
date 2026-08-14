/**
 * The only place in the frontend that talks HTTP to the backend (CONVENTIONS.md § Frontend).
 *
 * It never holds a secret: the caller supplies a `getToken` that returns the access token minted by
 * `POST /auth/login`. Platform credentials and provider API keys stay server-side, always.
 */

import type {
  AIConfiguration,
  AIConfigurationUpdate,
  AnalyticsOverview,
  ApiErrorBody,
  Approval,
  Asset,
  AssetUpdate,
  AuditEntry,
  LoginResponse,
  Campaign,
  CampaignGoal,
  CampaignPromptResponse,
  CommentRead,
  CommentReply,
  CommentSummary,
  CorrelationEntry,
  DraftEdit,
  EngagementPoint,
  LearningOverview,
  LinkClickSummary,
  PromoSummaryEntry,
  RollupEntry,
  ScoringAdjustment,
  ThemePerformance,
  WhatsWorking,
  EventRefreshResult,
  HealthResponse,
  Holiday,
  IngestionRun,
  IngestionDeleteResult,
  IngestionRunResult,
  LocalEvent,
  MeResponse,
  Page,
  PlatformAccount,
  PlatformAccountUpdate,
  PostDraft,
  PostType,
  ProductImportResult,
  ProductCategory,
  PublishJob,
  ProductListItem,
  ProductNeedingAsset,
  ReadyResponse,
  Theme,
  ThemeUpdate,
  VideoCategory,
} from "./types";

export class ApiError extends Error {
  readonly status: number;
  readonly code: string;
  readonly detail?: unknown;
  readonly requestId?: string;

  constructor(
    status: number,
    body: Partial<ApiErrorBody["error"]> | undefined,
    requestId?: string,
  ) {
    super(body?.message ?? `Request failed with status ${status}`);
    this.name = "ApiError";
    this.status = status;
    this.code = body?.code ?? "unknown_error";
    this.detail = body?.detail;
    this.requestId = requestId;
  }

  /** True when the caller is signed in but not allowed — worth a different message than a 401. */
  get isForbidden(): boolean {
    return this.status === 403;
  }

  get isUnauthenticated(): boolean {
    return this.status === 401;
  }
}

export type TokenProvider = () => Promise<string | null | undefined> | string | null | undefined;

export interface ApiClientOptions {
  baseUrl: string;
  getToken?: TokenProvider;
  /**
   * Called once for every 401 the backend returns, before the `ApiError` is thrown.
   *
   * Centralised here on purpose: an expired token would otherwise have to be handled at every one of
   * the ~60 call sites below, and the one that got forgotten is the one that strands a user on a
   * broken page. Callers still receive the error — this is a side channel, not a substitute.
   */
  onUnauthorized?: () => void;
  /** Injectable for tests and for React Server Components that pass a patched fetch. */
  fetchImpl?: typeof fetch;
}

export interface RequestOptions extends Omit<RequestInit, "body"> {
  body?: unknown;
  signal?: AbortSignal;
  /**
   * Skip the Authorization header and the 401 hook. Only for the endpoints that establish a session:
   * signing in while holding a stale token must not send it, and a failed sign-in must not be
   * mistaken for an expired session and trigger a redirect loop.
   */
  anonymous?: boolean;
}

export interface ProductQuery {
  search?: string;
  category?: string;
  brand?: string;
  active?: boolean;
  stock_band?: string;
  mover_class?: string;
  limit?: number;
  offset?: number;
}

export interface AssetQuery {
  product_id?: string;
  rights_status?: string;
  source?: string;
  asset_type?: string;
  unassigned?: boolean;
  limit?: number;
  offset?: number;
}

function queryString(params: Record<string, unknown>): string {
  const search = new URLSearchParams();
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      search.set(key, String(value));
    }
  }
  const encoded = search.toString();
  return encoded ? `?${encoded}` : "";
}

export function createApiClient(options: ApiClientOptions) {
  const baseUrl = options.baseUrl.replace(/\/$/, "");
  const doFetch = options.fetchImpl ?? fetch;

  async function request<T>(path: string, init: RequestOptions = {}): Promise<T> {
    const { anonymous, ...requestInit } = init;
    const token = anonymous ? undefined : await options.getToken?.();
    const headers = new Headers(requestInit.headers);
    headers.set("Accept", "application/json");
    if (token) headers.set("Authorization", `Bearer ${token}`);
    if (requestInit.body !== undefined) headers.set("Content-Type", "application/json");

    const response = await doFetch(`${baseUrl}${path}`, {
      ...requestInit,
      headers,
      body: requestInit.body === undefined ? undefined : JSON.stringify(requestInit.body),
    });

    const requestId = response.headers.get("X-Request-ID") ?? undefined;

    if (!response.ok) {
      let body: Partial<ApiErrorBody["error"]> | undefined;
      try {
        body = ((await response.json()) as ApiErrorBody).error;
      } catch {
        // Non-JSON failure (a proxy, a cold start) — the status is all we have.
      }
      if (response.status === 401 && !anonymous) options.onUnauthorized?.();
      throw new ApiError(response.status, body, requestId);
    }

    if (response.status === 204) return undefined as T;
    return (await response.json()) as T;
  }

  /** Multipart upload. The browser sets the boundary, so Content-Type must not be forced here. */
  async function upload<T>(path: string, form: FormData): Promise<T> {
    const token = await options.getToken?.();
    const headers = new Headers({ Accept: "application/json" });
    if (token) headers.set("Authorization", `Bearer ${token}`);

    const response = await doFetch(`${baseUrl}${path}`, { method: "POST", headers, body: form });
    const requestId = response.headers.get("X-Request-ID") ?? undefined;

    if (!response.ok) {
      let body: Partial<ApiErrorBody["error"]> | undefined;
      try {
        body = ((await response.json()) as ApiErrorBody).error;
      } catch {
        // Non-JSON failure — the status is all we have.
      }
      if (response.status === 401) options.onUnauthorized?.();
      throw new ApiError(response.status, body, requestId);
    }
    return (await response.json()) as T;
  }

  return {
    request,
    upload,

    // --- Authentication ---
    /**
     * Exchange an email and password for an access token.
     *
     * Unauthenticated by definition, so it deliberately does not run `getToken` — signing in while
     * holding a stale token must not send that token along.
     */
    login: (email: string, password: string) =>
      request<LoginResponse>("/auth/login", {
        method: "POST",
        body: { email, password },
        anonymous: true,
      }),
    /**
     * Access tokens are stateless: the real sign-out is the caller discarding its token. This tells
     * the backend anyway, so that adding server-side revocation later needs no frontend change.
     */
    logout: () => request<{ status: string }>("/auth/logout", { method: "POST", anonymous: true }),

    /** The authenticated principal: role and organization, resolved server-side from the database. */
    getMe: (signal?: AbortSignal) => request<MeResponse>("/me", { signal }),
    getHealth: (signal?: AbortSignal) => request<HealthResponse>("/healthz", { signal }),
    getReadiness: (signal?: AbortSignal) => request<ReadyResponse>("/readyz", { signal }),

    // --- AI provider configuration ---
    getAIConfiguration: (signal?: AbortSignal) =>
      request<AIConfiguration>("/ai-configuration", { signal }),
    updateAIConfiguration: (body: AIConfigurationUpdate) =>
      request<AIConfiguration>("/ai-configuration", { method: "PUT", body }),

    // --- Catalog ---
    listProducts: (query: ProductQuery = {}, signal?: AbortSignal) =>
      request<Page<ProductListItem>>(`/products${queryString({ ...query })}`, { signal }),
    importProductsCsv: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return upload<ProductImportResult>("/products/import-csv", form);
    },

    // --- Ingestion ---
    listIngestionRuns: (limit = 25, signal?: AbortSignal) =>
      request<Page<IngestionRun>>(`/ingestion/runs${queryString({ limit })}`, { signal }),
    deleteIngestionRun: (runId: string) =>
      request<IngestionDeleteResult>(`/ingestion/runs/${runId}`, { method: "DELETE" }),
    uploadInventoryCsv: (file: File) => {
      const form = new FormData();
      form.append("file", file);
      return upload<IngestionRunResult>("/ingestion/inventory", form);
    },
    uploadSalesCsv: (file: File, period?: { start: string; end: string }) => {
      const form = new FormData();
      form.append("file", file);
      if (period) {
        form.append("period_start", period.start);
        form.append("period_end", period.end);
      }
      return upload<IngestionRunResult>("/ingestion/sales", form);
    },

    // --- Calendars ---
    listThemes: (signal?: AbortSignal) => request<Theme[]>("/themes", { signal }),
    updateTheme: (themeId: string, body: ThemeUpdate) =>
      request<Theme>(`/themes/${themeId}`, { method: "PATCH", body }),
    listHolidays: (params: { start?: string; end?: string } = {}, signal?: AbortSignal) =>
      request<Holiday[]>(`/holidays${queryString({ ...params })}`, { signal }),
    seedHolidays: () => request<unknown>("/holidays/seed", { method: "POST" }),
    listEvents: (params: { start?: string; end?: string } = {}, signal?: AbortSignal) =>
      request<LocalEvent[]>(`/events${queryString({ ...params })}`, { signal }),
    refreshEvents: () => request<EventRefreshResult>("/events/refresh", { method: "POST" }),

    // --- Drafts & approvals ---
    listDrafts: (
      query: { status?: string; target_date?: string; campaign_id?: string; limit?: number } = {},
      signal?: AbortSignal,
    ) => request<Page<PostDraft>>(`/post-drafts${queryString({ ...query })}`, { signal }),
    getDraft: (draftId: string, signal?: AbortSignal) =>
      request<PostDraft>(`/post-drafts/${draftId}`, { signal }),
    generateDraft: (body: {
      target_date: string;
      product_id?: string;
      post_type?: PostType;
      operator_brief?: string;
      focus_category?: ProductCategory;
      campaign_goal?: CampaignGoal;
      video_category?: VideoCategory;
    }) => request<PostDraft>("/post-drafts/generate", { method: "POST", body }),
    generateDraftArtwork: (draftId: string) =>
      request<PostDraft>(`/post-drafts/${draftId}/generate-artwork`, { method: "POST" }),
    generateDraftVideo: (draftId: string) =>
      request<PostDraft>(`/post-drafts/${draftId}/generate-video`, { method: "POST" }),
    checkCompliance: (draftId: string) =>
      request<{ compliance_status: string; report: unknown }>(
        `/post-drafts/${draftId}/check-compliance`,
        { method: "POST" },
      ),
    submitDraft: (draftId: string) =>
      request<PostDraft>(`/post-drafts/${draftId}/submit`, { method: "POST" }),
    approveDraft: (draftId: string, body: { scheduled_for?: string } = {}) =>
      request<PostDraft>(`/post-drafts/${draftId}/approve`, { method: "POST", body }),
    rejectDraft: (draftId: string, feedback?: string) =>
      request<PostDraft>(`/post-drafts/${draftId}/reject`, {
        method: "POST",
        body: { feedback },
      }),
    requestChanges: (draftId: string, feedback: string) =>
      request<PostDraft>(`/post-drafts/${draftId}/request-changes`, {
        method: "POST",
        body: { feedback },
      }),
    editDraft: (draftId: string, body: DraftEdit) =>
      request<PostDraft>(`/post-drafts/${draftId}`, { method: "PATCH", body }),
    regenerateDraft: (draftId: string, feedback: string) =>
      request<PostDraft>(`/post-drafts/${draftId}/regenerate`, {
        method: "POST",
        body: { feedback },
      }),
    scheduleIntent: (draftId: string, scheduledFor: string) =>
      request<PostDraft>(`/post-drafts/${draftId}/schedule-intent`, {
        method: "POST",
        body: { scheduled_for: scheduledFor },
      }),
    listDraftApprovals: (draftId: string, signal?: AbortSignal) =>
      request<Approval[]>(`/post-drafts/${draftId}/approvals`, { signal }),

    // --- Campaigns ---
    listCampaigns: (signal?: AbortSignal) => request<Page<Campaign>>("/campaigns", { signal }),
    promptCampaign: (body: {
      name: string;
      prompt_text: string;
      post_count: number;
      focus_category?: string;
      post_type?: PostType;
      starts_on?: string;
    }) => request<CampaignPromptResponse>("/campaigns/prompt", { method: "POST", body }),

    // --- Publishing ---
    publishNow: (draftId: string, scheduledFor?: string) =>
      request<{ draft_id: string; job_ids: string[]; platforms: string[] }>(
        `/post-drafts/${draftId}/publish-now`,
        { method: "POST", body: { scheduled_for: scheduledFor ?? null } },
      ),
    listPublishJobs: (query: { status?: string; limit?: number } = {}, signal?: AbortSignal) =>
      request<Page<PublishJob>>(`/publish-jobs${queryString({ ...query })}`, { signal }),
    retryPublishJob: (jobId: string) =>
      request<PublishJob>(`/publish-jobs/${jobId}/retry`, { method: "POST" }),
    cancelPublishJob: (jobId: string) =>
      request<PublishJob>(`/publish-jobs/${jobId}/cancel`, { method: "POST" }),
    listPlatformAccounts: (signal?: AbortSignal) =>
      request<PlatformAccount[]>("/platform-accounts", { signal }),
    updatePlatformAccount: (accountId: string, body: PlatformAccountUpdate) =>
      request<PlatformAccount>(`/platform-accounts/${accountId}`, { method: "PATCH", body }),

    // --- Analytics (client dashboard) ---
    getAnalyticsOverview: (days = 30, signal?: AbortSignal) =>
      request<AnalyticsOverview>(`/analytics/overview${queryString({ days })}`, { signal }),
    getEngagement: (days = 30, signal?: AbortSignal) =>
      request<EngagementPoint[]>(`/analytics/engagement${queryString({ days })}`, { signal }),
    getThemePerformance: (days = 90, signal?: AbortSignal) =>
      request<ThemePerformance[]>(`/analytics/themes${queryString({ days })}`, { signal }),
    getCommentSummary: (days = 30, signal?: AbortSignal) =>
      request<CommentSummary>(`/comments/summary${queryString({ days })}`, { signal }),
    listCommentFeed: (
      query: { sentiment?: string; intent?: string; needs_reply?: boolean; limit?: number } = {},
      signal?: AbortSignal,
    ) => request<Page<CommentRead>>(`/comments${queryString({ ...query })}`, { signal }),
    getPromoAttribution: (signal?: AbortSignal) =>
      request<PromoSummaryEntry[]>("/attribution/promo", { signal }),
    getCorrelation: (signal?: AbortSignal) =>
      request<CorrelationEntry[]>("/attribution/correlation", { signal }),
    getLinkClicks: (signal?: AbortSignal) =>
      request<LinkClickSummary[]>("/attribution/links", { signal }),

    // --- Performance & learning (Phase 6) ---
    getRollups: (dimension?: string, signal?: AbortSignal) =>
      request<RollupEntry[]>(`/performance/rollups${queryString({ dimension })}`, { signal }),
    getWhatsWorking: (signal?: AbortSignal) =>
      request<WhatsWorking>("/performance/whats-working", { signal }),
    getLearning: (signal?: AbortSignal) =>
      request<LearningOverview>("/optimization/learning", { signal }),
    getScoringAdjustments: (signal?: AbortSignal) =>
      request<ScoringAdjustment[]>("/optimization/scoring-adjustments", { signal }),
    setAdjustmentEnabled: (adjustmentId: string, enabled: boolean) =>
      request<ScoringAdjustment>(`/optimization/scoring-adjustments/${adjustmentId}`, {
        method: "PATCH",
        body: { enabled },
      }),

    // --- Comment replies (Phase 6) ---
    suggestReply: (commentId: string, regenerate = false) =>
      request<CommentReply>(`/comments/${commentId}/suggest-reply${queryString({ regenerate })}`, {
        method: "POST",
      }),
    listCommentReplies: (commentId: string, signal?: AbortSignal) =>
      request<CommentReply[]>(`/comments/${commentId}/replies`, { signal }),
    listReplies: (
      query: { reply_status?: string; limit?: number; offset?: number } = {},
      signal?: AbortSignal,
    ) => request<Page<CommentReply>>(`/replies${queryString({ ...query })}`, { signal }),
    /** The only call that puts a reply in public. Compliance re-runs server-side before it sends. */
    sendReply: (replyId: string, text?: string) =>
      request<CommentReply>(`/replies/${replyId}/send`, {
        method: "POST",
        body: { text: text ?? null },
      }),
    rejectReply: (replyId: string, notes?: string) =>
      request<CommentReply>(`/replies/${replyId}/reject`, {
        method: "POST",
        body: { notes: notes ?? null },
      }),

    // --- Audit ---
    listAuditLog: (limit = 100, signal?: AbortSignal) =>
      request<Page<AuditEntry>>(`/audit-log${queryString({ limit })}`, { signal }),

    // --- Assets ---
    listAssets: (query: AssetQuery = {}, signal?: AbortSignal) =>
      request<Page<Asset>>(`/assets${queryString({ ...query })}`, { signal }),
    uploadAsset: (file: File, fields: Record<string, string> = {}) => {
      const form = new FormData();
      form.append("file", file);
      for (const [key, value] of Object.entries(fields)) form.append(key, value);
      return upload<Asset>("/assets/upload", form);
    },
    updateAsset: (assetId: string, body: AssetUpdate) =>
      request<Asset>(`/assets/${assetId}`, { method: "PATCH", body }),
    listProductsNeedingImages: (signal?: AbortSignal) =>
      request<ProductNeedingAsset[]>("/assets/needs-image", { signal }),
  };
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** Stable query keys so TanStack Query caches (and invalidations) line up across both apps. */
export const queryKeys = {
  me: ["me"] as const,
  health: ["health"] as const,
  products: (query: ProductQuery = {}) => ["products", query] as const,
  ingestionRuns: ["ingestion", "runs"] as const,
  themes: ["themes"] as const,
  holidays: (params: Record<string, unknown> = {}) => ["holidays", params] as const,
  events: (params: Record<string, unknown> = {}) => ["events", params] as const,
  assets: (query: AssetQuery = {}) => ["assets", query] as const,
  needsImage: ["assets", "needs-image"] as const,
  drafts: (query: Record<string, unknown> = {}) => ["post-drafts", query] as const,
  draft: (draftId: string) => ["post-drafts", draftId] as const,
  draftApprovals: (draftId: string) => ["post-drafts", draftId, "approvals"] as const,
  campaigns: ["campaigns"] as const,
  auditLog: ["audit-log"] as const,
  publishJobs: (query: Record<string, unknown> = {}) => ["publish-jobs", query] as const,
  platformAccounts: ["platform-accounts"] as const,
  analyticsOverview: (days: number) => ["analytics", "overview", days] as const,
  engagement: (days: number) => ["analytics", "engagement", days] as const,
  themePerformance: (days: number) => ["analytics", "themes", days] as const,
  commentSummary: (days: number) => ["comments", "summary", days] as const,
  commentFeed: (query: Record<string, unknown> = {}) => ["comments", query] as const,
  promoAttribution: ["attribution", "promo"] as const,
  correlation: ["attribution", "correlation"] as const,
  linkClicks: ["attribution", "links"] as const,
  rollups: (dimension?: string) => ["performance", "rollups", dimension ?? "all"] as const,
  whatsWorking: ["performance", "whats-working"] as const,
  learning: ["optimization", "learning"] as const,
  scoringAdjustments: ["optimization", "scoring-adjustments"] as const,
  replies: (query: Record<string, unknown> = {}) => ["replies", query] as const,
  commentReplies: (commentId: string) => ["comments", commentId, "replies"] as const,
};
