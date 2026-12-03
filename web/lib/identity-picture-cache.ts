import { downloadIdentityImage, imageDataUrl } from "./identity-image-data";

/**
 * The avatars and Business marks this browser already downloaded, kept across
 * page loads under the version the server published for each. The signed URL
 * is only where to download a version that is not here yet.
 */
const STORE = "identity-pictures";
export const IDENTITY_PICTURE_LIMIT = 200;
const SHARED_LIMIT = 64;
const shared = new Map<string, Promise<string>>();
let signOuts = 0;

/**
 * Why a download may be held under `name`: the bytes hash to it (SHA-256, a
 * person's `photo_version`), or the server never stores another picture at
 * the address that names it (a Business `rendered_version`).
 */
export type PictureVersion = { name: string; proof: "content-hash" | "immutable-address" };
type Loaded = { data: string; holdable: boolean };

const entry = (version: string) => `/identity-pictures/${encodeURIComponent(version)}`;

/** Null where the browser gives no storage (private windows, blocked site data). */
async function kept(): Promise<Cache | null> {
  try {
    return await caches.open(STORE);
  } catch {
    return null;
  }
}

async function keep(store: Cache, version: string, picture: Blob): Promise<void> {
  try {
    await store.put(entry(version), new Response(picture, { headers: { "Content-Type": picture.type } }));
    const held = await store.keys();
    for (const oldest of held.slice(0, Math.max(0, held.length - IDENTITY_PICTURE_LIMIT))) await store.delete(oldest);
  } catch {
    // A full or refused store costs a later download, never the picture on screen.
  }
}

/** A photo's address is overwritten in place, so a download can be a newer photo than the version asked for. */
async function hashesTo(name: string, picture: Blob): Promise<boolean> {
  try {
    const digest = new Uint8Array(await crypto.subtle.digest("SHA-256", await picture.arrayBuffer()));
    return Array.from(digest, byte => byte.toString(16).padStart(2, "0")).join("") === name;
  } catch {
    return false;
  }
}

async function load(url: string, version: PictureVersion | null, signal?: AbortSignal): Promise<Loaded> {
  if (!version) return { data: await imageDataUrl(await downloadIdentityImage(url, signal)), holdable: true };
  const session = signOuts;
  const store = await kept();
  const held = await store?.match(entry(version.name)).catch(() => undefined);
  if (held) return { data: await imageDataUrl(await held.blob()), holdable: true };
  const picture = await downloadIdentityImage(url, signal);
  const holdable = version.proof === "immutable-address" || await hashesTo(version.name, picture);
  if (holdable && store && session === signOuts) await keep(store, version.name, picture);
  return { data: await imageDataUrl(picture), holdable };
}

/**
 * The picture as inline data. A version this browser holds answers with no
 * request. A download that is not the version asked for is shown and never
 * held, here or in storage. A response from a server that publishes no
 * version is downloaded each page load, as before. A caller that may stop
 * waiting passes `signal` and gets a download of its own, so its abort ends
 * no one else's.
 */
export function identityPictureData(url: string, version?: PictureVersion | null, signal?: AbortSignal): Promise<string> {
  if (signal) return load(url, version ?? null, signal).then(loaded => loaded.data);
  const key = version?.name ?? url;
  const known = shared.get(key);
  if (known) return known;
  const loaded = load(url, version ?? null);
  const loading = loaded.then(({ data }) => data);
  const forget = () => { if (shared.get(key) === loading) shared.delete(key); };
  loaded.then(({ holdable }) => { if (!holdable) forget(); }, forget);
  shared.set(key, loading);
  if (shared.size > SHARED_LIMIT) shared.delete(shared.keys().next().value!);
  return loading;
}

/** A shared computer keeps no one's pictures after they sign out. */
export function clearIdentityPictures(): void {
  signOuts += 1;
  shared.clear();
  // No storage, nothing held.
  void (async () => caches.delete(STORE))().catch(() => {});
}
