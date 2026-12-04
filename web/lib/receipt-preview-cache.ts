import { browserAuthGeneration } from "./browser-auth-generation";

export type ReceiptPreview = Readonly<{ url: string; blob: Blob }>;

/**
 * The receipt previews this tab already downloaded, in memory only. A stored file never changes under its id, so a
 * kept preview is always right; the key also names the person, the Business grant and the media type. A new browser
 * session keeps nothing, and the ones used longest ago go first past either limit, so a long review never grows
 * memory without bound.
 */
export const RECEIPT_PREVIEW_LIMIT = 40;
/** Each preview is held twice, as bytes and as the data URL drawn from them; this bounds the bytes. */
export const RECEIPT_PREVIEW_BYTES = 32 * 1024 * 1024;
type Entry = { loading: Promise<ReceiptPreview>; value?: ReceiptPreview };
const entries = new Map<string, Entry>();
let generation = browserAuthGeneration();

function current(): Map<string, Entry> {
  if (browserAuthGeneration() !== generation) {
    generation = browserAuthGeneration();
    entries.clear();
  }
  return entries;
}

export function blobDataUrl(blob: Blob): Promise<string> {
  return new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(String(reader.result));
    reader.onerror = () => reject(reader.error);
    reader.readAsDataURL(blob);
  });
}

/** The preview already here, for the first frame of a record. */
export function keptReceiptPreview(key: string): ReceiptPreview | undefined {
  const entry = current().get(key);
  if (!entry) return undefined;
  // A use counts as recent, so the record on screen and its neighbours outlive older ones.
  entries.delete(key);
  entries.set(key, entry);
  return entry.value;
}

function trim() {
  const bytes = () => [...entries.values()].reduce((sum, entry) => sum + (entry.value?.blob.size ?? 0), 0);
  while (entries.size > RECEIPT_PREVIEW_LIMIT || (entries.size > 1 && bytes() > RECEIPT_PREVIEW_BYTES)) entries.delete(entries.keys().next().value!);
}

/** One download per key, shared by whoever asks while it runs. A failed one is not kept, so the next ask tries again. */
export function loadReceiptPreview(key: string, download: () => Promise<Blob>): Promise<ReceiptPreview> {
  const held = current().get(key);
  if (held) return held.loading;
  const session = generation;
  const entry: Entry = {
    loading: download().then(async (blob) => {
      const preview = { url: await blobDataUrl(blob), blob };
      if (session === generation) entry.value = preview;
      return preview;
    }),
  };
  entry.loading.catch(() => { if (entries.get(key) === entry) entries.delete(key); });
  entries.set(key, entry);
  trim();
  void entry.loading.then(trim, () => undefined);
  return entry.loading;
}

/** Reintentar asks the server again. */
export function forgetReceiptPreview(key: string): void {
  current().delete(key);
}

/** For tests that count downloads: each starts with nothing kept. */
export function clearReceiptPreviews(): void {
  entries.clear();
}
