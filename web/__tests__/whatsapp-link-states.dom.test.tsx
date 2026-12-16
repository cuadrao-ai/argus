import { afterAll, afterEach, beforeAll, expect, jest, setSystemTime, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import i18next from "i18next";
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { I18nextProvider } from "react-i18next";
import WhatsAppLinkModal from "../components/settings/WhatsAppLinkModal";
import { SettingsWindowSection } from "../components/settings/SettingsSurface";
import { NO_CHANGES, WHATSAPP_LINK_CHANGED, WorkspaceChangesContext, type WorkspaceChange } from "../components/business-app/workspace-changes";
import { whatsappDisclosure } from "./fixtures/whatsapp-disclosure";
import { noticesChanged } from "../lib/notice-nudges";
import spanish from "../public/locales/es-419/common.json";

import english from "../public/locales/en/common.json";

const eligible = [
  { space_id: "synthetic-business", name: "Taller de prueba", tax_id: { type: "rnc", value: "131456782" } },
  { space_id: "synthetic-cedula", name: "Colmado de prueba", tax_id: { type: "cedula", value: "00112345678" } },
];
const notice = whatsappDisclosure["es-419"].disclosure;
const message = "CUADRAO K7P2M9XQ";
const url = "https://wa.me/18095550100?text=CUADRAO%20K7P2M9XQ";
const originalFetch = globalThis.fetch;
const originalAuth = process.env.NEXT_PUBLIC_MOCK_AUTH;
const i18n = i18next.createInstance();
let root: Root | null;

beforeAll(async () => {
  GlobalRegistrator.register({ url: "http://localhost" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
  await i18n.init({ lng: "es-419", defaultNS: "common", resources: { "es-419": { common: spanish }, en: { common: english } } });
});
afterEach(async () => {
  if (root) await act(async () => root?.unmount());
  root = null;
  setSystemTime();
  await i18n.changeLanguage("es-419");
  globalThis.fetch = originalFetch;
  if (originalAuth === undefined) delete process.env.NEXT_PUBLIC_MOCK_AUTH;
  else process.env.NEXT_PUBLIC_MOCK_AUTH = originalAuth;
  document.body.replaceChildren();
});
afterAll(() => GlobalRegistrator.unregister());

/** What the server says of the link at one moment. */
const said = ({ linked = false, held = 0, blocked = false, token = whatsappDisclosure["es-419"].disclosure_token } = {}) => Response.json({
  ...whatsappDisclosure["es-419"], disclosure_token: token, linked, last4: linked ? "4821" : null, linked_at: null,
  reply_language: null, receiving_businesses: blocked ? [] : eligible, held_count: held,
});

/** `firstRead` answers the link reads in place of the server until the test clears `requests.nextRead`. */
async function open({ blocked = false, seconds = 581, withUrl = true, linked = false, heldCount = 0, linkedAt = "", firstRead = null as Promise<Response> | null } = {}) {
  process.env.NEXT_PUBLIC_MOCK_AUTH = "true";
  const issued: unknown[] = [];
  const announced: (readonly WorkspaceChange[])[] = [];
  const requests = { linked, held: heldCount, reads: 0, deletes: 0, limited: false, closes: 0,
    nextDelete: null as Promise<Response> | null, languages: [] as (string | null)[], nextRead: firstRead,
    waiting: [] as Promise<Response>[], stale: false,
  };
  globalThis.fetch = (async (input, init) => {
    const path = new URL(String(input)).pathname;
    if (path.endsWith("/whatsapp/link-codes") && init?.method === "POST") {
      issued.push(JSON.parse(String(init.body)));
      if (requests.limited) return Response.json({ code: "whatsapp_link_code_rate_limited" }, { status: 429 });
      if (requests.stale) return Response.json({ code: "whatsapp_consent_disclosure_stale" }, { status: 409 });
      return Response.json({ code: "K7P2M9XQ", message_text: message, wa_me_url: withUrl ? url : null, qr_data_url: withUrl ? "data:image/png;base64,AA==" : null, expires_at: new Date(Date.now() + seconds * 1000).toISOString() });
    }
    if (path.endsWith("/whatsapp/held-files")) return Response.json({ files: [], receiving_businesses: [] });
    if (!path.endsWith("/whatsapp/link")) throw new Error(path);
    if (init?.method === "DELETE") {
      requests.deletes++;
      if (requests.nextDelete) return requests.nextDelete;
      requests.linked = false;
      return new Response(null, { status: 204 });
    }
    requests.reads++;
    const language = new URL(String(input)).searchParams.get("language");
    requests.languages.push(language);
    const waiting = requests.waiting.shift();
    if (waiting) return waiting;
    if (requests.nextRead) return requests.nextRead;
    return Response.json({ ...whatsappDisclosure[language === "en" ? "en" : "es-419"], linked: requests.linked, last4: requests.linked ? "4821" : null, linked_at: linkedAt || null, reply_language: null, receiving_businesses: blocked ? [] : eligible, held_count: requests.held });
  }) as typeof fetch;
  const host = document.createElement("div");
  document.body.append(host);
  root = createRoot(host);
  await act(async () => root?.render(<I18nextProvider i18n={i18n}><WorkspaceChangesContext.Provider value={{ counts: NO_CHANGES, changed: (what) => { announced.push(what); } }}><SettingsWindowSection><WhatsAppLinkModal onClose={() => { requests.closes++; }} /></SettingsWindowSection></WorkspaceChangesContext.Provider></I18nextProvider>));
  async function click(label: string) {
    const button = [...document.querySelectorAll("button")].find((node) => node.textContent === label);
    expect(button).toBeDefined();
    await act(async () => button!.click());
  }
  /** The next link read that leaves waits. Returns the way to give it the server's answer. */
  function hold() {
    const read = Promise.withResolvers<Response>();
    requests.waiting.push(read.promise);
    return (answer: Response) => act(async () => read.resolve(answer));
  }
  /** What the link screen shows, in plain values. */
  const shows = () => ({
    number: host.textContent?.includes("4821") ?? false,
    unlink: host.textContent?.includes("Desvincular número") ?? false,
    held: Number(/\d+$/.exec(host.querySelector('[aria-label="Archivos sin negocio"]')?.textContent ?? "")?.[0] ?? 0),
    failure: document.querySelector('[role="alert"]')?.textContent ?? null,
  });
  return { host, click, issued, requests, announced, hold, shows };
}

test("ready shows what linking does and the notice accepted by its one button", async () => {
  const { host, click, issued, requests } = await open();
  expect(requests.languages).toEqual(["es-419"]);
  for (const line of [
    "Envía tus documentos por WhatsApp",
    "Vincula tu número y envía fotos o PDF de facturas y recibos al número de Cuadrao. Cada archivo va al negocio cuyo RNC o cédula sale en el documento.",
    "Si no sabemos a qué negocio va, te espera aquí para que lo elijas tú.",
    notice,
  ]) expect(host.textContent).toContain(line);
  await click("Vincular mi WhatsApp");
  expect(issued).toEqual([{ language: "es-419", disclosure_token: whatsappDisclosure["es-419"].disclosure_token }]);
});

test("waiting shows the camera steps, mobile send action, expiring message and copy alternative", async () => {
  const { host, click } = await open();
  await click("Vincular mi WhatsApp");
  for (const line of [
    "Escanea el código con tu teléfono", "Abre la cámara de tu teléfono y escanea el código.",
    "WhatsApp se abre con el mensaje listo. Toca Enviar.", "Esta pantalla cambia sola cuando llegue.",
    "¿Tienes WhatsApp en esta computadora?", "Envía el código por WhatsApp",
    "Toca Abrir WhatsApp. El mensaje ya viene escrito. Solo toca Enviar y vuelve aquí.",
    "Esperando tu mensaje…", "Vence en 9:41", spanish.settings.whatsapp.send_steps, message,
  ]) expect(host.textContent).toContain(line);
  expect(host.querySelector("img")?.getAttribute("src")).toBe("data:image/png;base64,AA==");
  expect(host.querySelector("img")?.alt).toBe(spanish.settings.whatsapp.scan_title);
  expect(host.querySelector("a")?.href).toBe(url);
  expect(host.querySelector('[aria-label="Copiar código"]')).toBeTruthy();
  await click("Cancelar");
  expect(host.textContent).toContain("Vincular mi WhatsApp");
});

test("blocked shows both setup requirements and a route to the chosen Business settings", async () => {
  const { host } = await open({ blocked: true });
  for (const line of [
    "Completa el RNC y activa la lectura automática en un negocio",
    "WhatsApp ubica cada archivo por el RNC o la cédula del negocio y lo lee al llegar. Hace falta en al menos un negocio donde puedas subir documentos.",
    "Agrega el RNC o la cédula", "Activar lectura de documentos", "Configurar negocio",
  ]) expect(host.textContent).toContain(line);
  const listLabel = host.querySelector("ol")?.getAttribute("aria-labelledby");
  expect(document.getElementById(listLabel ?? "")?.textContent).toBe(spanish.settings.whatsapp.setup_title);
  expect(host.querySelector("a")?.getAttribute("href")).toBe("/biz?view=business&tab=datos");
  expect(host.textContent).not.toContain(notice);
  expect(host.textContent).not.toContain("Vincular mi WhatsApp");
});

test("expired retires the old message and offers a fresh code once the final read returns unlinked", async () => {
  const { host, click, issued, requests } = await open({ seconds: 0 });
  const pending = Promise.withResolvers<Response>();
  requests.nextRead = pending.promise;
  await click("Vincular mi WhatsApp");
  expect(requests.reads).toBe(2);
  expect(host.textContent).not.toContain("Obtener otro código");
  await act(async () => {
    pending.resolve(Response.json({ ...whatsappDisclosure["es-419"], linked: false, receiving_businesses: eligible, held_count: 0 }));
  });
  requests.nextRead = null;
  for (const line of ["El código venció", "Cada código sirve 10 minutos. Pide otro y envíalo desde tu WhatsApp.", "Este mensaje ya no sirve.", message, "Cancelar"]) {
    expect(host.textContent).toContain(line);
  }
  expect(host.querySelector('[aria-label="Copiar código"]') === null).toBe(true);
  expect(host.querySelector('a[href^="https://wa.me"]') === null).toBe(true);
  await click("Obtener otro código");
  expect(issued).toHaveLength(2);
});

test("linked settings show the held count and the fiscal ID for each receiving business", async () => {
  const { host } = await open({ linked: true, heldCount: 7 });
  expect(host.querySelector("ul")?.getAttribute("aria-label")).toBe("Negocios que reciben");
  expect([...host.querySelectorAll("li")].map(row => row.textContent)).toEqual([
    "Taller de pruebaRNC 1-31-45678-2", "Colmado de pruebaCédula 001-1234567-8",
  ]);
  expect(host.textContent).toContain("Cada archivo va al negocio cuyo RNC o cédula sale en el documento.");
  expect(host.textContent).toContain("¿Falta un negocio? Necesita su RNC o cédula y la lectura automática activa.");
  const held = host.querySelector('[aria-label="Archivos sin negocio"]');
  expect(held?.textContent).toBe("Archivos sin negocioEsperan que elijas a qué negocio van7");
});

test("the linked panel shows the approved English for receiving businesses and held files", async () => {
  await i18n.changeLanguage("en");
  const { host } = await open({ linked: true, heldCount: 2 });
  expect(host.querySelector("ul")?.getAttribute("aria-label")).toBe("Businesses that receive");
  expect(host.textContent).toContain("Each file goes to the business whose RNC or cédula appears on the document.");
  expect(host.textContent).toContain("Missing a business? It needs its RNC or cédula and automatic reading turned on.");
  expect(host.querySelector('[aria-label="Files with no business"]')?.textContent)
    .toBe("Files with no businessWaiting for you to choose which business they go to2");
});

test("a change in the person's notices reads the held count again, and a failed read keeps the last one", async () => {
  const { host, requests } = await open({ linked: true, heldCount: 7 });
  const held = () => host.querySelector('[aria-label="Archivos sin negocio"]')?.textContent;
  requests.held = 8;
  await act(async () => noticesChanged());
  expect(held()).toBe("Archivos sin negocioEsperan que elijas a qué negocio van8");

  requests.nextRead = Promise.resolve(new Response(null, { status: 503 }));
  await act(async () => noticesChanged());
  expect(requests.reads).toBe(3);
  expect(held()).toBe("Archivos sin negocioEsperan que elijas a qué negocio van8");
  expect(host.querySelector('[role="alert"]') === null).toBe(true);
});

test("a change during the first link read does not hide that read's failure", async () => {
  const first = Promise.withResolvers<Response>();
  const { host, requests } = await open({ firstRead: first.promise });
  expect(host.querySelector('[role="status"]')?.textContent).toBe(spanish.settings.whatsapp.loading);

  requests.nextRead = Promise.resolve(new Response(null, { status: 503 }));
  await act(async () => noticesChanged());
  await act(async () => first.resolve(new Response(null, { status: 503 })));
  expect(requests.reads).toBe(2);
  expect([host.querySelector('[role="alert"]')?.textContent, host.querySelector('[role="status"]') === null])
    .toEqual([spanish.settings.whatsapp.problem_failed, true]);
});

test.each([
  ["before", true],
  ["after", false],
] as const)("a first link read that fails %s a change's read lands leaves no failure line over the answer", async (_, failsFirst) => {
  const first = Promise.withResolvers<Response>();
  const { host, requests } = await open({ firstRead: first.promise });
  const fail = () => act(async () => first.resolve(new Response(null, { status: 503 })));
  const shown = () => [host.querySelector('[role="alert"]')?.textContent ?? null, host.textContent?.includes(notice)];
  if (failsFirst) {
    await fail();
    expect(shown()).toEqual([spanish.settings.whatsapp.problem_failed, false]);
  }

  requests.nextRead = null;
  await act(async () => noticesChanged());
  if (!failsFirst) await fail();
  expect([requests.reads, ...shown()]).toEqual([2, null, true]);
});

test("a change's read that lands clears the failure line of an expired code's last read", async () => {
  const { host, click, requests } = await open({ seconds: 0 });
  requests.nextRead = Promise.resolve(new Response(null, { status: 503 }));
  await click("Vincular mi WhatsApp");
  const failure = () => host.querySelector('[role="alert"]')?.textContent ?? null;
  expect([requests.reads, failure()]).toEqual([2, spanish.settings.whatsapp.problem_failed]);

  requests.nextRead = null;
  await act(async () => noticesChanged());
  expect([requests.reads, failure(), host.textContent?.includes("El código venció")]).toEqual([3, null, true]);
});

test("linked settings preserve the held count after the last eligible business is lost", async () => {
  const { host } = await open({ linked: true, blocked: true, heldCount: 3 });
  expect(host.querySelectorAll("li")).toHaveLength(0);
  expect(host.querySelector('[aria-label="Archivos sin negocio"]')?.textContent).toContain("3");
  expect(host.textContent).toContain("Desvincular número");
});

test("an empty held queue hides the settings row", async () => {
  const { host } = await open({ linked: true, heldCount: 0 });
  expect(host.querySelector('[aria-label="Archivos sin negocio"]') === null).toBe(true);
});

test("back from an emptied queue keeps focus in WhatsApp while its status refreshes", async () => {
  const { host, click, requests } = await open({ linked: true, heldCount: 1 });
  const row = host.querySelector<HTMLButtonElement>('button[aria-label="Archivos sin negocio"]')!;
  await act(async () => row.click());
  const pending = Promise.withResolvers<Response>();
  requests.nextRead = pending.promise;
  await click(spanish.common.back);
  await act(async () => { await new Promise(resolve => requestAnimationFrame(resolve)); });
  expect(host.querySelector('button[aria-label="Archivos sin negocio"]') === null).toBe(true);
  const focused = document.activeElement;
  expect(host.contains(focused)).toBe(true);
  await act(async () => {
    pending.resolve(Response.json({ ...whatsappDisclosure["es-419"], linked: true, last4: "4821", receiving_businesses: eligible, held_count: 0 }));
  });
  expect(document.activeElement === focused).toBe(true);
});

test("the live status poll sees redemption and stops; unlink requires confirmation", async () => {
  const { host, click, requests, announced } = await open();
  await click("Vincular mi WhatsApp");
  expect(announced).toEqual([]);
  requests.linked = true;
  setSystemTime(Date.now() + 3500);
  await act(async () => { await new Promise((resolve) => setTimeout(resolve, 1050)); });
  expect(requests.reads).toBe(2);
  expect(host.textContent).toContain("Número que termina en 4821");
  expect(announced).toEqual([WHATSAPP_LINK_CHANGED]);
  expect(host.querySelector('a[href="/biz?view=inbox"]') === null).toBe(true);
  expect(host.textContent).not.toContain("Esperando tu mensaje…");
  await click("Desvincular número");
  expect(requests.deletes).toBe(0);
  expect(document.querySelector("[role=alertdialog]")?.textContent).toContain("Ya no se aceptarán mensajes nuevos de ese número. Los documentos que ya llegaron siguen en la Bandeja de cada negocio.");
  await click("Desvincular");
  expect(requests.deletes).toBe(1);
  expect(host.textContent).toContain(notice);
  expect(announced).toEqual([WHATSAPP_LINK_CHANGED, WHATSAPP_LINK_CHANGED]);
});

async function advance(ms: number) {
  await act(async () => { jest.advanceTimersByTime(ms); });
}

test("a redemption in the final second wins over the local expiry", async () => {
  const { host, click, requests } = await open({ seconds: 4 });
  jest.useFakeTimers();
  try {
    await click("Vincular mi WhatsApp");
    await advance(3000);
    expect(requests.reads).toBe(2);
    await advance(500);
    requests.linked = true;
    await advance(500);
    expect(requests.reads).toBe(3);
    expect(host.textContent).toContain("Número que termina en 4821");
    expect(host.textContent).not.toContain("El código venció");
    await advance(6000);
    expect(requests.reads).toBe(3);
  } finally { jest.useRealTimers(); }
});

test.each([
  ["linked", true],
  ["still unlinked", false],
] as const)("a pre-expiry read resolving after zero reports %s", async (_, linked) => {
  const { host, click, requests } = await open({ seconds: 4 });
  jest.useFakeTimers();
  try {
    await click("Vincular mi WhatsApp");
    const pending = Promise.withResolvers<Response>();
    requests.nextRead = pending.promise;
    await advance(3000);
    await advance(1000);
    expect(requests.reads).toBe(2);
    expect(host.textContent).not.toContain("Obtener otro código");
    expect(host.textContent).not.toContain("El código venció");
    requests.nextRead = null;
    requests.linked = true;
    await act(async () => {
      pending.resolve(Response.json({ ...whatsappDisclosure["es-419"], linked, last4: linked ? "4821" : null,
        receiving_businesses: eligible, held_count: 0 }));
    });
    if (!linked) await advance(1000);
    expect(host.textContent).toContain("Número que termina en 4821");
    await advance(6000);
    expect(requests.reads).toBe(linked ? 2 : 3);
  } finally { jest.useRealTimers(); }
});

test("a missing receiving number still allows copying the message", async () => {
  const { host, click } = await open({ withUrl: false });
  await click("Vincular mi WhatsApp");
  expect(host.textContent).toContain(spanish.settings.whatsapp.send_steps);
  expect(host.textContent).toContain(message);
  expect(host.querySelector("img") === null).toBe(true);
  expect(host.querySelector("a") === null).toBe(true);
  expect(host.querySelector('[aria-label="Copiar código"]')).toBeTruthy();
});

test("a rate limit replaces the expired message and permits retry", async () => {
  const { host, click, requests } = await open({ seconds: 0 });
  await click("Vincular mi WhatsApp");
  requests.limited = true;
  await click("Obtener otro código");
  expect(host.querySelector('[role="alert"]')?.textContent).toBe(spanish.settings.whatsapp.problem_rate_limited);
  expect(host.textContent).not.toContain("El código venció");
  requests.limited = false;
  await click("Obtener otro código");
  expect(host.textContent).toContain("El código venció");
});


test("changing language fetches the new disclosure before it can be accepted", async () => {
  const { host, click, issued, requests } = await open();
  const pending = Promise.withResolvers<Response>();
  requests.nextRead = pending.promise;
  await act(async () => { await i18n.changeLanguage("en"); });
  expect(requests.languages).toEqual(["es-419", "en"]);
  expect(host.textContent).not.toContain(notice);
  expect([...document.querySelectorAll("button")].some((b) => b.textContent === "Link my WhatsApp" && !b.disabled)).toBe(false);
  await act(async () => {
    pending.resolve(Response.json({ ...whatsappDisclosure.en, linked: false, receiving_businesses: eligible, held_count: 0 }));
  });
  expect(host.textContent).toContain(whatsappDisclosure.en.disclosure);
  await click("Link my WhatsApp");
  expect(issued).toEqual([{ language: "en", disclosure_token: whatsappDisclosure.en.disclosure_token }]);
  expect(host.textContent).toContain("Waiting for your message…");
});

test("successful unlink clears the number before refresh and closes quietly when prepare access is gone", async () => {
  const { host, click, requests } = await open({ linked: true });
  expect(host.textContent).toContain("Número que termina en 4821");
  const pending = Promise.withResolvers<Response>();
  requests.nextRead = pending.promise;
  await click("Desvincular número");
  await click("Desvincular");
  expect(requests.deletes).toBe(1);
  expect(requests.reads).toBe(2);
  expect(host.textContent).not.toContain("4821");
  expect(host.textContent).not.toContain("Desvincular número");
  await act(async () => { pending.resolve(Response.json({ code: "whatsapp_unavailable" }, { status: 404 })); });
  expect(requests.closes).toBe(1);
  expect(host.querySelector('[role="alert"]') === null).toBe(true);
});

test.each([
  ["2026-11-16", "Vinculado hace 3 días"],
  ["2026-11-12", "Vinculado el 12 nov"],
])("the number uses its link timestamp from %s", async (day, expected) => {
  setSystemTime(new Date("2026-11-19T12:00:00Z"));
  const { host } = await open({ linked: true, linkedAt: day + "T12:00:00Z" });
  expect(host.querySelector("time")?.textContent).toBe(expected);
  expect(host.textContent).not.toContain("Número vinculado");
});

test.each([
  ["es-419", "Lo que envíes por WhatsApp se lee con IA para saber a qué negocio va."],
  ["en", "What you send by WhatsApp is read by AI to find which business it goes to."],
] as const)("the reading notice moves from the footer into the confirmation in %s", async (language, notice) => {
  await i18n.changeLanguage(language);
  const { host, click } = await open({ linked: true, linkedAt: "2026-11-12T12:00:00Z" });
  const words = (language === "en" ? english : spanish).settings.whatsapp;
  const card = host.querySelector("time")!.closest("section")!;
  expect(card.querySelectorAll("button")).toHaveLength(0);
  expect(card.querySelectorAll("svg")).toHaveLength(1);
  expect(card.querySelector("h3")?.textContent).toContain("4821");
  const unlink = [...host.querySelectorAll("button")].find(button => button.textContent === words.unlink)!;
  expect(unlink.previousElementSibling?.textContent).toBe(notice);
  expect(document.body.textContent?.split(notice)).toHaveLength(2);
  await click(words.unlink);
  const dialog = document.querySelector('[role="alertdialog"]')!;
  expect(document.getElementById(dialog.getAttribute("aria-describedby")!)?.textContent).toContain(notice);
  expect(document.body.textContent?.split(notice)).toHaveLength(2);
  await click(words.cancel);
  expect(unlink.previousElementSibling?.textContent).toBe(notice);
});

test.each([true, false])("held files survive unlink with setup blocked = %s", async blocked => {
  const { host, click, requests } = await open({ linked: true, heldCount: 3, blocked });
  await click("Desvincular número");
  const dialog = document.querySelector('[role="alertdialog"]');
  expect(dialog?.querySelector("h2")?.textContent).toBe("¿Desvincular el número que termina en 4821?");
  expect([...dialog!.querySelectorAll("li")].map(item => item.textContent)).toEqual([
    "Ya no recibiremos archivos de ese número.",
    "Los 3 archivos sin negocio se quedan aquí hasta que los asignes o venzan.",
    "Los que se están leyendo terminan y llegan a su negocio o se quedan aquí.",
    "No le enviaremos ningún mensaje a ese número.",
  ]);
  await click("Cancelar");
  expect(requests.deletes).toBe(0);
  expect(document.querySelector('[role="alertdialog"]') === null).toBe(true);
  await click("Desvincular número");
  await click("Desvincular");
  expect(requests.deletes).toBe(1);
  expect(host.textContent).not.toContain("4821");
  const held = host.querySelector('[aria-label="Archivos sin negocio"]');
  expect(held?.textContent).toContain("3");
  expect(held?.tagName).toBe("BUTTON");
  await act(async () => (held as HTMLButtonElement).click());
  expect(host.textContent).toContain(spanish.business.inicio.attention.clear_title);
  await click(spanish.common.back);
  expect(requests.reads).toBe(3);
});

test.each([
  ["es-419", "Desvincular número", "El archivo sin negocio se queda aquí hasta que lo asignes o venza."],
  ["en", english.settings.whatsapp.unlink, "The file with no business stays here until you assign it or it expires."],
])("one held file uses the approved singular in %s", async (language, label, sentence) => {
  await i18n.changeLanguage(language);
  const { click } = await open({ linked: true, heldCount: 1 });
  await click(label);
  expect(document.querySelectorAll('[role="alertdialog"] li')[1]?.textContent).toBe(sentence);
});

test("a failed unlink stays in the dialog and retries once", async () => {
  const { click, requests } = await open({ linked: true, heldCount: 2 });
  await click("Desvincular número");
  const pending = Promise.withResolvers<Response>();
  requests.nextDelete = pending.promise;
  await click("Desvincular");
  await click("Desvincular");
  await act(async () => document.dispatchEvent(new KeyboardEvent("keydown", { key: "Escape", bubbles: true })));
  expect(requests.deletes).toBe(1);
  expect(document.querySelector('[role="alertdialog"]')).toBeTruthy();
  await act(async () => pending.resolve(new Response(null, { status: 503 })));
  expect(document.querySelector('[role="alertdialog"] [role="alert"]')?.textContent).toBe(spanish.settings.whatsapp.problem_failed);
  requests.nextDelete = null;
  await click("Desvincular");
  expect(requests.deletes).toBe(2);
  expect(document.querySelector('[role="alertdialog"]') === null).toBe(true);
});

type Page = Awaited<ReturnType<typeof open>>;
test.each([
  ["unlink", { linked: true }, async ({ click, requests }: Page) => {
    await click("Desvincular número");
    requests.nextDelete = Promise.resolve(new Response(null, { status: 503 }));
    await click("Desvincular");
  }, spanish.settings.whatsapp.problem_failed],
  ["new code", { seconds: 0 }, async ({ click, requests }: Page) => {
    await click("Vincular mi WhatsApp");
    requests.limited = true;
    await click("Obtener otro código");
  }, spanish.settings.whatsapp.problem_rate_limited],
] as const)("a change's read that lands keeps the failure line of the person's own %s", async (_, options, fail, line) => {
  const page = await open(options);
  await fail(page);
  const reads = page.requests.reads;
  await act(async () => noticesChanged());
  expect([page.requests.reads - reads, document.querySelector('[role="alert"]')?.textContent]).toEqual([1, line]);
});

type Start = (page: Page) => Promise<void>;
/** The three reads of the link, as the server and the person start them. `back` is the screen's own read. */
const change: Start = async () => { await act(async () => noticesChanged()); };
const poll: Start = async () => advance(3000);
const back: Start = async ({ host, click }) => {
  await act(async () => host.querySelector<HTMLButtonElement>('button[aria-label="Archivos sin negocio"]')!.click());
  await click(spanish.common.back);
};
const down = () => new Response(null, { status: 503 });
const offered = () => [...document.querySelectorAll("button")].some((button) => button.textContent === "Vincular mi WhatsApp");
const waits = (page: Page) => page.host.textContent?.includes("Esperando tu mensaje…") ?? false;

/** Starts `older` and then `newer`, each kept waiting. Returns the way to answer each. */
async function race(page: Page, older: Start, newer: Start, code: boolean) {
  if (code) {
    jest.useFakeTimers();
    await page.click("Vincular mi WhatsApp");
  }
  const reads = page.requests.reads;
  const first = page.hold();
  await older(page);
  const second = page.hold();
  await newer(page);
  expect(page.requests.reads - reads).toBe(2);
  return { first, second };
}

const readPairs = [
  ["the screen's read", "a change's read", back, change, false],
  ["a change's read", "the screen's read", change, back, false],
  ["a change's read", "the next change's read", change, change, false],
  ["the code poll", "a change's read", poll, change, true],
  ["a change's read", "the code poll", change, poll, true],
  ["the code poll", "the screen's read", poll, back, true],
  ["the screen's read", "the code poll", back, poll, true],
] as const;

test.each(readPairs.flatMap(([older, newer, ...starts]) => [[older, "before", newer, ...starts], [older, "after", newer, ...starts]] as const))(
  "the answer of %s, coming %s that of %s which left later, does not stay over it", async (_, comes, __, older, newer, code) => {
    const page = await open({ heldCount: 1 });
    try {
      const { first, second } = await race(page, older, newer, code);
      if (comes === "before") {
        await first(said({ held: 5 }));
        // Coming back from the list is the person's own act, so the read before it has nothing left to say.
        if (newer === back) expect(page.shows().held).toBe(0);
      }
      await second(said({ held: 9 }));
      if (comes === "after") await first(said({ held: 5 }));
      expect([page.shows().held, page.shows().failure]).toEqual([9, null]);
    } finally { jest.useRealTimers(); }
  });

test.each([
  ["the code poll", "a change's read", poll, change, true],
  ["the screen's read", "a change's read", back, change, false],
  ["the screen's read", "the code poll", back, poll, true],
  ["the code poll", "the screen's read", poll, back, true],
] as const)("a failure of %s says nothing once %s, which left later, has landed", async (_, __, older, newer, code) => {
  const page = await open({ heldCount: 1 });
  try {
    const { first, second } = await race(page, older, newer, code);
    await second(said({ held: 9 }));
    await first(down());
    expect([page.shows().held, page.shows().failure]).toEqual([9, null]);
  } finally { jest.useRealTimers(); }
});

test("a change's read that fails does not hide the answer of the change before it", async () => {
  const page = await open({ heldCount: 1 });
  const { first, second } = await race(page, change, change, false);
  await second(down());
  await first(said({ held: 5 }));
  expect([page.shows().held, page.shows().failure]).toEqual([5, null]);
});

test("the screen's read that lands clears the failure line of the one before it", async () => {
  const { host, requests, shows } = await open({ firstRead: Promise.resolve(down()) });
  expect(shows().failure).toBe(spanish.settings.whatsapp.problem_failed);
  requests.nextRead = null;
  await act(async () => { await i18n.changeLanguage("en"); });
  expect([requests.reads, shows().failure, host.textContent?.includes(whatsappDisclosure.en.disclosure)]).toEqual([2, null, true]);
});

test.each([
  ["a change's read", "after", change],
  ["a change's read", "before", change],
  ["the screen's read", "after", back],
  ["the screen's read", "before", back],
] as const)("%s that left before an unlink, coming %s the read that follows it, does not bring the number back", async (_, comes, older) => {
  const page = await open({ linked: true, heldCount: 1 });
  const old = page.hold();
  await older(page);
  const follows = page.hold();
  await page.click("Desvincular número");
  await page.click("Desvincular");
  expect(page.requests.deletes).toBe(1);
  const linked = () => [page.shows().number, page.shows().unlink];
  if (comes === "before") {
    await old(said({ linked: true }));
    expect(linked()).toEqual([false, false]);
  }
  await follows(said({ held: 9 }));
  if (comes === "after") await old(said({ linked: true }));
  expect([...linked(), page.shows().held, page.shows().failure]).toEqual([false, false, 9, null]);
});

test("a change's read that left after an unlink lands, and the read that follows the unlink does not land over it", async () => {
  const page = await open({ linked: true, heldCount: 1 });
  const follows = page.hold();
  await page.click("Desvincular número");
  await page.click("Desvincular");
  const later = page.hold();
  await change(page);
  await later(said({ held: 9 }));
  expect([page.shows().number, page.shows().held]).toEqual([false, 9]);
  await follows(said({ held: 1 }));
  expect([page.requests.reads, page.shows().number, page.shows().held]).toEqual([3, false, 9]);
});

test("a change during an unlink is followed by a read that leaves after the unlink", async () => {
  const page = await open({ linked: true, heldCount: 1 });
  await page.click("Desvincular número");
  const unlinked = Promise.withResolvers<Response>();
  page.requests.nextDelete = unlinked.promise;
  await page.click("Desvincular");
  const reads = page.requests.reads;
  await change(page);
  expect([page.requests.reads - reads, page.shows().number]).toEqual([1, true]);

  page.requests.linked = false;
  page.requests.held = 9;
  await act(async () => unlinked.resolve(new Response(null, { status: 204 })));
  expect([page.requests.reads - reads, page.shows().number, page.shows().held]).toEqual([2, false, 9]);
});

test.each([
  ["an answer of a change's read", change, () => said({ held: 5 }), 1],
  ["an answer of the screen's read", back, () => said({ held: 5 }), 0],
  ["a failure of the screen's read", back, down, 0],
] as const)("%s that left before a new code says nothing over the code", async (_, older, answer, held) => {
  const page = await open({ heldCount: 1 });
  const old = page.hold();
  await older(page);
  await page.click("Vincular mi WhatsApp");
  await old(answer());
  expect([page.issued.length, waits(page), page.shows().held, page.shows().failure]).toEqual([1, true, held, null]);
});

test.each([
  ["a change's read", change],
  ["the screen's read", back],
] as const)("%s that a new code passed is read again when the person cancels before the code poll reads", async (_, older) => {
  const page = await open({ heldCount: 1 });
  const old = page.hold();
  await older(page);
  await page.click("Vincular mi WhatsApp");
  page.requests.held = 9;
  await old(said({ held: 5 }));
  const reads = page.requests.reads;
  await page.click("Cancelar");
  expect([page.requests.reads - reads, offered(), page.shows().held, page.shows().failure]).toEqual([1, true, 9, null]);
});

test("cancelling a code that passed no read reads nothing", async () => {
  const page = await open({ heldCount: 1 });
  await page.click("Vincular mi WhatsApp");
  const reads = page.requests.reads;
  await page.click("Cancelar");
  expect([page.requests.reads - reads, offered(), page.shows().held]).toEqual([0, true, 1]);
});

test("a code poll that lands before the cancel leaves nothing to read", async () => {
  const page = await open({ heldCount: 1 });
  const old = page.hold();
  await change(page);
  jest.useFakeTimers();
  try {
    await page.click("Vincular mi WhatsApp");
    page.requests.held = 9;
    await old(said({ held: 5 }));
    await advance(3000);
    const reads = page.requests.reads;
    await page.click("Cancelar");
    expect([page.requests.reads - reads, offered(), page.shows().held]).toEqual([0, true, 9]);
  } finally { jest.useRealTimers(); }
});

test("the read that a cancel starts says so when it fails, and keeps the answer on screen", async () => {
  const page = await open({ heldCount: 1 });
  const old = page.hold();
  await change(page);
  await page.click("Vincular mi WhatsApp");
  await old(said({ held: 5 }));
  page.requests.nextRead = Promise.resolve(down());
  await page.click("Cancelar");
  expect([offered(), page.shows().held, page.shows().failure]).toEqual([true, 1, spanish.settings.whatsapp.problem_failed]);
});

test("a change's read that left after a new code lands", async () => {
  const page = await open({ heldCount: 1 });
  await page.click("Vincular mi WhatsApp");
  page.requests.held = 9;
  await change(page);
  expect([page.requests.reads, waits(page), page.shows().held]).toEqual([2, true, 9]);
});

test.each(["after", "before"] as const)("a change's read that left before a refused code, coming %s the read that follows it, does not offer the old notice again", async (comes) => {
  const page = await open({ heldCount: 1 });
  const old = page.hold();
  await change(page);
  page.requests.stale = true;
  const follows = page.hold();
  await page.click("Vincular mi WhatsApp");
  expect([page.requests.reads, offered()]).toEqual([3, false]);
  if (comes === "before") {
    await old(said({ held: 5 }));
    expect([offered(), page.shows().held]).toEqual([false, 0]);
  }
  await follows(said({ held: 9 }));
  if (comes === "after") await old(said({ held: 5 }));
  expect([offered(), page.shows().held, page.shows().failure]).toEqual([true, 9, spanish.settings.whatsapp.problem_stale]);
});

test("a change's read that sees the link while a code waits announces it once and retires the code", async () => {
  const page = await open({ seconds: 0 });
  const last = page.hold();
  await page.click("Vincular mi WhatsApp");
  page.requests.linked = true;
  await change(page);
  expect([page.requests.reads, page.announced.length, page.shows().number]).toEqual([3, 1, true]);

  await last(said({ linked: true }));
  expect([page.announced.length, page.shows().number]).toEqual([1, true]);
  await page.click("Desvincular número");
  await page.click("Desvincular");
  expect([page.announced.length, page.shows().number, page.host.textContent?.includes(message), offered()]).toEqual([2, false, false, true]);
});

const reads = [["the screen's read", back], ["a change's read", change], ["the code poll", poll]] as const;

test.each(([
  ["the link", { linked: true }, false, 1],
  ["no Business that receives", { blocked: true }, false, 0],
  ["a changed notice", { token: "c".repeat(64) }, true, 0],
] as const).flatMap(([what, ...then]) => reads.map(([who, read]) => [who, what, read, ...then] as const)))(
  "%s that lands with %s retires the waiting code", async (_, __, read, answer, offers, announces) => {
    const page = await open({ heldCount: 1 });
    try {
      jest.useFakeTimers();
      await page.click("Vincular mi WhatsApp");
      const lands = page.hold();
      await read(page);
      expect(waits(page)).toBe(true);
      await lands(said(answer));
      expect([waits(page), offered(), page.announced.length]).toEqual([false, offers, announces]);
    } finally { jest.useRealTimers(); }
  });

test.each(reads)("%s that comes back after the screen closed says nothing", async (_, read) => {
  const page = await open({ heldCount: 1 });
  try {
    jest.useFakeTimers();
    await page.click("Vincular mi WhatsApp");
    const late = page.hold();
    await read(page);
    await act(async () => root?.unmount());
    root = null;
    await late(said({ linked: true }));
    expect(page.announced.length).toBe(0);
  } finally { jest.useRealTimers(); }
});
