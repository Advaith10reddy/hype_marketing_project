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

export function PlatformPreview({ draft, imageUrls }: { draft: PostDraft; imageUrls?: string[] }) {
  const platforms = (draft.target_platforms as string[]) ?? [];

  return (
    <div className="grid gap-4 sm:grid-cols-2">
      {platforms.includes("instagram") ? (
        <Preview
          platform="Instagram"
          imageUrls={imageUrls}
          postType={String(draft.post_type)}
          caption={draft.caption}
          visibleChars={IG_VISIBLE_CHARS}
          firstComment={draft.first_comment}
          note="Hashtags go in the first comment to keep the caption readable."
        />
      ) : null}
      {platforms.includes("facebook") ? (
        <Preview
          platform="Facebook"
          imageUrls={imageUrls}
          postType={String(draft.post_type)}
          caption={draft.caption}
          visibleChars={280}
          firstComment={draft.first_comment}
        />
      ) : null}
      {platforms.includes("tiktok") ? (
        <Preview
          platform="TikTok"
          imageUrls={imageUrls}
          postType={String(draft.post_type)}
          caption={draft.caption}
          visibleChars={TIKTOK_VISIBLE_CHARS}
          firstComment={draft.first_comment}
          note="TikTok scrutinises alcohol content — keep it educational or entertaining."
        />
      ) : null}
      {platforms.length === 0 ? (
        <p className="text-sm text-slate-500">No target platforms set on this draft.</p>
      ) : null}
    </div>
  );
}

function Preview({
  platform,
  imageUrls,
  postType,
  caption,
  visibleChars,
  firstComment,
  note,
}: {
  platform: string;
  imageUrls?: string[];
  postType: string;
  caption: string;
  visibleChars: number;
  firstComment?: string | null;
  note?: string;
}) {
  const truncated = caption.length > visibleChars;
  const visible = truncated ? caption.slice(0, visibleChars) : caption;
  const hidden = truncated ? caption.slice(visibleChars) : "";

  return (
    <div className="overflow-hidden rounded-lg border border-slate-200 bg-white dark:border-slate-800 dark:bg-slate-900">
      <div className="border-b border-slate-100 px-3 py-2 text-xs font-semibold uppercase tracking-wide text-slate-500 dark:border-slate-800">
        {platform}
      </div>
      <div
        className={cn(
          "flex snap-x snap-mandatory overflow-x-auto bg-slate-100 dark:bg-slate-800",
          platform === "TikTok" || postType === "story" ? "aspect-[9/16]" : "aspect-[4/5]",
        )}
      >
        {imageUrls && imageUrls.length > 0 ? (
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
          <div className="flex h-full items-center justify-center px-4 text-center text-xs text-slate-500">
            No image attached
          </div>
        )}
      </div>
      {imageUrls && imageUrls.length > 1 ? (
        <p className="border-b border-slate-100 px-3 py-1.5 text-[10px] text-slate-500 dark:border-slate-800">
          Swipe horizontally to review all {imageUrls.length} carousel frames.
        </p>
      ) : null}
      <div className="space-y-2 px-3 py-3 text-sm">
        <p className="whitespace-pre-wrap text-slate-900 dark:text-slate-100">
          {visible}
          {truncated ? (
            <>
              <span className="text-slate-400">… more</span>
              <span className="mt-1 block whitespace-pre-wrap text-slate-400">{hidden}</span>
            </>
          ) : null}
        </p>
        {firstComment ? (
          <p className="border-t border-slate-100 pt-2 text-xs text-slate-500 dark:border-slate-800">
            <span className="font-medium">First comment:</span> {firstComment}
          </p>
        ) : null}
        {note ? <p className="text-xs text-amber-700 dark:text-amber-500">{note}</p> : null}
      </div>
    </div>
  );
}
