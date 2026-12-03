"use client";

import { useEffect, useState } from "react";
import { identityPictureData } from "@/lib/identity-picture-cache";

/** Never send the signed storage URL to an image element. `version` is a person's `photo_version`. */
export function useInlineIdentityImage(source?: string | null, version?: string | null): string | null {
  const inline = source?.startsWith("data:image/") ? source : null;
  const remote = inline ? null : source;
  // The signature changes on every response; the version says whether the picture did.
  const picture = remote ? version ?? remote : null;
  const [loaded, setLoaded] = useState<{ picture: string; data: string } | null>(null);
  useEffect(() => {
    if (!remote || !picture) return;
    let current = true;
    identityPictureData(remote, version ? { name: version, proof: "content-hash" } : null).then(data => {
      if (current) setLoaded({ picture, data });
    }, () => {});
    return () => { current = false; };
  }, [remote, picture, version]);
  return inline ?? (picture && loaded?.picture === picture ? loaded.data : null);
}
