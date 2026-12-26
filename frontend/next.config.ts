import type { NextConfig } from "next";

// The browser only ever talks to this Next.js server; /api/* is proxied to the
// FastAPI backend so the session cookie stays first-party (SameSite=Strict).
const backend = process.env.GOLDSEEKER_BACKEND_URL ?? "http://localhost:8000";

// Desktop build: plain static files served by the bundled Python server on the same
// origin (no Node.js at runtime). Rewrites, headers and cache components need a
// Next.js server, so they are left out; the Python server sets the security headers.
const desktop = process.env.GOLDSEEKER_DESKTOP === "1";

const desktopConfig: NextConfig = {
  output: "export",
  // The page for the phone lives in a folder of a free host (phone/build.py). Empty everywhere else.
  basePath: process.env.NEXT_PUBLIC_GOLDSEEKER_BASE || undefined,
  poweredByHeader: false,
  images: { unoptimized: true },
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
};

const serverConfig: NextConfig = {
  output: "standalone",
  poweredByHeader: false,
  cacheComponents: true,
  partialPrefetching: true,
  turbopack: {
    rules: {
      "*.css": {
        loaders: ["@tailwindcss/turbopack"],
        as: "*.css",
      },
    },
  },
  async rewrites() {
    return [{ source: "/api/:path*", destination: `${backend}/api/:path*` }];
  },
  async headers() {
    return [
      {
        source: "/:path*",
        headers: [
          { key: "X-Frame-Options", value: "DENY" },
          { key: "X-Content-Type-Options", value: "nosniff" },
          { key: "Referrer-Policy", value: "no-referrer" },
          { key: "Permissions-Policy", value: "camera=(), microphone=(), geolocation=()" },
        ],
      },
    ];
  },
};

export default desktop ? desktopConfig : serverConfig;
