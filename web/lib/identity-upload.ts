import type { IdentityCrop } from "./identity-appearance";

export type PictureTransport = { edge: number; media_types: readonly string[] };

export function previewIdentityFile(file: Blob): Promise<string> {
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = reader.onabort = () => resolve("");
    try { reader.readAsDataURL(file); } catch { resolve(""); }
  });
}

async function decodePicture(file: Blob) {
  try {
    const bitmap = await createImageBitmap(file, { imageOrientation: "from-image" });
    return { image: bitmap, width: bitmap.width, height: bitmap.height, close: () => bitmap.close() };
  } catch {
    // Some engines can open HEIF in an image element but not as an ImageBitmap.
    if (typeof Image === "undefined" || typeof FileReader === "undefined") return null;
    const image = new Image();
    image.src = await previewIdentityFile(file);
    if (!image.src) return null;
    try {
      await image.decode();
      return { image, width: image.naturalWidth, height: image.naturalHeight, close: () => image.removeAttribute("src") };
    } catch {
      return null;
    }
  }
}

const encode = (canvas: HTMLCanvasElement, type: string) =>
  new Promise<Blob | null>(resolve => canvas.toBlob(resolve, type, 0.85));

/** Optional transport optimization only: originals always go through the server on fallback. */
export async function prepareIdentityPicture(
  file: Blob,
  transport: PictureTransport | null | undefined,
  edge: "short" | "long",
): Promise<Blob> {
  if (!transport || !Number.isSafeInteger(transport.edge) || transport.edge <= 0) return file;
  const type = file.type.toLowerCase();
  const acceptsOriginal = transport.media_types.includes(type);
  if (!acceptsOriginal && type !== "image/heic" && type !== "image/heif") return file;
  try {
    const picture = await decodePicture(file);
    if (!picture) return file;
    try {
      const measured = edge === "short" ? Math.min(picture.width, picture.height) : Math.max(picture.width, picture.height);
      if (!measured) return file;
      const scale = Math.min(1, transport.edge / measured);
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(picture.width * scale));
      canvas.height = Math.max(1, Math.round(picture.height * scale));
      const context = canvas.getContext("2d", { willReadFrequently: true });
      if (!context) return file;
      context.drawImage(picture.image, 0, 0, canvas.width, canvas.height);
      const pixels = context.getImageData(0, 0, canvas.width, canvas.height).data;
      let hasAlpha = false;
      for (let i = 3; i < pixels.length; i += 4) {
        if (pixels[i] < 255) {
          hasAlpha = true;
          break;
        }
      }
      let encoded = await encode(canvas, hasAlpha ? "image/webp" : "image/jpeg");
      if (hasAlpha && encoded?.type !== "image/webp" && encoded?.type !== "image/png") {
        encoded = await encode(canvas, "image/png");
      }
      if (!encoded || (!hasAlpha && encoded.type !== "image/jpeg") ||
          (hasAlpha && encoded.type !== "image/webp" && encoded.type !== "image/png") ||
          !transport.media_types.includes(encoded.type) ||
          (acceptsOriginal && scale === 1 && file.size <= encoded.size)) return file;
      return encoded;
    } finally {
      picture.close();
    }
  } catch {
    return file;
  }
}

export function identityPictureRequest(body: Blob, crop: IdentityCrop) {
  const query = new URLSearchParams({ crop: JSON.stringify(crop) });
  const headers = { "Content-Type": body.type || "application/octet-stream" };
  return { query, body, headers };
}

export function identityUploadError(error: unknown): "file_size" | "file_decode" | null {
  if (!error || typeof error !== "object" || !("code" in error)) return null;
  if (error.code === "image_too_large") return "file_size";
  if (error.code === "image_invalid") {
    const context = "context" in error ? error.context : null;
    return context && typeof context === "object" && "reason" in context &&
      (context.reason === "too_many_pixels" || context.reason === "too_large")
      ? "file_size" : "file_decode";
  }
  if (error.code === "image_media_type_unsupported") return "file_decode";
  return null;
}
