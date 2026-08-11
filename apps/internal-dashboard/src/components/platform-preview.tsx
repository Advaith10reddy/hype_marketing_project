"use client";

import type { PostDraft } from "@pourcast/api-client";
import { cn } from "@pourcast/ui";

/**
 * How the post will actually look on each platform.
 *
 * The differences are not cosmetic: Instagram truncates the caption after ~125 characters, so a hook
 * buried in line three is invisible; TikTok shows far less. Reviewers need to see what the audience
 * sees, not the raw text.
 */

const IG_VISIBLE_CHARS = 125;
const TIKTOK_VISIBLE_CHARS = 90;

export function PlatformPreview({
  draft,
  imageUrls,
  videoUrls,
}: {
  draft: PostDraft;
  imageUrls?: string[];
  videoUrls?: string[];
}) {
  const platforms = (draft.target_platforms as string[]) ?? [];
  const postType = String(draft.post_type);
  // A reel is expected to carry a clip, so its empty state must say so. Saying "No image attached"
  // on a reel sent the operator looking for an image-generation button that would have refused it.
  const isVideoPost = postType === "reel" || postType === "video";

  const shared = {
    imageUrls,
    videoUrls,
    postType,
    isVideoPost,
    caption: draft.caption,
    firstComment: draft.first_comment,
  };

  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {platforms.includes("instagram") ? (
        <Preview
          {...shared}
          platform="Instagram"
          visibleChars={IG_VISIBLE_CHARS}
          note="Hashtags go in the first comment to keep the caption readable."
        />
      ) : null}
      {platforms.includes("facebook") ? (
        <Preview {...shared} platform="Facebook" visibleChars={280} />
      ) : null}
      {platforms.includes("tiktok") ? (
        <Preview
          {...shared}
          platform="TikTok"
          visibleChars={TIKTOK_VISIBLE_CHARS}
          note="TikTok scrutinises alcohol content — keep it educational or entertaining."
        />
      ) : null}
      {platforms.length === 0 ? (
        <p className="text-sm text-ink-muted">No target platforms set on this draft.</p>
      ) : null}
    </div>
  );
}

function Preview({
  platform,
  imageUrls,
  videoUrls,
  postType,
  isVideoPost,
  caption,
  visibleChars,
  firstComment,
  note,
}: {
  platform: string;
  imageUrls?: string[];
  videoUrls?: string[];
  postType: string;
  isVideoPost: boolean;
  caption: string;
  visibleChars: number;
  firstComment?: string | null;
  note?: string;
}) {
  const truncated = caption.length > visibleChars;
  const visible = truncated ? caption.slice(0, visibleChars) : caption;
  const hidden = truncated ? caption.slice(visibleChars) : "";

  return (
    <div className="overflow-hidden rounded-card border border-line bg-surface">
      <div className="border-b border-line px-3 py-2 text-xs font-semibold uppercase tracking-wide text-ink-muted">
        {platform}
      </div>
      <div
        className={cn(
          "flex snap-x snap-mandatory overflow-x-auto bg-surface-sunken",
          // Clips are generated 9:16, so a reel preview shown at 4:5 would letterbox the very thing
          // the reviewer is meant to be judging.
          platform === "TikTok" || postType === "story" || isVideoPost
            ? "aspect-[9/16]"
            : "aspect-[4/5]",
        )}
      >
        {videoUrls && videoUrls.length > 0 ? (
          videoUrls.map((videoUrl) => (
            <div key={videoUrl} className="relative h-full min-w-full snap-center">
              {/* Controls, not autoplay: the reviewer's job is to watch it deliberately, and eight
                  silent seconds looping behind a caption is not a review. */}
              <video
                src={videoUrl}
                controls
                playsInline
                preload="metadata"
                className="h-full w-full bg-black object-contain"
              />
            </div>
          ))
        ) : imageUrls && imageUrls.length > 0 ? (
          imageUrls.map((imageUrl, index) => (
            <div key={imageUrl} className="relative h-full min-w-full snap-center">
              {/* eslint-disable-next-line @next/next/no-img-element -- media lives on the CDN */}
              <img
                src={imageUrl}
                alt={`Creative frame ${index + 1}`}
                className="h-full w-full object-cover"
              />
              {imageUrls.length > 1 ? (
                <span className="absolute right-2 top-2 rounded-full bg-black/65 px-2 py-1 text-[10px] font-medium text-white">
                  {index + 1}/{imageUrls.length}
                </span>
              ) : null}
            </div>
          ))
        ) : (
          <div className="flex h-full items-center justify-center px-4 text-center text-xs text-ink-muted">
            {isVideoPost ? "No video attached" : "No image attached"}
          </div>
        )}
      </div>
      {imageUrls && imageUrls.length > 1 ? (
        <p className="border-b border-line px-3 py-1.5 text-[10px] text-ink-muted">
          Swipe horizontally to review all {imageUrls.length} carousel frames.
        </p>
      ) : null}
      <div className="space-y-2 px-3 py-3 text-sm">
        <p className="whitespace-pre-wrap text-ink">
          {visible}
          {truncated ? (
            <>
              <span className="text-ink-subtle">… more</span>
              <span className="mt-1 block whitespace-pre-wrap text-ink-subtle">{hidden}</span>
            </>
          ) : null}
        </p>
        {firstComment ? (
          <p className="border-t border-line pt-2 text-xs text-ink-muted">
            <span className="font-medium">First comment:</span> {firstComment}
          </p>
        ) : null}
        {note ? <p className="text-xs text-brand-ink">{note}</p> : null}
      </div>
    </div>
  );
}
