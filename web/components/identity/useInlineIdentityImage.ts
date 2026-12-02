"use client";

import { useEffect, useState } from "react";
import { imageDataUrl } from "@/lib/identity-image-data";

const LIMIT = 64;
const downloads = new Map<string, Promise<string>>();

/** Rows that show the same person share one download of their signed URL. */
function inlineImage(source: string): Promise<string> {
  const known = downloads.get(source);
  if (known) return known;
  const download = imageDataUrl(source);
  download.catch(() => downloads.delete(source));
  downloads.set(source, download);
  if (downloads.size > LIMIT) downloads.delete(downloads.keys().next().value!);
  return download;
}

/** Never send the signed storage URL to an image element. */
export function useInlineIdentityImage(source?: string | null): string | null {
  const inline = source?.startsWith("data:image/") ? source : null;
  const remote = inline ? null : source;
  const [loaded, setLoaded] = useState<{ source: string; data: string } | null>(null);
  useEffect(() => {
    if (!remote) return;
    let current = true;
    inlineImage(remote).then(data => {
      if (current) setLoaded({ source: remote, data });
    }, () => {});
    return () => { current = false; };
  }, [remote]);
  return inline ?? (remote && loaded?.source === remote ? loaded.data : null);
}
