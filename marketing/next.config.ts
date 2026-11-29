import path from "node:path";
import { fileURLToPath } from "node:url";
import type { NextConfig } from "next";
import { nextRedirects, nextRewrites } from "./lib/site-routes";

const sharedRoot = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "../shared");

const nextConfig: NextConfig = {
  agentRules: false,
  poweredByHeader: false,
  experimental: {
    globalNotFound: true,
    turbopackAdditionalRoots: { "cuadrao-shared": { path: sharedRoot } },
  },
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
