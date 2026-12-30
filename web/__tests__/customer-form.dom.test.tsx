import assert from "node:assert/strict";
import { test } from "bun:test";
import details from "@cuadrao/shared/business-details-limits.json";
import limits from "@cuadrao/shared/invoice-text-limits.json";
import { InvoiceProblem } from "@/lib/business-invoices-api";
import { SCREENS, customer, fakeServer, mount, registerCustomerPage, unmount, type CustomerPage } from "./fixtures/customer-page";

await registerCustomerPage();

const LENGTH = "Escribe los 10 dígitos del número, incluido el código de área.";
const TAX_ID = "Ingresa un RNC de 9 dígitos o una cédula de 11. Puedes usar guiones.";
/** One letter more than an invoice has room for. */
const LONG = { name: "N".repeat(limits.customer.name_sent + 1), address: "D".repeat(details.address + 1) }, LONG_SAYS = { name: "Usa 150 caracteres o menos.", address: "Usa 100 caracteres o menos." };
const dialog = () => document.querySelector<HTMLElement>('[data-testid="customer-dialog"]');
const adding = async (page: CustomerPage) => { await page.click("Agregar cliente"); return page; };
const answerLater = <T,>() => { let release!: (value: T) => void; const answer = new Promise<T>(resolve => { release = resolve; }); return { answer, release }; };

for (const screen of SCREENS) {
  test(`${screen}: Agregar cliente is a short dialog that starts on the name and asks five details in one order`, async () => {
    const page = await adding(await mount(screen));
    assert.equal(dialog()?.querySelector("h2")?.textContent, "Agregar cliente");
    assert.equal(document.activeElement?.id, "customer-name");
    assert.deepEqual(page.labels(dialog()), ["Nombre o razón social", "RNC o cédula · Opcional", "Teléfono o WhatsApp · Opcional", "Correo electrónico · Opcional", "Dirección · Opcional"]);
    assert.deepEqual([...dialog()!.querySelectorAll("input")].map(input => input.placeholder), ["", "", "+1 809 555 0100", "nombre@ejemplo.com", ""]);
    assert.ok(page.button("Guardar cliente")?.closest("form") === null, "the button sits outside the fields that scroll");
  });

  test(`${screen}: a customer needs a name, and the message leaves with the first letter`, async () => {
    const page = await adding(await mount(screen));
    await page.click("Guardar cliente");
    assert.equal(page.errorOf("name"), "Completa este dato."); assert.equal(document.activeElement?.id, "customer-name");
    await page.type("name", "R");
    assert.equal(page.errorOf("name"), undefined);
  });

  test(`${screen}: letters never enter the RNC or the phone, and the field says why`, async () => {
    const page = await adding(await mount(screen));
    await page.type("taxId", "13a1");
    assert.equal(page.field("taxId")?.value, "131"); assert.equal(page.errorOf("taxId"), TAX_ID);
    await page.type("taxId", "1317");
    assert.equal(page.errorOf("taxId"), undefined);
    await page.type("phone", "809x555");
    assert.equal(page.field("phone")?.value, "809555"); assert.equal(page.errorOf("phone"), LENGTH);
    await page.type("phone", "+1 (809) 555-0142");
    assert.equal(page.field("phone")?.value, "+1 (809) 555-0142"); assert.equal(page.errorOf("phone"), undefined);
  });

  test(`${screen}: a letter in the middle leaves the cursor where it was`, async () => {
    const page = await adding(await mount(screen));
    await page.type("taxId", "13179"); const input = page.field("taxId")!;
    await page.act(async () => {
      Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(input, "13x179"); input.setSelectionRange(3, 3);
      input.dispatchEvent(new Event("input", { bubbles: true }));
    });
    assert.deepEqual([input.value, input.selectionStart, input.selectionEnd], ["13179", 2, 2]);
  });

  test(`${screen}: leaving a field gives it its shape or says what is wrong, and an empty one says nothing`, async () => {
    const page = await adding(await mount(screen));
    await page.type("taxId", "131793891"); await page.leaveFor("taxId");
    assert.equal(page.field("taxId")?.value, "1-31-79389-1"); assert.equal(page.errorOf("taxId"), undefined);
    await page.type("taxId", "13179"); await page.leaveFor("taxId");
    assert.equal(page.errorOf("taxId"), TAX_ID); assert.equal(page.field("taxId")?.getAttribute("aria-invalid"), "true");
    await page.type("email", "ventas@"); await page.leaveFor("email");
    assert.equal(page.errorOf("email"), "Ingresa un correo válido.");
    await page.type("email", " ventas@example.test "); await page.leaveFor("email");
    assert.equal(page.field("email")?.value, "ventas@example.test"); assert.equal(page.errorOf("email"), undefined);
    await page.leaveFor("name");
    assert.equal(page.errorOf("name"), undefined, "an empty field waits for Guardar");
  });

  test.each(["name", "address"] as const)(`${screen}: a new %s that an invoice has no room for says so when the person leaves it, keeps every letter, and is not saved`, async key => {
    const page = await adding(await mount(screen));
    await page.type("name", "Repuestos Caribe"); await page.type(key, LONG[key]);
    assert.equal(page.errorOf(key), undefined, "a field is quiet while the person types");
    await page.leaveFor(key);
    assert.deepEqual([page.errorOf(key), page.field(key)?.value.length], [LONG_SAYS[key], LONG[key].length]);
    await page.click("Guardar cliente");
    assert.ok(dialog(), "a text that is too long stops here"); assert.equal(page.server.writes.length, 0);
    await page.type(key, LONG[key].slice(1));
    assert.equal(page.errorOf(key), undefined);
  });

  test(`${screen}: leaving a field for a button shows no message, so the button does not move`, async () => {
    const page = await adding(await mount(screen));
    await page.type("email", "ventas@"); await page.leaveFor("email", page.button("Guardar cliente")!);
    assert.equal(page.errorOf("email"), undefined);
    await page.type("name", "Repuestos Caribe"); await page.click("Guardar cliente");
    assert.equal(page.errorOf("email"), "Ingresa un correo válido."); assert.equal(document.activeElement?.id, "customer-email");
    assert.ok(dialog(), "a half email stops here"); assert.equal(page.server.writes.length, 0);
  });

  test(`${screen}: a new customer in an invoice has the same fields, words and checks`, async () => {
    const page = await mount(screen);
    await page.click("Facturas"); await page.click("Crear factura");
    await page.type("invoice-customer-search", "Ferretería El Roble"); await page.click("Agregar cliente");
    const editor = () => document.querySelector('[data-testid="invoice-editor"] form');
    assert.deepEqual(page.labels(editor()), ["Nombre o razón social", "RNC o cédula · Opcional"]);
    await page.click("Contacto y dirección");
    assert.deepEqual(page.labels(editor()), ["Nombre o razón social", "RNC o cédula · Opcional", "Teléfono o WhatsApp · Opcional", "Correo electrónico · Opcional", "Dirección · Opcional"]);
    await page.type("invoice-taxId", "13a1");
    assert.equal(page.field("invoice-taxId")?.value, "131"); assert.equal(page.errorOf("invoice-taxId"), TAX_ID);
    await page.type("invoice-taxId", "131793891"); await page.leaveFor("invoice-taxId");
    assert.equal(page.field("invoice-taxId")?.value, "1-31-79389-1"); assert.equal(page.errorOf("invoice-taxId"), undefined);
    await page.type("invoice-email", "ventas@"); await page.leaveFor("invoice-email");
    assert.equal(page.errorOf("invoice-email"), "Ingresa un correo válido.");
  });
}

test("the server gives a phone its shape once, when a person leaves it changed", async () => {
  const page = await adding(await mount("connected"));
  page.server.phone = () => ({ phone: "+1 809 555 0142" });
  await page.type("phone", "8095550142"); await page.leaveFor("phone");
  assert.equal(page.field("phone")?.value, "+1 809 555 0142"); assert.deepEqual(page.server.phones, ["8095550142"]);
  await page.leaveFor("phone");
  assert.deepEqual(page.server.phones, ["8095550142"], "the shape it gave needs no second question");
  await page.type("phone", ""); await page.leaveFor("phone");
  assert.equal(page.server.phones.length, 1, "no number, no question");
});

test("a saved phone nobody changed is not asked about", async () => {
  const page = await mount("connected", { server: fakeServer([customer(1, { phone: " ext. 12 " })]) });
  await page.openRow(); await page.click("Editar"); await page.leaveFor("phone");
  assert.deepEqual(page.server.phones, []); assert.equal(page.field("phone")?.value, " ext. 12 ");
});

for (const [code, words] of [
  ["phone_length", LENGTH],
  ["phone_empty", LENGTH],
  ["phone_format", "Revisa el código de área y los demás dígitos del número."],
  ["phone_region", "Usa un número de República Dominicana o Estados Unidos."],
]) {
  test(`leaving a phone shows the server's reason: ${code}`, async () => {
    const page = await adding(await mount("connected"));
    page.server.phone = () => ({ refused: code });
    await page.type("name", "Ana"); await page.type("phone", "809 555"); await page.leaveFor("phone");
    assert.equal(page.errorOf("phone"), words); assert.equal(page.field("phone")?.getAttribute("aria-invalid"), "true");
    await page.click("Guardar cliente");
    assert.equal(page.server.writes.length, 0, "a number the server refused is not sent"); assert.equal(document.activeElement?.id, "customer-phone");
    await page.type("phone", "809 555 0"); assert.equal(page.errorOf("phone"), undefined);
  });

  test(`a refused save says it at the phone: ${code}`, async () => {
    const page = await adding(await mount("connected"));
    page.server.refuse = () => new InvoiceProblem(422, "customer_invalid", { phone: code });
    await page.type("name", "Ana"); await page.type("phone", "809 555"); await page.click("Guardar cliente");
    assert.equal(page.errorOf("phone"), words); assert.equal(document.activeElement?.id, "customer-phone");
    assert.equal(dialog()?.textContent?.includes("Revisa los datos señalados"), false, "said once, at the field");
    await page.click("Guardar cliente"); assert.equal(page.server.writes.length, 1, "the same refused value is not sent again");
    page.server.refuse = null;
    await page.type("phone", "809 555 0100"); await page.click("Guardar cliente");
    assert.equal(page.server.writes.length, 2); assert.equal(page.server.writes[1].body.data.phone, "809 555 0100");
  });
}

test("a phone check that fails says nothing, and saving still sends the number", async () => {
  const page = await adding(await mount("connected"));
  page.server.phone = () => { throw new TypeError("synthetic lost answer"); };
  await page.type("name", "Ana"); await page.type("phone", "809 555 0142"); await page.leaveFor("phone");
  assert.equal(page.errorOf("phone"), undefined); assert.equal(page.field("phone")?.value, "809 555 0142");
  await page.click("Guardar cliente");
  assert.equal(page.server.writes[0].body.data.phone, "809 555 0142");
});

test("a late answer about the phone never replaces what was typed after it", async () => {
  const page = await adding(await mount("connected")), first = answerLater<{ phone: string }>();
  page.server.phone = () => first.answer;
  await page.type("phone", "8095550142"); await page.leaveFor("phone"); await page.type("phone", "829");
  first.release({ phone: "+1 809 555 0142" }); await page.settle();
  assert.equal(page.field("phone")?.value, "829"); assert.equal(page.errorOf("phone"), undefined);
});

test("saving never waits for the phone's answer", async () => {
  const page = await adding(await mount("connected")), never = answerLater<{ phone: string }>();
  page.server.phone = () => never.answer;
  await page.type("name", "Ana"); await page.type("phone", "8095550142"); await page.leaveFor("phone"); await page.click("Guardar cliente");
  assert.equal(page.server.writes[0].body.data.phone, "8095550142"); assert.ok(dialog() === null);
});

test("while a customer is saved the fields keep their text and the focus, and a second tap sends nothing", async () => {
  const page = await adding(await mount("connected")), save = answerLater<void>();
  page.server.held = save.answer;
  await page.type("name", "Ana"); page.field("name")!.focus(); await page.click("Guardar cliente");
  assert.equal(document.activeElement?.id, "customer-name"); assert.equal(page.field("name")?.readOnly, true); assert.equal(page.field("name")?.value, "Ana");
  const button = page.button("Guardar cliente")!;
  assert.deepEqual([button.disabled, button.getAttribute("aria-busy"), button.getAttribute("aria-disabled")], [false, "true", "true"]);
  assert.ok(button.querySelector("svg"), "the button turns while it waits");
  assert.equal(dialog()?.textContent?.includes("Guardando"), false, "said once, by the button");
  await page.click("Guardar cliente");
  save.release(); await page.settle();
  assert.equal(page.server.writes.length, 1); assert.ok(dialog() === null);
});

test("an RNC typed with dashes saves through the connected screen", async () => {
  const page = await mount("connected");
  await page.openRow(); await page.click("Editar"); await page.type("taxId", "1-31-79389-1"); await page.click("Guardar cliente");
  assert.equal(page.server.writes[0].body.data.tax_id, "1-31-79389-1"); assert.equal(page.server.writes[0].body.expected_version, 1);
  assert.equal(page.server.records[0].data.tax_id, "131793891");
  assert.deepEqual(page.facts()[0], ["RNC", "1-31-79389-1"]); assert.ok(page.field("taxId") === null);
});

test("an older value nobody touched goes back exactly as it came", async () => {
  const old = { email: "ventas arroba tienda", phone: " ext. 12 ", tax_id: "12-34", notes: "Nota guardada" };
  const page = await mount("connected", { server: fakeServer([customer(1, old)]) });
  await page.openRow(); await page.click("Editar");
  for (const key of ["name", "taxId", "phone", "email"]) { await page.leaveFor(key); assert.equal(page.errorOf(key), undefined, key); }
  await page.type("address", " Calle 4 "); await page.click("Guardar cliente");
  assert.deepEqual(page.server.writes.map(write => write.body.data), [{ ...old, name: "Cliente 1", address: "Calle 4" }]);
  await page.click("Editar"); await page.type("email", "otra vez mal"); await page.click("Guardar cliente");
  assert.equal(page.server.writes.length, 1); assert.equal(page.errorOf("email"), "Ingresa un correo válido.");
});

test("an older name and address that an invoice has no room for take a change to the phone, and their own change has to fit", async () => {
  const page = await mount("connected", { server: fakeServer([customer(1, LONG)]) });
  await page.openRow(); await page.click("Editar");
  for (const key of ["name", "address"] as const) { await page.leaveFor(key); assert.equal(page.errorOf(key), undefined, key); }
  await page.type("phone", "8095550142"); await page.click("Guardar cliente");
  assert.deepEqual(page.server.writes.map(({ body: { data } }) => [data.name, data.address, data.phone]), [[LONG.name, LONG.address, "8095550142"]]);
  for (const key of ["name", "address"] as const) {
    await page.click("Editar"); await page.type(key, `${LONG[key]}x`); await page.click("Guardar cliente");
    assert.deepEqual([page.server.writes.length, page.errorOf(key)], [1, LONG_SAYS[key]]);
    await page.closePanel(); await page.click("Descartar cambios"); await page.openRow();
  }
});

test("a saved RNC opens with its dashes and goes back as it came when nobody touches it", async () => {
  const page = await mount("connected", { server: fakeServer([customer(1, { tax_id: "131793891" })]) });
  await page.openRow(); await page.click("Editar");
  assert.equal(page.field("taxId")?.value, "1-31-79389-1");
  await page.closePanel(); assert.ok(page.question() === null, "the dashes are not a change");
  await page.openRow(); await page.click("Editar"); await page.type("name", "Otro nombre"); await page.click("Guardar cliente");
  assert.equal(page.server.writes[0].body.data.tax_id, "131793891");
});

test("an edit whose answer was lost comes back as the same edit, never a new customer", async () => {
  const server = fakeServer([customer(1)]);
  const page = await mount("connected", { server });
  server.refuse = () => new TypeError("synthetic lost answer");
  await page.openRow(); await page.click("Editar"); await page.type("name", "Nombre nuevo"); await page.click("Guardar cliente");
  await unmount();
  const again = await mount("connected", { server });
  assert.equal(again.field("name")?.value, "Nombre nuevo");
  server.refuse = () => new InvoiceProblem(409, "customer_version_conflict");
  await again.click("Reintentar la misma solicitud"); await again.click("Recargar datos");
  server.refuse = null;
  await again.click("Guardar cliente");
  assert.deepEqual(server.writes.map(write => write.id), Array.from({ length: 3 }, () => server.records[0].id));
  assert.equal(server.records.length, 1); assert.equal(server.records[0].data.name, "Nombre nuevo");
});

test("a customer typed inside an invoice keeps its phone", async () => {
  const page = await mount("connected");
  page.server.phone = () => ({ phone: "+1 809 555 0142" });
  await page.click("Facturas"); await page.click("Crear factura");
  await page.type("invoice-customer-search", "Ferretería El Roble"); await page.click("Agregar cliente"); await page.click("Contacto y dirección");
  await page.type("invoice-phone", "8095550142"); await page.leaveFor("invoice-phone");
  assert.equal(page.field("invoice-phone")?.value, "+1 809 555 0142");
  await page.click("Guardar borrador");
  assert.equal(page.server.writes[0].body.data.phone, "+1 809 555 0142");
  assert.equal(page.server.drafts[0].data.customer_input.phone, "+1 809 555 0142");
});

test("in English the same form reads RNC or cédula", async () => {
  const page = await mount("connected", { language: "en" });
  await page.click("Add customer");
  assert.deepEqual(page.labels(dialog()), ["Name or legal name", "RNC or cédula · Optional", "Phone or WhatsApp · Optional", "Email address · Optional", "Address · Optional"]);
  await page.type("taxId", "13a1");
  assert.equal(page.errorOf("taxId"), "Enter a 9-digit RNC or 11-digit cédula. Hyphens are allowed.");
});
