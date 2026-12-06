import { expect, test } from "bun:test";
import { readFileSync } from "node:fs";
import { renderBusinessTransferEmail, type TransferEmailVariant } from "../../marketing/lib/email/business-transfer";
import { assertEmailPresentation } from "./helpers/email-presentation";

test("Python mail artifact derives from the shared canonical renderer", () => {
  const artifact = JSON.parse(readFileSync(new URL("../../src/argus/domain/business/business_transfer_email.generated.json", import.meta.url), "utf8"));
  const { assetOrigin, postalAddress, ...data } = artifact.tokens;
  for (const variant of ["requested", "declined", "acceptedOwner", "acceptedTarget", "withdrawn"] satisfies TransferEmailVariant[]) {
    const rendered = renderBusinessTransferEmail(variant, data, { assetOrigin, postalAddress });
    expect(artifact.templates[variant]).toEqual(rendered);
    assertEmailPresentation(rendered.html,rendered.text);
  }
});

test("the hand-over emails say traspaso, never the bank word", () => {
  const data = { businessName: "Colmado Muñoz", ownerName: "Ana", targetName: "Rosa", eventDate: "18 de octubre de 2026", eventTime: "9:05 p. m.", expiresDate: "25 de octubre de 2026", transferUrl: "https://app.invalid/a", businessUrl: "https://app.invalid/b" };
  const variants = ["requested", "declined", "acceptedOwner", "acceptedTarget", "withdrawn"] satisfies TransferEmailVariant[];
  const rendered = variants.map(variant => renderBusinessTransferEmail(variant, data));
  const strays = rendered.flatMap(mail => [mail.subject, mail.text, mail.html]).filter(part => /transfer|transfi/i.test(part));
  expect(strays.length).toBe(0);
  expect(rendered.map(mail => mail.subject)).toEqual(["Ana quiere traspasarte Colmado Muñoz", "Rosa rechazó el traspaso de Colmado Muñoz", "Colmado Muñoz ahora es de Rosa", "Ahora eres el dueño de Colmado Muñoz", "Ana retiró el traspaso de Colmado Muñoz"]);
});
