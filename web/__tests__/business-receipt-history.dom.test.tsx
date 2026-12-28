import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import type { Window as HappyWindow } from "happy-dom";
import { afterAll, beforeAll, describe, mock, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import type { ReactNode } from "react";
import type { BusinessDataSource } from "@/components/business-app/business-data";
import type { BusinessAccount } from "@/lib/business-api";
import type { BusinessDossier, BusinessDraftRevision, BusinessFacts } from "@/lib/business-dossier";
import type { DgiiDeclaration, DgiiField, DgiiFields } from "@/lib/business-dgii";

mock.module("next/navigation", () => ({
  usePathname: () => "/biz",
  useRouter: () => ({ push: () => {}, replace: () => {}, refresh: () => {}, prefetch: () => {} }),
  useSearchParams: () => new URLSearchParams(),
}));

beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterAll(async () => {
  await GlobalRegistrator.unregister();
});

async function render(node: ReactNode, { dgiiNames = false, lng = "es-419" } = {}) {
  const { act } = await import("react");
  const { createRoot } = await import("react-dom/client");
  const i18next = (await import("i18next")).default;
  const { I18nextProvider } = await import("react-i18next");
  const { dgiiChoiceLabel } = await import("@/lib/dgii-labels");
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const english = (await import("@/public/locales/en/common.json")).default;
  const i18n = i18next.createInstance();
  if (dgiiNames) i18n.use(dgiiChoiceLabel);
  await i18n.init({ lng, resources: { "es-419": { translation: spanish }, en: { translation: english } }, interpolation: { escapeValue: false }, ...(dgiiNames ? { postProcess: dgiiChoiceLabel.name, postProcessPassResolved: true } : {}) });
  const host = document.createElement("div");
  document.body.appendChild(host);
  const root = createRoot(host);
  await act(async () => { root.render(<I18nextProvider i18n={i18n}>{node}</I18nextProvider>); });
  return { host, act, close: () => act(async () => { root.unmount(); host.remove(); }) };
}

const actor = (name: string, kind: "member" | "extractor" | "owner_via_agent" = "member") => ({ actor_id: name, actor_kind: kind, display_name: name, shown_as: "name", grant_id: "g", issuer_id: "o", issuer_display_name: "Dueño", issuer_shown_as: "name" });
const known = <T,>(value: T) => ({ state: "known" as const, value, origin: "member_set" as const, verified: false, source_ids: [] });
const unknown = { state: "unknown" as const, value: null, origin: null, verified: false as const, source_ids: [] };

function facts(amount: string, currency = "DOP"): BusinessFacts {
  return { kind: known("expense"), amount: known(amount), currency: known(currency), occurred_on: known("2026-10-09"), counterparty: known("Ferretería La Esquina"), funding: unknown, business_share: unknown, receipt_state: unknown, category_id: unknown, fiscal: null } as unknown as BusinessFacts;
}

function revision(version: number, at: string, who: ReturnType<typeof actor>, before: BusinessFacts | null, after: BusinessFacts): BusinessDraftRevision {
  return { draft_id: "d", version, actor: who, before, after, source_ids: [], turn_key: null, created_at: at };
}

/** Local times, so the "DD/MM, h:mm a.m." line is the same in every time zone. */
const at = (day: number, hour: number, minute: number) => new Date(2026, 9, day, hour, minute).toISOString();

/** A line as a person sees it: a correction shows its field's name, and says the whole sentence to a screen reader. */
const seen = (line: Element) => line.querySelector('[aria-hidden="true"]')?.textContent ?? line.textContent;
const said = (line: Element) => line.querySelector(".sr-only")?.textContent ?? line.textContent;
/** What one event shows: its lines, then who did it (null when nobody is named). */
const eventLines = (item: Element) => [...[...item.querySelectorAll("p")].map(seen), item.querySelector('[data-testid="history-who"] span')?.textContent ?? null];
/** The struck and the green value of each correction, in order. */
const diffs = (host: Element) => [...host.querySelectorAll('[data-testid="history-diff"]')].map((diff) => [diff.querySelector("del")?.textContent ?? null, diff.querySelector("ins")?.textContent ?? null]);
/** The events of the rail, without the field lines inside them. */
const saves = (host: Element) => [...host.querySelectorAll('[data-testid="receipt-history"] ol > li')];
/** Each field line of one event: its name, the struck value and the new one. */
const changeLines = (event: Element) => [...event.querySelectorAll('[data-testid="history-change"]')].map((line) => [line.querySelector("span:not(.sr-only, .contents)")?.textContent, line.querySelector("del")?.textContent ?? null, line.querySelector("ins")?.textContent]);
const accepted = "Aceptado";

test("Historial records unlinks as Archivo quitado with their normal actor and time", async () => {
  const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
  const file = { source_id: "s1", receipt_id: "r1", filename: "respaldo.pdf", media_type: "application/pdf", size_bytes: 42, state: "unlinked" as const, purge_at: at(22, 14, 5), unlink_available: false, restore_available: true };
  const documentFacts = facts("1200.00");
  const history = ([["unlinked", 1], ["restored", 2], ["unlinked", 3]] as const).map(([supporting_change, version]) => ({
    ...revision(version, at(10 + version, 9, 0), actor("Ana Peña"), documentFacts, documentFacts),
    source_ids: [file.source_id], supporting_change, supporting_filename: file.filename,
  }));
  for (const supportingFiles of [[file], [{ ...file, restore_available: false }], []]) {
    const page = await render(<ReceiptHistory history={history} accounts={[]} supportingFiles={supportingFiles} />);
    try {
      const events = [...page.host.querySelectorAll('[data-testid="history-supporting"]')];
      assert.equal(events.length, 3, "earlier history survives a restore or expiry");
      assert.equal(page.host.querySelectorAll(`time[datetime="${file.purge_at}"]`).length, 0);
      assert.equal(page.host.querySelectorAll("button").length, 0);
      assert.deepEqual(events.map(eventLines), [
        ["Archivo quitado", "Ana Peña"],
        ["Archivo restaurado", file.filename, "Ana Peña"],
        ["Archivo quitado", "Ana Peña"],
      ]);
    } finally { await page.close(); }
  }
});

describe("Historial", () => {
  test("reads what happened, newest first, with who and when in one gray line, and colours only the approval", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const history = [
      revision(1, at(10, 9, 25), actor("Cuadrao", "extractor"), null, facts("1200.00")),
      revision(2, at(10, 13, 5), actor("Ana Peña"), facts("1200.00"), facts("1250.00")),
      revision(3, at(11, 8, 0), actor("Ana Peña"), facts("1250.00"), facts("1250.00", "USD")),
    ];
    const sources = [{ id: "s1", kind: "attachment", channel: "whatsapp", received_at: at(10, 9, 20), connection_id: "c", filename: "a.jpg", media_type: "image/jpeg" }] satisfies BusinessDossier["sources"];
    const approval = { status: "recorded", activity_id: "x", reviewed_version: 2, approved_revision: 2, approved_at: at(11, 0, 5), actor: actor("Lucía Mateo") } as BusinessDossier["approval_result"];
    const page = await render(<ReceiptHistory history={history} accounts={[]} origin={sources[0]} approval={approval} />);
    const section = page.host.querySelector('[data-testid="receipt-history"]')!;
    // One card per day, newest first: every event says what happened, who did it and when, in full.
    assert.deepEqual([...section.querySelectorAll('[data-testid="history-day"] h3')].map((title) => title.textContent), ["11 Oct 2026", "10 Oct 2026"]);
    assert.ok(section.querySelector("button") === null, "nothing folds: the tab is the Historial");
    assert.deepEqual([...section.querySelectorAll("li")].map(eventLines), [
      ["Moneda", "Ana Peña"],
      [accepted, "Pasó a Registros", "Lucía Mateo"],
      ["Total", "Ana Peña"],
      ["Leído", "Cuadrao"],
      ["Llegó por WhatsApp", "a.jpg", null],
    ]);
    assert.deepEqual(diffs(section), [["DOP", "USD"], ["RD$ 1,200.00", "RD$ 1,250.00"]], "a correction is its field, then the old value struck and the new one green");
    assert.deepEqual([...section.querySelectorAll("li .sr-only")].map((line) => line.textContent), ["Moneda cambiada de DOP a USD", "Total cambiado de RD$ 1,200.00 a RD$ 1,250.00"], "a screen reader hears the whole sentence");
    const times = [...section.querySelectorAll("time")];
    assert.deepEqual(times.map((time) => time.getAttribute("datetime")), [at(11, 8, 0), at(11, 0, 5), at(10, 13, 5), at(10, 9, 25), at(10, 9, 20)]);
    for (const time of times) assert.match(time.textContent ?? "", /\d{1,2} \w+\.? 2026, \d{1,2}:\d{2}/, "the full date and time");
    assert.deepEqual([...section.querySelectorAll('[data-testid="history-dot"]')].map((dot) => dot.getAttribute("data-approved")), [null, "true", null, null, null], "only the acceptance is green");
    assert.doesNotMatch(section.textContent ?? "", /revisi[oó]n|tras aceptar|primer flujo|registrado|desconocido|segundos/i);
    await page.close();
  });

  test("the acceptance names no report: only the server knows whether a record goes into one", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const approval = { status: "recorded", activity_id: "x", reviewed_version: 1, approved_revision: 1, approved_at: at(11, 0, 5), actor: actor("Lucía Mateo") } as BusinessDossier["approval_result"];
    for (const documentType of ["recibo", "venta", undefined] as const) {
      const page = await render(<ReceiptHistory documentType={documentType} history={[revision(1, at(10, 9, 25), actor("Cuadrao", "extractor"), null, facts("1200.00"))]} accounts={[]} sources={[]} approval={approval} />);
      const event = page.host.querySelector('[data-approved="true"]')!;
      assert.equal(event.querySelector('[data-testid="history-sub"]')?.textContent, "Pasó a Registros");
      assert.doesNotMatch(event.textContent ?? "", /60[67]|[Rr]eporte/);
      await page.close();
    }
  });

  test("the arrival line uses the record origin when a message predates the original file", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const origin = { channel: "web" as const, received_at: at(10, 9, 0), filename: "compra.pdf" };
    const sources: BusinessDossier["sources"] = [{ id: "message", kind: "message", channel: "whatsapp", received_at: at(9, 9, 0), text: "Te mando el recibo" }];
    const page = await render(<ReceiptHistory history={[]} accounts={[]} origin={origin} sources={sources} />);
    try {
      const event = page.host.querySelector("li")!;
      assert.deepEqual(eventLines(event), ["Llegó por Carga web", origin.filename, null]);
      assert.equal(event.querySelector("time")?.dateTime, origin.received_at);
    } finally { await page.close(); }
  });

  test("names the channel a receipt came in by: Correo and Web, never a participle", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    for (const [channel, word] of [["email", "Correo"], ["web", "Carga web"]] as const) {
      const sources = [{ id: "s", kind: "attachment", channel, received_at: at(10, 9, 0), connection_id: "c", filename: null, media_type: "application/pdf" }] satisfies BusinessDossier["sources"];
      const page = await render(<ReceiptHistory history={[]} accounts={[]} origin={sources[0]} />);
      assert.equal(page.host.querySelector("li p")?.textContent, `Llegó por ${word}`);
      await page.close();
    }
  });

  test("a WhatsApp note records an arrival and a web note has no file arrival", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const sources = [
      { id: "p", kind: "agent_proposal", channel: "web", received_at: at(9, 8, 0), text: "Gasto de pintura" },
      { id: "w", kind: "web_action", channel: "web", received_at: at(9, 8, 30), text: "Revisó" },
      { id: "m", kind: "message", channel: "whatsapp", received_at: at(9, 9, 0), text: "Te mando el recibo" },
    ] as BusinessDossier["sources"];
    const page = await render(<ReceiptHistory history={[]} accounts={[]} origin={{ channel: "whatsapp", received_at: sources[2].received_at, filename: null }} sources={sources} />);
    assert.deepEqual([...page.host.querySelectorAll("li > p:first-of-type")].map((line) => line.textContent), ["Llegó por WhatsApp"]);
    await page.close();
    const proposalOnly = await render(<ReceiptHistory history={[]} accounts={[]} origin={{ channel: "note", received_at: sources[0].received_at, filename: null }} sources={sources.slice(0, 2)} />);
    assert.ok(proposalOnly.host.querySelector('[data-testid="receipt-history"]') === null);
    await proposalOnly.close();
  });

  test("an RNC the backend verifies reads RNC verificado", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const withRnc = (verified: boolean) => ({ ...facts("500.00"), fiscal: { rnc: { ...known("131999888"), verified }, ncf: unknown, ecf: unknown, itbis: unknown } }) as unknown as BusinessFacts;
    const page = await render(<ReceiptHistory history={[revision(2, at(10, 9, 0), actor("Ana Peña"), withRnc(false), withRnc(true))]} accounts={[]} />);
    assert.deepEqual([...page.host.querySelectorAll("li > p:first-of-type")].map((line) => line.textContent), ["RNC verificado"]);
    await page.close();
  });

  test("a save that changed several fields is one event: one person, one time, one line per field", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const withRnc = (base: BusinessFacts, rnc: string) => ({ ...base, fiscal: { rnc: known(rnc), ncf: unknown, ecf: unknown, itbis: unknown } }) as unknown as BusinessFacts;
    const history = [revision(2, at(10, 9, 0), actor("Ana Peña"), withRnc(facts("100.00"), "101000001"), withRnc(facts("200.00", "USD"), "131999888"))];
    const page = await render(<ReceiptHistory history={history} accounts={[]} />);
    const events = saves(page.host);
    assert.deepEqual(events.map(eventLines), [["Ana Peña"]], "no heading, and the person once");
    assert.equal(events[0].querySelectorAll("time").length, 1);
    assert.equal(events[0].querySelectorAll('[data-testid="history-dot"]').length, 1);
    assert.deepEqual(changeLines(events[0]), [["Total", "RD$ 100.00", "US$ 200.00"], ["Moneda", "DOP", "USD"], ["RNC", "101000001", "131999888"]]);
    assert.deepEqual([...events[0].querySelectorAll('[data-testid="history-change"]')].map(said), [
      "Total cambiado de RD$ 100.00 a US$ 200.00", "Moneda cambiada de DOP a USD", "RNC cambiado de 101000001 a 131999888",
    ], "a screen reader hears one sentence for each field");
    assert.ok([...events[0].querySelectorAll("del, ins")].every((value) => value.closest('[aria-hidden="true"]') !== null), "and hears each value once");
    assert.ok(events[0].querySelector("button") === null, "every field of an ordinary save shows");
    await page.close();
  });

  test("two saves by one person in the same minute stay two events", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const history = [
      revision(2, at(10, 9, 0), actor("Ana Peña"), facts("100.00"), facts("200.00", "USD")),
      revision(3, at(10, 9, 0), actor("Ana Peña"), facts("200.00", "USD"), facts("300.00", "DOP")),
    ];
    const page = await render(<ReceiptHistory history={history} accounts={[]} />);
    assert.deepEqual(saves(page.host).map(changeLines), [
      [["Total", "US$ 200.00", "RD$ 300.00"], ["Moneda", "USD", "DOP"]],
      [["Total", "RD$ 100.00", "US$ 200.00"], ["Moneda", "DOP", "USD"]],
    ]);
    await page.close();
  });

  test("a cleared field is gray wherever it shows, and a new value is green", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const named = facts("500.00");
    const cleared = { ...named, counterparty: unknown } as unknown as BusinessFacts;
    const dgiiFields: DgiiFields = { "606": ["payment_method", "paid_on"].map((name) => ({ name, label: name, kind: "text", options: [] }) as unknown as DgiiField), "607": [] };
    const page = await render(<ReceiptHistory accounts={[]} dgiiFields={dgiiFields} documentType="recibo" history={[
      { ...revision(2, at(10, 9, 0), actor("Ana Peña"), named, named), before_dgii: { form: "606", payment_method: "04", paid_on: null }, after_dgii: { form: "606", payment_method: null, paid_on: "2026-10-09" } },
      revision(3, at(10, 9, 5), actor("Ana Peña"), named, cleared),
      revision(4, at(10, 9, 10), actor("Ana Peña"), named, { ...cleared, amount: known("600.00") } as BusinessFacts),
    ]} />);
    const tone = (value: Element) => value.className.includes("bg-[#ECEAE3]") && value.className.includes("dark:bg-white/10") ? "gray" : value.className.includes("bg-[#e3ebe1]") ? "green" : value.className;
    assert.deepEqual(saves(page.host).map((event) => [...event.querySelectorAll("ins")].map((value) => [value.textContent, tone(value)])), [
      [["RD$ 600.00", "green"], ["Sin dato", "gray"]],
      [["Sin dato", "gray"]],
      [["Sin dato", "gray"], ["2026-10-09", "green"]],
    ]);
    assert.deepEqual(saves(page.host).map((event) => event.querySelector("del")?.textContent), ["RD$ 500.00", "Ferretería La Esquina", "04"]);
    await page.close();
  });

  test("a save that also changes Tipo, the 606 answer or the note keeps each as its own event beside its fields", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const answered = (base: BusinessFacts, include: unknown) => ({ ...base, fiscal: { rnc: unknown, ncf: unknown, ecf: unknown, itbis: unknown, include_606: include } }) as unknown as BusinessFacts;
    const mixed = {
      ...revision(2, at(10, 9, 0), actor("Ana Peña"), answered(facts("100.00"), unknown), answered(facts("200.00", "USD"), known(true))),
      before_document_type: "venta" as const, after_document_type: "recibo" as const, before_current_note: null, after_current_note: "Revisar con caja",
    };
    const page = await render(<ReceiptHistory history={[mixed]} accounts={[]} documentType="recibo" />);
    assert.deepEqual(saves(page.host).map(eventLines), [
      ["Tipo", "Ana Peña"],
      ["Ana Peña"],
      ["¿Incluir en 606? cambiado de Pendiente del contador a Sí", "Ana Peña"],
      ["Nota", "Ana Peña"],
    ]);
    assert.deepEqual(changeLines(saves(page.host)[1]).map(([name]) => name), ["Total", "Moneda"]);
    assert.deepEqual(diffs(page.host), [["Venta", "Compra"], [null, "Revisar con caja"]]);
    await page.close();
  });

  for (const [documentType, name] of [["recibo", "Emisor"], ["venta", "Cliente"]] as const) test(`a name change on a ${documentType} reads ${name} cambiado`, async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const renamed = { ...facts("100.00"), counterparty: known("Colmado Duarte") } as unknown as BusinessFacts;
    const page = await render(<ReceiptHistory history={[revision(2, at(10, 9, 0), actor("Ana Peña"), facts("100.00"), renamed)]} accounts={[]} documentType={documentType} />);
    assert.deepEqual([...page.host.querySelectorAll("li > p:first-of-type")].map(said), [`${name} cambiado de Ferretería La Esquina a Colmado Duarte`]);
    assert.deepEqual([...page.host.querySelectorAll("li > p:first-of-type")].map(seen), [name]);
    await page.close();
  });

  test("a confirmation that keeps the value adds no correction line", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const read = facts("500.00");
    const confirmed = { ...read, amount: { ...read.amount, origin: "owner_stated" } } as BusinessFacts;
    const page = await render(<ReceiptHistory history={[revision(2, at(10, 9, 0), actor("Ana Peña"), read, confirmed)]} accounts={[]} />);
    assert.deepEqual([...page.host.querySelectorAll("li > p:first-of-type")].map((line) => line.textContent), ["Se revisó esta versión."]);
    await page.close();
  });

  /** What a read leaves behind, as the server writes it: read values, and the answers no read gives left open. */
  const arrived = { ...facts("500.00"), business_share: known({ kind: "all" }), receipt_state: known("no_receipt"), category_id: known("other") } as unknown as BusinessFacts;

  for (const kind of ["extractor", "owner_via_agent"] as const) test(`the revision that creates the record is one Leído by Cuadrao, never a list of its values (${kind})`, async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const sources = [{ id: "s1", kind: "attachment", channel: "email", received_at: at(10, 8, 58), connection_id: "c", filename: "factura.pdf", media_type: "application/pdf" }] satisfies BusinessDossier["sources"];
    const page = await render(<ReceiptHistory history={[revision(1, at(10, 9, 0), actor("Ana Peña", kind), null, arrived)]} accounts={[]} origin={sources[0]} />);
    assert.deepEqual([...page.host.querySelectorAll("li")].map(eventLines), [["Leído", "Cuadrao"], ["Llegó por Correo", "factura.pdf", null]]);
    assert.ok(page.host.querySelector('[data-testid="history-diff"]') === null);
    assert.doesNotMatch(page.host.textContent ?? "", /Actividad|Parte del negocio|Categoría|Comprobante|Total|Moneda|Fecha|Emisor|Ana Peña/);
    await page.close();
  });

  test("a record a person started has one line by that person, never a list of its values", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const page = await render(<ReceiptHistory history={[revision(1, at(10, 9, 0), actor("Ana Peña"), null, arrived)]} accounts={[]} />);
    assert.deepEqual([...page.host.querySelectorAll("li")].map(eventLines), [["Se revisó esta versión.", "Ana Peña"]]);
    assert.doesNotMatch(page.host.textContent ?? "", /Leído|Cuadrao|Actividad|Parte del negocio|Categoría|Total/);
    await page.close();
  });

  test("a type change is one Tipo line: the activity that follows it is not a second change", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const sale = { ...facts("1200.00"), kind: known("income") } as unknown as BusinessFacts;
    const retyped = { ...revision(2, at(11, 8, 0), actor("Ana Peña"), facts("1200.00"), sale), before_document_type: "recibo" as const, after_document_type: "venta" as const };
    const page = await render(<ReceiptHistory history={[retyped]} accounts={[]} documentType="venta" />);
    assert.deepEqual([...page.host.querySelectorAll("li")].map(eventLines), [["Tipo", "Ana Peña"]]);
    assert.deepEqual(diffs(page.host), [["Compra", "Venta"]]);
    assert.doesNotMatch(page.host.textContent ?? "", /Actividad|Gasto|Ingreso/);
    await page.close();
  });

  test("a value a person fills in for the first time has nothing to strike", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const blank = { ...facts("500.00"), counterparty: unknown } as unknown as BusinessFacts;
    const page = await render(<ReceiptHistory history={[revision(2, at(10, 9, 0), actor("Ana Peña"), blank, facts("500.00"))]} accounts={[]} documentType="recibo" />);
    assert.deepEqual([...page.host.querySelectorAll("li")].map(eventLines), [["Emisor", "Ana Peña"]]);
    assert.deepEqual(diffs(page.host), [[null, "Ferretería La Esquina"]]);
    await page.close();
  });
});

describe("the AI reading state", () => {
  for (const reduced of [false, true]) test(`holds the General layout with a paper scan and dot ripple; reduced motion ${reduced}`, async () => {
    const { BusinessWorkspaceProvider } = await import("@/components/business-app/BusinessWorkspace");
    const { BusinessConsentTestProvider } = await import("@/components/business-app/business-consent-context");
    const { createFixtureBusinessDataSource } = await import("@/components/business-app/fixture-data");
    const ReceiptReviewPanel = (await import("@/components/business-app/ReceiptReviewPanel")).default;
    const fixture = createFixtureBusinessDataSource();
    const source: BusinessDataSource = {
      ...fixture,
      receipt: async (id, signal) => ({ ...await fixture.receipt(id, signal), draft_id: null, activity: { state: "reading", unread: false, completion_cursor: null }, bandeja: { por_revisar: false, con_problema: false, leyendo: true } }),
    };
    const device = (window as unknown as HappyWindow).happyDOM.settings.device;
    const original = device.prefersReducedMotion;
    device.prefersReducedMotion = reduced ? "reduce" : "no-preference";
    const sheet = document.createElement("style");
    sheet.textContent = readFileSync(new URL("../components/business-app/receipt-reading.module.css", import.meta.url), "utf8");
    document.head.append(sheet);
    const page = await render(<BusinessConsentTestProvider accepted><BusinessWorkspaceProvider source={source}><ReceiptReviewPanel target={{ kind: "receipt", id: "rcpt-ferreteria" }} /></BusinessWorkspaceProvider></BusinessConsentTestProvider>);
    try {
      for (let i = 0; i < 80 && !page.host.querySelector('[data-testid="receipt-viewer"]'); i++) await page.act(async () => { await new Promise((resolve) => setTimeout(resolve, 25)); });
      const state = page.host.querySelector('[role="status"][aria-label="Leyendo el documento"]');
      assert.ok(state, "the pending read is announced");
      assert.deepEqual([...state.querySelectorAll("h3")].map(heading => heading.textContent), ["Comprobante", "Reporte 606", "Montos"]);
      assert.deepEqual([...state.querySelectorAll("ul")].map(list => list.querySelectorAll("li").length), [4, 2, 3]);
      assert.doesNotMatch(state.textContent ?? "", /RD\$|0\.00|%/);
      assert.ok(state.querySelector("input, [role=progressbar]") === null);
      const band = page.host.querySelector('[data-testid="receipt-reading-band"]');
      const clip = band?.parentElement;
      const paper = clip?.previousElementSibling as HTMLElement;
      assert.ok(clip && paper?.matches("img, canvas"), "the band overlays the viewed page");
      assert.ok(clip.classList.contains("overflow-hidden"), "the scan stays inside the paper");
      for (const property of ["width", "height", "transform"] as const) assert.equal(clip.style[property], paper.style[property]);
      const ripple = page.host.querySelector('[data-testid="receipt-reading-ripple"]');
      const bar = state.querySelector("li span");
      for (const part of [bar, ripple, band]) {
        assert.ok(part);
        const motion = getComputedStyle(part).animation;
        if (reduced) assert.ok(!motion || motion === "none", "the board is still");
        else assert.ok(motion && motion !== "none", "the board animates");
      }
    } finally {
      await page.close();
      sheet.remove();
      device.prefersReducedMotion = original;
    }
  });
});

test("a purchase retyped as a sale hides its earlier 606 answer", async () => {
  const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
  const before = { ...facts("1000.00"), fiscal: { rnc: unknown, ncf: known("B0100000001"), ecf: unknown, itbis: unknown, include_606: unknown } };
  const answered = { ...before, fiscal: { ...before.fiscal, include_606: known(true) } };
  const sale = { ...answered, kind: known("income") } as BusinessFacts;
  const history = [revision(2, at(10, 9, 0), actor("Lía"), before, answered), revision(3, at(10, 10, 0), actor("Lía"), answered, sale)];
  const page = await render(<ReceiptHistory history={history} accounts={[]} documentType="venta" />);
  assert.ok(page.host.querySelector('[data-testid="history-606"]') === null);
  await page.close();
});

test("a draft the first Business RNC moved reads as a change through Cuadrao with its reason, not a second read", async () => {
  const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
  const sale = { ...facts("1200.00"), kind: known("income") } as unknown as BusinessFacts;
  const history = [
    revision(1, at(10, 9, 25), actor("Ana Peña", "extractor"), null, facts("1200.00")),
    { ...revision(2, at(11, 8, 0), actor("Ana Peña", "extractor"), facts("1200.00"), sale), reason: "business_rnc_set" as const },
  ];
  const page = await render(<ReceiptHistory history={history} accounts={[]} documentType="venta" />);
  const lines = [...page.host.querySelectorAll("li")].map(eventLines);
  assert.deepEqual(lines, [
    ["Actividad", "Lo emitió tu negocio", "Ana Peña vía Cuadrao"],
    ["Leído", "Cuadrao"],
  ]);
  const chips = page.host.querySelector('[data-testid="history-diff"]')!;
  assert.deepEqual([chips.querySelector("del")?.textContent, chips.querySelector("ins")?.textContent], ["Gasto", "Ingreso"]);
  assert.equal(page.host.querySelector('[data-testid="history-note"]')?.textContent, "Lo emitió tu negocio");
  assert.ok(!(page.host.textContent ?? "").includes("Venta"));
  await page.close();
});

test("a pair settled as different purchases reads as one line naming the other document, not a generic change", async () => {
  const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
  const duplicate = { decision: "different_purchase" as const, other_draft_id: "draft-original", other_counterparty: "Ferretería Ochoa", other_filename: "factura.pdf" };
  const history = [
    revision(1, at(10, 9, 25), actor("Ana Peña", "extractor"), null, facts("1200.00")),
    { ...revision(2, at(11, 8, 0), actor("Ana Peña"), facts("1200.00"), facts("1200.00")), duplicate },
  ];
  const page = await render(<ReceiptHistory history={history} accounts={[]} />);
  const lines = [...page.host.querySelectorAll("li")].map(eventLines);
  assert.deepEqual(lines, [
    ["Marcado como compra distinta de Ferretería Ochoa, factura.pdf", "Ana Peña"],
    ["Leído", "Cuadrao"],
  ]);
  await page.close();
});

test("a pair settled as different purchases names a purged other document as deleted, never a raw key", async () => {
  const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
  const duplicate = { decision: "different_purchase" as const, other_draft_id: "draft-purged", other_counterparty: null, other_filename: null };
  const history = [{ ...revision(2, at(11, 8, 0), actor("Ana Peña"), facts("1200.00"), facts("1200.00")), duplicate }];
  const page = await render(<ReceiptHistory history={history} accounts={[]} />);
  const lines = [...page.host.querySelectorAll("li")].map(eventLines);
  assert.deepEqual(lines, [["Marcado como compra distinta de Documento eliminado", "Ana Peña"]]);
  await page.close();
});

describe("a fiscal save in Historial", () => {
  const field = (name: string, kind: DgiiField["kind"] = "money", options: string[] = []): DgiiField => ({ name, label: name, kind, options });
  const fields: DgiiFields = {
    "606": [field("id_type", "select", ["1", "2"]), field("category", "select", ["02"]), field("goods_amount"), field("itbis_withheld"), field("itbis_cost"), field("income_withholding_type", "select", ["02"]), field("payment_method", "select", ["03"])],
    "607": [field("income_type", "select", ["1"]), field("card")],
  };
  const declared = (form: "606" | "607", values: Record<string, string | null>) => ({ form, ...values }) as DgiiDeclaration;
  const save = (version: number, before: DgiiDeclaration | null, after: DgiiDeclaration): BusinessDraftRevision => ({ ...revision(version, at(12, 20, version), actor("Ana Pérez"), facts("3450.00"), facts("3450.00")), before_dgii: before, after_dgii: after });
  const entries = saves;
  const changes = changeLines;

  test("a 606 save names the 606 and shows each field it changed, old struck through", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const after = declared("606", { id_type: "1", goods_amount: "3450.00", itbis_cost: null });
    const page = await render(<ReceiptHistory history={[save(3, declared("606", { id_type: null }), after)]} accounts={[]} dgiiFields={fields} />, { dgiiNames: true });
    const [entry] = entries(page.host);
    assert.equal(entry.querySelector("p")?.textContent, "Datos del 606 guardados");
    // The names Datos fiscales gives the same fields, not the DGII column headers.
    assert.deepEqual(changes(entry), [["Tipo de ID", "Sin dato", "01 · RNC"], ["Bienes", null, "RD$ 3,450.00"]]);
    assert.ok(entry.querySelector('[data-testid="history-more"]') === null, "two changes need no button");
    await page.close();
  });

  test("Aceptar shows only Aceptado: the answers the app filled in that it saved are no person's change", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const filled = { ...save(3, declared("606", { payment_method: null }), declared("606", { payment_method: "03" })), approval: true };
    const approval = { status: "recorded", activity_id: "x", reviewed_version: 2, approved_revision: 2, approved_at: at(12, 20, 4), actor: actor("Ana Pérez") } as BusinessDossier["approval_result"];
    const read = revision(2, at(12, 19, 42), actor("Cuadrao", "extractor"), null, filled.before!);
    const page = await render(<ReceiptHistory history={[read, filled]} accounts={[]} dgiiFields={fields} approval={approval} />, { dgiiNames: true });
    assert.deepEqual(entries(page.host).map(eventLines), [[accepted, "Pasó a Registros", "Ana Pérez"], ["Leído", "Cuadrao"]]);
    assert.doesNotMatch(page.host.textContent ?? "", /Desconocido|guardados|Se revisó/);
    await page.close();
  });

  test("a 607 save names the 607", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const page = await render(<ReceiptHistory history={[save(3, null, declared("607", { income_type: "1", card: "12980.00" }))]} accounts={[]} dgiiFields={fields} documentType="venta" />);
    const [entry] = entries(page.host);
    assert.equal(entry.querySelector("p")?.textContent, "Datos del 607 guardados");
    assert.deepEqual(changes(entry).map(([name]) => name), ["Tipo de ingreso", "Tarjeta de débito o crédito"]);
    await page.close();
  });

  test("more than two changes show two, then a button reveals the rest", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const before = declared("606", { itbis_withheld: "0.00", income_withholding_type: null, category: null, payment_method: null });
    const after = declared("606", { itbis_withheld: "270.00", income_withholding_type: "02", category: "02", payment_method: "03" });
    const page = await render(<ReceiptHistory history={[save(4, before, after)]} accounts={[]} dgiiFields={fields} />);
    const [entry] = entries(page.host);
    assert.deepEqual(changes(entry).map(([name]) => name), ["Tipo de gasto", "ITBIS Retenido"]);
    const more = entry.querySelector<HTMLButtonElement>('[data-testid="history-more"]')!;
    assert.equal(more.tagName, "BUTTON");
    assert.equal(more.textContent, "Ver 2 cambios más");
    assert.equal(more.getAttribute("aria-expanded"), "false");
    assert.ok(more.querySelector("svg"), "the app's chevron");
    assert.ok(document.getElementById(more.getAttribute("aria-controls")!) === entry.querySelector('[data-testid="history-changes"]'));
    await page.act(async () => { more.click(); });
    assert.equal(more.getAttribute("aria-expanded"), "true");
    assert.equal(more.textContent, "Ver menos");
    assert.deepEqual(changes(entry), [
      ["Tipo de gasto", "Sin dato", "Gastos por trabajos, suministros y servicios"],
      ["ITBIS Retenido", "RD$ 0.00", "RD$ 270.00"],
      ["Tipo de Retención en ISR", "Sin dato", "Honorarios por servicios"],
      ["Forma de pago", "Sin dato", "Tarjeta crédito/débito"],
    ]);
    await page.close();
    const three = await render(<ReceiptHistory history={[save(4, before, { ...after, payment_method: null })]} accounts={[]} dgiiFields={fields} />);
    assert.equal(three.host.querySelector('[data-testid="history-more"]')?.textContent, "Ver 1 cambio más");
    await three.close();
  });

  test("a withholding, income and ID code reads with its DGII name", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const named: DgiiFields = { "606": [field("income_withholding_type", "select", ["02"])], "607": [field("id_type", "select", ["1", "2", "3"]), field("income_type", "select", ["1"])] };
    const page = await render(<>
      <ReceiptHistory history={[save(3, null, declared("606", { income_withholding_type: "02" }))]} accounts={[]} dgiiFields={named} />
      <ReceiptHistory history={[save(4, null, declared("607", { id_type: "3", income_type: "1" }))]} accounts={[]} dgiiFields={named} documentType="venta" />
    </>, { dgiiNames: true });
    assert.deepEqual(entries(page.host).map((entry) => changes(entry)), [
      [["Tipo de Retención en ISR", null, "02 · Honorarios por servicios"]],
      [["Tipo de ID", null, "03 · Pasaporte o ID tributaria"], ["Tipo de ingreso", null, "01 · Ingresos por operaciones (no financieros)"]],
    ]);
    await page.close();
  });

  test.each([
    ["es-419", ["01 · RNC", "02 · Cédula", "03 · Pasaporte o ID tributaria"]],
    ["en", ["01 · RNC", "02 · Cédula", "03 · Passport or tax ID"]],
  ])("Tipo Id reads with two digits in %s", async (lng, shown) => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const ids: DgiiFields = { "606": [], "607": [field("id_type", "select", ["1", "2", "3"])] };
    const page = await render(<>{["1", "2", "3"].map((code) => <ReceiptHistory key={code} history={[save(3, null, declared("607", { id_type: code }))]} accounts={[]} dgiiFields={ids} documentType="venta" />)}</>, { dgiiNames: true, lng });
    assert.deepEqual(entries(page.host).map((entry) => changes(entry)[0]?.[2]), shown);
    await page.close();
  });

  test("a save that changed no field reads Se revisó esta versión.", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const same = declared("606", { itbis_cost: "180.00", category: null });
    const page = await render(<ReceiptHistory history={[save(5, same, { ...same }), save(6, null, declared("607", { income_type: null }))]} accounts={[]} dgiiFields={fields} />);
    assert.deepEqual(entries(page.host).map((entry) => entry.querySelector("p")?.textContent), ["Se revisó esta versión.", "Se revisó esta versión."]);
    await page.close();
  });

  test("Leído is Cuadrao's, not the person's", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const page = await render(<ReceiptHistory history={[revision(1, at(12, 20, 0), actor("QA Owner", "extractor"), null, facts("3450.00"))]} accounts={[]} />);
    const [entry] = entries(page.host);
    assert.deepEqual(eventLines(entry), ["Leído", "Cuadrao"]);
    await page.close();
  });

  describe("a 607 save", () => {
    const forms = ["cash", "bank", "card", "credit", "gift", "barter", "other_payment"];
    const sale: DgiiFields = { "606": [], "607": [field("income_type", "select", ["1", "2"]), field("billed_amount"), ...forms.map((name) => field(name))] };
    const shown = async (before: DgiiDeclaration | null, after: DgiiDeclaration, reviewed?: string[]) => {
      const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
      const page = await render(<ReceiptHistory documentType="venta" history={[{ ...save(3, before, after), reviewed_declaration_fields: reviewed }]} accounts={[]} dgiiFields={sale} salePaymentForms={forms} />, { dgiiNames: true });
      const [entry] = entries(page.host);
      const lines = entry ? changes(entry) : null;
      const text = entry?.textContent ?? "";
      await page.close();
      return { lines, text };
    };

    test("Tipo de ingreso and Forma de pago are one line each, named as General names them, with no bucket amount", async () => {
      const { lines, text } = await shown(
        declared("607", { income_type: "1", billed_amount: "1000.00", cash: "1000.00", card: null }),
        declared("607", { income_type: "2", billed_amount: "1000.00", cash: "0.00", card: "1000.00" }),
      );
      assert.deepEqual(lines, [
        ["Tipo de ingreso", "01 · Ingresos por operaciones (no financieros)", "02 · Ingresos financieros"],
        ["Forma de pago", "Efectivo", "Tarjeta de débito o crédito"],
      ]);
      assert.doesNotMatch(text, /1,000\.00|0\.00/);
    });

    test("a first save names the form the sale was paid by, with nothing to strike", async () => {
      const { lines } = await shown(null, declared("607", { gift: "250.00" }));
      assert.deepEqual(lines, [["Forma de pago", null, "Bonos o certificados de regalo"]]);
    });

    test("a split names each form it holds", async () => {
      const { lines } = await shown(declared("607", { cash: "1000.00" }), declared("607", { cash: "400.00", other_payment: "600.00" }));
      assert.deepEqual(lines, [["Forma de pago", "Efectivo", "Efectivo, Otras formas de venta"]]);
    });

    test("a person's move between two forms that are not the first is one Forma de pago line", async () => {
      const { lines } = await shown(declared("607", { cash: null, bank: "1000.00", card: null }), declared("607", { cash: null, bank: null, card: "1000.00" }), ["bank", "card"]);
      assert.deepEqual(lines, [["Forma de pago", "Cheque, transferencia o depósito", "Tarjeta de débito o crédito"]]);
    });

    test("a reviewed save that names no form hides an incidental Forma de pago change", async () => {
      const { lines } = await shown(declared("607", { income_type: "1", bank: "1000.00" }), declared("607", { income_type: "2", card: "1000.00" }), ["income_type"]);
      assert.deepEqual(lines, [["Tipo de ingreso", "01 · Ingresos por operaciones (no financieros)", "02 · Ingresos financieros"]]);
    });

    test("an amount that moved inside the same form is not a change of Forma de pago", async () => {
      const { lines } = await shown(declared("607", { billed_amount: "1000.00", cash: "1000.00" }), declared("607", { billed_amount: "1200.00", cash: "1200.00" }));
      assert.deepEqual(lines, [["Monto facturado", "RD$ 1,000.00", "RD$ 1,200.00"]]);
    });
  });

  test("no 607 field name is cut short, in either language", async () => {
    const i18next = (await import("i18next")).default;
    for (const lng of ["es-419", "en"]) {
      const translation = JSON.parse(readFileSync(new URL(`../public/locales/${lng}/common.json`, import.meta.url), "utf8"));
      const i18n = i18next.createInstance();
      await i18n.init({ lng, resources: { [lng]: { translation } } });
      for (const name of Object.keys(translation.business.dgii.field_607)) assert.doesNotMatch(i18n.t(`business.dgii.field_607.${name}`), /…|\.\.\.|·/, `${lng} ${name}`);
    }
  });

  test("the card never says 606 / 607 and has no field dump", async () => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const history = [save(3, null, declared("606", { id_type: "1" })), save(4, null, declared("607", { card: "1.00" }))];
    const page = await render(<ReceiptHistory history={history} accounts={[]} dgiiFields={fields} />);
    const card = page.host.querySelector('[data-testid="receipt-history"]')!;
    assert.doesNotMatch(card.textContent ?? "", /606 \/ 607|Datos fiscales/);
    assert.ok(card.querySelector("details") === null);
    await page.close();
  });

  /** What the fiscal declaration editor shows for one field: an amount with its currency symbol, the chosen option, or the typed text. */
  const editorShows = (host: HTMLElement, name: string) => {
    const control = host.querySelector<HTMLInputElement | HTMLSelectElement>(`#fiscal-declaration-${name}, [data-testid="fiscal-declaration-${name}"]`)!;
    if (control instanceof HTMLSelectElement) return control.selectedOptions[0]?.textContent;
    const symbol = control.getAttribute("inputmode") === "decimal" ? control.parentElement?.querySelector("span")?.textContent : null;
    return symbol ? `${symbol} ${control.value}` : control.value;
  };

  test.each([
    { kind: "money", field: field("itbis_withheld"), value: "12980.5" },
    { kind: "select", field: field("id_type", "select", ["1", "2"]), value: "2" },
    { kind: "select with a DGII name", field: field("income_withholding_type", "select", ["02"]), value: "02" },
    { kind: "date", field: field("paid_on", "date"), value: "2026-11-12" },
    { kind: "text", field: field("modified_ncf", "text"), value: "B0100000123" },
  ])("a $kind value reads in Historial as the fiscal editor shows it", async ({ field: shown, value }) => {
    const { default: ReceiptHistory } = await import("@/components/business-app/ReceiptHistory");
    const { default: FiscalDeclarationEditor } = await import("@/components/business-app/FiscalDeclarationEditor");
    const { createDossierFixtures, dossierFixtureIds } = await import("@/components/business-app/dossier-fixtures");
    const fixture = await createDossierFixtures([{ id: "cash", type: "cash", currency: "DOP", nickname: "Caja" }] as BusinessAccount[]).dossier(dossierFixtureIds.fiscal);
    const dossier: BusinessDossier = { ...fixture, dgii: declared("606", { [shown.name]: value }), inheritance: {}, note_kind: "credit" };
    const only: DgiiFields = { "606": [shown], "607": [] };
    const saved = { ...revision(3, at(12, 20, 0), actor("Ana Pérez"), dossier.facts, dossier.facts), before_dgii: null, after_dgii: dossier.dgii };
    const page = await render(<>
      <FiscalDeclarationEditor dossier={dossier} fields={only} disabled={false} reviewFiscal={async () => dossier} onChanged={() => {}} onBusy={() => {}} onDirty={() => {}} />
      <ReceiptHistory history={[saved]} accounts={[]} dgiiFields={only} />
    </>);
    const [entry] = entries(page.host);
    const [[, , history]] = changes(entry);
    const valueButton = page.host.querySelector<HTMLElement>(`[data-field="${shown.name}"] [data-row-value]`);
    assert.ok(valueButton);
    // A date reads the same open or closed, and Tipo de ID never opens.
    if (shown.kind === "date" || !(valueButton instanceof HTMLButtonElement)) {
      assert.equal(history, valueButton.textContent);
    } else {
      await page.act(async () => valueButton.click());
      assert.equal(history, editorShows(page.host, shown.name));
    }
    await page.close();
  });
});

for (const saved of [false, true]) test(`a type change suppresses incidental declaration changes, saved declaration ${saved}`, async () => {
  const ReceiptHistory = (await import("@/components/business-app/ReceiptHistory")).default;
  const before = facts("1180.00");
  const history = [{ ...revision(3, at(11, 8, 0), actor("Ana Peña"), before, { ...before, kind: known("income") }),
    before_document_type: "recibo" as const, after_document_type: "venta" as const,
    before_dgii: saved ? { form: "606" as const, id_type: "1", category: "02" } : null,
    after_dgii: { form: "607" as const, id_type: null },
  }];
  const fields: DgiiFields = { "606": [], "607": [{ name: "id_type", label: "Tipo de ID", kind: "select", options: ["1"] }] };
  const page = await render(<ReceiptHistory history={history} accounts={[]} documentType="venta" dgiiFields={fields} />);
  try { assert.deepEqual([...page.host.querySelectorAll("li")].map(eventLines), [["Tipo", "Ana Peña"]]); assert.deepEqual(diffs(page.host), [["Compra", "Venta"]]); }
  finally { await page.close(); }
});

describe("a type change with what the person also set", () => {
  const before = { ...facts("1180.00"), category_id: known("cat-1"), fiscal: { rnc: known("101000001"), ncf: unknown, ecf: unknown, itbis: unknown, include_606: unknown } } as unknown as BusinessFacts;
  const sale = (amount: string) => ({ ...before, amount: known(amount), kind: known("income"), category_id: unknown, fiscal: { ...before.fiscal, rnc: unknown } }) as unknown as BusinessFacts;
  const fields: DgiiFields = { "606": [], "607": [{ name: "id_type", label: "Tipo de ID", kind: "select", options: ["1", "2"] }] };
  const retype = (after: BusinessFacts, reviewed: { facts: string[]; declaration: string[] }) => ({
    ...revision(3, at(11, 8, 0), actor("Ana Peña"), before, after),
    before_document_type: "recibo" as const, after_document_type: "venta" as const,
    before_dgii: { form: "606" as const, id_type: "1", category: "02" }, after_dgii: { form: "607" as const, id_type: null },
    reviewed_fact_fields: reviewed.facts, reviewed_declaration_fields: reviewed.declaration,
  });

  for (const stated of [[], ["kind"]]) test(`a total corrected in the same save keeps its line beside Tipo, kind named ${stated.length > 0}`, async () => {
    const ReceiptHistory = (await import("@/components/business-app/ReceiptHistory")).default;
    const page = await render(<ReceiptHistory history={[retype(sale("1300.00"), { facts: ["amount", ...stated], declaration: [] })]} accounts={[]} documentType="venta" dgiiFields={fields} />);
    try {
      assert.deepEqual([...page.host.querySelectorAll("li")].map(eventLines), [["Tipo", "Ana Peña"], ["Total", "Ana Peña"]]);
      assert.deepEqual(diffs(page.host), [["Compra", "Venta"], ["RD$ 1,180.00", "RD$ 1,300.00"]]);
      assert.doesNotMatch(page.host.textContent ?? "", /Actividad|Categoría|RNC|Tipo de ID/);
    } finally { await page.close(); }
  });

  test("a type change alone is still one Tipo line", async () => {
    const ReceiptHistory = (await import("@/components/business-app/ReceiptHistory")).default;
    const page = await render(<ReceiptHistory history={[retype(sale("1180.00"), { facts: [], declaration: [] })]} accounts={[]} documentType="venta" dgiiFields={fields} />);
    try {
      assert.deepEqual([...page.host.querySelectorAll("li")].map(eventLines), [["Tipo", "Ana Peña"]]);
      assert.deepEqual(diffs(page.host), [["Compra", "Venta"]]);
    } finally { await page.close(); }
  });

  test("a type change the server cannot attribute keeps every other changed fact", async () => {
    const ReceiptHistory = (await import("@/components/business-app/ReceiptHistory")).default;
    const entry = { ...retype({ ...before, amount: known("1300.00"), kind: known("income") } as unknown as BusinessFacts, { facts: [], declaration: [] }), reviewed_fact_fields: null, reviewed_declaration_fields: null };
    const page = await render(<ReceiptHistory history={[entry]} accounts={[]} documentType="venta" dgiiFields={fields} />);
    try {
      assert.deepEqual([...page.host.querySelectorAll("li")].map(eventLines), [["Tipo", "Ana Peña"], ["Total", "Ana Peña"]]);
      assert.deepEqual(diffs(page.host), [["Compra", "Venta"], ["RD$ 1,180.00", "RD$ 1,300.00"]]);
    } finally { await page.close(); }
  });

  test("a declaration field set in the same save keeps its line", async () => {
    const ReceiptHistory = (await import("@/components/business-app/ReceiptHistory")).default;
    const entry = { ...retype(sale("1180.00"), { facts: [], declaration: ["id_type"] }), after_dgii: { form: "607" as const, id_type: "2" } };
    const page = await render(<ReceiptHistory history={[entry]} accounts={[]} documentType="venta" dgiiFields={fields} />);
    try {
      assert.equal(page.host.querySelectorAll('[data-testid="history-change"]').length, 1);
      assert.match(page.host.textContent ?? "", /Tipo de ID/);
    } finally { await page.close(); }
  });
});

test("restored subtotal history displays the historical amount supplied by the server", async () => {
  const ReceiptHistory = (await import("@/components/business-app/ReceiptHistory")).default;
  const before = { ...facts("1180.00"), net_amount: known("900.00") };
  const entry = { ...revision(3, at(11, 8, 0), actor("Ana Peña"), before, { ...before, net_amount: unknown }),
    before_net_amount: { amount: "900.00", source: "edited" as const }, after_net_amount: { amount: "1000.00", source: "calculated" as const } };
  const page = await render(<ReceiptHistory history={[entry]} accounts={[]} />);
  try { assert.deepEqual(diffs(page.host), [["RD$ 900.00", "RD$ 1,000.00"]]); } finally { await page.close(); }
});

for (const [lng, words] of [["es-419", "Sale del subtotal"], ["en", "Comes from the subtotal"]]) test.each([
  ["750.00", "250.00", "RD$ 250.00"],
  ["0.00", "1000.00", "RD$ 1,000.00"],
] as const)(`${lng}: only the automatic side names its source with %s left`, async (services, goods, shownGoods) => {
  const ReceiptHistory = (await import("@/components/business-app/ReceiptHistory")).default;
  const before = facts("1180.00");
  const entry = { ...revision(3, at(11, 8, 0), actor("Ana Peña"), before, before),
    before_dgii: { form: "606" as const, services_amount: "400.00", goods_amount: "600.00" },
    after_dgii: { form: "606" as const, services_amount: services, goods_amount: goods },
    reviewed_declaration_fields: ["goods_amount"], inherited_declaration_fields: ["services_amount"] };
  const fields: DgiiFields = { "606": ["services_amount", "goods_amount"].map(name => ({ name, label: name, kind: "money", options: [] })), "607": [] };
  const page = await render(<ReceiptHistory history={[entry]} accounts={[]} dgiiFields={fields} />, { lng });
  try {
    const lines = [...page.host.querySelectorAll('[data-testid="history-change"]')];
    assert.equal(lines.length, 2);
    assert.ok(lines[0].textContent?.includes(words));
    assert.match(lines[0].querySelector("del")?.textContent ?? "", /400\.00/);
    assert.equal(lines[0].querySelector("ins")?.textContent, `RD$ ${services}`);
    assert.ok(!lines[1].textContent?.includes(words));
    assert.equal(lines[1].querySelector("ins")?.textContent, shownGoods);
  } finally { await page.close(); }
});

for (const name of ["category", "itbis"]) test(`history shows only the server's explicit ${name} edit`, async () => {
  const ReceiptHistory = (await import("@/components/business-app/ReceiptHistory")).default;
  const before = facts("1180.00");
  const entry = { ...revision(3, at(11, 8, 0), actor("Ana Peña"), before, before),
    before_dgii: { form: "606" as const, category: "02", itbis: "150.00", paid_on: "2026-10-09", goods_amount: "1000.00" },
    after_dgii: { form: "606" as const, category: "09", itbis: "180.00", paid_on: null, goods_amount: "970.00" }, reviewed_declaration_fields: [name] };
  const fields: DgiiFields = { "606": ["category", "itbis", "paid_on", "goods_amount"].map(name => ({ name, label: name, kind: name === "paid_on" ? "date" as const : "money" as const, options: [] })), "607": [] };
  const page = await render(<ReceiptHistory history={[entry]} accounts={[]} dgiiFields={fields} />);
  try { assert.equal(page.host.querySelectorAll('[data-testid="history-change"]').length, 1); assert.doesNotMatch(page.host.textContent ?? "", /Fecha de pago|Desconocido/); } finally { await page.close(); }
});
