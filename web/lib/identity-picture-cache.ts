import { downloadIdentityImage, imageDataUrl } from "./identity-image-data";

/**
 * The avatars and Business marks this browser already downloaded, kept across
 * page loads under the version the server published for each. The server never
 * stores another picture under a version, so a held one is always right. The
 * signed URL is only where to download a version that is not here yet.
 */
const STORE = "identity-pictures";
export const IDENTITY_PICTURE_LIMIT = 200;
const SHARED_LIMIT = 64;
const shared = new Map<string, Promise<string>>();
let signOuts = 0;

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

async function load(url: string, version: string | null, signal?: AbortSignal): Promise<string> {
  if (!version) return imageDataUrl(await downloadIdentityImage(url, signal));
  const session = signOuts;
  const store = await kept();
  const held = await store?.match(entry(version)).catch(() => undefined);
  if (held) return imageDataUrl(await held.blob());
  const picture = await downloadIdentityImage(url, signal);
  if (store && session === signOuts) await keep(store, version, picture);
  return imageDataUrl(picture);
}

/**
 * The picture as inline data. A version this browser holds answers with no
 * request. A response from a server that publishes no version is downloaded
 * each page load, as before. A caller that may stop waiting passes `signal`
 * and gets a download of its own, so its abort ends no one else's.
 */
export function identityPictureData(url: string, version?: string | null, signal?: AbortSignal): Promise<string> {
  if (signal) return load(url, version ?? null, signal);
  const key = version ?? url;
  const known = shared.get(key);
  if (known) return known;
  const loading = load(url, version ?? null);
  loading.catch(() => { if (shared.get(key) === loading) shared.delete(key); });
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
