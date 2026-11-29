import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "bun:test";
import { businessInviteRoleEndings, renderBusinessInviteEmail } from "../../marketing/lib/email/business-invite";

import { installEmailFixture } from "./helpers/email-fixture";

installEmailFixture();

const data = { requested_role: "editor" as const, ownerName: "Lucía", businessName: "Colmado", expiresDate: "24 de octubre de 2026", signInUrl: "https://app.example.test/" };
test("invite HTML and plain text match the canonical Python artifact snapshots", () => {
  const result = renderBusinessInviteEmail(data);
  const folder = new URL("../../tests/business/invite_email_snapshots/", import.meta.url);
  assert.equal(result.html, readFileSync(new URL("invite.html", folder), "utf8"));
  assert.equal(result.text, readFileSync(new URL("invite.txt", folder), "utf8"));
  assert.equal(result.subject, "Lucía te invitó a Colmado en Cuadrao");
  assert.ok(result.html.includes("Entra con este correo para aceptar. Vence el 24 de octubre de 2026."));
  assert.ok(result.html.includes("Saludos,<br>Cuadrao"));
});

test("the button cannot contain an accept token and template values cannot inject HTML", () => {
  assert.throws(() => renderBusinessInviteEmail({ ...data, signInUrl: "https://app.example.test/?token=abc" }));
  assert.throws(() => renderBusinessInviteEmail({ ...data, ownerName: "Name\r\nBcc: person@example.test" }));
  const result = renderBusinessInviteEmail({ ...data, businessName: "<script>alert(1)</script>" });
  assert.ok(!result.html.includes("<script>"));
  assert.ok(result.html.includes("&lt;script&gt;"));
  assert.ok(result.text.includes("<script>alert(1)</script>"));
});

test.each([
  ["owner", "para que tengas acceso completo al negocio."],
  ["admin", "para que configures el negocio, gestiones colaboradores y aceptes registros."],
  ["editor", "para que puedas editar sus registros."],
  ["viewer", "para que puedas consultar sus documentos y registros."],
] as const)("invite body matches the requested %s role", (requested_role, ending) => {
  const result = renderBusinessInviteEmail({ ...data, requested_role });
  const folder = new URL("../../tests/business/invite_email_snapshots/", import.meta.url);
  const slug = requested_role === "editor" ? "invite" : `invite-${requested_role}`;
  assert.equal(result.html, readFileSync(new URL(`${slug}.html`, folder), "utf8"));
  assert.equal(result.text, readFileSync(new URL(`${slug}.txt`, folder), "utf8"));
  const sentence = `Lucía te invitó a Colmado en Cuadrao ${ending}`;
  assert.ok(result.html.includes(sentence));
  assert.ok(result.text.includes(sentence));
});

test.each([
  ["owner", "so you have full access to the business."],
  ["admin", "so you can set up the business, manage collaborators and accept records."],
  ["editor", "so you can edit its records."],
  ["viewer", "so you can view its documents and records."],
] as const)("English invite copy matches the approved %s role ending", (role, ending) => {
  assert.equal(businessInviteRoleEndings("en")[role], ending);
});
