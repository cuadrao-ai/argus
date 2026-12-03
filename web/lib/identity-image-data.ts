/** Download a signed identity image without credentials. */
export async function downloadIdentityImage(url: string, signal?: AbortSignal): Promise<Blob> {
  if (!["http:", "https:"].includes(new URL(url).protocol)) throw new Error("Invalid identity image URL");
  signal?.throwIfAborted();
  const controller = new AbortController();
  const abort = () => controller.abort();
  signal?.addEventListener("abort", abort, { once: true });
  const deadline = setTimeout(abort, 15000);
  try {
    const response = await fetch(url, {
      signal: controller.signal,
      credentials: "omit",
      referrerPolicy: "no-referrer",
      cache: "no-store",
    });
    if (!response.ok) throw new Error("Identity image unavailable");
    const blob = await response.blob();
    if (!blob.type.startsWith("image/")) throw new Error("Invalid identity image");
    return blob;
  } finally {
    clearTimeout(deadline);
    signal?.removeEventListener("abort", abort);
  }
}

/** The form the app's image policy allows an image element to show. */
export function imageDataUrl(blob: Blob): Promise<string> {
  return new Promise<string>((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => typeof reader.result === "string"
      ? resolve(reader.result)
      : reject(new Error("Invalid identity image"));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}
