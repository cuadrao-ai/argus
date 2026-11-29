import { readFileSync, writeFileSync } from "node:fs";
import { businessInviteRoleEndings, renderBusinessInviteEmail, type BusinessInviteRole } from "../../marketing/lib/email/business-invite";

const tokens = {
  ownerName: "__CUADRAO_OWNER_NAME__",
  businessName: "__CUADRAO_BUSINESS_NAME__",
  expiresDate: "__CUADRAO_EXPIRES_DATE__",
  signInUrl: "https://cuadrao-invite-signin.invalid/",
  assetOrigin: "https://cuadrao-email-assets.invalid",
} as const;
const { assetOrigin, ...data } = tokens;
const roles = Object.keys(businessInviteRoleEndings("es-419")) as BusinessInviteRole[];
const templates = Object.fromEntries(roles.map(requested_role => [
  requested_role,
  renderBusinessInviteEmail({ ...data, requested_role }, { assetOrigin }),
]));
const output = JSON.stringify({ schemaVersion: 2, tokens, templates }, null, 2) + "\n";
const destination = new URL("../../src/argus/domain/business/business_invite_email.generated.json", import.meta.url);
if (process.argv.includes("--check")) {
  if (readFileSync(destination, "utf8") !== output) throw new Error("Business invite email artifact is stale");
} else writeFileSync(destination, output);
