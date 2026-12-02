import { AVATAR_THEMES, type AvatarTheme } from "./avatar-theme";

export type IdentityCrop = {
  mode: "fit" | "fill";
  zoom: number;
  x: number;
  y: number;
};
export type IdentityAppearance =
  | { kind: "default" }
  | { kind: "avatar"; token: AvatarTheme; mark: "initials" | "icon" }
  | {
      kind: "image";
      source: string;
      width?: number;
      height?: number;
      crop: IdentityCrop;
      rendered: string;
      file?: File;
    };
export type IdentityImage = Extract<IdentityAppearance, { kind: "image" }>;
export const DEFAULT_APPEARANCE: IdentityAppearance = { kind: "default" };
export const IDENTITY_EVENT = "cuadrao-local-identity-changed";
export const identityPreviewEnabled = () =>
  process.env.NODE_ENV === "development" &&
  process.env.NEXT_PUBLIC_MOCK_AUTH === "true";
export const identityKey = (scope: string) => `cuadrao-identity-v1:${scope}`;
const imageData = (value: unknown): value is string =>
  typeof value === "string" &&
  /^data:image\/[^;,]+;base64,[A-Za-z0-9+/=]+$/.test(value);
export function parseAppearance(value: unknown): IdentityAppearance {
  if (!value || typeof value !== "object") return DEFAULT_APPEARANCE;
  const entry = value as Record<string, unknown>;
  const crop = entry.crop as IdentityCrop | undefined;
  if (
    entry.kind === "avatar" &&
    AVATAR_THEMES.some((theme) => theme.token === entry.token) &&
    ["icon", "initials"].includes(
      typeof entry.mark === "string" ? entry.mark : "",
    )
  )
    return {
      kind: "avatar",
      token: entry.token as AvatarTheme,
      mark: entry.mark as "icon" | "initials",
    };
  if (
    entry.kind === "image" &&
    imageData(entry.source) &&
    imageData(entry.rendered) &&
    crop &&
    ["fit", "fill"].includes(crop.mode) &&
    [crop.zoom, crop.x, crop.y].every(Number.isFinite) &&
    crop.zoom >= 1 &&
    crop.zoom <= 4 &&
    Math.abs(crop.x) <= 1 &&
    Math.abs(crop.y) <= 1
  )
    return {
      kind: "image",
      source: entry.source,
      width: typeof entry.width === "number" ? entry.width : undefined,
      height: typeof entry.height === "number" ? entry.height : undefined,
      crop: { mode: crop.mode, zoom: crop.zoom, x: crop.x, y: crop.y },
      rendered: entry.rendered,
    };
  return DEFAULT_APPEARANCE;
}
export function readAppearance(
  storage: Pick<Storage, "getItem">,
  scope: string,
): IdentityAppearance {
  try {
    return parseAppearance(
      JSON.parse(storage.getItem(identityKey(scope)) || "null"),
    );
  } catch {
    return DEFAULT_APPEARANCE;
  }
}
export function saveAppearance(
  storage: Pick<Storage, "setItem">,
  scope: string,
  appearance: IdentityAppearance,
) {
  const valid = parseAppearance(appearance);
  if (appearance.kind !== "default" && valid.kind === "default")
    throw new Error("invalid_image");
  storage.setItem(identityKey(scope), JSON.stringify(valid));
}
export function imageGeometry(
  width: number,
  height: number,
  crop: IdentityCrop,
  size = 256,
) {
  const scale =
    (crop.mode === "fit"
      ? Math.min(size / width, size / height)
      : Math.max(size / width, size / height)) * crop.zoom;
  const w = width * scale,
    h = height * scale;
  return {
    width: w,
    height: h,
    left: (size - w) / 2 + (crop.x * Math.abs(size - w)) / 2,
    top: (size - h) / 2 + (crop.y * Math.abs(size - h)) / 2,
  };
}
