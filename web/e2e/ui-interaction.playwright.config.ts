import { defineConfig } from "@playwright/test";
import path from "node:path";

const port = 3195;
const invitationEvidenceApi = process.env.INVITATION_EVIDENCE_API_URL;
if (invitationEvidenceApi && !["localhost", "127.0.0.1"].includes(new URL(invitationEvidenceApi).hostname)) {
  throw new Error("Local invitation fixture required");
}
export default defineConfig({
  testDir: ".",
  testMatch: "floating-layers.spec.ts",
  outputDir: "../temp/ui-interaction-results",
  workers: 1,
  retries: 0,
  timeout: 45_000,
  use: { baseURL: `http://127.0.0.1:${port}`, browserName: "chromium" },
  webServer: {
    command: `${process.env.UI_INTERACTION_USE_BUILD === "1" ? "" : "bun run build && "}bun run start --hostname 127.0.0.1 --port 3195`,
    cwd: path.resolve(__dirname, ".."),
    port,
    timeout: 240_000,
    env: {
      NEXT_TELEMETRY_DISABLED: "1",
      NEXT_PUBLIC_MOCK_AUTH: "true",
      NEXT_PUBLIC_CUADRAO_API_URL: invitationEvidenceApi ?? `http://127.0.0.1:${port}/api/v1`,
      NEXT_PUBLIC_SUPABASE_URL: `http://127.0.0.1:${port}`,
      NEXT_PUBLIC_SUPABASE_ANON_KEY: "synthetic",
    },
  },
  projects: [
    { name: "desktop", use: { viewport: { width: 1440, height: 900 } } },
    { name: "drawer", use: { viewport: { width: 1024, height: 768 } } },
    { name: "phone", use: { viewport: { width: 375, height: 812 }, isMobile: true, hasTouch: true } },
    { name: "dark", use: { viewport: { width: 1440, height: 900 }, colorScheme: "dark" } },
  ],
});
