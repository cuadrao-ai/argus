import { readFileSync, writeFileSync } from "node:fs";
import { renderAccessApprovalEmail, renderAccessRequestNotice, renderPersonalInvitationEmail } from "../../marketing/lib/email/access-approval";

const tokens = {
  email: "__CUADRAO_ACCESS_EMAIL__",
  name: "__CUADRAO_INVITATION_NAME__",
  invitationUrl: "https://cuadrao-personal-invitation.invalid/i/00000000-0000-0000-0000-000000000000",
  approvalUrl: "https://cuadrao-access-approval.invalid/?auth=signup",
  noticeUrl: "https://cuadrao-access-request.invalid/auth/access-requests/00000000-0000-0000-0000-000000000000",
  assetOrigin: "https://cuadrao-email-assets.invalid",
} as const;
const { email, assetOrigin } = tokens;
const approval = Object.fromEntries((["es-419", "en"] as const).map(locale => [locale,
  renderAccessApprovalEmail({ email, actionUrl: tokens.approvalUrl }, { assetOrigin, locale }),
]));
const notice = renderAccessRequestNotice({ email, actionUrl: tokens.noticeUrl }, { assetOrigin });
const creditedNotice = renderAccessRequestNotice({ email, actionUrl: tokens.noticeUrl, inviterName: tokens.name }, { assetOrigin });
const invitation = Object.fromEntries((["es-419", "en"] as const).map(locale => [locale,
  renderPersonalInvitationEmail({ senderName: tokens.name, actionUrl: tokens.invitationUrl }, { assetOrigin, locale }),
]));
const output = JSON.stringify({ schemaVersion: 1, tokens, approval, notice, creditedNotice, invitation }, null, 2) + "\n";
const destination = new URL("../../src/argus/domain/access_approval_email.generated.json", import.meta.url);
if (process.argv.includes("--check")) {
  if (readFileSync(destination, "utf8") !== output) throw new Error("Access approval email artifact is stale");
} else writeFileSync(destination, output);
