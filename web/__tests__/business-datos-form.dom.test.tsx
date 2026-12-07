import assert from "node:assert/strict";
import { afterAll, afterEach, beforeAll, describe, test } from "bun:test";
import { GlobalRegistrator } from "@happy-dom/global-registrator";
import { act } from "react";
import { createRoot } from "react-dom/client";
import i18next from "i18next";
import { I18nextProvider } from "react-i18next";

import type { BusinessContextValue } from "@/components/business-app/BusinessWorkspace";
import type { TaxIdSaved } from "@/components/business-app/BusinessFiscalProfile";
import type { FiscalProfile, FiscalProfileInput, RegistryAnswer } from "@/lib/business-dgii";

// Negocio, Perfil: the RNC's own step. One field takes the RNC or the cédula, the server names
// which one a number is, and the save writes through the fiscal profile.
beforeAll(() => {
  GlobalRegistrator.register({ url: "http://localhost/biz" });
  (globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
});
afterEach(() => { document.body.innerHTML = ""; });
afterAll(async () => { await GlobalRegistrator.unregister(); });

const rnc = () => `1${Array.from({ length: 8 }, () => Math.floor(Math.random() * 9) + 1).join("")}`;
type Start = Pick<FiscalProfile, "name" | "tax_id"> & { legal_name?: FiscalProfile["legal_name"] };

/** The sheet over a fake fiscal profile. `registry` is the server naming a number; without it there is no registry to ask. */
async function mount(start: Start, { failWrites = false, registry }: { failWrites?: boolean; registry?: (value: string) => RegistryAnswer } = {}) {
  const writes: FiscalProfileInput[] = [];
  const saved: TaxIdSaved[] = [];
  const spanish = (await import("@/public/locales/es-419/common.json")).default;
  const { default: BusinessFiscalProfile } = await import("@/components/business-app/BusinessFiscalProfile");
  const { BusinessContext } = await import("@/components/business-app/BusinessWorkspace");
  const i18n = i18next.createInstance();
  await i18n.init({ lng: "es-419", resources: { "es-419": { translation: spanish } }, interpolation: { escapeValue: false } });
  const profile: FiscalProfile = { legal_name: null, can_edit: true, ...start };
  const save = async (input: FiscalProfileInput) => {
    writes.push(input);
    if (failWrites) throw Object.assign(new Error("unavailable"), { status: 500 });
    const digits = input.tax_id?.value.replace(/\D/g, "") ?? "";
    return { ...profile, name: input.name, tax_id: digits ? { type: digits.length === 11 ? "cedula" as const : "rnc" as const, value: digits } : null, retyped_drafts: 0 };
  };
  const context = { source: { lookupRegistry: registry ? async (taxId: { value: string }) => registry(taxId.value.replace(/\D/g, "")) : undefined } } as unknown as BusinessContextValue;
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () => root.render(
    <I18nextProvider i18n={i18n}><BusinessContext.Provider value={context}>
      <BusinessFiscalProfile profile={profile} save={save} saveLegalName={registry ? async () => profile : undefined} onSaved={(done) => saved.push(done)} onHeldElsewhere={() => undefined} onClose={() => undefined} />
    </BusinessContext.Provider></I18nextProvider>,
  ));
  const settle = async () => { for (let i = 0; i < 4; i += 1) await act(async () => { await new Promise((resolve) => setTimeout(resolve, 5)); }); };
  await settle();
  const field = () => document.querySelector<HTMLInputElement>('[name="tax-id-value"]') as HTMLInputElement;
  const note = () => document.getElementById(`${field().id}-note`)?.textContent;
  const suffix = () => document.getElementById(`${field().id}-suffix`)?.textContent ?? null;
  const type = async (value: string) => {
    await act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")?.set?.call(field(), value);
      field().dispatchEvent(new Event("input", { bubbles: true }));
    });
    await settle();
  };
  const leave = () => act(async () => { field().focus(); field().blur(); });
  const submit = () => document.querySelector<HTMLButtonElement>('button[type="submit"]') as HTMLButtonElement;
  const save_ = async () => { await act(async () => { submit().click(); }); await settle(); };
  return { writes, saved, field, note, suffix, type, leave, submit, save: save_, close: () => act(async () => root.unmount()) };
}

const listed = (value: string): RegistryAnswer => ({ tax_id: { type: value.length === 11 ? "cedula" : "rnc", value }, verification: "sin_verificar", record: null, checked_at: "2026-12-06T12:00:00Z" });

describe("Negocio, the RNC sheet", () => {
  test("one field takes the RNC or the cédula: text with a numeric keyboard, and it names the Business it is for", async () => {
    const value = rnc();
    const form = await mount({ name: "Ferretería Luna", tax_id: { type: "rnc", value } });
    try {
      const dialog = document.querySelector('[data-testid="business-tax-id-sheet"]');
      assert.ok(dialog, "the step is a dialog of its own");
      assert.deepEqual([...dialog.querySelectorAll("label")].map((label) => label.textContent), ["RNC o cédula(Opcional)"]);
      assert.equal(dialog.querySelectorAll("input, select, textarea").length, 1, "no kind to choose and no name to type");
      assert.equal(document.querySelector('[data-testid="tax-id-sheet-business"]')?.textContent, "Ferretería Luna");
      assert.equal(form.field().value, value);
      assert.equal(form.field().type, "text");
      assert.equal(form.field().inputMode, "numeric");
      assert.equal(form.submit().disabled, true, "nothing changed, nothing to save");
    } finally {
      await form.close();
    }
  });

  test("the hint counts nine digits until a tenth is typed, then eleven", async () => {
    const form = await mount({ name: "Ferretería Luna", tax_id: null });
    try {
      assert.equal(form.note(), "9 dígitos. Puedes usar guiones.");
      await form.type("131-23456-7");
      assert.equal(form.note(), "9 dígitos. Puedes usar guiones.");
      await form.type("001-1234567");
      assert.equal(form.note(), "11 dígitos. Puedes usar guiones.");
    } finally {
      await form.close();
    }
  });

  test("the server names the number: nine digits read RNC, eleven read Cédula, and the field is the same one throughout", async () => {
    const form = await mount({ name: "Ferretería Luna", tax_id: null }, { registry: listed });
    try {
      const field = form.field();
      assert.equal(form.suffix(), null, "nothing is named before a whole number");
      await form.type("131234567");
      assert.equal(form.suffix(), "RNC");
      await form.type("00112345678");
      assert.equal(form.suffix(), "Cédula");
      assert.ok(form.field() === field, "naming the number does not replace the field being typed in");
    } finally {
      await form.close();
    }
  });

  test("ten digits wait for the person to leave the field, then name both lengths, and clear once fixed", async () => {
    const form = await mount({ name: "Ferretería Luna", tax_id: null });
    try {
      await form.type("1312345678");
      assert.equal(form.field().getAttribute("aria-invalid"), null);
      await form.leave();
      assert.equal(form.note(), "Un RNC tiene 9 dígitos. Una cédula tiene 11 dígitos.");
      assert.equal(form.field().getAttribute("aria-invalid"), "true");
      await form.save();
      assert.deepEqual(form.writes, [], "a number of the wrong length is never sent");
      const value = rnc();
      await form.type(value);
      assert.equal(form.note(), "9 dígitos. Puedes usar guiones.");
      await form.save();
      assert.deepEqual(form.writes, [{ name: "Ferretería Luna", previous_name: "Ferretería Luna", tax_id: { value }, previous_tax_id: null }]);
      assert.deepEqual(form.saved.map((done) => [done.profile.tax_id, done.retyped]), [[{ type: "rnc", value }, 0]]);
    } finally {
      await form.close();
    }
  });

  test("an emptied field removes the number", async () => {
    const value = rnc();
    const form = await mount({ name: "Ferretería Luna", tax_id: { type: "rnc", value } });
    try {
      await form.type("");
      await form.save();
      assert.deepEqual(form.writes, [{ name: "Ferretería Luna", previous_name: "Ferretería Luna", tax_id: null, previous_tax_id: { type: "rnc", value } }]);
    } finally {
      await form.close();
    }
  });

  test("a failed save says so in the sheet, with Reintentar under its text, and keeps what was typed", async () => {
    const form = await mount({ name: "Ferretería Luna", tax_id: null }, { failWrites: true });
    try {
      const value = rnc();
      await form.type(value);
      await form.save();
      const alert = document.querySelector('[data-testid="business-fiscal-profile"] [role="alert"]');
      const retry = [...(alert?.querySelectorAll("button") ?? [])].find((button) => button.textContent === "Reintentar");
      assert.equal(retry?.textContent, "Reintentar");
      assert.ok(retry?.parentElement === alert?.querySelector("p")?.parentElement, "the retry sits in the text's column");
      assert.equal(form.field().value, value);
      assert.deepEqual(form.saved, []);
      await act(async () => retry?.click());
      assert.equal(form.writes.length, 2, "Reintentar sends the save again");
    } finally {
      await form.close();
    }
  });

  test("a confirmed razón social is offered as the name, and taking it saves that name", async () => {
    const value = rnc();
    const form = await mount({ name: "Ferretería Luna", tax_id: { type: "rnc", value }, legal_name: { value: "Ferretería Luna de Ejemplo SRL", confirmed_at: "2026-11-09T12:00:00Z" } }, { registry: (asked) => ({ tax_id: { type: "rnc", value: asked }, verification: "verificado", record: { rnc: asked, name: "FERRETERIA LUNA DE EJEMPLO SRL", trade_name: null, status: "ACTIVO", file_date: "2026-10-20" }, checked_at: "2026-12-06T12:00:00Z" }) });
    try {
      const offer = document.querySelector<HTMLButtonElement>('[data-testid="use-legal-name"]');
      assert.equal(offer?.textContent, "Usar «Ferretería Luna de Ejemplo SRL» como nombre");
      await act(async () => offer?.click());
      assert.equal(document.querySelector('[data-testid="tax-id-sheet-business"]')?.textContent, "Ferretería Luna de Ejemplo SRL");
      assert.ok(document.querySelector('[data-testid="use-legal-name"]') === null);
      assert.deepEqual(form.writes, [], "taking the name saves nothing until Guardar cambios");
      await form.save();
      assert.deepEqual(form.writes, [{ name: "Ferretería Luna de Ejemplo SRL", previous_name: "Ferretería Luna", tax_id: { value }, previous_tax_id: { type: "rnc", value } }]);
    } finally {
      await form.close();
    }
  });

  test("with no razón social there is no name offer", async () => {
    const form = await mount({ name: "Ferretería Luna", tax_id: null });
    try {
      assert.ok(document.querySelector('[data-testid="use-legal-name"]') === null);
    } finally {
      await form.close();
    }
  });
});
