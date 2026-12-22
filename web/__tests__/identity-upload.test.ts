import { expect, test } from "bun:test";
import { identityPictureRequest, prepareIdentityPicture } from "@/lib/identity-upload";

const transport = { edge: 200, media_types: ["image/jpeg", "image/png", "image/webp"] };
const crop = { mode: "fit", zoom: 1, x: 0, y: 0 } as const;

test("without a published policy or when decode is unavailable, use the original", async () => {
  const original = new Blob(["raw"], { type: "image/png" });
  expect(await (await prepareIdentityPicture(original, undefined, "long")).text()).toBe("raw");
  expect(await (await prepareIdentityPicture(original, transport, "long")).text()).toBe("raw");
});

test("prepare once using the published edge, EXIF, alpha, and the smaller encoding", async () => {
  const oldDoc = globalThis.document;
  const oldBitmap = globalThis.createImageBitmap;
  const result = new Blob(["x"], { type: "image/jpeg" });
  const seen: unknown[] = [];
  let width = 800, height = 400, alpha = 255, webp = true, encodedBytes = 1;
  const canvas = {
    width: 0, height: 0,
    getContext() {
      return {
        drawImage: () => { seen.push([canvas.width, canvas.height]); },
        getImageData: () => ({ data: [200, 10, 40, alpha] }),
      };
    },
    toBlob(callback: (blob: Blob) => void, type: string) {
      seen.push(type);
      const format = type === "image/webp" && !webp ? "image/png" : type;
      callback(encodedBytes === 1 && format === result.type ? result : new Blob(["z".repeat(encodedBytes)], { type: format }));
    },
  };
  globalThis.document = { createElement: () => canvas } as unknown as Document;
  globalThis.createImageBitmap = (async (_file, options) => {
    seen.push(options?.imageOrientation);
    return { width, height, close: () => {} };
  }) as typeof createImageBitmap;
  const input = new Blob(["original"], { type: "image/png" });
  try {
    const body = await prepareIdentityPicture(input, transport, "short");
    expect(seen).toEqual(["from-image", [400, 200], "image/jpeg"]);
    expect(body.type).toBe("image/jpeg");
    const save = identityPictureRequest(body, crop);
    const retry = identityPictureRequest(body, crop);
    expect(await save.body.text()).toBe(await retry.body.text());
    expect(seen.length).toBe(3);

    seen.length = 0;
    alpha = 80;
    const lowered = await prepareIdentityPicture(input, { ...transport, edge: 120 }, "long");
    expect(seen).toEqual(["from-image", [120, 60], "image/webp"]);
    expect(lowered.type).toBe("image/webp");
    webp = false;
    expect((await prepareIdentityPicture(input, transport, "long")).type).toBe("image/png");

    width = 80; height = 40; encodedBytes = 30;
    expect(await (await prepareIdentityPicture(input, transport, "long")).text()).toBe("original");

    seen.length = 0;
    const unsupported = new Blob(["unknown"], { type: "image/gif" });
    expect(await (await prepareIdentityPicture(unsupported, transport, "long")).text()).toBe("unknown");
    expect(seen).toEqual([]);
  } finally {
    globalThis.document = oldDoc;
    globalThis.createImageBitmap = oldBitmap;
  }
});

for (const type of ["image/heic", "image/heif"]) {
  test(`browser-decodable ${type} becomes JPEG even when its original is smaller`, async () => {
    const oldDoc = globalThis.document;
    const oldBitmap = globalThis.createImageBitmap;
    const oldImage = globalThis.Image;
    const oldReader = globalThis.FileReader;
    const original = new Blob(["x"], { type });
    const encoded = new Blob(["converted"], { type: "image/jpeg" });
    const canvas = {
      width: 0,
      height: 0,
      getContext: () => ({
        drawImage: () => {},
        getImageData: () => ({ data: [200, 10, 40, 255] }),
      }),
      toBlob: (callback: (blob: Blob) => void) => callback(encoded),
    };
    globalThis.document = { createElement: () => canvas } as unknown as Document;
    let width = 80, height = 40;
    globalThis.createImageBitmap = (async () => ({ width, height, close: () => {} })) as typeof createImageBitmap;
    if (type === "image/heic") {
      // Exercise the image-element fallback when ImageBitmap cannot open the picture.
      globalThis.createImageBitmap = async () => { throw new Error("cannot decode bitmap"); };
      globalThis.FileReader = class {
        result = "data:image/heic;base64,eA==";
        onload: (() => void) | null = null;
        readAsDataURL() { this.onload?.(); }
      } as unknown as typeof FileReader;
      globalThis.Image = class {
        src = "";
        get naturalWidth() { return width; }
        get naturalHeight() { return height; }
        async decode() {}
        removeAttribute() {}
      } as unknown as typeof Image;
    }
    try {
      const body = await prepareIdentityPicture(original, transport, "long");
      expect(body.type).toBe("image/jpeg");
      expect(await body.text()).toBe("converted");
      expect([canvas.width, canvas.height]).toEqual([80, 40]);

      width = 800; height = 400;
      expect((await prepareIdentityPicture(original, transport, "long")).type).toBe("image/jpeg");
      expect([canvas.width, canvas.height]).toEqual([200, 100]);
    } finally {
      globalThis.document = oldDoc;
      globalThis.createImageBitmap = oldBitmap;
      globalThis.Image = oldImage;
      globalThis.FileReader = oldReader;
    }
  });
}

test("a browser that cannot decode HEIC sends the original for server validation", async () => {
  const oldBitmap = globalThis.createImageBitmap;
  const oldImage = globalThis.Image;
  const original = new Blob(["raw"], { type: "image/heic" });
  let attempted = 0;
  globalThis.createImageBitmap = async () => { attempted += 1; throw new Error("cannot decode"); };
  // No image decoder fallback is available either.
  globalThis.Image = undefined as unknown as typeof Image;
  try {
    const body = await prepareIdentityPicture(original, transport, "long");
    expect(attempted).toBe(1);
    expect(body.type).toBe("image/heic");
    expect(await body.text()).toBe("raw");
  } finally {
    globalThis.createImageBitmap = oldBitmap;
    globalThis.Image = oldImage;
  }
});
