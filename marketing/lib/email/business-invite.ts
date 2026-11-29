import { renderAccountEmail, type EmailLocale, type EmailLayoutOptions } from "./account-layout";
import accountCopy from "./account-copy.generated.json";

export type BusinessInviteRole = keyof typeof accountCopy["es-419"]["business_invite"]["role_ending"];

export function businessInviteRoleEndings(locale: EmailLocale) {
  return accountCopy[locale].business_invite.role_ending;
}

export type BusinessInviteEmailData = {
  requested_role: BusinessInviteRole;
  ownerName: string;
  businessName: string;
  expiresDate: string;
  signInUrl: string;
};

export function renderBusinessInviteEmail(data: BusinessInviteEmailData, options: EmailLayoutOptions = {}) {
  if (Object.values(data).some(value => !value.trim() || /[\r\n]/.test(value))) {
    throw new Error("Business invite email fields must be nonempty single-line values");
  }
  const url = new URL(data.signInUrl);
  if (url.protocol !== "https:" || url.username || url.password || url.search || url.hash || url.pathname !== "/") {
    throw new Error("Business invitation must open ordinary sign-in without a token");
  }
  const roleEnding = businessInviteRoleEndings("es-419")[data.requested_role];
  if (typeof roleEnding !== "string") throw new Error("Unknown Business invitation role");
  const subject = `${data.ownerName} te invitó a ${data.businessName} en Cuadrao`;
  return { subject, ...renderAccountEmail({
    title: subject,
    preheader: `Entra con este correo para aceptar. Vence el ${data.expiresDate}.`,
    paragraphs: [
      "Hola,",
      `${data.ownerName} te invitó a ${data.businessName} en Cuadrao ${roleEnding} Para aceptar, entra o crea tu cuenta con este correo.`,
      `La invitación vence el ${data.expiresDate}.`,
      `Si no conoces a ${data.ownerName}, ignora este correo.`,
    ],
    action: { label: "Aceptar invitación", url: data.signInUrl },
  }, options) };
}
