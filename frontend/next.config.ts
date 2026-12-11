import type { NextConfig } from "next";

// In development, the backend runs as a separate process (see `docker
// compose` / `uvicorn --reload`); rewriting keeps every frontend fetch call
// same-origin (`/api/...`) so cookies and CORS never come into play. In the
// production image, Nginx performs the equivalent proxy in front of both
// services, so this rewrite is inert there.
const backendUrl = process.env.BACKEND_INTERNAL_URL ?? "http://localhost:8000";

const nextConfig: NextConfig = {
  output: "standalone",
  async redirects() {
    return [
      // Compatibility alias for the pre-rename route — see ADR-0006
      // (forge-docs/decisions/0006-vault-renamed-to-secrets.md). Temporary,
      // not permanent, since the alias itself is meant to be removed later.
      { source: "/vault", destination: "/secrets", permanent: false },
      // M1 (docs/designs/forge-front-door.md) folded Converter and Developer
      // Toolkit into one Tools page; these older aliases go straight there.
      // /converters and /developer-toolkit themselves are client pages that
      // redirect (app/(app)/{converters,developer-toolkit}/page.tsx).
      { source: "/ingest", destination: "/tools/file-convert", permanent: false },
      { source: "/generators", destination: "/tools?category=generate&from=legacy", permanent: false },
      { source: "/crypto", destination: "/tools?category=crypto&from=legacy", permanent: false },
      { source: "/utilities", destination: "/tools?category=format&from=legacy", permanent: false },
      // M1 removed Prompt Studio and Model Playground. Prompts are no longer
      // shown; the provider keys Project AI needs moved to Settings.
      { source: "/prompt-studio", destination: "/", permanent: false },
      { source: "/model-playground", destination: "/settings#ai-providers", permanent: false },
    ];
  },
  async rewrites() {
    return [
      { source: "/api/:path*", destination: `${backendUrl}/api/:path*` },
      { source: "/health", destination: `${backendUrl}/health` },
      // The backend mounts /system/status at the root, without the /api prefix
      // (app/api/routes/health.py), so it matched neither rewrite above and was
      // served by Next.js instead — a 404 with an HTML body, which made the
      // Settings "About" storage row silently never render. See Phase 09 T0.5b.
      //
      // NOTE: this fixes development only. docker/nginx.conf proxies /api/ and
      // /health but NOT /system/status, so production has the same 404 via a
      // different path. That is a deployment-config gap raised as a finding, not
      // patched here — see Phase-09 00_AUDIT.md §3.2 and 03_BACKEND.md §2.2.
      { source: "/system/status", destination: `${backendUrl}/system/status` },
    ];
  },
};

export default nextConfig;
