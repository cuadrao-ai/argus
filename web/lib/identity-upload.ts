import type { IdentityCrop } from "./identity-appearance";

const TRANSPORT_EDGE = 1024;

export function previewIdentityFile(file: Blob): Promise<string> {
  return new Promise((resolve) => {
    const reader = new FileReader();
    reader.onload = () => resolve(typeof reader.result === "string" ? reader.result : "");
    reader.onerror = reader.onabort = () => resolve("");
    try { reader.readAsDataURL(file); } catch { resolve(""); }
  });
}

async function jpegForTransport(file: Blob): Promise<Blob> {
  if (file.type.toLowerCase() !== "image/jpeg") return file;
  try {
    const signature = new Uint8Array(await file.slice(0, 3).arrayBuffer());
    if (signature[0] !== 0xff || signature[1] !== 0xd8 || signature[2] !== 0xff) return file;
    const picture = await createImageBitmap(file);
    try {
      const ratio = TRANSPORT_EDGE / Math.max(picture.width, picture.height);
      if (ratio >= 1) return file;
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(picture.width * ratio));
      canvas.height = Math.max(1, Math.round(picture.height * ratio));
      const context = canvas.getContext("2d");
      if (!context) return file;
      context.drawImage(picture, 0, 0, canvas.width, canvas.height);
      const encoded = await new Promise<Blob | null>(resolve => canvas.toBlob(resolve, "image/jpeg", 0.85));
      return encoded?.type === "image/jpeg" ? encoded : file;
    } finally {
      picture.close();
    }
  } catch {
    return file;
  }
}

export async function identityPictureRequest(file: Blob, crop: IdentityCrop) {
  const body = await jpegForTransport(file);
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
