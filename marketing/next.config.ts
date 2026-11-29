import path from "node:path";
import { fileURLToPath } from "node:url";
import type { NextConfig } from "next";
import { nextRedirects, nextRewrites } from "./lib/site-routes";

// Same root as the app: Turbopack will not read the linked package outside it.
const repoRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");

const nextConfig: NextConfig = {
  agentRules: false,
  poweredByHeader: false,
  turbopack: { root: repoRoot },
  experimental: { globalNotFound: true },
  async redirects() {
    return nextRedirects();
  },
  async rewrites() {
    return nextRewrites();
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "strict-origin-when-cross-origin" },
          { key: "Content-Security-Policy", value: "img-src 'self' data:;" },
        ],
      },
    ];
  },
};

export default nextConfig;
