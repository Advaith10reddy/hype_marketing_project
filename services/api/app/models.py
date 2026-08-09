"""Import every model in one place.

Alembic, the seed scripts, and the test fixtures all need the full mapper registry populated; importing
this module is how they get it. Each new phase adds its models here.
"""

from __future__ import annotations

from app.core.db import Base
from app.modules.analytics.models import (
    Comment,
    CommentIntent,
    FollowerSnapshot,
    LinkClick,
    PostInsight,
    PromoCode,
    PromoRedemption,
    Sentiment,
    ShortLink,
)
from app.modules.approvals.models import (
    Approval,
    ApprovalDecision,
    ApprovalStage,
    FeedbackSignal,
    GenerationFeedback,
)
from app.modules.assets.models import (
    Asset,
    AssetSource,
    AssetType,
    RightsStatus,
)
from app.modules.audit.models import AuditAction, AuditLog
from app.modules.calendars.models import EventSource, Holiday, LocalEvent, Theme
from app.modules.catalog.models import Product, ProductCategory
from app.modules.decisioning.models import DecisionRun, DecisionRunStatus
from app.modules.generation.enums import EngagementType, PostType
from app.modules.generation.models import (
    Campaign,
    CampaignOrigin,
    CampaignStatus,
    ComplianceStatus,
    DraftOrigin,
    DraftStatus,
    PostDraft,
)
from app.modules.ingestion.models import (
    IngestionKind,
    IngestionRun,
    IngestionSource,
    IngestionStatus,
    InventorySnapshot,
    SalesRecord,
)
from app.modules.integrations.models import (
    AIConfiguration,
    ConfiguredAIProvider,
    ExternalService,
    Platform,
    PlatformAccount,
    PlatformAccountStatus,
    PlatformApiCall,
    PlatformCredential,
    TokenType,
)
from app.modules.optimization.models import (
    CommentReply,
    PerformanceRollup,
    PromptRefinement,
    ReplyStatus,
    RollupDimension,
    ScoringAdjustment,
)
from app.modules.organizations.models import Organization, OrganizationStatus, OrgSettings
from app.modules.publishing.models import (
    MediaUpload,
    PublishJob,
    PublishJobStatus,
    PublishMode,
)
from app.modules.users.models import User, UserRole

__all__ = [
    "AIConfiguration",
    "Approval",
    "ApprovalDecision",
    "ApprovalStage",
    "Asset",
    "AssetSource",
    "AssetType",
    "AuditAction",
    "AuditLog",
    "Base",
    "Campaign",
    "CampaignOrigin",
    "CampaignStatus",
    "Comment",
    "CommentIntent",
    "CommentReply",
    "ComplianceStatus",
    "ConfiguredAIProvider",
    "DecisionRun",
    "DecisionRunStatus",
    "DraftOrigin",
    "DraftStatus",
    "EngagementType",
    "EventSource",
    "ExternalService",
    "FeedbackSignal",
    "FollowerSnapshot",
    "GenerationFeedback",
    "Holiday",
    "IngestionKind",
    "IngestionRun",
    "IngestionSource",
    "IngestionStatus",
    "InventorySnapshot",
    "LinkClick",
    "LocalEvent",
    "MediaUpload",
    "OrgSettings",
    "Organization",
    "OrganizationStatus",
    "PerformanceRollup",
    "Platform",
    "PlatformAccount",
    "PlatformAccountStatus",
    "PlatformApiCall",
    "PlatformCredential",
    "PostDraft",
    "PostInsight",
    "PostType",
    "Product",
    "ProductCategory",
    "PromoCode",
    "PromoRedemption",
    "PromptRefinement",
    "PublishJob",
    "PublishJobStatus",
    "PublishMode",
    "ReplyStatus",
    "RightsStatus",
    "RollupDimension",
    "SalesRecord",
    "ScoringAdjustment",
    "Sentiment",
    "ShortLink",
    "Theme",
    "TokenType",
    "User",
    "UserRole",
]
