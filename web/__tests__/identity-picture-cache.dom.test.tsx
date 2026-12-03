import assert from "node:assert/strict";
import { createHash } from "node:crypto";
import { afterAll, afterEach, beforeAll, beforeEach, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { createRoot } from "react-dom/client";
import { Avatar } from "@/components/ui/Avatar";

type PictureCache = typeof import("@/lib/identity-picture-cache");
type AuthGeneration = typeof import("@/lib/browser-auth-generation");

const realFetch = globalThis.fetch;
let asked: string[] = [];
let storageUp = true;
let visit = 0;
/** The photo the bucket holds now, at its one address. */
let stored = "a";

const bytes = (photo: string) => new TextEncoder().encode(`photo ${photo}`);
/** The `photo_version` the server publishes for a photo: the SHA-256 of its bytes. */
const photo = (name: string) => ({ name: createHash("sha256").update(bytes(name)).digest("hex"), proof: "content-hash" as const });

/** What the browser keeps between page loads: enough of Cache Storage for one origin. */
function browserCaches() {
  const stores = new Map<string, Map<string, Response>>();
  return {
    open: async (name: string) => {
      const kept = stores.get(name) ?? new Map<string, Response>();
      stores.set(name, kept);
      return {
        match: async (key: string) => kept.get(key)?.clone(),
        put: async (key: string, response: Response) => { kept.set(key, response); },
        keys: async () => [...kept.keys()],
        delete: async (key: string) => kept.delete(key),
      };
    },
    delete: async (name: string) => stores.delete(name),
    keys: async () => [...stores.keys()],
  };
}

/** A page load: module memory starts empty, and only the browser's own storage carries over. */
async function openPage(): Promise<PictureCache & AuthGeneration> {
  visit += 1;
  const auth: AuthGeneration = await import(`../lib/browser-auth-generation.ts?visit=${visit}`);
  const pictures: PictureCache = await import(`../lib/identity-picture-cache.ts?visit=${visit}`);
  return { ...auth, ...pictures };
}

const settled = () => new Promise(resolve => setTimeout(resolve, 5));
const signed = (token: string) => `https://storage.example.test/object/sign/people/ana.webp?token=${token}`;
const keptEntries = async () => (await Promise.all((await caches.keys()).map(async name => (await (await caches.open(name)).keys()).length))).reduce((sum, count) => sum + count, 0);

beforeAll(() => {
  GlobalRegistrator.register();
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => { await GlobalRegistrator.unregister(); });
beforeEach(() => {
  asked = [];
  storageUp = true;
  stored = "a";
  (globalThis as { caches?: unknown }).caches = browserCaches();
  globalThis.fetch = (async (input: RequestInfo | URL) => {
    asked.push(String(input));
    if (!storageUp) return new Response("expired", { status: 400 });
    return new Response(new Blob([bytes(stored)], { type: "image/png" }), { status: 200 });
  }) as typeof fetch;
});
afterEach(() => {
  globalThis.fetch = realFetch;
  delete (globalThis as { caches?: unknown }).caches;
});

test("a picture whose version the browser already holds is shown with no request, even after its signed URL expired", async () => {
  const first = await (await openPage()).identityPictureData(signed("one"), photo("a"));
  assert.deepEqual(asked, [signed("one")]);
  assert.match(first, /^data:image\/png/);

  storageUp = false;
  const reloaded = await (await openPage()).identityPictureData(signed("two"), photo("a"));
  assert.equal(reloaded, first);
  assert.deepEqual(asked, [signed("one")]);
});

test("a new version downloads once, then it is the held one", async () => {
  await (await openPage()).identityPictureData(signed("one"), photo("a"));
  stored = "b";
  const replaced = await (await openPage()).identityPictureData(signed("two"), photo("b"));
  assert.deepEqual(asked, [signed("one"), signed("two")]);
  assert.equal(await (await openPage()).identityPictureData(signed("three"), photo("b")), replaced);
  assert.equal(asked.length, 2);
});

test("many rows asking for one version at once share one download", async () => {
  const page = await openPage();
  const shown = await Promise.all(["one", "two", "three"].map(token => page.identityPictureData(signed(token), photo("a"))));
  assert.equal(asked.length, 1);
  assert.equal(new Set(shown).size, 1);
});

test("the browser keeps a bounded number of pictures and drops the oldest", async () => {
  const page = await openPage();
  for (let index = 0; index < page.IDENTITY_PICTURE_LIMIT + 3; index += 1) {
    stored = `${index}`;
    await page.identityPictureData(signed(`t${index}`), photo(stored));
  }
  assert.equal(await keptEntries(), page.IDENTITY_PICTURE_LIMIT);
  asked = [];
  const again = await openPage();
  await again.identityPictureData(signed("late"), photo(`${page.IDENTITY_PICTURE_LIMIT + 2}`));
  assert.deepEqual(asked, []);
  await again.identityPictureData(signed("early"), photo("0"));
  assert.deepEqual(asked, [signed("early")]);
});

test("signing out empties the held pictures", async () => {
  const page = await openPage();
  await page.identityPictureData(signed("one"), photo("a"));
  assert.equal(await keptEntries(), 1);
  page.invalidateBrowserAuth();
  await settled();
  assert.equal(await keptEntries(), 0);
  await (await openPage()).identityPictureData(signed("two"), photo("a"));
  assert.deepEqual(asked, [signed("one"), signed("two")]);
});

test("a session that ends for a signed-in person empties the held pictures; a page load that finds the same person does not", async () => {
  const page = await openPage();
  page.observeBrowserAuth(null);
  page.observeBrowserAuth("person-1");
  await page.identityPictureData(signed("one"), photo("a"));
  const reloaded = await openPage();
  reloaded.observeBrowserAuth(null);
  reloaded.observeBrowserAuth("person-1");
  await settled();
  assert.equal(await keptEntries(), 1);
  reloaded.observeBrowserAuth(null);
  await settled();
  assert.equal(await keptEntries(), 0);
});

test("a download that ends after sign-out is not kept for the next person", async () => {
  const page = await openPage();
  let release = () => {};
  globalThis.fetch = (() => new Promise<Response>(resolve => {
    release = () => resolve(new Response(new Blob([bytes("a")], { type: "image/png" }), { status: 200 }));
  })) as typeof fetch;
  const pending = page.identityPictureData(signed("one"), photo("a"));
  await settled();
  page.invalidateBrowserAuth();
  await settled();
  release();
  await pending;
  assert.equal(await keptEntries(), 0);
});

test("a browser with no picture storage still downloads and shows the picture", async () => {
  delete (globalThis as { caches?: unknown }).caches;
  const page = await openPage();
  assert.match(await page.identityPictureData(signed("one"), photo("a")), /^data:image\/png/);
  (globalThis as { caches?: unknown }).caches = { open: async () => { throw new Error("denied"); }, delete: async () => { throw new Error("denied"); } };
  assert.match(await (await openPage()).identityPictureData(signed("two"), photo("a")), /^data:image\/png/);
  assert.equal(asked.length, 2);
});

test("a picture that cannot be downloaded is not kept, and the next ask tries again", async () => {
  storageUp = false;
  const page = await openPage();
  await assert.rejects(page.identityPictureData(signed("one"), photo("a")));
  assert.equal(await keptEntries(), 0);
  storageUp = true;
  assert.match(await page.identityPictureData(signed("two"), photo("a")), /^data:image\/png/);
});

test("a download that is a newer photo than the version asked for is shown and never held", async () => {
  stored = "b";
  const page = await openPage();
  const shown = await page.identityPictureData(signed("one"), photo("a"));
  assert.match(shown, /^data:image\/png/);
  assert.equal(await keptEntries(), 0);

  stored = "a";
  const samePage = await page.identityPictureData(signed("two"), photo("a"));
  assert.notEqual(samePage, shown);
  assert.deepEqual(asked, [signed("one"), signed("two")]);
  assert.equal(await (await openPage()).identityPictureData(signed("three"), photo("a")), samePage);
  assert.equal(asked.length, 2);
});

test("rows that share a download of the wrong photo all show it, and the next ask downloads again", async () => {
  stored = "b";
  const page = await openPage();
  const shown = await Promise.all(["one", "two"].map(token => page.identityPictureData(signed(token), photo("a"))));
  assert.equal(asked.length, 1);
  assert.equal(new Set(shown).size, 1);
  await page.identityPictureData(signed("three"), photo("a"));
  assert.equal(asked.length, 2);
  assert.equal(await keptEntries(), 0);
});

test("a browser that cannot hash holds no photo it could not check", async () => {
  const digest = crypto.subtle.digest;
  crypto.subtle.digest = (async () => { throw new Error("no hashing"); }) as typeof digest;
  try {
    const page = await openPage();
    assert.match(await page.identityPictureData(signed("one"), photo("a")), /^data:image\/png/);
    await page.identityPictureData(signed("two"), photo("a"));
    assert.equal(asked.length, 2);
    assert.equal(await keptEntries(), 0);
  } finally { crypto.subtle.digest = digest; }
});

async function render(node: React.ReactNode) {
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () => root.render(node));
  await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
  return {
    host,
    rerender: async (next: React.ReactNode) => {
      await act(async () => root.render(next));
      await act(async () => { await new Promise(resolve => setTimeout(resolve, 20)); });
    },
    close: async () => { await act(async () => root.unmount()); host.remove(); },
  };
}

test("an avatar keeps its photo with no request when a fresh response signs the same version again, and downloads a replaced one once", async () => {
  const view = await render(<Avatar name="Ana Luna" src={signed("one")} version={photo("a").name} testId="photo" />);
  const shown = () => view.host.querySelector<HTMLElement>('[data-testid="photo"]')?.getAttribute("src") ?? null;
  try {
    const first = shown();
    assert.match(first ?? "", /^data:image\/png/);
    await view.rerender(<Avatar name="Ana Luna" src={signed("two")} version={photo("a").name} testId="photo" />);
    assert.equal(shown(), first);
    assert.deepEqual(asked, [signed("one")]);
    stored = "b";
    await view.rerender(<Avatar name="Ana Luna" src={signed("three")} version={photo("b").name} testId="photo" />);
    assert.notEqual(shown(), first);
    assert.deepEqual(asked, [signed("one"), signed("three")]);
  } finally { await view.close(); }
});

test("an avatar whose photo cannot be downloaded shows the initials", async () => {
  storageUp = false;
  const view = await render(<Avatar name="Ana Luna" src={signed("one")} version={photo("down").name} testId="photo" />);
  try {
    const mark = view.host.querySelector<HTMLElement>('[data-testid="photo"]')!;
    assert.equal(mark.tagName, "SPAN");
    assert.equal(mark.textContent, "AL");
  } finally { await view.close(); }
});

test("a Business mark is downloaded once per version, however often its profile is read again", async () => {
  const { publishBusinessAppearance, businessAppearanceSnapshot } = await import("@/lib/business-profile-api");
  const space = "8a0f8a52-7c1e-4a55-9a43-0d4b2c3f1a10";
  const read = (revision: number, token: string, version: string) => ({
    space_id: space, name: "La Palma", country: "DO" as const, currency: "DOP", revision, location_directory: null,
    details: { address: "", province: "", municipality: "", email: "", phone: "", website: "", description: "" },
    appearance: { kind: "image" as const, asset_id: "asset-1", crop: { mode: "fit" as const, zoom: 1, x: 0, y: 0 } },
    image: { asset_id: "asset-1", width: 2, height: 1, source_url: null, rendered_url: signed(token), rendered_version: version },
  });
  const shown = () => { const mark = businessAppearanceSnapshot(space); return mark?.kind === "image" ? mark.rendered : null; };
  await publishBusinessAppearance(read(1, "one", "mark-a"));
  const first = shown();
  assert.match(first ?? "", /^data:image\/png/);
  await publishBusinessAppearance(read(2, "two", "mark-a"));
  assert.equal(shown(), first);
  assert.deepEqual(asked, [signed("one")]);
  stored = "b";
  await publishBusinessAppearance(read(3, "three", "mark-b"));
  assert.notEqual(shown(), first);
  assert.deepEqual(asked, [signed("one"), signed("three")]);
});
