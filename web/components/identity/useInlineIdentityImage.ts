"use client";

import { useEffect, useState } from "react";
import { imageDataUrl } from "@/lib/identity-image-data";

/** Never send the signed storage URL to an image element. */
export function useInlineIdentityImage(source?: string | null): string | null {
  const inline = source?.startsWith("data:image/") ? source : null;
  const remote = inline ? null : source;
  const [loaded, setLoaded] = useState<{ source: string; data: string } | null>(null);
  useEffect(() => {
    if (!remote) return;
    const controller = new AbortController();
    void imageDataUrl(remote, controller.signal).then(data => {
      if (!controller.signal.aborted) setLoaded({ source: remote, data });
    }).catch(() => {});
    return () => controller.abort();
  }, [remote]);
  return inline ?? (remote && loaded?.source === remote ? loaded.data : null);
}
