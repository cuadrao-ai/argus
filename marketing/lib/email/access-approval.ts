import { renderAccountEmail, type EmailLayoutOptions } from "./account-layout";
import accountCopy from "./account-copy.generated.json";

export function renderAccessApprovalEmail({ email, actionUrl }: {
  email: string; actionUrl: string;
}, options: EmailLayoutOptions = {}) {
  const copy = accountCopy[options.locale ?? "es-419"].access_request_approval;
  const insert = (value: string) => value.replace(/\{\{(?:correo|email)\}\}/g, () => email);
  return {
    subject: copy.subject,
    ...renderAccountEmail({
      title: copy.subject,
      paragraphs: copy.paragraphs.map(insert),
      action: { label: copy.cta, url: actionUrl },
      afterAction: copy.after_action,
    }, options),
  };
}

export function renderAccessRequestNotice({ email, actionUrl }: {
  email: string; actionUrl: string;
}, options: EmailLayoutOptions = {}) {
  const subject = `Nueva solicitud de acceso: ${email}`;
  return {
    subject,
    ...renderAccountEmail({
      title: subject,
      paragraphs: [`${email} solicitó acceso a Cuadrao.`],
      action: { label: "Aprobar acceso", url: actionUrl },
    }, { ...options, locale: "es-419" }),
  };
}
