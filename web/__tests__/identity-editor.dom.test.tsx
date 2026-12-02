import assert from "node:assert/strict";
import { beforeAll, afterAll, test } from "bun:test";
import type { ComponentProps, ReactNode } from "react";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { IdentityAppearance, IdentityCrop } from "@/lib/identity-appearance";
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost" });
  (
    globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }
  ).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(() => GlobalRegistrator.unregister());
async function mountNode(node: ReactNode) {
  const { act } = await import("react"),
    { createRoot } = await import("react-dom/client"),
    { I18nextProvider } = await import("react-i18next"),
    i18next = (await import("i18next")).default,
    copy = (await import("@/public/locales/es-419/common.json")).default;
  const i18n = i18next.createInstance();
  await i18n.init({
    lng: "es-419",
    resources: { "es-419": { translation: copy } },
  });
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () =>
    root.render(<I18nextProvider i18n={i18n}>{node}</I18nextProvider>),
  );
  return {
    act,
    host,
    root,
    button: (name: string) =>
      [...host.querySelectorAll<HTMLButtonElement>("button")].find(
        (button) =>
          button.textContent === name ||
          button.getAttribute("aria-label") === name,
      )!,
    radio: (name: string) =>
      host.querySelector<HTMLInputElement>(
        `input[type="radio"][aria-label="${name}"]`,
      )!,
    checked: () =>
      [...host.querySelectorAll<HTMLInputElement>('input[type="radio"]')]
        .filter((radio) => radio.checked)
        .map((radio) => radio.getAttribute("aria-label")),
    preview: () => host.querySelector<HTMLElement>('[data-testid="identity-preview"]')!,
    uploadTile: () => host.querySelector<HTMLButtonElement>('[data-testid="identity-upload"]')!,
  };
}
async function mount(
  saved: IdentityAppearance,
  onSave: (value: IdentityAppearance) => void | Promise<void>,
  business = true,
) {
  const Editor = (await import("@/components/identity/IdentityEditor")).default;
  return mountNode(
    <Editor saved={saved} name="La Palma" business={business} onSave={onSave} />,
  );
}
function stubImageDecoder(naturalWidth: number, naturalHeight: number) {
  const OriginalImage = globalThis.Image,
    originalContext = HTMLCanvasElement.prototype.getContext,
    originalData = HTMLCanvasElement.prototype.toDataURL;
  const decoded = { source: "", drawn: false };
  class DecodedImage {
    naturalWidth = naturalWidth;
    naturalHeight = naturalHeight;
    onload: (() => void) | null = null;
    onerror: (() => void) | null = null;
    set src(value: string) {
      decoded.source = value;
      queueMicrotask(() => this.onload?.());
    }
  }
  globalThis.Image = DecodedImage as unknown as typeof Image;
  HTMLCanvasElement.prototype.getContext = (() => ({
    drawImage: () => {
      decoded.drawn = true;
    },
  })) as unknown as typeof originalContext;
  HTMLCanvasElement.prototype.toDataURL = () => "data:image/webp;base64,YQ==";
  return {
    decoded,
    restore: () => {
      globalThis.Image = OriginalImage;
      HTMLCanvasElement.prototype.getContext = originalContext;
      HTMLCanvasElement.prototype.toDataURL = originalData;
    },
  };
}
const logo = () => new File(["image bytes"], "logo.png", { type: "image/png" });
function pick(page: Awaited<ReturnType<typeof mount>>, file: File) {
  const input = page.host.querySelector<HTMLInputElement>('input[type="file"]')!;
  Object.defineProperty(input, "files", { configurable: true, value: [file] });
  return page.act(async () => {
    input.dispatchEvent(new Event("change", { bubbles: true }));
    await new Promise((resolve) => setTimeout(resolve, 20));
  });
}
test.each([true, false])("identity save follows the locked states (Business: %s)", async (business) => {
  const saved: IdentityAppearance = business ? { kind: "default" } : { kind: "avatar", token: "ocean", mark: "initials" };
  const label = business ? "Guardar imagen" : "Guardar foto";
  const writes: IdentityAppearance[] = [];
  let complete = () => {}, reject = () => {};
  const page = await mount(saved, (value) => {
    writes.push(value);
    return new Promise<void>((resolve, refuse) => {
      complete = resolve;
      reject = () => refuse(new Error("save failed"));
    });
  }, business);
  const status = () => page.host.querySelector('[role="status"]')?.textContent?.trim();
  const alert = () => page.host.querySelector('[role="alert"]');
  const below = (button: HTMLElement, message: Element) => Boolean(button.compareDocumentPosition(message) & Node.DOCUMENT_POSITION_FOLLOWING);
  try {
    assert.equal(page.button(label).disabled, true);
    assert.equal(status(), "");
    await page.act(async () => page.radio("Menta").click());
    assert.equal(page.button(label).disabled, false);
    assert.equal(writes.length, 0);
    await page.act(async () => page.button(label).click());
    const saving = page.button("Guardando…");
    assert.equal(saving?.disabled, true);
    assert.equal(saving?.getAttribute("aria-busy"), "true");
    assert.equal(Boolean(saving?.querySelector("svg")), true);

    await page.act(async () => reject());
    assert.equal(alert()?.textContent?.includes("No pudimos guardar la imagen."), true);
    assert.equal(below(page.button(label), alert()!), true);
    assert.equal(page.button("Reintentar")?.disabled, false);
    assert.deepEqual(page.checked(), ["Menta"]);
    await page.act(async () => page.button("Reintentar").click());
    await page.act(async () => complete());
    assert.equal(alert()?.textContent ?? null, null);
    assert.equal(status(), "Guardado");
    assert.equal(below(page.button(label), page.host.querySelector('[role="status"]')!), true);
    assert.equal(page.button(label).disabled, true);
    assert.deepEqual(writes, Array(2).fill({ kind: "avatar", token: "plum", mark: "initials" }));
    await page.act(async () => page.radio("Esmeralda").click());
    assert.equal(status(), "");
    assert.equal(page.button(label).disabled, false);
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("discarding the editor leaves saved identity unchanged", async () => {
  const saved: IdentityAppearance = {
    kind: "avatar",
    token: "teal",
    mark: "initials",
  };
  const writes: IdentityAppearance[] = [];
  const page = await mount(saved, (value) => { writes.push(value); });
  await page.act(async () => page.radio("Ícono predeterminado").click());
  await page.act(async () => page.root.unmount());
  page.host.remove();
  assert.deepEqual(writes, []);
  assert.equal(saved.kind, "avatar");
});
test("removing an image is a draft until explicit save", async () => {
  const saved: IdentityAppearance = {
      kind: "image",
      source: "data:image/png;base64,YQ==",
      rendered: "data:image/png;base64,YQ==",
      width: 10,
      height: 10,
      crop: { mode: "fit", zoom: 1, x: 0, y: 0 },
    },
    writes: IdentityAppearance[] = [];
  const page = await mount(saved, (value) => { writes.push(value); });
  try {
    await page.act(async () => page.button("Quitar imagen").click());
    assert.equal(writes.length, 0);
    await page.act(async () => page.button("Guardar imagen").click());
    assert.deepEqual(writes, [{ kind: "default" }]);
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("a server-refused file leaves the saved image intact", async () => {
  const saved: IdentityAppearance = {
    kind: "image",
    source: "data:image/png;base64,YQ==",
    rendered: "data:image/png;base64,YQ==",
    width: 10,
    height: 10,
    crop: { mode: "fit", zoom: 1, x: 0, y: 0 },
  };
  const writes: string[] = [];
  const page = await mount(saved, (value) => {
    if (value.kind === "image") writes.push(value.file?.type ?? "");
    return Promise.reject(Object.assign(new Error("refused"), { code: "image_media_type_unsupported" }));
  });
  try {
    await pick(page, new File(["<svg/>"], "unsafe.svg", { type: "image/svg+xml" }));
    assert.equal(page.host.querySelector('[role="alert"]')?.textContent ?? "", "");
    await page.act(async () => page.button("Guardar imagen").click());
    assert.match(page.host.querySelector('[role="alert"]')?.textContent ?? "", /No pudimos abrir esa imagen/);
    assert.equal(page.button("Guardar imagen").disabled, true);
    assert.deepEqual(writes, ["image/svg+xml"]);
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("preview uses original CSP-safe data, without canvas encoding", async () => {
  const { previewIdentityFile } = await import("@/lib/identity-upload");
  const image = logo();
  assert.match(await previewIdentityFile(image), /^data:image\/png;base64,/);
});


test("an explicit default identity overrides the prior avatar and stays selected on reopen", async () => {
  const previousEnv = { NODE_ENV: process.env.NODE_ENV, NEXT_PUBLIC_MOCK_AUTH: process.env.NEXT_PUBLIC_MOCK_AUTH };
  Object.assign(process.env, { NODE_ENV: "development", NEXT_PUBLIC_MOCK_AUTH: "true" });
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const { SavedIdentityMark, useIdentityAppearance } = await import("@/components/identity/IdentityMark");
  const { identityKey, saveAppearance, IDENTITY_EVENT } = await import("@/lib/identity-appearance");
  const scope = "person:default-regression";
  let stored: IdentityAppearance | null = null;
  function Probe() {
    stored = useIdentityAppearance(scope);
    return <SavedIdentityMark scope={scope} fallback={<span>Prior avatar</span>} />;
  }
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => root.render(<Probe />));
    assert.equal(host.textContent, "Prior avatar");
    assert.equal(stored, null);
    await act(async () => {
      saveAppearance(localStorage, scope, { kind: "default" });
      window.dispatchEvent(new Event(IDENTITY_EVENT));
    });
    assert.equal(host.textContent, "", "saved default must replace the old avatar");
    assert.ok(host.querySelector("svg"));
    await act(async () => root.render(<Probe key="reopened" />));
    assert.deepEqual(stored, { kind: "default" });
    assert.equal(host.textContent, "");
    Object.assign(process.env, { NODE_ENV: "production" });
    await act(async () => root.render(<Probe key="production" />));
    assert.equal(host.textContent, "Prior avatar", "production ignores local overrides");
  } finally {
    await act(async () => root.unmount());
    host.remove();
    localStorage.removeItem(identityKey(scope));
    Object.assign(process.env, previousEnv);
  }
});

test("one screen shows every choice with one selected and save off until a change", async () => {
  const page = await mount({ kind: "default" }, () => {});
  try {
    assert.equal(page.host.querySelector('[role="tablist"], [role="tab"]'), null);
    assert.ok(page.host.querySelector('[role="radiogroup"][aria-label="Cambiar imagen"]'));
    assert.ok(page.button("Elegir imagen"));
    assert.deepEqual(page.checked(), ["Ícono predeterminado"]);
    assert.equal(page.host.querySelectorAll('input[type="radio"]').length, 4);
    assert.doesNotMatch(page.host.textContent ?? "", /10 MB/);
    assert.equal(page.button("Guardar imagen").disabled, true);
    assert.equal(page.button("Quitar imagen"), undefined);
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("the personal editor keeps its photo words and round preview", async () => {
  const page = await mount({ kind: "default" }, () => {}, false);
  try {
    assert.ok(page.button("Elegir foto"));
    assert.ok(page.button("Guardar foto"));
    assert.match(page.preview().className, /rounded-full/);
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("a chosen color previews its initials, also when saved with the briefcase", async () => {
  const page = await mount({ kind: "avatar", token: "teal", mark: "icon" }, () => {});
  try {
    assert.equal(page.preview().textContent, "LP");
    assert.equal(page.checked().length, 1);
    assert.equal(page.button("Guardar imagen").disabled, false);
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("a picked file fills the upload tile without adding another tile", async () => {
  const writes: IdentityAppearance[] = [];
  const page = await mount({ kind: "default" }, (value) => { writes.push(value); });
  const stub = stubImageDecoder(400, 200);
  try {
    await pick(page, logo());
    assert.equal(page.host.querySelectorAll('input[type="radio"]').length, 4);
    assert.deepEqual(page.checked(), []);
    assert.equal(page.uploadTile().getAttribute("aria-pressed"), "true");
    assert.ok(page.uploadTile().querySelector("img"));
    assert.ok(page.preview().querySelector("img"));
    assert.ok(page.button("Quitar imagen"));
    await page.act(async () => page.button("Guardar imagen").click());
    assert.equal(writes[0].kind, "image");
    assert.deepEqual(writes[0].kind === "image" && writes[0].crop, { mode: "fit", zoom: 1, x: 0, y: 0 });
  } finally {
    stub.restore();
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("the filled tile selects the image first and replaces it once selected", async () => {
  const page = await mount({ kind: "default" }, () => {});
  const stub = stubImageDecoder(400, 200);
  const input = page.host.querySelector<HTMLInputElement>('input[type="file"]')!;
  let opened = 0;
  input.click = () => {
    opened += 1;
  };
  try {
    await pick(page, logo());
    await page.act(async () => page.radio("Ícono predeterminado").click());
    assert.equal(page.uploadTile().getAttribute("aria-pressed"), "false");
    assert.equal(page.uploadTile().getAttribute("aria-label"), "Imagen");
    assert.ok(page.uploadTile().querySelector("img"));
    await page.act(async () => page.uploadTile().click());
    assert.equal(opened, 0);
    assert.equal(page.uploadTile().getAttribute("aria-pressed"), "true");
    assert.equal(page.uploadTile().getAttribute("aria-label"), "Elegir imagen");
    assert.deepEqual(page.checked(), []);
    await page.act(async () => page.uploadTile().click());
    assert.equal(opened, 1);
  } finally {
    stub.restore();
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test.each(["ember", "gold", "slate"] as const)("saved %s still renders without being offered", async (token) => {
  const page = await mount({ kind: "avatar", token, mark: "initials" }, () => {});
  try {
    assert.equal(page.preview().textContent, "LP");
    const { avatarThemeStyle } = await import("@/lib/avatar-theme");
    const expected = { ember: "#051F20", gold: "#0B2B26", slate: "#163832" };
    assert.equal(avatarThemeStyle(token)?.backgroundColor, expected[token]);
    assert.equal(Boolean(page.preview().querySelector("[style*='background-color']")), true);
    assert.deepEqual(page.checked(), []);
    assert.equal(page.button("Guardar imagen").disabled, true);
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("dropping a file on the preview selects it", async () => {
  const page = await mount({ kind: "default" }, () => {});
  const stub = stubImageDecoder(200, 400);
  try {
    const drop = new Event("drop", { bubbles: true, cancelable: true });
    Object.defineProperty(drop, "dataTransfer", { value: { files: [logo()] } });
    await page.act(async () => {
      page.preview().dispatchEvent(drop);
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    assert.equal(page.uploadTile().getAttribute("aria-pressed"), "true");
  } finally {
    stub.restore();
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("every tile carries the one border token and the empty upload tile stays dashed", async () => {
  const page = await mount({ kind: "default" }, () => {});
  const stub = stubImageDecoder(400, 200);
  const border = "border-[var(--segment-thumb-border)]";
  try {
    const tiles = () => [
      page.uploadTile(),
      ...page.host.querySelectorAll<HTMLElement>('[role="radiogroup"] label'),
    ];
    assert.equal(tiles().length, 5);
    for (const tile of tiles()) assert.ok(tile.classList.contains(border), tile.className);
    assert.ok(page.uploadTile().classList.contains("border-dashed"));
    await pick(page, logo());
    assert.ok(page.uploadTile().classList.contains(border));
    assert.equal(page.uploadTile().classList.contains("border-dashed"), false);
  } finally {
    stub.restore();
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("the selected filled tile shows its replace icon where there is no hover", async () => {
  const page = await mount({ kind: "default" }, () => {});
  const stub = stubImageDecoder(400, 200);
  const cue = () => page.uploadTile().querySelector("span.absolute");
  try {
    assert.equal(cue(), null);
    await pick(page, logo());
    assert.ok(cue(), "the icon is on the tile");
    assert.equal(cue()?.classList.contains("opacity-0"), false, "only a device with hover may hide it");
    await page.act(async () => page.radio("Ícono predeterminado").click());
    assert.equal(cue(), null, "a tap on an unselected tile selects, it does not replace");
  } finally {
    stub.restore();
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
test("Quitar imagen waits for a save in flight", async () => {
  let finish = () => {};
  const page = await mount(
    { kind: "default" },
    () => new Promise<void>((resolve) => { finish = resolve; }),
  );
  const stub = stubImageDecoder(400, 200);
  try {
    await pick(page, logo());
    await page.act(async () => page.button("Guardar imagen").click());
    assert.equal(page.button("Quitar imagen").disabled, true);
    await page.act(async () => finish());
    assert.equal(page.button("Quitar imagen").disabled, false);
  } finally {
    stub.restore();
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});
const SPACE = "6038d05e-0000-4000-8000-000000000001";
const STORED_CROP = { mode: "fill", zoom: 2, x: 0.25, y: -0.5 } as const;
type ServerAppearance =
  | Exclude<IdentityAppearance, { kind: "image" }>
  | { kind: "image"; asset_id: string; crop: IdentityCrop };
/** The profile endpoints as the Negocio screen calls them, kept in memory. */
function profileServer(initial: ServerAppearance = { kind: "default" }) {
  const state = {
    appearance: initial,
    revision: 1,
    uploads: 0,
    patches: [] as ServerAppearance[],
  };
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (url: string, init?: RequestInit) => {
    const path = String(url);
    if (path.startsWith("data:") || path.endsWith(".webp"))
      return new Response(new Blob(["image bytes"], { type: "image/webp" }));
    const endpoint = new URL(path, "http://localhost");
    if (endpoint.pathname.endsWith("/appearance/assets")) {
      state.uploads += 1;
      if (new Headers(init?.headers).get("content-type") === "image/svg+xml") {
        return Response.json({ code: "image_media_type_unsupported" }, { status: 415 });
      }
      assert.equal(endpoint.searchParams.get("expected_revision"), String(state.revision));
      state.appearance = { kind: "image", asset_id: "asset-1", crop: JSON.parse(endpoint.searchParams.get("crop")!) };
      state.patches.push(state.appearance);
      state.revision += 1;
    }
    if (init?.method === "PATCH") {
      state.appearance = JSON.parse(String(init.body)).appearance;
      state.patches.push(state.appearance);
      state.revision += 1;
    }
    return Response.json({
      space_id: SPACE,
      name: "La Palma",
      country: "DO",
      currency: "DOP",
      revision: state.revision,
      details: {},
      appearance: state.appearance,
      image:
        state.appearance.kind === "image"
          ? {
              asset_id: state.appearance.asset_id,
              width: 400,
              height: 200,
              source_url: "http://localhost/source.webp",
              rendered_url: "http://localhost/rendered.webp",
            }
          : null,
    });
  }) as typeof fetch;
  return { state, restore: () => { globalThis.fetch = originalFetch; } };
}
/** The Negocio wiring: the editor opens once the saved value is ready, and it starts from what the server last returned. */
async function mountLive() {
  const { useState, useSyncExternalStore } = await import("react");
  const { businessAppearanceState, subscribeBusinessAppearance } = await import("@/lib/business-profile-api");
  const { useBusinessProfile } = await import("@/components/business-app/useBusinessProfile");
  const { useIdentityAppearance } = await import("@/components/identity/IdentityMark");
  const Editor = (await import("@/components/identity/IdentityEditor")).default;
  function Live() {
    const server = useBusinessProfile(SPACE, true, () => {});
    const saved = useIdentityAppearance(`business:${SPACE}`);
    const state = useSyncExternalStore(subscribeBusinessAppearance, () => businessAppearanceState(SPACE));
    const [opened, setOpened] = useState(0);
    if (!saved || state !== "ready") return null;
    return (
      <Editor
        key={opened}
        saved={saved}
        name="La Palma"
        business
        onSave={async (value) => {
          await server.saveAppearance(value);
          setOpened((count) => count + 1);
        }}
      />
    );
  }
  const page = await mountNode(<Live />);
  await settle(page);
  return page;
}
const settle = (page: { act: typeof import("react").act }) =>
  page.act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 30));
  });
async function liveTest(
  initial: ServerAppearance | undefined,
  run: (
    page: Awaited<ReturnType<typeof mountLive>>,
    server: ReturnType<typeof profileServer>,
  ) => Promise<void>,
) {
  const previous = process.env.NEXT_PUBLIC_MOCK_AUTH;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  const server = profileServer(initial);
  const stub = stubImageDecoder(400, 200);
  const page = await mountLive();
  try {
    await run(page, server);
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
    (await import("@/lib/business-profile-api")).clearBusinessAppearance(SPACE);
    stub.restore();
    server.restore();
    if (previous === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
    else process.env.NEXT_PUBLIC_MOCK_AUTH = previous;
  }
}
test("a color saves its old token through the live profile and reopens selected", async () => {
  await liveTest(undefined, async (page, server) => {
    await page.act(async () => page.radio("Menta").click());
    await page.act(async () => page.button("Guardar imagen").click());
    await settle(page);
    assert.deepEqual(server.state.patches, [{ kind: "avatar", token: "plum", mark: "initials" }]);
    assert.deepEqual(page.checked(), ["Menta"]);
    assert.equal(page.preview().textContent, "LP");
    assert.equal(page.button("Guardar imagen").disabled, true);
  });
});
test("a new file uploads once, saves the centered crop, reopens filled, and Quitar imagen clears it", async () => {
  await liveTest(undefined, async (page, server) => {
    await pick(page, logo());
    await page.act(async () => page.button("Guardar imagen").click());
    await settle(page);
    assert.equal(server.state.uploads, 1);
    assert.deepEqual(server.state.patches, [
      { kind: "image", asset_id: "asset-1", crop: { mode: "fit", zoom: 1, x: 0, y: 0 } },
    ]);
    assert.equal(page.uploadTile().getAttribute("aria-pressed"), "true");
    assert.ok(page.uploadTile().querySelector("img"));
    assert.equal(page.button("Guardar imagen").disabled, true);
    await page.act(async () => page.button("Quitar imagen").click());
    await page.act(async () => page.button("Guardar imagen").click());
    await settle(page);
    assert.deepEqual(server.state.patches.at(-1), { kind: "default" });
    assert.deepEqual(page.checked(), ["Ícono predeterminado"]);
    assert.equal(page.uploadTile().querySelector("img"), null);
    assert.equal(page.button("Quitar imagen"), undefined);
    assert.equal(server.state.uploads, 1);
  });
});
test("a rejected file and an unsaved color change preserve the stored crop", async () => {
  const saved = { kind: "image", asset_id: "asset-1", crop: STORED_CROP } as const;
  await liveTest(saved, async (page, server) => {
    assert.equal(page.uploadTile().getAttribute("aria-pressed"), "true");
    assert.ok(page.preview().querySelector("img"));
    assert.equal(page.button("Guardar imagen").disabled, true);
    await pick(page, new File(["<svg/>"], "unsafe.svg", { type: "image/svg+xml" }));
    await page.act(async () => page.button("Guardar imagen").click());
    assert.match(page.host.querySelector('[role="alert"]')?.textContent ?? "", /No pudimos abrir esa imagen/);
    assert.equal(page.button("Guardar imagen").disabled, true);
    await page.act(async () => page.radio("Esmeralda").click());
    assert.equal(page.button("Guardar imagen").disabled, false);
    await page.act(async () => page.uploadTile().click());
    assert.equal(page.button("Guardar imagen").disabled, true);
    assert.deepEqual(server.state.patches, []);
    assert.equal(server.state.uploads, 1);
    assert.deepEqual(server.state.appearance, saved);
  });
});

test.each([
  [false, "Elegir foto", "Predeterminado"],
  [true, "Elegir imagen", "Ícono predeterminado"],
])("the shared editor offers exactly five tiles (Business: %s)", async (business, upload, first) => {
  const page = await mount({ kind: "default" }, () => {}, business);
  try {
    assert.deepEqual([
      page.uploadTile().getAttribute("aria-label"),
      ...[...page.host.querySelectorAll('input[type="radio"]')].map(node => node.getAttribute("aria-label")),
    ], [upload, first, "Esmeralda", "Salvia", "Menta"]);
  } finally {
    await page.act(async () => page.root.unmount());
    page.host.remove();
  }
});

test("Perfil keeps the sliding drawer and saves, restores and removes photos in place", async () => {
  const Dialog = (await import("@/components/sidebar/ProfileDetailsDialog")).default;
  const { createRef, useState } = await import("react");
  const oldFetch = globalThis.fetch;
  const oldAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  const photo = "https://example.test/person.webp";
  const original = { id: "person-1", display_name: "Carla Reyes", email: "ana@example.test", avatar_theme: "plum", photo_url: null };
  let appearance = { ...original, appearance_kind: "color" };
  let stored: string | null = null;
  let releaseRemove: (() => void) | undefined;
  let refuseColor = false;
  let releaseColor: (() => void) | undefined;
  let refuseUpload = false;
  let escapeCount = 0;
  const requests: string[][] = [];
  const saved: unknown[] = [];
  globalThis.fetch = async (url, init) => {
    if (String(url).startsWith("data:")) return oldFetch(url, init);
    if (String(url) === photo) return new Response("bytes", { headers: { "Content-Type": "image/webp" } });
    if (String(url).endsWith("/me")) {
      if (init?.method === "PATCH") {
        const patch = JSON.parse(String(init.body));
        requests.push(["PATCH", patch.appearance_kind]);
        if (refuseColor) {
          await new Promise<void>(resolve => { releaseColor = resolve; });
          return Response.json({ title: "Color save failed" }, { status: 503 });
        }
        appearance = { ...appearance, ...patch };
      }
      return Response.json({ user: appearance, photo_url: stored });
    }
    const endpoint = new URL(String(url), "http://localhost");
    assert.equal(endpoint.pathname.endsWith("/me/photo"), true);
    if (init?.method === "PUT") assert.deepEqual(JSON.parse(endpoint.searchParams.get("crop")!), { mode: "fill", zoom: 1, x: 0, y: 0 });
    requests.push([init?.method ?? "", new Headers(init?.headers).get("content-type") ?? ""]);
    if (init?.method === "PUT") {
      if (refuseUpload) return Response.json({ title: "Photo save failed" }, { status: 503 });
      stored = photo;
      appearance.appearance_kind = "photo";
      return Response.json({ user: appearance, photo_url: stored });
    }
    await new Promise<void>(resolve => { releaseRemove = resolve; });
    stored = null;
    appearance.appearance_kind = "color";
    return new Response(null, { status: 204 });
  };
  const stub = stubImageDecoder(120, 120);
  const noop = () => {};
  const props = { accountKind: "registered", closeProfileModal: noop, onEscape: () => { escapeCount += 1; }, returnFocusRef: createRef(), avatarClassName: "", stopEditingName: noop, stopEditingPreferredName: noop } as unknown as ComponentProps<typeof Dialog>;
  function Screen() {
    const [profile, setProfile] = useState(props.profile ?? original as unknown as NonNullable<typeof props.profile>);
    const [open, setOpen] = useState(true);
    if (!open) return <button onClick={() => setOpen(true)}>Reabrir perfil</button>;
    return <Dialog {...props} profile={profile} closeProfileModal={() => setOpen(false)} onProfileSaved={(user) => {
      saved.push(user.photo_url);
      setProfile(user);
    }} />;
  }
  let page: Awaited<ReturnType<typeof mount>> | undefined;
  try {
    page = await mountNode(<Screen />);
    const button = (label: string) => [...document.querySelectorAll("button")].find(node =>
      node.getAttribute("aria-label") === label || node.textContent === label);
    const trigger = () => document.querySelector<HTMLButtonElement>("[data-avatar-theme-trigger]")!;
    const drawer = () => document.querySelector<HTMLDivElement>("#argus-avatar-theme-drawer");
    const radio = (label: string) => drawer()!.querySelector<HTMLButtonElement>(`[role="radio"][aria-label="${label}"]`)!;
    const tabStops = () => [...drawer()!.querySelectorAll<HTMLButtonElement>('[role="radio"]')]
      .filter(node => node.tabIndex === 0).map(node => node.getAttribute("aria-label"));
    const alert = () => drawer()?.querySelector('[role="alert"]')?.textContent;
    const escape = () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true }));
    const tick = () => new Promise(resolve => setTimeout(resolve, 25));

    assert.equal(trigger().textContent, "CR");
    assert.equal(drawer()?.hasAttribute("inert"), true);
    assert.equal(drawer()?.getAttribute("aria-hidden"), "true");
    assert.equal(drawer()?.classList.contains("grid-rows-[0fr]"), true);
    await page.act(async () => { trigger().click(); await tick(); });
    assert.equal(drawer()?.hasAttribute("inert"), false);
    assert.equal(drawer()?.classList.contains("grid-rows-[1fr]"), true);
    assert.equal(drawer()?.classList.contains("transition-[grid-template-rows,margin,opacity]"), true);
    assert.equal(drawer()?.classList.contains("duration-200"), true);
    assert.equal(Boolean(document.querySelector('[data-testid="identity-editor"]')), false);
    assert.equal(Boolean(button("Guardar foto")), false);
    assert.equal(trigger().textContent, "CR");
    assert.deepEqual([...drawer()!.querySelectorAll('[role="radio"]')].map(node => node.getAttribute("aria-label")),
      ["Elegir foto", "Predeterminado", "Esmeralda", "Salvia", "Menta"]);
    assert.deepEqual(tabStops(), ["Menta"]);
    assert.equal(document.activeElement?.getAttribute("aria-label"), "Menta");
    await page.act(async () => { escape(); await tick(); });
    assert.equal(drawer()?.hasAttribute("inert"), true);
    assert.equal(document.activeElement?.hasAttribute("data-avatar-theme-trigger"), true);
    assert.equal(escapeCount, 0);
    await page.act(async () => { escape(); });
    assert.equal(escapeCount, 1);

    await page.act(async () => trigger().click());
    const input = drawer()!.querySelector<HTMLInputElement>('input[type="file"]')!;
    let chooser = 0;
    input.addEventListener("click", () => { chooser += 1; });
    await page.act(async () => radio("Elegir foto").click());
    assert.equal(chooser, 1);
    Object.defineProperty(input, "files", { configurable: true, value: [logo()] });
    const pickFile = () => page!.act(async () => { input.dispatchEvent(new Event("change", { bubbles: true })); await tick(); });
    refuseUpload = true;
    await pickFile();
    assert.equal(alert()?.includes("No pudimos guardar la imagen."), true);
    assert.equal(stored, null);
    refuseUpload = false;
    await pickFile();
    assert.deepEqual(requests, [["PUT", "image/png"], ["PUT", "image/png"]]);
    assert.deepEqual(saved, [photo]);
    assert.equal(alert(), undefined);
    await settle(page);
    assert.match(radio("Foto")?.querySelector("img")?.getAttribute("src") ?? "", /^data:image\/webp;base64,/);
    assert.deepEqual(tabStops(), ["Foto"]);

    await page.act(async () => radio("Foto").click());
    assert.equal(chooser, 2, "the selected photo opens the chooser to replace it");
    refuseUpload = true;
    await pickFile();
    assert.equal(alert()?.includes("No pudimos guardar la imagen."), true);
    assert.equal(stored, photo, "a failed replacement keeps the stored photo");
    assert.deepEqual(saved, [photo]);
    assert.deepEqual(tabStops(), ["Foto"]);
    assert.match(radio("Foto")?.querySelector("img")?.getAttribute("src") ?? "", /^data:image\/webp;base64,/);
    refuseUpload = false;
    await pickFile();
    assert.deepEqual(requests.slice(2), [["PUT", "image/png"], ["PUT", "image/png"]]);
    assert.deepEqual(saved, [photo, photo]);
    assert.equal(alert(), undefined);
    await settle(page);

    refuseColor = true;
    await page.act(async () => radio("Esmeralda").click());
    assert.deepEqual(tabStops(), ["Esmeralda"], "the color shows before the server answers");
    assert.equal(trigger().querySelector("img")?.getAttribute("src") ?? null, null);
    assert.equal(radio("Esmeralda").classList.contains("cursor-wait"), true);
    await page.act(async () => releaseColor?.());
    assert.equal(alert(), "No pudimos actualizar el color de tu avatar todavía.");
    assert.deepEqual(tabStops(), ["Foto"], "a failed optimistic color rolls back to the photo");
    assert.equal(stored, photo);
    refuseColor = false;
    await page.act(async () => {
      radio("Foto").dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowRight", bubbles: true }));
    });
    assert.deepEqual(tabStops(), ["Predeterminado"], "keyboard navigation selects and saves immediately");
    assert.equal(document.activeElement?.getAttribute("aria-label"), "Predeterminado");
    assert.deepEqual(requests.at(-1), ["PATCH", "color"]);
    assert.equal(trigger().querySelector("img")?.getAttribute("src") ?? null, null);
    assert.equal(stored, photo);
    assert.equal(alert(), undefined);
    await page.act(async () => radio("Foto").click());
    assert.deepEqual(requests.at(-1), ["PATCH", "photo"]);
    assert.equal(chooser, 2, "with a color active the photo dot restores the stored photo");
    await settle(page);
    assert.match(trigger().querySelector("img")?.getAttribute("src") ?? "", /^data:image\/webp;base64,/);
    await page.act(async () => radio("Esmeralda").click());
    assert.equal(appearance.appearance_kind, "color");
    assert.equal(appearance.avatar_theme, "teal");
    assert.equal(stored, photo);
    assert.equal(Boolean(button("Quitar imagen")), true);
    await page.act(async () => button("Quitar imagen")!.click());
    assert.equal(drawer()?.querySelector('[role="radiogroup"]')?.getAttribute("aria-busy"), "true");
    assert.equal(radio("Foto")?.getAttribute("aria-busy"), "true");
    await page.act(async () => releaseRemove?.());
    assert.equal(drawer()?.querySelector('[role="radiogroup"]')?.getAttribute("aria-busy") ?? null, null);
    assert.equal(Boolean(radio("Elegir foto")?.querySelector("img")), false);
    assert.equal(Boolean(button("Quitar imagen")), false);
    assert.equal(requests.at(-1)?.[0], "DELETE");
    assert.equal(saved.at(-1), null);
    assert.equal(appearance.avatar_theme, "teal");

    // Closing Perfil unmounts the busy edit, not the shared profile writer.
    refuseColor = true;
    await page.act(async () => radio("Salvia").click());
    assert.equal(radio("Salvia").classList.contains("cursor-wait"), true);
    await page.act(async () => button("Cerrar perfil")!.click());
    await page.act(async () => button("Reabrir perfil")!.click());
    await page.act(async () => trigger().click());
    assert.deepEqual(tabStops(), ["Esmeralda"]);
    await page.act(async () => releaseColor?.());
    assert.equal(alert(), undefined, "a late refusal belongs to the closed edit");
    assert.equal(drawer()?.hasAttribute("inert"), false);
    assert.deepEqual(tabStops(), ["Esmeralda"]);
  } finally {
    if (page) {
      await page.act(async () => page!.root.unmount());
      page.host.remove();
    }
    stub.restore();
    globalThis.fetch = oldFetch;
    if (oldAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
    else process.env.NEXT_PUBLIC_MOCK_AUTH = oldAuth;
  }
});
