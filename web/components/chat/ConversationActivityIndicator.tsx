"use client";

import { LoaderCircle } from "lucide-react";

export type ReceiptActivityPresentation = "none" | "working" | "new_activity";

type ConversationActivityIndicatorProps = Readonly<{
  presentation: ReceiptActivityPresentation;
  compact?: boolean;
  className?: string;
}>;

export function ConversationActivityIndicator({
  presentation,
  compact = false,
  className = "",
}: ConversationActivityIndicatorProps) {
  if (presentation === "none") return null;

  const iconSize = compact ? "h-3 w-3" : "h-4 w-4";

  return (
    <span
      aria-hidden="true"
      data-conversation-activity={presentation}
      className={`inline-flex shrink-0 items-center justify-center ${className}`}
    >
      {presentation === "working" ? (
        <LoaderCircle
          className={`${iconSize} animate-spin text-black/45 [animation-duration:1.8s] motion-reduce:animate-none dark:text-white/55`}
        />
      ) : (
        <span
          data-activity-dot="true"
          className={`${compact ? "h-2 w-2" : "h-2.5 w-2.5"} rounded-full border border-[#f4f4f4] bg-[#70a38d] dark:border-[#191c1f] dark:bg-[#9bc6b4]`}
        />
      )}
    </span>
  );
}
