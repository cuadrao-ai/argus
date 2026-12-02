/** Download a signed identity image without credentials and prepare it for the app's image policy. */
export async function imageDataUrl(url: string, signal?: AbortSignal): Promise<string> {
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
    if (!["image/jpeg", "image/png", "image/webp"].includes(blob.type) || blob.size > 1024 * 1024) {
      throw new Error("Invalid identity image");
    }
    return await new Promise<string>((resolve, reject) => {
      const reader = new FileReader();
      reader.onload = () => typeof reader.result === "string"
        ? resolve(reader.result)
        : reject(new Error("Invalid identity image"));
      reader.onerror = () => reject(reader.error);
      reader.readAsDataURL(blob);
    });
  } finally {
    clearTimeout(deadline);
    signal?.removeEventListener("abort", abort);
  }
}
