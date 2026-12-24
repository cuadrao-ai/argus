import { installEmailFixture } from "./helpers/email-fixture";
installEmailFixture();
import { expect, test } from "bun:test";
import { readdirSync, readFileSync } from "node:fs";
import { resolve } from "node:path";
import { renderAccountEmail as renderMarketingAccountEmail, type EmailLocale } from "../../marketing/lib/email/account-layout";
import { renderBusinessClosedEmail, renderBusinessLifecycleEmail } from "../../marketing/lib/email/business-closed";
import { businessInviteRoleEndings, renderBusinessInviteEmail, type BusinessInviteRole } from "../../marketing/lib/email/business-invite";
import { renderBusinessTransferEmail, type TransferEmailVariant } from "../../marketing/lib/email/business-transfer";
import { renderAccessApprovalEmail, renderAccessRequestNotice, renderPersonalInvitationEmail } from "../../marketing/lib/email/access-approval";
import { renderExistingAccountEmail } from "../../marketing/lib/email/existing-account";
import { EMAIL_TEMPLATE_SLOTS, renderTemplateSlot, type EmailTemplateSlot } from "../../marketing/lib/email/template-slots";
import { AUTH_TEMPLATE_EMAIL, AUTH_TEMPLATE_HASH, AUTH_TEMPLATE_ORIGIN } from "../lib/auth-confirm";
import { renderAccountEmail } from "../server/emails/account-layout.generated";
import { renderAuthMail } from "../server/emails/auth-actions";
import { buildDashboardAuthPaste } from "../server/emails/auth-paste";
import { renderResetPasswordEmail } from "../server/emails/reset-password";
import { renderSecurityMail } from "../server/emails/security-notices";

type Mail = { html: string; text: string };
const root = resolve(import.meta.dir, "../..");
const locales: EmailLocale[] = ["es-419", "en"];
const business = { businessName: "Colmado", ownerName: "Ana", closedDate: "17/10/2026", purgeDate: "16/11/2026" };
const deadline = { ...business, purgeTime: "22:03:07", actionUrl: "https://app.example.test/biz?lifecycle=manage&business=4fd88ea2-b7b4-4943-b399-664cf3bf9756" };
const transfer = {
  businessName: "Colmado", ownerName: "Ana", targetName: "Rosa", eventDate: "18 de octubre de 2026", eventTime: "9:05 p. m.",
  expiresDate: "25 de octubre de 2026", transferUrl: "https://app.example.test/transfer", businessUrl: "https://app.example.test/biz",
};
const layout = (render: typeof renderAccountEmail) => locales.flatMap(locale => [
  render({ title: "Cuenta", paragraphs: ["Aviso"] }, { locale }),
  render({ title: "Lista", paragraphs: [], unsubscribeUrl: "https://app.example.test/salir" }, { locale }),
]);

const senders: Record<string, () => Mail[] | Promise<Mail[]>> = {
  "marketing/lib/email/access-approval.ts": () => [
    ...locales.map(locale => renderAccessApprovalEmail({ email: "ana@example.test", actionUrl: "https://app.example.test/?auth=signup" }, { locale })),
    renderAccessRequestNotice({ email: "ana@example.test", actionUrl: "https://app.example.test/auth/access-requests/00000000-0000-0000-0000-000000000000" }),
    renderAccessRequestNotice({ email: "ana@example.test", actionUrl: "https://app.example.test/auth/access-requests/00000000-0000-0000-0000-000000000000", inviterName: "Rosa" }),
    ...locales.map(locale => renderPersonalInvitationEmail({ senderName: "Rosa", actionUrl: "https://app.example.test/i/00000000-0000-0000-0000-000000000000" }, { locale })),
  ],
  "marketing/lib/email/account-layout.ts": () => layout(renderMarketingAccountEmail),
  "web/server/emails/account-layout.generated.ts": () => layout(renderAccountEmail),
  "marketing/lib/email/business-closed.ts": () => locales.flatMap(locale => [
    renderBusinessClosedEmail(business, { locale }),
    renderBusinessLifecycleEmail({ kind: "owner_closed", ...deadline }, { locale }),
    renderBusinessLifecycleEmail({ kind: "purge_reminder", ...deadline }, { locale }),
    renderBusinessLifecycleEmail({ kind: "member_reopened", ...business, actionUrl: "https://app.example.test/biz" }, { locale }),
  ]),
  "marketing/lib/email/business-invite.ts": () => locales.flatMap(locale => (Object.keys(businessInviteRoleEndings(locale)) as BusinessInviteRole[])
    .map(requested_role => renderBusinessInviteEmail({ requested_role, ...business, expiresDate: "24 de octubre de 2026", signInUrl: "https://app.example.test/" }, { locale }))),
  "marketing/lib/email/business-transfer.ts": () => locales.flatMap(locale => (["requested", "declined", "acceptedOwner", "acceptedTarget", "withdrawn"] satisfies TransferEmailVariant[])
    .map(variant => renderBusinessTransferEmail(variant, transfer, { locale }))),
  "marketing/lib/email/existing-account.ts": () => locales.map(locale => renderExistingAccountEmail({ signInUrl: "https://app.example.test/?auth=login" }, { locale })),
  "marketing/lib/email/template-slots.ts": () => locales.flatMap(locale => (Object.keys(EMAIL_TEMPLATE_SLOTS) as EmailTemplateSlot[])
    .map(slot => renderTemplateSlot(slot, { preview: true, locale }))),
  "web/server/emails/auth-actions.tsx": async () => [
    ...await buildDashboardAuthPaste(),
    await renderAuthMail({ action: "email_change", audience: "old_address", recipient: AUTH_TEMPLATE_EMAIL, tokenHash: AUTH_TEMPLATE_HASH, redirectTo: "", newEmail: AUTH_TEMPLATE_EMAIL }, AUTH_TEMPLATE_ORIGIN, 3600),
  ],
  "web/server/emails/reset-password.tsx": async () => [await renderResetPasswordEmail("https://app.example.test/auth/recovery", 3600)],
  "web/server/emails/security-notices.ts": () => [
    renderSecurityMail({ action: "password_changed_notification", recipient: "ana@example.test" }, new Date()),
    renderSecurityMail({ action: "email_changed_notification", recipient: "ana@example.test", newEmail: "rosa@example.test" }, new Date()),
  ],
};

const artifactMails = (value: unknown): Mail[] => typeof value !== "object" || value === null ? [] : [
  ...("html" in value && "text" in value ? [value as Mail] : []),
  ...Object.values(value).flatMap(artifactMails),
];
const domain = "src/argus/domain";
const artifacts = Object.fromEntries(readdirSync(resolve(root, domain), { recursive: true, encoding: "utf8" })
  .filter(path => path.endsWith("email.generated.json"))
  .map(path => [`${domain}/${path}`, () => artifactMails(JSON.parse(readFileSync(resolve(root, domain, path), "utf8")))]));

test("no Cuadrao email ends with a sign-off, in HTML or plain text, in either language", async () => {
  const renderers = ["marketing/lib/email", "web/server/emails"]
    .flatMap(folder => readdirSync(resolve(root, folder)).map(name => `${folder}/${name}`))
    .filter(path => readFileSync(resolve(root, path), "utf8").includes("renderAccountEmail("));
  expect(Object.keys(senders).sort()).toEqual(renderers.sort());
  expect(Object.keys(artifacts).length).toBeGreaterThan(0);

  const offenders = new Set<string>();
  for (const [source, render] of Object.entries({ ...senders, ...artifacts })) {
    const mails = await render();
    if (mails.length === 0) offenders.add(`${source}: rendered nothing`);
    for (const mail of mails) {
      if (/Saludos,|Regards,/.test(mail.html)) offenders.add(`${source}: html`);
      if (/Saludos,|Regards,/.test(mail.text)) offenders.add(`${source}: text`);
    }
  }
  expect([...offenders]).toEqual([]);
});
