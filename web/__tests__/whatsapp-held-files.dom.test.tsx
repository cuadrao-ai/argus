import { afterAll, afterEach, beforeAll, expect, jest, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider } from "react-i18next";
import i18next from "i18next";
import WhatsAppHeldFiles from "@/components/settings/WhatsAppHeldFiles";
import { ToastBoundary } from "@/components/business-app/foundation/ToastViewport";
import { clearToasts } from "@/components/business-app/foundation/toasts";
import { ReadCacheContext } from "@/components/business-app/read-cache-context";
import { noticesChanged, onNoticesChanged } from "@/lib/notice-nudges";
import { createReadCache, NO_READ_CACHE } from "@/lib/read-cache";
import spanish from "@/public/locales/es-419/common.json";
import type { WhatsAppHeldFile } from "@/lib/whatsapp-link-api";

const i18n = i18next.createInstance();
const originalFetch = globalThis.fetch;
const mockAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
let root: Root;

beforeAll(async () => {
  GlobalRegistrator.register({ url: "http://localhost" });
  // Rows leave at once here unless a test records their motion.
  Element.prototype.animate = undefined as never;
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } } });
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  clearToasts();
});
afterEach(async () => {
  if (root) await act(async () => root.unmount());
  document.body.replaceChildren();
  clearToasts();
  globalThis.fetch = originalFetch;
});
afterAll(async () => {
  if (mockAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = mockAuth;
  await GlobalRegistrator.unregister();
});

const held = (reason: WhatsAppHeldFile["reason"], reading = false): WhatsAppHeldFile & { reading?: boolean } => ({
  id: reason, reason, ...(reading ? { reading } : {}), media_type: "image/jpeg",
  held_at: new Date().toISOString(), expires_at: new Date(Date.now() + 7 * 86400000).toISOString(),
  preview_url: "/api/v1/whatsapp/held-files/" + reason + "/preview",
});
const businesses = ["Taller de prueba", "Colmado de prueba", "Imprenta de prueba"].map((name, i) => ({ name, space_id: String(i) }));

/** `first` answers the first list read in place of the server; `network.next` does so for the next one. `cache` is what the person's earlier visits kept. */
async function open(files = [held("no_buyer_rnc")], receiving = businesses, first: Promise<Response> | null = null, cache = NO_READ_CACHE) {
  const submitted: unknown[] = [];
  const pending = Promise.withResolvers<Response>();
  const network = { listUnavailable: false, lists: 0, next: first };
  const view = { files, receiving_businesses: receiving };
  globalThis.fetch = (async (input, init) => {
    const path = new URL(String(input)).pathname;
    if (path.endsWith("/assign")) {
      submitted.push(JSON.parse(String(init?.body)));
      return pending.promise;
    }
    if (path.endsWith("/preview")) return new Response(new Blob(["fixture"], { type: "image/jpeg" }));
    if (path.endsWith("/held-files")) {
      network.lists += 1;
      const waiting = network.next;
      network.next = null;
      if (waiting) return waiting;
      return network.listUnavailable ? new Response(null, { status: 503 }) : Response.json(view);
    }
    throw new Error(path);
  }) as typeof fetch;
  const host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  const counts: number[] = [];
  await act(async () => root.render(<I18nextProvider i18n={i18n}><ToastBoundary><ReadCacheContext.Provider value={cache}>
    <WhatsAppHeldFiles onBack={() => {}} onCountChange={count => counts.push(count)} />
  </ReadCacheContext.Provider></ToastBoundary></I18nextProvider>));
  return { pending, view, submitted, counts, network };
}
const button = (text: string) => [...document.querySelectorAll("button")].find(node => node.textContent === text)!;
const click = async (el: HTMLElement) => act(async () => el.click());
const option = (name: string) => [...document.querySelectorAll<HTMLElement>('[role="option"]')].find(el => el.textContent === name)!;
const unavailable = () => new Response(null, { status: 503 });
const failureLine = () => document.querySelector('[role="alert"]')?.textContent ?? null;
const failureWithRetry = spanish.settings.whatsapp.problem_failed + spanish.common.retry;
const shownRows = () => [...document.querySelectorAll<HTMLElement>("[data-held-file]")].filter(row => !row.hidden).map(row => row.dataset.heldFile);
const busyRows = () => [...document.querySelectorAll<HTMLElement>("[data-held-file]")].filter(row => row.getAttribute("aria-busy") === "true").map(row => row.dataset.heldFile);
const toastText = () => document.querySelector('[data-testid="toast"]')?.textContent ?? null;
const assignedTo = (name: string) => spanish.settings.whatsapp.held.assigned.replace("{{business}}", name);
type HappyWindow = Window & { happyDOM: { settings: { device: { prefersReducedMotion: string } } } };

/** Records each motion the rows play; the test finishes each one by hand. */
function recordMotion(reduced: boolean) {
  const motions: { frames: Keyframe[]; duration: number; easing: string; finish: () => void; cancelled: boolean }[] = [];
  const animate = Element.prototype.animate;
  const height = Object.getOwnPropertyDescriptor(HTMLElement.prototype, "offsetHeight")!;
  const device = (window as unknown as HappyWindow).happyDOM.settings.device;
  device.prefersReducedMotion = reduced ? "reduce" : "no-preference";
  Object.defineProperty(HTMLElement.prototype, "offsetHeight", { configurable: true, get: () => 132 });
  Element.prototype.animate = function (frames: Keyframe[], options: KeyframeAnimationOptions) {
    const ended = Promise.withResolvers<Animation>();
    const animation = { finished: ended.promise, cancel() { motion.cancelled = true; ended.reject(new DOMException("cancelled", "AbortError")); } } as unknown as Animation;
    const motion = { frames, duration: Number(options.duration), easing: String(options.easing), finish: () => ended.resolve(animation), cancelled: false };
    motions.push(motion);
    return animation;
  } as typeof animate;
  const played = () => motions.map(({ frames, duration, easing }) => ({ frames, duration, easing }));
  const finish = (index: number) => act(async () => motions[index].finish());
  const restore = () => {
    Element.prototype.animate = animate;
    Object.defineProperty(HTMLElement.prototype, "offsetHeight", height);
    device.prefersReducedMotion = "no-preference";
  };
  return { motions, played, finish, restore };
}

test("a chosen eligible Business receives the held file only after confirmation", async () => {
  const { submitted, pending, view, counts } = await open();
  expect(document.body.textContent).toContain("El documento no trae RNC del comprador");
  expect(document.body.textContent).toContain("Se borra en 7 días");
  expect(button("Asignar").disabled).toBe(true);
  await click(button("Elige un negocio"));
  expect(document.querySelectorAll('[role="option"]')).toHaveLength(3);
  await click(option(businesses[0].name));
  await click(button("Asignar"));
  expect(submitted).toEqual([{ business_id: "0" }]);
  expect([shownRows(), toastText()]).toEqual([[], null]);
  view.files = [];
  await act(async () => pending.resolve(new Response(null, { status: 204 })));
  expect(document.activeElement?.textContent).toBe("Todo al día");
  expect(counts.at(-1)).toBe(0);
  expect(toastText()).toBe(assignedTo("Taller de prueba"));
});

test("the assigned row fades and slides, then folds from its measured height, and the toast waits for the fold", async () => {
  const motion = recordMotion(false);
  try {
    const { pending, view } = await open([held("no_buyer_rnc"), held("no_match")], [businesses[0]]);
    await click([...document.querySelectorAll("button")].filter(node => node.textContent === "Asignar")[0]);
    expect(motion.played()).toEqual([
      { frames: [{ opacity: 1, transform: "none" }, { opacity: 0, transform: "translateX(8px)" }], duration: 150, easing: "ease-out" },
    ]);
    expect(shownRows()).toEqual(["no_buyer_rnc", "no_match"]);
    await motion.finish(0);
    expect(motion.played().slice(1)).toEqual([
      { frames: [{ height: "132px", overflow: "hidden" }, { height: "0px", paddingBlock: "0px", overflow: "hidden" }], duration: 260, easing: "cubic-bezier(.2,0,0,1)" },
    ]);
    view.files = [held("no_match")];
    await act(async () => pending.resolve(new Response(null, { status: 204 })));
    expect([document.querySelectorAll("[data-held-file]").length, toastText()]).toEqual([2, null]);
    await motion.finish(1);
    expect([shownRows(), toastText(), motion.motions.some(played => played.cancelled)]).toEqual([["no_match"], assignedTo("Taller de prueba"), false]);
  } finally { motion.restore(); }
});

test("with reduced motion the assigned row only fades, briefly", async () => {
  const motion = recordMotion(true);
  try {
    await open([held("no_buyer_rnc")], [businesses[0]]);
    await click(button("Asignar"));
    expect(motion.played()).toEqual([{ frames: [{ opacity: 1 }, { opacity: 0 }], duration: 120, easing: "ease-out" }]);
    await motion.finish(0);
    expect([motion.motions.length, shownRows()]).toEqual([1, []]);
  } finally { motion.restore(); }
});

test("a refusal during the exit brings the row back as it was, with the failure line and no toast", async () => {
  const motion = recordMotion(false);
  try {
    const { pending, network } = await open([held("no_buyer_rnc")], [businesses[0]]);
    await click(button("Asignar"));
    network.next = Promise.withResolvers<Response>().promise;
    await act(async () => pending.resolve(new Response(null, { status: 500 })));
    expect([shownRows(), failureLine(), toastText(), motion.motions.map(played => played.cancelled)]).toEqual([["no_buyer_rnc"], spanish.settings.whatsapp.problem_failed, null, [true]]);
  } finally { motion.restore(); }
});

test("only the row being assigned says it is busy, and only until the request ends", async () => {
  const { pending } = await open([held("no_buyer_rnc"), held("no_match")], [businesses[0]]);
  expect(busyRows()).toEqual([]);
  await click([...document.querySelectorAll("button")].filter(node => node.textContent === "Asignar")[0]);
  expect(busyRows()).toEqual(["no_buyer_rnc"]);
  await act(async () => pending.resolve(new Response(null, { status: 500 })));
  expect([busyRows(), shownRows()]).toEqual([[], ["no_buyer_rnc", "no_match"]]);
});

test("a lost grant leaves the file and removes that Business from the next picker", async () => {
  const { pending, view } = await open();
  await click(button("Elige un negocio"));
  await click(option(businesses[1].name));
  await click(button("Asignar"));
  expect(shownRows()).toEqual([]);
  view.receiving_businesses = [businesses[0], businesses[2]];
  await act(async () => pending.resolve(Response.json({ code: "business_permission_denied" }, { status: 403 })));
  expect([shownRows(), toastText()]).toEqual([["no_buyer_rnc"], null]);
  expect(document.querySelector('[role="alert"]')?.textContent).toBe(spanish.workspace_setup_preview.upload_denied);
  expect(button("Asignar").disabled).toBe(true);
  await click(document.querySelector<HTMLButtonElement>('[aria-haspopup="listbox"]')!);
  expect(option(businesses[1].name) === undefined).toBe(true);
  expect(option(businesses[2].name)).toBeDefined();
});

test("tomorrow and failed reads can go to the single Business", async () => {
  await open([held("held_read_cap"), held("read_failed")], [businesses[0]]);
  expect(document.querySelector('[aria-haspopup="listbox"]') === null).toBe(true);
  expect(document.body.textContent).toContain(spanish.business.file_read.held_day);
  expect(document.body.textContent).toContain(spanish.business.bandeja.label.cant_read);
  expect([...document.querySelectorAll("button")].filter(el => el.textContent === "Asignar").map(el => el.disabled)).toEqual([false, false]);
});

test("without an eligible Business files stay visible with the setup notice", async () => {
  await open([held("no_eligible_business")], []);
  expect(document.body.textContent).toContain("Sin leer");
  expect(document.body.textContent).toContain(spanish.settings.whatsapp.setup_title);
  expect(button("Asignar") === undefined).toBe(true);
});

test("desktop picker moves focus with arrows and Escape restores its trigger", async () => {
  await open();
  const trigger = button("Elige un negocio");
  trigger.focus();
  await click(trigger);
  const first = option(businesses[0].name);
  expect(document.activeElement === first).toBe(true);
  await act(async () => first.dispatchEvent(new KeyboardEvent("keydown", { key: "ArrowDown", bubbles: true })));
  expect(document.activeElement === option(businesses[1].name)).toBe(true);
  await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
  expect(document.querySelector('[role="listbox"]') === null).toBe(true);
  expect(document.activeElement === trigger).toBe(true);
});

test("the phone opens a content-fit sheet and choosing moves focus to Assign", async () => {
  const originalWidth = window.innerWidth;
  window.innerWidth = 390;
  try {
    await open();
    const trigger = button("Elige un negocio");
    await click(trigger);
    const sheet = document.querySelector('[role="dialog"]');
    expect(sheet?.getAttribute("data-snap")).toBe("fit");
    await click(option(businesses[2].name));
    await act(async () => { await new Promise<void>(resolve => requestAnimationFrame(() => resolve())); });
    expect(document.querySelector('[role="dialog"]') === null).toBe(true);
    expect(document.activeElement === button("Asignar")).toBe(true);
    expect(trigger.textContent).toBe(businesses[2].name);
  } finally {
    window.innerWidth = originalWidth;
  }
});

test("a file the server calls busy stays out until the list read, and comes back if the read still has it", async () => {
  const motion = recordMotion(false);
  try {
    const { pending, network } = await open([held("no_match")], [businesses[0]]);
    await click(button("Asignar"));
    await motion.finish(0);
    await motion.finish(1);
    const read = Promise.withResolvers<Response>();
    network.next = read.promise;
    await act(async () => pending.resolve(Response.json({ code: "document_busy" }, { status: 409 })));
    expect([shownRows(), failureLine()]).toEqual([[], null]);
    await act(async () => read.resolve(Response.json({ files: [held("no_match")], receiving_businesses: [businesses[0]] })));
    expect([shownRows(), failureLine(), toastText(), motion.motions.map(played => played.cancelled)]).toEqual([["no_match"], null, null, [true, true]]);
  } finally { motion.restore(); }
});

for (const code of ["held_file_already_assigned", "held_file_unavailable"]) test(`a settled file leaves and says so once: ${code}`, async () => {
  const { pending, view } = await open([held("no_match")], [businesses[0]]);
  await click(button("Asignar"));
  view.files = [];
  await act(async () => pending.resolve(Response.json({ code }, { status: 409 })));
  expect(shownRows()).toEqual([]);
  expect(toastText()).toContain("Ese archivo ya no está.");
});

test("a read starting after selection reconciles the pending file out of the list", async () => {
  const { pending, view } = await open([held("no_match")], [businesses[0]]);
  expect(document.body.textContent).toContain("No encontramos a qué negocio va");
  await click(button("Asignar"));
  view.files = [];
  await act(async () => pending.resolve(Response.json({ code: "document_busy" }, { status: 409 })));
  expect(button("Asignar") === undefined).toBe(true);
  expect(document.body.textContent?.includes("Leyendo…")).toBe(false);
  expect(document.querySelector('[data-testid="toast"]') === null).toBe(true);
});

test("one adoption reconciles all held rows the server assigned together", async () => {
  const { pending, view, counts } = await open([held("no_buyer_rnc"), held("no_match")], [businesses[0]]);
  await click(button("Asignar"));
  view.files = [];
  await act(async () => pending.resolve(new Response(null, { status: 204 })));
  expect(counts.at(-1)).toBe(0);
  expect(document.activeElement?.textContent).toBe("Todo al día");
});

test("a failed refresh after adoption preserves the confirmed removal and allows retry", async () => {
  const { pending, network, view, counts, submitted } = await open([held("no_buyer_rnc"), held("no_match")], [businesses[0]]);
  await click(button("Asignar"));
  view.files = [];
  network.listUnavailable = true;
  await act(async () => pending.resolve(new Response(null, { status: 204 })));
  expect(counts.at(-1)).toBe(1);
  expect(document.body.textContent).not.toContain("El documento no trae RNC del comprador");
  expect(document.body.textContent).toContain("Archivo asignado a Taller de prueba.");
  expect(document.querySelector('[role="alert"]')).toBeTruthy();
  network.listUnavailable = false;
  await click(button(spanish.common.retry));
  expect(counts.at(-1)).toBe(0);
  expect(submitted).toHaveLength(1);
});

test("refusal of the sole Business requires a new choice even if exactly one replacement is eligible", async () => {
  const { pending, view, submitted } = await open([held("no_buyer_rnc")], [businesses[0]]);
  await click(button("Asignar"));
  view.receiving_businesses = [businesses[1]];
  await act(async () => pending.resolve(Response.json({ code: "business_permission_denied" }, { status: 403 })));
  expect(document.querySelector('[role="alert"]')?.textContent).toBe(spanish.workspace_setup_preview.upload_denied);
  expect(button("Asignar").disabled).toBe(true);
  const trigger = document.querySelector<HTMLButtonElement>('[aria-haspopup="listbox"]')!;
  expect(trigger.textContent).toBe(businesses[0].name);
  await click(trigger);
  expect(option(businesses[0].name) === undefined).toBe(true);
  await click(option(businesses[1].name));
  expect(button("Asignar").disabled).toBe(false);
  expect(submitted).toEqual([{ business_id: businesses[0].space_id }]);
});

test("a change in the person's notices reads the list again, and a read nobody asked for fails without a word", async () => {
  const { view, network, counts } = await open([held("no_buyer_rnc")]);
  view.files = [held("no_buyer_rnc"), held("no_match")];
  await act(async () => noticesChanged());
  expect(counts.at(-1)).toBe(2);
  expect(document.body.textContent).toContain(spanish.settings.whatsapp.held.reason.no_match);

  network.listUnavailable = true;
  await act(async () => noticesChanged());
  expect(network.lists).toBe(3);
  expect(counts.at(-1)).toBe(2);
  expect(document.querySelector('[role="alert"]') === null).toBe(true);
});

test("an assign says the person's notices changed, and reads its own list once", async () => {
  let heard = 0;
  const stop = onNoticesChanged(() => { heard += 1; });
  const { pending, view, network } = await open([held("no_buyer_rnc")], [businesses[0]]);
  await click(button("Asignar"));
  expect(heard).toBe(0);
  view.files = [];
  await act(async () => pending.resolve(new Response(null, { status: 204 })));
  stop();
  expect(heard).toBe(1);
  expect(network.lists).toBe(2);
});

test("a change during the first read still ends in the failure line with Reintentar, whichever read fails", async () => {
  const first = Promise.withResolvers<Response>();
  const { network } = await open([held("no_buyer_rnc")], businesses, first.promise);
  expect(document.querySelector('[role="status"]')?.textContent).toBe(spanish.common.loading);

  network.listUnavailable = true;
  await act(async () => noticesChanged());
  await act(async () => first.resolve(unavailable()));
  expect(network.lists).toBe(2);
  expect([failureLine(), document.querySelector('[role="status"]') === null]).toEqual([failureWithRetry, true]);

  network.listUnavailable = false;
  await click(button(spanish.common.retry));
  expect([failureLine(), document.body.textContent?.includes(spanish.settings.whatsapp.held.reason.no_buyer_rnc)]).toEqual([null, true]);
});

test.each([
  ["before", true],
  ["after", false],
] as const)("a first read that fails %s a change's read lands leaves no failure line over the list", async (_, failsFirst) => {
  const first = Promise.withResolvers<Response>();
  const { network } = await open([held("no_buyer_rnc")], businesses, first.promise);
  const fail = () => act(async () => first.resolve(unavailable()));
  const shown = () => [failureLine(), document.body.textContent?.includes(spanish.settings.whatsapp.held.reason.no_buyer_rnc)];
  if (failsFirst) {
    await fail();
    expect(shown()).toEqual([failureWithRetry, false]);
  }

  await act(async () => noticesChanged());
  if (!failsFirst) await fail();
  expect([network.lists, ...shown()]).toEqual([2, null, true]);
});

test("held files never poll, even if a cached answer still has the retired reading field", async () => {
  jest.useFakeTimers();
  try {
    const { network, counts } = await open([held("no_match", true)], [businesses[0]]);
    await act(async () => { jest.advanceTimersByTime(9000); });
    expect([network.lists, counts.at(-1)]).toEqual([1, 1]);
    expect(document.body.textContent?.includes("Leyendo…")).toBe(false);
    await act(async () => noticesChanged());
    expect(network.lists).toBe(2);
  } finally { jest.useRealTimers(); }
});

const reasonShown = (reason: "no_buyer_rnc" | "no_match") => document.body.textContent?.includes(spanish.settings.whatsapp.held.reason[reason]) ?? false;

test("a change that arrives during the read after an assign gets exactly one more read, and the list shows what it brings", async () => {
  const { pending, view, network, counts } = await open([held("no_buyer_rnc")], [businesses[0]]);
  await click(button("Asignar"));
  const afterAssign = Promise.withResolvers<Response>();
  network.next = afterAssign.promise;
  await act(async () => pending.resolve(new Response(null, { status: 204 })));
  expect(network.lists).toBe(2);

  view.files = [held("no_match")];
  await act(async () => noticesChanged());
  await act(async () => noticesChanged());
  expect(network.lists).toBe(2);
  await act(async () => afterAssign.resolve(Response.json({ files: [], receiving_businesses: [businesses[0]] })));
  expect([network.lists, counts.at(-1), reasonShown("no_match")]).toEqual([3, 1, true]);
});

test("any number of changes during a read get exactly one more read, after it", async () => {
  const first = Promise.withResolvers<Response>();
  const { view, network, counts } = await open([held("no_buyer_rnc")], businesses, first.promise);
  await act(async () => noticesChanged());
  await act(async () => noticesChanged());
  await act(async () => noticesChanged());
  expect(network.lists).toBe(1);

  view.files = [held("no_buyer_rnc"), held("no_match")];
  await act(async () => first.resolve(Response.json({ files: [held("no_buyer_rnc")], receiving_businesses: businesses })));
  expect([network.lists, counts.at(-1), reasonShown("no_match")]).toEqual([2, 2, true]);
});

test("the answer of a read that was out when an assign started does not come back over the assign", async () => {
  const { pending, view, network, counts } = await open([held("no_buyer_rnc"), held("no_match")], [businesses[0]]);
  const before = Promise.withResolvers<Response>();
  network.next = before.promise;
  await act(async () => noticesChanged());
  expect(network.lists).toBe(2);

  await click([...document.querySelectorAll("button")].filter(node => node.textContent === "Asignar")[0]);
  view.files = [held("no_match")];
  await act(async () => pending.resolve(new Response(null, { status: 204 })));
  expect([network.lists, counts.at(-1), reasonShown("no_buyer_rnc")]).toEqual([3, 1, false]);
  await act(async () => before.resolve(Response.json({ files: [held("no_buyer_rnc"), held("no_match")], receiving_businesses: [businesses[0]] })));
  expect([network.lists, counts.at(-1), reasonShown("no_buyer_rnc")]).toEqual([3, 1, false]);
});

test("with the list on screen, the one more read that a change gets fails without a word", async () => {
  const { network, counts } = await open([held("no_buyer_rnc")]);
  const during = Promise.withResolvers<Response>();
  network.next = during.promise;
  await act(async () => noticesChanged());
  network.listUnavailable = true;
  await act(async () => noticesChanged());
  await act(async () => during.resolve(Response.json({ files: [held("no_buyer_rnc")], receiving_businesses: businesses })));
  expect([network.lists, failureLine(), counts.at(-1)]).toEqual([3, null, 1]);
});

test("a change's read that lands keeps the failure line of the person's own assign", async () => {
  const { pending, network } = await open([held("no_buyer_rnc")], [businesses[0]]);
  await click(button("Asignar"));
  await act(async () => pending.resolve(new Response(null, { status: 500 })));
  expect([network.lists, failureLine(), shownRows(), toastText()]).toEqual([2, spanish.settings.whatsapp.problem_failed, ["no_buyer_rnc"], null]);

  await act(async () => noticesChanged());
  expect([network.lists, failureLine()]).toEqual([3, spanish.settings.whatsapp.problem_failed]);
});

test("a list kept from an earlier visit shows at once, and the read on opening still says so when it fails", async () => {
  const kept = createReadCache();
  await open([held("no_buyer_rnc")], businesses, null, kept);
  await act(async () => root.unmount());

  const { network } = await open([held("no_buyer_rnc")], businesses, Promise.resolve(unavailable()), kept);
  expect([network.lists, failureLine(), reasonShown("no_buyer_rnc")]).toEqual([1, failureWithRetry, true]);
});

test("a read that comes back after the screen closed starts no other", async () => {
  const first = Promise.withResolvers<Response>();
  const { network } = await open([held("no_buyer_rnc")], businesses, first.promise);
  await act(async () => noticesChanged());
  const left = network.lists;
  await act(async () => root.render(null));
  await act(async () => first.resolve(Response.json({ files: [held("no_buyer_rnc")], receiving_businesses: businesses })));
  expect(network.lists - left).toBe(0);
});
