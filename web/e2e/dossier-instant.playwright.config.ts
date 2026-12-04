import { defineConfig } from "@playwright/test";
import path from "node:path";

export default defineConfig({
  testDir: ".",
  testMatch: "dossier-instant.spec.ts",
  outputDir: "../temp/dossier-instant-results",
  workers: 1,
  retries: 0,
  timeout: 90_000,
  use: { baseURL: "http://127.0.0.1:3197" },
  webServer: {
    // Paint times are measured on the production build: a development server compiles code on first use.
    command: "bun run build && bun run start --hostname 127.0.0.1 --port 3197",
    cwd: path.resolve(__dirname, ".."),
    port: 3197,
    timeout: 240_000,
    env: {
      NEXT_TELEMETRY_DISABLED: "1",
      NEXT_PUBLIC_MOCK_AUTH: "true",
      NEXT_PUBLIC_CUADRAO_API_URL: "http://127.0.0.1:3197/api/v1",
      NEXT_PUBLIC_SUPABASE_URL: "http://127.0.0.1:3197",
      NEXT_PUBLIC_SUPABASE_ANON_KEY: "synthetic",
    },
  },
  projects: [{ name: "chromium", use: { browserName: "chromium" } }],
});
